import io
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from src.api import service
from src.api.app import create_app
from src.api.routes import router

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"
XLSX_MAGIC = b"PK"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


@pytest.fixture(scope="module")
def read(client):
    """What the page gets after the upload: the terms the agent read."""
    r = client.post("/api/v1/terms", content=SAMPLE.read_bytes(), headers={"Content-Type": "application/pdf"})
    assert r.status_code == 200, r.text
    return r.json()


# --- the page and the small routes ---------------------------------------------------------------------------

def test_the_page_is_served_with_a_strict_content_security_policy(client):
    r = client.get("/")
    assert r.status_code == 200 and "Terms and Conditions" in r.text
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "connect-src 'self'" in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_the_page_loads_nothing_from_other_sites(client):
    for path in ("/", "/static/app.js", "/static/styles.css"):
        text = client.get(path).text
        assert "http://" not in text and "https://" not in text, path


def test_the_script_never_writes_document_text_as_html(client):
    js = client.get("/static/app.js").text
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "document.write" not in js


def test_health_defaults_and_sample(client):
    health = client.get("/api/v1/health").json()
    assert health["status"] == "ok" and set(health) == {"status", "model_available"}      # never the key
    defaults = client.get("/api/v1/defaults").json()
    assert defaults["fund"]["fund_size"] == "100000000" and defaults["assumptions"]["apply_vat"] is True
    assert client.get("/api/v1/sample").content.startswith(b"%PDF-")


# --- reading the document ------------------------------------------------------------------------------------

def test_a_pdf_is_read_by_the_rules(read):
    terms = read["terms"]
    assert read["model_usage"] is None
    fees = {f["key"]: f for f in terms["fees"]}
    assert fees["management_fee"]["value"] == "1" and fees["custody_fee"]["value"] == "50000"
    assert all(f["evidence"] for f in terms["fees"])
    assert terms["valuation"]["months"] == [6, 12]


def test_something_that_is_not_a_pdf_is_refused(client):
    r = client.post("/api/v1/terms", content=b"hello", headers={"Content-Type": "application/pdf"})
    assert r.status_code == 400 and "not a PDF" in r.json()["detail"]


def test_a_damaged_pdf_is_refused_with_a_clear_message(client):
    r = client.post("/api/v1/terms", content=b"%PDF-1.7\nnot really", headers={"Content-Type": "application/pdf"})
    assert r.status_code == 400 and "could not be read" in r.json()["detail"]


def test_an_oversized_upload_is_refused(client, monkeypatch):
    monkeypatch.setattr(service, "MAX_PDF_BYTES", 1000)
    r = client.post("/api/v1/terms", content=SAMPLE.read_bytes(), headers={"Content-Type": "application/pdf"})
    assert r.status_code == 413


def test_the_model_is_not_called_unless_asked_and_needs_a_key(client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r = client.post("/api/v1/terms?use_model=true", content=SAMPLE.read_bytes(), headers={"Content-Type": "application/pdf"})
    assert r.status_code == 400 and "OPENAI_API_KEY" in r.json()["detail"]


def test_with_the_model_the_two_readings_are_compared(monkeypatch):
    from src.core.settings import Settings

    def fake(pdf, settings):
        return ({"fund_name_en": None, "currency": None, "initial_unit_price": None, "day_count": None,
                 "valuation": {"frequency": "unknown", "months": [], "weekday": None, "occurrence": None, "page": None, "quote": None},
                 "fees": [{"key": "management_fee", "name_en": "m", "kind": "percent", "value": 1, "value_max": None, "period": "per_year",
                           "paid_frequency": "semi_annual", "basis": "net_asset_value", "vat_applies": True, "page": 9, "quote": "q", "notes": ""}],
                 "redemption_tiers": [], "unclear": []}, {"model": "fake", "input_tokens": 1, "output_tokens": 1})
    terms, usage = service.read_terms(SAMPLE.read_bytes(), True, Settings(openai_api_key="x", openai_model="fake"), ask=fake)
    assert usage["model"] == "fake" and terms.agreement["management_fee"] == "agree"


# --- computing and the workbook ------------------------------------------------------------------------------

def test_model_only_reading_and_separate_comparison(client, read, monkeypatch):
    from src.core.models import Terms

    rules = read["terms"]
    fee = next(f for f in rules["fees"] if f["key"] == "management_fee")
    model = Terms(fees=[dict(fee, value="2", source="llm")])
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(service.llm_reader, "read_terms_llm", lambda *args: (model, {"model": "fake"}))

    def unexpected_rules(*args, **kwargs):
        pytest.fail("The model-only route must not call the rules reader")

    monkeypatch.setattr(service, "read_document", unexpected_rules)
    response = client.post("/api/v1/terms?model_only=true", content=SAMPLE.read_bytes())
    assert response.status_code == 200
    data = response.json()
    assert data["model_usage"]["model"] == "fake"
    assert data["terms"]["fees"][0]["value"] == "2"

    comparison = client.post("/api/v1/terms/compare", json={"model": data["terms"], "rules": rules})
    assert comparison.status_code == 200
    assert comparison.json()["agreement"]["management_fee"] == "conflict"
    assert "terms" not in comparison.json()


def test_the_nav_is_computed_from_the_terms(client, read):
    r = client.post("/api/v1/nav", json={"terms": read["terms"]})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and [s["day"] for s in data["snapshots"]] == ["2026-06-24", "2026-12-30", "2026-12-31"]
    assert data["snapshots"][1]["nav_per_unit"] == "10.4300"
    assert data["year"]["rental_income"] == "6300000.00" and "daily" not in data and "entries" not in data


def test_the_assumptions_reach_the_engine(client, read):
    base = client.post("/api/v1/nav", json={"terms": read["terms"]}).json()
    no_vat = client.post("/api/v1/nav", json={"terms": read["terms"], "assumptions": {"apply_vat": False}}).json()
    assert Decimal(no_vat["snapshots"][1]["nav_per_unit"]) > Decimal(base["snapshots"][1]["nav_per_unit"])
    assert no_vat["year"]["vat"] == "0.00" or Decimal(no_vat["year"]["vat"]) == 0


def test_a_missing_term_is_reported_not_guessed(client, read):
    terms = dict(read["terms"], fees=[f for f in read["terms"]["fees"] if f["key"] != "management_fee"])
    r = client.post("/api/v1/nav", json={"terms": terms})
    assert r.status_code == 422
    assert any(p.startswith("management_fee") for p in r.json()["problems"])


def test_a_fund_that_does_not_add_up_is_refused(client, read):
    r = client.post("/api/v1/nav", json={"terms": read["terms"], "fund": {"cash": "5000000"}})
    assert r.status_code == 422 and "must equal the fund size" in r.json()["detail"]


def test_a_period_across_two_years_is_refused(client, read):
    r = client.post("/api/v1/nav", json={"terms": read["terms"], "fund": {"end": "2027-03-31"}})
    assert r.status_code == 422 and "one calendar year" in r.json()["detail"]


def test_the_workbook_downloads_and_opens(client, read):
    r = client.post("/api/v1/workbook", json={"terms": read["terms"]})
    assert r.status_code == 200 and r.content[:2] == XLSX_MAGIC
    assert "spreadsheetml" in r.headers["content-type"] and "attachment" in r.headers["content-disposition"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Summary", "Terms", "Assumptions", "Fees", "Income Statement", "Balance Sheet", "Journal", "Daily"]
    for sheet in ("Terms", "Assumptions", "Fees", "Income Statement", "Balance Sheet", "Journal"):
        assert any(area.min_row == area.max_row == 2 and area.max_col >= 4 for area in wb[sheet].merged_cells.ranges)
    assert wb["Daily"]["F2"].data_type == "f"
    values = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)
    assert values["Daily"]["F2"].value > 0
    assert values["Summary"]["D7"].value == 10.4312


def test_the_workbook_follows_the_request(client, read):
    r = client.post("/api/v1/workbook", json={"terms": read["terms"], "assumptions": {"apply_vat": False, "management_fee_base": "total_assets"}})
    ws = openpyxl.load_workbook(io.BytesIO(r.content))["Assumptions"]
    values = {row[0].value: row[1].value for row in ws.iter_rows(min_row=4) if row[0].value}
    assert values["Charge VAT on fees (1/0)"] == 0 and values["Management and operating base"] == "total_assets"


def test_nothing_is_written_to_disk_by_a_request(client, read, tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    client.post("/api/v1/workbook", json={"terms": read["terms"]})
    client.post("/api/v1/terms", content=SAMPLE.read_bytes(), headers={"Content-Type": "application/pdf"})
    assert list(tmp_path.iterdir()) == []


def test_routes_are_all_under_the_api_prefix_or_the_page():
    paths = {r.path for r in router.routes}
    assert paths <= {"/", "/api/v1/health", "/api/v1/defaults", "/api/v1/sample", "/api/v1/terms", "/api/v1/nav", "/api/v1/workbook",
                     "/api/v1/sample-invoices", "/api/v1/sample-invoices/{name}", "/api/v1/invoices", "/api/v1/invoices/review",
                     "/api/v1/terms/compare", "/api/v1/source-image", "/api/v1/operational-summary"}


def test_source_image_uses_uploaded_pdf(client):
    import pymupdf

    def render(pdf, page, **kwargs):
        return client.post("/api/v1/source-image", files={"file": ("terms.pdf", pdf)},
                           data={"page": page, **kwargs})

    sample = SAMPLE.read_bytes()
    assert render(sample, 9, key="operating_expenses", full="false").status_code == 204
    assert render(sample, 9, full="true").status_code == 200
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 80), "Distinct phrase for the source locator.")
        page.insert_text((72, 120), "Repeated sentence for testing.")
        page.insert_text((72, 140), "Repeated sentence for testing.")
        pdf = document.tobytes()
    assert render(pdf, 1, quote="Repeated sentence for testing").status_code == 204
    response = render(pdf, 1, quote="Distinct phrase for the source locator")
    assert response.status_code == 200 and response.content.startswith(b"\xff\xd8")



def test_the_page_is_always_dark(client):
    css = client.get("/static/styles.css").text
    assert "color-scheme: dark" in css and "prefers-color-scheme" not in css      # no light variant at all
    assert 'name="color-scheme" content="dark"' in client.get("/").text


def test_the_page_explains_an_unreachable_server_instead_of_failed_to_fetch(client):
    assert "Could not reach the server" in client.get("/static/app.js").text
