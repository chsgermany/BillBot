-- SQL für den Rechnungsabruf (SQL Server und Oracle).
-- Spaltennamen von DATEN_SCAN sind ANGENOMMEN – bitte mit LP2SQL.tds.xml abgleichen.
-- Verfügbare Parameter:
--   :quelle        Portal-Kennung, z. B. UPS, DHL_EXPRESS, DHL_PAKET, DHL_FREIGHT
--   :referenz      Rechnungsnummer laut Portal
--   :dateiname     Dateiname ohne Pfad
--   :pfad          vollständiger Pfad der abgelegten Datei
--   :pruefsumme    SHA-256 der Datei
--   :dateityp      PDF, CSV, XML, ZIP ...
--   :erstellt      Zeitpunkt der Ablage (Text, ISO-Format)
--   :status        Startstatus für den Daten-Scan (Vorgabe: NEU)
--   :konto         Kennung des Kundenkontos (z. B. standard, werk2)
--   :konto_name    Name des Kundenkontos (z. B. Werk 2)

-- name: daten_scan_vorhanden
SELECT 1 FROM DATEN_SCAN WHERE PRUEFSUMME = :pruefsumme;

-- name: daten_scan_einfuegen
INSERT INTO DATEN_SCAN (QUELLE, REFERENZ, DATEINAME, PFAD, PRUEFSUMME, DATEITYP, ERSTELLT, STATUS)
VALUES (:quelle, :referenz, :dateiname, :pfad, :pruefsumme, :dateityp, :erstellt, :status);
