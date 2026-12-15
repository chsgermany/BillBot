"""KSeF (Krajowy System e-Faktur, Polen): Eingangsrechnungen über die KSeF-API 2.0 abrufen.

KSeF ist ein zentraler Speicher des polnischen Finanzministeriums. Jede Rechnung an die NIP
eines Kunden liegt dort; mit einem KSeF-Token des Kunden (Recht „InvoiceRead“) liest BillBot
die Eingangsrechnungen (Käufer = Podmiot 2 / Subject2) und legt das FA(3)-XML ab.

Ablauf (API 2.0):
  1. GET  /security/public-key-certificates     → Schlüssel für „KsefTokenEncryption“
  2. POST /auth/challenge                        → challenge, timestampMs
  3. POST /auth/ksef-token                       → RSA-OAEP(SHA-256) von "token|timestampMs"
  4. GET  /auth/{referenceNumber}                → warten bis status.code == 200
  5. POST /auth/token/redeem                     → accessToken, refreshToken
  6. POST /invoices/query/metadata               → Liste (Subject2, nach Datum der dauerhaften Speicherung)
  7. GET  /invoices/ksef/{ksefNumber}            → FA(3)-XML
"""
from __future__ import annotations

import base64
import json
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ablage import sicherer_name

UMGEBUNGEN = {
    "test": "https://api-test.ksef.mf.gov.pl/v2",
    "demo": "https://api-demo.ksef.mf.gov.pl/v2",
    "produktion": "https://api.ksef.mf.gov.pl/v2",
}
MAX_TAGE = 90            # KSeF erlaubt höchstens 100 Tage je Abfrage
SEITE = 100
STANDARD_TAGE = 30       # erster Abruf ohne --seit-tagen


class KsefFehler(Exception):
    pass


class KsefAnmeldung(KsefFehler):
    """Token, NIP oder Berechtigung passen nicht (Konfiguration, kein Wiederholen)."""


def ssl_kontext():
    from b2brouter import ssl_kontext as k
    return k()


def basis_url(umgebung: str | None, basis: str | None = None) -> str:
    if basis:
        return basis.rstrip("/")
    try:
        return UMGEBUNGEN[(umgebung or "produktion").lower()]
    except KeyError:
        raise KsefFehler(f"Unbekannte KSeF-Umgebung '{umgebung}' (test, demo oder produktion)")


def token_verschluesseln(token: str, zeit_ms: int, zertifikat_b64: str) -> str:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError as e:  # pragma: no cover
        raise KsefFehler("Für KSeF fehlt das Paket cryptography (pip install -r requirements.txt)") from e
    schluessel = x509.load_der_x509_certificate(base64.b64decode(zertifikat_b64)).public_key()
    geheim = schluessel.encrypt(f"{token}|{zeit_ms}".encode(),
                                padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),
                                             algorithm=hashes.SHA256(), label=None))
    return base64.b64encode(geheim).decode()


class Client:
    def __init__(self, nip: str, token: str, basis: str, versuche: int = 5, wartezeit: float = 2.0,
                 timeout: float = 60.0, warte_anmeldung_s: float = 60.0):
        nip = "".join(ch for ch in str(nip or "") if ch.isdigit())
        if len(nip) != 10:
            raise KsefAnmeldung("NIP fehlt oder ist ungültig (10 Ziffern, z. B. 5261040828)")
        if not token:
            raise KsefAnmeldung("KSeF-Token fehlt")
        self.nip, self.token, self.basis = nip, token, basis.rstrip("/")
        self.versuche, self.wartezeit, self.timeout = versuche, wartezeit, timeout
        self.warte_anmeldung_s = warte_anmeldung_s
        self._ssl = ssl_kontext() if self.basis.startswith("https:") else None
        self._zugriff: str | None = None
        self._erneuern: str | None = None

    # ------------------------------------------------------------------ HTTP
    def _anfrage(self, methode: str, pfad: str, daten=None, parameter: dict | None = None,
                 traeger: str | None = None, roh: bool = False, ohne_anmeldung: bool = False):
        url = self.basis + pfad + ("?" + urllib.parse.urlencode(parameter) if parameter else "")
        for versuch in range(1, self.versuche + 1):
            kopf = {"Accept": "application/xml, application/json" if roh else "application/json",
                    "User-Agent": "BillBot"}
            schluessel = traeger or (None if ohne_anmeldung else self._zugriff)
            if schluessel:
                kopf["Authorization"] = f"Bearer {schluessel}"
            inhalt = None
            if daten is not None:
                inhalt = json.dumps(daten).encode()
                kopf["Content-Type"] = "application/json"
            elif methode == "POST":
                inhalt = b""
            anfrage = urllib.request.Request(url, data=inhalt, headers=kopf, method=methode)
            try:
                with urllib.request.urlopen(anfrage, timeout=self.timeout, context=self._ssl) as antwort:
                    rohdaten = antwort.read()
                    if roh:
                        return rohdaten
                    return json.loads(rohdaten) if rohdaten.strip() else {}
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")[:500]
                if e.code == 401 and self._erneuern and not traeger and not ohne_anmeldung and versuch == 1:
                    self._auffrischen()
                    continue
                if e.code in (401, 403):
                    raise KsefAnmeldung(f"KSeF lehnt den Zugriff ab ({e.code}): {_fehlertext(text)}. "
                                        "Token und NIP prüfen; der Token braucht das Recht InvoiceRead.")
                if e.code == 429 or e.code >= 500:
                    if versuch == self.versuche:
                        raise KsefFehler(f"KSeF antwortet nicht ({e.code}) nach {versuch} Versuchen")
                    time.sleep(_warten(e.headers.get("Retry-After"), self.wartezeit * 2 ** (versuch - 1)))
                    continue
                raise KsefFehler(f"KSeF {methode} {pfad}: {e.code} {_fehlertext(text)}")
            except urllib.error.URLError as e:
                if isinstance(e.reason, ssl.SSLCertVerificationError):
                    raise KsefFehler(f"Zertifikat von {self.basis} wird nicht anerkannt ({e.reason.verify_message})")
                if versuch == self.versuche:
                    raise KsefFehler(f"KSeF nicht erreichbar ({e.reason})")
                time.sleep(self.wartezeit * 2 ** (versuch - 1))
        raise KsefFehler("KSeF: keine Antwort")

    # ------------------------------------------------------------ Anmeldung
    def anmelden(self) -> None:
        zertifikate = self._anfrage("GET", "/security/public-key-certificates", ohne_anmeldung=True)
        if isinstance(zertifikate, dict):
            zertifikate = zertifikate.get("certificates") or []
        jetzt = datetime.now(timezone.utc)
        passend = [z for z in zertifikate if "KsefTokenEncryption" in (z.get("usage") or [])
                   and _zeit(z.get("validTo"), jetzt + timedelta(days=1)) > jetzt]
        if not passend:
            raise KsefFehler("KSeF liefert keinen Schlüssel zur Token-Verschlüsselung")
        zert = passend[0]
        frage = self._anfrage("POST", "/auth/challenge", ohne_anmeldung=True)
        zeit_ms = frage.get("timestampMs") or int(_zeit(frage.get("timestamp"), jetzt).timestamp() * 1000)
        koerper = {"challenge": frage["challenge"],
                   "contextIdentifier": {"type": "Nip", "value": self.nip},
                   "encryptedToken": token_verschluesseln(self.token, zeit_ms, zert["certificate"])}
        if zert.get("publicKeyId"):
            koerper["publicKeyId"] = zert["publicKeyId"]
        start = self._anfrage("POST", "/auth/ksef-token", koerper, ohne_anmeldung=True)
        vorgang = start["authenticationToken"]["token"]
        ende = time.monotonic() + self.warte_anmeldung_s
        while True:
            st = (self._anfrage("GET", f"/auth/{start['referenceNumber']}", traeger=vorgang).get("status") or {})
            code = st.get("code")
            if code == 200:
                break
            if code != 100:
                details = "; ".join(st.get("details") or [])
                raise KsefAnmeldung(f"KSeF-Anmeldung abgelehnt ({code}: {st.get('description', '')}"
                                    f"{' – ' + details if details else ''})")
            if time.monotonic() > ende:
                raise KsefFehler("KSeF-Anmeldung dauert zu lange")
            time.sleep(1)
        paar = self._anfrage("POST", "/auth/token/redeem", traeger=vorgang)
        self._zugriff = paar["accessToken"]["token"]
        self._erneuern = (paar.get("refreshToken") or {}).get("token")

    def _auffrischen(self) -> None:
        neu = self._anfrage("POST", "/auth/token/refresh", traeger=self._erneuern)
        self._zugriff = neu["accessToken"]["token"]

    # -------------------------------------------------------------- Abfragen
    def eingangsrechnungen(self, von: datetime, bis: datetime | None = None):
        """Metadaten aller Rechnungen, bei denen die NIP Käufer ist (Subject2), sortiert nach
        Datum der dauerhaften Speicherung. Zerlegt lange Zeiträume und große Ergebnisse."""
        bis = bis or datetime.now(timezone.utc)
        start = von
        while start < bis:
            ende = min(start + timedelta(days=MAX_TAGE), bis)
            letzter = None
            seite = 0
            while True:
                antwort = self._anfrage(
                    "POST", "/invoices/query/metadata",
                    {"subjectType": "Subject2",
                     "dateRange": {"dateType": "PermanentStorage", "from": _iso(start), "to": _iso(ende),
                                   "restrictToPermanentStorageHwmDate": True}},
                    {"pageOffset": seite, "pageSize": SEITE, "sortOrder": "Asc"})
                for r in antwort.get("invoices") or []:
                    letzter = r.get("permanentStorageDate") or letzter
                    yield r
                if antwort.get("isTruncated") and letzter:
                    # Obergrenze von 10 000 Treffern erreicht: ab der letzten Rechnung neu fragen
                    start = _zeit(letzter, start)
                    seite = 0
                    letzter = None
                    continue
                if not antwort.get("hasMore"):
                    break
                seite += 1
            start = ende

    def rechnung(self, ksef_nummer: str) -> bytes:
        return self._anfrage("GET", f"/invoices/ksef/{urllib.parse.quote(ksef_nummer)}", roh=True)


# --------------------------------------------------------------------------- Abruf
def abrufen(client: Client, ablage, portal: str, konto: str, ordner: Path, log, seit: date | None,
            nur_lieferanten: list[str] | None = None, je_lieferant: bool = True) -> int:
    """Holt alle neuen Eingangsrechnungen und legt sie ab:
    <ordner>/<Lieferant>/<jahr>/<Rechnungsnummer>_<KSeF-Nummer>.xml"""
    von = (datetime.combine(seit, datetime.min.time(), tzinfo=timezone.utc) if seit
           else datetime.now(timezone.utc) - timedelta(days=STANDARD_TAGE))
    erlaubt = {"".join(c for c in str(n) if c.isdigit()) for n in nur_lieferanten or []} or None
    client.anmelden()
    log.info("%s: bei KSeF angemeldet (NIP %s), Eingangsrechnungen ab %s", _kennung(portal, konto),
             client.nip, von.date().isoformat())
    neu = gesehen = 0
    for m in client.eingangsrechnungen(von):
        gesehen += 1
        nr_ksef = m.get("ksefNumber")
        if not nr_ksef or ablage.status.hat_extern(portal, konto, nr_ksef):
            continue
        verkaeufer = m.get("seller") or {}
        if erlaubt is not None and verkaeufer.get("nip") not in erlaubt:
            continue
        inhalt = client.rechnung(nr_ksef)
        lieferant = verkaeufer.get("name") or f"NIP {verkaeufer.get('nip', '?')}"
        ziel = ordner / sicherer_name(lieferant) if je_lieferant else ordner
        kaeufer = m.get("buyer") or {}
        datum_ = _datum(m.get("issueDate"))
        meta = dict(extern_id=nr_ksef, kunde=kaeufer.get("name"),
                    kunde_id=(kaeufer.get("identifier") or {}).get("value") or client.nip,
                    lieferant=lieferant, lieferant_ustid=verkaeufer.get("nip"),
                    rechnungsdatum=m.get("issueDate"), betrag=m.get("grossAmount"),
                    waehrung=m.get("currency"), art="KSeF " + _formular(m))
        nummer = m.get("invoiceNumber") or nr_ksef
        tmp = Path(tempfile.mkdtemp(prefix="ksef_")) / sicherer_name(f"{nr_ksef}.xml")
        tmp.write_bytes(inhalt)
        try:
            pfad = ablage.uebernehmen(portal, konto, ziel, nummer, tmp, tmp.name, datum_, nr_ksef, meta)
        finally:
            try:
                tmp.parent.rmdir()
            except OSError:
                pass
        if pfad:
            neu += 1
            log.info("%s: %s %s (%s) → %s", _kennung(portal, konto), nummer, nr_ksef, lieferant, pfad.name)
    log.info("%s: %d Rechnung(en) in KSeF gefunden, %d neu", _kennung(portal, konto), gesehen, neu)
    return neu


# ------------------------------------------------------------------------- Hilfen
def _kennung(portal, konto):
    return portal if konto == "standard" else f"{portal}:{konto}"


def _formular(m: dict) -> str:
    f = m.get("formCode") or {}
    return f.get("value") or "FA(3)"


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zeit(text, ersatz: datetime) -> datetime:
    if not text:
        return ersatz
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return ersatz


def _datum(text) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text)[:10]) if text else None
    except ValueError:
        return None


def _warten(retry_after, standard: float) -> float:
    try:
        return min(float(retry_after), 120.0)
    except (TypeError, ValueError):
        return standard


def _fehlertext(text: str) -> str:
    try:
        j = json.loads(text)
    except ValueError:
        return text.strip()[:200]
    teile = []
    for d in (j.get("exception") or {}).get("exceptionDetailList") or []:
        teile.append(f"{d.get('exceptionCode')}: {d.get('exceptionDescription')}")
    return "; ".join(teile) or text.strip()[:200]
