"""Eintrag der Rechnungsdateien in die LP2-Tabelle DATEN_SCAN.

Die SQL-Anweisungen stehen in lp2.sql (Blöcke "-- name: ..."), damit Spalten
ohne Programmänderung an LP2SQL.tds.xml angepasst werden können.
Parameter werden als :name geschrieben und hier in ?-Platzhalter umgesetzt.

Verbindung über die Umgebungsvariable LP2_ODBC:
  - ODBC-Verbindungszeichenfolge, z. B. "DSN=LP2;UID=...;PWD=..."
  - oder "sqlite:<datei>" (nur für Tests)
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

_PARAM = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")


def lade_anweisungen(datei: Path) -> dict[str, str]:
    anweisungen: dict[str, str] = {}
    name = None
    zeilen: list[str] = []
    for zeile in datei.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*--\s*name:\s*(\w+)", zeile)
        if m:
            if name:
                anweisungen[name] = "\n".join(zeilen).strip().rstrip(";")
            name, zeilen = m.group(1), []
        elif name and not zeile.strip().startswith("--"):
            zeilen.append(zeile)
    if name:
        anweisungen[name] = "\n".join(zeilen).strip().rstrip(";")
    return anweisungen


def _umsetzen(sql: str, werte: dict) -> tuple[str, list]:
    reihenfolge: list = []

    def ersetze(m):
        reihenfolge.append(werte[m.group(1)])
        return "?"

    return _PARAM.sub(ersetze, sql), reihenfolge


class Lp2:
    def __init__(self, sql_datei: Path, verbindung: str | None = None):
        self.sql = lade_anweisungen(sql_datei)
        for pflicht in ("daten_scan_vorhanden", "daten_scan_einfuegen"):
            if pflicht not in self.sql:
                raise ValueError(f"{sql_datei}: Block '-- name: {pflicht}' fehlt")
        verbindung = verbindung or os.environ.get("LP2_ODBC")
        if not verbindung:
            raise ValueError("LP2_ODBC ist nicht gesetzt")
        if verbindung.startswith("sqlite:"):
            self.con = sqlite3.connect(verbindung[len("sqlite:"):])
        else:
            import pyodbc  # erst hier, damit der Abruf ohne ODBC-Treiber läuft

            self.con = pyodbc.connect(verbindung, autocommit=False)

    def _ausfuehren(self, name: str, werte: dict):
        sql, param = _umsetzen(self.sql[name], werte)
        cur = self.con.cursor()
        cur.execute(sql, param)
        return cur

    def eintragen(self, werte: dict) -> bool:
        """Legt den DATEN_SCAN-Eintrag an. False, wenn er schon existiert."""
        if self._ausfuehren("daten_scan_vorhanden", werte).fetchone():
            return False
        try:
            self._ausfuehren("daten_scan_einfuegen", werte)
            self.con.commit()
        except Exception:
            self.con.rollback()
            raise
        return True

    def schliessen(self):
        try:
            self.con.close()
        except Exception:
            pass
