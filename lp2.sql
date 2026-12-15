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
-- Nur bei E-Rechnungen (B2Brouter/Peppol, KSeF) gefüllt, sonst NULL:
--   :extern_id       Rechnungs-ID bei B2Brouter bzw. KSeF-Nummer (Polen)
--   :art             E-Rechnung (rechtsgültige Datei) oder Ansicht (PDF-Darstellung)
--   :kunde           Name des Kunden (B2Brouter-Account), an den die Rechnung ging
--   :kunde_id        ID des B2Brouter-Accounts
--   :kunde_ustid     USt-IdNr. des Kunden
--   :lieferant       Rechnungssteller (z. B. DHL Express Germany GmbH)
--   :lieferant_ustid USt-IdNr. des Rechnungsstellers
--   :rechnungsdatum  Rechnungsdatum (JJJJ-MM-TT)
--   :betrag          Rechnungsbetrag brutto
--   :waehrung        Währung, z. B. EUR

-- name: daten_scan_vorhanden
SELECT 1 FROM DATEN_SCAN WHERE PRUEFSUMME = :pruefsumme;

-- name: daten_scan_einfuegen
INSERT INTO DATEN_SCAN (QUELLE, REFERENZ, DATEINAME, PFAD, PRUEFSUMME, DATEITYP, ERSTELLT, STATUS)
VALUES (:quelle, :referenz, :dateiname, :pfad, :pruefsumme, :dateityp, :erstellt, :status);
