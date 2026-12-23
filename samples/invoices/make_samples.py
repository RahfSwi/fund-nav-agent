"""Synthetic sample invoices for the case study. Every vendor and number here is invented: no real invoice is used.

    python samples/invoices/make_samples.py

Writes one PDF per invoice next to this file. The five cover the cases the agent has to handle: an amount that matches the
Terms to the halala, flat half-year and quarter bills that differ slightly from a day-count accrual, a wrong VAT rate, a fee
with no VAT, and a bill that matches no fee in the Terms.
"""
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent

INVOICES = [
    dict(file="invoice_1_audit.pdf", vendor="Al-Noor Audit & Assurance (sample)", number="AN-2026-0147", date="05 Jul 2026",
         period="01 Jan 2026 to 30 Jun 2026", desc="Statutory audit fee, first half of 2026",
         net="18,000.00", vat_rate="15%", vat="2,700.00", total="20,700.00"),
    dict(file="invoice_2_custody.pdf", vendor="Najd Custody Services (sample)", number="NC-Q1-2026-009", date="05 Apr 2026",
         period="01 Jan 2026 to 31 Mar 2026", desc="Custody fee, first quarter of 2026",
         net="12,328.77", vat_rate="15%", vat="1,849.32", total="14,178.09"),
    dict(file="invoice_3_publishing.pdf", vendor="Exchange Information Services (sample)", number="EIS-26-0331", date="03 Jul 2026",
         period="01 Jan 2026 to 30 Jun 2026", desc="Market information publishing fee, first half of 2026",
         net="2,500.00", vat_rate="12%", vat="300.00", total="2,800.00"),
    dict(file="invoice_4_regulatory.pdf", vendor="Market Regulator (sample)", number="MR-2026-H1", date="02 Jul 2026",
         period="01 Jan 2026 to 30 Jun 2026", desc="Regulatory supervision fee, first half of 2026",
         net="3,750.00", vat_rate="0%", vat="0.00", total="3,750.00"),
    dict(file="invoice_5_marketing.pdf", vendor="Desert Bloom Marketing (sample)", number="DB-0612", date="12 Jun 2026",
         period=None, desc="Brand refresh workshop",
         net="12,000.00", vat_rate="15%", vat="1,800.00", total="13,800.00"),
]


def draw(spec: dict) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 70

    def line(text, size=11, bold=False, gap=22):
        nonlocal y
        page.insert_text((60, y), text, fontsize=size, fontname="hebo" if bold else "helv", color=(0.08, 0.12, 0.2))
        y += gap

    line("INVOICE", 22, bold=True, gap=30)
    line("SAMPLE: a synthetic invoice for the case study, not a real document.", 9, gap=30)
    line(f"From: {spec['vendor']}")
    line("Bill to: SNB Capital Real Estate Fund (case-study example)", gap=30)
    line(f"Invoice no: {spec['number']}")
    line(f"Invoice date: {spec['date']}")
    if spec["period"]:
        line(f"Service period: {spec['period']}")
    line(f"Description: {spec['desc']}", gap=34)
    line(f"Net amount (SAR): {spec['net']}")
    line(f"VAT {spec['vat_rate']} (SAR): {spec['vat']}")
    line(f"Total (SAR): {spec['total']}", 13, bold=True, gap=34)
    line("Payment terms: 30 days from the invoice date", 10)
    doc.save(HERE / spec["file"])
    doc.close()


if __name__ == "__main__":
    for spec in INVOICES:
        draw(spec)
        print("wrote", spec["file"])
