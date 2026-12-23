"""Compute the NAV from terms.json and print the result. No model is called.

    python compute_nav.py                                  # out/terms.json, the case-study fund
    python compute_nav.py --terms out/terms.json --no-vat --nav-base --known-items --no-property-management
"""
import argparse
import json
import sys
from pathlib import Path

from src.core.models import Terms
from src.services.nav_engine.engine import compute_nav
from src.services.nav_engine.fees import MissingTerms
from src.services.nav_engine.inputs import Assumptions, FundInputs
from src.services.nav_engine.serialize import to_jsonable


def money(x) -> str:
    return f"{x:,.2f}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--terms", default="out/terms.json")
    p.add_argument("--out", default="out/nav_result.json")
    p.add_argument("--no-vat", action="store_true", help="fees without VAT (the document's own example has none)")
    basis = p.add_mutually_exclusive_group()
    basis.add_argument("--nav-base", dest="fee_base", action="store_const", const="nav", help="net assets (default)")
    basis.add_argument("--total-assets", dest="fee_base", action="store_const", const="total_assets", help="use the illustrative gross base")
    p.set_defaults(fee_base=Assumptions().management_fee_base)
    p.add_argument("--known-items", action="store_true", help="charge only the known fixed items, not the 0.65% estimate")
    p.add_argument("--no-spv", action="store_true", help="leave out the SAR 50,000 set-up cost")
    p.add_argument("--no-property-management", action="store_true", help="leave the property-management fee out")
    args = p.parse_args()

    terms = Terms.model_validate_json(Path(args.terms).read_text(encoding="utf-8"))
    assumptions = Assumptions(
        management_fee_base=args.fee_base,
        operating_expenses_mode="known_items_only" if args.known_items else "estimate_cap",
        include_spv_setup=not args.no_spv, include_property_management=not args.no_property_management,
        apply_vat=not args.no_vat)
    try:
        result = compute_nav(terms, FundInputs(), assumptions)
    except MissingTerms as e:
        print("The terms do not give what the calculation needs:")
        for line in e.problems:
            print("  -", line)
        return 2

    print("valuation days:", ", ".join(str(d) for d in result.valuation_days))
    print()
    for per in result.periods:
        print(f"== Period {per.index + 1}: {per.start} to {per.end} ({per.days} days)")
        for r in (r for r in result.fee_rows if r.period == per.index):
            base = f"avg base {money(r.average_base):>16s}" if r.average_base else " " * 25
            tag = "  (inside the estimate)" if r.memo else ""
            print(f"   {r.label[:58]:58s} {base} fee {money(r.accrued):>14s} vat {money(r.vat):>12s}{tag}")
        print(f"   rental income {money(per.rental_income):>16s} | VAT {money(per.vat):>12s} | net income {money(per.net_income):>16s}")
    total_rent = sum(p_.rental_income for p_ in result.periods)
    total_net = sum(p_.net_income for p_ in result.periods)
    print(f"\n== Year: rental income {money(total_rent)} | net income {money(total_net)}")
    print("\n== Balance sheet")
    for s in result.snapshots:
        print(f"   {s.day} {s.label}")
        print(f"      cash {money(s.cash):>16s} | rent receivable {money(s.rent_receivable):>14s} | property {money(s.investment_property):>16s}"
              f" | total assets {money(s.total_assets):>16s}")
        print(f"      accrued fees {money(s.accrued_fees_payable):>14s} | capital {money(s.unitholders_capital):>16s} | retained {money(s.retained_earnings):>14s}"
              f" | NAV {money(s.nav):>16s} | NAV per unit {s.nav_per_unit}")
    failed = [c for c in result.checks if not c["ok"]]
    print(f"\nchecks: {len(result.checks) - len(failed)} passed, {len(failed)} failed")
    for c in failed:
        print("  FAILED:", c["name"], "|", c["detail"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    slim = to_jsonable(result)
    slim["entries"] = f"{len(result.entries)} entries (not written)"
    slim["daily"] = f"{len(result.daily)} days (not written)"
    out.write_text(json.dumps(slim, indent=2, ensure_ascii=False), encoding="utf-8")
    print("written", out)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
