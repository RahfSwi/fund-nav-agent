"""Which fee of the Terms does an invoice belong to? Keywords, English and Arabic, on the vendor and the description."""
from typing import Optional

from src.services.terms_reader.arabic import contains

from .models import Invoice

# fee key -> phrases; the first fee with a hit wins, so the more specific fees come first
KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("spv_setup_fee", ("set-up cost", "setup cost", "incorporation", "special purpose", "special-purpose", "غرض خاص", "تأسيس")),
    ("property_management_fee", ("property management", "property-management", "leasing", "إدارة العقار")),
    ("audit_fee", ("audit", "auditor", "assurance", "مراجع", "مراجعة")),
    ("custody_fee", ("custody", "custodian", "safekeeping", "حفظ")),
    ("tadawul_fee", ("tadawul", "information publishing", "market information", "نشر المعلومات", "تداول")),
    ("regulatory_fee", ("regulatory", "supervision fee", "supervisory", "رقابية", "رقابي")),
    ("board_remuneration", ("board", "director", "remuneration", "مجلس", "مكافآت")),
    ("management_fee", ("management fee", "manager's fee", "manager fee", "رسوم الإدارة")),
]


def classify(invoice: Invoice) -> tuple[Optional[str], str]:
    """(fee key or None, confidence). 'high' when the description names the fee, 'medium' when only the vendor does."""
    for scope, confidence in ((invoice.description, "high"), (invoice.vendor, "medium")):
        low = scope.lower()
        for key, phrases in KEYWORDS:
            if any((p in low) if p.isascii() else contains(scope, p) for p in phrases):
                return key, confidence
    return None, "none"
