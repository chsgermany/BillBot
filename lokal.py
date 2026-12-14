"""Lokale Portaleinstellungen, die über portale.yaml gelegt werden.

portale.yaml kommt aus dem Repository und enthält die Vorgaben. Was jemand in der
Oberfläche ändert – derzeit die Adresse (start_url) eines Portals –, steht in
portale.lokal.yaml neben portale.yaml (nicht im Repository). So überschreibt ein
Update von portale.yaml die eigene Änderung nicht.

    ups:
      start_url: https://billing.ups.com/de/
"""
from __future__ import annotations

import threading
from pathlib import Path
from urllib.parse import urlparse

import yaml

_sperre = threading.Lock()
AENDERBAR = ("start_url",)


def lesen(datei: Path) -> dict:
    if not datei.exists():
        return {}
    daten = yaml.safe_load(datei.read_text(encoding="utf-8")) or {}
    return daten if isinstance(daten, dict) else {}


def anwenden(konfig: dict, datei: Path) -> None:
    """Legt die lokalen Werte über die Portale und merkt sich die Vorgaben."""
    lokal = lesen(datei)
    for key, pk in konfig["portale"].items():
        pk["start_url_vorgabe"] = pk.get("start_url")
        eigen = lokal.get(key) if isinstance(lokal.get(key), dict) else {}
        for feld in AENDERBAR:
            if eigen.get(feld):
                pk[feld] = str(eigen[feld])


def pruefe_url(url: str) -> str:
    url = (url or "").strip()
    teile = urlparse(url)
    if teile.scheme not in ("http", "https") or not teile.netloc or " " in url:
        raise ValueError("Bitte eine vollständige Adresse angeben, z. B. https://billing.ups.com/")
    return url


def setze_start_url(konfig: dict, portal: str, url: str | None) -> str:
    """Speichert eine eigene Adresse; leer = zurück zur Vorgabe. Gibt die gültige Adresse zurück."""
    if portal not in konfig["portale"]:
        raise ValueError("Portal unbekannt")
    pk = konfig["portale"][portal]
    url = (url or "").strip()
    if url:
        url = pruefe_url(url)
    datei = konfig["lokal_datei"]
    with _sperre:
        daten = lesen(datei)
        eintrag = daten.get(portal) if isinstance(daten.get(portal), dict) else {}
        if url and url != pk.get("start_url_vorgabe"):
            eintrag["start_url"] = url
        else:
            eintrag.pop("start_url", None)
        if eintrag:
            daten[portal] = eintrag
        else:
            daten.pop(portal, None)
        datei.parent.mkdir(parents=True, exist_ok=True)
        kopf = ("# BillBot – eigene Portaleinstellungen, gehen vor portale.yaml.\n"
                "# Wird von der Web-Oberfläche gepflegt.\n")
        tmp = datei.with_suffix(".tmp")
        tmp.write_text(kopf + yaml.safe_dump(daten, allow_unicode=True, sort_keys=False), encoding="utf-8")
        tmp.replace(datei)
    pk["start_url"] = url or pk.get("start_url_vorgabe")
    return pk["start_url"]
