"""Nachbildung der B2Brouter-API für Tests (nur die Endpunkte, die BillBot nutzt).

Start zum Ausprobieren: python tests/mock_b2brouter.py 8790
Schlüssel: test_schluessel
"""
from __future__ import annotations

import json
import sys
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SCHLUESSEL = "test_schluessel"


class Zustand:
    def __init__(self):
        self.konten = [
            {"id": 101, "identifier": "ACC-101", "name": "Kunde Nord GmbH", "tin_value": "DE111111111"},
            {"id": 202, "identifier": "ACC-202", "name": "Kunde Süd AG", "tin_value": "DE222222222"},
        ]
        self.rechnungen = {
            101: [self._r(5001, "RE-2026-17", "2026-12-01", 412.30, "DHL Express Germany GmbH", "DE811111111"),
                  self._r(5002, "RE-2026-18", "2026-12-08", 89.90, "UPS Deutschland S.à r.l. & Co. OHG",
                          "DE822222222", kontakt_in_liste=False)],
            202: [self._r(6001, "8800123", "2026-11-20", 1250.00, "DACHSER SE", "DE833333333")],
        }
        self.quittiert: set[int] = set()
        self.einmal_429 = False
        self.anfragen: list[str] = []
        self.dateien: dict[int, bytes] = {}
        self.naechste_id = 9001
        self.importe: list[dict] = []

    @staticmethod
    def _r(rid, nummer, datum, betrag, lieferant, ustid, kontakt_in_liste=True):
        return {"id": rid, "type": "ReceivedInvoice", "number": nummer, "date": datum, "state": "received",
                "total": betrag, "currency": "EUR",
                "contact": {"name": lieferant, "tin_value": ustid}, "_kontakt_in_liste": kontakt_in_liste}

    def finde(self, rid):
        for liste in self.rechnungen.values():
            for r in liste:
                if r["id"] == rid:
                    return r
        return None


ZUSTAND = Zustand()


def lies_rechnung(xml: bytes) -> dict:
    """Nummer, Datum, Betrag und Lieferant aus UBL oder CII (vereinfacht)."""
    wurzel = ET.fromstring(xml)
    def erstes(name, start=wurzel):
        for e in start.iter():
            if e.tag.rsplit("}", 1)[-1] == name and (e.text or "").strip():
                return e.text.strip()
        return None
    def knoten(name):
        return next((e for e in wurzel.iter() if e.tag.rsplit("}", 1)[-1] == name), None)
    if wurzel.tag.endswith("CrossIndustryInvoice"):
        doc, verk = knoten("ExchangedDocument"), knoten("SellerTradeParty")
        datum = erstes("DateTimeString", doc) or ""
        datum = f"{datum[:4]}-{datum[4:6]}-{datum[6:8]}" if len(datum) == 8 else datum
        return dict(number=erstes("ID", doc), date=datum, total=float(erstes("GrandTotalAmount") or 0),
                    lieferant=erstes("Name", verk) if verk is not None else None)
    verk = knoten("AccountingSupplierParty")
    return dict(number=erstes("ID"), date=erstes("IssueDate"), total=float(erstes("PayableAmount") or 0),
                lieferant=(erstes("RegistrationName", verk) or erstes("Name", verk)) if verk is not None else None)


def ubl(r):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:'
            f'Invoice-2"><ID>{r["number"]}</ID><IssueDate>{r["date"]}</IssueDate>'
            f'<LegalMonetaryTotal><PayableAmount currencyID="EUR">{r["total"]}</PayableAmount>'
            f'</LegalMonetaryTotal></Invoice>\n').encode()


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

    def _datei(self, inhalt: bytes, typ: str, name: str | None):
        self.send_response(200)
        self.send_header("Content-Type", typ)
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.send_header("Content-Length", str(len(inhalt)))
        self.end_headers()
        self.wfile.write(inhalt)

    def _pruefe(self) -> bool:
        ZUSTAND.anfragen.append(f"{self.command} {self.path}")
        if self.headers.get("X-B2B-API-Key") != SCHLUESSEL:
            self._json({"error": "unauthorized"}, 401)
            return False
        return True

    def do_GET(self):
        if not self._pruefe():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        teile = u.path.strip("/").split("/")
        offset, limit = int(q.get("offset", 0)), int(q.get("limit", 25))
        if teile == ["accounts"]:
            alle = ZUSTAND.konten
            return self._json({"accounts": alle[offset:offset + limit], "total_count": len(alle),
                               "offset": offset, "limit": limit})
        if len(teile) == 3 and teile[0] == "accounts" and teile[2] == "invoices":
            if ZUSTAND.einmal_429:
                ZUSTAND.einmal_429 = False
                self.send_response(429)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if q.get("type") != "ReceivedInvoice":
                return self._json({"invoices": [], "total_count": 0, "offset": 0, "limit": limit})
            liste = [r for r in ZUSTAND.rechnungen.get(int(teile[1]), [])
                     if r["id"] not in ZUSTAND.quittiert or q.get("ack") == "true"]
            if q.get("date_from"):
                liste = [r for r in liste if r["date"] >= q["date_from"]]
            seite = []
            for r in liste[offset:offset + limit]:
                eintrag = {k: v for k, v in r.items() if not k.startswith("_")}
                if not r["_kontakt_in_liste"]:
                    eintrag.pop("contact")
                seite.append(eintrag)
            return self._json({"invoices": seite, "total_count": len(liste), "offset": offset, "limit": limit})
        if len(teile) == 2 and teile[0] == "invoices":
            r = ZUSTAND.finde(int(teile[1]))
            if not r:
                return self._json({"error": "not found"}, 404)
            return self._json({"invoice": {k: v for k, v in r.items() if not k.startswith("_")}})
        if len(teile) == 4 and teile[0] == "invoices" and teile[2] == "as":
            r = ZUSTAND.finde(int(teile[1]))
            if not r:
                return self._json({"error": "not found"}, 404)
            if teile[3] == "original" and r["id"] in ZUSTAND.dateien:
                return self._datei(ZUSTAND.dateien[r["id"]], "application/xml", None)
            if teile[3] == "original":
                # eine Rechnung ohne Dateinamen im Kopf, um die Erkennung über den Inhalt zu prüfen
                name = None if r["id"] == 6001 else f'{r["number"]}.xml'
                return self._datei(ubl(r), "application/xml", name)
            if teile[3] == "pdf.invoice":
                return self._datei(f"%PDF-1.4 Ansicht {r['number']}\n".encode(), "application/pdf",
                                   f'{r["number"]}.pdf')
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._pruefe():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        teile = u.path.strip("/").split("/")
        if len(teile) == 4 and teile[0] == "accounts" and teile[2:] == ["invoices", "import"]:
            inhalt = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            konto = int(teile[1])
            if konto not in ZUSTAND.rechnungen:
                return self._json({"error": "account not found"}, 404)
            try:
                daten = lies_rechnung(inhalt)
            except ET.ParseError:
                return self._json({"error": "unsupported format"}, 406)
            rid = ZUSTAND.naechste_id
            ZUSTAND.naechste_id += 1
            r = Zustand._r(rid, daten["number"], daten["date"], daten["total"], daten["lieferant"] or "?", "")
            r["state"] = "new"
            r["type"] = "ReceivedInvoice" if q.get("issued") == "false" else "IssuedInvoice"
            if r["type"] == "ReceivedInvoice":
                ZUSTAND.rechnungen[konto].append(r)
            ZUSTAND.dateien[rid] = inhalt
            ZUSTAND.importe.append(dict(konto=konto, typ=self.headers.get("Content-Type"), **q))
            return self._json({"invoice": {k: v for k, v in r.items() if not k.startswith("_")}}, 201)
        if len(teile) == 3 and teile[0] == "invoices" and teile[2] == "ack":
            r = ZUSTAND.finde(int(teile[1]))
            if not r:
                return self._json({"error": "not found"}, 404)
            ZUSTAND.quittiert.add(r["id"])
            return self._json({"invoice": {"id": r["id"], "ack": True}})
        self._json({"error": "not found"}, 404)


def starte(port: int = 0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    s = starte(int(sys.argv[1]) if len(sys.argv) > 1 else 8790)
    print(f"B2Brouter-Nachbildung auf http://127.0.0.1:{s.server_port} (Schlüssel {SCHLUESSEL})")
    threading.Event().wait()
