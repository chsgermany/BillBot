"""Abruf empfangener E-Rechnungen (Peppol, E-Mail …) über die B2Brouter-API.

B2Brouter ist ein Peppol Access Point. Jede Firma ist dort ein „Account“; als
Rechnungsprüfer führt ihr je Kunde einen Account unter eurer Gruppe. BillBot holt
für jeden Account die empfangenen Rechnungen ab:

  GET  /accounts                                   Accounts der Gruppe
  GET  /accounts/{account}/invoices?type=ReceivedInvoice   empfangene Rechnungen
  GET  /invoices/{id}/as/original                  Originaldatei (= rechtsgültige Rechnung)
  GET  /invoices/{id}/as/pdf.invoice               lesbare PDF-Ansicht (von B2Brouter erzeugt)
  POST /invoices/{id}/ack                          als abgeholt quittieren

Anmeldung mit dem Header X-B2B-API-Key. Produktiv und Sandbox: https://api.b2brouter.net
(Sandbox-Schlüssel beginnen mit test_), Staging: https://api-staging.b2brouter.net.
Die Antwortfelder sind nicht vollständig dokumentiert; dieses Modul liest sie tolerant.
"""
from __future__ import annotations

import json
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from ablage import sicherer_name


def ssl_kontext() -> ssl.SSLContext:
    """Zertifikate aus dem Betriebssystem (Schlüsselbund bzw. Windows-Zertifikatspeicher).

    Python von python.org bringt auf dem Mac keine Stammzertifikate mit; ohne diesen Kontext
    scheitert jede HTTPS-Verbindung mit CERTIFICATE_VERIFY_FAILED. Über den Systemspeicher
    funktionieren auch Firmen-Proxys, die HTTPS mit eigenem Zertifikat prüfen.
    """
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        pass
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()

STANDARD_URL = "https://api.b2brouter.net"
_ENDUNG = {"application/xml": ".xml", "text/xml": ".xml", "application/pdf": ".pdf",
           "application/json": ".json", "application/zip": ".zip"}


class B2BFehler(Exception):
    def __init__(self, text: str, status: int | None = None):
        super().__init__(text)
        self.status = status


class B2BAnmeldung(B2BFehler):
    """API-Schlüssel fehlt, ist falsch oder für die Umgebung nicht gültig."""


class Client:
    def __init__(self, api_key: str, basis_url: str = STANDARD_URL, version: str | None = None,
                 versuche: int = 5, wartezeit: float = 2.0, timeout: float = 60):
        self.api_key = api_key
        self.basis_url = (basis_url or STANDARD_URL).rstrip("/")
        self.version = version
        self.versuche = versuche
        self.wartezeit = wartezeit
        self.timeout = timeout
        self._ssl: ssl.SSLContext | None = None

    # -------------------------------------------------------------- HTTP
    def _anfrage(self, methode: str, pfad: str, parameter: dict | None = None, roh: bool = False,
                 inhalt: bytes | None = None, inhalt_typ: str | None = None):
        url = self.basis_url + pfad
        if parameter:
            url += "?" + urllib.parse.urlencode({k: v for k, v in parameter.items() if v is not None})
        kopf = {"X-B2B-API-Key": self.api_key, "accept": "*/*" if roh else "application/json",
                "User-Agent": "BillBot"}
        if self.version:
            kopf["X-B2B-API-Version"] = self.version
        daten = (inhalt if inhalt is not None else b"") if methode == "POST" else None
        if inhalt_typ:
            kopf["Content-Type"] = inhalt_typ
        if self._ssl is None and url.startswith("https:"):
            self._ssl = ssl_kontext()
        for versuch in range(1, self.versuche + 1):
            anfrage = urllib.request.Request(url, data=daten, headers=kopf, method=methode)
            try:
                with urllib.request.urlopen(anfrage, timeout=self.timeout, context=self._ssl) as antwort:
                    inhalt = antwort.read()
                    if roh:
                        return inhalt, dict(antwort.headers)
                    return json.loads(inhalt) if inhalt else {}
            except urllib.error.HTTPError as e:
                text = e.read()[:300].decode("utf-8", "replace")
                if e.code in (401, 403):
                    raise B2BAnmeldung(f"B2Brouter lehnt den API-Schlüssel ab (HTTP {e.code}). Prüfen, ob der "
                                       f"Schlüssel zur Umgebung passt ({self.basis_url}; Sandbox-Schlüssel "
                                       f"beginnen mit test_).", e.code)
                if e.code == 429 or e.code >= 500:
                    if versuch == self.versuche:
                        raise B2BFehler(f"B2Brouter antwortet mit HTTP {e.code} – später erneut versuchen", e.code)
                    warten = e.headers.get("Retry-After")
                    time.sleep(float(warten) if warten and warten.isdigit() else self.wartezeit * 2 ** (versuch - 1))
                    continue
                raise B2BFehler(f"B2Brouter: HTTP {e.code} bei {methode} {pfad}: {text}", e.code)
            except urllib.error.URLError as e:
                if isinstance(e.reason, ssl.SSLCertVerificationError):
                    raise B2BFehler(f"Zertifikat von {self.basis_url} wird nicht anerkannt ({e.reason.verify_message}). "
                                    "Paket truststore installieren (pip install -r requirements.txt, die Startskripte "
                                    "tun das automatisch) oder unter macOS einmal „Install Certificates.command“ im "
                                    "Python-Ordner ausführen.")
                if versuch == self.versuche:
                    raise B2BFehler(f"B2Brouter nicht erreichbar ({e.reason})")
                time.sleep(self.wartezeit * 2 ** (versuch - 1))
        raise B2BFehler("unerwartet")  # pragma: no cover

    def _seiten(self, pfad: str, schluessel: str, parameter: dict, limit: int = 100):
        offset = 0
        while True:
            antwort = self._anfrage("GET", pfad, dict(parameter, offset=offset, limit=limit))
            eintraege = antwort.get(schluessel) if isinstance(antwort, dict) else antwort
            eintraege = eintraege or []
            yield from eintraege
            gesamt = antwort.get("total_count") if isinstance(antwort, dict) else None
            offset += len(eintraege)
            if not eintraege or len(eintraege) < limit or (gesamt is not None and offset >= gesamt):
                return

    # -------------------------------------------------------------- Endpunkte
    def importieren(self, konto_id, inhalt: bytes, empfangen: bool = True) -> dict:
        """Rechnungsdatei (UBL/CII/XRechnung …) in einen Account importieren; empfangen=True legt sie als
        empfangene Rechnung an (issued=false), wie sie sonst über Peppol hereinkäme."""
        antwort = self._anfrage("POST", f"/accounts/{konto_id}/invoices/import",
                                {"issued": "false" if empfangen else "true", "send_after_import": "false"},
                                inhalt=inhalt, inhalt_typ="application/octet-stream")
        return (antwort.get("invoice") if isinstance(antwort, dict) and isinstance(antwort.get("invoice"), dict)
                else antwort) or {}

    def ist_test(self) -> bool:
        """Sandbox-/Staging-Schlüssel oder lokale Nachbildung – nur dort sind Testrechnungen erlaubt."""
        host = urllib.parse.urlparse(self.basis_url).hostname or ""
        return self.api_key.startswith(("test_", "stag_")) or host in ("127.0.0.1", "localhost", "::1")

    def konten(self) -> list[dict]:
        return list(self._seiten("/accounts", "accounts", {"query": "-status=9"}))

    def empfangene_rechnungen(self, konto_id, seit: datetime | None = None) -> list[dict]:
        parameter = {"type": "ReceivedInvoice"}
        if seit:
            parameter["date_from"] = seit.strftime("%Y-%m-%d")
        return list(self._seiten(f"/accounts/{urllib.parse.quote(str(konto_id))}/invoices", "invoices", parameter))

    def rechnung(self, rechnung_id) -> dict:
        antwort = self._anfrage("GET", f"/invoices/{rechnung_id}")
        return antwort.get("invoice", antwort) if isinstance(antwort, dict) else {}

    def datei(self, rechnung_id, art: str = "original") -> tuple[bytes, str]:
        """Lädt die Originaldatei (art='original') oder ein erzeugtes Format (z. B. 'pdf.invoice').
        Gibt Inhalt und vorgeschlagenen Dateinamen zurück."""
        inhalt, kopf = self._anfrage("GET", f"/invoices/{rechnung_id}/as/{art}", roh=True)
        kopf = {k.lower(): v for k, v in kopf.items()}
        name = None
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', kopf.get("content-disposition", ""))
        if m:
            name = urllib.parse.unquote(m.group(1))
        if not name:
            typ = kopf.get("content-type", "").split(";")[0].strip().lower()
            endung = _ENDUNG.get(typ) or (".xml" if inhalt.lstrip()[:1] == b"<" else
                                          ".pdf" if inhalt[:4] == b"%PDF" else ".bin")
            name = f"{art}{endung}"
        return inhalt, name

    def quittieren(self, rechnung_id) -> None:
        self._anfrage("POST", f"/invoices/{rechnung_id}/ack")


# ------------------------------------------------------------------ Hilfen
def _text(*werte) -> str | None:
    for w in werte:
        if w not in (None, ""):
            return str(w)
    return None


def kontakt(rechnung: dict) -> dict:
    k = rechnung.get("contact") or {}
    return k if isinstance(k, dict) else {}


def datum(rechnung: dict) -> datetime | None:
    wert = _text(rechnung.get("date"), rechnung.get("issue_date"))
    if not wert:
        return None
    try:
        return datetime.strptime(wert[:10], "%Y-%m-%d")
    except ValueError:
        return None


def konto_name(konto: dict) -> str:
    return _text(konto.get("name"), (konto.get("company") or {}).get("name") if isinstance(konto.get("company"), dict)
                 else None, konto.get("identifier"), konto.get("id")) or "unbekannt"


def konto_id(konto: dict, feld: str = "id") -> str:
    return _text(konto.get(feld), konto.get("id"), konto.get("identifier"))


def abrufen(client: Client, ablage, portal: str, konto: str, ordner: Path, log, seit: datetime | None = None,
            nur_konten: list | None = None, pdf_ansicht: bool = True, quittieren: bool = True,
            konto_feld: str = "id") -> int:
    """Holt alle neuen empfangenen Rechnungen aller (bzw. der genannten) B2Brouter-Accounts.
    Ablage: <ordner>/<Kunde>/<jahr>/. Gibt die Zahl neu abgelegter Dateien zurück."""
    neu = 0
    accounts = client.konten()
    if nur_konten:
        wahl = {str(x).strip().lower() for x in nur_konten}
        accounts = [a for a in accounts if konto_id(a, konto_feld).lower() in wahl or konto_name(a).lower() in wahl]
    log.info("%s: %d B2Brouter-Account(s)", portal, len(accounts))
    for acc in accounts:
        aid, kunde = konto_id(acc, konto_feld), konto_name(acc)
        if not aid:
            continue
        kunde_ordner = ordner / sicherer_name(kunde)
        rechnungen = client.empfangene_rechnungen(aid, seit)
        log.info("%s: %s – %d empfangene Rechnung(en)", portal, kunde, len(rechnungen))
        for r in rechnungen:
            rid = r.get("id")
            if rid is None:
                continue
            if ablage.status.hat_extern(portal, konto, f"{rid}"):
                if quittieren:
                    client.quittieren(rid)
                continue
            if not kontakt(r):
                r = {**r, **client.rechnung(rid)}       # Lieferant fehlt in der Liste: Einzelabruf
            k = kontakt(r)
            nummer = _text(r.get("number"), rid)
            meta = dict(extern_id=str(rid), kunde=kunde, kunde_id=aid,
                        kunde_ustid=_text(acc.get("tin_value")),
                        lieferant=_text(k.get("name"), k.get("legal_name")),
                        lieferant_ustid=_text(k.get("tin_value"), k.get("tin")),
                        rechnungsdatum=(datum(r).strftime("%Y-%m-%d") if datum(r) else None),
                        betrag=_text(r.get("total"), r.get("payable_amount")),
                        waehrung=_text(r.get("currency")), art="E-Rechnung")
            inhalt, name = client.datei(rid, "original")
            ziel = _ablegen(ablage, portal, konto, kunde_ordner, nummer, inhalt, name, datum(r), str(rid), meta)
            if ziel:
                neu += 1
                log.info("%s: %s %s (%s) -> %s", portal, kunde, nummer, meta["lieferant"] or "?", ziel)
            if pdf_ansicht:
                try:
                    inhalt, _ = client.datei(rid, "pdf.invoice")
                    pdf = _ablegen(ablage, portal, konto, kunde_ordner, nummer, inhalt, "ansicht.pdf",
                                   datum(r), f"{rid}:pdf", dict(meta, art="Ansicht"))
                    neu += 1 if pdf else 0
                except B2BFehler as e:
                    log.warning("%s: PDF-Ansicht für %s nicht verfügbar (%s)", portal, nummer, e)
            if quittieren:
                client.quittieren(rid)
    return neu


def _ablegen(ablage, portal, konto, ordner, nummer, inhalt, name, datum_, extern_id, meta):
    tmp = Path(tempfile.mkdtemp(prefix="b2b_")) / sicherer_name(name)
    tmp.write_bytes(inhalt)
    try:
        return ablage.uebernehmen(portal, konto, ordner, nummer, tmp, name, datum_, extern_id, meta)
    finally:
        try:
            tmp.parent.rmdir()
        except OSError:
            pass
