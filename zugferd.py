"""ZUGFeRD / Factur-X: die eingebettete XML-Rechnung (CII) aus einer PDF holen.

Eine ZUGFeRD-Rechnung ist eine PDF/A-3, in der die maschinenlesbare Rechnung als Anhang
steckt (factur-x.xml, zugferd-invoice.xml, xrechnung.xml …). Rechtlich maßgeblich ist bei
ZUGFeRD die XML; über Peppol/B2Brouter wird nur sie übertragen.
"""
from __future__ import annotations

import io

BEKANNTE_NAMEN = ("factur-x.xml", "zugferd-invoice.xml", "zugferd_invoice.xml", "xrechnung.xml", "order-x.xml")


class KeinZugferd(ValueError):
    pass


def ist_pdf(inhalt: bytes) -> bool:
    return inhalt[:1024].lstrip().startswith(b"%PDF")


def ist_rechnungs_xml(inhalt: bytes) -> bool:
    kopf = inhalt[:4096]
    return b"CrossIndustryInvoice" in kopf or b"<Invoice" in kopf or b":Invoice" in kopf \
        or b"CreditNote" in kopf


def xml_aus_pdf(inhalt: bytes) -> tuple[bytes, str]:
    """Gibt (XML, Dateiname) der eingebetteten Rechnung zurück."""
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise KeinZugferd("Für ZUGFeRD-PDFs fehlt das Paket pypdf (pip install -r requirements.txt)") from e
    try:
        anhaenge = PdfReader(io.BytesIO(inhalt)).attachments
    except Exception as e:
        raise KeinZugferd(f"PDF lässt sich nicht lesen: {e}") from e
    kandidaten = []
    for name, dateien in anhaenge.items():
        for daten in dateien:
            if name.lower().endswith(".xml") and ist_rechnungs_xml(daten):
                rang = BEKANNTE_NAMEN.index(name.lower()) if name.lower() in BEKANNTE_NAMEN else len(BEKANNTE_NAMEN)
                kandidaten.append((rang, name, daten))
    if not kandidaten:
        raise KeinZugferd("Die PDF enthält keine eingebettete XML-Rechnung (kein ZUGFeRD/Factur-X). "
                          "Eine reine PDF ist keine E-Rechnung.")
    _, name, daten = min(kandidaten, key=lambda k: k[0])
    return daten, name
