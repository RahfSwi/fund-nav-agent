from decimal import Decimal
from pathlib import Path

import pytest

from src.services.terms_reader import deterministic as d
from src.services.terms_reader.pdf_text import read_pages

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"


@pytest.fixture(scope="module")
def terms():
    return d.read_terms(read_pages(SAMPLE))


def pages_of(item) -> set[int]:
    return {e.page for e in item.evidence}


def test_fund_identity(terms):
    assert terms.fund_name_en == "SNB Capital Real Estate Fund"
    assert terms.currency == "SAR"
    assert terms.initial_unit_price == Decimal(10)
    assert terms.day_count == 365


@pytest.mark.parametrize("key, value, period, paid", [
    ("subscription_fee", "1.75", "one_time", "one_time"),
    ("management_fee", "1", "per_year", "semi_annual"),
    ("operating_expenses", "0.65", "per_year", "unknown"),
    ("custody_fee", "50000", "per_year", "quarterly"),
    ("audit_fee", "36000", "per_year", "semi_annual"),
    ("spv_setup_fee", "50000", "one_time", "one_time"),
    ("spv_additional_setup_fee", "25000", "one_time", "one_time"),
    ("board_remuneration", "80000", "per_year", "semi_annual"),
    ("regulatory_fee", "7500", "per_year", "semi_annual"),
    ("tadawul_fee", "5000", "per_year", "semi_annual"),
    ("disposal_fee", "2.5", "per_event", "unknown"),
])
def test_fee_values(terms, key, value, period, paid):
    fee = terms.fee(key)
    assert fee is not None, key
    assert (fee.value, fee.period, fee.paid_frequency) == (Decimal(value), period, paid)
    assert fee.evidence and all(e.quote for e in fee.evidence)


def test_acquisition_fee_is_a_range(terms):
    fee = terms.fee("acquisition_fee")
    assert (fee.value, fee.value_max) == (Decimal("1.5"), Decimal("2.5"))


def test_management_fee_is_read_in_the_summary_and_the_table_and_not_in_the_results_table(terms):
    fee = terms.fee("management_fee")
    assert {9, 15} <= pages_of(fee)
    assert 36 not in pages_of(fee)              # page 36: last year's amount and share (0.12%), not a rate
    assert fee.vat_applies is True


def test_management_fee_base_wording_conflict_is_reported(terms):
    assert any(w.startswith("management_fee: the document words the base differently") for w in terms.warnings)


def test_vat_rate_is_not_invented(terms):
    assert not hasattr(terms, "vat_rate")


def test_redemption_tiers(terms):
    tiers = {t.label: t.percent for t in terms.redemption_tiers}
    assert tiers == {
        "before the end of year 2": Decimal("1.50"), "year 3": Decimal(1),
        "year 4": Decimal("0.75"), "year 5 and after": Decimal(0),
    }


def test_valuation_days(terms):
    v = terms.valuation
    assert (v.frequency, v.months, v.weekday, v.occurrence) == ("semi_annual", [6, 12], "wednesday", "last")
    assert v.if_not_business_day == "previous_wednesday_that_is_a_business_day"
    assert not any(w.startswith("valuation:") for w in terms.warnings)


def test_the_documents_own_example_is_read_and_adds_up(terms):
    w = terms.worked_example
    assert (w.total_assets, w.management_fee, w.other_fees, w.nav) == (
        Decimal(328120000), Decimal(3281200), Decimal(2132780), Decimal(322706020))
    assert (w.management_fee_rate_percent, w.other_fees_rate_percent) == (Decimal("1.0000"), Decimal("0.6500"))
    assert w.arithmetic_consistent


def test_tables_that_need_a_person_or_the_model_are_listed(terms):
    text = " ".join(terms.not_parsed)
    assert "performance fee" in text and "Property-management and leasing" in text


# --- small cases, no PDF -------------------------------------------------------------------------------------

def test_a_results_table_is_not_a_rate():
    text = "رسوم الإدارة 76,846 0.12%"
    spec = next(s for s in d.SPECS if s.key == "management_fee")
    assert d._reads_of([text], spec) == []


def test_a_rate_in_words_is_a_rate():
    spec = next(s for s in d.SPECS if s.key == "management_fee")
    (read,) = d._reads_of(["رسوم الإدارة: 1% سنوياً من صافي قيمة أصول الصندوق تُدفع بشكل نصف سنوي"], spec)
    assert (read["low"], read["frequency"], read["basis"]) == (Decimal(1), "semi_annual", "net_asset_value")


def test_weekday_is_matched_as_a_whole_word():
    assert d._weekday_in("عدد الوحدات في الصندوق") is None
    assert d._weekday_in("هو آخر يوم أربعاء") == "wednesday"
    assert d._weekday_in("في نهاية يوم الأربعاء") == "wednesday"


def test_cutoff_dates_are_not_valuation_days():
    page = "يتم تثمين أصول الصندوق من آخر يوم أربعاء من كل شهر مايو لتقييم شهر يونيو"
    assert d._valuation([page], []) is None
