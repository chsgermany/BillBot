"""Nachbildung eines Rechnungsportals für Tests und zum Ausprobieren.

Ablauf wie bei UPS/DHL: Anmeldeseite -> Dashboard -> Rechnungsliste mit
Aktionen-Menü (PDF) und direktem CSV-Link, mehrere Seiten.
Modi: normal, captcha (nach dem Login erscheint ein Captcha),
gesperrt (Anmeldeseite weist automatische Zugriffe ab, wie UPS/FedEx).

Start zum Ausprobieren: python tests/mock_portal.py 8765
"""
from __future__ import annotations

import sys
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BENUTZER, PASSWORT = "tester@example.com", "geheim"
BENUTZER2, PASSWORT2 = "werk2@example.com", "geheim2"   # zweites Kundenkonto mit eigenen Rechnungen
KONTEN = {BENUTZER: (PASSWORT, 100000, 5), BENUTZER2: (PASSWORT2, 200000, 3)}
PRO_SEITE = 3


def rechnungen(benutzer: str = BENUTZER):
    _, start, anzahl = KONTEN[benutzer]
    heute = date.today()
    return [(f"INV{start + i}", heute - timedelta(days=10 * i)) for i in range(anzahl)]


class Zustand:
    modus = "normal"
    anmeldungen = 0
    downloads = 0


SEITE = """<!doctype html><html lang=de><head><meta charset=utf-8><title>{titel}</title></head>
<body>{inhalt}</body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _benutzer(self):
        for teil in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = teil.strip().partition("=")
            if k == "sitzung" and v in ("1", "2"):
                return list(KONTEN)[int(v) - 1]
        return None

    def _angemeldet(self):
        return self._benutzer() is not None

    def _html(self, titel, inhalt, code=200, extra=None):
        body = SEITE.format(titel=titel, inhalt=inhalt).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _weiter(self, ziel, extra=None):
        self.send_response(302)
        self.send_header("Location", ziel)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._weiter("/dashboard" if self._angemeldet() else "/login")
        if u.path == "/login" and Zustand.modus == "gesperrt":
            # wie UPS/FedEx, wenn die Bot-Erkennung anschlägt
            return self._html("Fehler", "<p>Something went wrong, or you are trying to perform an action "
                                        "that is not allowed.</p>", 403)
        if u.path == "/login":
            return self._html("Anmeldung", """
              <div id=cookie><button id=onetrust-reject-all-handler onclick="this.parentNode.remove()">Alle ablehnen</button></div>
              <form method=post action=/login>
                <input type=email id=email name=email>
                <input type=password name=pwd>
                <button type=submit>Anmelden</button>
              </form>""")
        if not self._angemeldet():
            return self._weiter("/login")
        if u.path == "/dashboard":
            return self._html("Dashboard", '<nav><a href="/rechnungen?seite=1">Meine Rechnungen</a>'
                                           ' <a href="/abmelden">Abmelden</a></nav>')
        if u.path == "/rechnungen":
            seite = int(parse_qs(u.query).get("seite", ["1"])[0])
            alle = rechnungen(self._benutzer())
            teil = alle[(seite - 1) * PRO_SEITE: seite * PRO_SEITE]
            zeilen = "".join(
                f"""<tr><td>{d:%d.%m.%Y}</td><td>Rechnung {nr}</td><td>
                      <button aria-label="Aktionen" onclick="document.getElementById('menu').dataset.nr='{nr}';document.getElementById('menu').hidden=false">Aktionen</button>
                      <a href="/download/{nr}.csv">CSV</a></td></tr>"""
                for nr, d in teil)
            letzte = seite * PRO_SEITE >= len(alle)
            weiter = (f'<button aria-label="Weiter" disabled>Weiter</button>' if letzte else
                      f'<button aria-label="Weiter" onclick="location=\'/rechnungen?seite={seite + 1}\'">Weiter</button>')
            return self._html("Rechnungen", f"""
              <table><thead><tr><th>Datum</th><th>Nr</th><th></th></tr></thead><tbody>{zeilen}</tbody></table>
              <div id=menu hidden><a href="#" onclick="location='/download/'+this.parentNode.dataset.nr+'.pdf';this.parentNode.hidden=true;return false">PDF herunterladen</a></div>
              {weiter}""")
        if u.path.startswith("/download/"):
            name = u.path.rsplit("/", 1)[1]
            Zustand.downloads += 1
            inhalt = (f"%PDF-1.4 Rechnung {name}\n" if name.endswith(".pdf") else f"nr;betrag\n{name};12,34\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf" if name.endswith(".pdf") else "text/csv")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(inhalt)))
            self.end_headers()
            self.wfile.write(inhalt)
            return
        self._html("Fehlt", "nicht gefunden", 404)

    def do_POST(self):
        laenge = int(self.headers.get("Content-Length", "0"))
        daten = parse_qs(self.rfile.read(laenge).decode())
        if urlparse(self.path).path != "/login":
            return self._html("Fehler", "", 404)
        benutzer = daten.get("email", [""])[0]
        if benutzer not in KONTEN or daten.get("pwd", [""])[0] != KONTEN[benutzer][0]:
            return self._html("Anmeldung", "Anmeldung fehlgeschlagen", 401)
        if Zustand.modus == "captcha":
            return self._html("Prüfung", '<iframe title="reCAPTCHA" src="about:blank"></iframe>'
                                         '<p>Bitte bestätigen Sie, dass Sie kein Roboter sind.</p>')
        Zustand.anmeldungen += 1
        nr = list(KONTEN).index(benutzer) + 1
        self._weiter("/dashboard", {"Set-Cookie": f"sitzung={nr}; Path=/; Max-Age=3600"})


def starte(port: int = 0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    s = starte(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    print(f"Test-Portal auf http://127.0.0.1:{s.server_port}/  (Benutzer {BENUTZER} / {PASSWORT})")
    threading.Event().wait()
