from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.core.models import Evidence, FeeTerm, Terms, ValuationTerms
from src.services.nav_engine.engine import compute_nav
from src.services.nav_engine.fees import MissingTerms, static_year
from src.services.nav_engine.inputs import Assumptions, FundInputs
from src.services.nav_engine.ledger import Accrual, Entry, Ledger, Line
from src.services.terms_reader.deterministic import read_terms
from src.services.terms_reader.pdf_text import read_pages

D = Decimal
SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"


def term(key, value, kind="percent", vat=True, source="deterministic"):
    return FeeTerm(key=key, name_en=key, name_ar="", kind=kind, value=D(value), vat_applies=vat or None,
                   source=source, evidence=[Evidence(page=9, quote="q")])


def make_terms(**overrides):
    fees = {
        "management_fee": term("management_fee", 1),
        "operating_expenses": term("operating_expenses", "0.65"),
        "custody_fee": term("custody_fee", 50000, "fixed_amount"),
        "audit_fee": term("audit_fee", 36000, "fixed_amount"),
        "board_remuneration": term("board_remuneration", 80000, "fixed_amount", vat=False),
        "regulatory_fee": term("regulatory_fee", 7500, "fixed_amount", vat=False),
        "tadawul_fee": term("tadawul_fee", 5000, "fixed_amount"),
        "spv_setup_fee": term("spv_setup_fee", 50000, "fixed_amount", vat=False),
    }
    fees.update(overrides)
    return Terms(day_count=365, fees=[f for f in fees.values() if f is not None],
                 valuation=ValuationTerms(frequency="semi_annual", months=[6, 12], weekday="wednesday", occurrence="last",
                                          if_not_business_day="previous_wednesday_that_is_a_business_day"))


def expense_of(result, key):
    return sum((p.expenses[key] for p in result.periods), D(0))


@pytest.fixture(scope="module")
def real_terms():
    return read_terms(read_pages(SAMPLE))


# --- the document's own example ------------------------------------------------------------------------------

def test_the_documents_own_example_is_reproduced(real_terms):
    """pp. 17-18: assets 328,120,000, management 1%, other 0.65%, NAV 322,706,020 (no VAT in their example)."""
    w = real_terms.worked_example
    management, other, nav = static_year(w.total_assets, real_terms.fee("management_fee").value,
                                         real_terms.fee("operating_expenses").value)
    assert (management, other, nav) == (D("3281200.00"), D("2132780.00"), D("322706020.00"))
    assert (management, other, nav) == (w.management_fee, w.other_fees, w.nav)


# --- hand-checkable numbers ----------------------------------------------------------------------------------

def test_periods_and_valuation_days_of_2026():
    r = compute_nav(make_terms())
    assert r.valuation_days == [date(2026, 6, 24), date(2026, 12, 30)]
    assert [p.days for p in r.periods] == [175, 189, 1] and sum(p.days for p in r.periods) == 365
    assert r.units == D(10_000_000)


def test_rent_is_7_percent_of_90_million_by_the_day():
    r = compute_nav(make_terms())
    assert r.periods[0].rental_income == D("3020547.95")          # 6,300,000 x 175 / 365
    assert sum(p.rental_income for p in r.periods) == D("6300000.00")


def test_fixed_fees_come_to_exactly_their_annual_amount():
    r = compute_nav(make_terms(), assumptions=Assumptions(operating_expenses_mode="known_items_only", apply_vat=False))
    assert expense_of(r, "custody_fee") == D("50000.00")
    assert expense_of(r, "audit_fee") == D("36000.00")
    assert expense_of(r, "board_remuneration") == D("80000.00")
    assert expense_of(r, "spv_setup_fee") == D("50000.00")
    assert all(p.vat == 0 for p in r.periods)


def test_vat_is_15_percent_of_the_fee_it_sits_on():
    r = compute_nav(make_terms(), assumptions=Assumptions(operating_expenses_mode="known_items_only"))
    rows = [x for x in r.fee_rows if x.key == "custody_fee" and not x.memo]
    assert sum(x.accrued for x in rows) == D("50000.00") and sum(x.vat for x in rows) == D("7500.00")
    assert sum(p.vat for p in r.periods) == sum(x.vat for x in r.fee_rows if not x.memo)


def test_the_net_income_of_each_period_is_rent_less_fees_less_vat():
    r = compute_nav(make_terms())
    for p in r.periods:
        assert p.net_income == p.rental_income - sum(p.expenses.values()) - p.vat


def test_nav_is_capital_plus_everything_earned_since():
    r = compute_nav(make_terms())
    assert r.snapshots[-1].nav == r.fund.fund_size + sum(p.net_income for p in r.periods)
    for s in r.snapshots:
        assert s.nav_per_unit == (s.nav / r.units).quantize(D("0.0001"))


def test_fees_are_settled_on_valuation_days_and_custody_each_quarter():
    estimate = compute_nav(make_terms())
    assert [s.accrued_fees_payable for s in estimate.snapshots[:2]] == [0, 0]       # both valuation days: all paid
    assert estimate.snapshots[2].accrued_fees_payable > 0                            # 31 December: one day owed
    known = compute_nav(make_terms(), assumptions=Assumptions(operating_expenses_mode="known_items_only", apply_vat=False))
    # The first 175 days of board remuneration remain payable through year end.
    assert known.periods[0].expenses["board_remuneration"] == D("38356.16")
    custody_owed_on_24_june = known.snapshots[0].accrued_fees_payable - known.periods[0].expenses["board_remuneration"]
    assert abs(custody_owed_on_24_june - D("50000") * 85 / 365) <= D("0.01")         # since the 31 March payment


def test_the_ledger_and_the_checks_hold():
    r = compute_nav(make_terms())
    assert r.ok, [c for c in r.checks if not c["ok"]]
    assert all(sum(l.debit for l in e.lines) == sum(l.credit for l in e.lines) for e in r.entries)


def test_everything_is_decimal_never_float():
    r = compute_nav(make_terms())
    for s in r.snapshots:
        assert all(isinstance(v, D) for v in (s.cash, s.total_assets, s.nav, s.nav_per_unit))
    assert all(isinstance(x.accrued, D) for x in r.fee_rows)


# --- the switches --------------------------------------------------------------------------------------------

def test_a_management_fee_on_nav_is_not_larger_than_on_total_assets():
    on_assets = compute_nav(make_terms(), assumptions=Assumptions(management_fee_base="total_assets"))
    on_nav = compute_nav(make_terms(), assumptions=Assumptions(management_fee_base="nav"))
    assert expense_of(on_nav, "management_fee") <= expense_of(on_assets, "management_fee")


def test_the_property_management_fee_is_inside_the_estimate_by_default():
    """p. 17: 7% of net rent or SAR 300,000, whichever is higher. The fixed items plus this fee fit in the 0.65%."""
    on = compute_nav(make_terms(), assumptions=Assumptions(apply_vat=False))
    off = compute_nav(make_terms(), assumptions=Assumptions(apply_vat=False, include_property_management=False))
    assert "property_management_fee" not in on.periods[0].expenses              # not charged on top of the estimate
    shown = sum((r.accrued for r in on.fee_rows if r.key == "property_management_fee"), D(0))
    assert shown == D("441000.00")                                                 # 7% x 6,300,000 beats 300,000
    assert on.snapshots[-1].nav == off.snapshots[-1].nav                           # so NAV does not move
    assert on.ok, [c for c in on.checks if not c["ok"]]


def test_the_property_management_fee_is_charged_on_top_when_only_the_known_items_are():
    kw = dict(operating_expenses_mode="known_items_only", apply_vat=False)
    on = compute_nav(make_terms(), assumptions=Assumptions(**kw))
    off = compute_nav(make_terms(), assumptions=Assumptions(include_property_management=False, **kw))
    assert expense_of(on, "property_management_fee") == D("441000.00")
    # the fee lowers cash, which lowers the other fees a little (taken on total assets), so NAV falls by a bit less
    assert D("430000") < off.snapshots[-1].nav - on.snapshots[-1].nav < D("441000")


def test_the_items_shown_inside_the_estimate_must_fit_in_it():
    r = compute_nav(make_terms(), assumptions=Assumptions(property_management_min=D("5000000"), apply_vat=False))
    assert not r.ok
    assert any("do not exceed" in c["name"] and not c["ok"] for c in r.checks)


def test_without_vat_nothing_is_charged_as_vat():
    r = compute_nav(make_terms(), assumptions=Assumptions(apply_vat=False))
    assert all(p.vat == 0 for p in r.periods)


def test_without_the_spv_cost_it_is_not_charged():
    r = compute_nav(make_terms(), assumptions=Assumptions(include_spv_setup=False))
    assert "spv_setup_fee" not in r.periods[0].expenses


# --- refusing instead of guessing ----------------------------------------------------------------------------

def test_a_missing_term_stops_the_calculation_and_says_which():
    with pytest.raises(MissingTerms) as e:
        compute_nav(make_terms(management_fee=None))
    assert any(p.startswith("management_fee") for p in e.value.problems)


def test_a_fee_only_the_model_read_is_not_used_until_a_person_approves_it():
    terms = make_terms(management_fee=term("management_fee", 1, source="llm"))
    with pytest.raises(MissingTerms, match="approve"):
        compute_nav(terms)
    assert compute_nav(terms, assumptions=Assumptions(approved_model_fees=frozenset({"management_fee"}))).ok


def test_no_day_count_or_no_valuation_is_an_error():
    terms = make_terms()
    terms.day_count = None
    with pytest.raises(MissingTerms):
        compute_nav(terms)


def test_fund_inputs_must_add_up():
    with pytest.raises(ValueError):
        FundInputs(cash=D("5000000"))


# --- the ledger itself ---------------------------------------------------------------------------------------

def test_an_unbalanced_entry_is_refused():
    with pytest.raises(ValueError, match="unbalanced"):
        Ledger().post(date(2026, 1, 1), "x", Line("cash", debit=D(10)), Line("unitholders_capital", credit=D(9)))


def test_accrual_posts_the_rounded_true_total():
    acc = Accrual()
    posted = sum((acc.add(D("100000") / D(365)) for _ in range(365)), D(0))
    assert posted == D("100000.00")


# --- on the real document ------------------------------------------------------------------------------------

def test_the_case_study_fund_on_the_real_terms(real_terms):
    """A regression anchor for the proposed assumptions; if an assumption changes on purpose, update these numbers."""
    r = compute_nav(real_terms)
    assert r.ok
    assert r.valuation_days == [date(2026, 6, 24), date(2026, 12, 30)]
    assert r.periods[0].rental_income == D("3020547.95")
    assert r.snapshots[1].nav_per_unit == D("10.4300")
    assert r.snapshots[-1].nav_per_unit == D("10.4312")
    assert compute_nav(real_terms, assumptions=Assumptions(management_fee_base="total_assets")).snapshots[1].nav_per_unit == D("10.4291")
