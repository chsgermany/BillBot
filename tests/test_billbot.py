"""Ende-zu-Ende-Tests gegen das nachgebildete Portal (echter Browser über Playwright)."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
import yaml

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
sys.path.insert(0, str(HIER))

import mock_portal  # noqa: E402
import billbot as rechnungsabruf  # noqa: E402
from ablage import sicherer_name  # noqa: E402
from lp2 import _umsetzen, lade_anweisungen  # noqa: E402

LP2_TABELLE = """CREATE TABLE DATEN_SCAN (QUELLE TEXT, REFERENZ TEXT, DATEINAME TEXT, PFAD TEXT,
                 PRUEFSUMME TEXT, DATEITYP TEXT, ERSTELLT TEXT, STATUS TEXT)"""


@pytest.fixture(scope="module")
def portal():
    server = mock_portal.starte()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def umgebung(tmp_path, portal, monkeypatch):
    mock_portal.Zustand.modus = "normal"
    mock_portal.Zustand.anmeldungen = 0
    db = tmp_path / "lp2.sqlite"
    con = sqlite3.connect(db)
    con.execute(LP2_TABELLE)
    con.commit()
    con.close()
    konfig = {
        "ablage_ordner": str(tmp_path / "ablage"),
        "profil_ordner": str(tmp_path / "profile"),
        "protokoll_ordner": str(tmp_path / "protokoll"),
        "browser": {"timeout_s": 10},
        "lp2": {"aktiv": True, "sql_datei": str(HIER.parent / "lp2.sql")},
        "portale": {"test": {
            "quelle": "TEST",
            "start_url": portal + "/",
            "anmeldung": {
                "angemeldet_wenn": "text=Abmelden",
                "mensch_noetig_wenn": ["iframe[title*=reCAPTCHA]"],
                "warte_s": 3,
                "nach_anmeldung_s": 5,
                "schritte": [
                    {"wenn_sichtbar": {"selektor": "#onetrust-reject-all-handler",
                                       "dann": [{"klick": "#onetrust-reject-all-handler"}]}},
                    {"fuelle": {"feld": "input#email", "wert": "${TEST_BENUTZER}"}},
                    {"fuelle": {"feld": "input[type=password]", "wert": "${TEST_PASSWORT}"}},
                    {"druecke": {"feld": "input[type=password]", "taste": "Enter"}},
                ]},
            "zur_liste": [{"klick": "text=Meine Rechnungen"}],
            "liste": {
                "zeilen": "table tbody tr",
                "rechnungsnummer": "td:nth-child(2)",
                "nummer_muster": "(INV\\d+)",
                "datum": "td:nth-child(1)",
                "datum_format": "%d.%m.%Y",
                "warte_s": 5,
                "downloads": [
                    {"vorher": [{"klick_in_zeile": "button[aria-label=Aktionen]"}],
                     "klick": "text=PDF herunterladen"},
                    {"klick_in_zeile": "a:has-text('CSV')", "optional": True},
                ],
                "naechste_seite": "button[aria-label=Weiter]",
                "seitenwechsel_ms": 300,
            }}},
    }
    datei = tmp_path / "portale.yaml"
    datei.write_text(yaml.safe_dump(konfig, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("TEST_BENUTZER", mock_portal.BENUTZER)
    monkeypatch.setenv("TEST_PASSWORT", mock_portal.PASSWORT)
    monkeypatch.setenv("LP2_ODBC", f"sqlite:{db}")
    if Path("/usr/bin/google-chrome").exists():
        monkeypatch.setenv("RA_BROWSER_PFAD", "/usr/bin/google-chrome")
    return {"konfig": str(datei), "tmp": tmp_path, "db": db}


def lauf(u, *arg):
    return rechnungsabruf.main(["--konfig", u["konfig"], *arg])


def lp2_zeilen(u):
    con = sqlite3.connect(u["db"])
    try:
        return con.execute("SELECT QUELLE, REFERENZ, DATEINAME, DATEITYP, STATUS FROM DATEN_SCAN").fetchall()
    finally:
        con.close()


def dateien(u):
    return sorted(p.name for p in (u["tmp"] / "ablage" / "test").rglob("*") if p.is_file())


def test_voller_abruf_mit_anmeldung_seiten_und_lp2(umgebung):
    assert lauf(umgebung, "--abrufen", "test") == 0
    namen = dateien(umgebung)
    assert len(namen) == 10                                    # 5 Rechnungen x (PDF + CSV), 2 Seiten
    assert "INV100000.pdf" in namen and "INV100004.csv" in namen
    zeilen = lp2_zeilen(umgebung)
    assert len(zeilen) == 10
    assert {z[0] for z in zeilen} == {"TEST"} and {z[4] for z in zeilen} == {"NEU"}
    assert {z[3] for z in zeilen} == {"PDF", "CSV"}
    assert mock_portal.Zustand.anmeldungen == 1


def test_zweiter_lauf_holt_nichts_doppelt_und_nutzt_sitzung(umgebung):
    assert lauf(umgebung, "--abrufen", "test") == 0
    vorher = mock_portal.Zustand.downloads
    assert lauf(umgebung, "--abrufen", "test") == 0
    assert mock_portal.Zustand.downloads == vorher             # nichts erneut geladen
    assert mock_portal.Zustand.anmeldungen == 1                # Sitzung aus dem Profil
    assert len(dateien(umgebung)) == 10 and len(lp2_zeilen(umgebung)) == 10


def test_nur_neuere_rechnungen(umgebung):
    assert lauf(umgebung, "--abrufen", "test", "--seit-tagen", "15") == 0
    assert dateien(umgebung) == ["INV100000.csv", "INV100000.pdf", "INV100001.csv", "INV100001.pdf"]


def test_captcha_haelt_an_statt_es_zu_umgehen(umgebung):
    mock_portal.Zustand.modus = "captcha"
    assert lauf(umgebung, "--abrufen", "test") == 3
    assert dateien(umgebung) == []
    assert list((umgebung["tmp"] / "protokoll").glob("fehler_test_*.png"))


def test_falsches_passwort_meldet_anmeldung(umgebung, monkeypatch):
    monkeypatch.setenv("TEST_PASSWORT", "falsch")
    assert lauf(umgebung, "--abrufen", "test") == 3


def test_fehlende_zugangsdaten_sind_konfigurationsfehler(umgebung, monkeypatch):
    monkeypatch.delenv("TEST_BENUTZER")
    assert lauf(umgebung, "--abrufen", "test") == 2


def test_lp2_nicht_erreichbar_wird_nachgeholt(umgebung, monkeypatch):
    monkeypatch.setenv("LP2_ODBC", "sqlite:" + str(umgebung["tmp"] / "gibtsnicht" / "x.db"))
    assert lauf(umgebung, "--abrufen", "test") == 1           # Dateien da, LP2 offen
    assert len(dateien(umgebung)) == 10
    monkeypatch.setenv("LP2_ODBC", f"sqlite:{umgebung['db']}")
    assert lauf(umgebung, "--nachholen") == 0
    assert len(lp2_zeilen(umgebung)) == 10
    assert lauf(umgebung, "--nachholen") == 0                 # nichts mehr offen
    assert len(lp2_zeilen(umgebung)) == 10


def test_ohne_lp2(umgebung):
    assert lauf(umgebung, "--abrufen", "test", "--ohne-lp2") == 0
    assert len(dateien(umgebung)) == 10 and lp2_zeilen(umgebung) == []


def test_leere_zugangsdaten_sind_konfigurationsfehler(umgebung, monkeypatch):
    monkeypatch.setenv("TEST_BENUTZER", "")
    assert lauf(umgebung, "--abrufen", "test") == 2


def test_portalname_gross_geschrieben(umgebung):
    assert lauf(umgebung, "--abrufen", "TEST", "--ohne-lp2") == 0


def test_unbekanntes_portal(umgebung):
    assert lauf(umgebung, "--abrufen", "fedex") == 2


def test_unbekannter_schritt(umgebung):
    k = yaml.safe_load(Path(umgebung["konfig"]).read_text(encoding="utf-8"))
    k["portale"]["test"]["zur_liste"] = [{"tanze": "x"}]
    Path(umgebung["konfig"]).write_text(yaml.safe_dump(k), encoding="utf-8")
    assert lauf(umgebung, "--abrufen", "test") == 2


def test_lp2_sql_und_parameter():
    sql = lade_anweisungen(HIER.parent / "lp2.sql")
    assert set(sql) >= {"daten_scan_vorhanden", "daten_scan_einfuegen"}
    text, werte = _umsetzen("INSERT INTO T (A,B) VALUES (:b, :a) -- x::int", {"a": 1, "b": 2})
    assert text.count("?") == 2 and werte == [2, 1]


def test_echte_portalvorlagen_sind_gueltig():
    k = rechnungsabruf.lade_konfig(HIER.parent / "portale.yaml")
    assert set(k["portale"]) == {"ups", "dhl_express", "dhl_paket", "dhl_freight", "fedex", "dachser", "dpd", "gls", "dsv", "ksef", "b2brouter"}
    import zugang
    for name, pk in k["portale"].items():
        if pk.get("art") == "b2brouter":
            assert zugang.variablen(pk) == ["API_KEY"] and pk["api"]["basis_url"].startswith("https://")
            continue
        if pk.get("art") == "ksef":
            assert zugang.variablen(pk) == ["NIP", "KSEF_TOKEN"] and pk["api"]["umgebung"] == "produktion"
            continue
        assert pk["anmeldung"]["angemeldet_wenn"] and pk["liste"]["downloads"], name
        assert zugang.variablen(pk) == ["BENUTZER", "PASSWORT"], name


def test_sicherer_dateiname():
    assert sicherer_name('ZIT/06:67*238?') == "ZIT_06_67_238"
    assert sicherer_name("Logistyka Wisła S.A.") == "Logistyka Wisła S.A"     # Buchstaben aller Sprachen bleiben
    assert sicherer_name('a\\b<c>d|e"f') == "a_b_c_d_e_f"


def test_lp2_hinweis_bei_fehlendem_unixodbc(monkeypatch):
    import billbot
    fehler = OSError("dlopen(pyodbc.so): Library not loaded: /opt/homebrew/opt/unixodbc/lib/libodbc.2.dylib")
    assert "brew install unixodbc" in billbot.lp2_hinweis(fehler)
    monkeypatch.setenv("LP2_ODBC", "Driver={X};")
    assert "ODBC-Treiber" in billbot.lp2_hinweis(Exception("[IM002] Data source name not found"))
    assert billbot.lp2_hinweis(Exception("Timeout")) == ""
