"""Build the NAV workbook from terms.json.

    python make_workbook.py                       # out/NAV_workbook_2026.xlsx, with computed values stored (about a minute)
    python make_workbook.py --fast                # formulas only; Excel calculates when the file is opened
    python make_workbook.py --invoices samples/invoices   # with an Invoices sheet: every invoice PDF in that folder, checked against the Terms
    python make_workbook.py --no-vat --known-items --nav-base --no-property-management --no-spv
"""
import argparse
import sys
import time
from pathlib import Path

from src.core.models import Terms
from src.core.settings import Settings
from src.services.invoices.extract import read_invoice
from src.services.invoices.review import review_invoice
from src.services.nav_engine.engine import compute_nav
from src.services.nav_engine.fees import MissingTerms
from src.services.nav_engine.inputs import Assumptions, FundInputs
from src.services.workbook.builder import build_workbook
from src.services.workbook.recalc import build_with_values


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--terms", default="out/terms.json")
    p.add_argument("--out", default="out/NAV_workbook_2026.xlsx")
    p.add_argument("--fast", action="store_true", help="skip storing computed values")
    p.add_argument("--invoices", default=None, help="a folder of invoice PDFs to read, check and add as an Invoices sheet")
    p.add_argument("--no-vat", action="store_true")
    basis = p.add_mutually_exclusive_group()
    basis.add_argument("--nav-base", dest="fee_base", action="store_const", const="nav", help="net assets (default)")
    basis.add_argument("--total-assets", dest="fee_base", action="store_const", const="total_assets", help="use the illustrative gross base")
    p.set_defaults(fee_base=Assumptions().management_fee_base)
    p.add_argument("--known-items", action="store_true")
    p.add_argument("--no-spv", action="store_true")
    p.add_argument("--no-property-management", action="store_true")
    args = p.parse_args()

    terms = Terms.model_validate_json(Path(args.terms).read_text(encoding="utf-8"))
    assumptions = Assumptions(
        management_fee_base=args.fee_base,
        operating_expenses_mode="known_items_only" if args.known_items else "estimate_cap",
        include_spv_setup=not args.no_spv, include_property_management=not args.no_property_management,
        apply_vat=not args.no_vat)
    fund = FundInputs()
    try:
        result = compute_nav(terms, fund, assumptions)
    except MissingTerms as e:
        print("The terms do not give what the calculation needs:")
        for line in e.problems:
            print("  -", line)
        return 2
    reviews = None
    if args.invoices:
        pdfs = sorted(Path(args.invoices).glob("*.pdf"))
        reviews = [review_invoice(read_invoice(pdf.read_bytes(), terms, Settings.from_env()), terms, fund, assumptions, result) for pdf in pdfs]
        print(f"invoices: {len(reviews)} read -> " + ", ".join(f"{r.status}" for r in reviews))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    if args.fast:
        build_workbook(str(out), terms, fund, assumptions, result, invoices=reviews)
    else:
        build_with_values(str(out), terms, fund, assumptions, result, invoices=reviews)
    print(f"written {out} in {time.time() - started:.0f}s ({'formulas only' if args.fast else 'formulas and computed values'})")
    last = result.snapshots[-1]
    print(f"engine: NAV per unit {result.snapshots[1].nav_per_unit} on {result.snapshots[1].day}, {last.nav_per_unit} on {last.day}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
