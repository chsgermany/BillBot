# BillBot Invoice Downloader

Rechnungsabruf DHL / UPS / FedEx / DACHSER / DPD / GLS / DSV, E-Rechnungen über B2Brouter und KSeF (Polen).

Holt Rechnungen per Browser-Automatisierung (Playwright) aus den Kundenportalen,
legt sie im Ablageordner ab und trägt sie in die LP2-Tabelle `DATEN_SCAN` ein.

| Portal | Schlüssel | Vorlage aktiv |
|---|---|---|
| UPS Billing Center | `ups` | ja |
| DHL Express MyBill | `dhl_express` | ja |
| DHL Paket Geschäftskundenportal | `dhl_paket` | ja |
| DHL Freight | `dhl_freight` | nein (URL fehlt; offizielle Sales Invoice Push API ist die bessere Wahl) |
| FedEx Billing Online | `fedex` | ja |
| DACHSER eLogistics (Downloadcenter) | `dachser` | ja; offizielle Alternative: eInvoice per EDI oder PDF per E-Mail über die Niederlassung |
| DPD (myDPD Business) | `dpd` | ja, Vorlage – Klickpfade mit echtem Zugang aufzeichnen; DPD schickt Rechnungen zusätzlich per E-Mail (auch ZUGFeRD) |
| GLS-Kundenportal | `gls` | ja, Vorlage – Rechnungen 6 Monate im Portal; offizielle Alternative: E-Rechnung per SFTP |
| myDSV (DSV inkl. DB Schenker) | `dsv` | ja, Vorlage – Klickpfade mit echtem Zugang aufzeichnen |
| KSeF (Polen, API 2.0) | `ksef` | ja – Eingangsrechnungen polnischer Kunden, ohne Browser (siehe unten) |

## Web-Oberfläche

**Doppelklick auf `BillBot.command` (Mac) bzw. `BillBot.bat` (Windows)** öffnet die
Oberfläche im Browser unter http://127.0.0.1:8770. Oben links steht das Solvares-Logo. Das Terminalfenster dahinter ist
der Server; Schließen beendet BillBot.

- **Sortierband:** eine Spur je Portal mit den zuletzt geholten Rechnungen und darunter
  die Kundenkonten mit Ordner, Benutzer, letztem Ergebnis und Anzahl. Unter „…“ je Konto:
  bearbeiten, mit sichtbarem Browser abrufen, Anmelden (Captcha/Zwei-Faktor), selbst
  herunterladen, Klickpfade aufzeichnen.
- **Protokoll:** läuft live mit; „Anhalten“ beendet den Vorgang.
- **Rechnungen:** Suche nach Nummer oder Dateiname, Filter nach Portal und
  „nicht an LP2 übergeben“, Öffnen der PDF/CSV direkt im Browser.
- **Deutsch/Englisch/Französisch** umschaltbar, läuft ohne Internetzugriff (keine fremden Schriften
  oder Skripte), nur auf diesem Rechner erreichbar (127.0.0.1).
- **Demo:** `start-windows.bat demo` bzw. `./start-mac.command demo`, oder `python billbot_web.py --demo`.

**Ansicht umschalten:** Rechts über dem Band „Anzeigen nach **Schnittstelle**“ (eine Spur je Portal) oder
„**Kunde**“ (eine Spur je Kunde mit allen seinen Konten bei UPS, DHL, FedEx, DACHSER und den E-Rechnungen).
Welcher Kunde zu einem Konto gehört, steht im Feld „Kunde“ unter „…“ → Konto bearbeiten; leer gilt der Name des
Kontos. Bei B2Brouter kommen die Kunden aus den Rechnungen selbst. Konten ohne Kunde (z. B. das Standardkonto)
stehen unter „Ohne Kunde“. Die Suche unten filtert dann nach Kunde. Die gewählte Ansicht merkt sich der Browser.

Änderungen an `portale.yaml` (z. B. ein neues Portal nach einem Update) und
`portale.lokal.yaml` übernimmt die Oberfläche ohne Neustart; ist die Datei fehlerhaft, bleibt
die letzte gültige Fassung aktiv und oben erscheint ein Hinweis.

Ein Vorgang zur Zeit; die Oberfläche startet dafür `billbot.py` im Hintergrund. Die
letzten Vorgänge stehen in `rechnungen/laeufe.json`.

## Adresse der Portale

Unter jedem Portalnamen steht dessen Adresse (anklickbar, öffnet das Portal im Browser).
Ändert ein Dienstleister die Adresse, über den Stift daneben eine neue eintragen. Sie
steht dann in `portale.lokal.yaml` (nicht im Repository) und geht der Vorgabe aus
`portale.yaml` vor; ein Update von `portale.yaml` überschreibt sie also nicht.
„Zurücksetzen“ kehrt zur Vorgabe zurück. Geänderte Adressen sind mit „(geändert)“ markiert.

## Kundenkonten und Ablageordner

Jedes Portal kann mehrere Kundenkonten haben, z. B. UPS „Hauptkonto 4711“ und „Werk Süd“.
Jedes Konto hat **eigene Zugangsdaten, einen eigenen Ablageordner und ein eigenes
Browserprofil**. In der Oberfläche: „+ Konto hinzufügen“ an der Spur des Portals, oder
„…“ → Konto bearbeiten.

- **Ablageordner:** frei wählbar, auch Netzlaufwerke (`\\server\scan\UPS\Werk-Sued`).
  Leer = `rechnungen/<portal>/<konto>`. BillBot prüft beim Speichern, ob der Ordner
  beschreibbar ist, und legt darunter Jahresordner an.
- **Abrufen** an der Spur holt alle Konten des Portals nacheinander, „Abrufen“ in einer
  Kontozeile nur dieses Konto. Fehlen bei einem Konto die Zugangsdaten, laufen die
  anderen trotzdem.
- **„Beim Abrufen aller Konten mitnehmen“** abwählen, um ein Konto zu pausieren.
- Die Konten stehen in `konten.yaml` (wird nicht ins Repository übernommen); die
  Zugangsdaten nicht dort, sondern im Passwortspeicher.
- Ohne eigene Konten hat jedes Portal das Konto „Standard“ mit dem Ordner
  `rechnungen/<portal>`; dorthin passen auch die bisherigen Zugangsdaten (`UPS_BENUTZER` …).
- Terminal: `--abrufen ups` (alle Konten), `--abrufen ups:werk-sud` (eines), `--konten`
  listet alles auf, `--zugang ups:werk-sud` fragt die Zugangsdaten ab.
- LP2: In `lp2.sql` stehen zusätzlich `:konto` und `:konto_name` zur Verfügung.

## Zugangsdaten

Am einfachsten in der Web-Oberfläche: beim Konto „Zugangsdaten fehlen“ anklicken
(oder „…“ → Konto bearbeiten), Benutzer und Passwort eintragen, Speichern. BillBot legt sie
verschlüsselt im Passwortspeicher des Betriebssystems ab – Windows-Anmeldeinformations-
verwaltung bzw. macOS-Schlüsselbund, Eintrag „BillBot“ –, nicht in einer Datei und nicht
im OneDrive. Das Passwort zeigt die Oberfläche nie wieder an; leer lassen behält es.

- Ohne Oberfläche: `python billbot.py --zugang ups:werk-sud` fragt im Terminal nach.
- In `.env` heißen die Werte `<PORTAL>_<KONTO>_BENUTZER` bzw. `_PASSWORT`, z. B. `UPS_WERK_SUD_PASSWORT`;
  beim Standardkonto auch `UPS_BENUTZER`.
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
und öffnet dann die Web-Oberfläche. Alles Weitere (Abrufen, Anmelden, selbst herunterladen,
Klickpfade aufzeichnen, Konten) läuft dort. `BillBot.bat` bzw. `BillBot.command` tun dasselbe.

Die Python-Umgebung liegt bewusst außerhalb von OneDrive. Ändert sich
`requirements.txt`, installiert das Skript beim nächsten Start nach.

**Browser für die Portale:** BillBot steuert einen eigenen Browser mit eigenem Profil je
Portal (`profile/<portal>`), nicht dein geöffnetes Chrome-Fenster. Welcher es ist, legt
`browser.kanal` in `portale.yaml` fest: Vorgabe `[chrome, msedge]`, also Chrome, ohne
Chrome Edge, zuletzt das mitinstallierte Chromium. Nach einem Wechsel des Browsers
einmal neu anmelden.

**Mac:** Blockiert macOS den ersten Doppelklick („nicht verifizierter Entwickler“),
einmal Rechtsklick → Öffnen. Fehlt das Ausführungsrecht: `chmod +x start-mac.command`.

**Automatisch (ohne Oberfläche):** Mit Argumenten laufen die Skripte direkt durch.
- Windows-Aufgabenplanung: Programm `start-windows.bat`, Argumente `--abrufen alle`,
  „Starten in“ = BillBot-Ordner, z. B. täglich 06:30.
- Mac (crontab -e): `30 6 * * 1-5 "$HOME/Library/CloudStorage/OneDrive-Persönlich/TC/Entwicklung/BillBot/start-mac.command" --abrufen alle`

## Ausprobieren ohne Zugangsdaten (Demo)

`python billbot.py --demo --sichtbar`: BillBot startet ein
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
3 Anmeldung braucht einen Menschen · 4 Portal lehnt den automatischen Zugriff ab.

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

## Wenn ein Portal den automatischen Zugriff ablehnt

UPS, FedEx und andere Portale haben eine Bot-Erkennung. Schlägt sie an, zeigen sie z. B.
„Something went wrong, or you are trying to perform an action that is not allowed“ (UPS)
oder „We are having trouble establishing a connection“ (FedEx). BillBot erkennt diese
Seiten (`gesperrt_wenn` in `portale.yaml`), hält an, meldet „vom Portal abgelehnt“
(Code 4) und legt ein Bildschirmfoto in `protokoll/` ab. Die Sperre wird **nicht umgangen**.

Was dann geht:
- **Selbst herunterladen** („…“ am Konto, oder `--manuell ups:konto`): Du meldest dich
  im Fenster an und lädst die Rechnungen; BillBot legt jede Datei im Ordner des Kontos ab
  und trägt sie in LP2 ein.
- **Offizielle Wege der Dienstleister**: UPS liefert Rechnungsdaten auf Wunsch per E-Mail
  oder EDI/XML, FedEx Billing Online verschickt Rechnungen per E-Mail, DHL Express ebenso.
  Solche E-Mails kann der Mail Analyzer (LP2 DATEN_SCAN) verarbeiten.

## E-Rechnungen über B2Brouter (Peppol)

Neben den Portalen holt BillBot E-Rechnungen aus **B2Brouter** ab. Dafür ist kein Browser
nötig: BillBot spricht die B2Brouter-API direkt an (nur Python-Standardbibliothek).

Einrichten:

1. Bei B2Brouter ein Konto anlegen. Für jeden Kunden, dessen Rechnungen ihr prüft, legt ihr dort
   einen eigenen Account an (bzw. registriert dessen Peppol-ID, siehe Konzept).
2. Unter *Developers* einen API-Schlüssel erzeugen. Schlüssel aus der Testumgebung beginnen mit
   `test_` und laufen gegen dieselbe Adresse.
3. In der Oberfläche bei „E-Rechnungen (B2Brouter)“ → *Konto bearbeiten* den API-Schlüssel eintragen
   (oder `B2BROUTER_API_KEY` in der `.env`, oder `billbot --zugang b2brouter`).
4. Abrufen: Knopf in der Oberfläche oder `billbot --abrufen b2brouter`.

Ablauf und Ablage:

- BillBot liest alle B2Brouter-Accounts und je Account die **empfangenen** Rechnungen
  (`type=ReceivedInvoice`, mit `--seit-tagen` als `date_from`).
- Abgelegt wird je Kunde: `<Ablageordner>/<Kunde>/<jahr>/<Rechnungsnummer>.xml` – die
  rechtsgültige Originaldatei (UBL/CII) – und daneben `<Rechnungsnummer>_ansicht.pdf`.
- In DATEN_SCAN kommen zusätzlich Kunde, Lieferant, USt-IdNr., Betrag, Währung,
  Rechnungsdatum, B2Brouter-ID und Art (E-Rechnung/Ansicht), siehe `lp2.sql`.
- Danach wird jede Rechnung bei B2Brouter **quittiert** (`ack`), sie erscheint dort dann nicht
  mehr als neu. Doppelte erkennt BillBot zusätzlich selbst an der B2Brouter-ID.
- Einstellungen in `portale.yaml` unter `b2brouter.api`: `konten` (`alle` oder Liste von
  Account-Namen/-IDs), `pdf_ansicht`, `quittieren`, `basis_url` (Staging:
  `https://api-staging.b2brouter.net`).
- Bei zu vielen Anfragen (429) oder Serverfehlern wartet BillBot und versucht es erneut.
  Ein abgelehnter Schlüssel endet mit Code 2.
- HTTPS-Zertifikate prüft BillBot über den Zertifikatspeicher des Betriebssystems (Paket `truststore`).
  Das behebt `CERTIFICATE_VERIFY_FAILED` mit Python von python.org auf dem Mac und funktioniert auch hinter
  Firmen-Proxys mit eigenem Zertifikat.

**Testrechnung einspielen (Sandbox):** In der Sandbox kommt nichts über das echte Peppol-Netz herein. Unter „…“ am
B2Brouter-Konto → *Testrechnung einspielen* eine Datei wählen, den Kunden (B2Brouter-Account) auswählen,
„Einspielen und abrufen“. BillBot legt sie über die API als **empfangene** Rechnung an (`issued=false`) und holt
sie sofort ab. Im Terminal: `billbot --testrechnung b2brouter --datei beispiele/testrechnung-xrechnung.xml --kunde "Name"`.
- Dateien: XRechnung/UBL/CII als XML oder **ZUGFeRD/Factur-X als PDF**. Bei ZUGFeRD wird die eingebettete XML
  (`factur-x.xml` u. ä.) eingespielt; eine reine PDF ohne XML ist keine E-Rechnung und wird abgelehnt.
- Nur mit Sandbox-Schlüssel (`test_…`, `stag_…`) oder gegen die lokale Nachbildung – mit einem echten Schlüssel
  verweigert BillBot das, damit keine Testrechnungen bei echten Kunden landen.
- Beispiele (erfundene Daten): `beispiele/testrechnung-xrechnung.xml`, `beispiele/testrechnung-zugferd.pdf`.
- Hochgeladene Dateien bleiben zur Nachverfolgung in `rechnungen/_testrechnungen/`.

**Geprüft:** Abruf aus der echten B2Brouter-Sandbox klappt (Account, Rechnungsnummer, Lieferant, Originaldatei; 15.12.2026).

## KSeF (Polen)

Für Kunden mit Sitz in Polen holt BillBot die Eingangsrechnungen direkt aus **KSeF**, dem zentralen
E-Rechnungssystem des polnischen Finanzministeriums (API 2.0), ohne Browser und ohne Dienstleister dazwischen.
KSeF ist ein Speicher, kein Postweg: Jede Rechnung an die NIP des Kunden liegt dort; BillBot liest sie mit,
ohne der Buchhaltung des Kunden etwas wegzunehmen.

Einrichten je Kunde:

1. Der Kunde erzeugt in KSeF (Aplikacja Podatnika bzw. Modul für Zertifikate und Berechtigungen) einen
   **KSeF-Token** für seine NIP, nur mit dem Recht zum Lesen von Rechnungen (*przeglądanie faktur*, `InvoiceRead`).
2. In BillBot an der Spur „KSeF (Polen)“ → *+ Konto hinzufügen*: Name, Kunde, **NIP** und **KSeF-Token**.
   Der Token kommt in den Passwortspeicher, nicht in eine Datei.
3. Abrufen. Der erste Lauf holt die letzten 30 Tage, mit `--seit-tagen` auch weiter zurück (BillBot zerlegt
   lange Zeiträume selbst in Abschnitte von 90 Tagen; KSeF erlaubt höchstens 100 Tage je Abfrage).

Ablage: `<Ordner des Kontos>/<Lieferant>/<jahr>/<Rechnungsnummer>_<KSeF-Nummer>.xml` – das FA(3)-XML, so wie es
in KSeF liegt. Die **KSeF-Nummer** ist die amtliche Kennung; sie steht in DATEN_SCAN in `:extern_id` (dazu Lieferant,
NIP des Lieferanten, Bruttobetrag, Währung, Rechnungsdatum, `:art` = `KSeF FA`). Doppelte erkennt BillBot an der
KSeF-Nummer; ein zweiter Lauf fragt nur die Liste ab und lädt nichts erneut.

Einstellungen in `portale.yaml` unter `ksef.api`:
- `umgebung`: `produktion`, `demo` (Vorproduktion) oder `test` (Testumgebung des Ministeriums, eigene Test-NIP und
  Test-Token).
- `nur_lieferanten`: Liste von NIP, z. B. nur die Spediteure; leer = alle Eingangsrechnungen.
- `je_lieferant`: Unterordner je Lieferant (Vorgabe `true`).

Wichtig: Rechnungen aus KSeF sind im polnischen Format **FA(3)**, nicht UBL/CII. Die Prüfung in LP2 muss FA(3) lesen.

Geprüft ist der Abruf gegen eine Nachbildung der KSeF-API (`tests/mock_ksef.py`, mit echter Token-Verschlüsselung);
Feldnamen und Ablauf folgen der offiziellen OpenAPI-Beschreibung. Mit echtem KSeF noch nicht getestet –
dafür zuerst `umgebung: test` mit einem Token aus der Testumgebung verwenden.

## Ablage und LP2

- Dateien: `<Ordner des Kontos>/<jahr>/<Rechnungsnummer>[_<Originalname>].<endung>`;
  Ordner des Kontos ist der eingetragene Ablageordner, sonst `rechnungen/<portal>/<konto>`
  (Standardkonto: `rechnungen/<portal>`).
- `rechnungen/abruf_status.db` merkt sich geladene Rechnungen je Konto (Nummer und SHA-256)
  und ob der LP2-Eintrag geklappt hat. Nichts wird doppelt geladen oder eingetragen.
- `lp2.sql` enthält die Anweisungen `daten_scan_vorhanden` und `daten_scan_einfuegen`.
  **Spaltennamen sind angenommen** (`QUELLE, REFERENZ, DATEINAME, PFAD, PRUEFSUMME,
  DATEITYP, ERSTELLT, STATUS`) und müssen mit LP2SQL.tds.xml abgeglichen werden.
  Unter Oracle `ERSTELLT` ggf. mit `TO_DATE(:erstellt, 'YYYY-MM-DD HH24:MI:SS')`.
- Auf dem Mac braucht pyodbc die Bibliothek unixODBC (`brew install unixodbc`, für SQL Server zusätzlich
  `brew tap microsoft/mssql-release && brew install msodbcsql18`). Fehlt sie, nennt BillBot genau das.
- Ist LP2 nicht erreichbar, bleiben die Dateien liegen und der nächste Lauf
  (oder `--nachholen`) trägt sie nach.

## Tests

```
python -m pytest tests
python tests/mock_portal.py 8765        Test-Portal zum Ausprobieren im Browser
```

68 Tests. 15 laufen mit echtem Browser gegen ein nachgebildetes Portal: Anmeldung mit
Cookie-Banner, Aktionen-Menü (PDF) und direkter CSV-Link, zwei Seiten, kein
Doppeltes, Sitzung wiederverwenden, Datumsfilter, Captcha hält an, falsches
Passwort, fehlende oder leere Zugangsdaten, Portalname in Großbuchstaben, LP2 nicht erreichbar mit Nachholen, ohne LP2.
7 prüfen die Web-Oberfläche: Statusdatei aus älterer Fassung, Demo-Abruf über die Schnittstelle, nur ein Vorgang
gleichzeitig, Schutz gegen fremde Seiten und Hosts, ungültige Aufrufe, Dateizugriff.
4 prüfen die Zugangsdaten: Vorrang von .env, kein Passwortspeicher vorhanden, Abruf nur
mit gespeicherten Daten, Konten über die Oberfläche anlegen/ändern/entfernen ohne Rückgabe des Passworts.
8 prüfen die Konten: Standardkonto, Anlegen/Ändern/Entfernen, nicht beschreibbarer Ordner,
zwei Konten mit eigenen Zugangsdaten und Ordnern, ein Konto ohne Daten stoppt die anderen
nicht, pausiertes Konto, Umstellung einer alten Statusdatei.
10 prüfen die Portaladresse und das Neuladen (eigene Adresse geht vor, Zurücksetzen, ungültige Adressen,
Abruf mit eigener Adresse, Oberfläche) und die Sperre durch die Bot-Erkennung (Code 4).
15 prüfen B2Brouter gegen eine nachgebildete API (`tests/mock_b2brouter.py`): Ablage je Kunde mit
Original und PDF-Ansicht, Metadaten in DATEN_SCAN, Quittieren, kein Doppeltes, neue Rechnung,
Auswahl von Accounts, Datumsfilter, falscher oder fehlender Schlüssel, 429 mit Wiederholung, Ansicht nach Kunden,
Testrechnung als XML und ZUGFeRD-PDF (Terminal und Oberfläche), Fehlerfälle, nur mit Sandbox-Schlüssel.
9 prüfen KSeF gegen eine nachgebildete KSeF-API: Anmeldung mit verschlüsseltem Token, Ablage je Lieferant
mit KSeF-Nummer, kein Doppeltes, Lieferantenfilter, falscher Token oder NIP, Seiten, Obergrenze von 10 000
Treffern, Zeiträume über 90 Tage, abgelaufener Zugriff (Token erneuern), 429, Oberfläche.
Der Modus `--manuell` ist nicht automatisch getestet (braucht ein Fenster).

## Lizenzen der Abhängigkeiten

Playwright (Apache-2.0), PyYAML (MIT), pyodbc (MIT-0), keyring (MIT), truststore (MIT), pypdf (BSD-3-Clause),
cryptography (Apache-2.0 oder BSD-3-Clause), pytest (MIT).
Die B2Brouter-Anbindung nutzt nur die Python-Standardbibliothek (urllib); B2Brouter selbst ist ein
kostenpflichtiger Dienst mit eigenem Vertrag.
