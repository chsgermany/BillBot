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

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

import zugang  # noqa: E402
from billbot import KonfigFehler, lade_env_datei, lade_konfig  # noqa: E402

NAMEN = {
    "ups": "UPS",
    "dhl_express": "DHL Express",
    "dhl_paket": "DHL Paket",
    "dhl_freight": "DHL Freight",
    "demo": "Test-Portal",
}
AKTIONEN = {"abrufen", "anmelden", "manuell", "aufzeichnen", "nachholen"}
CODES = {0: "ok", 1: "fehler", 2: "konfiguration", 3: "anmeldung", -1: "abgebrochen"}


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
        self.verlauf_datei = self.konfig["ablage_ordner"] / "laeufe.json"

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
        con.row_factory = sqlite3.Row
        return con

    def status(self) -> dict:
        zahlen: dict[str, dict] = {}
        lp2_offen = 0
        con = self._db()
        if con:
            try:
                for r in con.execute(
                        "SELECT portal, COUNT(*) n, COUNT(DISTINCT rechnungsnr) r, MAX(geladen_am) zuletzt,"
                        " SUM(CASE WHEN lp2_ok=0 THEN 1 ELSE 0 END) offen FROM geladen GROUP BY portal"):
                    offen = r["offen"] if self.konfig["lp2"].get("aktiv") else 0
                    zahlen[r["portal"]] = dict(dateien=r["n"], rechnungen=r["r"], zuletzt=r["zuletzt"],
                                               lp2_offen=offen)
                    lp2_offen += offen
            finally:
                con.close()
        verlauf = self.verlauf()
        portale = []
        for key, pk in self.konfig["portale"].items():
            letzter = next((v for v in verlauf if v.get("portal") in (key, "alle")
                            and v.get("aktion") == "abrufen"), None)
            zugaenge = zugang.uebersicht(pk)
            portale.append(dict(
                key=key, name=NAMEN.get(key, key), aktiv=pk.get("aktiv", True),
                zugang_noetig=bool(zugaenge), zugang_fehlt=any(z["quelle"] is None for z in zugaenge),
                quelle=pk.get("quelle", key.upper()), start_url=pk.get("start_url"),
                **zahlen.get(key, dict(dateien=0, rechnungen=0, zuletzt=None, lp2_offen=0)),
                letzter_lauf=letzter))
        with self.sperre:
            lauf = self.lauf.info() if self.lauf else None
        return dict(demo=self.demo, portale=portale, tresor=zugang.tresor_name(), lauf=lauf, lp2_aktiv=bool(self.konfig["lp2"].get("aktiv")),
                    lp2_offen=lp2_offen, ablage=str(self.konfig["ablage_ordner"]), verlauf=verlauf[:15])

    def rechnungen(self, q: str = "", portal: str = "", nur_lp2_offen: bool = False, limit: int = 500) -> list[dict]:
        con = self._db()
        if not con:
            return []
        sql = "SELECT rowid id, portal, rechnungsnr, datei, geladen_am, lp2_ok, lp2_fehler FROM geladen WHERE 1=1"
        werte: list = []
        if q:
            sql += " AND (rechnungsnr LIKE ? OR datei LIKE ?)"
            werte += [f"%{q}%", f"%{q}%"]
        if portal:
            sql += " AND portal=?"
            werte.append(portal)
        if nur_lp2_offen:
            sql += " AND lp2_ok=0"
        sql += " ORDER BY geladen_am DESC, rechnungsnr DESC LIMIT ?"
        werte.append(min(max(limit, 1), 2000))
        try:
            ergebnis = []
            for r in con.execute(sql, werte):
                p = Path(r["datei"])
                ergebnis.append(dict(
                    id=r["id"], portal=r["portal"], name=NAMEN.get(r["portal"], r["portal"]),
                    rechnungsnr=r["rechnungsnr"], datei=p.name, typ=p.suffix.lstrip(".").upper(),
                    geladen_am=r["geladen_am"], vorhanden=p.exists(),
                    lp2=("aus" if not self.konfig["lp2"].get("aktiv") else ("ok" if r["lp2_ok"] else "offen")),
                    lp2_fehler=r["lp2_fehler"]))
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
        ablage = self.konfig["ablage_ordner"].resolve()
        # nur Dateien aus der Ablage ausliefern
        if ablage not in p.parents or not p.is_file():
            return None
        return p

    # ------------------------------------------------------------ Zugangsdaten
    def _portal(self, portal: str) -> dict:
        if portal not in self.konfig["portale"]:
            raise ValueError("Portal unbekannt")
        return self.konfig["portale"][portal]

    def zugang_lesen(self, portal: str) -> dict:
        return dict(portal=portal, tresor=zugang.tresor_name(), felder=zugang.uebersicht(self._portal(portal)))

    def zugang_speichern(self, portal: str, werte: dict) -> dict:
        erlaubt = set(zugang.variablen(self._portal(portal)))
        if not isinstance(werte, dict) or not set(werte) <= erlaubt:
            raise ValueError("Unbekanntes Feld")
        for name, wert in werte.items():
            if isinstance(wert, str) and wert.strip():
                zugang.speichern(name, wert if zugang.ist_passwort(name) else wert.strip())
        return self.zugang_lesen(portal)

    def zugang_entfernen(self, portal: str) -> dict:
        for name in zugang.variablen(self._portal(portal)):
            zugang.loeschen(name)
        return self.zugang_lesen(portal)

    # ------------------------------------------------------------ Läufe
    def starten(self, aktion: str, portal: str | None, sichtbar: bool, seit_tagen: int | None) -> dict:
        if aktion not in AKTIONEN:
            raise ValueError(f"Unbekannte Aktion {aktion}")
        if aktion != "nachholen":
            if not portal or (portal != "alle" and portal not in self.konfig["portale"]):
                raise ValueError("Bitte ein Portal wählen")
            if portal == "alle" and aktion != "abrufen":
                raise ValueError("„Alle“ gibt es nur beim Abrufen")
        befehl = [sys.executable, "-u", str(HIER / "billbot.py")]
        if self.demo:
            if aktion != "abrufen":
                raise ValueError("In der Demo gibt es nur das Abrufen")
            befehl += ["--demo"]
        else:
            befehl += ["--konfig", str(self.konfig_datei)]
            befehl += ["--nachholen"] if aktion == "nachholen" else [f"--{aktion}", portal]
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
                                          q.get("lp2") == "offen", int(q.get("limit", 500) or 500)))
            elif u.path == "/api/zugang":
                try:
                    self._json(app.zugang_lesen(q.get("portal", "")))
                except ValueError as e:
                    self._json({"fehler": str(e)}, 400)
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
            # Eigener Header: Fremde Webseiten können ihn ohne Freigabe nicht setzen
            if not self._host_ok() or self.headers.get("X-BillBot") != "1":
                return self._json({"fehler": "nicht erlaubt"}, 403)
            laenge = int(self.headers.get("Content-Length", "0") or 0)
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
            elif u.path in ("/api/zugang", "/api/zugang/entfernen"):
                try:
                    if u.path.endswith("entfernen"):
                        self._json(app.zugang_entfernen(daten.get("portal", "")))
                    else:
                        self._json(app.zugang_speichern(daten.get("portal", ""), daten.get("werte")))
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
