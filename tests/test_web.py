"""Tests der Web-Oberfläche (billbot_web.py) im Demo-Modus."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))

import billbot_web  # noqa: E402


@pytest.fixture
def web(tmp_path, monkeypatch):
    # Demo-Konfiguration in ein eigenes Verzeichnis umleiten, damit Tests nichts im Projekt ablegen
    demo = (HIER.parent / "demo.yaml").read_text(encoding="utf-8")
    demo = demo.replace("demo/rechnungen", str(tmp_path / "rechnungen")).replace(
        "demo/profile", str(tmp_path / "profile")).replace("demo/protokoll", str(tmp_path / "protokoll"))
    konfig = tmp_path / "demo.yaml"
    konfig.write_text(demo, encoding="utf-8")
    (tmp_path / "lp2.sql").write_text((HIER.parent / "lp2.sql").read_text(encoding="utf-8"), encoding="utf-8")
    if Path("/usr/bin/google-chrome").exists():
        monkeypatch.setenv("RA_BROWSER_PFAD", "/usr/bin/google-chrome")
    app = billbot_web.BillBotWeb(konfig, demo=True)
    # Der Demo-Lauf nutzt billbot.py --demo mit der echten demo.yaml; Ablage über Umgebung umleiten
    monkeypatch.setattr(app, "konfig_datei", konfig)
    server = billbot_web.starte_server(app, 0)
    basis = f"http://127.0.0.1:{server.server_port}"
    yield app, basis, tmp_path
    app.stoppen()
    server.shutdown()


def holen(url, daten=None, kopf=None):
    anfrage = urllib.request.Request(url, data=None if daten is None else json.dumps(daten).encode(),
                                     headers=kopf or {}, method="GET" if daten is None else "POST")
    try:
        with urllib.request.urlopen(anfrage, timeout=10) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_seite_und_status(web):
    _, basis, _ = web
    code, body, kopf = holen(basis + "/")
    assert code == 200 and b"BillBot" in body and "default-src 'self'" in kopf["Content-Security-Policy"]
    code, body, _ = holen(basis + "/api/status")
    s = json.loads(body)
    assert s["demo"] is True and [p["key"] for p in s["portale"]] == ["demo"] and s["lauf"] is None


def test_start_ohne_schutzkopf_wird_abgelehnt(web):
    _, basis, _ = web
    code, _, _ = holen(basis + "/api/start", {"aktion": "abrufen", "portal": "demo"})
    assert code == 403


def test_fremder_host_wird_abgelehnt(web):
    _, basis, _ = web
    code, _, _ = holen(basis + "/api/status", kopf={"Host": "boese.example:80"})
    assert code == 403


def test_ungueltige_aktion_und_portal(web):
    _, basis, _ = web
    k = {"X-BillBot": "1", "Content-Type": "application/json"}
    assert holen(basis + "/api/start", {"aktion": "loeschen", "portal": "demo"}, k)[0] == 400
    assert holen(basis + "/api/start", {"aktion": "abrufen", "portal": "fedex"}, k)[0] == 400
    assert holen(basis + "/api/start", {"aktion": "manuell", "portal": "demo"}, k)[0] == 400  # nicht in der Demo


def test_datei_ausserhalb_der_ablage_nicht_lieferbar(web):
    _, basis, _ = web
    assert holen(basis + "/api/datei/1")[0] == 404
    assert holen(basis + "/api/datei/abc")[0] == 404


def test_demo_lauf_ueber_die_oberflaeche(web):
    app, basis, tmp = web
    # billbot.py --demo legt in demo/ neben dem Programm ab; für den Test die Ablage der App darauf setzen
    ablage = HIER.parent / "demo" / "rechnungen"
    app.konfig["ablage_ordner"] = ablage
    app.verlauf_datei = tmp / "laeufe.json"
    k = {"X-BillBot": "1", "Content-Type": "application/json"}
    code, body, _ = holen(basis + "/api/start", {"aktion": "abrufen", "portal": "demo"}, k)
    assert code == 200, body
    assert holen(basis + "/api/start", {"aktion": "abrufen", "portal": "demo"}, k)[0] == 409  # nur einer
    ende = time.time() + 90
    while time.time() < ende:
        p = json.loads(holen(basis + "/api/protokoll?ab=0")[1])
        if not p["lauf"]["laeuft"]:
            break
        time.sleep(0.5)
    assert p["lauf"]["code"] == 0 and any("fertig" in z["t"] for z in p["zeilen"])
    rechnungen = json.loads(holen(basis + "/api/rechnungen")[1])
    assert len(rechnungen) >= 10 and {r["lp2"] for r in rechnungen} == {"aus"}
    treffer = json.loads(holen(basis + "/api/rechnungen?q=INV100003")[1])
    assert treffer and all(r["rechnungsnr"] == "INV100003" for r in treffer)
    code, body, kopf = holen(basis + f"/api/datei/{treffer[0]['id']}")
    assert code == 200 and len(body) > 10
    s = json.loads(holen(basis + "/api/status")[1])
    assert s["verlauf"][0]["ergebnis"] == "ok" and s["portale"][0]["rechnungen"] == 5


def test_alte_statusdatei_beim_start_der_oberflaeche(tmp_path, monkeypatch):
    """Statusdatei aus der Fassung vor den Kundenkonten (ohne Spalte konto)."""
    import sqlite3
    demo = (HIER.parent / "demo.yaml").read_text(encoding="utf-8")
    demo = demo.replace("demo/rechnungen", str(tmp_path / "rechnungen")).replace(
        "demo/konten.yaml", str(tmp_path / "konten.yaml"))
    konfig = tmp_path / "demo.yaml"
    konfig.write_text(demo, encoding="utf-8")
    (tmp_path / "lp2.sql").write_text((HIER.parent / "lp2.sql").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "rechnungen").mkdir()
    datei = tmp_path / "rechnungen" / "demo" / "2026" / "INV1.pdf"
    datei.parent.mkdir(parents=True)
    datei.write_bytes(b"%PDF-1.4")
    con = sqlite3.connect(tmp_path / "rechnungen" / "abruf_status.db")
    con.execute("""CREATE TABLE geladen (portal TEXT NOT NULL, rechnungsnr TEXT NOT NULL, datei TEXT NOT NULL,
                   sha256 TEXT NOT NULL, geladen_am TEXT NOT NULL, lp2_ok INTEGER NOT NULL DEFAULT 0,
                   lp2_fehler TEXT, PRIMARY KEY (portal, rechnungsnr, datei))""")
    con.execute("INSERT INTO geladen VALUES ('demo','INV1',?,'abc','2026-12-11T10:00:00',0,NULL)", (str(datei),))
    con.commit()
    con.close()
    app = billbot_web.BillBotWeb(konfig, demo=True)
    server = billbot_web.starte_server(app, 0)
    basis = f"http://127.0.0.1:{server.server_port}"
    try:
        code, body, _ = holen(basis + "/api/status")
        assert code == 200
        assert json.loads(body)["portale"][0]["konten"][0]["rechnungen"] == 1
        code, body, _ = holen(basis + "/api/rechnungen")
        [r] = json.loads(body)
        assert r["konto"] == "standard" and r["rechnungsnr"] == "INV1"
        assert holen(basis + f"/api/datei/{r['id']}")[0] == 200
    finally:
        server.shutdown()
