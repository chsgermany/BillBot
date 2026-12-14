"""Zugangsdaten für die Portale, je Kundenkonto.

In portale.yaml stehen Platzhalter wie ${BENUTZER} und ${PASSWORT}. Beim Abruf eines
Kontos (Portal p, Konto k) sucht BillBot den Wert in dieser Reihenfolge:

  1. Umgebungsvariable bzw. .env  P_K_NAME        z. B. UPS_WERK2_PASSWORT
  2. Passwortspeicher             "p:k:NAME"      z. B. ups:werk2:PASSWORT
  3. nur Standardkonto:           P_NAME aus .env bzw. Passwortspeicher (bisherige Namen,
                                  z. B. UPS_BENUTZER)
  4. NAME selbst aus .env bzw. Passwortspeicher (für eigene Platzhalter)

Leere Werte zählen nicht. Gespeichert wird nur im Passwortspeicher des Betriebssystems
(Windows: Anmeldeinformationsverwaltung, macOS: Schlüsselbund, Dienst "BillBot"), nie in
einer Datei. Passwörter gibt dieses Modul nie an die Oberfläche zurück.
"""
from __future__ import annotations

import os
import re
import sys

DIENST = "BillBot"
STANDARD = "standard"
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


def _env_name(*teile: str) -> str:
    return "_".join(re.sub(r"[^A-Za-z0-9]+", "_", t).upper() for t in teile)


def _env(name: str) -> str | None:
    wert = os.environ.get(name)
    return wert if wert and wert.strip() else None


def _aus_tresor(schluessel: str) -> str | None:
    k = _tresor()
    if not k:
        return None
    try:
        return k.get_password(DIENST, schluessel) or None
    except Exception:
        return None


def _kandidaten(name: str, portal: str | None, konto: str | None) -> list[tuple[str, str]]:
    """(art, schlüssel) in Suchreihenfolge; art ist 'env' oder 'tresor'."""
    k: list[tuple[str, str]] = []
    if portal and konto:
        k += [("env", _env_name(portal, konto, name)), ("tresor", f"{portal}:{konto}:{name}")]
        if konto == STANDARD:
            k += [("env", _env_name(portal, name)), ("tresor", _env_name(portal, name))]
    k += [("env", name), ("tresor", name)]
    return k


def _suchen(name, portal, konto) -> tuple[str | None, str | None]:
    for art, schluessel in _kandidaten(name, portal, konto):
        wert = _env(schluessel) if art == "env" else _aus_tresor(schluessel)
        if wert:
            return wert, art
    return None, None


def holen(name: str, portal: str | None = None, konto: str | None = None) -> str | None:
    return _suchen(name, portal, konto)[0]


def quelle(name: str, portal: str | None = None, konto: str | None = None) -> str | None:
    """'env', 'tresor' oder None – woher der Wert käme."""
    return _suchen(name, portal, konto)[1]


def speichern(name: str, wert: str, portal: str | None = None, konto: str | None = None) -> None:
    k = _tresor()
    if not k:
        raise RuntimeError("Kein Passwortspeicher verfügbar – Zugangsdaten bitte in .env eintragen")
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError("Ungültiger Name")
    k.set_password(DIENST, f"{portal}:{konto}:{name}" if portal and konto else name, wert)


def loeschen(name: str, portal: str | None = None, konto: str | None = None) -> None:
    """Entfernt die gespeicherten Werte dieses Kontos (beim Standardkonto auch die alten Namen)."""
    k = _tresor()
    if not k:
        return
    for art, schluessel in _kandidaten(name, portal, konto):
        if art != "tresor" or (portal and schluessel == name):
            continue  # globale Einträge gehören nicht zu einem Konto
        try:
            k.delete_password(DIENST, schluessel)
        except Exception:
            pass


def variablen(portal_konfig: dict) -> list[str]:
    """Alle ${VAR} aus Start-URL, Anmeldung, Weg zur Liste und API-Einstellungen eines Portals."""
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
    durchsuche(portal_konfig.get("api"))
    return gefunden


def uebersicht(portal_konfig: dict, portal: str | None = None, konto: str | None = None) -> list[dict]:
    """Für die Oberfläche: Name, Art, Woher, und beim Benutzer den Wert (Passwort nie)."""
    ergebnis = []
    for name in variablen(portal_konfig):
        wert, q = _suchen(name, portal, konto)
        pw = ist_passwort(name)
        ergebnis.append(dict(name=name, art="passwort" if pw else "benutzer", quelle=q,
                             wert=None if pw else wert))
    return ergebnis
