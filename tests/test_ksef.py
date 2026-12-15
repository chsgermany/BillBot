"""KSeF (Polen): Anmeldung mit Token, Eingangsrechnungen abrufen, Ablage je Lieferant, Fehlerfälle."""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
sys.path.insert(0, str(HIER))

import billbot  # noqa: E402
import ksef  # noqa: E402
import mock_ksef  # noqa: E402

LP2_SQL = """
-- name: daten_scan_vorhanden
SELECT 1 FROM DATEN_SCAN WHERE PRUEFSUMME = :pruefsumme;

-- name: daten_scan_einfuegen
INSERT INTO DATEN_SCAN (QUELLE, REFERENZ, DATEINAME, PRUEFSUMME, LIEFERANT, LIEFERANT_USTID, BETRAG, WAEHRUNG,
                        RECHNUNGSDATUM, EXTERN_ID, ART, KUNDE_ID)
VALUES (:quelle, :referenz, :dateiname, :pruefsumme, :lieferant, :lieferant_ustid, :betrag, :waehrung,
        :rechnungsdatum, :extern_id, :art, :kunde_id);
"""


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    mock_ksef.ZUSTAND = mock_ksef.Zustand()
    server = mock_ksef.starte()
    k = yaml.safe_load((HIER.parent / "portale.yaml").read_text(encoding="utf-8"))
    pk = k["portale"]["ksef"]
    pk["api"]["basis_url"] = f"http://127.0.0.1:{server.server_port}/v2"
    k["portale"] = {"ksef": pk}
    db = tmp_path / "lp2.sqlite"
    con = sqlite3.connect(db)
    con.execute("""CREATE TABLE DATEN_SCAN (QUELLE TEXT, REFERENZ TEXT, DATEINAME TEXT, PRUEFSUMME TEXT,
                   LIEFERANT TEXT, LIEFERANT_USTID TEXT, BETRAG TEXT, WAEHRUNG TEXT, RECHNUNGSDATUM TEXT,
                   EXTERN_ID TEXT, ART TEXT, KUNDE_ID TEXT)""")
    con.commit()
    con.close()
    (tmp_path / "lp2.sql").write_text(LP2_SQL, encoding="utf-8")
    k.update(ablage_ordner=str(tmp_path / "ablage"), profil_ordner=str(tmp_path / "profile"),
             protokoll_ordner=str(tmp_path / "protokoll"), konten_datei=str(tmp_path / "konten.yaml"),
             lp2={"aktiv": True, "sql_datei": str(tmp_path / "lp2.sql")})
    k.pop("browser", None)
    datei = tmp_path / "portale.yaml"
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("KSEF_NIP", mock_ksef.NIP)
    monkeypatch.setenv("KSEF_KSEF_TOKEN", mock_ksef.TOKEN)
    monkeypatch.setenv("LP2_ODBC", f"sqlite:{db}")
    monkeypatch.setattr(ksef.time, "sleep", lambda s: None)
    yield datei, tmp_path, db
    server.shutdown()


def lauf(datei, *arg):
    return billbot.main(["--konfig", str(datei), *arg])


def dateien(tmp):
    basis = tmp / "ablage" / "ksef"
    return sorted(str(p.relative_to(basis)) for p in basis.rglob("*") if p.is_file())


def protokoll(tmp):
    return "".join(p.read_text(encoding="utf-8") for p in (tmp / "protokoll").glob("abruf_*.log"))


def test_abruf_je_lieferant_mit_ksef_nummer(umgebung):
    datei, tmp, db = umgebung
    assert lauf(datei, "--abrufen", "ksef") == 0
    jahr = str(datetime.now(timezone.utc).year) if all(
        r["issueDate"][:4] == str(datetime.now(timezone.utc).year) for r in mock_ksef.ZUSTAND.rechnungen) else None
    namen = dateien(tmp)
    assert len(namen) == 3
    assert sum(n.startswith("Trans-Pol Spedycja Sp. z o.o/") for n in namen) == 2
    assert sum(n.startswith("Logistyka Wisła S.A/") for n in namen) == 1
    r1 = mock_ksef.ZUSTAND.rechnungen[0]
    assert any(n.endswith(f"_{r1['ksefNumber']}.xml") and "FV_2026_12_001" in n for n in namen), namen
    if jahr:
        assert all(f"/{jahr}/" in n for n in namen)
    inhalt = next((tmp / "ablage" / "ksef").rglob(f"*{r1['ksefNumber']}.xml")).read_bytes()
    assert b"<Faktura" in inhalt and b"FV/2026/12/001" in inhalt
    # Abfrage: Käufer-Sicht, dauerhafte Speicherung, sortiert
    a = mock_ksef.ZUSTAND.abfragen[0]
    assert a["subjectType"] == "Subject2" and a["dateRange"]["dateType"] == "PermanentStorage"
    assert a["sortOrder"] == "Asc" and a["dateRange"]["restrictToPermanentStorageHwmDate"] is True
    zeilen = sqlite3.connect(db).execute(
        "SELECT REFERENZ, LIEFERANT, LIEFERANT_USTID, BETRAG, WAEHRUNG, EXTERN_ID, ART, KUNDE_ID, QUELLE "
        "FROM DATEN_SCAN ORDER BY REFERENZ").fetchall()
    assert ("FV/2026/12/001", "Trans-Pol Spedycja Sp. z o.o.", "7010000001", "4920.0", "PLN",
            r1["ksefNumber"], "KSeF FA", mock_ksef.NIP, "KSEF") in zeilen
    assert len(zeilen) == 3


def test_zweiter_lauf_laedt_nichts_doppelt(umgebung):
    datei, tmp, db = umgebung
    assert lauf(datei, "--abrufen", "ksef") == 0
    assert len(mock_ksef.ZUSTAND.downloads) == 3
    assert lauf(datei, "--abrufen", "ksef") == 0
    assert len(mock_ksef.ZUSTAND.downloads) == 3          # nur Metadaten abgefragt
    assert len(dateien(tmp)) == 3
    neu = mock_ksef.ZUSTAND.neue("FV/2026/12/003", datetime.now(timezone.utc) - timedelta(hours=2),
                                 "Trans-Pol Spedycja Sp. z o.o.", "7010000001", 99.0)
    assert lauf(datei, "--abrufen", "ksef") == 0
    assert mock_ksef.ZUSTAND.downloads[-1] == neu and len(dateien(tmp)) == 4
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM DATEN_SCAN").fetchone()[0] == 4


def test_nur_bestimmte_lieferanten(umgebung):
    datei, tmp, _ = umgebung
    k = yaml.safe_load(datei.read_text(encoding="utf-8"))
    k["portale"]["ksef"]["api"].update(nur_lieferanten=["952-000-00-02"], je_lieferant=False)
    datei.write_text(yaml.safe_dump(k, allow_unicode=True), encoding="utf-8")
    assert lauf(datei, "--abrufen", "ksef") == 0
    namen = dateien(tmp)
    assert len(namen) == 1 and namen[0].count("/") == 1 and "12_2026_LOG" in namen[0]


def test_falscher_token(umgebung, monkeypatch):
    datei, tmp, _ = umgebung
    monkeypatch.setenv("KSEF_KSEF_TOKEN", "falsch")
    assert lauf(datei, "--abrufen", "ksef") == 2
    assert "KSeF-Anmeldung abgelehnt (450" in protokoll(tmp) and "Nieprawidłowy token" in protokoll(tmp)
    assert mock_ksef.ZUSTAND.downloads == []


def test_fehlende_oder_falsche_nip(umgebung, monkeypatch):
    datei, tmp, _ = umgebung
    monkeypatch.setenv("KSEF_NIP", "123")
    assert lauf(datei, "--abrufen", "ksef") == 2
    assert "NIP fehlt oder ist ungültig" in protokoll(tmp)
    monkeypatch.delenv("KSEF_KSEF_TOKEN")
    assert lauf(datei, "--abrufen", "ksef") == 2


def test_seiten_obergrenze_und_lange_zeitraeume(umgebung, monkeypatch):
    datei, tmp, _ = umgebung
    monkeypatch.setattr(ksef, "SEITE", 1)
    mock_ksef.ZUSTAND.grenze = 2                                   # erzwingt isTruncated
    alt = mock_ksef.ZUSTAND.neue("FV/2026/06/777", datetime.now(timezone.utc) - timedelta(days=150),
                                 "Logistyka Wisła S.A.", "9520000002", 10.0)
    assert lauf(datei, "--abrufen", "ksef", "--seit-tagen", "200") == 0
    assert len(dateien(tmp)) == 4 and alt in mock_ksef.ZUSTAND.downloads
    spannen = [(ksef._zeit(a["dateRange"]["to"], None) - ksef._zeit(a["dateRange"]["from"], None)).days
               for a in mock_ksef.ZUSTAND.abfragen]
    assert max(spannen) <= ksef.MAX_TAGE and len({a["dateRange"]["from"] for a in mock_ksef.ZUSTAND.abfragen}) >= 3
    assert any(a["pageOffset"] == "1" for a in mock_ksef.ZUSTAND.abfragen)


def test_token_erneuern_und_zu_viele_anfragen(umgebung):
    datei, tmp, _ = umgebung
    mock_ksef.ZUSTAND.einmal_429 = True
    mock_ksef.ZUSTAND.ablauf_nach_abfragen = 0                     # acc-1 läuft nach der 1. Abfrage ab
    assert lauf(datei, "--abrufen", "ksef") == 0
    assert "POST /v2/auth/token/refresh" in mock_ksef.ZUSTAND.anfragen
    assert len(dateien(tmp)) == 3


def test_kein_browser_und_keine_testrechnung(umgebung):
    datei, _, _ = umgebung
    assert lauf(datei, "--anmelden", "ksef") == 2
    assert lauf(datei, "--testrechnung", "ksef", "--datei", str(datei)) == 2


def test_oberflaeche_zeigt_nip_und_token(umgebung):
    import keyring
    import billbot_web
    from test_zugang import Speicher
    keyring.set_keyring(Speicher())
    datei, _, _ = umgebung
    app = billbot_web.BillBotWeb(datei, demo=False)
    p = next(p for p in app.status()["portale"] if p["key"] == "ksef")
    assert p["art"] == "ksef" and p["name"] == "KSeF (Polen)"
    with pytest.raises(ValueError):
        app.starten("anmelden", "ksef", False, None)
    with pytest.raises(ValueError):
        app.b2b_kunden("ksef", "standard")
    felder = app.konto_lesen("ksef", "standard")["felder"]
    assert [f["name"] for f in felder] == ["NIP", "KSEF_TOKEN"]
    assert [f["art"] for f in felder] == ["benutzer", "passwort"]
