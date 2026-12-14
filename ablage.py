"""Ablage der Rechnungsdateien und Status (welche Rechnung ist schon geholt)."""
from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

_UNERLAUBT = re.compile(r"[^0-9A-Za-zÄÖÜäöüß._ -]+")


def sicherer_name(text: str, max_len: int = 120) -> str:
    """Dateiname ohne Sonderzeichen, die Windows oder Freigaben stören."""
    name = _UNERLAUBT.sub("_", text or "").strip(" ._")
    return (name or "datei")[:max_len]


def sha256(pfad: Path) -> str:
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


class Status:
    """SQLite-Datei neben der Ablage: verhindert doppelte Downloads und merkt
    sich, ob der Eintrag in LP2 DATEN_SCAN schon geklappt hat. Konto 'standard'
    ist das einzige Konto eines Portals ohne eigene Kontenliste."""

    def __init__(self, datei: Path):
        datei.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(datei)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS geladen (
                 portal TEXT NOT NULL,
                 rechnungsnr TEXT NOT NULL,
                 datei TEXT NOT NULL,
                 sha256 TEXT NOT NULL,
                 geladen_am TEXT NOT NULL,
                 lp2_ok INTEGER NOT NULL DEFAULT 0,
                 lp2_fehler TEXT,
                 konto TEXT NOT NULL DEFAULT 'standard',
                 PRIMARY KEY (portal, rechnungsnr, datei))"""
        )
        spalten = {r[1] for r in self.db.execute("PRAGMA table_info(geladen)")}
        if "konto" not in spalten:  # Statusdatei aus der Zeit vor den Konten
            self.db.execute("ALTER TABLE geladen ADD COLUMN konto TEXT NOT NULL DEFAULT 'standard'")
        self.db.commit()

    def hat_rechnung(self, portal: str, konto: str, rechnungsnr: str) -> bool:
        r = self.db.execute(
            "SELECT 1 FROM geladen WHERE portal=? AND konto=? AND rechnungsnr=?", (portal, konto, rechnungsnr)
        ).fetchone()
        return r is not None

    def hat_pruefsumme(self, portal: str, konto: str, pruefsumme: str) -> bool:
        r = self.db.execute(
            "SELECT 1 FROM geladen WHERE portal=? AND konto=? AND sha256=?", (portal, konto, pruefsumme)
        ).fetchone()
        return r is not None

    def eintragen(self, portal: str, konto: str, rechnungsnr: str, datei: Path, pruefsumme: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO geladen (portal, konto, rechnungsnr, datei, sha256, geladen_am, lp2_ok)"
            " VALUES (?,?,?,?,?,?,0)",
            (portal, konto, rechnungsnr, str(datei), pruefsumme, datetime.now().isoformat(timespec="seconds")),
        )
        self.db.commit()

    def lp2_offen(self) -> list[tuple[str, str, str, str, str]]:
        return self.db.execute(
            "SELECT portal, konto, rechnungsnr, datei, sha256 FROM geladen WHERE lp2_ok=0 ORDER BY geladen_am"
        ).fetchall()

    def schliessen(self) -> None:
        self.db.close()

    def lp2_ergebnis(self, portal: str, rechnungsnr: str, datei: str, ok: bool, fehler: str | None = None):
        self.db.execute(
            "UPDATE geladen SET lp2_ok=?, lp2_fehler=? WHERE portal=? AND rechnungsnr=? AND datei=?",
            (1 if ok else 0, fehler, portal, rechnungsnr, datei),
        )
        self.db.commit()


class Ablage:
    def __init__(self, status: Status):
        self.status = status

    def uebernehmen(self, portal: str, konto: str, ordner: Path, rechnungsnr: str, temp_datei: Path,
                    vorgeschlagen: str, datum: datetime | None = None) -> Path | None:
        """Verschiebt eine heruntergeladene Datei nach <ordner>/<jahr>/ (Ordner des Kontos).
        Gibt None zurück, wenn genau diese Datei (gleiche Prüfsumme) schon da ist."""
        pruef = sha256(temp_datei)
        if self.status.hat_pruefsumme(portal, konto, pruef):
            temp_datei.unlink(missing_ok=True)
            return None
        jahr = str((datum or datetime.now()).year)
        ziel_ordner = ordner / jahr
        ziel_ordner.mkdir(parents=True, exist_ok=True)
        endung = Path(vorgeschlagen).suffix.lower() or ".pdf"
        basis = sicherer_name(rechnungsnr)
        stamm = Path(sicherer_name(vorgeschlagen)).stem
        name = basis if stamm in ("", basis) else f"{basis}_{stamm}"
        ziel = ziel_ordner / f"{name}{endung}"
        n = 2
        while ziel.exists():
            ziel = ziel_ordner / f"{name}-{n}{endung}"
            n += 1
        shutil.move(str(temp_datei), ziel)
        self.status.eintragen(portal, konto, rechnungsnr, ziel, pruef)
        return ziel
