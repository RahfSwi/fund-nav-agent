"""Sanity checks on terms, whichever reader produced them. They return warnings; they never change a value."""
from decimal import Decimal

from src.core.models import Terms

# What a CMA-template fund must state. A missing one is a reading failure or an unusual document: say so.
REQUIRED_FEES = ("subscription_fee", "management_fee", "operating_expenses", "custody_fee", "audit_fee")


def validate(terms: Terms) -> list[str]:
    warnings = []
    keys = {f.key for f in terms.fees}
    for key in REQUIRED_FEES:
        if key not in keys:
            warnings.append(f"{key}: not found in the document.")
    if terms.valuation is None:
        warnings.append("valuation: the valuation days were not found.")
    if not terms.redemption_tiers:
        warnings.append("redemption_fee: the tiers were not found.")
    for fee in terms.fees:
        if fee.kind == "fixed_amount":
            if fee.value <= 0:
                warnings.append(f"{fee.key}: the amount {fee.value} is not positive.")
        elif not (Decimal(0) <= fee.value <= 100):
            warnings.append(f"{fee.key}: the percent {fee.value} is outside 0-100.")
        if fee.value_max is not None and fee.value_max < fee.value:
            warnings.append(f"{fee.key}: the upper end {fee.value_max} is below the lower end {fee.value}.")
        if not fee.evidence:
            warnings.append(f"{fee.key}: no page or quote to check it against.")
    percents = [t.percent for t in terms.redemption_tiers]
    if percents != sorted(percents, reverse=True):
        warnings.append("redemption_fee: the tiers do not fall as the holding period grows.")
    return warnings
