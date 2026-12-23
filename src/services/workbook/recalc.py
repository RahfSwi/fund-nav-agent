"""Recalculate a workbook without Excel, so the file can carry computed values and tests can check the formulas.

`formulas` is a pure-Python Excel calculator. It runs when the workbook is built for delivery,
downloaded from the app, or recalculated in tests.
"""
import os
import re
import tempfile
from io import BytesIO

from src.core.models import Terms
from src.services.nav_engine.engine import NavResult
from src.services.nav_engine.inputs import Assumptions, FundInputs

from .builder import build_workbook

_KEY = re.compile(r"^'\[[^\]]+\](?P<sheet>[^']+)'!(?P<cell>[A-Z]+\d+)$")


def calculate(path: str | BytesIO) -> dict:
    """{(SHEET NAME, cell): value} for every single-cell formula result in the workbook."""
    import formulas

    model = formulas.ExcelModel()
    if isinstance(path, BytesIO):
        from formulas.excel import BOOK
        from formulas.excel.xlreader import load_workbook

        # The formula model needs a workbook name for cross-sheet references.
        # Seed its registry with the in-memory workbook so it never opens that name on disk.
        path.seek(0)
        model.books["NAV_WORKBOOK.XLSX"] = {BOOK: load_workbook(path)}
        book, context = model.add_book(context={"filename": "NAV_workbook.xlsx", "directory": ""})
        model.pushes(*book.worksheets, context=context)
    else:
        model.loads(path)
    solution = model.finish().calculate()
    out = {}
    for key, rng in solution.items():
        m = _KEY.match(str(key))
        if not m:
            continue                                # ranges and inputs
        value = rng.value[0][0] if hasattr(rng, "value") else rng
        if hasattr(value, "item"):
            value = value.item()                    # numpy scalar -> python
        if isinstance(value, (int, float, str)) and not isinstance(value, bool):
            out[(m.group("sheet").upper(), m.group("cell"))] = value
    return out


def build_download(terms: Terms, fund: FundInputs, assumptions: Assumptions, result: NavResult, invoices=None) -> bytes:
    """Return the same live workbook with cached results, without writing user data to disk."""
    with BytesIO() as draft, BytesIO() as output:
        build_workbook(draft, terms, fund, assumptions, result, invoices=invoices)
        cache = calculate(draft)
        build_workbook(output, terms, fund, assumptions, result, cache, invoices=invoices)
        return output.getvalue()


def build_with_values(path: str, terms: Terms, fund: FundInputs, assumptions: Assumptions, result: NavResult, invoices=None) -> dict:
    """Build the workbook, recalculate it, and write it again with the computed values stored beside the formulas, so
    it reads correctly even in a viewer that does not calculate (Protected View, a preview, a phone)."""
    handle, tmp = tempfile.mkstemp(suffix=".xlsx")
    os.close(handle)
    try:
        build_workbook(tmp, terms, fund, assumptions, result, invoices=invoices)
        cache = calculate(tmp)
    finally:
        os.remove(tmp)
    build_workbook(path, terms, fund, assumptions, result, cache, invoices=invoices)
    return cache
