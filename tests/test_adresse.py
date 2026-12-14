"""Portaladresse: eigene Adresse in portale.lokal.yaml, Vorgabe aus portale.yaml."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
sys.path.insert(0, str(HIER))

import billbot  # noqa: E402
import billbot_web  # noqa: E402
import lokal  # noqa: E402
import mock_portal  # noqa: E402


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    server = mock_portal.starte()
    mock_portal.Zustand.modus = "normal"
    k = yaml.safe_load((HIER.parent / "demo.yaml").read_text(encoding="utf-8"))
    pk = k["portale"].pop("demo")
    pk["start_url"] = "http://127.0.0.1:9/veraltet/"       # Vorgabe zeigt ins Leere
    k["portale"]["test"] = pk
    k.update(ablage_ordner=str(tmp_path / "ablage"), profil_ordner=str(tmp_path / "profile"),
             protokoll_ordner=str(tmp_path / "protokoll"), konten_datei=str(tmp_path / "konten.yaml"))
    k["lp2"] = {"aktiv": False, "sql_datei": str(HIER.parent / "lp2.sql")}
    datei = tmp_path / "portale.yaml"
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    if Path("/usr/bin/google-chrome").exists():
        monkeypatch.setenv("RA_BROWSER_PFAD", "/usr/bin/google-chrome")
    yield datei, f"http://127.0.0.1:{server.server_port}/", tmp_path
    server.shutdown()


def test_lokale_adresse_geht_vor_und_zuruecksetzen(umgebung):
    datei, richtig, tmp = umgebung
    k = billbot.lade_konfig(datei)
    assert k["portale"]["test"]["start_url"] == "http://127.0.0.1:9/veraltet/"
    lokal.setze_start_url(k, "test", richtig)
    assert yaml.safe_load((tmp / "portale.lokal.yaml").read_text(encoding="utf-8")) == {"test": {"start_url": richtig}}
    k2 = billbot.lade_konfig(datei)
    assert k2["portale"]["test"]["start_url"] == richtig
    assert k2["portale"]["test"]["start_url_vorgabe"] == "http://127.0.0.1:9/veraltet/"
    assert "veraltet" in datei.read_text(encoding="utf-8")            # portale.yaml bleibt unverändert
    lokal.setze_start_url(k2, "test", "")
    assert yaml.safe_load((tmp / "portale.lokal.yaml").read_text(encoding="utf-8")) == {}
    assert billbot.lade_konfig(datei)["portale"]["test"]["start_url"] == "http://127.0.0.1:9/veraltet/"


@pytest.mark.parametrize("falsch", ["billing.ups.com", "ftp://x.de/", "https://", "javascript:alert(1)", "https://a b.de/"])
def test_ungueltige_adressen(umgebung, falsch):
    datei, _, _ = umgebung
    with pytest.raises(ValueError):
        lokal.setze_start_url(billbot.lade_konfig(datei), "test", falsch)


def test_abruf_nutzt_die_eigene_adresse(umgebung):
    datei, richtig, tmp = umgebung
    lokal.setze_start_url(billbot.lade_konfig(datei), "test", richtig)
    assert billbot.main(["--konfig", str(datei), "--abrufen", "test"]) == 0
    assert len(list((tmp / "ablage" / "test").rglob("*.pdf"))) == 5


def _post(url, daten):
    r = urllib.request.Request(url, data=json.dumps(daten).encode(),
                               headers={"X-BillBot": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=10) as a:
            return a.status, json.loads(a.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_web_adresse_aendern(umgebung):
    datei, richtig, _ = umgebung
    app = billbot_web.BillBotWeb(datei, demo=False)
    server = billbot_web.starte_server(app, 0)
    basis = f"http://127.0.0.1:{server.server_port}"
    try:
        s = json.loads(urllib.request.urlopen(basis + "/api/status").read())
        p = s["portale"][0]
        assert p["start_url"] == p["start_url_vorgabe"] and p["start_url_geaendert"] is False
        code, d = _post(basis + "/api/portal", {"portal": "test", "start_url": richtig})
        assert code == 200 and d["start_url_geaendert"] is True
        p = json.loads(urllib.request.urlopen(basis + "/api/status").read())["portale"][0]
        assert p["start_url"] == richtig and p["start_url_geaendert"] is True
        assert _post(basis + "/api/portal", {"portal": "test", "start_url": "kein-link"})[0] == 400
        assert _post(basis + "/api/portal", {"portal": "fedex", "start_url": richtig})[0] == 400
        code, d = _post(basis + "/api/portal", {"portal": "test", "start_url": ""})
        assert code == 200 and d["start_url_geaendert"] is False
    finally:
        server.shutdown()


def test_oberflaeche_liest_portale_neu_ohne_neustart(umgebung):
    datei, richtig, _ = umgebung
    app = billbot_web.BillBotWeb(datei, demo=False)
    server = billbot_web.starte_server(app, 0)
    basis = f"http://127.0.0.1:{server.server_port}"
    lesen = lambda: json.loads(urllib.request.urlopen(basis + "/api/status").read())
    try:
        assert [p["key"] for p in lesen()["portale"]] == ["test"]
        k = yaml.safe_load(datei.read_text(encoding="utf-8"))
        k["portale"]["neu"] = dict(k["portale"]["test"], start_url="https://neu.example/")
        datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
        import os, time
        os.utime(datei, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
        s = lesen()
        assert sorted(p["key"] for p in s["portale"]) == ["neu", "test"] and s["konfig_fehler"] is None
        # Kaputte Datei: alte Fassung bleibt, Hinweis erscheint
        datei.write_text("portale: [kaputt", encoding="utf-8")
        os.utime(datei, ns=(time.time_ns() + 2 * 10**9, time.time_ns() + 2 * 10**9))
        s = lesen()
        assert sorted(p["key"] for p in s["portale"]) == ["neu", "test"] and s["konfig_fehler"]
    finally:
        server.shutdown()
