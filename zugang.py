"""Zugangsdaten für die Portale.

Reihenfolge beim Lesen einer Variable wie UPS_PASSWORT:
  1. Umgebungsvariable bzw. .env, wenn dort ein Wert steht
  2. Passwortspeicher des Betriebssystems (Windows: Anmeldeinformationsverwaltung,
     macOS: Schlüsselbund), Dienstname "BillBot"

Gespeichert wird nur im Passwortspeicher, nie in einer Datei. Passwörter werden
von hier aus nie zurückgegeben, nur ob eines hinterlegt ist.
"""
from __future__ import annotations

import os
import re
import sys

DIENST = "BillBot"
_VAR = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


def _tresor():
    """Das keyring-Modul, wenn ein echter Passwortspeicher da ist, sonst None."""
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:
        return None
    try:
        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
    except Exception:
        return None
    return keyring


def tresor_name() -> str | None:
    if not _tresor():
        return None
    if sys.platform.startswith("win"):
        return "Windows-Anmeldeinformationsverwaltung"
    if sys.platform == "darwin":
        return "macOS-Schlüsselbund"
    return "Passwortspeicher"


def ist_passwort(name: str) -> bool:
    return bool(re.search(r"PASS|KENNWORT|SECRET|TOKEN|KEY", name, re.I))


def holen(name: str) -> str | None:
    wert = os.environ.get(name)
    if wert and wert.strip():
        return wert
    k = _tresor()
    if k:
        try:
            wert = k.get_password(DIENST, name)
        except Exception:
            wert = None
        if wert:
            return wert
    return None


def quelle(name: str) -> str | None:
    """'env', 'tresor' oder None – woher der Wert käme."""
    wert = os.environ.get(name)
    if wert and wert.strip():
        return "env"
    k = _tresor()
    if k:
        try:
            if k.get_password(DIENST, name):
                return "tresor"
        except Exception:
            pass
    return None


def speichern(name: str, wert: str) -> None:
    k = _tresor()
    if not k:
        raise RuntimeError("Kein Passwortspeicher verfügbar – Zugangsdaten bitte in .env eintragen")
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError("Ungültiger Name")
    k.set_password(DIENST, name, wert)


def loeschen(name: str) -> None:
    k = _tresor()
    if not k:
        return
    try:
        k.delete_password(DIENST, name)
    except Exception:
        pass  # war nicht gespeichert


def variablen(portal_konfig: dict) -> list[str]:
    """Alle ${VAR} aus Anmeldung und Start-URL eines Portals, in Reihenfolge."""
    gefunden: list[str] = []

    def durchsuche(x):
        if isinstance(x, str):
            for v in _VAR.findall(x):
                if v not in gefunden:
                    gefunden.append(v)
        elif isinstance(x, dict):
            for y in x.values():
                durchsuche(y)
        elif isinstance(x, list):
            for y in x:
                durchsuche(y)

    durchsuche(portal_konfig.get("start_url"))
    durchsuche(portal_konfig.get("anmeldung"))
    durchsuche(portal_konfig.get("zur_liste"))
    return gefunden


def uebersicht(portal_konfig: dict) -> list[dict]:
    """Für die Oberfläche: Name, Art, Woher, und beim Benutzer den Wert (Passwort nie)."""
    ergebnis = []
    for name in variablen(portal_konfig):
        q = quelle(name)
        pw = ist_passwort(name)
        ergebnis.append(dict(name=name, art="passwort" if pw else "benutzer", quelle=q,
                             wert=None if pw or not q else holen(name)))
    return ergebnis
