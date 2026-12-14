"""Mehrere Kundenkonten je Portal: eigene Zugangsdaten, eigener Ordner, eigenes Profil."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
import yaml

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
sys.path.insert(0, str(HIER))

import billbot  # noqa: E402
import konten  # noqa: E402
import mock_portal  # noqa: E402
from ablage import Status  # noqa: E402


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    server = mock_portal.starte()
    mock_portal.Zustand.modus = "normal"
    k = yaml.safe_load((HIER.parent / "demo.yaml").read_text(encoding="utf-8"))
    pk = k["portale"].pop("demo")
    pk["start_url"] = f"http://127.0.0.1:{server.server_port}/"
    for schritt in pk["anmeldung"]["schritte"]:
        if "fuelle" in schritt:
            schritt["fuelle"]["wert"] = "${PASSWORT}" if "password" in schritt["fuelle"]["feld"] else "${BENUTZER}"
    k["portale"]["test"] = pk
    k.update(ablage_ordner=str(tmp_path / "ablage"), profil_ordner=str(tmp_path / "profile"),
             protokoll_ordner=str(tmp_path / "protokoll"), konten_datei=str(tmp_path / "konten.yaml"))
    k["lp2"] = {"aktiv": False, "sql_datei": str(HIER.parent / "lp2.sql")}
    datei = tmp_path / "portale.yaml"
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    for v in list(__import__("os").environ):
        if v.startswith("TEST_"):
            monkeypatch.delenv(v)
    if Path("/usr/bin/google-chrome").exists():
        monkeypatch.setenv("RA_BROWSER_PFAD", "/usr/bin/google-chrome")
    yield datei, billbot.lade_konfig(datei), tmp_path
    server.shutdown()


def test_standardkonto_ohne_kontenliste(umgebung):
    _, konfig, tmp = umgebung
    [k] = konten.liste(konfig, "test")
    assert k["id"] == "standard" and k["virtuell"]
    assert konten.ablage_ordner(konfig, "test", k) == tmp / "ablage" / "test"
    assert konten.profil_ordner(konfig, "test", k) == tmp / "profile" / "test"


def test_konten_anlegen_aendern_entfernen(umgebung):
    _, konfig, tmp = umgebung
    a = konten.speichern(konfig, "test", None, "Hauptkonto", None)
    b = konten.speichern(konfig, "test", None, "Werk 2 – Süd", str(tmp / "werk2"))
    c = konten.speichern(konfig, "test", None, "Hauptkonto", None)
    assert [x["id"] for x in konten.liste(konfig, "test")] == ["hauptkonto", "werk-2-sud", "hauptkonto-2"]
    assert konten.ablage_ordner(konfig, "test", b) == tmp / "werk2"
    assert konten.ablage_ordner(konfig, "test", a) == tmp / "ablage" / "test" / "hauptkonto"
    konten.speichern(konfig, "test", c["id"], "Alt", None, aktiv=False)
    assert konten.finden(konfig, "test", c["id"])["aktiv"] is False
    konten.entfernen(konfig, "test", c["id"])
    assert len(konten.liste(konfig, "test")) == 2
    with pytest.raises(ValueError):
        konten.speichern(konfig, "test", None, "  ", None)
    with pytest.raises(ValueError):
        konten.speichern(konfig, "test", "gibtsnicht", "X", None)


def test_ordner_nicht_beschreibbar(umgebung):
    _, konfig, tmp = umgebung
    blockiert = tmp / "datei-statt-ordner"
    blockiert.write_text("x")
    k = konten.speichern(konfig, "test", None, "Kaputt", str(blockiert / "unter"))
    assert "nicht beschreibbar" in konten.ordner_pruefen(konfig, "test", k)


def test_zwei_konten_eigene_zugaenge_und_ordner(umgebung, monkeypatch):
    datei, konfig, tmp = umgebung
    konten.speichern(konfig, "test", None, "Haupt", None)
    konten.speichern(konfig, "test", None, "Werk 2", str(tmp / "werk2-ablage"))
    monkeypatch.setenv("TEST_HAUPT_BENUTZER", mock_portal.BENUTZER)
    monkeypatch.setenv("TEST_HAUPT_PASSWORT", mock_portal.PASSWORT)
    monkeypatch.setenv("TEST_WERK_2_BENUTZER", mock_portal.BENUTZER2)
    monkeypatch.setenv("TEST_WERK_2_PASSWORT", mock_portal.PASSWORT2)

    assert billbot.main(["--konfig", str(datei), "--abrufen", "test"]) == 0
    haupt = sorted(p.name for p in (tmp / "ablage" / "test" / "haupt").rglob("*.pdf"))
    werk2 = sorted(p.name for p in (tmp / "werk2-ablage").rglob("*.pdf"))
    assert haupt == [f"INV10000{i}.pdf" for i in range(5)]
    assert werk2 == ["INV200000.pdf", "INV200001.pdf", "INV200002.pdf"]       # eigene Rechnungen von Werk 2
    assert (tmp / "profile" / "test" / "haupt").is_dir() and (tmp / "profile" / "test" / "werk-2").is_dir()
    con = sqlite3.connect(tmp / "ablage" / "abruf_status.db")
    assert dict(con.execute("SELECT konto, COUNT(*) FROM geladen GROUP BY konto").fetchall()) == {
        "haupt": 10, "werk-2": 6}

    # nur ein Konto abrufen
    assert billbot.main(["--konfig", str(datei), "--abrufen", "test:werk-2"]) == 0
    assert billbot.main(["--konfig", str(datei), "--abrufen", "test:gibtsnicht"]) == 2


def test_fehlende_zugangsdaten_bei_einem_konto_stoppen_die_anderen_nicht(umgebung, monkeypatch):
    datei, konfig, tmp = umgebung
    konten.speichern(konfig, "test", None, "Haupt", None)
    konten.speichern(konfig, "test", None, "Ohne Daten", None)
    monkeypatch.setenv("TEST_HAUPT_BENUTZER", mock_portal.BENUTZER)
    monkeypatch.setenv("TEST_HAUPT_PASSWORT", mock_portal.PASSWORT)
    assert billbot.main(["--konfig", str(datei), "--abrufen", "test"]) == 2
    assert len(list((tmp / "ablage" / "test" / "haupt").rglob("*.pdf"))) == 5


def test_abgeschaltetes_konto_wird_uebersprungen(umgebung, monkeypatch):
    datei, konfig, tmp = umgebung
    konten.speichern(konfig, "test", None, "Haupt", None)
    konten.speichern(konfig, "test", None, "Pause", None, aktiv=False)
    monkeypatch.setenv("TEST_HAUPT_BENUTZER", mock_portal.BENUTZER)
    monkeypatch.setenv("TEST_HAUPT_PASSWORT", mock_portal.PASSWORT)
    assert billbot.main(["--konfig", str(datei), "--abrufen", "test"]) == 0
    assert not (tmp / "ablage" / "test" / "pause").exists()


def test_alte_statusdatei_wird_umgestellt(tmp_path):
    db = tmp_path / "abruf_status.db"
    con = sqlite3.connect(db)
    con.execute("""CREATE TABLE geladen (portal TEXT NOT NULL, rechnungsnr TEXT NOT NULL, datei TEXT NOT NULL,
                   sha256 TEXT NOT NULL, geladen_am TEXT NOT NULL, lp2_ok INTEGER NOT NULL DEFAULT 0,
                   lp2_fehler TEXT, PRIMARY KEY (portal, rechnungsnr, datei))""")
    con.execute("INSERT INTO geladen VALUES ('ups','1','x.pdf','abc','2026-12-11',0,NULL)")
    con.commit()
    con.close()
    s = Status(db)
    assert s.hat_rechnung("ups", "standard", "1") and not s.hat_rechnung("ups", "werk2", "1")


def test_portal_weist_automatischen_zugriff_ab(umgebung, monkeypatch, caplog):
    datei, konfig, tmp = umgebung
    monkeypatch.setenv("TEST_STANDARD_BENUTZER", mock_portal.BENUTZER)
    monkeypatch.setenv("TEST_STANDARD_PASSWORT", mock_portal.PASSWORT)
    mock_portal.Zustand.modus = "gesperrt"
    try:
        assert billbot.main(["--konfig", str(datei), "--abrufen", "test"]) == 4
    finally:
        mock_portal.Zustand.modus = "normal"
    meldung = (tmp / "protokoll").glob("abruf_*.log").__next__().read_text(encoding="utf-8")
    assert "automatischen Zugriff abgelehnt" in meldung and "not allowed" in meldung
    assert "Selbst herunterladen" in meldung
    assert list((tmp / "protokoll").glob("fehler_test_*.png"))
