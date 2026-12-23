"""What the agent reads from an invoice, and what it makes of it."""
from datetime import date as Date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Invoice(BaseModel):
    vendor: str = ""
    number: Optional[str] = None
    date: Optional[Date] = None
    period_start: Optional[Date] = None
    period_end: Optional[Date] = None
    currency: Optional[str] = None
    net: Optional[Decimal] = None
    vat: Optional[Decimal] = None
    total: Optional[Decimal] = None
    matched_row: int | None = Field(None, ge=0)
    match_reason: str = ""
    description: str = ""
    source: Literal["rules", "llm"] = "rules"
    warnings: list[str] = Field(default_factory=list)


class EntryLine(BaseModel):
    account: str
    debit: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)


class Entry(BaseModel):
    title: str
    lines: list[EntryLine]


class InvoiceReview(BaseModel):
    invoice: Invoice
    fee_key: Optional[str] = None
    fee_label: Optional[str] = None
    confidence: Literal["high", "medium", "none"] = "none"
    expected_net: Optional[Decimal] = None          # what the Terms and the day count say it should be
    expected_vat: Optional[Decimal] = None
    variance_net: Optional[Decimal] = None          # invoice minus expected
    variance_vat: Optional[Decimal] = None
    status: Literal["matches", "differs", "unmatched", "incomplete"] = "unmatched"
    notes: list[str] = Field(default_factory=list)
    entries: list[Entry] = Field(default_factory=list)
    treatment: str = ""                             # how the difference reaches the NAV
    nav_effect_per_unit: Decimal = Decimal(0)
