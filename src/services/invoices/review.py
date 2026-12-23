"""Check an invoice against the Terms, and propose the entries.

The Terms say what a fee should be (an annual amount, taken on actual days). The invoice says what the vendor billed. The
difference is a true-up of the accrual the NAV engine already carries, so the proposed entry is "release the accrual, book
the invoice": it balances by construction. Nothing is posted: these are suggestions for a person to approve.
"""
from decimal import Decimal
from typing import Optional

from src.core.models import FeeTerm, Terms
from src.services.nav_engine.calendar import days_inclusive
from src.services.nav_engine.engine import NavResult
from src.services.nav_engine.inputs import Assumptions, FundInputs
from src.services.nav_engine.ledger import q2


from .models import Entry, EntryLine, Invoice, InvoiceReview

PAYABLE, VENDORS, CASH, VAT = "Accrued fees and VAT payable", "Accounts payable (vendors)", "Cash", "Expense: VAT on fees"
INSIDE_THE_ESTIMATE = ("custody_fee", "audit_fee", "board_remuneration", "regulatory_fee", "tadawul_fee", "property_management_fee")
ZERO = Decimal(0)
NET_MIN = Decimal("5")
NET_FRACTION = Decimal("0.005")
VAT_POINTS = Decimal("0.05")


def excel_match(row, vat_rate):
    """Mirror review tolerances, in riyals and percentage points."""
    return (f'=IF(AND(ABS(O{row})<=MAX({NET_MIN},M{row}*{NET_FRACTION}),'
            f'IF(N{row}>0,ABS(Q{row}*100-{vat_rate})<={VAT_POINTS},H{row}=0)),'
            '"matches","differs")')



def _expected(fee: FeeTerm, inv: Invoice, terms: Terms, result: NavResult, a: Assumptions) -> tuple[Optional[Decimal], Optional[Decimal], str]:
    """(expected net, expected VAT, a note when it cannot be worked out)."""
    vat_on = bool(fee.vat_applies) and a.apply_vat
    if fee.kind == "fixed_amount" and fee.period == "per_year":
        if not (inv.period_start and inv.period_end):
            return None, None, "The invoice states no service period, so it cannot be compared with an annual amount."
        days = days_inclusive(inv.period_start, inv.period_end)
        net = q2(a.fee_rates.get(fee.key, fee.value) * days / Decimal(terms.day_count or 365))
        return net, (q2(net * a.vat_rate_pct / 100) if vat_on else ZERO), ""
    if fee.kind == "fixed_amount" and fee.period == "one_time":
        return fee.value, (q2(fee.value * a.vat_rate_pct / 100) if vat_on else ZERO), ""
    if fee.kind == "percent" and inv.period_start and inv.period_end:
        for p in result.periods:
            if (p.start, p.end) == (inv.period_start, inv.period_end):
                row = next((r for r in result.fee_rows if r.period == p.index and r.key == fee.key and not r.memo), None)
                if row:
                    return row.accrued, row.vat, ""
    return None, None, "Compare this one by hand with the Fees sheet: its amount depends on the balance over the period."


def review_invoice(inv: Invoice, terms: Terms, fund: FundInputs, a: Assumptions, result: NavResult) -> InvoiceReview:
    r = InvoiceReview(invoice=inv)
    if inv.net is None or inv.total is None:
        r.status, r.notes = "incomplete", ["The amounts could not be read, so nothing can be checked or booked."]
        return r
    vat = inv.vat
    if vat is None or inv.net <= 0 or vat < 0 or inv.net + vat != inv.total:
        r.status = "incomplete"
        r.notes.append("Check amounts: positive net plus stated VAT must equal the invoice total. No entry proposed.")
        return r
    index = inv.matched_row
    if index is None or not 0 <= index < len(terms.fees):
        r.status = "unmatched"
        r.notes = [inv.match_reason or "No direct match in the fund terms."]
        r.treatment = "Waiting for review."
        return r
    fee = terms.fees[index]
    key = fee.key
    r.fee_key, r.fee_label = key, fee.name_en
    r.notes.append(inv.match_reason)
    if inv.currency and terms.currency and inv.currency.upper() != terms.currency.upper():
        r.status = "incomplete"
        r.notes.append(f"The invoice is in {inv.currency} and the fund fees are in {terms.currency}. No amount comparison was made.")
        return r
    expected_net, expected_vat, why = _expected(fee, inv, terms, result, a)
    if expected_net is None:
        r.status, r.notes = "incomplete", r.notes + [why]
        return r
    errors = []
    if not inv.currency or not terms.currency:
        errors.append("Currency not stated. Confirm currency before comparison.")
    if not inv.date or not fund.start <= inv.date <= fund.end:
        errors.append("Invoice date missing or outside the fund period.")
    if (inv.period_start or inv.period_end) and not (inv.period_start and inv.period_end and
            fund.start <= inv.period_start <= inv.period_end <= fund.end):
        errors.append("Service dates incomplete, reversed or outside the fund period.")
    if errors:
        r.status = "incomplete"
        r.notes.extend(errors)
        return r
    r.expected_net, r.expected_vat = expected_net, expected_vat
    r.variance_net, r.variance_vat = inv.net - expected_net, vat - expected_vat

    vat_problem = False
    rate = (vat / inv.net * 100) if inv.net else ZERO
    if expected_vat > ZERO and abs(rate - a.vat_rate_pct) > VAT_POINTS:
        r.notes.append(f"VAT is {rate:.2f}% of the net amount; the Terms add VAT to this fee ({a.vat_rate_pct}% assumed).")
        vat_problem = True
    elif expected_vat == ZERO and vat > 0:
        r.notes.append("The invoice charges VAT, but the selected scenario expects zero VAT.")
        vat_problem = True
    tolerance = max(NET_MIN, expected_net * NET_FRACTION)
    r.status = "matches" if abs(r.variance_net) <= tolerance and not vat_problem else "differs"
    if r.status == "differs" and abs(r.variance_net) > tolerance:
        r.notes.append(f"Net differs by {r.variance_net:+,.2f} {inv.currency}. Review the billed amount and service period.")
        if fee.kind == "fixed_amount" and fee.period == "per_year":
            r.notes.append("A flat half-year or quarter can differ from accrual using the actual number of days.")

    # the entries: release what is already accrued, book the invoice, true up the difference
    def side(account: str, amount: Decimal) -> EntryLine:
        return EntryLine(account=account, debit=amount) if amount >= 0 else EntryLine(account=account, credit=-amount)

    provision = expected_net + expected_vat
    lines = [EntryLine(account=PAYABLE, debit=provision)] if provision else []
    if r.variance_net:
        lines.append(side(f"Expense: {fee.name_en} (true-up)", r.variance_net))
    if r.variance_vat:
        lines.append(side(VAT + " (true-up)", r.variance_vat))
    lines.append(EntryLine(account=VENDORS, credit=inv.total))
    r.entries = [Entry(title="On receipt: release the accrual and book the invoice", lines=lines),
                 Entry(title="When it is paid", lines=[EntryLine(account=VENDORS, debit=inv.total), EntryLine(account=CASH, credit=inv.total)])]

    if any(sum(line.debit - line.credit for line in entry.lines) != ZERO for entry in r.entries):
        r.status, r.entries = "incomplete", []
        r.notes.append("Proposed entry did not balance. Review manually.")
        r.expected_net = r.expected_vat = None
        return r
    inside = a.operating_expenses_mode == "estimate_cap" and key in INSIDE_THE_ESTIMATE
    if inside:
        r.treatment = ("Absorbed inside the 0.65% estimate: the estimate is charged in full, so the difference changes the "
                       "balance of the estimate, not the NAV, while the items stay inside it.")
    else:
        r.nav_effect_per_unit = -(r.variance_net + r.variance_vat) / fund.units
        r.treatment = "If posted as a true-up, the difference including VAT would change the NAV."
    return r
