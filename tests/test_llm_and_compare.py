from decimal import Decimal
from pathlib import Path

import pytest

from src.core.settings import Settings
from src.schemas.terms_schema import TERMS_SCHEMA
from src.services.terms_reader import llm_reader
from src.services.terms_reader.reader import read_document
from src.services.terms_reader.validate import validate
from src.core.models import Terms

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def test_schema_is_strict_every_property_required_and_no_extras():
    """OpenAI strict structured outputs refuse a schema where a property is optional or extras are allowed."""
    for node in _walk(TERMS_SCHEMA):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["properties"]) == set(node["required"])


def fee(key, value, **kw):
    base = dict(key=key, name_en=key, kind="percent", value=value, value_max=None, period="per_year",
                paid_frequency="semi_annual", basis="net_asset_value", vat_applies=True, page=15, quote="q", notes="")
    return {**base, **kw}


def fake_answer():
    return {
        "fund_name_en": "SNB Capital Real Estate Fund", "currency": "SAR", "initial_unit_price": 10, "day_count": 365,
        "valuation": {"frequency": "semi_annual", "months": [6, 12], "weekday": "Wednesday",          # the model may capitalise; the rules say "wednesday"
                      "occurrence": "Last", "page": 9, "quote": "q"},
        "fees": [
            fee("management_fee", 1),                                           # agrees with the rules
            fee("custody_fee", 55000, kind="fixed_amount"),                     # conflicts with the rules (50,000)
            fee("property_management_fee", 3, basis="rental_income", notes="3%, 5% or 7% or SAR 300,000"),  # model only
        ],
        "redemption_tiers": [{"label": "t", "percent": p, "page": 9, "quote": "q"} for p in (1.5, 1, 0.75, 0)],
        "unclear": ["which developer manages the property"],
    }


def test_the_answer_becomes_terms():
    terms = llm_reader.terms_from_answer(fake_answer())
    assert terms.fee("management_fee").source == "llm"
    assert terms.fee("property_management_fee").basis == "rental_income"
    assert terms.fee("custody_fee").value == Decimal(55000)
    assert terms.valuation.months == [6, 12]
    assert terms.valuation.source == "llm"
    assert all(tier.source == "llm" for tier in terms.redemption_tiers)


def test_rules_and_model_are_compared():
    terms, usage = read_document(SAMPLE.read_bytes(), Settings(openai_api_key="x", openai_model="m"),
                                 use_model=True, ask=lambda pdf, settings: (fake_answer(), {"input_tokens": 1}))
    assert usage == {"input_tokens": 1}
    assert terms.agreement["management_fee"] == "agree"
    assert terms.agreement["custody_fee"] == "conflict"
    assert terms.agreement["property_management_fee"] == "model_only"
    assert terms.agreement["valuation"] == "agree"
    assert terms.agreement["redemption_tiers"] == "agree"
    assert terms.fee("custody_fee").source == "deterministic" and terms.fee("custody_fee").value == Decimal(50000)
    assert terms.fee("property_management_fee").source == "llm"
    assert any("custody_fee" in w and "A person should check" in w for w in terms.warnings)
    assert any("property_management_fee" in w and "model only" in w for w in terms.warnings)


def test_model_payer_and_holiday_rule_are_preserved():
    answer = fake_answer()
    answer["fees"].append(fee("subscription_fee", 1.75, payer="unitholder"))
    answer["valuation"]["if_not_business_day"] = "previous_wednesday_that_is_a_business_day"
    terms = llm_reader.terms_from_answer(answer)
    assert terms.fee("subscription_fee").payer == "unitholder"
    assert terms.fee("management_fee").payer == "unknown"
    assert terms.valuation.if_not_business_day == answer["valuation"]["if_not_business_day"]
    assert llm_reader.terms_from_answer(fake_answer()).valuation.if_not_business_day == "unknown"


def test_without_the_model_nothing_is_called():
    def boom(*a):
        raise AssertionError("the model must not be called")
    terms, usage = read_document(SAMPLE.read_bytes(), use_model=False, ask=boom)
    assert usage is None and terms.agreement == {}


def test_missing_key_is_a_clear_error_not_a_crash(monkeypatch):
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        llm_reader.ask_model(b"%PDF", Settings(openai_api_key=None, openai_model="m"))


def test_validate_flags_a_missing_fee_and_a_bad_percent():
    terms = llm_reader.terms_from_answer(fake_answer())
    terms.fees.append(llm_reader.terms_from_answer({"fees": [fee("audit_fee", 150, kind="percent")]}).fees[0])
    warnings = validate(terms)
    assert any(w.startswith("subscription_fee: not found") for w in warnings)
    assert any("audit_fee: the percent 150 is outside 0-100" in w for w in warnings)
    assert validate(Terms())          # an empty reading is full of warnings, not an error


def test_reasoning_effort_is_read_from_the_environment_and_sent_only_when_set(monkeypatch):
    monkeypatch.delenv("FUND_NAV_OPENAI_REASONING", raising=False)
    assert Settings.from_env().openai_reasoning is None
    monkeypatch.setenv("FUND_NAV_OPENAI_REASONING", "low")
    assert Settings.from_env().openai_reasoning == "low"
