"""What the engine is given besides the Terms: the fund's own data and the assumptions, each with its reason."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True)
class FundInputs:
    """The example fund of the case study. Sample data only."""
    name: str = "SNB Capital Real Estate Fund (case-study example)"
    fund_size: Decimal = Decimal("100000000")
    unit_price: Decimal = Decimal("10")
    property_value: Decimal = Decimal("90000000")
    property_yield_pct: Decimal = Decimal("7")
    cash: Decimal = Decimal("10000000")
    start: date = date(2026, 1, 1)
    end: date = date(2026, 12, 31)

    def __post_init__(self):
        if self.property_value + self.cash != self.fund_size:
            raise ValueError("property value + cash must equal the fund size")
        if min(self.fund_size, self.unit_price, self.property_value) <= 0 or self.cash < 0:
            raise ValueError("fund size, unit price and property value must be positive")
        if self.end < self.start:
            raise ValueError("the period ends before it starts")

    @property
    def units(self) -> Decimal:
        return self.fund_size / self.unit_price


@dataclass(frozen=True)
class Assumptions:
    """Switches the document leaves open. The defaults are the proposal in docs/design.md; each is shown, with its
    reason, on the Assumptions sheet."""
    management_fee_base: Literal["total_assets", "nav"] = "nav"
    operating_expenses_mode: Literal["estimate_cap", "known_items_only"] = "estimate_cap"
    include_spv_setup: bool = True
    include_property_management: bool = True             # p. 17: applies to rented, income-producing property
    property_management_pct: Decimal = Decimal("7")      # of net rent, page 17 ("7% or SAR 300,000, whichever is higher")
    property_management_min: Decimal = Decimal("300000")
    apply_vat: bool = True
    vat_rate_pct: Decimal = Decimal("15")                # not in the document: the VAT authority's rate in the Kingdom
    rent_collection: Literal["month_end"] = "month_end"
    holidays: tuple[date, ...] = ()
    approved_model_fees: frozenset[str] = field(default_factory=frozenset)   # fees only the model read, a person approved

    row_edits: dict = field(default_factory=dict)
    fee_rates: dict[str, Decimal] = field(default_factory=dict)
    fee_bases: dict[str, str] = field(default_factory=dict)
    fee_payments: dict[str, str] = field(default_factory=dict)

    def base_for(self, key):
        return self.fee_bases.get(key, self.management_fee_base)

    def rows(self) -> list[tuple[str, str, str, str]]:
        """(name, value, reason, where it comes from) for the Assumptions sheet."""
        return [
            ("Management and operating expense base", self.management_fee_base,
             "Both rates use the previous day's closing balance. Page 9 refers to net assets. "
             "The illustration on pp. 17–18 uses total assets. The case applies 1% with no waiver.",
             "Terms pp. 9, 15, 17–18"),
            ("Operating expenses", self.operating_expenses_mode,
             ("The workbook uses the full 0.65% estimate because actual expenses were not provided. "
              "In a live fund, actual eligible expenses would be reconciled against the estimate."
              if self.operating_expenses_mode == "estimate_cap" else "Listed items replace the estimate. Actual costs are unavailable."),
             "pp. 9, 17–18"),
            ("Special-purpose company set-up cost (SAR 50,000)", str(self.include_spv_setup),
             "One-time cost on creation; charged on the start date, outside the 0.65%.", "assumption"),
            ("Property-management fee", str(self.include_property_management),
             "Use the higher of the percentage of net rent and the minimum above. With no service costs supplied, "
             "rent is used as net rent. Included within the full estimate. "
             "Charged on top only when 'known items only' is chosen. The leasing-contract fee (3% / 5% of contract "
             "value, p. 17) is not included: the case gives no lease terms.",
             "document p. 10, 17, assumption"),
            ("VAT on fees", str(self.apply_vat),
             "The document says fees are 'plus VAT' without a rate; non-recoverable, charged as an expense.", "assumption"),
            ("VAT rate (%)", str(self.vat_rate_pct), "Not stated in the document.", "external: VAT authority"),
            ("Rent collection", self.rent_collection, "Rent accrues daily and is received at each month end.", "assumption"),
            ("Day count", "actual / 365", "The management fee is calculated on actual days with a 365-day year.", "document p. 9"),
            ("Rounding", "2 decimals, cumulative", "Each accrual is posted so the running total equals the rounded true total.", "method"),
            ("Subscription fee (1.75%)", "excluded",
             "Paid by the investor to the fund manager on subscription, not by the fund.", "document p. 9"),
            ("Redemptions, purchases, sales in 2026", "none",
             "So redemption, acquisition, sale and developer performance fees are zero.", "case study"),
            ("Interest on cash", "none", "Not stated.", "assumption"),
        ]
