# BillBot – Rechnungsabruf DHL / UPS

Holt Rechnungen per Browser-Automatisierung (Playwright) aus den Kundenportalen,
legt sie im Ablageordner ab und trägt sie in die LP2-Tabelle `DATEN_SCAN` ein.

| Portal | Schlüssel | Vorlage aktiv |
|---|---|---|
| UPS Billing Center | `ups` | ja |
| DHL Express MyBill | `dhl_express` | ja |
| DHL Paket Geschäftskundenportal | `dhl_paket` | ja |
| DHL Freight | `dhl_freight` | nein (URL fehlt; offizielle Sales Invoice Push API ist die bessere Wahl) |

## Einrichten (Windows oder Mac)

```
python -m venv .venv
.venv\Scripts\activate            (Mac: source .venv/bin/activate)
pip install -r requirements.txt
python -m playwright install chromium   (nur nötig, wenn browser.kanal leer ist; unter Windows reicht msedge)
copy beispiel.env .env           und Zugangsdaten eintragen
```

## Ausprobieren ohne Zugangsdaten (Demo)

Terminal 1: `python tests/mock_portal.py 8765` (Test-Portal, im Browser unter http://127.0.0.1:8765 ansehbar)
Terminal 2: `python billbot.py --konfig demo.yaml --abrufen demo --sichtbar`

BillBot meldet sich an, öffnet die Rechnungsliste, lädt 5 Rechnungen als PDF und CSV über zwei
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
python billbot.py --abrufen alle                 alle aktiven Portale
python billbot.py --abrufen dhl_express --seit-tagen 30
python billbot.py --anmelden ups                 sichtbar anmelden (Zwei-Faktor, "Gerät merken")
python billbot.py --manuell dhl_paket            selbst klicken; jeder Download wird abgelegt
python billbot.py --nachholen                    offene LP2-Einträge nachtragen
python billbot.py --abrufen alle --ohne-lp2      nur Dateien
```

Windows-Aufgabenplanung: z. B. täglich 06:30 `--abrufen alle`.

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

13 Tests gegen ein nachgebildetes Portal mit echtem Browser: Anmeldung mit
Cookie-Banner, Aktionen-Menü (PDF) und direkter CSV-Link, zwei Seiten, kein
Doppeltes, Sitzung wiederverwenden, Datumsfilter, Captcha hält an, falsches
Passwort, fehlende Zugangsdaten, LP2 nicht erreichbar mit Nachholen, ohne LP2.
Der Modus `--manuell` ist nicht automatisch getestet (braucht ein Fenster).

## Lizenzen der Abhängigkeiten

Playwright (Apache-2.0), PyYAML (MIT), pyodbc (MIT-0), pytest (MIT).
