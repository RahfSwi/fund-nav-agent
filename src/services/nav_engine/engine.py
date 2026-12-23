"""The NAV calculation: day by day, through a double-entry ledger. Decimal only, no model.

Each day: accrue the rent and every fee (on the previous day's closing balance), settle what falls due, collect rent at
month end, then check assets - liabilities == capital + net income. NAV is taken on each valuation day and at period end.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from src.core.models import Terms

from .calendar import daterange, days_inclusive, month_ends, quarter_ends, valuation_dates
from .fees import build_plan
from .inputs import Assumptions, FundInputs
from .ledger import Accrual, Ledger, Line, q2

ZERO = Decimal(0)
NAV_PER_UNIT_PLACES = Decimal("0.0001")


@dataclass
class Snapshot:
    day: date
    label: str
    cash: Decimal
    rent_receivable: Decimal
    investment_property: Decimal
    total_assets: Decimal
    accrued_fees_payable: Decimal
    unitholders_capital: Decimal
    retained_earnings: Decimal
    nav: Decimal
    nav_per_unit: Decimal


@dataclass
class Period:
    index: int
    start: date
    end: date
    days: int
    rental_income: Decimal
    expenses: dict          # fee key -> amount posted in the period (before VAT)
    vat: Decimal
    net_income: Decimal


@dataclass
class FeeRow:
    period: int
    key: str
    label: str
    formula: str
    days: int
    average_base: Optional[Decimal]
    accrued: Decimal
    vat: Decimal
    total: Decimal
    memo: bool = False
    source: str = ""


@dataclass
class NavResult:
    fund: FundInputs
    assumptions: Assumptions
    valuation_days: list
    snapshots: list
    periods: list
    fee_rows: list
    daily: list
    entries: list
    checks: list
    units: Decimal
    labels: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(c["ok"] for c in self.checks)


def per_unit(nav: Decimal, units: Decimal) -> Decimal:
    return (nav / units).quantize(NAV_PER_UNIT_PLACES, rounding=ROUND_HALF_UP)


def compute_nav(terms: Terms, fund: FundInputs = FundInputs(), assumptions: Assumptions = Assumptions()) -> NavResult:
    a = assumptions
    plan = build_plan(terms, fund, a)
    day_count = Decimal(terms.day_count)
    vdays = [d for d in valuation_dates(terms.valuation, fund.start.year, a.holidays) if fund.start <= d <= fund.end]
    if not vdays:
        raise ValueError("no valuation day falls inside the period")
    snap_days = sorted(set(vdays) | {fund.end})
    qends = quarter_ends(fund.start, fund.end)
    mends = month_ends(fund.start, fund.end)

    ledger = Ledger()
    posted = [l for l in plan if not l.memo]
    for line in posted:
        ledger.add_expense_account(line.account, line.label)
    ledger.add_expense_account("vat_on_fees", "VAT on fees (non-recoverable)")

    fee_acc = {l.key: Accrual() for l in posted}
    vat_posted = {l.key: ZERO for l in posted}
    vat_in_period = {l.key: ZERO for l in posted}
    base_sum = {l.key: ZERO for l in posted}
    unpaid = {l.key: ZERO for l in posted}
    rent_acc = Accrual()
    daily_rent = fund.property_value * fund.property_yield_pct / 100 / day_count

    snapshots, daily, fee_rows, periods = [], [], [], []
    period_index, period_start = 0, fund.start
    start_of_period = {"expense": {l.key: ZERO for l in posted}, "vat": ZERO, "rent": ZERO, "net": ZERO}
    prev_assets = prev_nav = ZERO

    for d in daterange(fund.start, fund.end):
        if d == fund.start:
            ledger.post(d, "Units issued, cash received", Line("cash", debit=fund.fund_size),
                        Line("unitholders_capital", credit=fund.fund_size))
            ledger.post(d, "Investment property purchased", Line("investment_property", debit=fund.property_value),
                        Line("cash", credit=fund.property_value))
            prev_assets = ledger.total("asset")
            prev_nav = prev_assets - ledger.total("liability")

        for line in posted:
            if line.kind == "percent":
                base = prev_assets if a.base_for(line.key) == "total_assets" else prev_nav
                amount = base * line.value / 100 / day_count
                base_sum[line.key] += base
            elif line.kind == "fixed_per_year":
                amount = line.value / day_count
            else:
                amount = line.value if d == fund.start else ZERO
            fee = fee_acc[line.key].add(amount)
            vat = ZERO
            if line.vat:
                vat_total = q2(fee_acc[line.key].posted * a.vat_rate_pct / 100)
                vat = vat_total - vat_posted[line.key]
                vat_posted[line.key] = vat_total
                vat_in_period[line.key] += vat
            if fee or vat:
                legs = [Line(line.account, debit=fee)] if fee else []
                if vat:
                    legs.append(Line("vat_on_fees", debit=vat))
                legs.append(Line("accrued_fees_payable", credit=fee + vat))
                ledger.post(d, f"{line.label}: accrued", *legs)
                unpaid[line.key] += fee + vat

        rent = rent_acc.add(daily_rent)
        if rent:
            ledger.post(d, "Rent accrued", Line("rent_receivable", debit=rent), Line("rental_income", credit=rent))

        for line in posted:
            due = (line.settle == "immediate" or (line.settle == "valuation" and d in vdays)
                   or (line.settle == "quarter_end" and d in qends)
                   or (line.settle == "year_end" and (d.month, d.day) == (12, 31)))
            if due and unpaid[line.key] > 0:
                ledger.post(d, f"{line.label}: paid", Line("accrued_fees_payable", debit=unpaid[line.key]),
                            Line("cash", credit=unpaid[line.key]))
                unpaid[line.key] = ZERO
        if d in mends and ledger.balance("rent_receivable") > 0:
            owed = ledger.balance("rent_receivable")
            ledger.post(d, "Rent collected", Line("cash", debit=owed), Line("rent_receivable", credit=owed))

        assets, liabilities = ledger.total("asset"), ledger.total("liability")
        nav = assets - liabilities
        if nav != ledger.balance("unitholders_capital") + ledger.net_income():
            raise AssertionError(f"the balance sheet does not balance on {d}")
        prev_assets, prev_nav = assets, nav
        daily.append({"date": d, "total_assets": assets, "liabilities": liabilities, "nav": nav,
                      "nav_per_unit": per_unit(nav, fund.units)})

        if d in snap_days:
            if d in vdays:
                label = "Valuation day" + (" (also period end)" if d == fund.end else "")
            else:
                label = "Period end"
            snapshots.append(Snapshot(d, label, ledger.balance("cash"), ledger.balance("rent_receivable"),
                                      ledger.balance("investment_property"), assets, liabilities,
                                      ledger.balance("unitholders_capital"), ledger.net_income(), nav,
                                      per_unit(nav, fund.units)))
            days = days_inclusive(period_start, d)
            expenses = {l.key: ledger.balance(l.account) - start_of_period["expense"][l.key] for l in posted}
            vat_now, rent_now, net_now = ledger.balance("vat_on_fees"), ledger.balance("rental_income"), ledger.net_income()
            periods.append(Period(period_index, period_start, d, days, rent_now - start_of_period["rent"], expenses,
                                  vat_now - start_of_period["vat"], net_now - start_of_period["net"]))
            for line in plan:
                if line.memo:
                    accrued = q2(line.value * days / day_count)
                    fee_rows.append(FeeRow(period_index, line.key, line.label, line.formula, days, None, accrued, ZERO,
                                           accrued, True, line.source))
                    continue
                average = (base_sum[line.key] / days).quantize(Decimal("0.01")) if line.kind == "percent" else None
                accrued, vat_part = expenses[line.key], vat_in_period[line.key]
                fee_rows.append(FeeRow(period_index, line.key, line.label, line.formula, days, average, accrued,
                                       vat_part, accrued + vat_part, False, line.source))
            if a.operating_expenses_mode == "estimate_cap" and any(l.memo for l in plan):
                inside = sum((r.accrued for r in fee_rows if r.period == period_index and r.memo), ZERO)
                rest = expenses.get("operating_expenses", ZERO) - inside
                fee_rows.append(FeeRow(period_index, "operating_expenses_balance",
                                       "Other operating expenses (balance of the estimate)",
                                       "the estimate minus the fixed items above", days, None, rest, ZERO, rest, True,
                                       "derived"))
            base_sum = {k: ZERO for k in base_sum}
            vat_in_period = {k: ZERO for k in vat_in_period}
            start_of_period = {"expense": {l.key: ledger.balance(l.account) for l in posted},
                               "vat": vat_now, "rent": rent_now, "net": net_now}
            period_index += 1
            period_start = d + timedelta(days=1)

    result = NavResult(fund, a, vdays, snapshots, periods, fee_rows, daily, ledger.entries, [], fund.units,
                       {l.key: l.label for l in plan})
    result.checks = _checks(result, ledger, posted, day_count)
    return result


def _checks(result: NavResult, ledger: Ledger, lines: list, day_count: Decimal) -> list:
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    bad = [str(s.day) for s in result.snapshots if s.total_assets - s.accrued_fees_payable != s.nav]
    add("balance sheet balances (assets - liabilities = NAV) on every snapshot day", not bad, ", ".join(bad) or "all")
    add("every ledger entry balances and the trial balance is zero", ledger.trial_balance_ok(),
        f"{len(ledger.entries)} entries")
    gap = max((abs(s.nav_per_unit * result.units - s.nav) for s in result.snapshots), default=ZERO)
    add("units x NAV per unit = NAV (to the 4th decimal)", gap <= result.units * Decimal("0.00005"),
        f"largest gap SAR {gap:,.2f}")
    cash_low = min((s.cash for s in result.snapshots), default=ZERO)
    add("cash is never negative on a snapshot day", cash_low >= 0, f"lowest SAR {cash_low:,.2f}")
    rest = [r for r in result.fee_rows if r.key == "operating_expenses_balance"]
    if rest:
        low = min(r.accrued for r in rest)
        add("the items shown inside the 0.65% estimate do not exceed it", low >= 0, f"smallest remainder SAR {low:,.2f}")
    for line in lines:
        if line.kind != "percent":
            continue
        for row in (r for r in result.fee_rows if r.key == line.key and not r.memo):
            implied = row.average_base * line.value / 100 * row.days / day_count
            tolerance = Decimal("0.05") + row.average_base * row.days / day_count * line.value / 100 * Decimal("0.000001")
            add(f"{line.key}, period {row.period + 1}: posted = average base x rate x days / {day_count}",
                abs(implied - row.accrued) <= tolerance, f"posted {row.accrued:,.2f}, implied {implied:,.2f}")
    return checks
