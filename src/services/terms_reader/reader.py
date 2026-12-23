"""The rules read first; the model reads second; the two are compared.

Where they agree the value is as sure as this agent can make it. Where they differ, or only one found it, the item
is reported (`agreement`, `warnings`) for a person; a value read only by the model is added, marked source="llm".
"""
from collections import defaultdict
from typing import Callable, Optional

from src.core.models import FeeTerm, Terms
from src.core.settings import Settings

from . import llm_reader
from .deterministic import read_terms
from .pdf_text import read_pages
from .validate import validate


def _same(a: FeeTerm, b: FeeTerm) -> bool:
    return a.value == b.value and (a.value_max or a.value) == (b.value_max or b.value)


def compare(rules: Terms, model: Terms) -> tuple[dict[str, str], list[str], list[FeeTerm]]:
    """(agreement per item, warnings, fees only the model found)."""
    agreement: dict[str, str] = {}
    warnings: list[str] = []
    model_only: list[FeeTerm] = []
    by_key: dict[str, list[FeeTerm]] = defaultdict(list)
    for fee in model.fees:
        by_key[fee.key].append(fee)
    rule_fees = {f.key: f for f in rules.fees}

    for key in sorted(set(rule_fees) | set(by_key)):
        mine, theirs = rule_fees.get(key), by_key.get(key, [])
        if mine and theirs:
            if any(_same(mine, t) for t in theirs):
                agreement[key] = "agree"
            else:
                agreement[key] = "conflict"
                seen = ", ".join(f"{t.value}{'-' + str(t.value_max) if t.value_max else ''}" for t in theirs)
                warnings.append(f"{key}: the rules read {mine.value}{'-' + str(mine.value_max) if mine.value_max else ''}, "
                                f"the model read {seen}. A person should check the quoted pages.")
        elif mine:
            agreement[key] = "rules_only"
        else:
            agreement[key] = "model_only"
            model_only.extend(theirs)
            warnings.append(f"{key}: read by the model only (the rules did not read it). Check the quoted page.")

    if rules.valuation and model.valuation:
        same = (rules.valuation.months, rules.valuation.weekday) == (model.valuation.months, model.valuation.weekday)
        agreement["valuation"] = "agree" if same else "conflict"
        if not same:
            warnings.append("valuation: the rules and the model read different valuation days.")
    mine_tiers = sorted({t.percent for t in rules.redemption_tiers})
    their_tiers = sorted({t.percent for t in model.redemption_tiers})
    if mine_tiers and their_tiers:
        agreement["redemption_tiers"] = "agree" if mine_tiers == their_tiers else "conflict"
        if mine_tiers != their_tiers:
            warnings.append("redemption_fee: the rules and the model read different tiers.")
    for name in ("initial_unit_price", "day_count", "currency"):
        a, b = getattr(rules, name), getattr(model, name)
        if a is not None and b is not None:
            agreement[name] = "agree" if a == b else "conflict"
            if a != b:
                warnings.append(f"{name}: the rules read {a}, the model read {b}.")
    return agreement, warnings, model_only


def read_document(pdf: bytes, settings: Optional[Settings] = None, use_model: bool = False,
                  ask: Callable = llm_reader.ask_model) -> tuple[Terms, Optional[dict]]:
    """Terms from a PDF. With use_model=True the model also reads it and the two are compared."""
    terms = read_terms(read_pages(pdf))
    usage = None
    if use_model:
        model_terms, usage = llm_reader.read_terms_llm(pdf, settings or Settings.from_env(), ask)
        agreement, warnings, model_only = compare(terms, model_terms)
        terms.agreement = agreement
        terms.warnings.extend(warnings)
        terms.fees.extend(model_only)
        terms.not_parsed.extend(f"(model) {u}" for u in model_terms.not_parsed)
    terms.warnings.extend(validate(terms))
    return terms, usage
