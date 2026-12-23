import io
from datetime import date
from decimal import Decimal as D
import openpyxl
import pytest
from src.services.invoices.review import review_invoice
from src.services.workbook.builder import build_workbook
from src.services.nav_engine.fees import property_terms
from src.services.nav_engine.engine import compute_nav
from src.services.nav_engine.inputs import Assumptions
from src.services.terms_reader.llm_reader import terms_from_answer, classified_key
from src.core.models import FeeTerm
from test_invoices import model, terms, sample_read


@pytest.mark.parametrize("changes", [
    {"total": D("15000")}, {"vat": None}, {"currency": None}, {"date": date(2025,1,1)},
    {"period_end": date(2025,12,31)}
])
def test_invalid_invoice_never_generates_entries(model, changes):
    rv = review_invoice(sample_read(2, model[0]).model_copy(update=changes), *model)
    assert rv.status == "incomplete" and not rv.entries and rv.expected_net is None


def test_only_generated_formulas_are_executable(model):
    t,f,a,r=model
    t=t.model_copy(deep=True)
    t.fund_name_en="=1+1"
    inv=sample_read(2, model[0]).model_copy(update={"vendor":"{=1+1}","number":"=3+4"})
    b=io.BytesIO()
    build_workbook(b,t,f,a,r,invoices=[review_invoice(inv,*model)])
    w=openpyxl.load_workbook(b)
    assert w["Terms"]["C5"].data_type=="s"
    assert all(w["Invoices"][c].data_type=="s" for c in ("B5","C5"))
    assert w["Invoices"]["K5"].data_type=="f" and "SAR" in w["Invoices"]["A5"].value


def test_approved_pair_changes_calculation(model):
    t,f,_,_=model
    t=t.model_copy(deep=True)
    t.fees=[x for x in t.fees if x.key!="property_management_fee"]
    t.fees.append(FeeTerm(key="property_management_fee",name_en="Property",name_ar="",kind="percent",value=D("5"),
                        minimum_sar=D("400000"),basis="rental_income",source="llm"))
    a=Assumptions(approved_model_fees=frozenset(["property_management_fee"]),operating_expenses_mode="known_items_only")
    assert property_terms(t,a)[:2]==(5,400000)
    r=compute_nav(t,f,a)
    assert sum(p.expenses["property_management_fee"] for p in r.periods)==400000
    assert [e.day for e in r.entries if "board" in e.memo.lower() and "paid" in e.memo.lower()] == [date(2026,12,31)]


def test_worked_example_independent_math():
    ex=dict(total_assets=1000,management_fee=10,other_fees=6.5,nav=983.5,pages=[17,18],quote="Fund")
    t=terms_from_answer({"worked_example":ex})
    assert t.worked_example.arithmetic_consistent and t.worked_example.other_fees_rate_percent==D("0.65")
    assert not terms_from_answer({"worked_example":dict(ex,nav=900)}).worked_example.arithmetic_consistent


def test_fee_categories_do_not_mix_development_and_rent():
    assert classified_key("property_management_fee", "Land development fee", "unknown", "percent") == "other"
    assert classified_key("other", "Other fund expenses cap", "net_asset_value", "percent") == "operating_expenses"


def test_approved_memo_does_not_add_a_second_charge(model):
    t,f,a,r=model
    t=t.model_copy(deep=True)
    t.fee("audit_fee").source="llm"
    checked=compute_nav(t,f,Assumptions(approved_model_fees=frozenset(["audit_fee"])))
    assert any(row.key=="audit_fee" and row.memo for row in checked.fee_rows)
    assert checked.snapshots[-1].nav == r.snapshots[-1].nav


@pytest.mark.parametrize("with_invoices", [False, True])
def test_every_intro_spans_columns_on_each_export(model, with_invoices):
    t,f,a,r = model
    b = io.BytesIO()
    reviews = [review_invoice(sample_read(2, model[0]), *model)] if with_invoices else []
    build_workbook(b,t,f,a,r,invoices=reviews)
    w = openpyxl.load_workbook(b)
    assert ("Invoices" in w.sheetnames) == with_invoices
    for ws in w:
        if ws.title == "Daily":
            assert ws["A1"].value == "Date" and ws.max_row == 366
            continue
        for row in (1, 2):
            assert any(m.min_col == 1 and m.max_col >= 4 and m.min_row == m.max_row == row
                       for m in ws.merged_cells.ranges), ws.title
            assert 20 <= ws.row_dimensions[row].height <= 40
    assert w["Summary"]["A2"].data_type == "f"


def test_net_default_and_gross_alternative(model):
    t,f,a,r = model
    assert a.management_fee_base == "nav"
    assert r.snapshots[-1].nav_per_unit == D("10.4312")
    gross = compute_nav(t, f, Assumptions(management_fee_base="total_assets"))
    assert gross.snapshots[-1].nav_per_unit == D("10.4303")
    for key in ("management_fee", "operating_expenses"):
        assert sum(p.expenses[key] for p in r.periods) < sum(p.expenses[key] for p in gross.periods)
