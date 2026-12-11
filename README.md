# BillBot – Rechnungsabruf DHL / UPS

Holt Rechnungen per Browser-Automatisierung (Playwright) aus den Kundenportalen,
legt sie im Ablageordner ab und trägt sie in die LP2-Tabelle `DATEN_SCAN` ein.

| Portal | Schlüssel | Vorlage aktiv |
|---|---|---|
| UPS Billing Center | `ups` | ja |
| DHL Express MyBill | `dhl_express` | ja |
| DHL Paket Geschäftskundenportal | `dhl_paket` | ja |
| DHL Freight | `dhl_freight` | nein (URL fehlt; offizielle Sales Invoice Push API ist die bessere Wahl) |

## Web-Oberfläche

**Doppelklick auf `BillBot.command` (Mac) bzw. `BillBot.bat` (Windows)** öffnet die
Oberfläche im Browser unter http://127.0.0.1:8770. Das Terminalfenster dahinter ist
der Server; Schließen beendet BillBot.

- **Sortierband:** eine Spur je Portal mit den zuletzt geholten Rechnungen, Anzahl,
  letztem Ergebnis und dem Knopf „Abrufen“. Unter „…“: mit sichtbarem Browser abrufen,
  Anmelden (Captcha/Zwei-Faktor), selbst herunterladen, Klickpfade aufzeichnen.
- **Protokoll:** läuft live mit; „Anhalten“ beendet den Vorgang.
- **Rechnungen:** Suche nach Nummer oder Dateiname, Filter nach Portal und
  „nicht an LP2 übergeben“, Öffnen der PDF/CSV direkt im Browser.
- **Deutsch/Englisch** umschaltbar, läuft ohne Internetzugriff (keine fremden Schriften
  oder Skripte), nur auf diesem Rechner erreichbar (127.0.0.1).
- **Demo:** `start-…` → Menüpunkt 1, oder `python billbot_web.py --demo`.

Ein Vorgang zur Zeit; die Oberfläche startet dafür `billbot.py` im Hintergrund. Die
letzten Vorgänge stehen in `rechnungen/laeufe.json`.

## Zugangsdaten

Am einfachsten in der Web-Oberfläche: bei einem Portal „Zugangsdaten fehlen“ anklicken
(oder „…“ → Zugangsdaten), Benutzer und Passwort eintragen, Speichern. BillBot legt sie
verschlüsselt im Passwortspeicher des Betriebssystems ab – Windows-Anmeldeinformations-
verwaltung bzw. macOS-Schlüsselbund, Eintrag „BillBot“ –, nicht in einer Datei und nicht
im OneDrive. Das Passwort zeigt die Oberfläche nie wieder an; leer lassen behält es.

- Ohne Oberfläche: `python billbot.py --zugang ups` fragt im Terminal nach.
- Die Daten gelten für das Windows- bzw. Mac-Konto, unter dem sie gespeichert wurden.
  Läuft BillBot in der Aufgabenplanung, dort dasselbe Konto eintragen.
- `.env` geht weiterhin und hat Vorrang, wenn dort ein Wert steht (leere Zeilen zählen nicht).
- Auf einem anderen Rechner müssen die Zugangsdaten dort noch einmal eingegeben werden.

## Starten

Voraussetzung ist nur Python 3.11 oder neuer (Windows: python.org, beim Setup
„Add python.exe to PATH“ anhaken; Mac: python.org oder `xcode-select --install`).

| | Windows | Mac |
|---|---|---|
| Starten | Doppelklick auf `start-windows.bat` | Doppelklick auf `start-mac.command` |
| Python-Umgebung | `%LOCALAPPDATA%\billbot-venv` | `~/.billbot-venv` |
| Browser | Chrome, sonst Edge, sonst Chromium | Chrome, sonst Chromium |

Beim ersten Start richtet das Skript alles selbst ein (Pakete, Chromium ca. 150 MB)
und zeigt dann ein Menü:

```
 W  Web-Oberfläche öffnen
 1  Demo ansehen (Web-Oberfläche mit Test-Portal)
 2  Alle Portale abrufen
 3  Ein Portal abrufen (Browser sichtbar)
 4  Manuell: selbst klicken, Downloads ablegen
 5  Anmelden (Captcha / Zwei-Faktor)
 6  Klickpfade aufzeichnen (Recorder)
 7  Offene LP2-Einträge nachholen
 8  Ordner mit Rechnungen öffnen
 9  Tests ausführen
```

Die Python-Umgebung liegt bewusst außerhalb von OneDrive. Ändert sich
`requirements.txt`, installiert das Skript beim nächsten Start nach.

**Browser für die Portale:** BillBot steuert einen eigenen Browser mit eigenem Profil je
Portal (`profile/<portal>`), nicht dein geöffnetes Chrome-Fenster. Welcher es ist, legt
`browser.kanal` in `portale.yaml` fest: Vorgabe `[chrome, msedge]`, also Chrome, ohne
Chrome Edge, zuletzt das mitinstallierte Chromium. Nach einem Wechsel des Browsers
einmal neu anmelden.

**Mac:** Blockiert macOS den ersten Doppelklick („nicht verifizierter Entwickler“),
einmal Rechtsklick → Öffnen. Fehlt das Ausführungsrecht: `chmod +x start-mac.command`.

**Automatisch (ohne Menü):** Mit Argumenten laufen die Skripte direkt durch.
- Windows-Aufgabenplanung: Programm `start-windows.bat`, Argumente `--abrufen alle`,
  „Starten in“ = BillBot-Ordner, z. B. täglich 06:30.
- Mac (crontab -e): `30 6 * * 1-5 "$HOME/Library/CloudStorage/OneDrive-Persönlich/TC/Entwicklung/BillBot/start-mac.command" --abrufen alle`

## Ausprobieren ohne Zugangsdaten (Demo)

Menüpunkt 1 oder `python billbot.py --demo --sichtbar`: BillBot startet ein
eingebautes Test-Portal, meldet sich an, lädt 5 Rechnungen als PDF und CSV über zwei
Seiten und legt sie in `demo/rechnungen/demo/<jahr>/` ab. Ein zweiter Lauf lädt nichts doppelt.

## Die Selektoren einmal je Portal prüfen

Die Abläufe in `portale.yaml` sind **Vorlagen**: Ich konnte die echten Portale ohne
Konto nicht ansehen. Je Portal:

1. `python billbot.py --aufzeichnen ups` öffnet den Playwright-Recorder mit
   dem Portal-Profil. Anmelden, zu den Rechnungen gehen, eine Rechnung laden.
   Der Recorder zeigt die Selektoren (`get_by_role(...)`, `#id`, `text=...`).
2. Die Selektoren in `portale.yaml` übernehmen.
3. `python billbot.py --abrufen ups --sichtbar -v` und zusehen.
   Bei einem Fehler liegt ein Bildschirmfoto in `protokoll/`.

## Betrieb

```
python billbot.py --abrufen alle                 alle aktiven Portale (oder per Startskript, s. o.)
python billbot.py --abrufen dhl_express --seit-tagen 30
python billbot.py --anmelden ups                 sichtbar anmelden (Zwei-Faktor, "Gerät merken")
python billbot.py --manuell dhl_paket            selbst klicken; jeder Download wird abgelegt
python billbot.py --nachholen                    offene LP2-Einträge nachtragen
python billbot.py --demo --sichtbar              Demo mit eingebautem Test-Portal
python billbot.py --abrufen alle --ohne-lp2      nur Dateien
```


**Rückgabecodes:** 0 ok · 1 Fehler bei einem Portal oder LP2 · 2 Konfiguration/Aufruf falsch ·
3 Anmeldung braucht einen Menschen.

## Anmeldung, Captcha, Zwei-Faktor

- Benutzer/Passwort kommen aus Umgebungsvariablen bzw. `.env`, nie aus `portale.yaml`.
- Jedes Portal hat ein eigenes Browser-Profil in `profile/<portal>`. Cookies wie
  „Gerät merken“ bleiben erhalten, sodass Zwei-Faktor-Abfragen selten werden.
- Erscheint ein Captcha oder ein Code-Feld, **hält der Lauf an** (Code 3) und
  umgeht nichts. Mit `--sichtbar` wartet er bis zu 5 Minuten, bis jemand im
  Fenster die Anmeldung abschließt; sonst einmal `--anmelden <portal>` ausführen.
- Empfehlung: je Portal einen technischen Benutzer mit Nur-Lese-Rechten
  (UPS: Rolle „View Only“). Prüft bitte auch die Nutzungsbedingungen der Portale
  zur automatisierten Nutzung; UPS bietet alternativ EDI/XML-Rechnungen, DHL Express
  schickt die Rechnungen auch als PDF per E-Mail.

## Ablage und LP2

- Dateien: `<ablage_ordner>/<portal>/<jahr>/<Rechnungsnummer>[_<Originalname>].<endung>`
- `rechnungen/abruf_status.db` merkt sich geladene Rechnungen (Nummer und SHA-256)
  und ob der LP2-Eintrag geklappt hat. Nichts wird doppelt geladen oder eingetragen.
- `lp2.sql` enthält die Anweisungen `daten_scan_vorhanden` und `daten_scan_einfuegen`.
  **Spaltennamen sind angenommen** (`QUELLE, REFERENZ, DATEINAME, PFAD, PRUEFSUMME,
  DATEITYP, ERSTELLT, STATUS`) und müssen mit LP2SQL.tds.xml abgeglichen werden.
  Unter Oracle `ERSTELLT` ggf. mit `TO_DATE(:erstellt, 'YYYY-MM-DD HH24:MI:SS')`.
- Ist LP2 nicht erreichbar, bleiben die Dateien liegen und der nächste Lauf
  (oder `--nachholen`) trägt sie nach.

## Tests

```
python -m pytest tests
python tests/mock_portal.py 8765        Test-Portal zum Ausprobieren im Browser
```

25 Tests. 15 laufen mit echtem Browser gegen ein nachgebildetes Portal: Anmeldung mit
Cookie-Banner, Aktionen-Menü (PDF) und direkter CSV-Link, zwei Seiten, kein
Doppeltes, Sitzung wiederverwenden, Datumsfilter, Captcha hält an, falsches
Passwort, fehlende oder leere Zugangsdaten, Portalname in Großbuchstaben, LP2 nicht erreichbar mit Nachholen, ohne LP2.
6 prüfen die Web-Oberfläche: Demo-Abruf über die Schnittstelle, nur ein Vorgang
gleichzeitig, Schutz gegen fremde Seiten und Hosts, ungültige Aufrufe, Dateizugriff.
4 prüfen die Zugangsdaten: Vorrang von .env, kein Passwortspeicher vorhanden, Abruf nur
mit gespeicherten Daten, Speichern/Entfernen über die Oberfläche ohne Rückgabe des Passworts.
Der Modus `--manuell` ist nicht automatisch getestet (braucht ein Fenster).

## Lizenzen der Abhängigkeiten

Playwright (Apache-2.0), PyYAML (MIT), pyodbc (MIT-0), keyring (MIT), pytest (MIT).
