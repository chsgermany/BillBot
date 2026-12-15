#!/usr/bin/env python3
"""BillBot – Rechnungsabruf DHL / UPS / FedEx / DACHSER per Browser-Automatisierung (Playwright).

Lädt Rechnungen aus den Kundenportalen (UPS Billing Center, DHL Express MyBill,
DHL Paket Geschäftskundenportal, DHL Freight, FedEx Billing Online, DACHSER eLogistics), je Kundenkonto
in dessen Ablageordner, und trägt sie in die LP2-Tabelle DATEN_SCAN ein.

Aufrufe:
  python billbot.py --abrufen alle            alle aktiven Portale abholen
  python billbot.py --abrufen ups --sichtbar  alle UPS-Konten, Browser sichtbar
  python billbot.py --abrufen ups:werk2       nur das Konto werk2
  python billbot.py --konten                  Portale, Konten und Ordner auflisten
  python billbot.py --anmelden dhl_express    einmal von Hand anmelden (MFA)
  python billbot.py --manuell ups             selbst klicken, Downloads werden abgelegt
  python billbot.py --aufzeichnen ups         Playwright-Recorder zum Finden der Selektoren
  python billbot.py --nachholen               offene LP2-Einträge nachtragen

Rückgabecodes: 0 = ok, 1 = Fehler bei mindestens einem Portal,
               2 = Aufruf/Konfiguration falsch, 3 = Anmeldung von Hand nötig,
               4 = Portal lehnt den automatischen Zugriff ab
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml
from playwright.sync_api import Error as PwError
from playwright.sync_api import Page, TimeoutError as PwTimeout, sync_playwright

import b2brouter
import ksef
import zugferd
import konten
import lokal
import zugang
from ablage import Ablage, Status
from lp2 import Lp2

log = logging.getLogger("billbot")


class KonfigFehler(Exception):
    pass


class AnmeldungNoetig(Exception):
    pass


class PortalGesperrt(AnmeldungNoetig):
    """Das Portal lehnt den automatischen Zugriff ab (Bot-Erkennung). Wird nie umgangen."""


# Seiten, mit denen Portale automatische Zugriffe abweisen; je Portal ergänzbar (gesperrt_wenn)
GESPERRT_VORGABE = ["text=/Access Denied/i"]


def gesperrt_selektoren(pk: dict) -> list[str]:
    return list(pk.get("gesperrt_wenn") or []) + GESPERRT_VORGABE


def gesperrt_text(page: Page, pk: dict) -> str | None:
    for sel in gesperrt_selektoren(pk):
        try:
            loc = page.locator(sel).first
            if loc.is_visible():
                return " ".join(loc.inner_text(timeout=2000).split())[:160]
        except PwError:
            continue
    return None


def gesperrt_fehler(kennung: str, text: str | None) -> PortalGesperrt:
    return PortalGesperrt(
        f"{kennung}: Das Portal hat den automatischen Zugriff abgelehnt"
        f"{f' („{text}“)' if text else ''}. Das ist die Bot-Erkennung des Dienstleisters, nicht dein Konto. "
        f"Rechnungen dort mit „Selbst herunterladen“ holen (BillBot legt sie ab) oder den "
        f"Rechnungsversand des Dienstleisters per E-Mail/EDI nutzen.")


# --------------------------------------------------------------------------- Konfiguration

def lade_konfig(datei: Path) -> dict:
    if not datei.exists():
        raise KonfigFehler(f"Konfiguration {datei} nicht gefunden")
    k = yaml.safe_load(datei.read_text(encoding="utf-8")) or {}
    basis = datei.resolve().parent
    for schluessel, vorgabe in (("ablage_ordner", "rechnungen"), ("profil_ordner", "profile"),
                                ("protokoll_ordner", "protokoll")):
        k[schluessel] = (basis / os.path.expandvars(k.get(schluessel, vorgabe))).resolve()
    k["konfig_ordner"] = basis
    k["konten_datei"] = (basis / os.path.expandvars(k.get("konten_datei", "konten.yaml"))).resolve()
    lp2 = k.setdefault("lp2", {})
    lp2["sql_datei"] = (basis / lp2.get("sql_datei", "lp2.sql")).resolve()
    if not k.get("portale"):
        raise KonfigFehler("Abschnitt 'portale' fehlt")
    # Eigene Einstellungen aus der Oberfläche (z. B. geänderte Portaladresse)
    k["lokal_datei"] = (basis / os.path.expandvars(k.get("lokal_datei", "portale.lokal.yaml"))).resolve()
    try:
        lokal.anwenden(k, k["lokal_datei"])
    except yaml.YAMLError as e:
        raise KonfigFehler(f"{k['lokal_datei'].name} ist fehlerhaft: {e}")
    return k


_VAR = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


@dataclass
class Ziel:
    """Ein Kundenkonto eines Portals: wohin abgelegt wird, welches Browserprofil gilt."""
    portal: str
    konto: dict
    ordner: Path
    profil: Path

    @property
    def konto_id(self) -> str:
        return self.konto["id"]

    @property
    def kennung(self) -> str:
        return self.portal if self.konto_id == konten.STANDARD else f"{self.portal}:{self.konto_id}"


_AKTUELL: Ziel | None = None   # Konto, dessen Zugangsdaten ${...} gerade liefert


def ersetze_variablen(text):
    if not isinstance(text, str):
        return text

    def ers(m):
        z = _AKTUELL
        wert = zugang.holen(m.group(1), z.portal if z else None, z.konto_id if z else None)
        if not wert:
            wo = f"Konto „{z.konto['name']}“ von {z.portal}" if z else "dieses Portal"
            raise KonfigFehler(f"{m.group(1)} fehlt für {wo} – in der Oberfläche beim Konto hinterlegen "
                               f"(oder: python billbot.py --zugang {z.kennung if z else '<portal>'})")
        return wert

    return _VAR.sub(ers, text)


# --------------------------------------------------------------------------- Browser

def starte_kontext(pw, konfig: dict, profil: Path, sichtbar: bool):
    profil.mkdir(parents=True, exist_ok=True)
    b = konfig.get("browser") or {}
    optionen = dict(
        user_data_dir=str(profil),
        headless=not sichtbar,
        accept_downloads=True,
        locale=b.get("sprache", "de-DE"),
        viewport={"width": 1400, "height": 900},
    )
    pfad = os.environ.get("RA_BROWSER_PFAD") or b.get("pfad")
    if pfad:
        kontext = pw.chromium.launch_persistent_context(executable_path=pfad, **optionen)
    else:
        # Reihenfolge der Browser, z. B. [chrome, msedge]; zuletzt das mit Playwright installierte Chromium
        kanaele = os.environ.get("RA_BROWSER_KANAL", b.get("kanal") or "")
        if isinstance(kanaele, str):
            kanaele = [k.strip() for k in kanaele.split(",")]
        kanaele = [k for k in kanaele if k and k.lower() != "chromium"] + [None]
        kontext, letzter_fehler = None, None
        for kanal in kanaele:
            try:
                kontext = pw.chromium.launch_persistent_context(
                    **optionen, **({"channel": kanal} if kanal else {}))
                log.debug("Browser: %s", kanal or "Chromium")
                break
            except PwError as e:
                letzter_fehler = e
                log.info("Browser '%s' nicht verfügbar – nächster", kanal or "chromium")
        if kontext is None:
            raise letzter_fehler
    kontext.set_default_timeout(int(b.get("timeout_s", 30)) * 1000)
    return kontext


def sichtbar_jetzt(page: Page, selektor: str) -> bool:
    try:
        return page.locator(selektor).first.is_visible()
    except PwError:
        return False


def fuehre_schritte(page: Page, schritte: list | None, zeile=None):
    """Kleine Ablaufsprache aus portale.yaml. Selektoren sind Playwright-Selektoren
    (CSS, text=..., role=...). Mit zeile gesetzt wirkt 'klick_in_zeile' innerhalb der Tabellenzeile."""
    for schritt in schritte or []:
        if not isinstance(schritt, dict) or len(schritt) != 1:
            raise KonfigFehler(f"Schritt muss genau einen Befehl haben: {schritt}")
        befehl, arg = next(iter(schritt.items()))
        log.debug("Schritt %s %s", befehl, arg if befehl != "fuelle" else arg.get("feld"))
        if befehl == "geh_zu":
            page.goto(ersetze_variablen(arg), wait_until="domcontentloaded")
        elif befehl == "klick":
            page.locator(arg).first.click()
        elif befehl == "klick_in_zeile":
            if zeile is None:
                raise KonfigFehler("klick_in_zeile nur innerhalb von 'downloads' erlaubt")
            zeile.locator(arg).first.click()
        elif befehl == "fuelle":
            page.locator(arg["feld"]).first.fill(ersetze_variablen(str(arg["wert"])))
        elif befehl == "druecke":
            page.locator(arg["feld"]).first.press(arg.get("taste", "Enter"))
        elif befehl == "waehle":
            page.locator(arg["feld"]).first.select_option(ersetze_variablen(str(arg["wert"])))
        elif befehl == "warte_auf":
            page.locator(arg).first.wait_for(state="visible")
        elif befehl == "warte_ms":
            page.wait_for_timeout(int(arg))
        elif befehl == "warte_netz":
            try:
                page.wait_for_load_state("networkidle", timeout=int(arg or 15000))
            except PwTimeout:
                pass
        elif befehl == "wenn_sichtbar":
            if sichtbar_jetzt(page, arg["selektor"]):
                fuehre_schritte(page, arg.get("dann"), zeile)
            else:
                fuehre_schritte(page, arg.get("sonst"), zeile)
        else:
            raise KonfigFehler(f"Unbekannter Schritt '{befehl}'")


def warte_auf_zustand(page: Page, angemeldet: str, mensch: list[str], sekunden: float,
                      gesperrt: list[str] | None = None) -> str:
    """Gibt 'angemeldet', 'mensch' (Captcha/MFA sichtbar), 'gesperrt' oder 'zeit' zurück."""
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        if sichtbar_jetzt(page, angemeldet):
            return "angemeldet"
        if gesperrt and any(sichtbar_jetzt(page, s) for s in gesperrt):
            return "gesperrt"
        if any(sichtbar_jetzt(page, s) for s in mensch):
            return "mensch"
        page.wait_for_timeout(500)
    return "zeit"


def anmelden(page: Page, pk: dict, portal: str, sichtbar: bool):
    a = pk.get("anmeldung") or {}
    angemeldet = a.get("angemeldet_wenn")
    if not angemeldet:
        raise KonfigFehler(f"{portal}: anmeldung.angemeldet_wenn fehlt")
    mensch = a.get("mensch_noetig_wenn") or []
    warte_s = float(a.get("warte_s", 15))

    gesperrt = gesperrt_selektoren(pk)
    zustand = warte_auf_zustand(page, angemeldet, [], warte_s, gesperrt)
    if zustand == "angemeldet":
        log.info("%s: Sitzung noch gültig", portal)
        return
    if zustand == "gesperrt":
        raise gesperrt_fehler(portal, gesperrt_text(page, pk))
    if a.get("schritte"):
        log.info("%s: melde an", portal)
        try:
            fuehre_schritte(page, a["schritte"])
        except PwTimeout:
            # Anmeldefeld kam nicht – oft, weil das Portal den Zugriff schon abgewiesen hat
            text = gesperrt_text(page, pk)
            if text:
                raise gesperrt_fehler(portal, text)
            raise
        zustand = warte_auf_zustand(page, angemeldet, mensch, float(a.get("nach_anmeldung_s", 30)), gesperrt)
        if zustand == "angemeldet":
            return
        if zustand == "gesperrt":
            raise gesperrt_fehler(portal, gesperrt_text(page, pk))
    # Captcha, Zwei-Faktor oder unbekannte Seite: nie automatisch umgehen,
    # sondern einen Menschen fragen.
    if sichtbar:
        log.warning("%s: Bitte im Browserfenster die Anmeldung abschließen (Captcha/Code). "
                    "Ich warte bis zu 5 Minuten.", portal)
        if warte_auf_zustand(page, angemeldet, [], 300) == "angemeldet":
            return
    raise AnmeldungNoetig(
        f"{portal}: Anmeldung braucht einen Menschen ({'Captcha/Zwei-Faktor' if zustand == 'mensch' else 'Anmeldeseite unbekannt oder Daten falsch'}). "
        f"Einmal 'python billbot.py --anmelden {portal}' ausführen.")


def lies_text(zeile, selektor: str | None) -> str:
    if not selektor:
        return ""
    if selektor == "zeile":
        try:
            return " ".join(zeile.inner_text(timeout=5000).split())
        except PwError:
            return ""
    loc = zeile.locator(selektor).first
    try:
        if loc.count() == 0:
            return ""
        return " ".join(loc.inner_text(timeout=5000).split())
    except PwError:
        return ""


def parse_datum(text: str, formate) -> datetime | None:
    if not text:
        return None
    for f in ([formate] if isinstance(formate, str) else (formate or [])):
        try:
            return datetime.strptime(text.strip(), f)
        except ValueError:
            continue
    return None


def speichere_download(download, ablage: Ablage, z: Ziel, rechnungsnr: str, datum) -> Path | None:
    vorschlag = download.suggested_filename or "rechnung.pdf"
    tmp = Path(tempfile.mkdtemp(prefix="ra_")) / vorschlag
    download.save_as(str(tmp))
    ziel = ablage.uebernehmen(z.portal, z.konto_id, z.ordner, rechnungsnr, tmp, vorschlag, datum)
    try:
        tmp.parent.rmdir()
    except OSError:
        pass
    return ziel


def lade_liste(page: Page, pk: dict, z: Ziel, ablage: Ablage, seit: datetime | None) -> int:
    portal = z.kennung
    liste = pk.get("liste") or {}
    if not liste.get("zeilen") or not liste.get("downloads"):
        raise KonfigFehler(f"{portal}: liste.zeilen und liste.downloads sind Pflicht")
    muster = re.compile(liste["nummer_muster"]) if liste.get("nummer_muster") else None
    neu = 0
    for seite in range(1, int(liste.get("max_seiten", 20)) + 1):
        try:
            page.locator(liste["zeilen"]).first.wait_for(state="visible",
                                                         timeout=int(liste.get("warte_s", 20)) * 1000)
        except PwTimeout:
            log.info("%s: keine Rechnungszeilen gefunden (Seite %d)", portal, seite)
            break
        zeilen = page.locator(liste["zeilen"])
        anzahl = zeilen.count()
        log.info("%s: Seite %d, %d Zeilen", portal, seite, anzahl)
        aelter_gefunden = False
        for i in range(anzahl):
            zeile = zeilen.nth(i)
            nr = lies_text(zeile, liste.get("rechnungsnummer"))
            if muster:
                m = muster.search(nr)
                nr = (m.group(1) if m and m.groups() else m.group(0)) if m else ""
            if not nr:
                continue
            datum = parse_datum(lies_text(zeile, liste.get("datum")), liste.get("datum_format"))
            if seit and datum and datum < seit:
                aelter_gefunden = True
                continue
            if ablage.status.hat_rechnung(z.portal, z.konto_id, nr):
                continue
            for dl in liste["downloads"]:
                try:
                    fuehre_schritte(page, dl.get("vorher"), zeile)
                    with page.expect_download(timeout=int(dl.get("timeout_s", 60)) * 1000) as info:
                        if dl.get("klick_in_zeile"):
                            zeile.locator(dl["klick_in_zeile"]).first.click()
                        else:
                            page.locator(dl["klick"]).first.click()
                    ziel = speichere_download(info.value, ablage, z, nr, datum)
                    if ziel:
                        neu += 1
                        log.info("%s: %s -> %s", portal, nr, ziel)
                    fuehre_schritte(page, dl.get("nachher"), zeile)
                except PwTimeout:
                    if dl.get("optional"):
                        continue
                    raise
        if liste.get("liste_absteigend", True) and aelter_gefunden:
            break
        weiter = liste.get("naechste_seite")
        if not weiter or not sichtbar_jetzt(page, weiter):
            break
        knopf = page.locator(weiter).first
        if not knopf.is_enabled() or knopf.get_attribute("aria-disabled") == "true":
            break
        knopf.click()
        page.wait_for_timeout(int(liste.get("seitenwechsel_ms", 1500)))
    return neu


def bildschirmfoto(page, konfig, portal):
    try:
        konfig["protokoll_ordner"].mkdir(parents=True, exist_ok=True)
        pfad = konfig["protokoll_ordner"] / f"fehler_{portal.replace(':', '_')}_{datetime.now():%Y%m%d_%H%M%S}.png"
        page.screenshot(path=str(pfad), full_page=True)
        log.error("%s: Bildschirmfoto %s", portal, pfad)
    except Exception:
        pass


def abrufen(pw, konfig: dict, z: Ziel, ablage: Ablage, sichtbar: bool, seit) -> int:
    global _AKTUELL
    pk = konfig["portale"][z.portal]
    _AKTUELL = z
    # Fehlende Zugangsdaten vor dem Browserstart melden
    for name in zugang.variablen(pk):
        ersetze_variablen("${" + name + "}")
    kontext = starte_kontext(pw, konfig, z.profil, sichtbar)
    page = kontext.pages[0] if kontext.pages else kontext.new_page()
    try:
        page.goto(ersetze_variablen(pk["start_url"]), wait_until="domcontentloaded")
        anmelden(page, pk, z.kennung, sichtbar)
        fuehre_schritte(page, pk.get("zur_liste"))
        return lade_liste(page, pk, z, ablage, seit)
    except PortalGesperrt:
        bildschirmfoto(page, konfig, z.kennung)
        raise
    except Exception as e:
        bildschirmfoto(page, konfig, z.kennung)
        text = gesperrt_text(page, pk)
        if text:
            raise gesperrt_fehler(z.kennung, text) from e
        raise
    finally:
        _AKTUELL = None
        kontext.close()


API_ARTEN = ("b2brouter", "ksef")
API_FEHLER = (b2brouter.B2BFehler, ksef.KsefFehler)


def ist_api_portal(pk: dict) -> bool:
    return pk.get("art") in API_ARTEN


def api_client(konfig: dict, z: Ziel) -> b2brouter.Client:
    global _AKTUELL
    api = konfig["portale"][z.portal].get("api") or {}
    _AKTUELL = z
    try:
        schluessel = ersetze_variablen(api.get("api_key", "${API_KEY}"))
        basis = ersetze_variablen(api.get("basis_url") or b2brouter.STANDARD_URL)
    finally:
        _AKTUELL = None
    return b2brouter.Client(schluessel, basis, str(api["version"]) if api.get("version") else None)


def testrechnung(konfig: dict, z: Ziel, datei: Path, kunde: str | None) -> dict:
    """Spielt eine Rechnungsdatei als empfangene Rechnung in die B2Brouter-Sandbox ein.
    ZUGFeRD/Factur-X-PDFs: die eingebettete XML wird eingespielt."""
    client = api_client(konfig, z)
    if not client.ist_test():
        raise KonfigFehler("Testrechnungen nur mit einem Sandbox-Schlüssel (beginnt mit test_) – "
                           "im Echtbetrieb kämen sonst Rechnungen in die Buchhaltung echter Kunden.")
    inhalt = datei.read_bytes()
    if zugferd.ist_pdf(inhalt):
        try:
            inhalt, name = zugferd.xml_aus_pdf(inhalt)
        except zugferd.KeinZugferd as e:
            raise KonfigFehler(str(e))
        log.info("%s: ZUGFeRD-PDF %s – eingebettete %s wird eingespielt", z.kennung, datei.name, name)
    elif not zugferd.ist_rechnungs_xml(inhalt):
        raise KonfigFehler(f"{datei.name} ist weder eine XML-Rechnung (UBL/CII/XRechnung) noch eine ZUGFeRD-PDF")
    try:
        accounts = client.konten()
        if not accounts:
            raise KonfigFehler("Im B2Brouter-Zugang gibt es noch keinen Account – bitte dort einen Kunden anlegen")
        if kunde:
            ziel = next((a for a in accounts if kunde.casefold() in
                         (str(b2brouter.konto_id(a, "id")).casefold(), b2brouter.konto_name(a).casefold())), None)
            if not ziel:
                raise KonfigFehler(f"Kunde '{kunde}' nicht gefunden. Vorhanden: "
                                   + ", ".join(b2brouter.konto_name(a) for a in accounts))
        elif len(accounts) == 1:
            ziel = accounts[0]
        else:
            raise KonfigFehler("Mehrere Kunden vorhanden, bitte mit --kunde wählen: "
                               + ", ".join(b2brouter.konto_name(a) for a in accounts))
        r = client.importieren(b2brouter.konto_id(ziel, "id"), inhalt)
    except b2brouter.B2BAnmeldung as e:
        raise KonfigFehler(str(e))
    log.info("%s: Testrechnung %s bei %s eingespielt (B2Brouter-ID %s)", z.kennung, r.get("number") or "?",
             b2brouter.konto_name(ziel), r.get("id") or "?")
    return r


def ksef_client(konfig: dict, z: Ziel) -> ksef.Client:
    global _AKTUELL
    api = konfig["portale"][z.portal].get("api") or {}
    _AKTUELL = z
    try:
        nip = ersetze_variablen(str(api.get("nip", "${NIP}")))
        token = ersetze_variablen(str(api.get("token", "${KSEF_TOKEN}")))
        basis = ksef.basis_url(api.get("umgebung"), ersetze_variablen(api["basis_url"]) if api.get("basis_url") else None)
    except ksef.KsefFehler as e:
        raise KonfigFehler(str(e))
    finally:
        _AKTUELL = None
    try:
        return ksef.Client(nip, token, basis)
    except ksef.KsefAnmeldung as e:
        raise KonfigFehler(f"{z.kennung}: {e}")


def abrufen_api(konfig: dict, z: Ziel, ablage: Ablage, seit) -> int:
    """E-Rechnungen über eine API (B2Brouter, KSeF) – kein Browser."""
    api = konfig["portale"][z.portal].get("api") or {}
    if konfig["portale"][z.portal].get("art") == "ksef":
        client = ksef_client(konfig, z)
        try:
            return ksef.abrufen(client, ablage, z.portal, z.konto_id, z.ordner, log, seit,
                                nur_lieferanten=api.get("nur_lieferanten") or None,
                                je_lieferant=api.get("je_lieferant", True))
        except ksef.KsefAnmeldung as e:
            raise KonfigFehler(str(e))
    client = api_client(konfig, z)
    try:
        return b2brouter.abrufen(
            client, ablage, z.portal, z.konto_id, z.ordner, log, seit,
            nur_konten=api.get("konten") if isinstance(api.get("konten"), list) else None,
            pdf_ansicht=api.get("pdf_ansicht", True), quittieren=api.get("quittieren", True),
            konto_feld=api.get("konto_feld", "id"))
    except b2brouter.B2BAnmeldung as e:
        raise KonfigFehler(str(e))


def manuell(pw, konfig: dict, z: Ziel, ablage: Ablage) -> int:
    """Sichtbarer Browser mit gespeicherter Sitzung. Jede Datei, die der Benutzer
    herunterlädt, wird abgelegt. Ende: Browserfenster schließen."""
    global _AKTUELL
    portal = z.kennung
    pk = konfig["portale"][z.portal]
    _AKTUELL = z
    kontext = starte_kontext(pw, konfig, z.profil, sichtbar=True)
    warteschlange = []

    def beobachte(p):
        p.on("download", lambda d: warteschlange.append(d))

    for p in kontext.pages:
        beobachte(p)
    kontext.on("page", beobachte)
    page = kontext.pages[0] if kontext.pages else kontext.new_page()
    page.goto(ersetze_variablen(pk["start_url"]), wait_until="domcontentloaded")
    log.info("%s: Browser offen. Anmelden und Rechnungen herunterladen; zum Beenden Fenster schließen.",
             portal)
    neu = 0
    muster = re.compile((pk.get("liste") or {}).get("nummer_muster") or r"(.+)")
    while True:
        offen = [p for p in kontext.pages if not p.is_closed()]
        while warteschlange:
            d = warteschlange.pop(0)
            stamm = Path(d.suggested_filename or "datei").stem
            m = muster.search(stamm)
            nr = (m.group(1) if m and m.groups() else (m.group(0) if m else stamm)) or stamm
            try:
                ziel = speichere_download(d, ablage, z, nr, None)
                if ziel:
                    neu += 1
                    log.info("%s: abgelegt %s", portal, ziel)
                else:
                    log.info("%s: %s schon vorhanden", portal, d.suggested_filename)
            except PwError as e:
                log.error("%s: Download fehlgeschlagen: %s", portal, e)
        if not offen:
            break
        try:
            offen[-1].wait_for_timeout(500)
        except PwError:
            pass
    try:
        kontext.close()
    except PwError:
        pass
    return neu


# --------------------------------------------------------------------------- LP2

META_FELDER = ("extern_id", "kunde", "kunde_id", "kunde_ustid", "lieferant", "lieferant_ustid",
               "rechnungsdatum", "betrag", "waehrung", "art")


def lp2_hinweis(fehler: Exception) -> str:
    """Kurzer Hinweis, wie sich typische ODBC-Fehler beheben lassen."""
    text = str(fehler)
    if "libodbc" in text or "unixodbc" in text.lower():
        return ("Auf diesem Mac fehlt unixODBC: im Terminal „brew install unixodbc“, für SQL Server zusätzlich "
                "„brew tap microsoft/mssql-release && brew install msodbcsql18“. Wird LP2 von diesem Rechner nicht "
                "erreicht, in portale.yaml „lp2: aktiv: false“ setzen.")
    if "IM002" in text or "Data source name not found" in text or "Can't open lib" in text:
        return ("Der ODBC-Treiber aus LP2_ODBC ist nicht installiert oder falsch geschrieben "
                "(SQL Server: „ODBC Driver 18 for SQL Server“).")
    if not os.environ.get("LP2_ODBC"):
        return "LP2_ODBC ist nicht gesetzt (Verbindungszeichenfolge in .env)."
    return ""


def lp2_nachtragen(konfig: dict, status: Status) -> int:
    lk = konfig.get("lp2") or {}
    if not lk.get("aktiv"):
        return 0
    offen = status.lp2_offen()
    if not offen:
        return 0
    try:
        db = Lp2(lk["sql_datei"], os.environ.get(lk.get("verbindung_env", "LP2_ODBC")))
    except Exception as e:
        hinweis = lp2_hinweis(e)
        log.error("LP2: keine Verbindung – %d Einträge bleiben offen und werden beim nächsten Lauf nachgetragen. %s",
                  len(offen), hinweis or f"({e})")
        if hinweis:
            log.debug("LP2: %s", e)
        return -1
    fehler = 0
    try:
        for portal, konto_id, nr, datei, pruef, meta in offen:
            pfad = Path(datei)
            quelle = (konfig["portale"].get(portal) or {}).get("quelle", portal.upper())
            k = konten.finden(konfig, portal, konto_id) if portal in konfig["portale"] else None
            # Zusatzangaben (bei E-Rechnungen: Lieferant, Kunde, Betrag …); fehlen sie, ist der Wert NULL
            werte = {f: None for f in META_FELDER}
            werte.update({f: meta.get(f) for f in META_FELDER if f in meta})
            werte.update(quelle=quelle, referenz=nr, dateiname=pfad.name, pfad=str(pfad),
                         konto=konto_id, konto_name=(k or {}).get("name", konto_id),
                         pruefsumme=pruef, dateityp=pfad.suffix.lstrip(".").upper(),
                         erstellt=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                         status=lk.get("status", "NEU"))
            try:
                angelegt = db.eintragen(werte)
                status.lp2_ergebnis(portal, nr, datei, True)
                log.info("LP2: %s %s %s", "angelegt" if angelegt else "schon vorhanden", quelle, pfad.name)
            except Exception as e:
                fehler += 1
                status.lp2_ergebnis(portal, nr, datei, False, str(e)[:500])
                log.error("LP2: %s nicht eingetragen: %s", pfad.name, e)
    finally:
        db.schliessen()
    return -fehler if fehler else len(offen)


# --------------------------------------------------------------------------- Programm

def richte_protokoll_ein(ordner: Path, ausfuehrlich: bool):
    ordner.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(logging.DEBUG if ausfuehrlich else logging.INFO)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    for h in (logging.StreamHandler(sys.stdout),
              logging.FileHandler(ordner / f"abruf_{datetime.now():%Y%m}.log", encoding="utf-8")):
        h.setFormatter(fmt)
        log.addHandler(h)


def zugang_eingeben(konfig: dict, z: Ziel) -> int:
    import getpass

    ort = zugang.tresor_name()
    if not ort:
        log.error("Kein Passwortspeicher verfügbar – Zugangsdaten bitte in .env eintragen")
        return 2
    namen = zugang.variablen(konfig["portale"][z.portal])
    if not namen:
        print(f"{z.portal} braucht keine Zugangsdaten.")
        return 0
    if z.konto.get("virtuell"):
        konten.speichern(konfig, z.portal, konten.STANDARD, z.konto["name"], None)
    print(f"Zugangsdaten für {z.portal}, Konto „{z.konto['name']}“ – gespeichert in: {ort}. "
          "Leer lassen = unverändert.")
    for name in namen:
        if zugang.ist_passwort(name):
            wert = getpass.getpass(f"{name}: ")
        else:
            alt = zugang.holen(name, z.portal, z.konto_id) or ""
            wert = input(f"{name} [{alt}]: ").strip()
        if wert:
            zugang.speichern(name, wert, z.portal, z.konto_id)
    print("Gespeichert.")
    return 0


def ziel_fuer(konfig: dict, portal: str, konto: dict) -> Ziel:
    return Ziel(portal, konto, konten.ablage_ordner(konfig, portal, konto), konten.profil_ordner(konfig, portal, konto))


def ziele_waehlen(konfig, name: str, nur_aktive: bool = True) -> list[Ziel]:
    """'alle', 'ups' (alle aktiven Konten von UPS) oder 'ups:werk2' (ein Konto)."""
    name = name.strip()
    portal, _, konto_id = name.partition(":")
    portal = portal.lower()
    if portal == "alle":
        portale = [p for p, pk in konfig["portale"].items() if pk.get("aktiv", True)]
    elif portal in konfig["portale"]:
        portale = [portal]
    else:
        raise KonfigFehler(f"Portal '{portal}' unbekannt. Vorhanden: {', '.join(konfig['portale'])}")
    ziele = []
    for p in portale:
        liste = konten.liste(konfig, p)
        if konto_id:
            k = next((k for k in liste if k["id"] == konto_id), None)
            if not k:
                raise KonfigFehler(f"Konto '{konto_id}' bei {p} unbekannt. Vorhanden: "
                                   f"{', '.join(k['id'] for k in liste)}")
            ziele.append(ziel_fuer(konfig, p, k))
        else:
            ziele += [ziel_fuer(konfig, p, k) for k in liste if k["aktiv"] or not nur_aktive]
    return ziele


def portale_waehlen(konfig, name: str) -> list[str]:
    """Nur Portalnamen (für Aufrufe ohne Konto)."""
    return list(dict.fromkeys(z.portal for z in ziele_waehlen(konfig, name, nur_aktive=False)))


def lade_env_datei(datei: Path):
    """Einfaches .env-Format KEY=Wert; vorhandene Umgebungsvariablen gewinnen."""
    if not datei.exists():
        return
    for zeile in datei.read_text(encoding="utf-8").splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#") or "=" not in zeile:
            continue
        k, v = zeile.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BillBot: Rechnungen aus DHL-, UPS-, FedEx- und DACHSER-Portalen abholen")
    g = ap.add_mutually_exclusive_group()
    hilfe = "PORTAL, PORTAL:KONTO oder 'alle'"
    g.add_argument("--abrufen", metavar="ZIEL", help=f"{hilfe} – alle aktiven Konten des Portals")
    g.add_argument("--anmelden", metavar="ZIEL", help="sichtbarer Browser zum Anmelden (MFA), PORTAL[:KONTO]")
    g.add_argument("--manuell", metavar="ZIEL", help="selbst klicken, Downloads werden abgelegt, PORTAL[:KONTO]")
    g.add_argument("--aufzeichnen", metavar="ZIEL", help="Playwright-Recorder mit Profil des Kontos")
    g.add_argument("--nachholen", action="store_true", help="nur offene LP2-Einträge nachtragen")
    g.add_argument("--zugang", metavar="ZIEL", help="Benutzer und Passwort eines Kontos hinterlegen")
    g.add_argument("--konten", action="store_true", help="Portale und Konten auflisten")
    g.add_argument("--testrechnung", metavar="ZIEL",
                   help="Rechnungsdatei (--datei) in die B2Brouter-Sandbox einspielen und abrufen")
    ap.add_argument("--datei", help="für --testrechnung: XML-Rechnung oder ZUGFeRD-PDF")
    ap.add_argument("--kunde", help="für --testrechnung: B2Brouter-Account (Name oder ID)")
    ap.add_argument("--demo", action="store_true", help="mit dem eingebauten Test-Portal (demo.yaml)")
    ap.add_argument("--konfig", default=str(Path(__file__).with_name("portale.yaml")))
    ap.add_argument("--sichtbar", action="store_true", help="Browserfenster anzeigen")
    ap.add_argument("--seit-tagen", type=int, help="nur Rechnungen der letzten N Tage")
    ap.add_argument("--ohne-lp2", action="store_true", help="nicht in DATEN_SCAN eintragen")
    ap.add_argument("-v", "--ausfuehrlich", action="store_true")
    a = ap.parse_args(argv)
    if not any([a.abrufen, a.anmelden, a.manuell, a.aufzeichnen, a.nachholen, a.zugang, a.konten, a.demo,
                a.testrechnung]):
        ap.error("eine Aktion angeben, z. B. --abrufen alle")

    demo_server = None
    try:
        if a.demo:
            # Test-Portal im selben Prozess starten, Demo-Konfiguration darauf zeigen lassen
            sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
            import mock_portal

            demo_server = mock_portal.starte(0)
            a.konfig = str(Path(__file__).with_name("demo.yaml"))
            a.ohne_lp2 = True
            if not any([a.abrufen, a.anmelden, a.manuell, a.konten]):
                a.abrufen = "demo"
        konfig_datei = Path(a.konfig)
        lade_env_datei(konfig_datei.resolve().parent / ".env")
        konfig = lade_konfig(konfig_datei)
        if demo_server:
            konfig["portale"]["demo"]["start_url"] = f"http://127.0.0.1:{demo_server.server_port}/"
    except (KonfigFehler, yaml.YAMLError) as e:
        print(f"Konfiguration: {e}", file=sys.stderr)
        return 2
    richte_protokoll_ein(konfig["protokoll_ordner"], a.ausfuehrlich)
    status = Status(konfig["ablage_ordner"] / "abruf_status.db")
    ablage = Ablage(status)
    if a.ohne_lp2:
        konfig["lp2"]["aktiv"] = False

    try:
        if a.konten:
            for p, pk in konfig["portale"].items():
                print(f"{p}{'' if pk.get('aktiv', True) else '  (abgeschaltet)'}")
                for k in konten.liste(konfig, p):
                    z = ziel_fuer(konfig, p, k)
                    print(f"  {z.kennung:<24} {k['name']:<24} {'' if k['aktiv'] else '(aus) '}{z.ordner}")
            return 0

        if a.zugang:
            return zugang_eingeben(konfig, ziele_waehlen(konfig, a.zugang, nur_aktive=False)[0])

        if a.nachholen:
            return 1 if lp2_nachtragen(konfig, status) < 0 else 0

        if a.testrechnung:
            z = ziele_waehlen(konfig, a.testrechnung, nur_aktive=False)[0]
            if konfig["portale"][z.portal].get("art") != "b2brouter":
                raise KonfigFehler("Testrechnungen gibt es nur für E-Rechnungen (B2Brouter)")
            if not a.datei or not Path(a.datei).is_file():
                raise KonfigFehler("Bitte mit --datei eine XML-Rechnung oder ZUGFeRD-PDF angeben")
            try:
                testrechnung(konfig, z, Path(a.datei), a.kunde)
                n = abrufen_api(konfig, z, ablage, None)
                log.info("%s: fertig, %d neue Datei(en)", z.kennung, n)
            except API_FEHLER as e:
                log.error("%s: %s", z.kennung, e)
                return 1
            return 1 if lp2_nachtragen(konfig, status) < 0 else 0

        if a.aufzeichnen:
            global _AKTUELL
            z = ziele_waehlen(konfig, a.aufzeichnen, nur_aktive=False)[0]
            if ist_api_portal(konfig["portale"][z.portal]):
                raise KonfigFehler(f"{z.portal} wird über die API abgerufen – es gibt keine Klickpfade")
            profil = z.profil
            profil.mkdir(parents=True, exist_ok=True)
            _AKTUELL = z
            url = ersetze_variablen(konfig["portale"][z.portal]["start_url"])
            kanaele = os.environ.get("RA_BROWSER_KANAL", (konfig.get("browser") or {}).get("kanal") or "")
            if isinstance(kanaele, str):
                kanaele = [k.strip() for k in kanaele.split(",")]
            code = 1
            for kanal in [k for k in kanaele if k and k.lower() != "chromium"] + [None]:
                befehl = [sys.executable, "-m", "playwright", "codegen", "--user-data-dir", str(profil),
                          "--target", "python", url]
                if kanal:
                    befehl[4:4] = ["--channel", kanal]
                start = time.monotonic()
                code = subprocess.call(befehl)
                # Bricht der Recorder sofort ab, fehlt meist der Browser: nächsten versuchen
                if code == 0 or time.monotonic() - start > 15:
                    break
                log.info("Recorder mit '%s' nicht startbar – nächster Browser", kanal or "chromium")
            return code

        code = 0
        with sync_playwright() as pw:
            if a.anmelden or a.manuell:
                z = ziele_waehlen(konfig, a.anmelden or a.manuell, nur_aktive=False)[0]
                if ist_api_portal(konfig["portale"][z.portal]):
                    raise KonfigFehler(f"{z.portal} wird über die API abgerufen – Anmelden im Browser ist nicht nötig")
                n = manuell(pw, konfig, z, ablage)
                log.info("%s: %d Datei(en) abgelegt, Sitzung gespeichert", z.kennung, n)
            else:
                seit = datetime.now() - timedelta(days=a.seit_tagen) if a.seit_tagen else None
                ziele = ziele_waehlen(konfig, a.abrufen)
                if not ziele:
                    log.warning("Keine aktiven Konten für '%s'", a.abrufen)
                for z in ziele:
                    try:
                        if ist_api_portal(konfig["portale"][z.portal]):
                            n = abrufen_api(konfig, z, ablage, seit)
                        else:
                            n = abrufen(pw, konfig, z, ablage, a.sichtbar, seit)
                        log.info("%s: fertig, %d neue Datei(en)", z.kennung, n)
                    except PortalGesperrt as e:
                        log.error(str(e))
                        if code in (0, 3):
                            code = 4
                    except AnmeldungNoetig as e:
                        log.error(str(e))
                        if code == 0:
                            code = 3
                    except KonfigFehler as e:
                        # z. B. fehlende Zugangsdaten bei einem Konto: die anderen Konten laufen weiter
                        log.error("%s: %s", z.kennung, e)
                        if code in (0, 3):
                            code = 2
                    except API_FEHLER as e:
                        log.error("%s: %s", z.kennung, e)
                        code = 1
                    except Exception as e:
                        log.exception("%s: Abruf fehlgeschlagen: %s", z.kennung, e)
                        code = 1
        if lp2_nachtragen(konfig, status) < 0:
            code = 1
        return code
    except KonfigFehler as e:
        log.error("Konfiguration: %s", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
