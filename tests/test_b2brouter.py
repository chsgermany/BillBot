"""E-Rechnungen über B2Brouter: Abruf je Kunde, Metadaten für LP2, kein Doppeltes, Fehlerfälle."""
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
import mock_b2brouter  # noqa: E402

LP2_SQL = """
-- name: daten_scan_vorhanden
SELECT 1 FROM DATEN_SCAN WHERE PRUEFSUMME = :pruefsumme;

-- name: daten_scan_einfuegen
INSERT INTO DATEN_SCAN (QUELLE, REFERENZ, DATEINAME, PRUEFSUMME, KUNDE, LIEFERANT, LIEFERANT_USTID, BETRAG, WAEHRUNG,
                        RECHNUNGSDATUM, EXTERN_ID, ART)
VALUES (:quelle, :referenz, :dateiname, :pruefsumme, :kunde, :lieferant, :lieferant_ustid, :betrag, :waehrung,
        :rechnungsdatum, :extern_id, :art);
"""


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    mock_b2brouter.ZUSTAND = mock_b2brouter.Zustand()
    server = mock_b2brouter.starte()
    k = yaml.safe_load((HIER.parent / "portale.yaml").read_text(encoding="utf-8"))
    pk = k["portale"]["b2brouter"]
    pk["api"]["basis_url"] = f"http://127.0.0.1:{server.server_port}"
    k["portale"] = {"b2brouter": pk}
    db = tmp_path / "lp2.sqlite"
    con = sqlite3.connect(db)
    con.execute("""CREATE TABLE DATEN_SCAN (QUELLE TEXT, REFERENZ TEXT, DATEINAME TEXT, PRUEFSUMME TEXT, KUNDE TEXT,
                   LIEFERANT TEXT, LIEFERANT_USTID TEXT, BETRAG TEXT, WAEHRUNG TEXT, RECHNUNGSDATUM TEXT,
                   EXTERN_ID TEXT, ART TEXT)""")
    con.commit()
    con.close()
    (tmp_path / "lp2.sql").write_text(LP2_SQL, encoding="utf-8")
    k.update(ablage_ordner=str(tmp_path / "ablage"), profil_ordner=str(tmp_path / "profile"),
             protokoll_ordner=str(tmp_path / "protokoll"), konten_datei=str(tmp_path / "konten.yaml"),
             lp2={"aktiv": True, "sql_datei": str(tmp_path / "lp2.sql")})
    k.pop("browser", None)
    datei = tmp_path / "portale.yaml"
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("B2BROUTER_API_KEY", mock_b2brouter.SCHLUESSEL)   # Standardkonto
    monkeypatch.setenv("LP2_ODBC", f"sqlite:{db}")
    yield datei, tmp_path, db
    server.shutdown()


def lauf(datei, *arg):
    return billbot.main(["--konfig", str(datei), *arg])


def dateien(tmp):
    return sorted(str(p.relative_to(tmp / "ablage" / "b2brouter")) for p in (tmp / "ablage" / "b2brouter").rglob("*")
                  if p.is_file())


def test_abruf_je_kunde_mit_original_und_ansicht(umgebung):
    datei, tmp, db = umgebung
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    assert dateien(tmp) == [
        "Kunde Nord GmbH/2026/RE-2026-17.xml", "Kunde Nord GmbH/2026/RE-2026-17_ansicht.pdf",
        "Kunde Nord GmbH/2026/RE-2026-18.xml", "Kunde Nord GmbH/2026/RE-2026-18_ansicht.pdf",
        "Kunde Süd AG/2026/8800123_ansicht.pdf", "Kunde Süd AG/2026/8800123_original.xml"]
    assert b"<Invoice" in (tmp / "ablage/b2brouter/Kunde Nord GmbH/2026/RE-2026-17.xml").read_bytes()
    # alle Rechnungen bei B2Brouter quittiert
    assert mock_b2brouter.ZUSTAND.quittiert == {5001, 5002, 6001}
    # Lieferant auch dann, wenn er in der Liste fehlt (Einzelabruf)
    assert any(a.startswith("GET /invoices/5002") and "/as/" not in a for a in mock_b2brouter.ZUSTAND.anfragen)
    con = sqlite3.connect(db)
    zeilen = con.execute("""SELECT REFERENZ, KUNDE, LIEFERANT, LIEFERANT_USTID, BETRAG, WAEHRUNG, RECHNUNGSDATUM,
                            EXTERN_ID, ART, QUELLE FROM DATEN_SCAN ORDER BY DATEINAME""").fetchall()
    con.close()
    assert len(zeilen) == 6
    original = [z for z in zeilen if z[8] == "E-Rechnung"]
    assert ("RE-2026-18", "Kunde Nord GmbH", "UPS Deutschland S.à r.l. & Co. OHG", "DE822222222", "89.9", "EUR",
            "2026-12-08", "5002", "E-Rechnung", "PEPPOL") in original
    assert ("8800123", "Kunde Süd AG", "DACHSER SE", "DE833333333", "1250.0", "EUR",
            "2026-11-20", "6001", "E-Rechnung", "PEPPOL") in original
    assert {z[8] for z in zeilen} == {"E-Rechnung", "Ansicht"}


def test_zweiter_lauf_holt_nichts_doppelt(umgebung):
    datei, tmp, db = umgebung
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    vorher = dateien(tmp)
    # auch wenn das Quittieren nicht geklappt hätte: Doppelte erkennt BillBot selbst
    mock_b2brouter.ZUSTAND.quittiert.clear()
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    assert dateien(tmp) == vorher
    assert mock_b2brouter.ZUSTAND.quittiert == {5001, 5002, 6001}
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM DATEN_SCAN").fetchone()[0] == 6


def test_neue_rechnung_kommt_dazu(umgebung):
    datei, tmp, _ = umgebung
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    mock_b2brouter.ZUSTAND.rechnungen[202].append(mock_b2brouter.Zustand._r(
        6002, "8800124", "2026-12-12", 310.0, "DACHSER SE", "DE833333333"))
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    assert "Kunde Süd AG/2026/8800124.xml" in dateien(tmp)


def test_nur_bestimmte_kunden_und_ohne_pdf(umgebung):
    datei, tmp, _ = umgebung
    k = yaml.safe_load(datei.read_text(encoding="utf-8"))
    k["portale"]["b2brouter"]["api"].update(konten=["Kunde Süd AG"], pdf_ansicht=False, quittieren=False)
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    assert dateien(tmp) == ["Kunde Süd AG/2026/8800123_original.xml"]
    assert mock_b2brouter.ZUSTAND.quittiert == set()


def test_datumsfilter_geht_an_b2brouter(umgebung):
    datei, _, _ = umgebung
    assert lauf(datei, "--abrufen", "b2brouter", "--seit-tagen", "7") == 0
    assert any("date_from=" in a for a in mock_b2brouter.ZUSTAND.anfragen)


def test_falscher_schluessel(umgebung, monkeypatch):
    datei, tmp, _ = umgebung
    monkeypatch.setenv("B2BROUTER_API_KEY", "falsch")
    assert lauf(datei, "--abrufen", "b2brouter") == 2
    log = next((tmp / "protokoll").glob("abruf_*.log")).read_text(encoding="utf-8")
    assert "lehnt den API-Schlüssel ab" in log


def test_fehlender_schluessel(umgebung, monkeypatch):
    datei, tmp, _ = umgebung
    monkeypatch.delenv("B2BROUTER_API_KEY")
    assert lauf(datei, "--abrufen", "b2brouter") == 2
    assert "API_KEY fehlt" in next((tmp / "protokoll").glob("abruf_*.log")).read_text(encoding="utf-8")


def test_zu_viele_anfragen_wird_wiederholt(umgebung):
    datei, tmp, _ = umgebung
    mock_b2brouter.ZUSTAND.einmal_429 = True
    assert lauf(datei, "--abrufen", "b2brouter") == 0
    assert len(dateien(tmp)) == 6


def test_kein_browser_fuer_api_portal(umgebung):
    datei, _, _ = umgebung
    assert lauf(datei, "--manuell", "b2brouter") == 2
    assert lauf(datei, "--aufzeichnen", "b2brouter") == 2


def test_ansicht_nach_kunden(umgebung):
    """Die Oberfläche kennt die Kunden aus den E-Rechnungen und den eingetragenen Kunden der Konten."""
    import keyring
    import billbot_web
    from test_zugang import Speicher
    keyring.set_keyring(Speicher())
    datei, tmp, _ = umgebung
    k = yaml.safe_load(datei.read_text(encoding="utf-8"))
    k["portale"]["ups"] = yaml.safe_load((HIER.parent / "portale.yaml").read_text(encoding="utf-8"))["portale"]["ups"]
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    assert lauf(datei, "--abrufen", "b2brouter") == 0

    app = billbot_web.BillBotWeb(datei, demo=False)
    # gespeichertes Standardkonto: Name „Standard“ ist kein Kunde
    app.konto_speichern("ups", "standard", "Standard", None, True, None)
    assert app.kunde_von()[("ups", "standard")] is None
    app.konto_speichern("ups", None, "UPS 4711", None, True, None, kunde="Kunde Nord GmbH")
    app.konto_speichern("ups", None, "Werk Ost", None, True, None)
    # Für B2Brouter wird kein Kunde gespeichert: die Kunden kommen aus den Rechnungen
    app.konto_speichern("b2brouter", "standard", "Standard", None, True, None, kunde="Egal")

    s = app.status()
    b2b = next(p for p in s["portale"] if p["key"] == "b2brouter")["konten"][0]
    assert b2b["kunde"] is None
    assert [(x["name"], x["rechnungen"]) for x in b2b["kunden"]] == [("Kunde Nord GmbH", 2), ("Kunde Süd AG", 1)]
    ups = {x["name"]: x["kunde"] for x in next(p for p in s["portale"] if p["key"] == "ups")["konten"]}
    assert ups == {"Standard": None, "UPS 4711": "Kunde Nord GmbH", "Werk Ost": None}

    nord = app.rechnungen(kunde="kunde nord gmbh")
    assert {r["rechnungsnr"] for r in nord} == {"RE-2026-17", "RE-2026-18"}
    assert all(r["kunde"] == "Kunde Nord GmbH" for r in nord)
    assert {r["rechnungsnr"] for r in app.rechnungen(kunde="Kunde Süd AG")} == {"8800123"}
    assert app.rechnungen(kunde="-") == []
    assert len(app.rechnungen()) == 6


BEISPIELE = HIER.parent / "beispiele"


def test_testrechnung_xml_einspielen_und_abrufen(umgebung):
    datei, tmp, db = umgebung
    assert lauf(datei, "--testrechnung", "b2brouter", "--datei", str(BEISPIELE / "testrechnung-xrechnung.xml"),
                "--kunde", "Kunde Süd AG") == 0
    imp = mock_b2brouter.ZUSTAND.importe
    assert imp == [dict(konto=202, typ="application/octet-stream", issued="false", send_after_import="false")]
    assert "Kunde Süd AG/2026/TEST-2026-0001_original.xml" in dateien(tmp)
    assert b"Musterspedition" in (tmp / "ablage/b2brouter/Kunde Süd AG/2026/TEST-2026-0001_original.xml").read_bytes()
    zeile = sqlite3.connect(db).execute(
        "SELECT LIEFERANT, BETRAG FROM DATEN_SCAN WHERE REFERENZ='TEST-2026-0001' AND ART='E-Rechnung'").fetchone()
    assert zeile == ("Musterspedition Test GmbH", "1011.5")


def test_testrechnung_zugferd_pdf(umgebung):
    datei, tmp, _ = umgebung
    assert lauf(datei, "--testrechnung", "b2brouter", "--datei", str(BEISPIELE / "testrechnung-zugferd.pdf"),
                "--kunde", "101") == 0
    # eingespielt wird die eingebettete XML, nicht die PDF
    assert "Kunde Nord GmbH/2026/TEST-2026-0002_original.xml" in dateien(tmp)
    log = next((tmp / "protokoll").glob("abruf_*.log")).read_text(encoding="utf-8")
    assert "ZUGFeRD-PDF testrechnung-zugferd.pdf – eingebettete factur-x.xml" in log


def test_testrechnung_fehlerfaelle(umgebung, tmp_path):
    datei, tmp, _ = umgebung
    beispiel = str(BEISPIELE / "testrechnung-xrechnung.xml")
    # mehrere Kunden, keiner gewählt
    assert lauf(datei, "--testrechnung", "b2brouter", "--datei", beispiel) == 2
    assert lauf(datei, "--testrechnung", "b2brouter", "--datei", beispiel, "--kunde", "Gibt es nicht") == 2
    # reine PDF ohne XML
    from pypdf import PdfWriter
    pdf = tmp_path / "nur.pdf"
    w = PdfWriter(); w.add_blank_page(200, 200); w.write(pdf)
    assert lauf(datei, "--testrechnung", "b2brouter", "--datei", str(pdf), "--kunde", "101") == 2
    (tmp_path / "x.txt").write_text("hallo")
    assert lauf(datei, "--testrechnung", "b2brouter", "--datei", str(tmp_path / "x.txt"), "--kunde", "101") == 2
    assert mock_b2brouter.ZUSTAND.importe == []
    log = "".join(p.read_text(encoding="utf-8") for p in (tmp / "protokoll").glob("abruf_*.log"))
    assert "keine eingebettete XML-Rechnung" in log and "Mehrere Kunden" in log


def test_testrechnung_nur_in_der_sandbox():
    import b2brouter
    assert b2brouter.Client("test_abc").ist_test()
    assert b2brouter.Client("stag_abc", "https://api-staging.b2brouter.net").ist_test()
    assert b2brouter.Client("egal", "http://127.0.0.1:8790").ist_test()
    assert not b2brouter.Client("prod_abc").ist_test()
    assert not b2brouter.Client("abc123").ist_test()


def test_testrechnung_ueber_die_oberflaeche(umgebung):
    import time
    import keyring
    import billbot_web
    from test_zugang import Speicher
    keyring.set_keyring(Speicher())
    datei, tmp, _ = umgebung
    app = billbot_web.BillBotWeb(datei, demo=False)
    d = app.b2b_kunden("b2brouter", "standard")
    assert d["test"] and [k["name"] for k in d["kunden"]] == ["Kunde Nord GmbH", "Kunde Süd AG"]
    with pytest.raises(ValueError):
        app.starten("testrechnung", "b2brouter", False, None)          # nur mit Datei
    with pytest.raises(ValueError):
        app.testrechnung_starten("b2brouter", "standard", "202", "leer.xml", b"")
    app.testrechnung_starten("b2brouter", "standard", "202", "../../böse name.pdf",
                             (BEISPIELE / "testrechnung-zugferd.pdf").read_bytes())
    for _ in range(300):
        if app.lauf.code is not None:
            break
        time.sleep(0.1)
    assert app.lauf.code == 0, list(app.lauf.zeilen) if hasattr(app.lauf, "zeilen") else None
    assert "Kunde Süd AG/2026/TEST-2026-0002_original.xml" in dateien(tmp)
    hochgeladen = list((tmp / "ablage" / "_testrechnungen").iterdir())
    assert len(hochgeladen) == 1 and hochgeladen[0].parent.name == "_testrechnungen"
