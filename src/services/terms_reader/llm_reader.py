"""Read the Terms and Conditions with a model (OpenAI), as a second reader beside the rules.

The PDF goes in as a file (text and page images), the answer is forced into TERMS_SCHEMA. The call is isolated in
`ask_model` so another provider can replace it without touching anything else.
"""
import base64
import json
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional, get_args

from src.core.models import Basis, Evidence, FeeTerm, RedemptionTier, Terms, ValuationTerms, WorkedExample
from src.core.settings import Settings
from src.schemas.terms_schema import TERMS_SCHEMA

PROMPT = (Path(__file__).resolve().parents[2] / "prompts" / "terms_extraction.txt").read_text(encoding="utf-8")
_BASES = set(get_args(Basis))


def ask_model(pdf: bytes, settings: Settings) -> tuple[dict, dict]:
    """One model call. Returns (the answer as a dict, token usage)."""
    from openai import OpenAI

    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    client = OpenAI(api_key=settings.openai_api_key)
    data = base64.b64encode(pdf).decode()
    extra = {"reasoning": {"effort": settings.openai_reasoning}} if settings.openai_reasoning else {}
    response = client.responses.create(
        model=settings.openai_model,
        **extra,
        input=[{"role": "user", "content": [
            {"type": "input_file", "filename": "terms.pdf", "file_data": f"data:application/pdf;base64,{data}"},
            {"type": "input_text", "text": PROMPT},
        ]}],
        text={"format": {"type": "json_schema", "name": "fund_terms", "strict": True, "schema": TERMS_SCHEMA}},
    )
    usage = {"model": settings.openai_model, "reasoning": settings.openai_reasoning,
             "input_tokens": getattr(response.usage, "input_tokens", None),
             "output_tokens": getattr(response.usage, "output_tokens", None)}
    return json.loads(response.output_text), usage


def _dec(value) -> Optional[Decimal]:
    return None if value is None else Decimal(str(value))


def classified_key(key, name, basis, kind):
    """Disambiguate labels returned by the model without inserting fee amounts."""
    if key == "property_management_fee" and "development" in name.lower() and basis != "rental_income":
        return "other"
    if key == "other" and name.lower() in {"other fund expenses cap", "other fund expenses ceiling"} and kind == "percent":
        return "operating_expenses"
    return key


def terms_from_answer(answer: dict) -> Terms:
    """The model's answer as Terms. The schema already refused keys outside the closed list; `validate` checks values."""
    terms = Terms(fund_name_en=answer.get("fund_name_en"), currency=answer.get("currency"),
                  initial_unit_price=_dec(answer.get("initial_unit_price")), day_count=answer.get("day_count"))
    seen = set()
    for item in answer.get("fees", []):
        signature = (item["key"], item["name_en"], item["value"], item.get("value_max"), item["page"])
        if signature in seen:
            continue                      # the same figure twice on one page
        seen.add(signature)
        notes = [item["notes"]] if item.get("notes") else []
        key = classified_key(item["key"], item["name_en"], item["basis"], item["kind"])
        payment = item.get("payment_terms")
        paid = item["paid_frequency"]
        if (key == "audit_fee" and "contract" in (payment or "").lower()
                and paid == item.get("accrual_frequency") and "استقطاع" in item["quote"]
                and "دفع" not in item["quote"]):
            paid = "unknown"
        terms.fees.append(FeeTerm(
            key=key, name_en=item["name_en"], name_ar="", kind=item["kind"], value=_dec(item["value"]),
            value_max=_dec(item.get("value_max")), period=item["period"], paid_frequency=paid,
            accrual_frequency=item.get("accrual_frequency", "unknown"), payment_terms=item.get("payment_terms"),
            minimum_sar=_dec(item.get("minimum_sar")) if item["key"] == "property_management_fee" else None,
            basis=item["basis"] if item["basis"] in _BASES else "unknown",
            payer=item.get("payer", "unknown"), vat_applies=item.get("vat_applies"), source="llm",
            evidence=[Evidence(page=item["page"], quote=item["quote"])], notes=notes))
    for t in answer.get("redemption_tiers", []):
        terms.redemption_tiers.append(RedemptionTier(
            label=t["label"], percent=_dec(t["percent"]), source="llm",
            evidence=[Evidence(page=t["page"], quote=t["quote"])]))
    v = answer.get("valuation") or {}
    if v.get("months"):
        terms.valuation = ValuationTerms(
            frequency=v["frequency"], months=sorted(v["months"]), weekday=(v.get("weekday") or "unknown").lower(),
            occurrence=(v.get("occurrence") or "unknown").lower(),
            if_not_business_day=v.get("if_not_business_day") or "unknown", source="llm",
            evidence=[Evidence(page=v["page"], quote=v.get("quote") or "")] if v.get("page") else [])
    example = answer.get("worked_example")
    if example and example.get("pages") and _dec(example["total_assets"]) > 0:
        assets, mgmt, other, nav = (_dec(example[k]) for k in ("total_assets", "management_fee", "other_fees", "nav"))
        terms.worked_example = WorkedExample(
            source="llm", total_assets=assets, management_fee=mgmt, other_fees=other, nav=nav,
            management_fee_rate_percent=mgmt * 100 / assets, other_fees_rate_percent=other * 100 / assets,
            arithmetic_consistent=assets - mgmt - other == nav,
            evidence=[Evidence(page=p, quote=example["quote"] if i == 0 else "")
                      for i, p in enumerate(example["pages"])])
        if not terms.worked_example.arithmetic_consistent:
            terms.warnings.append("The published example does not reconcile. Check the printed amounts.")
    terms.not_parsed = list(answer.get("unclear", []))
    return terms


def read_terms_llm(pdf: bytes, settings: Settings,
                   ask: Callable[[bytes, Settings], tuple[dict, dict]] = ask_model) -> tuple[Terms, dict]:
    answer, usage = ask(pdf, settings)
    return terms_from_answer(answer), usage
