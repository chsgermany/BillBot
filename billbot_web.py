#!/usr/bin/env python3
"""BillBot – Web-Oberfläche.

Lokaler Webserver (nur 127.0.0.1) über billbot.py: zeigt die Portale, startet
Abrufe, zeigt das Protokoll live und listet die abgelegten Rechnungen.
billbot.py bleibt das Werkzeug, das die Arbeit macht; die Oberfläche startet es
als eigenen Prozess (immer nur einen gleichzeitig).

  python billbot_web.py            Oberfläche mit portale.yaml, öffnet den Browser
  python billbot_web.py --demo     Oberfläche mit dem eingebauten Test-Portal
  python billbot_web.py --port 8770 --ohne-browser
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import yaml

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

import b2brouter  # noqa: E402
import billbot  # noqa: E402
import konten  # noqa: E402
import lokal  # noqa: E402
import zugang  # noqa: E402
from ablage import Status, sicherer_name  # noqa: E402
from billbot import KonfigFehler, lade_env_datei, lade_konfig  # noqa: E402

NAMEN = {
    "ups": "UPS",
    "dhl_express": "DHL Express",
    "dhl_paket": "DHL Paket",
    "dhl_freight": "DHL Freight",
    "fedex": "FedEx",
    "dachser": "DACHSER",
    "dpd": "DPD",
    "gls": "GLS",
    "dsv": "DSV",
    "b2brouter": "E-Rechnungen (B2Brouter)",
    "ksef": "KSeF (Polen)",
    "demo": "Test-Portal",
}
AKTIONEN = {"abrufen", "anmelden", "manuell", "aufzeichnen", "nachholen", "testrechnung"}
MAX_TESTDATEI = 20 * 1024 * 1024
CODES = {0: "ok", 1: "fehler", 2: "konfiguration", 3: "anmeldung", 4: "gesperrt", -1: "abgebrochen"}


class Lauf:
    """Ein laufender oder beendeter billbot.py-Prozess mit Protokollzeilen."""

    def __init__(self, nr: int, aktion: str, portal: str | None, befehl: list[str]):
        self.nr, self.aktion, self.portal, self.befehl = nr, aktion, portal, befehl
        self.start = time.time()
        self.ende: float | None = None
        self.code: int | None = None
        self.zeilen: deque[tuple[int, str]] = deque(maxlen=3000)
        self.zaehler = 0
        self.proc: subprocess.Popen | None = None
        self.abgebrochen = False

    def info(self) -> dict:
        return {
            "nr": self.nr, "aktion": self.aktion, "portal": self.portal,
            "start": datetime.fromtimestamp(self.start).isoformat(timespec="seconds"),
            "dauer_s": round((self.ende or time.time()) - self.start, 1),
            "laeuft": self.code is None,
            "code": self.code,
            "ergebnis": None if self.code is None else CODES.get(self.code, "fehler"),
        }


class BillBotWeb:
    def __init__(self, konfig_datei: Path, demo: bool):
        self.konfig_datei = konfig_datei
        self.demo = demo
        self.sperre = threading.Lock()
        self.lauf: Lauf | None = None
        self.lauf_nr = 0
        lade_env_datei(konfig_datei.resolve().parent / ".env")
        self.konfig = lade_konfig(konfig_datei)
        self._stand = self._konfig_stand()
        self.konfig_fehler: str | None = None
        self.verlauf_datei = self.konfig["ablage_ordner"] / "laeufe.json"
        self._statusdatei_umstellen()

    def _konfig_stand(self) -> tuple:
        stand = []
        for d in (self.konfig_datei, self.konfig.get("lokal_datei")):
            try:
                stand.append(d.stat().st_mtime_ns if d else None)
            except OSError:
                stand.append(None)
        return tuple(stand)

    def konfig_aktualisieren(self) -> None:
        """Liest portale.yaml und portale.lokal.yaml neu, wenn sie sich geändert haben
        (z. B. neues Portal nach einem Update) – ohne Neustart der Oberfläche."""
        stand = self._konfig_stand()
        if stand == self._stand:
            return
        try:
            neu = lade_konfig(self.konfig_datei)
        except (KonfigFehler, yaml.YAMLError) as e:
            self.konfig_fehler = str(e)       # alte Fassung bleibt aktiv
            self._stand = stand
            return
        with self.sperre:
            self.konfig = neu
            self.konfig_fehler = None
            self._stand = self._konfig_stand()

    def _statusdatei_umstellen(self) -> None:
        """Bringt eine Statusdatei aus einer älteren Fassung auf den neuen Aufbau (Spalte konto)."""
        pfad = self.konfig["ablage_ordner"] / "abruf_status.db"
        if pfad.exists():
            Status(pfad).schliessen()

    # ------------------------------------------------------------ Daten
    def verlauf(self) -> list[dict]:
        try:
            return json.loads(self.verlauf_datei.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _verlauf_speichern(self, eintrag: dict):
        v = [eintrag] + self.verlauf()
        self.verlauf_datei.parent.mkdir(parents=True, exist_ok=True)
        self.verlauf_datei.write_text(json.dumps(v[:200], ensure_ascii=False, indent=1), encoding="utf-8")

    def _db(self) -> sqlite3.Connection | None:
        pfad = self.konfig["ablage_ordner"] / "abruf_status.db"
        if not pfad.exists():
            return None
        con = sqlite3.connect(f"file:{pfad}?mode=ro", uri=True)
        if "konto" not in {r[1] for r in con.execute("PRAGMA table_info(geladen)")}:
            # Datei wurde nach dem Start durch eine alte ersetzt: umstellen und neu öffnen
            con.close()
            self._statusdatei_umstellen()
            con = sqlite3.connect(f"file:{pfad}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con

    def status(self) -> dict:
        lp2_aktiv = bool(self.konfig["lp2"].get("aktiv"))
        zahlen: dict[tuple[str, str], dict] = {}
        kunden_zahlen: dict[tuple[str, str], dict] = {}
        con = self._db()
        if con:
            try:
                for r in con.execute(
                        "SELECT portal, konto, COUNT(*) n, COUNT(DISTINCT rechnungsnr) r, MAX(geladen_am) zuletzt,"
                        " SUM(CASE WHEN lp2_ok=0 THEN 1 ELSE 0 END) offen FROM geladen GROUP BY portal, konto"):
                    zahlen[(r["portal"], r["konto"])] = dict(
                        dateien=r["n"], rechnungen=r["r"], zuletzt=r["zuletzt"],
                        lp2_offen=r["offen"] if lp2_aktiv else 0)
                # E-Rechnungen: Aufteilung nach Kunde (aus den Metadaten der Rechnung)
                api_portale = [k for k, pk in self.konfig["portale"].items() if pk.get("art") == "b2brouter"]
                if api_portale and "meta" in self._spalten(con):
                    for r in con.execute(
                            f"SELECT portal, konto, rechnungsnr, geladen_am, lp2_ok, meta FROM geladen WHERE portal IN"
                            f" ({','.join('?' * len(api_portale))}) AND meta IS NOT NULL", api_portale):
                        name = _kunde_aus_meta(r["meta"])
                        if not name:
                            continue
                        e = kunden_zahlen.setdefault((r["portal"], r["konto"]), {}).setdefault(
                            name, dict(name=name, nummern=set(), lp2_offen=0, zuletzt=None))
                        e["nummern"].add(r["rechnungsnr"])
                        if lp2_aktiv and not r["lp2_ok"]:
                            e["lp2_offen"] += 1
                        e["zuletzt"] = max(filter(None, (e["zuletzt"], r["geladen_am"])), default=None)
            finally:
                con.close()
        verlauf = self.verlauf()
        leer = dict(dateien=0, rechnungen=0, zuletzt=None, lp2_offen=0)
        portale, lp2_offen = [], 0
        for key, pk in self.konfig["portale"].items():
            kontenliste = []
            for k in konten.liste(self.konfig, key):
                kennung = key if k["id"] == konten.STANDARD else f"{key}:{k['id']}"
                letzter = next((v for v in verlauf if v.get("aktion") == "abrufen"
                                and v.get("portal") in (kennung, f"{key}:{k['id']}", key, "alle")), None)
                zugaenge = zugang.uebersicht(pk, key, k["id"])
                z = zahlen.get((key, k["id"]), leer)
                lp2_offen += z["lp2_offen"]
                kontenliste.append(dict(
                    id=k["id"], name=k["name"], aktiv=k["aktiv"], virtuell=k["virtuell"], kennung=f"{key}:{k['id']}",
                    kunde=k.get("kunde"),
                    kunden=sorted(({"name": e["name"], "rechnungen": len(e["nummern"]), "lp2_offen": e["lp2_offen"],
                                    "zuletzt": e["zuletzt"]} for e in kunden_zahlen.get((key, k["id"]), {}).values()),
                                  key=lambda e: e["name"].lower()),
                    ordner=str(konten.ablage_ordner(self.konfig, key, k)), ordner_eigen=bool(k["ordner"]),
                    zugang_noetig=bool(zugaenge), zugang_fehlt=any(x["quelle"] is None for x in zugaenge),
                    benutzer=next((x["wert"] for x in zugaenge if x["art"] == "benutzer"), None),
                    letzter_lauf=letzter, **z))
            letzter = next((v for v in verlauf if v.get("aktion") == "abrufen"
                            and str(v.get("portal", "")).split(":")[0] in (key, "alle")), None)
            portale.append(dict(
                key=key, name=NAMEN.get(key, key), aktiv=pk.get("aktiv", True), art=pk.get("art", "browser"),
                quelle=pk.get("quelle", key.upper()), start_url=pk.get("start_url"),
                start_url_vorgabe=pk.get("start_url_vorgabe"),
                start_url_geaendert=bool(pk.get("start_url_vorgabe")) and pk.get("start_url") != pk.get("start_url_vorgabe"),
                konten=kontenliste, letzter_lauf=letzter,
                rechnungen=sum(k["rechnungen"] for k in kontenliste),
                dateien=sum(k["dateien"] for k in kontenliste),
                lp2_offen=sum(k["lp2_offen"] for k in kontenliste)))
        with self.sperre:
            lauf = self.lauf.info() if self.lauf else None
        return dict(demo=self.demo, portale=portale, konfig_fehler=self.konfig_fehler, tresor=zugang.tresor_name(), lauf=lauf, lp2_aktiv=lp2_aktiv,
                    lp2_offen=lp2_offen, ablage=str(self.konfig["ablage_ordner"]), verlauf=verlauf[:15])

    @staticmethod
    def _spalten(con: sqlite3.Connection) -> set[str]:
        return {r[1] for r in con.execute("PRAGMA table_info(geladen)")}

    def kunde_von(self) -> dict[tuple[str, str], str | None]:
        """Kunde je Konto für die Ansicht nach Kunden: eingetragener Kunde, sonst Name des Kontos."""
        # Das Standardkonto bekommt nie über seinen Namen einen Kunden, nur über das Feld „Kunde“
        return {(p_, k["id"]): k.get("kunde") or (None if k["virtuell"] or k["id"] == konten.STANDARD else k["name"])
                for p_ in self.konfig["portale"] for k in konten.liste(self.konfig, p_)}

    def rechnungen(self, q: str = "", portal: str = "", nur_lp2_offen: bool = False, limit: int = 500,
                   kunde: str = "") -> list[dict]:
        con = self._db()
        if not con:
            return []
        meta = "meta" if "meta" in self._spalten(con) else "NULL meta"
        sql = (f"SELECT rowid id, portal, konto, rechnungsnr, datei, geladen_am, lp2_ok, lp2_fehler, {meta}"
               " FROM geladen WHERE 1=1")
        werte: list = []
        if q:
            sql += " AND (rechnungsnr LIKE ? OR datei LIKE ?)"
            werte += [f"%{q}%", f"%{q}%"]
        if portal:
            p_, _, k_ = portal.partition(":")
            sql += " AND portal=?"
            werte.append(p_)
            if k_:
                sql += " AND konto=?"
                werte.append(k_)
        if nur_lp2_offen:
            sql += " AND lp2_ok=0"
        sql += " ORDER BY geladen_am DESC, rechnungsnr DESC"
        grenze = min(max(limit, 1), 2000)
        if not kunde:
            sql += " LIMIT ?"
            werte.append(grenze)
        namen = {(p_, k["id"]): k["name"] for p_ in self.konfig["portale"] for k in konten.liste(self.konfig, p_)}
        kunden = self.kunde_von()
        gesucht = kunde.strip().casefold()
        try:
            ergebnis = []
            for r in con.execute(sql, werte):
                k_name = _kunde_aus_meta(r["meta"]) or kunden.get((r["portal"], r["konto"]))
                if gesucht and (gesucht == "-" and k_name or gesucht != "-" and (k_name or "").casefold() != gesucht):
                    continue
                p = Path(r["datei"])
                ergebnis.append(dict(kunde=k_name,
                    id=r["id"], portal=r["portal"], name=NAMEN.get(r["portal"], r["portal"]),
                    konto=r["konto"], konto_name=namen.get((r["portal"], r["konto"]), r["konto"]),
                    rechnungsnr=r["rechnungsnr"], datei=p.name, typ=p.suffix.lstrip(".").upper(),
                    geladen_am=r["geladen_am"], vorhanden=p.exists(),
                    lp2=("aus" if not self.konfig["lp2"].get("aktiv") else ("ok" if r["lp2_ok"] else "offen")),
                    lp2_fehler=r["lp2_fehler"]))
                if len(ergebnis) >= grenze:
                    break
            return ergebnis
        finally:
            con.close()

    def datei(self, nr: int) -> Path | None:
        con = self._db()
        if not con:
            return None
        try:
            r = con.execute("SELECT datei FROM geladen WHERE rowid=?", (nr,)).fetchone()
        finally:
            con.close()
        if not r:
            return None
        p = Path(r["datei"]).resolve()
        # nur Dateien aus der Ablage bzw. den Ordnern der Konten ausliefern
        erlaubt = {o.resolve() for o in konten.alle_ordner(self.konfig)}
        if not p.is_file() or not any(o in p.parents for o in erlaubt):
            return None
        return p

    # ------------------------------------------------------------ Portaladresse
    def portal_url_setzen(self, portal: str, url: str | None) -> dict:
        if self.demo:
            raise ValueError("In der Demo lässt sich die Adresse nicht ändern")
        neu = lokal.setze_start_url(self.konfig, portal, url)
        pk = self.konfig["portale"][portal]
        return dict(portal=portal, start_url=neu, start_url_vorgabe=pk.get("start_url_vorgabe"),
                    start_url_geaendert=neu != pk.get("start_url_vorgabe"))

    # ------------------------------------------------------------ Konten
    def _portal(self, portal: str) -> dict:
        if portal not in self.konfig["portale"]:
            raise ValueError("Portal unbekannt")
        return self.konfig["portale"][portal]

    def konto_lesen(self, portal: str, konto_id: str | None) -> dict:
        pk = self._portal(portal)
        k = konten.finden(self.konfig, portal, konto_id) if konto_id else None
        if konto_id and not k:
            raise ValueError("Konto nicht gefunden")
        # Für ein neues Konto zeigt die Oberfläche den vorgeschlagenen Ordner an
        vorgabe = str(self.konfig["ablage_ordner"] / portal / ("<konto>" if not k or k["id"] != konten.STANDARD else ""))
        return dict(portal=portal, tresor=zugang.tresor_name(), konto=k,
                    ordner=str(konten.ablage_ordner(self.konfig, portal, k)) if k else None,
                    ordner_vorgabe=vorgabe.rstrip("\\/"),
                    felder=zugang.uebersicht(pk, portal, k["id"]) if k else
                    [dict(name=n, art="passwort" if zugang.ist_passwort(n) else "benutzer", quelle=None, wert=None)
                     for n in zugang.variablen(pk)])

    def konto_speichern(self, portal: str, konto_id: str | None, name: str, ordner: str | None,
                        aktiv: bool, werte: dict | None, kunde: str | None = None) -> dict:
        pk = self._portal(portal)
        werte = werte or {}
        erlaubt = set(zugang.variablen(pk))
        if not isinstance(werte, dict) or not set(werte) <= erlaubt:
            raise ValueError("Unbekanntes Feld")
        if any(isinstance(v, str) and v.strip() for v in werte.values()) and not zugang.tresor_name():
            raise RuntimeError("Kein Passwortspeicher verfügbar – Zugangsdaten bitte in .env eintragen")
        # Ordner vor dem Speichern prüfen
        probe = dict(id=konto_id or "neu", ordner=(ordner or "").strip() or None)
        if probe["ordner"] or konto_id:
            fehler = konten.ordner_pruefen(self.konfig, portal, probe if probe["ordner"] else
                                           konten.finden(self.konfig, portal, konto_id) or probe)
            if fehler:
                raise ValueError(fehler)
        k = konten.speichern(self.konfig, portal, konto_id, name, ordner, aktiv,
                             None if pk.get("art") == "b2brouter" else kunde)
        for n, wert in werte.items():
            if isinstance(wert, str) and wert.strip():
                zugang.speichern(n, wert if zugang.ist_passwort(n) else wert.strip(), portal, k["id"])
        return self.konto_lesen(portal, k["id"])

    def konto_entfernen(self, portal: str, konto_id: str) -> dict:
        pk = self._portal(portal)
        if not konten.finden(self.konfig, portal, konto_id):
            raise ValueError("Konto nicht gefunden")
        for n in zugang.variablen(pk):
            zugang.loeschen(n, portal, konto_id)
        konten.entfernen(self.konfig, portal, konto_id)
        return dict(portal=portal, entfernt=konto_id)

    # ------------------------------------------------------------ Testrechnungen (B2Brouter-Sandbox)
    def _api_ziel(self, portal: str, konto: str):
        if self.demo:
            raise ValueError("In der Demo gibt es keine Testrechnungen")
        pk = self._portal(portal)
        if pk.get("art") != "b2brouter":
            raise ValueError("Testrechnungen gibt es nur für E-Rechnungen (B2Brouter)")
        try:
            return billbot.ziele_waehlen(self.konfig, f"{portal}:{konto or konten.STANDARD}", nur_aktive=False)[0]
        except (billbot.KonfigFehler, IndexError) as e:
            raise ValueError(str(e) or "Konto nicht gefunden")

    def b2b_kunden(self, portal: str, konto: str) -> dict:
        """Accounts (Kunden) im B2Brouter-Zugang, für die Auswahl beim Einspielen."""
        z = self._api_ziel(portal, konto)
        try:
            client = billbot.api_client(self.konfig, z)
            if not client.ist_test():
                return dict(test=False, kunden=[])
            kunden = [dict(id=b2brouter.konto_id(a, "id"), name=b2brouter.konto_name(a)) for a in client.konten()]
        except (billbot.KonfigFehler, b2brouter.B2BFehler) as e:
            raise ValueError(str(e))
        return dict(test=True, kunden=sorted(kunden, key=lambda k: k["name"].casefold()))

    def testrechnung_starten(self, portal: str, konto: str, kunde: str, name: str, inhalt: bytes) -> dict:
        z = self._api_ziel(portal, konto)
        if not inhalt:
            raise ValueError("Keine Datei erhalten")
        if len(inhalt) > MAX_TESTDATEI:
            raise ValueError("Datei zu groß (höchstens 20 MB)")
        if not kunde:
            raise ValueError("Bitte einen Kunden wählen")
        ordner = self.konfig["ablage_ordner"] / "_testrechnungen"
        ordner.mkdir(parents=True, exist_ok=True)
        datei = ordner / f"{datetime.now():%Y%m%d-%H%M%S}_{sicherer_name(Path(name or 'rechnung.xml').name)}"
        datei.write_bytes(inhalt)
        return self.starten("testrechnung", z.kennung if ":" in z.kennung else f"{z.portal}:{z.konto_id}",
                            False, None, extra=["--datei", str(datei), "--kunde", kunde])

    # ------------------------------------------------------------ Läufe
    def starten(self, aktion: str, portal: str | None, sichtbar: bool, seit_tagen: int | None,
                extra: list[str] | None = None) -> dict:
        if aktion not in AKTIONEN or (aktion == "testrechnung") != (extra is not None):
            raise ValueError(f"Unbekannte Aktion {aktion}")
        if aktion != "nachholen":
            if not portal:
                raise ValueError("Bitte ein Portal wählen")
            if portal == "alle" and aktion != "abrufen":
                raise ValueError("„Alle“ gibt es nur beim Abrufen")
            try:
                ziele = billbot.ziele_waehlen(self.konfig, portal, nur_aktive=False)
                if not ziele:
                    raise ValueError("Kein Konto gefunden")
            except billbot.KonfigFehler as e:
                raise ValueError(str(e))
            if aktion not in ("abrufen", "testrechnung") and any(billbot.ist_api_portal(self.konfig["portale"][z.portal]) for z in ziele):
                raise ValueError("Dieses Portal wird über die API abgerufen – dafür braucht es keinen Browser")
        befehl = [sys.executable, "-u", str(HIER / "billbot.py")]
        if self.demo:
            if aktion != "abrufen":
                raise ValueError("In der Demo gibt es nur das Abrufen")
            befehl += ["--demo", "--abrufen", portal]
        else:
            befehl += ["--konfig", str(self.konfig_datei)]
            befehl += ["--nachholen"] if aktion == "nachholen" else [f"--{aktion}", portal]
            befehl += extra or []
        if sichtbar and aktion == "abrufen":
            befehl.append("--sichtbar")
        if seit_tagen and aktion == "abrufen" and not self.demo:
            befehl += ["--seit-tagen", str(int(seit_tagen))]
        with self.sperre:
            if self.lauf and self.lauf.code is None:
                raise RuntimeError("Es läuft schon ein Vorgang")
            self.lauf_nr += 1
            lauf = Lauf(self.lauf_nr, aktion, portal, befehl)
            umgebung = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            lauf.proc = subprocess.Popen(
                befehl, cwd=str(HIER), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, env=umgebung, text=True, encoding="utf-8", errors="replace", bufsize=1)
            self.lauf = lauf
        threading.Thread(target=self._mitlesen, args=(lauf,), daemon=True).start()
        return lauf.info()

    def _mitlesen(self, lauf: Lauf):
        assert lauf.proc and lauf.proc.stdout
        for zeile in lauf.proc.stdout:
            zeile = zeile.rstrip("\n")
            if "[agent-proxy]" in zeile:
                continue
            with self.sperre:
                lauf.zaehler += 1
                lauf.zeilen.append((lauf.zaehler, zeile))
        code = lauf.proc.wait()
        with self.sperre:
            lauf.code = -1 if lauf.abgebrochen else code
            lauf.ende = time.time()
            info = lauf.info()
        self._verlauf_speichern({k: info[k] for k in ("nr", "aktion", "portal", "start", "dauer_s", "code", "ergebnis")})

    def stoppen(self) -> bool:
        with self.sperre:
            lauf = self.lauf
            if not lauf or lauf.code is not None or not lauf.proc:
                return False
            lauf.abgebrochen = True
            lauf.proc.terminate()
        return True

    def protokoll(self, ab: int) -> dict:
        with self.sperre:
            if not self.lauf:
                return dict(lauf=None, zeilen=[], bis=0)
            zeilen = [{"n": n, "t": t} for n, t in self.lauf.zeilen if n > ab]
            return dict(lauf=self.lauf.info(), zeilen=zeilen, bis=self.lauf.zaehler)


def _kunde_aus_meta(meta: str | None) -> str | None:
    if not meta:
        return None
    try:
        wert = json.loads(meta).get("kunde")
    except (ValueError, AttributeError):
        return None
    return str(wert).strip() or None if wert else None


def handler_fuer(app: BillBotWeb):
    index = (HIER / "web" / "index.html")

    class Handler(BaseHTTPRequestHandler):
        server_version = "BillBot"

        def log_message(self, *a):
            pass

        def _json(self, daten, code=200):
            body = json.dumps(daten, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            # gegen DNS-Rebinding: nur localhost-Namen
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return host in ("127.0.0.1", "localhost", "::1")

        def do_GET(self):
            app.konfig_aktualisieren()
            if not self._host_ok():
                return self._json({"fehler": "Host nicht erlaubt"}, 403)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path in ("/", "/index.html"):
                body = index.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 "script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/api/status":
                self._json(app.status())
            elif u.path == "/api/rechnungen":
                self._json(app.rechnungen(q.get("q", "").strip(), q.get("portal", ""),
                                          q.get("lp2") == "offen", int(q.get("limit", 500) or 500),
                                          q.get("kunde", "")))
            elif u.path == "/api/b2b/kunden":
                try:
                    self._json(app.b2b_kunden(q.get("portal", ""), q.get("konto", "")))
                except ValueError as e:
                    self._json({"fehler": str(e)}, 400)
            elif u.path == "/api/konto":
                try:
                    self._json(app.konto_lesen(q.get("portal", ""), q.get("konto") or None))
                except ValueError as e:
                    self._json({"fehler": str(e)}, 400)
            elif u.path == "/solvares.png":
                body = (HIER / "web" / "solvares.png").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "max-age=86400")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/api/protokoll":
                self._json(app.protokoll(int(q.get("ab", 0) or 0)))
            elif u.path.startswith("/api/datei/"):
                try:
                    p = app.datei(int(unquote(u.path.rsplit("/", 1)[1])))
                except ValueError:
                    p = None
                if not p:
                    return self._json({"fehler": "Datei nicht gefunden"}, 404)
                body = p.read_bytes()
                typ = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                art = "inline" if typ in ("application/pdf", "text/csv", "text/plain") else "attachment"
                self.send_response(200)
                self.send_header("Content-Type", typ + ("; charset=utf-8" if typ.startswith("text/") else ""))
                self.send_header("Content-Disposition", f'{art}; filename="{p.name}"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json({"fehler": "nicht gefunden"}, 404)

        def do_POST(self):
            app.konfig_aktualisieren()
            # Eigener Header: Fremde Webseiten können ihn ohne Freigabe nicht setzen
            if not self._host_ok() or self.headers.get("X-BillBot") != "1":
                return self._json({"fehler": "nicht erlaubt"}, 403)
            laenge = int(self.headers.get("Content-Length", "0") or 0)
            u = urlparse(self.path)
            if u.path == "/api/testrechnung":
                # Datei kommt roh im Körper, Angaben in der Adresse
                if laenge > MAX_TESTDATEI:
                    return self._json({"fehler": "Datei zu groß (höchstens 20 MB)"}, 413)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                try:
                    return self._json(app.testrechnung_starten(q.get("portal", ""), q.get("konto", ""),
                                                               q.get("kunde", ""), q.get("name", ""),
                                                               self.rfile.read(laenge)))
                except ValueError as e:
                    return self._json({"fehler": str(e)}, 400)
                except RuntimeError as e:
                    return self._json({"fehler": str(e)}, 409)
            try:
                daten = json.loads(self.rfile.read(laenge) or b"{}")
            except ValueError:
                return self._json({"fehler": "ungültige Daten"}, 400)
            u = urlparse(self.path)
            if u.path == "/api/start":
                try:
                    info = app.starten(daten.get("aktion", ""), daten.get("portal"),
                                       bool(daten.get("sichtbar")), daten.get("seit_tagen"))
                    self._json(info)
                except ValueError as e:
                    self._json({"fehler": str(e)}, 400)
                except RuntimeError as e:
                    self._json({"fehler": str(e)}, 409)
            elif u.path == "/api/portal":
                try:
                    self._json(app.portal_url_setzen(daten.get("portal", ""), daten.get("start_url")))
                except ValueError as e:
                    self._json({"fehler": str(e)}, 400)
            elif u.path in ("/api/konto", "/api/konto/entfernen"):
                try:
                    if u.path.endswith("entfernen"):
                        self._json(app.konto_entfernen(daten.get("portal", ""), daten.get("konto", "")))
                    else:
                        self._json(app.konto_speichern(
                            daten.get("portal", ""), daten.get("konto") or None, daten.get("name", ""),
                            daten.get("ordner"), daten.get("aktiv", True) is not False, daten.get("werte"),
                            daten.get("kunde") if isinstance(daten.get("kunde"), str) else None))
                except ValueError as e:
                    self._json({"fehler": str(e)}, 400)
                except RuntimeError as e:
                    self._json({"fehler": str(e)}, 409)
            elif u.path == "/api/stop":
                self._json({"gestoppt": app.stoppen()})
            else:
                self._json({"fehler": "nicht gefunden"}, 404)

    return Handler


def starte_server(app: BillBotWeb, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_fuer(app))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BillBot Web-Oberfläche")
    ap.add_argument("--konfig", default=str(HIER / "portale.yaml"))
    ap.add_argument("--demo", action="store_true", help="mit eingebautem Test-Portal")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--ohne-browser", action="store_true", help="Browser nicht öffnen")
    a = ap.parse_args(argv)
    try:
        app = BillBotWeb(HIER / "demo.yaml" if a.demo else Path(a.konfig), a.demo)
    except KonfigFehler as e:
        print(f"Konfiguration: {e}", file=sys.stderr)
        return 2
    try:
        server = starte_server(app, a.port)
    except OSError:
        print(f"Port {a.port} ist belegt – läuft BillBot schon? Sonst --port wählen.", file=sys.stderr)
        if not a.ohne_browser:
            webbrowser.open(f"http://127.0.0.1:{a.port}/")
        return 2
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"BillBot läuft auf {url}{'  (Demo)' if a.demo else ''} – beenden mit Strg+C")
    if not a.ohne_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        app.stoppen()
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
