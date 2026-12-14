"""Kundenkonten je Portal.

Ein Portal (UPS, DHL Express …) kann mehrere Kundenkonten haben, jedes mit eigenen
Zugangsdaten, eigenem Ablageordner und eigenem Browserprofil. Die Konten stehen in
konten.yaml neben portale.yaml (nicht im Repository, weil kundenbezogen):

    ups:
      - id: haupt
        name: Hauptkonto
        ordner: \\\\server\\scan\\UPS\\Haupt      # optional
      - id: werk2
        name: Werk 2
        aktiv: false

Hat ein Portal keine Einträge, gibt es genau ein Konto "standard". Es nutzt die
bisherigen Zugangsdaten (z. B. UPS_BENUTZER) und legt wie bisher in
<ablage>/<portal>/ ab.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from pathlib import Path

import yaml

STANDARD = "standard"
_sperre = threading.Lock()


def datei(konfig: dict) -> Path:
    return konfig["konten_datei"]


def _lesen(konfig: dict) -> dict:
    d = datei(konfig)
    if not d.exists():
        return {}
    daten = yaml.safe_load(d.read_text(encoding="utf-8")) or {}
    return daten if isinstance(daten, dict) else {}


def _schreiben(konfig: dict, daten: dict) -> None:
    d = datei(konfig)
    d.parent.mkdir(parents=True, exist_ok=True)
    kopf = ("# BillBot – Kundenkonten je Portal. Wird von der Web-Oberfläche gepflegt.\n"
            "# Zugangsdaten stehen nicht hier, sondern im Passwortspeicher des Systems.\n")
    tmp = d.with_suffix(".tmp")
    tmp.write_text(kopf + yaml.safe_dump(daten, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tmp.replace(d)


def liste(konfig: dict, portal: str) -> list[dict]:
    """Konten eines Portals; ohne Einträge das Standardkonto."""
    eintraege = _lesen(konfig).get(portal) or []
    konten = []
    for e in eintraege:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        konten.append(dict(id=str(e["id"]), name=str(e.get("name") or e["id"]),
                           ordner=(str(e["ordner"]).strip() or None) if e.get("ordner") else None,
                           aktiv=bool(e.get("aktiv", True)), virtuell=False,
                           kunde=(str(e["kunde"]).strip() or None) if e.get("kunde") else None))
    if not konten:
        konten.append(dict(id=STANDARD, name="Standard", ordner=None, aktiv=True, virtuell=True, kunde=None))
    return konten


def finden(konfig: dict, portal: str, konto_id: str) -> dict | None:
    return next((k for k in liste(konfig, portal) if k["id"] == konto_id), None)


def neue_id(name: str, vorhanden: set[str]) -> str:
    basis = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    basis = re.sub(r"[^a-z0-9]+", "-", basis).strip("-")[:30] or "konto"
    if basis == STANDARD:
        basis = "konto"
    kandidat, n = basis, 2
    while kandidat in vorhanden:
        kandidat, n = f"{basis}-{n}", n + 1
    return kandidat


def speichern(konfig: dict, portal: str, konto_id: str | None, name: str, ordner: str | None,
              aktiv: bool = True, kunde: str | None = None) -> dict:
    """Legt ein Konto an (konto_id None) oder ändert es. Gibt das Konto zurück."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Bitte einen Namen für das Konto angeben")
    ordner = (ordner or "").strip() or None
    kunde = (kunde or "").strip()[:80] or None
    with _sperre:
        daten = _lesen(konfig)
        eintraege = [e for e in (daten.get(portal) or []) if isinstance(e, dict) and e.get("id")]
        if konto_id == STANDARD and not eintraege:
            # Das bisher nur gedachte Standardkonto wird zu einem echten Eintrag
            eintraege.append({"id": STANDARD})
        if konto_id:
            eintrag = next((e for e in eintraege if e["id"] == konto_id), None)
            if eintrag is None:
                raise ValueError("Konto nicht gefunden")
        else:
            eintrag = {"id": neue_id(name, {str(e["id"]) for e in eintraege})}
            eintraege.append(eintrag)
        eintrag["name"] = name
        if ordner:
            eintrag["ordner"] = ordner
        else:
            eintrag.pop("ordner", None)
        if kunde:
            eintrag["kunde"] = kunde
        else:
            eintrag.pop("kunde", None)
        if aktiv:
            eintrag.pop("aktiv", None)
        else:
            eintrag["aktiv"] = False
        daten[portal] = eintraege
        _schreiben(konfig, daten)
    return finden(konfig, portal, eintrag["id"])


def entfernen(konfig: dict, portal: str, konto_id: str) -> None:
    with _sperre:
        daten = _lesen(konfig)
        eintraege = [e for e in (daten.get(portal) or []) if isinstance(e, dict) and e.get("id") != konto_id]
        if eintraege:
            daten[portal] = eintraege
        else:
            daten.pop(portal, None)
        _schreiben(konfig, daten)


def ablage_ordner(konfig: dict, portal: str, konto: dict) -> Path:
    """Zielordner eines Kontos (ohne Jahres-Unterordner)."""
    if konto.get("ordner"):
        p = Path(konto["ordner"]).expanduser()
        return p if p.is_absolute() else (konfig["konfig_ordner"] / p).resolve()
    if konto["id"] == STANDARD:
        return konfig["ablage_ordner"] / portal
    return konfig["ablage_ordner"] / portal / konto["id"]


def profil_ordner(konfig: dict, portal: str, konto: dict) -> Path:
    if konto["id"] == STANDARD:
        return konfig["profil_ordner"] / portal
    return konfig["profil_ordner"] / portal / konto["id"]


def ordner_pruefen(konfig: dict, portal: str, konto: dict) -> str | None:
    """Legt den Zielordner an. Gibt eine Fehlermeldung zurück oder None."""
    ziel = ablage_ordner(konfig, portal, konto)
    try:
        ziel.mkdir(parents=True, exist_ok=True)
        probe = ziel / ".billbot-schreibtest"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        return f"Ordner {ziel} ist nicht beschreibbar ({e.strerror or e})"
    return None


def alle_ordner(konfig: dict) -> list[Path]:
    """Alle Ablageordner (für die Freigabe von Dateien in der Oberfläche)."""
    ordner = [konfig["ablage_ordner"]]
    for portal in konfig["portale"]:
        for k in liste(konfig, portal):
            ordner.append(ablage_ordner(konfig, portal, k))
    return ordner
