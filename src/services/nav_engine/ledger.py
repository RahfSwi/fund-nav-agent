"""A double-entry ledger. Every posting must balance, so the balance sheet cannot fail to balance."""
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")

# account -> (type, label)
ACCOUNTS = {
    "cash": ("asset", "Cash"),
    "rent_receivable": ("asset", "Rent receivable"),
    "investment_property": ("asset", "Investment property (at cost)"),
    "accrued_fees_payable": ("liability", "Accrued fees and VAT payable"),
    "unitholders_capital": ("equity", "Unitholders' capital"),
    "rental_income": ("income", "Rental income"),
}


def q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Line:
    account: str
    debit: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)


@dataclass(frozen=True)
class Entry:
    day: date
    memo: str
    lines: tuple[Line, ...]


@dataclass
class Ledger:
    accounts: dict = field(default_factory=lambda: dict(ACCOUNTS))
    entries: list[Entry] = field(default_factory=list)
    _balances: dict = field(default_factory=dict)       # account -> debit - credit

    def add_expense_account(self, account: str, label: str) -> None:
        self.accounts.setdefault(account, ("expense", label))

    def post(self, day: date, memo: str, *lines: Line) -> None:
        debit = sum((l.debit for l in lines), Decimal(0))
        credit = sum((l.credit for l in lines), Decimal(0))
        if debit != credit:
            raise ValueError(f"unbalanced entry on {day}: {memo} (debit {debit}, credit {credit})")
        for l in lines:
            if l.account not in self.accounts:
                raise KeyError(l.account)
            if l.debit < 0 or l.credit < 0:
                raise ValueError("amounts are never negative")
            self._balances[l.account] = self._balances.get(l.account, Decimal(0)) + l.debit - l.credit
        self.entries.append(Entry(day, memo, tuple(lines)))

    def balance(self, account: str) -> Decimal:
        """In the account's natural direction: assets and expenses by debit, the rest by credit."""
        raw = self._balances.get(account, Decimal(0))
        return raw if self.accounts[account][0] in ("asset", "expense") else -raw

    def total(self, kind: str) -> Decimal:
        return sum((self.balance(a) for a, (k, _) in self.accounts.items() if k == kind), Decimal(0))

    def net_income(self) -> Decimal:
        return self.total("income") - self.total("expense")

    def trial_balance_ok(self) -> bool:
        return sum(self._balances.values(), Decimal(0)) == 0


class Accrual:
    """Accrue with full precision, post in whole halalas: the posted total is always the rounded true total."""

    def __init__(self):
        self.exact = Decimal(0)
        self.posted = Decimal(0)

    def add(self, amount: Decimal) -> Decimal:
        self.exact += amount
        new_total = q2(self.exact)
        delta = new_total - self.posted
        self.posted = new_total
        return delta
