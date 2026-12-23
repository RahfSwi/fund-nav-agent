"""Read a Terms and Conditions PDF and write terms.json.

    python extract_terms.py samples/terms/SNB-Capital-Real-Estate-Fund-Terms-AR.pdf            # rules only, no model
    python extract_terms.py <pdf> --llm                                                # rules + model, compared
    python extract_terms.py <pdf> --out out/terms.json

--llm needs OPENAI_API_KEY in the environment (and FUND_NAV_OPENAI_MODEL to change the model).
"""
import argparse
import sys
from pathlib import Path

from src.core.settings import Settings
from src.services.terms_reader.reader import read_document


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf")
    parser.add_argument("--out", default="out/terms.json")
    parser.add_argument("--llm", action="store_true", help="also read with the model and compare")
    args = parser.parse_args()

    terms, usage = read_document(Path(args.pdf).read_bytes(), Settings.from_env(), use_model=args.llm)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(terms.model_dump_json(indent=2), encoding="utf-8")

    print(f"fund: {terms.fund_name_en} | {terms.currency} | unit price {terms.initial_unit_price} | day count {terms.day_count}")
    if terms.valuation:
        v = terms.valuation
        print(f"valuation: {v.frequency}, months {v.months}, {v.occurrence} {v.weekday}; pages {[e.page for e in v.evidence]}")
    for fee in terms.fees:
        rng = f"-{fee.value_max}" if fee.value_max is not None else ""
        unit = "%" if fee.kind != "fixed_amount" else " SAR"
        pages = sorted({e.page for e in fee.evidence})
        print(f"  {fee.key:26s} {fee.value}{rng}{unit:4s} {fee.period:9s} paid={fee.paid_frequency:11s} "
              f"src={fee.source:13s} agree={terms.agreement.get(fee.key, '-'):10s} pages={pages}")
    for tier in terms.redemption_tiers:
        print(f"  redemption {tier.label:26s} {tier.percent}%  pages={[e.page for e in tier.evidence]}")
    if terms.worked_example:
        w = terms.worked_example
        print(f"worked example: assets {w.total_assets}, mgmt {w.management_fee} ({w.management_fee_rate_percent}%), "
              f"other {w.other_fees} ({w.other_fees_rate_percent}%), NAV {w.nav}, adds up: {w.arithmetic_consistent}")
    for item in terms.not_parsed:
        print("  NOT PARSED:", item)
    for warning in terms.warnings:
        print("  WARNING:", warning)
    if usage:
        print("model usage:", usage)
    print("written", out)


if __name__ == "__main__":
    sys.exit(main())
