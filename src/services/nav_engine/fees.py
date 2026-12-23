"""Which fees the fund is charged, and how, taken from the Terms. Nothing is defaulted: a missing term is an error."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Optional

from src.core.models import FeeTerm, Terms

from .inputs import Assumptions, FundInputs
from .ledger import q2

KNOWN_ITEMS = ("custody_fee", "audit_fee", "board_remuneration", "regulatory_fee", "tadawul_fee")
SETTLE = {"management_fee": "valuation", "operating_expenses": "valuation", "custody_fee": "quarter_end",
          "audit_fee": "valuation", "board_remuneration": "year_end", "regulatory_fee": "valuation",
          "tadawul_fee": "valuation", "spv_setup_fee": "immediate", "property_management_fee": "valuation"}


class MissingTerms(Exception):
    """The Terms do not give something the calculation needs. `problems` says what, one line each."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class FeeLine:
    key: str
    label: str
    account: str
    kind: Literal["percent", "fixed_per_year", "one_time"]
    value: Decimal                      # a percent, or an amount in SAR
    settle: Literal["valuation", "quarter_end", "year_end", "immediate"]
    vat: bool
    formula: str
    source: str
    memo: bool = False                  # shown inside another line (the 0.65% estimate), never posted


def static_year(total_assets: Decimal, management_pct: Decimal, other_pct: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """The document's own example: a full year on one balance. Returns (management fee, other fees, NAV)."""
    management = q2(total_assets * management_pct / 100)
    other = q2(total_assets * other_pct / 100)
    return management, other, total_assets - management - other


def _label(fee: FeeTerm) -> str:
    return f"{fee.name_en} ({fee.name_ar})" if fee.name_ar else fee.name_en


def _pages(fee: FeeTerm) -> str:
    return "terms p. " + ", ".join(str(p) for p in sorted({e.page for e in fee.evidence}))


def property_terms(terms: Terms, a: Assumptions):
    """Use a consistent, approved higher-of pair. Never combine unrelated developer rows."""
    rows = [f for f in terms.fees if f.key == "property_management_fee" and f.source == "llm"
            and (f.basis == "rental_income" or f.minimum_sar is not None)]
    pairs = {(f.value, f.minimum_sar) for f in rows if f.minimum_sar is not None}
    if rows and "property_management_fee" in a.approved_model_fees and pairs:
        if (len(pairs) != 1 or any(f.kind != "percent" or not 0 <= f.value <= 100
                or f.minimum_sar is None or f.minimum_sar <= 0 or f.basis != "rental_income" for f in rows)):
            raise MissingTerms(["Review conflicting or incomplete property management terms."])
        pct, minimum = pairs.pop()
        return a.fee_rates.get("property_management_fee",pct), minimum, _pages(rows[0]) + " (OpenAI)"
    return a.fee_rates.get("property_management_fee",a.property_management_pct), a.property_management_min, "Case assumption (p. 17)"


def build_plan(terms: Terms, fund: FundInputs, a: Assumptions) -> list[FeeLine]:
    problems: list[str] = []

    def need(key: str, kind: str) -> Optional[FeeTerm]:
        fee = terms.fee(key)
        if fee is None:
            problems.append(f"{key}: not in the terms")
            return None
        if fee.source == "llm" and key not in a.approved_model_fees:
            problems.append(f"{key}: read by the model only; approve it before it is used")
            return None
        if (kind == "percent") != (fee.kind != "fixed_amount"):
            problems.append(f"{key}: expected a {kind} but the terms give a {fee.kind}")
            return None
        return fee

    if terms.day_count is None:
        problems.append("day_count: not in the terms")
    if terms.valuation is None:
        problems.append("valuation: not in the terms")
    day_count = terms.day_count or 365
    def base_word(key):
        return "total assets" if a.base_for(key) == "total_assets" else "NAV"

    plan: list[FeeLine] = []
    management = need("management_fee", "percent")
    if management:
        management = management.model_copy(update={"value": a.fee_rates.get("management_fee", management.value)})
        plan.append(FeeLine("management_fee", _label(management), "management_fee", "percent", management.value,
                            a.fee_payments.get("management_fee", SETTLE["management_fee"]), bool(management.vat_applies) and a.apply_vat,
                            f"{management.value}% × {base_word("management_fee")} of the previous day × days ÷ {day_count}", _pages(management)))

    known = {k: need(k, "fixed") if (a.operating_expenses_mode == "known_items_only") else terms.fee(k) for k in KNOWN_ITEMS}
    if a.operating_expenses_mode == "estimate_cap":
        cap = need("operating_expenses", "percent")
        if cap:
            cap = cap.model_copy(update={"value": a.fee_rates.get("operating_expenses", cap.value)})
            plan.append(FeeLine("operating_expenses", _label(cap), "operating_expenses", "percent", cap.value,
                                a.fee_payments.get("operating_expenses", SETTLE["operating_expenses"]), bool(cap.vat_applies) and a.apply_vat,
                                f"{cap.value}% × {base_word("operating_expenses")} of the previous day × days ÷ {day_count} (charged in full, as the "
                                f"document's example does)", _pages(cap)))
        for key, fee in known.items():       # shown inside the estimate, only when the terms have them
            if fee and fee.kind == "fixed_amount" and (fee.source == "deterministic" or key in a.approved_model_fees):
                plan.append(FeeLine(key, _label(fee), key, "fixed_per_year", a.fee_rates.get(key, fee.value), a.fee_payments.get(key, SETTLE[key]), False,
                                    f"SAR {a.fee_rates.get(key, fee.value):,} × days ÷ {day_count}", _pages(fee), memo=True))
    else:
        for key, fee in known.items():
            if fee:
                plan.append(FeeLine(key, _label(fee), key, "fixed_per_year", a.fee_rates.get(key, fee.value), a.fee_payments.get(key, SETTLE[key]),
                                    bool(fee.vat_applies) and a.apply_vat,
                                    f"SAR {a.fee_rates.get(key, fee.value):,} × days ÷ {day_count}", _pages(fee)))

    if a.include_spv_setup:
        spv = need("spv_setup_fee", "fixed")
        if spv:
            plan.append(FeeLine("spv_setup_fee", _label(spv), "spv_setup_fee", "one_time", a.fee_rates.get("spv_setup_fee",spv.value), a.fee_payments.get("spv_setup_fee","immediate"),
                                bool(spv.vat_applies) and a.apply_vat, f"SAR {spv.value:,} once, on the start date",
                                _pages(spv)))

    if a.include_property_management:
        annual_rent = fund.property_value * fund.property_yield_pct / 100
        pct, minimum, origin = property_terms(terms, a)
        amount = max(annual_rent * pct / 100, minimum)
        # With the 0.65% estimate charged in full, the fee is part of it (the fixed items plus this fee come to about
        # 619,500 of roughly 650,000); with only the known fixed items charged, it is charged on top.
        inside = a.operating_expenses_mode == "estimate_cap"
        plan.append(FeeLine("property_management_fee", "Property-management fee (رسوم إدارة العقار)",
                            "property_management_fee", "fixed_per_year", amount, a.fee_payments.get("property_management_fee",SETTLE["property_management_fee"]), False,
                            f"max({pct}% × annual rent, SAR {minimum:,}) × days ÷ {day_count}",
                            origin, memo=inside))
    if problems:
        raise MissingTerms(problems)
    return plan
