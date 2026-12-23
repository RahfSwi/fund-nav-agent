"""The workbook against the engine.

Fast tests read the file's structure. The slow tests recalculate every formula with a pure-Python Excel engine
(about 2.5 minutes each) and compare the results with the Python engine; run them with `pytest --run-slow`.
"""
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from src.services.nav_engine.engine import compute_nav
from src.services.nav_engine.inputs import Assumptions, FundInputs
from src.services.terms_reader.deterministic import read_terms
from src.services.terms_reader.pdf_text import read_pages
from src.services.workbook.builder import LINES, build_workbook
from src.services.workbook.recalc import calculate

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"
SHEETS = ["Summary", "Terms", "Assumptions", "Fees", "Income Statement", "Balance Sheet", "Journal", "Daily"]
TOL = Decimal("0.02")          # Excel works in binary floats: a halala may differ in rare cases


@pytest.fixture(scope="module")
def terms():
    return read_terms(read_pages(SAMPLE))


@pytest.fixture(scope="module")
def built(terms, tmp_path_factory):
    path = tmp_path_factory.mktemp("wb") / "nav.xlsx"
    result = compute_nav(terms)
    build_workbook(str(path), terms, FundInputs(), Assumptions(), result)
    return path, result


# --- structure (fast) ----------------------------------------------------------------------------------------

def test_the_sheets_are_there_in_order(built):
    wb = openpyxl.load_workbook(built[0])
    assert wb.sheetnames == SHEETS


def test_daily_has_one_row_per_day_and_the_formulas_are_live(built):
    ws = openpyxl.load_workbook(built[0])["Daily"]
    assert ws.max_row == 366                                   # header + 365 days
    assert all(isinstance(c.value, str) and c.value.startswith("=") for c in ws[2] if c.value is not None)
    assert sum(1 for row in ws.iter_rows(min_row=2) for c in row if c.data_type == "f") > 15000


def test_notes_are_text_not_formulas(built):
    """A note that starts with '=' would be written as a formula and make Excel repair the file."""
    ws = openpyxl.load_workbook(built[0])["Assumptions"]
    assert sum(1 for row in ws.iter_rows() for c in row if c.data_type == "f") == 2     # units and cash at start


def test_inputs_match_the_fund_and_the_terms(built, terms):
    ws = openpyxl.load_workbook(built[0])["Assumptions"]
    labels = {r[0].value: r[1].value for r in ws.iter_rows(min_row=4) if r[0].value}
    assert labels["Fund size (SAR)"] == 100_000_000 and labels["Investment property (SAR, at cost)"] == 90_000_000
    assert labels["Management fee (% a year)"] == 1 and labels["Operating expenses estimate (% a year)"] == 0.65
    assert labels["Custody fee (SAR a year)"] == 50000 and labels["Auditor fee (SAR a year)"] == 36000
    assert labels["Management and operating base"] == "nav" and labels["Charge VAT on fees (1/0)"] == 1
    assert labels["Include the property-management fee (1/0)"] == 1 and labels["Operating expenses"] == "estimate_cap"


def test_every_line_is_on_the_fees_sheet_for_each_period(built):
    ws = openpyxl.load_workbook(built[0])["Fees"]
    names = [r[1].value for r in ws.iter_rows(min_row=11) if r[1].value]
    for line in LINES:
        assert names.count(line["label"]) == 3


def test_switches_are_drop_downs(built):
    ws = openpyxl.load_workbook(built[0])["Assumptions"]
    assert len(ws.data_validations.dataValidation) == 5


def test_the_terms_sheet_quotes_the_pages(built):
    ws = openpyxl.load_workbook(built[0])["Terms"]
    fee_rows = [r for r in ws.iter_rows(min_row=5) if r[0].value == "Fee"]
    assert len(fee_rows) >= 12 and all(r[4].value for r in fee_rows)
    schedule_rows = [r for r in ws.iter_rows(min_row=5) if r[0].value in ("Valuation", "Redemption fee")]
    assert schedule_rows and all(r[6].value == "Deterministic parsing" for r in schedule_rows)


# --- the formulas against the engine (slow) ------------------------------------------------------------------

def _compare(path, result, cache):
    def g(sheet, cell):
        return cache[(sheet.upper(), cell)]

    def close(a, b, tol=TOL):
        return abs(Decimal(str(a)) - Decimal(str(b))) <= tol

    bad = [(k, v) for k, v in cache.items() if isinstance(v, str) and v.startswith("#")]
    assert not bad, bad[:5]
    for i, s in enumerate(result.snapshots):
        c = "BCD"[i]
        assert close(g("Balance Sheet", f"{c}6"), s.cash), (c, "cash")
        assert close(g("Balance Sheet", f"{c}7"), s.rent_receivable), (c, "receivable")
        assert close(g("Balance Sheet", f"{c}9"), s.total_assets), (c, "assets")
        assert close(g("Balance Sheet", f"{c}11"), s.accrued_fees_payable), (c, "liabilities")
        assert close(g("Balance Sheet", f"{c}14"), s.nav), (c, "nav")
        assert close(g("Balance Sheet", f"{c}16"), s.retained_earnings), (c, "retained")
        assert close(g("Balance Sheet", f"{c}18"), s.nav_per_unit, Decimal("0.00011")), (c, "nav per unit")
    ws = openpyxl.load_workbook(path)
    labels = {r[0].value: r[0].row for r in ws["Income Statement"].iter_rows(min_row=8) if r[0].value}
    for i, p in enumerate(result.periods):
        c = "BCD"[i]
        assert close(g("Income Statement", f"{c}{labels['Rental income (إيراد الإيجار)']}"), p.rental_income), (c, "rent")
        for line in LINES:
            if line["key"] in p.expenses:
                assert close(g("Income Statement", f"{c}{labels[line['label']]}"), p.expenses[line["key"]]), (c, line["key"])
        assert close(g("Income Statement", f"{c}{labels['VAT on fees (non-recoverable)']}"), p.vat), (c, "vat")
        assert close(g("Income Statement", f"{c}{labels['Net income for the period (صافي الدخل)']}"), p.net_income), (c, "net")
    totals = [r[0].row for r in ws["Fees"].iter_rows(min_row=11) if r[1].value == "Total charged in the period (the memo rows are not added)"]
    assert len(totals) == 3
    for row, p in zip(totals, result.periods):
        assert close(g("Fees", f"H{row}"), sum(p.expenses.values(), Decimal(0))), (row, "fees")
        assert close(g("Fees", f"I{row}"), p.vat), (row, "vat")
    journal = ws["Journal"]
    checks = [r[3].row for r in journal.iter_rows(min_row=4) if r[2].value == "Totals and check (debit − credit must be 0)"]
    assert len(checks) == 3 and all(g("Journal", f"D{r}") == 0 for r in checks)
    assert g("Summary", "B10") == "ALL CHECKS PASS" and g("Summary", "B11") == "yes"


@pytest.mark.slow
def test_formulas_reproduce_the_engine_on_the_default_assumptions(built):
    path, result = built
    cache = calculate(str(path))
    _compare(path, result, cache)
    terms_ws = openpyxl.load_workbook(path)["Terms"]
    verdicts = [cache[("TERMS", f"E{r[4].row}")] for r in terms_ws.iter_rows(min_row=5)
                if r[1].value in ("Management fee, as printed", "Other fees and expenses, as printed", "NAV, as printed")]
    assert verdicts == ["match", "match", "match"]            # the document's own example, recomputed inside Excel


@pytest.mark.slow
def test_formulas_follow_every_switch(terms, tmp_path):
    """All switches away from their defaults at once: the workbook and the engine must still agree."""
    assumptions = Assumptions(management_fee_base="total_assets", operating_expenses_mode="known_items_only",
                              include_property_management=True, apply_vat=False, include_spv_setup=False)
    result = compute_nav(terms, FundInputs(), assumptions)
    path = tmp_path / "nav_switched.xlsx"
    build_workbook(str(path), terms, FundInputs(), assumptions, result)
    _compare(path, result, calculate(str(path)))
