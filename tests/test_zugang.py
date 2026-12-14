"""Zugangsdaten im Passwortspeicher: Lesen, Vorrang von .env, Web-Schnittstelle, Abruf."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import keyring
import pytest
import yaml
from keyring.backend import KeyringBackend

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
sys.path.insert(0, str(HIER))

import billbot  # noqa: E402
import billbot_web  # noqa: E402
import mock_portal  # noqa: E402
import zugang  # noqa: E402


class Speicher(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.daten = {}

    def get_password(self, dienst, name):
        return self.daten.get((dienst, name))

    def set_password(self, dienst, name, wert):
        self.daten[(dienst, name)] = wert

    def delete_password(self, dienst, name):
        self.daten.pop((dienst, name))


@pytest.fixture
def speicher(monkeypatch):
    alt = keyring.get_keyring()
    s = Speicher()
    keyring.set_keyring(s)
    for v in ("TEST_BENUTZER", "TEST_PASSWORT"):
        monkeypatch.delenv(v, raising=False)
    yield s
    keyring.set_keyring(alt)


@pytest.fixture
def konfig(tmp_path, monkeypatch):
    server = mock_portal.starte()
    mock_portal.Zustand.modus = "normal"
    k = yaml.safe_load((HIER.parent / "demo.yaml").read_text(encoding="utf-8"))
    pk = k["portale"].pop("demo")
    pk["start_url"] = f"http://127.0.0.1:{server.server_port}/"
    for s in pk["anmeldung"]["schritte"]:
        if "fuelle" in s:
            s["fuelle"]["wert"] = "${TEST_PASSWORT}" if "password" in s["fuelle"]["feld"] else "${TEST_BENUTZER}"
    k["portale"]["test"] = pk
    k.update(ablage_ordner=str(tmp_path / "ablage"), profil_ordner=str(tmp_path / "profile"),
             protokoll_ordner=str(tmp_path / "protokoll"), konten_datei=str(tmp_path / "konten.yaml"))
    k["lp2"] = {"aktiv": False, "sql_datei": str(HIER.parent / "lp2.sql")}
    datei = tmp_path / "portale.yaml"
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    if Path("/usr/bin/google-chrome").exists():
        monkeypatch.setenv("RA_BROWSER_PFAD", "/usr/bin/google-chrome")
    yield datei
    server.shutdown()


def test_reihenfolge_env_vor_speicher(speicher, monkeypatch):
    zugang.speichern("TEST_BENUTZER", "aus-speicher")
    assert zugang.holen("TEST_BENUTZER") == "aus-speicher" and zugang.quelle("TEST_BENUTZER") == "tresor"
    monkeypatch.setenv("TEST_BENUTZER", "   ")          # leere .env-Zeile zählt nicht
    assert zugang.holen("TEST_BENUTZER") == "aus-speicher"
    monkeypatch.setenv("TEST_BENUTZER", "aus-env")
    assert zugang.holen("TEST_BENUTZER") == "aus-env" and zugang.quelle("TEST_BENUTZER") == "env"


def test_ohne_passwortspeicher(monkeypatch):
    from keyring.backends import fail

    alt = keyring.get_keyring()
    keyring.set_keyring(fail.Keyring())
    try:
        assert zugang.tresor_name() is None and zugang.holen("GIBTSNICHT_XYZ") is None
        with pytest.raises(RuntimeError):
            zugang.speichern("X", "y")
    finally:
        keyring.set_keyring(alt)


def test_abruf_mit_zugang_aus_dem_speicher(speicher, konfig):
    assert billbot.main(["--konfig", str(konfig), "--abrufen", "test"]) == 2   # fehlt noch
    zugang.speichern("TEST_BENUTZER", mock_portal.BENUTZER)
    zugang.speichern("TEST_PASSWORT", mock_portal.PASSWORT)
    assert billbot.main(["--konfig", str(konfig), "--abrufen", "test"]) == 0
    assert len(list((konfig.parent / "ablage" / "test").rglob("*.pdf"))) == 5


def _holen(url, daten=None):
    kopf = {"X-BillBot": "1", "Content-Type": "application/json"} if daten is not None else {}
    anfrage = urllib.request.Request(url, data=None if daten is None else json.dumps(daten).encode(), headers=kopf)
    try:
        with urllib.request.urlopen(anfrage, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_web_konten_und_zugangsdaten(speicher, konfig):
    app = billbot_web.BillBotWeb(konfig, demo=False)
    server = billbot_web.starte_server(app, 0)
    basis = f"http://127.0.0.1:{server.server_port}"
    try:
        _, s = _holen(basis + "/api/status")
        [k] = s["portale"][0]["konten"]
        assert k["id"] == "standard" and k["zugang_fehlt"] is True and s["tresor"]
        code, d = _holen(basis + "/api/konto?portal=test&konto=standard")
        assert code == 200 and [f["name"] for f in d["felder"]] == ["TEST_BENUTZER", "TEST_PASSWORT"]

        # neues Konto mit eigenen Zugangsdaten und Ordner
        ordner = konfig.parent / "werk2-ordner"
        code, d = _holen(basis + "/api/konto", {"portal": "test", "name": "Werk 2", "ordner": str(ordner),
                                                 "werte": {"TEST_BENUTZER": " anna@firma.de ", "TEST_PASSWORT": "Geheim 123"}})
        assert code == 200, d
        kid = d["konto"]["id"]
        assert kid == "werk-2" and ordner.is_dir()
        assert speicher.daten[("BillBot", "test:werk-2:TEST_BENUTZER")] == "anna@firma.de"
        assert speicher.daten[("BillBot", "test:werk-2:TEST_PASSWORT")] == "Geheim 123"   # Leerzeichen bleiben
        felder = {f["name"]: f for f in d["felder"]}
        assert felder["TEST_PASSWORT"]["wert"] is None and felder["TEST_PASSWORT"]["quelle"] == "tresor"
        status = json.dumps(_holen(basis + "/api/status")[1])
        assert "Geheim" not in status and "anna@firma.de" in status                    # Passwort nie zurück

        # leeres Passwort behält das gespeicherte, Name ändern
        _holen(basis + "/api/konto", {"portal": "test", "konto": kid, "name": "Werk Süd", "ordner": str(ordner),
                                      "werte": {"TEST_BENUTZER": "bob", "TEST_PASSWORT": ""}})
        assert speicher.daten[("BillBot", "test:werk-2:TEST_PASSWORT")] == "Geheim 123"
        namen = [k["name"] for k in _holen(basis + "/api/status")[1]["portale"][0]["konten"]]
        assert namen == ["Werk Süd"]   # Standardkonto entfällt, sobald es echte Konten gibt

        # Fehler: unbekanntes Feld, Portal, Ordner nicht beschreibbar, leerer Name
        assert _holen(basis + "/api/konto", {"portal": "test", "name": "X", "werte": {"PATH": "x"}})[0] == 400
        assert _holen(basis + "/api/konto", {"portal": "fedex", "name": "X"})[0] == 400
        (konfig.parent / "blockiert").write_text("x")
        code, d = _holen(basis + "/api/konto", {"portal": "test", "name": "Kaputt",
                                                 "ordner": str(konfig.parent / "blockiert" / "unter")})
        assert code == 400 and "nicht beschreibbar" in d["fehler"]
        assert _holen(basis + "/api/konto", {"portal": "test", "name": "  "})[0] == 400

        # Abruf eines Kontos über die Oberfläche: Ziel wird geprüft
        assert _holen(basis + "/api/start", {"aktion": "abrufen", "portal": "test:gibtsnicht"})[0] == 400

        code, d = _holen(basis + "/api/konto/entfernen", {"portal": "test", "konto": kid})
        assert code == 200 and not speicher.daten
        [k] = _holen(basis + "/api/status")[1]["portale"][0]["konten"]
        assert k["id"] == "standard"
    finally:
        server.shutdown()
