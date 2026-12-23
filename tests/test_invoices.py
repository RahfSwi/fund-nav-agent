import json
from samples.invoices.make_samples import INVOICES
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from src.api import service
from src.api.app import create_app
from src.core.settings import Settings
from src.services.invoices.classify import classify
from src.services.invoices.extract import extract_rules, invoice_from_answer, parse_date, pdf_text, read_invoice
from src.services.invoices.models import Invoice
from src.services.invoices.review import review_invoice
from src.services.nav_engine.engine import compute_nav
from src.services.nav_engine.inputs import Assumptions, FundInputs
from src.services.terms_reader.deterministic import read_terms
from src.services.terms_reader.pdf_text import read_pages
from src.services.workbook.builder import build_workbook

D = Decimal
ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples" / "invoices"
TERMS_PDF = ROOT / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"


def sample(n: int) -> bytes:
    return next(SAMPLES.glob(f"invoice_{n}_*.pdf")).read_bytes()


def model_answer(pdf, settings, terms):
    keys = ["audit_fee", "custody_fee", "tadawul_fee", "regulatory_fee", None]
    for n, (spec, key) in enumerate(zip(INVOICES, keys), 1):
        if pdf == sample(n):
            period = spec["period"].split(" to ") if spec["period"] else (None, None)
            row = next((i for i, fee in enumerate(terms.fees) if fee.key == key), None)
            return dict(vendor=spec["vendor"], number=spec["number"], date=spec["date"],
                        period_start=period[0], period_end=period[1], currency="SAR",
                        description=spec["desc"], matched_row=row, match_reason=spec["desc"],
                        **{k: spec[k].replace(",", "") for k in ("net", "vat", "total")})
    raise AssertionError("Unknown test invoice")


def sample_read(n, terms):
    return read_invoice(sample(n), terms, Settings(openai_api_key="test", openai_model="test"), ask=model_answer)


def upload(client, pdf, terms_json):
    return client.post("/api/v1/invoices", files={"file": ("invoice.pdf", pdf, "application/pdf")},
                       data={"terms": json.dumps(terms_json)})


@pytest.fixture(scope="module")
def terms():
    return read_terms(read_pages(TERMS_PDF))


@pytest.fixture(scope="module")
def model(terms):
    fund, a = FundInputs(), Assumptions()
    return terms, fund, a, compute_nav(terms, fund, a)


def reviews(model, assumptions=None):
    terms, fund, a, result = model
    if assumptions is not None:
        a, result = assumptions, compute_nav(terms, fund, assumptions)
    return [review_invoice(sample_read(n, terms), terms, fund, a, result) for n in range(1, 6)]


# --- reading ---------------------------------------------------------------------------------------------

def test_the_audit_invoice_is_read_field_by_field(terms):
    inv = sample_read(1, terms)
    assert (inv.vendor, inv.number, inv.date) == ("Al-Noor Audit & Assurance (sample)", "AN-2026-0147", date(2026, 7, 5))
    assert (inv.period_start, inv.period_end) == (date(2026, 1, 1), date(2026, 6, 30))
    assert (inv.net, inv.vat, inv.total, inv.currency) == (D("18000.00"), D("2700.00"), D("20700.00"), "SAR")
    assert inv.warnings == [] and inv.source == "llm"


def test_an_invoice_without_a_service_period_is_read_without_one(terms):
    inv = sample_read(5, terms)
    assert inv.period_start is None and inv.period_end is None and inv.net == D("12000.00")


@pytest.mark.parametrize("text, expected", [
    ("05 Jul 2026", date(2026, 7, 5)), ("5 July 2026", date(2026, 7, 5)), ("2026-07-05", date(2026, 7, 5)),
    ("05/07/2026", date(2026, 7, 5)), ("31/02/2026", None), ("not a date", None),
])
def test_dates_are_read_day_first(text, expected):
    assert parse_date(text) == expected


def test_a_total_that_does_not_add_up_is_flagged():
    inv = extract_rules("Invoice no: X1\nInvoice date: 2026-07-05\nNet amount (SAR): 100.00\nVAT 15% (SAR): 15.00\nTotal (SAR): 120.00")
    assert any("is not the total" in w for w in inv.warnings)


def test_a_missing_amount_is_a_warning_not_a_guess():
    inv = extract_rules("Invoice no: X1\nInvoice date: 2026-07-05\nSome words")
    assert inv.net is None and any("net amount" in w for w in inv.warnings)


def test_the_model_path_builds_an_invoice_from_its_answer(terms):
    answer = {"vendor": "فاتورة", "number": "A1", "date": "2026-07-05", "period_start": "2026-01-01", "period_end": "2026-06-30",
              "currency": "SAR", "net": 100, "vat": 15, "total": 115, "description": "Audit fee"}
    inv = read_invoice(b"%PDF-", terms, settings=Settings(openai_api_key="x", openai_model="m"), ask=lambda pdf, s, supplied_terms: answer)
    assert inv.source == "llm" and inv.net == D("100") and inv.period_end == date(2026, 6, 30)
    assert invoice_from_answer({**answer, "total": 120}).warnings


# --- classifying -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("n, key", [(1, "audit_fee"), (2, "custody_fee"), (3, "tadawul_fee"), (4, "regulatory_fee"), (5, None)])
def test_each_sample_goes_to_its_fee(n, key, model):
    terms = model[0]
    assert review_invoice(sample_read(n, terms), *model).fee_key == key


def test_the_property_management_fee_is_not_taken_for_the_management_fee():
    assert classify(Invoice(vendor="x", description="Property management fee, Q1"))[0] == "property_management_fee"
    assert classify(Invoice(vendor="x", description="Management fee, Q1"))[0] == "management_fee"


def test_arabic_descriptions_are_matched_on_the_skeleton():
    assert classify(Invoice(vendor="x", description="أتعاب مراجعة الحسابات"))[0] == "audit_fee"
    assert classify(Invoice(vendor="x", description="رسوم حفظ أصول الصندوق"))[0] == "custody_fee"


def test_a_match_on_the_vendor_only_is_medium_confidence():
    assert classify(Invoice(vendor="Custody Services Ltd", description="Quarterly charge"))[1] == "medium"


# --- reviewing -------------------------------------------------------------------------------------------

def test_the_custody_invoice_matches_the_terms_to_the_halala(model):
    r = reviews(model)[1]
    assert (r.expected_net, r.expected_vat, r.variance_net, r.variance_vat, r.status) == (D("12328.77"), D("1849.32"), D(0), D(0), "matches")


def test_a_flat_half_year_bill_differs_from_the_day_count(model):
    r = reviews(model)[0]
    assert (r.expected_net, r.variance_net, r.status) == (D("17852.05"), D("147.95"), "differs")      # 36,000 x 181 / 365
    assert any("flat half-year" in n for n in r.notes)


def test_foreign_currency_invoice_is_read_but_not_compared_to_sar(model):
    terms, fund, assumptions, result = model
    invoice = sample_read(1, terms).model_copy(update={"currency": "GBP"})
    review = review_invoice(invoice, terms, fund, assumptions, result)
    assert review.fee_key == "audit_fee"
    assert review.status == "incomplete" and review.expected_net is None
    assert not review.entries


def test_a_wrong_vat_rate_is_flagged(model):
    r = reviews(model)[2]
    assert r.status == "differs" and any("12.00%" in n for n in r.notes)
    assert r.variance_vat == D("300.00") - D("371.92")


def test_a_fee_the_terms_do_not_add_vat_to_is_checked_for_vat(model):
    r = reviews(model)[3]
    assert r.status == "differs" and not any("VAT" in n for n in r.notes) and r.expected_vat == 0
    assert review_invoice(Invoice(matched_row=r.invoice.matched_row, vendor="Market Regulator", description="Regulatory supervision fee", currency="SAR", number="x", date=date(2026, 7, 2),
                                  period_start=date(2026, 1, 1), period_end=date(2026, 6, 30), net=D("3719.18"), vat=D("100.00"), total=D("3819.18")),
                          *model[:3], model[3]).notes[-1].startswith("The invoice charges VAT")


def test_an_invoice_that_matches_no_fee_waits_for_a_person(model):
    r = reviews(model)[4]
    assert r.status == "unmatched" and r.entries == [] and "review" in r.treatment.lower() and r.fee_key is None


def test_every_proposed_entry_balances(model):
    for assumptions in (None, Assumptions(operating_expenses_mode="known_items_only"), Assumptions(apply_vat=False)):
        for r in reviews(model, assumptions):
            for entry in r.entries:
                assert sum(l.debit for l in entry.lines) == sum(l.credit for l in entry.lines), (r.invoice.number, entry.title)
                assert all(l.debit >= 0 and l.credit >= 0 for l in entry.lines)


def test_inside_the_estimate_the_nav_does_not_move_and_itemised_it_does(model):
    default = reviews(model)
    assert all(r.nav_effect_per_unit == 0 for r in default)
    itemised = reviews(model, Assumptions(operating_expenses_mode="known_items_only"))
    audit = itemised[0]
    assert audit.nav_effect_per_unit == -(audit.variance_net + audit.variance_vat) / model[1].units
    assert audit.nav_effect_per_unit < 0 and "true-up" in audit.treatment


def test_no_service_period_means_no_comparison(model):
    inv = sample_read(1, model[0]).model_copy(update={"period_start": None, "period_end": None})
    r = review_invoice(inv, *model[:3], model[3])
    assert r.status == "incomplete" and any("service period" in n for n in r.notes)


def test_an_invoice_without_amounts_is_incomplete(model):
    assert review_invoice(Invoice(vendor="x"), *model[:3], model[3]).status == "incomplete"


# --- the API ---------------------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    def offline_reader(pdf, terms, settings):
        return read_invoice(pdf, terms, settings, ask=model_answer)
    monkeypatch.setattr(service, "read_invoice", offline_reader)
    return TestClient(create_app())


@pytest.fixture(scope="module")
def terms_json(terms):
    return terms.model_dump(mode="json")


def test_the_sample_invoices_are_listed_and_served_by_exact_name_only(client):
    names = client.get("/api/v1/sample-invoices").json()["invoices"]
    assert len(names) == 5 and all(n.startswith("invoice_") for n in names)
    assert client.get(f"/api/v1/sample-invoices/{names[0]}").content.startswith(b"%PDF-")
    for bad in ("..%2F..%2Fapp.py", "invoice_1_audit.pdf.bak", "app.py", "..%5Capp.py"):
        assert client.get(f"/api/v1/sample-invoices/{bad}").status_code == 404


def test_an_invoice_is_read_through_the_api(client, terms_json):
    r = upload(client, sample(2), terms_json)
    inv = r.json()["invoice"]
    assert r.status_code == 200 and inv["number"] == "NC-Q1-2026-009" and inv["net"] == "12328.77" and inv["period_end"] == "2026-03-31"


def test_a_bad_invoice_upload_is_refused(client, monkeypatch, terms_json):
    assert upload(client, b"nope", terms_json).status_code == 400
    monkeypatch.setattr(service, "MAX_INVOICE_BYTES", 100)
    assert upload(client, sample(1), terms_json).status_code == 413
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(service, "MAX_INVOICE_BYTES", 10 * 1024 * 1024)
    assert "OPENAI_API_KEY" in upload(client, sample(1), terms_json).json()["detail"]


def _request(client, terms_json, **extra):
    invoices = [upload(client, sample(n), terms_json).json()["invoice"] for n in range(1, 6)]
    return {"terms": terms_json, "invoices": invoices, **extra}


def test_the_review_endpoint_checks_and_proposes(client, terms_json):
    r = client.post("/api/v1/invoices/review", json=_request(client, terms_json))
    assert r.status_code == 200
    out = r.json()["reviews"]
    assert [x["status"] for x in out] == ["differs", "matches", "differs", "differs", "unmatched"]
    assert out[1]["entries"][0]["lines"][0]["account"] == "Accrued fees and VAT payable"


def test_the_workbook_gets_an_invoices_sheet_only_when_there_are_invoices(client, terms_json):
    plain = client.post("/api/v1/workbook", json={"terms": terms_json})
    assert "Invoices" not in openpyxl.load_workbook(io.BytesIO(plain.content)).sheetnames
    with_inv = client.post("/api/v1/workbook", json=_request(client, terms_json))
    wb = openpyxl.load_workbook(io.BytesIO(with_inv.content))
    assert wb.sheetnames == ["Summary", "Terms", "Assumptions", "Fees", "Income Statement", "Balance Sheet", "Journal", "Invoices", "Daily"]
    ws = wb["Invoices"]
    assert ws["C5"].value == "AN-2026-0147" and ws["G5"].value == 18000.0
    assert str(ws["M5"].value).startswith("=ROUND(Assumptions!") and str(ws["O5"].value) == "=G5-M5"      # live: moves with the inputs
    assert ws["K9"].value == "unmatched"


def test_invoice_requests_write_nothing_to_disk(client, terms_json, tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    upload(client, sample(1), terms_json)
    client.post("/api/v1/workbook", json=_request(client, terms_json))
    assert list(tmp_path.iterdir()) == []


# --- the workbook's formulas against the review (slow) ---------------------------------------------------

@pytest.mark.slow
def test_the_invoices_sheet_formulas_follow_the_review(model, tmp_path):
    from src.services.workbook.recalc import calculate

    terms, fund, a, result = model
    reviews_ = reviews(model)
    path = tmp_path / "with_invoices.xlsx"
    build_workbook(str(path), terms, fund, a, result, invoices=reviews_)
    cache = calculate(str(path))
    for i, r in enumerate(reviews_):
        row = 5 + i
        if r.expected_net is None:
            assert cache.get(("INVOICES", f"K{row}")) == r.status                  # a plain word, not a formula
            assert cache.get(("INVOICES", f"M{row}")) in (None, "")                 # nothing computed for it
            continue
        assert abs(Decimal(str(cache[("INVOICES", f"M{row}")])) - r.expected_net) <= D("0.02"), row
        assert abs(Decimal(str(cache[("INVOICES", f"O{row}")])) - r.variance_net) <= D("0.02"), row
        assert cache[("INVOICES", f"K{row}")] == ("matches" if r.status == "matches" else "differs"), row
        assert abs(Decimal(str(cache[("INVOICES", f"R{row}")])) - r.nav_effect_per_unit) <= D("0.0000001"), row
    checks = [v for (sheet, cell), v in cache.items() if sheet == "INVOICES" and cell.startswith("O") and int(cell[1:]) > 11 and isinstance(v, (int, float))]
    assert len(checks) == 4 and all(abs(v) < 0.01 for v in checks)            # debit minus credit of each suggested entry (four matched invoices)
