"""Nachbildung der KSeF-API 2.0 (nur was BillBot nutzt), mit echter RSA-OAEP-Token-Verschlüsselung.

Start zum Ausprobieren: python tests/mock_ksef.py 8791   → Basis-URL http://127.0.0.1:8791/v2
NIP 5261040828, Token test-token-ksef
"""
from __future__ import annotations

import base64
import json
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

NIP = "5261040828"
TOKEN = "test-token-ksef"


def _zertifikat():
    schluessel = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KSeF Nachbildung")])
    jetzt = datetime.now(timezone.utc)
    zert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(schluessel.public_key())
            .serial_number(1).not_valid_before(jetzt - timedelta(days=1)).not_valid_after(jetzt + timedelta(days=30))
            .sign(schluessel, hashes.SHA256()))
    return schluessel, base64.b64encode(zert.public_bytes(serialization.Encoding.DER)).decode()


SCHLUESSEL, ZERT_B64 = _zertifikat()


def fa3(nr: str, datum: str, verkaeufer: str, v_nip: str, brutto: float) -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
            f'<Naglowek><KodFormularza kodSystemowy="FA (3)" wersjaSchemy="1-0E">FA</KodFormularza></Naglowek>'
            f'<Podmiot1><DaneIdentyfikacyjne><NIP>{v_nip}</NIP><Nazwa>{verkaeufer}</Nazwa></DaneIdentyfikacyjne></Podmiot1>'
            f'<Podmiot2><DaneIdentyfikacyjne><NIP>{NIP}</NIP><Nazwa>Klient Testowy Sp. z o.o.</Nazwa></DaneIdentyfikacyjne></Podmiot2>'
            f'<Fa><KodWaluty>PLN</KodWaluty><P_1>{datum}</P_1><P_2>{nr}</P_2><P_15>{brutto:.2f}</P_15></Fa>'
            f'</Faktura>\n').encode()


class Zustand:
    def __init__(self):
        jetzt = datetime.now(timezone.utc)
        self.rechnungen = []
        for i, (nr, tage, lieferant, nip, brutto) in enumerate([
                ("FV/2026/12/001", 3, "Trans-Pol Spedycja Sp. z o.o.", "7010000001", 4920.00),
                ("FV/2026/12/002", 2, "Trans-Pol Spedycja Sp. z o.o.", "7010000001", 1230.50),
                ("12/2026/LOG", 1, "Logistyka Wisła S.A.", "9520000002", 860.00)]):
            gespeichert = jetzt - timedelta(days=tage)
            self.neue(nr, gespeichert, lieferant, nip, brutto, i)
        self.challenges: dict[str, int] = {}
        self.anmeldungen: dict[str, dict] = {}
        self.zugriff = {"acc-1"}
        self.erneuerung = {"ref-1": "acc-2"}
        self.abfragen: list[dict] = []
        self.downloads: list[str] = []
        self.anfragen: list[str] = []
        self.einmal_429 = False
        self.ablauf_nach_abfragen: int | None = None   # danach ist acc-1 abgelaufen (401)
        self.grenze = 10000                              # isTruncated ab so vielen Treffern

    def neue(self, nr, gespeichert, lieferant, nip, brutto, i=None):
        i = len(self.rechnungen) if i is None else i
        ksef_nr = f"{nip}-{gespeichert:%Y%m%d}-{i:06X}{i + 7:06X}-{i:02X}"
        self.rechnungen.append(dict(
            ksefNumber=ksef_nr, invoiceNumber=nr, issueDate=gespeichert.date().isoformat(),
            invoicingDate=gespeichert.isoformat(), acquisitionDate=gespeichert.isoformat(),
            permanentStorageDate=gespeichert.isoformat(),
            seller={"nip": nip, "name": lieferant},
            buyer={"identifier": {"type": "Nip", "value": NIP}, "name": "Klient Testowy Sp. z o.o."},
            netAmount=round(brutto / 1.23, 2), grossAmount=brutto, vatAmount=round(brutto - brutto / 1.23, 2),
            currency="PLN", invoicingMode="Online", invoiceType="Vat",
            formCode={"systemCode": "FA (3)", "schemaVersion": "1-0E", "value": "FA"},
            _xml=fa3(nr, gespeichert.date().isoformat(), lieferant, nip, brutto)))
        return ksef_nr


ZUSTAND = Zustand()


def _zeit(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, daten, code=200):
        body = json.dumps(daten).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _fehler(self, code, text):
        self._json({"exception": {"exceptionDetailList": [{"exceptionCode": code * 100, "exceptionDescription": text}]}},
                   code)

    def _traeger(self):
        a = self.headers.get("Authorization", "")
        return a[7:] if a.startswith("Bearer ") else None

    def _koerper(self):
        n = int(self.headers.get("Content-Length") or 0)
        roh = self.rfile.read(n) if n else b""
        return json.loads(roh) if roh.strip() else {}

    def do_GET(self):
        u = urlparse(self.path)
        ZUSTAND.anfragen.append(f"GET {u.path}")
        teile = u.path.strip("/").split("/")
        if teile[:1] != ["v2"]:
            return self._fehler(404, "not found")
        teile = teile[1:]
        if teile == ["security", "public-key-certificates"]:
            jetzt = datetime.now(timezone.utc)
            return self._json([
                {"certificate": ZERT_B64, "certificateId": "sym", "publicKeyId": "S" * 44,
                 "validFrom": (jetzt - timedelta(days=1)).isoformat(), "validTo": (jetzt + timedelta(days=30)).isoformat(),
                 "usage": ["SymmetricKeyEncryption"]},
                {"certificate": ZERT_B64, "certificateId": "tok", "publicKeyId": "T" * 44,
                 "validFrom": (jetzt - timedelta(days=1)).isoformat(), "validTo": (jetzt + timedelta(days=30)).isoformat(),
                 "usage": ["KsefTokenEncryption"]}])
        if len(teile) == 2 and teile[0] == "auth":
            a = ZUSTAND.anmeldungen.get(teile[1])
            if not a or self._traeger() != a["vorgang"]:
                return self._fehler(401, "unauthorized")
            a["abfragen"] += 1
            if a["abfragen"] == 1:
                return self._json({"status": {"code": 100, "description": "Uwierzytelnianie w toku"}})
            if not a["ok"]:
                return self._json({"status": {"code": 450, "description": "Uwierzytelnianie zakończone niepowodzeniem "
                                              "z powodu błędnego tokenu", "details": ["Nieprawidłowy token"]}})
            return self._json({"status": {"code": 200, "description": "Uwierzytelnianie zakończone sukcesem"}})
        if len(teile) == 3 and teile[:2] == ["invoices", "ksef"]:
            if self._traeger() not in ZUSTAND.zugriff:
                return self._fehler(401, "unauthorized")
            r = next((r for r in ZUSTAND.rechnungen if r["ksefNumber"] == teile[2]), None)
            if not r:
                return self._fehler(404, "not found")
            ZUSTAND.downloads.append(teile[2])
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(r["_xml"])))
            self.end_headers()
            self.wfile.write(r["_xml"])
            return
        self._fehler(404, "not found")

    def do_POST(self):
        u = urlparse(self.path)
        ZUSTAND.anfragen.append(f"POST {u.path}")
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        teile = u.path.strip("/").split("/")[1:]
        if teile == ["auth", "challenge"]:
            c = str(uuid.uuid4())
            ms = int(time.time() * 1000)
            ZUSTAND.challenges[c] = ms
            return self._json({"challenge": c, "timestamp": datetime.now(timezone.utc).isoformat(),
                               "timestampMs": ms, "clientIp": "127.0.0.1"})
        if teile == ["auth", "ksef-token"]:
            k = self._koerper()
            ms = ZUSTAND.challenges.pop(k.get("challenge"), None)
            if ms is None or k.get("contextIdentifier") != {"type": "Nip", "value": NIP} \
                    or k.get("publicKeyId") != "T" * 44:
                return self._fehler(400, "bad request")
            klar = SCHLUESSEL.decrypt(base64.b64decode(k["encryptedToken"]),
                                      padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),
                                                   algorithm=hashes.SHA256(), label=None)).decode()
            ref = str(uuid.uuid4())
            ZUSTAND.anmeldungen[ref] = dict(vorgang=f"auth-{ref[:8]}", ok=klar == f"{TOKEN}|{ms}", abfragen=0,
                                            eingeloest=False)
            return self._json({"referenceNumber": ref, "authenticationToken": {
                "token": ZUSTAND.anmeldungen[ref]["vorgang"], "validUntil": datetime.now(timezone.utc).isoformat()}}, 202)
        if teile == ["auth", "token", "redeem"]:
            a = next((a for a in ZUSTAND.anmeldungen.values() if a["vorgang"] == self._traeger()), None)
            if not a or not a["ok"] or a["eingeloest"]:
                return self._fehler(400, "already redeemed")
            a["eingeloest"] = True
            jetzt = datetime.now(timezone.utc).isoformat()
            return self._json({"accessToken": {"token": "acc-1", "validUntil": jetzt},
                               "refreshToken": {"token": "ref-1", "validUntil": jetzt}})
        if teile == ["auth", "token", "refresh"]:
            neu = ZUSTAND.erneuerung.get(self._traeger())
            if not neu:
                return self._fehler(401, "unauthorized")
            ZUSTAND.zugriff.add(neu)
            return self._json({"accessToken": {"token": neu, "validUntil": datetime.now(timezone.utc).isoformat()}})
        if teile == ["invoices", "query", "metadata"]:
            if self._traeger() not in ZUSTAND.zugriff:
                return self._fehler(401, "unauthorized")
            if ZUSTAND.einmal_429:
                ZUSTAND.einmal_429 = False
                self.send_response(429)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            k = self._koerper()
            ZUSTAND.abfragen.append(dict(k, **q))
            if ZUSTAND.ablauf_nach_abfragen is not None and len(ZUSTAND.abfragen) > ZUSTAND.ablauf_nach_abfragen:
                ZUSTAND.zugriff.discard("acc-1")
            dr = k["dateRange"]
            von, bis = _zeit(dr["from"]), _zeit(dr["to"])
            if bis - von > timedelta(days=100) or k.get("subjectType") != "Subject2" \
                    or dr.get("dateType") != "PermanentStorage":
                return self._fehler(400, "invalid query")
            treffer = sorted((r for r in ZUSTAND.rechnungen if von <= _zeit(r["permanentStorageDate"]) < bis),
                             key=lambda r: r["permanentStorageDate"])
            abgeschnitten = len(treffer) > ZUSTAND.grenze
            treffer = treffer[:ZUSTAND.grenze]
            groesse, seite = int(q.get("pageSize", 10)), int(q.get("pageOffset", 0))
            stueck = treffer[seite * groesse:(seite + 1) * groesse]
            mehr = (seite + 1) * groesse < len(treffer)
            return self._json({"hasMore": mehr, "isTruncated": abgeschnitten and not mehr,
                               "permanentStorageHwmDate": bis.isoformat(),
                               "invoices": [{k2: v for k2, v in r.items() if not k2.startswith("_")} for r in stueck]})
        self._fehler(404, "not found")


def starte(port: int = 0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    s = starte(int(sys.argv[1]) if len(sys.argv) > 1 else 8791)
    print(f"KSeF-Nachbildung auf http://127.0.0.1:{s.server_port}/v2 (NIP {NIP}, Token {TOKEN})")
    threading.Event().wait()
