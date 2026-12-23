"""Request shapes. The defaults are the case-study fund and the proposed assumptions (one source of truth for the page)."""
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from src.core.models import Terms
from src.services.invoices.models import Invoice
from src.services.nav_engine.inputs import Assumptions, FundInputs


class FundIn(BaseModel):
    name: str = "SNB Capital Real Estate Fund (case-study example)"
    fund_size: Decimal = Decimal("100000000")
    unit_price: Decimal = Decimal("10")
    property_value: Decimal = Decimal("90000000")
    property_yield_pct: Decimal = Decimal("7")
    cash: Decimal = Decimal("10000000")
    start: date = date(2026, 1, 1)
    end: date = date(2026, 12, 31)

    def to_inputs(self) -> FundInputs:
        return FundInputs(**self.model_dump())


EditableFee = Literal["management_fee", "operating_expenses", "custody_fee", "audit_fee", "board_remuneration"]
PercentFee = Literal["management_fee", "operating_expenses"]


class RowEdit(BaseModel):
    amount: Decimal | None = Field(None, ge=0)
    maximum: Decimal | None = Field(None, ge=0)
    basis: str | None = Field(None, min_length=1, max_length=500)
    payment: str | None = Field(None, min_length=1, max_length=500)


class AssumptionsIn(BaseModel):
    row_edits: dict[str, RowEdit] = Field(default_factory=dict)
    fee_rates: dict[EditableFee, Decimal] = Field(default_factory=dict)
    fee_bases: dict[PercentFee, Literal["nav", "total_assets"]] = Field(default_factory=dict)
    fee_payments: dict[EditableFee, Literal["valuation", "quarter_end", "year_end"]] = Field(default_factory=dict)

    management_fee_base: Literal["total_assets", "nav"] = "nav"
    operating_expenses_mode: Literal["estimate_cap", "known_items_only"] = "estimate_cap"
    include_spv_setup: bool = True
    include_property_management: bool = True
    property_management_pct: Decimal = Decimal("7")
    property_management_min: Decimal = Decimal("300000")
    apply_vat: bool = True
    vat_rate_pct: Decimal = Decimal("15")
    holidays: list[date] = Field(default_factory=list)
    approved_model_fees: list[str] = Field(default_factory=list)

    def to_assumptions(self, terms: Terms | None = None) -> Assumptions:
        for key, rate in self.fee_rates.items():
            if not rate.is_finite() or rate < 0 or (key in ("management_fee", "operating_expenses") and rate > 100):
                raise ValueError(f"Invalid approved rate or amount for {key}")
        data = self.model_dump()
        data["holidays"] = tuple(self.holidays)
        data["approved_model_fees"] = frozenset(self.approved_model_fees)
        if self.row_edits:
            self.apply_row_edits(terms, data)
        return Assumptions(**data)

    def apply_row_edits(self, terms, data):
        from src.services.nav_engine.fees import SETTLE

        schedules = {"On valuation dates": "valuation", "Quarter-end": "quarter_end", "Year-end": "year_end"}
        bases = {"Net assets": "nav", "Total assets": "total_assets"}
        seen = {}
        for ref, edit in self.row_edits.items():
            group, _, index = ref.partition(":")
            if terms is None or group not in ("fee", "tier") or not index.isascii() or not index.isdigit():
                raise ValueError("Invalid edited row reference.")
            rows = terms.fees if group == "fee" else terms.redemption_tiers
            if int(index) >= len(rows):
                raise ValueError("The edited row is outside the reading.")
            row = rows[int(index)]
            changes = edit.model_dump(exclude_none=True)
            data["row_edits"][ref] = changes
            percent = group == "tier" or row.kind != "fixed_amount"
            low = edit.amount if edit.amount is not None else (row.percent if group == "tier" else row.value)
            high = edit.maximum if edit.maximum is not None else getattr(row, "value_max", None)
            if (percent and low > 100) or (high is not None and (high < low or high > 100)):
                raise ValueError("Invalid rate or range for "+ref)
            if group == "tier" or row.key not in SETTLE:
                continue
            for field, value in changes.items():
                identity = (row.key, field)
                if identity in seen and seen[identity] != value:
                    raise ValueError("Conflicting edits for "+row.name_en+". Choose one calculation value across its source rows.")
                seen[identity] = value
                if field == "amount":
                    data["fee_rates"][row.key] = value
                elif field == "payment" and value in schedules:
                    data["fee_payments"][row.key] = schedules[value]
                elif field == "basis" and row.key in ("management_fee","operating_expenses") and value in bases:
                    data["fee_bases"][row.key] = bases[value]
                else:
                    raise ValueError("The 2026 calculation does not support this "+field+" for "+row.name_en+
                                     ". Review the edit before calculating NAV.")


class NavRequest(BaseModel):
    terms: Terms
    fund: FundIn = Field(default_factory=FundIn)
    assumptions: AssumptionsIn = Field(default_factory=AssumptionsIn)
    invoices: list[Invoice] = Field(default_factory=list)     # optional: read and checked, then shown on the Invoices sheet


class TermsComparisonRequest(BaseModel):
    rules: Terms
    model: Terms
