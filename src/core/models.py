"""The shape of what the agent reads from the Terms and Conditions (terms.json).

Every value carries where it came from: the PDF page and a short quote, so a person can check it.
"""
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

Kind = Literal["percent", "percent_range", "fixed_amount"]
Period = Literal["per_year", "one_time", "per_event"]
Frequency = Literal["annual", "semi_annual", "quarterly", "one_time", "on_event", "unknown"]
Basis = Literal[
    "fund_assets",
    "net_asset_value",
    "assets_after_expenses_and_liabilities",
    "subscription_amount",
    "redeemed_units_nav",
    "purchase_price",
    "sale_price",
    "rental_income",
    "none",
    "unknown",
]
Source = Literal["deterministic", "llm"]


class Evidence(BaseModel):
    page: int
    quote: str


class FeeTerm(BaseModel):
    key: str
    name_en: str
    name_ar: str
    kind: Kind
    value: Decimal                          # a percent as written (1.75 means 1.75%) or an amount in SAR
    value_max: Optional[Decimal] = None     # only for percent_range
    period: Period = "per_year"             # what the value refers to
    accrual_frequency: Frequency = "unknown"
    payment_terms: Optional[str] = None
    minimum_sar: Optional[Decimal] = None
    paid_frequency: Frequency = "unknown"   # how often it is settled
    basis: Basis = "unknown"                # what a percent is taken from
    payer: Literal["fund", "unitholder", "unknown"] = "fund"
    vat_applies: Optional[bool] = None      # None: the document does not say
    source: Source = "deterministic"
    evidence: list[Evidence] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RedemptionTier(BaseModel):
    label: str                              # e.g. "before the end of year 2"
    percent: Decimal
    source: Source = "deterministic"
    evidence: list[Evidence] = Field(default_factory=list)


class ValuationTerms(BaseModel):
    frequency: Frequency
    months: list[int]                       # calendar months, 6 and 12 for June and December
    weekday: str                            # "wednesday"
    occurrence: str                         # "last"
    if_not_business_day: str
    source: Source = "deterministic"
    evidence: list[Evidence] = Field(default_factory=list)


class WorkedExample(BaseModel):
    """The document's own fee example. It is the best test of how the fees are meant to be taken."""
    source: Source = 'deterministic'
    total_assets: Decimal
    management_fee: Decimal
    other_fees: Decimal
    nav: Decimal
    management_fee_rate_percent: Decimal    # recomputed: management_fee / total_assets
    other_fees_rate_percent: Decimal
    arithmetic_consistent: bool             # total_assets - fees == nav
    evidence: list[Evidence] = Field(default_factory=list)


class Terms(BaseModel):
    fund_name_ar: Optional[str] = None
    fund_name_en: Optional[str] = None
    currency: Optional[str] = None
    initial_unit_price: Optional[Decimal] = None
    day_count: Optional[int] = None
    valuation: Optional[ValuationTerms] = None
    fees: list[FeeTerm] = Field(default_factory=list)
    redemption_tiers: list[RedemptionTier] = Field(default_factory=list)
    worked_example: Optional[WorkedExample] = None
    not_parsed: list[str] = Field(default_factory=list)   # present in the document, needs the model or a person
    agreement: dict[str, str] = Field(default_factory=dict)  # per item: rules and model agree / conflict / one only
    warnings: list[str] = Field(default_factory=list)

    def fee(self, key: str) -> Optional[FeeTerm]:
        return next((f for f in self.fees if f.key == key), None)
