"""The NAV workbook: live Excel formulas, not pasted numbers.

`Assumptions` holds every input (yellow cells) and `Daily` repeats the engine's day-by-day calculation in Excel
formulas, so a reviewer who changes an input sees every sheet change. The Python engine is the reference: a test
recalculates the workbook and compares it to the engine.

Sheets: Summary, Terms, Assumptions, Fees, Income Statement, Balance Sheet, Journal, Daily.
"""
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from typing import Optional

import xlsxwriter
from xlsxwriter.utility import xl_col_to_name

from src.core.models import Terms
from src.services.invoices.models import InvoiceReview
from src.services.invoices.review import INSIDE_THE_ESTIMATE, excel_match
from src.services.nav_engine.engine import NavResult
from src.services.nav_engine.fees import MissingTerms, property_terms, SETTLE
from src.services.nav_engine.inputs import Assumptions, FundInputs

MONEY = '#,##0.00;-#,##0.00;"–"'
KNOWN_ITEMS = ("custody_fee", "audit_fee", "board_remuneration", "regulatory_fee", "tadawul_fee")

# key, label, how it is charged, switch (a formula fragment: 1 when the line is on), rate key, vat key
LINES = [
    dict(key="management_fee", label="Management fee (رسوم الإدارة)", kind="percent", on="1",
         value="mgmt_pct", vat="vat_mgmt", how="rate × base of the previous day × days ÷ day count"),
    dict(key="operating_expenses", label="Operating expenses, estimate (النفقات التشغيلية)", kind="percent",
         on='IF({opex_mode}="estimate_cap",1,0)', value="opex_pct", vat="vat_opex",
         how="rate × base of the previous day × days ÷ day count (charged in full)"),
    dict(key="custody_fee", label="Custody fee (مقابل خدمات الحفظ)", kind="fixed", on='IF({opex_mode}="known_items_only",1,0)',
         value="custody_amt", vat="vat_custody", how="annual amount × days ÷ day count"),
    dict(key="audit_fee", label="Auditor fee (رسوم مراجع الحسابات)", kind="fixed", on='IF({opex_mode}="known_items_only",1,0)',
         value="audit_amt", vat="vat_audit", how="annual amount × days ÷ day count"),
    dict(key="board_remuneration", label="Independent board remuneration, maximum (مكافآت المجلس)", kind="fixed",
         on='IF({opex_mode}="known_items_only",1,0)', value="board_amt", vat="vat_board",
         how="annual amount × days ÷ day count"),
    dict(key="regulatory_fee", label="Regulatory fee (رسوم رقابية)", kind="fixed", on='IF({opex_mode}="known_items_only",1,0)',
         value="reg_amt", vat="vat_reg", how="annual amount × days ÷ day count"),
    dict(key="tadawul_fee", label="Tadawul publishing fee (رسوم تداول)", kind="fixed", on='IF({opex_mode}="known_items_only",1,0)',
         value="tadawul_amt", vat="vat_tadawul", how="annual amount × days ÷ day count"),
    dict(key="spv_setup_fee", label="Special-purpose company set-up (مصاريف التأسيس)", kind="once", on="{include_spv}",
         value="spv_amt", vat="vat_spv", how="one-time amount on the start date"),
    dict(key="property_management_fee", label="Property-management fee (رسوم إدارة العقار)", kind="pm",
         on='IF(AND({include_pm}=1,{opex_mode}="known_items_only"),1,0)',
         value="pm_min", vat=None,
         how="higher of % of annual rent and the minimum, × days ÷ day count (on top only with 'known items only')"),
]


class _Sheet:
    """A worksheet that writes formulas together with their cached values when we have them."""

    def __init__(self, ws, cache):
        self.ws, self.cache = ws, cache
        # Even legacy array-formula strings from uploaded documents must remain literal.
        ws.add_write_handler(str, lambda sheet, row, col, text, fmt=None:
                             sheet.write_string(row, col, text, fmt) if text.startswith(("{=", "=")) else None)

    def formula(self, cell: str, formula: str, fmt=None):
        value = self.cache.get((self.ws.get_name().upper(), cell))
        if value is None:
            self.ws.write_formula(cell, formula, fmt)
        else:
            self.ws.write_formula(cell, formula, fmt, value)

    def __getattr__(self, name):
        return getattr(self.ws, name)


def _dt(d) -> datetime:
    return datetime(d.year, d.month, d.day)


def _fee_value(terms: Terms, key: str, required: bool = False) -> tuple[Decimal, int, str, str]:
    """(value, VAT flag, terms page, source) for a fee, taken from the Terms."""
    fee = terms.fee(key)
    if fee is None:
        if required:
            raise MissingTerms([f"{key}: not in the terms"])
        return Decimal(0), 0, "not in the terms", "none"
    pages = ", ".join(str(p) for p in sorted({e.page for e in fee.evidence}))
    return fee.value, 1 if fee.vat_applies else 0, f"p. {pages}", fee.source


def build_workbook(path, terms: Terms, fund: FundInputs, assumptions: Assumptions, result: NavResult,
                   cache: Optional[dict] = None, invoices: Optional[list[InvoiceReview]] = None) -> None:
    """Write the workbook to `path`. `cache` maps (SHEET NAME, cell) to a computed value for the formulas."""
    wb = xlsxwriter.Workbook(path, {"in_memory": isinstance(path, BytesIO), "strings_to_formulas": False, "strings_to_urls": False})
    wb.set_calc_mode("auto")
    cache = cache or {}
    f = {
        "title": wb.add_format({"bold": True, "font_size": 16, "font_color": "#1F3864"}),
        "h": wb.add_format({"bold": True, "bg_color": "#1F3864", "font_color": "white", "border": 1, "text_wrap": True,
                            "valign": "vcenter"}),
        "sec": wb.add_format({"bold": True, "bg_color": "#D9E1F2", "border": 1}),
        "txt": wb.add_format({"text_wrap": True, "valign": "top"}),
        "bold": wb.add_format({"bold": True}),
        "money": wb.add_format({"num_format": MONEY}),
        "money_b": wb.add_format({"num_format": MONEY, "bold": True, "top": 1}),
        "pct": wb.add_format({"num_format": '0.00"%"'}),
        "nav": wb.add_format({"num_format": "0.0000", "bold": True, "bg_color": "#E2EFDA"}),
        "int": wb.add_format({"num_format": "#,##0"}),
        "date": wb.add_format({"num_format": "yyyy-mm-dd", "align": "left"}),
        "date_h": wb.add_format({"num_format": "yyyy-mm-dd", "bold": True, "bg_color": "#1F3864", "font_color": "white",
                                 "border": 1, "align": "center"}),
        "in_money": wb.add_format({"num_format": MONEY, "bg_color": "#FFF2CC", "border": 1}),
        "in_pct": wb.add_format({"num_format": '0.00"%"', "bg_color": "#FFF2CC", "border": 1}),
        "in_int": wb.add_format({"num_format": "0", "bg_color": "#FFF2CC", "border": 1}),
        "in_txt": wb.add_format({"bg_color": "#FFF2CC", "border": 1}),
        "in_date": wb.add_format({"num_format": "yyyy-mm-dd", "bg_color": "#FFF2CC", "border": 1, "align": "left"}),
        "ok": wb.add_format({"bold": True, "font_color": "#006100", "bg_color": "#C6EFCE"}),
        "bad": wb.add_format({"bold": True, "font_color": "#9C0006", "bg_color": "#FFC7CE"}),
        "note": wb.add_format({"italic": True, "font_color": "#595959", "text_wrap": True, "valign": "top"}),
        "ar": wb.add_format({"text_wrap": True, "valign": "top", "reading_order": 2}),
        "navcol": wb.add_format({"num_format": "0.0000"}),
    }
    summary = _Sheet(wb.add_worksheet("Summary"), cache)
    terms_ws = _Sheet(wb.add_worksheet("Terms"), cache)
    A = _Sheet(wb.add_worksheet("Assumptions"), cache)
    fees_ws = _Sheet(wb.add_worksheet("Fees"), cache)
    inc = _Sheet(wb.add_worksheet("Income Statement"), cache)
    bal = _Sheet(wb.add_worksheet("Balance Sheet"), cache)
    jr = _Sheet(wb.add_worksheet("Journal"), cache)
    inv_ws = _Sheet(wb.add_worksheet("Invoices"), cache) if invoices else None
    daily = _Sheet(wb.add_worksheet("Daily"), cache)

    def intro(sheet, title, note, span="A2:D2"):
        sheet.merge_range(span.replace("2", "1"), title, f["title"])
        sheet.set_row(0, 26)
        sheet.merge_range(span, note, f["note"])
        sheet.set_row(1, 30)

    # ------------------------------------------------------------------ Assumptions (the inputs)
    ref: dict[str, str] = {}
    A.set_column("A:A", 46)
    A.set_column("B:B", 20)
    A.set_column("C:C", 70)
    A.set_column("D:F", 22)
    intro(A, "Assumptions and inputs", "Yellow cells are inputs. Changing one updates the affected formulas. "
          "The day-by-day calculation is on the Daily sheet.")
    row = [4]

    def section(title):
        A.merge_range(row[0] - 1, 0, row[0] - 1, 3, title, f["sec"])
        row[0] += 1

    def put(key, label, value, fmt, note="", source="", formula=None):
        r = row[0]
        A.write(f"A{r}", label, f["txt"])
        if formula:
            A.formula(f"B{r}", formula, fmt)
        elif isinstance(value, datetime):
            A.write_datetime(f"B{r}", value, fmt)
        else:
            A.write(f"B{r}", value, fmt)
        A.write(f"C{r}", note, f["note"])
        A.write(f"D{r}", source, f["note"])
        ref[key] = f"Assumptions!$B${r}"
        row[0] += 1

    section("Fund (case-study data)")
    put("fund_name", "Fund", fund.name, f["in_txt"])
    put("fund_size", "Fund size (SAR)", float(fund.fund_size), f["in_money"], "Raised on the start date", "case study")
    put("unit_price", "Initial unit price (SAR)", float(fund.unit_price), f["in_money"], "", "case study")
    put("units", "Units", None, f["int"], "fund size ÷ unit price", "", formula=f"={ref['fund_size'].split('!')[1]}/{ref['unit_price'].split('!')[1]}")
    put("property", "Investment property (SAR, at cost)", float(fund.property_value), f["in_money"],
        "Held at cost: the case study gives no new valuation", "case study")
    put("yield", "Rental yield (% a year)", float(fund.property_yield_pct), f["in_pct"], "", "case study")
    put("cash0", "Cash at start (SAR)", None, f["money"], "fund size − property", "",
        formula=f"={ref['fund_size'].split('!')[1]}-{ref['property'].split('!')[1]}")
    put("start", "Start date", _dt(fund.start), f["in_date"], "", "case study")
    put("end", "End date", _dt(fund.end), f["in_date"], "The Daily sheet covers 365 days from the start date", "case study")
    put("dc", "Day count (days in the year)", int(terms.day_count or 365), f["in_int"],
        "Fees are taken on actual days over this count", "terms p. 9")
    section("Valuation days (from the terms)")
    valuation_pages = ", ".join(str(e.page) for e in terms.valuation.evidence)
    valuation_source = "Terms p. " + valuation_pages if valuation_pages else "Terms"
    put("val1", "Valuation day 1", _dt(result.valuation_days[0]), f["in_date"], "Calculated from the valuation schedule", valuation_source)
    put("val2", "Valuation day 2", _dt(result.valuation_days[1]), f["in_date"], "Calculated from the valuation schedule", valuation_source)

    section("Fees (read from the terms)")
    r0 = row[0]
    for i, h in enumerate(["Fee", "Value", "Unit / how", "VAT applies (1/0)", "Model settlement", "Input source"]):
        A.write(r0 - 1, i, h, f["h"])
    row[0] += 1

    def fee_row(label, key_value, key_vat, unit, settled, terms_key=None, value=None, vat=0, page="", fmt=None, source=""):
        r = row[0]
        if terms_key is not None:
            value, vat, page, source = _fee_value(terms, terms_key, required=terms_key in ("management_fee", "operating_expenses"))
        value = assumptions.fee_rates.get(terms_key, value)
        A.write(f"A{r}", label, f["txt"])
        A.write(f"B{r}", float(value), fmt)
        A.write(f"C{r}", unit, f["note"])
        if key_vat:
            A.write(f"D{r}", vat, f["in_int"])
            ref[key_vat] = f"Assumptions!$D${r}"
        timing = {"board_remuneration": "Year end (p. 17)", "audit_fee": "Assumed at valuation (contract unavailable)",
                  "regulatory_fee": "On request, assumed at valuation", "tadawul_fee": "On request, assumed at valuation",
                  "operating_expenses": "Assumed at valuation", "custody_fee": "Quarterly, assumed quarter end"}
        if terms_key in assumptions.fee_payments:
            timing[terms_key] = "Approved: " + assumptions.fee_payments[terms_key].replace("_", " ")
        if terms_key in assumptions.fee_rates:
            page += " | Amount edited by reviewer"
        A.write(f"E{r}", timing.get(terms_key, "Assumed at valuation" if key_value in ("pm_pct", "pm_min") else settled), f["note"])
        A.set_row(r - 1, 52)
        A.write(f"F{r}", page + (" (OpenAI)" if source == "llm" else ""), f["note"])
        ref[key_value] = f"Assumptions!$B${r}"
        row[0] += 1

    fee_row("Management fee (% a year)", "mgmt_pct", "vat_mgmt", "% of the base, on actual days", "semi-annual, on valuation days",
            "management_fee", fmt=f["in_pct"])
    fee_row("Operating expenses estimate (% a year)", "opex_pct", "vat_opex", "% of the base, on actual days; a ceiling "
            "the document's example charges in full", "semi-annual", "operating_expenses", fmt=f["in_pct"])
    fee_row("Custody fee (SAR a year)", "custody_amt", "vat_custody", "inside the 0.65% estimate", "quarterly", "custody_fee", fmt=f["in_money"])
    fee_row("Auditor fee (SAR a year)", "audit_amt", "vat_audit", "inside the 0.65% estimate", "semi-annual", "audit_fee", fmt=f["in_money"])
    fee_row("Independent board remuneration, maximum (SAR a year)", "board_amt", "vat_board", "inside the 0.65% estimate",
            "year end", "board_remuneration", fmt=f["in_money"])
    fee_row("Regulatory fee (SAR a year)", "reg_amt", "vat_reg", "inside the 0.65% estimate", "semi-annual", "regulatory_fee", fmt=f["in_money"])
    fee_row("Tadawul publishing fee (SAR a year)", "tadawul_amt", "vat_tadawul", "inside the 0.65% estimate", "semi-annual",
            "tadawul_fee", fmt=f["in_money"])
    fee_row("Special-purpose company set-up (SAR, once)", "spv_amt", "vat_spv", "once, on the start date", "immediately",
            "spv_setup_fee", fmt=f["in_money"])
    pct, floor, pm_source = property_terms(terms, assumptions)
    fee_row("Property-management fee: percent of annual rent", "pm_pct", None, "Higher of the rent percentage and the minimum below",
            "semi-annual", value=pct, page=pm_source, fmt=f["in_pct"])
    fee_row("Property-management fee: minimum (SAR a year)", "pm_min", None, "", "semi-annual",
            value=floor, page=pm_source, fmt=f["in_money"])

    section("Switches")
    put("base_mode", "Management and operating base", assumptions.management_fee_base, f["in_txt"],
        "Both rates use the previous close. Choose nav (default) or total_assets (illustration).", "pp. 9, 17–18")
    for key, basis in assumptions.fee_bases.items():
        put(key + "_base", key.replace("_", " ").title() + " basis", basis, f["in_txt"], "Approved override of common base", "Reviewer")
    put("opex_mode", "Operating expenses", assumptions.operating_expenses_mode, f["in_txt"],
        "estimate_cap: the 0.65% in full | known_items_only: only the fixed items listed above", "document p. 10, 17")
    put("include_spv", "Include the set-up cost (1/0)", int(assumptions.include_spv_setup), f["in_int"], "", "assumption")
    put("include_pm", "Include the property-management fee (1/0)", int(assumptions.include_property_management), f["in_int"],
        "Terms p. 17: rented property. Inside the 0.65% estimate; charged on top only with 'known_items_only'", "terms p. 17")
    put("apply_vat", "Charge VAT on fees (1/0)", int(assumptions.apply_vat), f["in_int"],
        "Non-recoverable; the document says fees are 'plus VAT' without a rate", "assumption")
    put("vat_rate", "VAT rate (%)", float(assumptions.vat_rate_pct), f["in_pct"], "Not in the document", "external: VAT authority")
    A.data_validation(ref["base_mode"].split("!")[1].replace("$", ""), {"validate": "list", "source": ["nav", "total_assets"]})
    A.data_validation(ref["opex_mode"].split("!")[1].replace("$", ""),
                      {"validate": "list", "source": ["estimate_cap", "known_items_only"]})
    for k in ("include_spv", "include_pm", "apply_vat"):
        A.data_validation(ref[k].split("!")[1].replace("$", ""), {"validate": "list", "source": ["0", "1"]})

    r = row[0] + 1
    A.merge_range(r - 1, 0, r - 1, 3, "Why each assumption (as built)", f["sec"])
    for i, h in enumerate(["Assumption", "Value at build", "Reason", "Where from"]):
        A.write(r, i, h, f["h"])
    r += 1
    for name, value, reason, where in assumptions.rows():
        A.write(r, 0, name, f["txt"])
        A.write(r, 1, str(value), f["txt"])
        A.set_row(r, 78 if len(reason)>185 else 56)
        A.write(r, 2, reason, f["note"])
        A.write(r, 3, where, f["note"])
        r += 1
    A.freeze_panes(3, 0)

    def a(key):          # absolute reference to an assumption cell
        return ref[key]

    # ------------------------------------------------------------------ Daily (the engine in formulas)
    n = len(result.daily)
    first, last = 2, n + 1
    columns = ["date", "val", "mend", "qend", "base", "rent_x", "rent_p", "rent_c", "rent_r"]
    for line in LINES:
        columns += [f"{line['key']}|x", f"{line['key']}|p", f"{line['key']}|v", f"{line['key']}|s"]
    columns += ["cash", "assets", "psum", "vsum", "liab", "nav", "navpu", "netinc", "check"]
    columns.extend(key + "_base" for key in assumptions.fee_bases)
    col = {k: xl_col_to_name(i) for i, k in enumerate(columns)}
    headers = {"date": "Date", "val": "Valuation day", "mend": "Month end", "qend": "Quarter end",
               "base": "Base (previous day)", "rent_x": "Rent, exact (cum.)", "rent_p": "Rent accrued (cum.)",
               "rent_c": "Rent collected (cum.)", "rent_r": "Rent receivable", "cash": "Cash", "assets": "Total assets",
               "psum": "Fees accrued (cum.)", "vsum": "VAT accrued (cum.)", "liab": "Liabilities", "nav": "NAV",
               "navpu": "NAV per unit", "netinc": "Net income (cum.)", "check": "Check: NAV − (capital + income)"}
    for line in LINES:
        short = line["label"].split(" (")[0]
        headers.update({f"{line['key']}|x": f"{short}: exact", f"{line['key']}|p": f"{short}: accrued (cum.)",
                        f"{line['key']}|v": f"{short}: VAT (cum.)", f"{line['key']}|s": f"{short}: paid (cum.)"})
    headers.update({key + "_base": key.replace("_", " ") + " base" for key in assumptions.fee_bases})
    for i, k in enumerate(columns):
        daily.write(0, i, headers[k], f["h"])
    daily.set_row(0, 48)
    daily.set_column(0, 0, 12)
    daily.set_column(1, len(columns) - 1, 15)
    daily.freeze_panes(1, 1)

    paid_cols = [col[f"{l['key']}|s"] for l in LINES]
    post_cols = [col[f"{l['key']}|p"] for l in LINES]
    vat_cols = [col[f"{l['key']}|v"] for l in LINES]
    for r in range(first, last + 1):
        p = r - 1
        daily.formula(f"{col['date']}{r}", f"={a('start')}" if r == first else f"={col['date']}{p}+1", f["date"])
        daily.formula(f"{col['val']}{r}", f"=IF(OR({col['date']}{r}={a('val1')},{col['date']}{r}={a('val2')}),1,0)")
        daily.formula(f"{col['mend']}{r}", f"=IF(OR(MONTH({col['date']}{r}+1)<>MONTH({col['date']}{r}),{col['date']}{r}={a('end')}),1,0)")
        daily.formula(f"{col['qend']}{r}", f"=IF(AND(MONTH({col['date']}{r}+1)<>MONTH({col['date']}{r}),MOD(MONTH({col['date']}{r}),3)=0),1,0)")
        daily.formula(f"{col['base']}{r}", f"={a('fund_size')}" if r == first else
                      f"=IF({a('base_mode')}=\"nav\",{col['nav']}{p},{col['assets']}{p})", f["money"])
        step = f"{a('property')}*{a('yield')}/100/{a('dc')}"
        daily.formula(f"{col['rent_x']}{r}", f"={step}" if r == first else f"={col['rent_x']}{p}+{step}", f["money"])
        daily.formula(f"{col['rent_p']}{r}", f"=ROUND({col['rent_x']}{r},2)", f["money"])
        daily.formula(f"{col['rent_c']}{r}", f"=IF({col['mend']}{r}=1,{col['rent_p']}{r},{'0' if r == first else col['rent_c'] + str(p)})", f["money"])
        daily.formula(f"{col['rent_r']}{r}", f"={col['rent_p']}{r}-{col['rent_c']}{r}", f["money"])
        for line in LINES:
            k = line["key"]
            on = line["on"].format(**{x: a(x) for x in ("opex_mode", "include_spv", "include_pm")})
            base_key = k + "_base" if k in assumptions.fee_bases else "base"
            base = f"{col[base_key]}{r}"
            if k in assumptions.fee_bases:
                daily.formula(base, f"={a('fund_size')}" if r == first else
                              f'=IF({a(base_key)}="nav",{col["nav"]}{p},{col["assets"]}{p})', f["money"])
            if line["kind"] == "percent":
                amount = f"{on}*{base}*{a(line['value'])}/100/{a('dc')}"
            elif line["kind"] == "fixed":
                amount = f"{on}*{a(line['value'])}/{a('dc')}"
            elif line["kind"] == "once":
                amount = f"{on}*IF({col['date']}{r}={a('start')},{a(line['value'])},0)"
            else:
                amount = f"{on}*MAX({a('property')}*{a('yield')}/100*{a('pm_pct')}/100,{a('pm_min')})/{a('dc')}"
            x, pc, v, s = (col[f"{k}|{c}"] for c in "xpvs")
            daily.formula(f"{x}{r}", f"={amount}" if r == first else f"={x}{p}+{amount}", f["money"])
            daily.formula(f"{pc}{r}", f"=ROUND({x}{r},2)", f["money"])
            daily.formula(f"{v}{r}", f"=IF(AND({a('apply_vat')}=1,{a(line['vat'])}=1),ROUND({pc}{r}*{a('vat_rate')}/100,2),0)"
                          if line["vat"] else "=0", f["money"])
            due = {"valuation": f"${col['val']}{r}=1", "quarter_end": f"${col['qend']}{r}=1",
                   "year_end": f"AND(MONTH(A{r})=12,DAY(A{r})=31)"}.get(assumptions.fee_payments.get(k, SETTLE[k]))
            if due is None:
                daily.formula(f"{s}{r}", f"={pc}{r}+{v}{r}", f["money"])
            else:
                daily.formula(f"{s}{r}", f"=IF({due},{pc}{r}+{v}{r},{'0' if r == first else s + str(p)})", f["money"])
        paid = "+".join(f"{c}{r}" for c in paid_cols)
        daily.formula(f"{col['cash']}{r}", f"={a('fund_size')}-{a('property')}+{col['rent_c']}{r}-({paid})", f["money"])
        daily.formula(f"{col['assets']}{r}", f"={col['cash']}{r}+{col['rent_r']}{r}+{a('property')}", f["money"])
        daily.formula(f"{col['psum']}{r}", "=" + "+".join(f"{c}{r}" for c in post_cols), f["money"])
        daily.formula(f"{col['vsum']}{r}", "=" + "+".join(f"{c}{r}" for c in vat_cols), f["money"])
        daily.formula(f"{col['liab']}{r}", f"={col['psum']}{r}+{col['vsum']}{r}-({paid})", f["money"])
        daily.formula(f"{col['nav']}{r}", f"={col['assets']}{r}-{col['liab']}{r}", f["money"])
        daily.formula(f"{col['navpu']}{r}", f"=ROUND({col['nav']}{r}/{a('units')},4)", f["navcol"])
        daily.formula(f"{col['netinc']}{r}", f"={col['rent_p']}{r}-{col['psum']}{r}-{col['vsum']}{r}", f["money"])
        daily.formula(f"{col['check']}{r}", f"=ROUND({col['nav']}{r}-({a('fund_size')}+{col['netinc']}{r}),2)", f["money"])

    def cum(column: str, date_ref: str) -> str:
        """The value of a Daily column on a date."""
        return (f"INDEX(Daily!${col[column]}${first}:${col[column]}${last},"
                f"MATCH({date_ref},Daily!$A${first}:$A${last},0))")

    # ------------------------------------------------------------------ Fees
    fees_ws.set_column("A:A", 9)
    fees_ws.set_column("B:B", 52)
    fees_ws.set_column("C:C", 18)
    fees_ws.set_column("D:D", 52)
    fees_ws.set_column("E:E", 20)
    fees_ws.set_column("F:J", 17)
    intro(fees_ws, "How each fee is calculated, period by period",
          "Periods run between valuation days. Amounts are summed from Daily. The average base is the mean of the "
          "previous day's closing balance over the period.")
    for i, h in enumerate(["Period", "From", "To", "Days"]):
        fees_ws.write(3, i, h, f["h"])
    period_cells = []
    bounds = [(f"={a('start')}", f"={a('val1')}"), (f"={a('val1')}+1", f"={a('val2')}"), (f"={a('val2')}+1", f"={a('end')}")]
    for i, (s_, e_) in enumerate(bounds):
        r = 5 + i
        fees_ws.write(f"A{r}", i + 1)
        fees_ws.formula(f"B{r}", s_, f["date"])
        fees_ws.formula(f"C{r}", e_, f["date"])
        fees_ws.formula(f"D{r}", f"=C{r}-B{r}+1", f["int"])
        period_cells.append((f"Fees!$B${r}", f"Fees!$C${r}", f"Fees!$D${r}"))
    head = 10
    for i, h in enumerate(["Period", "Fee", "Switch", "How it is calculated", "Terms source", "Days", "Average base (SAR)",
                           "Fee accrued (SAR)", "VAT (SAR)", "Total (SAR)"]):
        fees_ws.write(head - 1, i, h, f["h"])
    fees_ws.freeze_panes(2, 0)
    fee_cell: dict[tuple[int, str], int] = {}
    r = head + 1
    for pi, (start_c, end_c, days_c) in enumerate(period_cells):
        first_row_of_period = r
        for line in LINES:
            k = line["key"]
            on = line["on"].format(**{x: a(x) for x in ("opex_mode", "include_spv", "include_pm")})
            _, _, page, src = _fee_value(terms, k) if k != "property_management_fee" else (0, 0, pm_source, "")
            fees_ws.write(f"A{r}", pi + 1)
            fees_ws.write(f"B{r}", line["label"], f["txt"])
            fees_ws.formula(f"C{r}", f'=IF({on}=1,"on","off")')
            fees_ws.write(f"D{r}", line["how"], f["note"])
            fees_ws.write(f"E{r}", page, f["note"])
            fees_ws.formula(f"F{r}", f"={days_c}", f["int"])
            if line["kind"] == "percent":
                base_col = col.get(k + "_base", col["base"])
                fees_ws.formula(f"G{r}", f"=SUMPRODUCT((Daily!$A${first}:$A${last}>={start_c})*(Daily!$A${first}:$A${last}<={end_c})"
                                         f"*Daily!${base_col}${first}:${base_col}${last})/{days_c}", f["money"])
            prev_end = None if pi == 0 else period_cells[pi - 1][1]
            for target, column in (("H", f"{k}|p"), ("I", f"{k}|v")):
                expr = cum(column, end_c) + ("" if prev_end is None else f"-{cum(column, prev_end)}")
                fees_ws.formula(f"{target}{r}", f"={expr}", f["money"])
            fees_ws.formula(f"J{r}", f"=H{r}+I{r}", f["money"])
            fee_cell[(pi, k)] = r
            r += 1
        # the fixed items inside the 0.65% estimate (memo), and what is left of the estimate
        memo_rows = []
        for k in KNOWN_ITEMS:
            line = next(l for l in LINES if l["key"] == k)
            fees_ws.write(f"A{r}", pi + 1)
            fees_ws.write(f"B{r}", "   of which, inside the estimate: " + line["label"].split(" (")[0], f["note"])
            fees_ws.formula(f"C{r}", f'=IF({a("opex_mode")}="estimate_cap","memo","–")')
            fees_ws.write(f"D{r}", "annual amount × days ÷ day count (shown, not charged on top)", f["note"])
            fees_ws.formula(f"F{r}", f"={days_c}", f["int"])
            fees_ws.formula(f"H{r}", f'=IF({a("opex_mode")}="estimate_cap",ROUND({a(line["value"])}*{days_c}/{a("dc")},2),0)', f["money"])
            memo_rows.append(r)
            r += 1
        fees_ws.write(f"A{r}", pi + 1)
        fees_ws.write(f"B{r}", "   of which, inside the estimate: Property-management fee", f["note"])
        fees_ws.formula(f"C{r}", f'=IF(AND({a("include_pm")}=1,{a("opex_mode")}="estimate_cap"),"memo","–")')
        fees_ws.write(f"D{r}", "higher of % of annual rent and the minimum × days ÷ day count (inside the estimate)", f["note"])
        fees_ws.formula(f"F{r}", f"={days_c}", f["int"])
        fees_ws.formula(f"H{r}", f'=IF(AND({a("include_pm")}=1,{a("opex_mode")}="estimate_cap"),ROUND(MAX({a("property")}*{a("yield")}/100*{a("pm_pct")}/100,{a("pm_min")})*{days_c}/{a("dc")},2),0)', f["money"])
        memo_rows.append(r)
        r += 1
        fees_ws.write(f"A{r}", pi + 1)
        fees_ws.write(f"B{r}", "   of which, the rest of the estimate (other operating expenses)", f["note"])
        fees_ws.formula(f"C{r}", f'=IF({a("opex_mode")}="estimate_cap","memo","–")')
        fees_ws.formula(f"F{r}", f"={days_c}", f["int"])
        opex_r = fee_cell[(pi, "operating_expenses")]
        fees_ws.formula(f"H{r}", f'=IF({a("opex_mode")}="estimate_cap",H{opex_r}-SUM(H{memo_rows[0]}:H{memo_rows[-1]}),0)', f["money"])
        fee_cell[(pi, "balance")] = r
        r += 1
        fees_ws.write(f"A{r}", pi + 1)
        fees_ws.write(f"B{r}", "Total charged in the period (the memo rows are not added)", f["bold"])
        fees_ws.formula(f"H{r}", f"=SUM(H{first_row_of_period}:H{first_row_of_period + len(LINES) - 1})", f["money_b"])
        fees_ws.formula(f"I{r}", f"=SUM(I{first_row_of_period}:I{first_row_of_period + len(LINES) - 1})", f["money_b"])
        fees_ws.formula(f"J{r}", f"=H{r}+I{r}", f["money_b"])
        fee_cell[(pi, "total")] = r
        r += 2

    # ------------------------------------------------------------------ Income statement
    inc.set_column("A:A", 54)
    inc.set_column("B:E", 20)
    intro(inc, "Income statement",
          "Amounts in SAR. Periods end on the valuation dates and at the end of the reporting period.", "A2:E2")
    inc.write("A4", "Period", f["h"])
    inc.write("A5", "From", f["h"])
    inc.write("A6", "To", f["h"])
    for i in range(3):
        c = "BCD"[i]
        inc.write(f"{c}4", f"Period {i + 1}", f["h"])
        inc.formula(f"{c}5", f"={period_cells[i][0]}", f["date_h"])
        inc.formula(f"{c}6", f"={period_cells[i][1]}", f["date_h"])
    inc.write("E4", "Year", f["h"])
    inc.write("E5", "", f["h"])
    inc.write("E6", "", f["h"])
    inc.write("A8", "Income", f["sec"])
    rent_r = 9
    inc.write(f"A{rent_r}", "Rental income (إيراد الإيجار)")
    for i in range(3):
        c = "BCD"[i]
        end_c = period_cells[i][1]
        prev = "" if i == 0 else f"-{cum('rent_p', period_cells[i - 1][1])}"
        inc.formula(f"{c}{rent_r}", f"={cum('rent_p', end_c)}{prev}", f["money"])
    inc.formula(f"E{rent_r}", f"=SUM(B{rent_r}:D{rent_r})", f["money"])
    inc.write("A11", "Expenses", f["sec"])
    expense_rows = []
    r = 12
    for line in LINES:
        inc.write(f"A{r}", line["label"])
        for i in range(3):
            inc.formula(f"{'BCD'[i]}{r}", f"=Fees!H{fee_cell[(i, line['key'])]}", f["money"])
        inc.formula(f"E{r}", f"=SUM(B{r}:D{r})", f["money"])
        expense_rows.append(r)
        r += 1
    inc.write(f"A{r}", "Total expenses before VAT", f["bold"])
    for c in "BCDE":
        inc.formula(f"{c}{r}", f"=SUM({c}{expense_rows[0]}:{c}{expense_rows[-1]})", f["money_b"])
    total_exp = r
    r += 1
    inc.write(f"A{r}", "VAT on fees (non-recoverable)")
    for i in range(3):
        inc.formula(f"{'BCD'[i]}{r}", f"=Fees!I{fee_cell[(i, 'total')]}", f["money"])
    inc.formula(f"E{r}", f"=SUM(B{r}:D{r})", f["money"])
    vat_r = r
    r += 2
    inc.write(f"A{r}", "Net income for the period (صافي الدخل)", f["bold"])
    for c in "BCDE":
        inc.formula(f"{c}{r}", f"={c}{rent_r}-{c}{total_exp}-{c}{vat_r}", f["money_b"])
    net_r = r
    r += 2
    inc.write(f"A{r}", "Check: net income equals the change in the Daily net-income column")
    for i in range(3):
        end_c = period_cells[i][1]
        prev = "" if i == 0 else f"-{cum('netinc', period_cells[i - 1][1])}"
        inc.formula(f"{'BCD'[i]}{r}", f"=ROUND({'BCD'[i]}{net_r}-({cum('netinc', end_c)}{prev}),2)", f["money"])
    income_check_r = r

    # ------------------------------------------------------------------ Balance sheet
    bal.set_column("A:A", 56)
    bal.set_column("B:D", 22)
    intro(bal, "Balance sheet and NAV per unit",
          "Amounts in SAR. The columns show the two valuation dates and the end of the reporting period.")
    bal.write("A4", "Date", f["h"])
    dates = [a("val1"), a("val2"), a("end")]
    for i, dref in enumerate(dates):
        bal.formula(f"{'BCD'[i]}4", f"={dref}", f["date_h"])

    def brow(r_, label, column=None, expr=None, fmt=None, bold=False):
        bal.write(f"A{r_}", label, f["bold"] if bold else None)
        for i in range(3):
            c = "BCD"[i]
            bal.formula(f"{c}{r_}", "=" + (expr(c) if expr else cum(column, f"{c}$4")), fmt or f["money"])

    bal.write("A5", "Assets (الأصول)", f["sec"])
    brow(6, "Cash (النقد)", "cash")
    brow(7, "Rent receivable (إيجار مستحق)", "rent_r")
    brow(8, "Investment property, at cost (عقارات)", expr=lambda c: a("property"))
    brow(9, "Total assets", expr=lambda c: f"SUM({c}6:{c}8)", fmt=f["money_b"], bold=True)
    bal.write("A10", "Liabilities (الالتزامات)", f["sec"])
    brow(11, "Accrued fees and VAT payable (رسوم مستحقة)", "liab")
    brow(12, "Total liabilities", expr=lambda c: f"{c}11", fmt=f["money_b"], bold=True)
    bal.write("A13", "Net assets (NAV) and unit price", f["sec"])
    brow(14, "NAV: total assets − total liabilities (صافي قيمة الأصول)", expr=lambda c: f"{c}9-{c}12", fmt=f["money_b"], bold=True)
    brow(15, "   Unitholders' capital", expr=lambda c: a("fund_size"))
    brow(16, "   Retained earnings (income since the start)", "netinc")
    brow(17, "Units outstanding", expr=lambda c: a("units"), fmt=f["int"])
    brow(18, "NAV per unit (صافي قيمة الوحدة)", expr=lambda c: f"ROUND({c}14/{c}17,4)", fmt=f["nav"], bold=True)
    bal.write("A20", "Checks", f["sec"])
    brow(21, "Assets − liabilities − NAV (must be 0)", expr=lambda c: f"ROUND({c}9-{c}12-{c}14,2)")
    brow(22, "NAV − (capital + retained earnings) (must be 0)", expr=lambda c: f"ROUND({c}14-{c}15-{c}16,2)")
    brow(23, "Units × NAV per unit − NAV (rounding to 4 decimals only)", expr=lambda c: f"ROUND({c}17*{c}18-{c}14,2)")
    bal.write("A24", "Status", f["bold"])
    bal.formula("B24", '=IF(AND(B21=0,C21=0,D21=0,B22=0,C22=0,D22=0,ABS(B23)<=B17*0.00005+0.01,ABS(C23)<=C17*0.00005+0.01,ABS(D23)<=D17*0.00005+0.01,'
                       f"ABS('Income Statement'!B{income_check_r})<0.05,ABS('Income Statement'!C{income_check_r})<0.05,"
                       f"ABS('Income Statement'!D{income_check_r})<0.05),\"ALL CHECKS PASS\",\"CHECK FAILED\")", f["bold"])
    bal.conditional_format("B24", {"type": "text", "criteria": "containing", "value": "PASS", "format": f["ok"]})
    bal.conditional_format("B24", {"type": "text", "criteria": "containing", "value": "FAILED", "format": f["bad"]})
    bal.freeze_panes(4, 1)

    # ------------------------------------------------------------------ Journal
    jr.set_column("A:A", 9)
    jr.set_column("B:B", 12)
    jr.set_column("C:C", 52)
    jr.set_column("D:D", 38)
    jr.set_column("E:F", 18)
    intro(jr, "Journal: the entries behind the statements, summed for each period",
          "Every entry has equal debits and credits. Amounts follow the Daily sheet and the switches.")
    r = 4
    journal_checks = []
    for pi in range(3):
        start_c, end_c, _ = period_cells[pi]
        prev_end = None if pi == 0 else period_cells[pi - 1][1]
        jr.merge_range(r - 1, 0, r - 1, 5, "", f["sec"])
        jr.formula(f"A{r}", f'="Period {pi + 1}:  "&TEXT({start_c},"yyyy-mm-dd")&"  to  "&TEXT({end_c},"yyyy-mm-dd")', f["sec"])
        r += 1
        for i, h in enumerate(["Period", "Date", "Entry", "Account", "Debit", "Credit"]):
            jr.write(r - 1, i, h, f["h"])
        r += 1
        top = r

        def entry(memo, legs):
            nonlocal r
            for account, debit, credit in legs:
                jr.write(f"A{r}", pi + 1)
                jr.formula(f"B{r}", f"={end_c}", f["date"])
                jr.write(f"C{r}", memo, f["txt"])
                jr.write(f"D{r}", account)
                jr.formula(f"E{r}", f"={debit}" if debit else "=0", f["money"])
                jr.formula(f"F{r}", f"={credit}" if credit else "=0", f["money"])
                r += 1

        def diff(column):
            return cum(column, end_c) + ("" if prev_end is None else f"-{cum(column, prev_end)}")

        if pi == 0:
            entry("Units issued, cash received", [("Cash", a("fund_size"), None), ("Unitholders' capital", None, a("fund_size"))])
            entry("Investment property purchased", [("Investment property", a("property"), None), ("Cash", None, a("property"))])
        entry("Rent accrued", [("Rent receivable", f"({diff('rent_p')})", None), ("Rental income", None, f"({diff('rent_p')})")])
        entry("Rent collected at month ends", [("Cash", f"({diff('rent_c')})", None), ("Rent receivable", None, f"({diff('rent_c')})")])
        for line in LINES:
            k = line["key"]
            fee, vat = f"({diff(k + '|p')})", f"({diff(k + '|v')})"
            paid = f"({diff(k + '|s')})"
            name = line["label"].split(" (")[0]
            entry(f"{name}: accrued", [(f"Expense: {name}", fee, None), ("Expense: VAT on fees", vat, None),
                                       ("Accrued fees and VAT payable", None, f"({fee}+{vat})")])
            entry(f"{name}: paid", [("Accrued fees and VAT payable", paid, None), ("Cash", None, paid)])
        jr.write(f"C{r}", "Totals and check (debit − credit must be 0)", f["bold"])
        jr.formula(f"E{r}", f"=SUM(E{top}:E{r - 1})", f["money_b"])
        jr.formula(f"F{r}", f"=SUM(F{top}:F{r - 1})", f["money_b"])
        jr.formula(f"D{r}", f"=ROUND(E{r}-F{r},2)", f["money_b"])
        journal_checks.append(f"D{r}")
        r += 3


    # ------------------------------------------------------------------ Invoices (optional)
    invoice_total_row = None
    if invoices:
        FIXED = {"custody_fee": ("custody_amt", "vat_custody"), "audit_fee": ("audit_amt", "vat_audit"),
                 "board_remuneration": ("board_amt", "vat_board"), "regulatory_fee": ("reg_amt", "vat_reg"),
                 "tadawul_fee": ("tadawul_amt", "vat_tadawul")}
        for col_, width in zip("ABCDEFGHIJKLMNOPQRS", (4, 34, 16, 12, 12, 12, 14, 12, 14, 36, 11, 7, 14, 13, 13, 13, 9, 13, 80)):
            inv_ws.set_column(f"{col_}:{col_}", width)
        intro(inv_ws, "Invoices the agent read, checked against the Terms",
              "Review only. Currency is shown beside the invoice index. Notes describe the original check. No entries are posted.",
              "A2:G2")
        heads = ["# / Currency", "Vendor", "Invoice no", "Date", "Service from", "Service to", "Net (invoice)", "VAT (invoice)", "Total (invoice)",
                 "Matched fee in the Terms", "Check", "Days", "Expected net", "Expected VAT", "Difference, net", "Difference, VAT",
                 "VAT rate", "NAV per unit, if booked", "Notes and treatment"]
        for i, h in enumerate(heads):
            inv_ws.write(3, i, h, f["h"])
        inv_ws.set_column("A:A", 14)

        inv_ws.set_row(3, 34)
        first_row = 5
        for i, rv in enumerate(invoices):
            r = first_row + i
            inv = rv.invoice
            inv_ws.set_row(r - 1, 100)
            inv_ws.write(f"B{r}", inv.vendor, f["txt"])
            inv_ws.write(f"A{r}", f"{i + 1} {inv.currency or '?'}", f["txt"])
            inv_ws.write(f"C{r}", inv.number or "")
            for col_, d_ in (("D", inv.date), ("E", inv.period_start), ("F", inv.period_end)):
                if d_:
                    inv_ws.write_datetime(f"{col_}{r}", _dt(d_), f["date"])
            for col_, v_ in (("G", inv.net), ("H", inv.vat), ("I", inv.total)):
                if v_ is not None:
                    inv_ws.write_number(f"{col_}{r}", float(v_), f["money"])
            inv_ws.write(f"J{r}", rv.fee_label or ("Review required" if rv.status == "incomplete" else "No direct fee match"), f["txt"])
            if rv.expected_net is not None:
                if inv.period_start and inv.period_end:
                    inv_ws.formula(f"L{r}", f"=F{r}-E{r}+1", f["int"])
                if rv.fee_key in FIXED and inv.period_start and inv.period_end:
                    amount_key, vat_key = FIXED[rv.fee_key]
                    inv_ws.formula(f"M{r}", f"=ROUND({a(amount_key)}*L{r}/{a('dc')},2)", f["money"])
                    inv_ws.formula(f"N{r}", f"=IF(AND({a('apply_vat')}=1,{a(vat_key)}=1),ROUND(M{r}*{a('vat_rate')}/100,2),0)", f["money"])
                else:
                    inv_ws.write_number(f"M{r}", float(rv.expected_net), f["money"])
                    inv_ws.write_number(f"N{r}", float(rv.expected_vat or 0), f["money"])
                inv_ws.formula(f"O{r}", f"=G{r}-M{r}", f["money"])
                inv_ws.formula(f"P{r}", f"=H{r}-N{r}", f["money"])
                inv_ws.formula(f"Q{r}", f"=IF(G{r}>0,H{r}/G{r},0)", wb.add_format({"num_format": "0.0%"}))
                inv_ws.formula(f"K{r}", excel_match(r, a("vat_rate")))
                inside = f'IF({a("opex_mode")}="estimate_cap",0,-(O{r}+P{r})/{a("units")})'
                inv_ws.formula(f"R{r}", "=" + (inside if rv.fee_key in INSIDE_THE_ESTIMATE else f"-(O{r}+P{r})/{a('units')}"), wb.add_format({"num_format": "0.000000"}))
            else:
                inv_ws.write(f"K{r}", rv.status)
            inv_ws.write(f"S{r}", " ".join(rv.notes + ([rv.treatment] if rv.treatment else [])), f["note"])
        last_row = first_row + len(invoices) - 1
        invoice_total_row = last_row + 1
        inv_ws.write(f"B{invoice_total_row}", "Total", f["bold"])
        for col_ in "OP":
            inv_ws.formula(f"{col_}{invoice_total_row}", f"=SUM({col_}{first_row}:{col_}{last_row})", f["money_b"])
        inv_ws.formula(f"R{invoice_total_row}", f"=SUM(R{first_row}:R{last_row})", wb.add_format({"num_format": "0.000000", "bold": True, "top": 1}))

        # the proposed entries, one block per matched invoice
        r = invoice_total_row + 3
        inv_ws.merge_range(r - 1, 0, r - 1, 18, "Suggested entries (accrual basis): release the accrual already carried, book the invoice, true up the difference", f["sec"])
        r += 1
        for col_, h in (("B", "Invoice"), ("J", "Account"), ("M", "Debit"), ("N", "Credit"), ("O", "Check")):
            inv_ws.write(f"{col_}{r}", h, f["h"])
        r += 1
        for i, rv in enumerate(invoices):
            if rv.expected_net is None:
                continue
            row_ = first_row + i
            top = r
            fee_name = rv.fee_label.split(" (")[0] if rv.fee_label else "fee"
            legs = [("Accrued fees and VAT payable", f"=M{row_}+N{row_}", "=0"),
                    (f"Expense: {fee_name} (true-up)", f"=MAX(O{row_},0)", f"=MAX(-O{row_},0)"),
                    ("Expense: VAT on fees (true-up)", f"=MAX(P{row_},0)", f"=MAX(-P{row_},0)"),
                    ("Accounts payable (vendors)", "=0", f"=I{row_}")]
            for account, dr, cr in legs:
                inv_ws.write(f"B{r}", f"#{i + 1} {rv.invoice.number or ''}", f["txt"])
                inv_ws.write(f"J{r}", account)
                inv_ws.formula(f"M{r}", dr, f["money"])
                inv_ws.formula(f"N{r}", cr, f["money"])
                r += 1
            inv_ws.write(f"J{r}", "Debit minus credit (must be 0)", f["note"])
            inv_ws.formula(f"O{r}", f"=ROUND(SUM(M{top}:M{r - 1})-SUM(N{top}:N{r - 1}),2)", f["money"])
            r += 1
            inv_ws.write(f"B{r}", f"#{i + 1} when paid", f["txt"])
            inv_ws.write(f"J{r}", "Accounts payable (vendors)")
            inv_ws.formula(f"M{r}", f"=I{row_}", f["money"])
            inv_ws.write(f"N{r}", 0, f["money"])
            r += 1
            inv_ws.write(f"J{r}", "Cash")
            inv_ws.write(f"M{r}", 0, f["money"])
            inv_ws.formula(f"N{r}", f"=I{row_}", f["money"])
            r += 2
        inv_ws.freeze_panes(4, 3)

    # ------------------------------------------------------------------ Terms (what the agent read)
    terms_ws.set_column("A:A", 30)
    terms_ws.set_column("B:B", 52)
    terms_ws.set_column("C:C", 22)
    terms_ws.set_column("D:D", 26)
    terms_ws.set_column("E:E", 12)
    terms_ws.set_column("F:F", 70)
    terms_ws.set_column("G:G", 23)
    terms_ws.set_column("H:H", 16)
    intro(terms_ws, "What the agent read from the Terms and Conditions",
          "Read by identifies the extraction source. Where available, the page and quote support the value.")
    for i, h in enumerate(["Group", "Item", "Value", "Basis / frequency", "Page", "Quote (Arabic)", "Read by", "Rules vs model"]):
        terms_ws.write(3, i, h, f["h"])
    r = 5

    def trow(group, item, value, basis="", pages="", quote="", source="", agree="", vfmt=None):
        nonlocal r
        if len(basis) > 62:
            terms_ws.set_row(r - 1, 76)
        terms_ws.write(r - 1, 0, group, f["txt"])
        terms_ws.write(r - 1, 1, item, f["txt"])
        terms_ws.write(r - 1, 2, value, vfmt or f["txt"])
        terms_ws.write(r - 1, 3, basis, f["note"])
        terms_ws.write(r - 1, 4, pages, f["note"])
        terms_ws.write(r - 1, 5, quote, f["ar"])
        source_label = {"deterministic": "Deterministic parsing", "llm": "OpenAI"}.get(source, source)
        terms_ws.write(r - 1, 6, source_label, f["note"])
        terms_ws.write(r - 1, 7, agree, f["note"])
        r += 1

    trow("Fund", "Name", terms.fund_name_en or "")
    trow("Fund", "Currency", terms.currency or "")
    trow("Fund", "Initial unit price (SAR)", float(terms.initial_unit_price or 0), vfmt=f["money"])
    trow("Fund", "Day count", terms.day_count or 0, "actual days ÷ this", vfmt=f["int"])
    if terms.valuation:
        v = terms.valuation
        trow("Valuation", "Frequency", v.frequency.replace("_", "-"), f"months {v.months}", ", ".join(str(e.page) for e in v.evidence),
             v.evidence[0].quote if v.evidence else "", v.source, terms.agreement.get("valuation", ""))
        trow("Valuation", "Valuation day", v.occurrence if v.weekday == "unknown" else f"{v.occurrence} {v.weekday}", v.if_not_business_day.replace("_", " "),
             ", ".join(str(e.page) for e in v.evidence), v.evidence[0].quote if v.evidence else "", v.source)
    for fee in terms.fees:
        unit = "%" if fee.kind != "fixed_amount" else " SAR"
        value = f"{fee.value}{'–' + str(fee.value_max) if fee.value_max is not None else ''}{unit}"
        basis = f"{fee.period.replace('_', ' ')}; paid {fee.paid_frequency.replace('_', '-')}; base {fee.basis.replace('_', ' ')}"
        if fee.minimum_sar is not None:
            value += f" (min SAR {fee.minimum_sar:,})"
        if fee.accrual_frequency != "unknown":
            basis += "; accrued " + fee.accrual_frequency.replace("_", "-")
        if fee.payment_terms:
            basis += "; " + fee.payment_terms
        if fee.vat_applies:
            basis += "; plus VAT"
        pages = ", ".join(str(p) for p in sorted({e.page for e in fee.evidence}))
        quote = fee.evidence[0].quote if fee.evidence else ""
        trow("Fee", fee.name_en + (f" ({fee.name_ar})" if fee.name_ar else ""), value, basis, pages, quote, fee.source,
             terms.agreement.get(fee.key, ""))
    for t in terms.redemption_tiers:
        trow("Redemption fee", t.label, f"{t.percent}%", "of the redeemed units' NAV; paid to the fund",
             ", ".join(str(e.page) for e in t.evidence), t.evidence[0].quote if t.evidence else "", t.source)
    for ref_id, changes in assumptions.row_edits.items():
        group, index = ref_id.split(":")
        record = (terms.fees if group == "fee" else terms.redemption_tiers)[int(index)]
        name = record.name_en if group == "fee" else record.label
        pages = ", ".join(str(e.page) for e in record.evidence)
        for field_name, approved in changes.items():
            trow("Reviewer edit", name, str(approved), field_name, pages, "", "Reviewer")
    if terms.worked_example:
        r += 1
        terms_ws.merge_range(r - 1, 0, r - 1, 7, "Published example (pp. 17–18) • Total assets, independent of the case switch", f["sec"])
        r += 1
        w = terms.worked_example
        terms_ws.write(r - 1, 6, "OpenAI" if w.source == "llm" else "Rules", f["note"])
        terms_ws.write(r - 1, 1, "Total assets", f["txt"]); terms_ws.write(r - 1, 2, float(w.total_assets), f["money"]); r += 1
        terms_ws.write(r - 1, 1, "Management fee, as printed", f["txt"]); terms_ws.write(r - 1, 2, float(w.management_fee), f["money"])
        terms_ws.formula(f"D{r}", f"=ROUND(C{r - 1}*{w.management_fee_rate_percent}/100,2)", f["money"])
        terms_ws.formula(f"E{r}", f'=IF(ABS(D{r}-C{r})<0.01,"match","DIFFERENT")'); r += 1
        terms_ws.write(r - 1, 1, "Other fees and expenses, as printed", f["txt"]); terms_ws.write(r - 1, 2, float(w.other_fees), f["money"])
        terms_ws.formula(f"D{r}", f"=ROUND(C{r - 2}*{w.other_fees_rate_percent}/100,2)", f["money"])
        terms_ws.formula(f"E{r}", f'=IF(ABS(D{r}-C{r})<0.01,"match","DIFFERENT")'); r += 1
        terms_ws.write(r - 1, 1, "NAV, as printed", f["txt"]); terms_ws.write(r - 1, 2, float(w.nav), f["money"])
        terms_ws.formula(f"D{r}", f"=C{r - 3}-D{r - 2}-D{r - 1}", f["money"])
        terms_ws.formula(f"E{r}", f'=IF(ABS(D{r}-C{r})<0.01,"match","DIFFERENT")'); r += 1
        terms_ws.write(r - 1, 3, "column D recomputes from the rates above", f["note"]); r += 1
    r += 1
    terms_ws.merge_range(r - 1, 0, r - 1, 7, "Things the reader could not settle (a person should look)", f["sec"])
    r += 1
    for text in terms.warnings + terms.not_parsed:
        terms_ws.merge_range(r - 1, 0, r - 1, 7, text, f["ar"] if any("؀" <= ch <= "ۿ" for ch in text) else f["txt"])
        terms_ws.set_row(r - 1, 30)
        r += 1
    terms_ws.freeze_panes(4, 2)

    # ------------------------------------------------------------------ Summary
    summary.set_column("A:A", 44)
    summary.set_column("B:D", 22)
    summary.merge_range("A1:D1", "NAV workbook, " + str(fund.start.year), f["title"])
    summary.set_row(0, 26)
    summary.merge_range("A2:D2", "", f["bold"])
    summary.set_row(1, 24)
    summary.formula("A2", f'={a("fund_name")}', f["bold"])
    summary.write("A4", "", f["h"])
    for i, label in enumerate(["Valuation day 1", "Valuation day 2", "End of period"]):
        summary.write(f"{'BCD'[i]}4", label, f["h"])
    summary.write("A5", "Date")
    summary.write("A6", "NAV (SAR)")
    summary.write("A7", "NAV per unit (SAR)", f["bold"])
    for i in range(3):
        c = "BCD"[i]
        summary.formula(f"{c}5", f"='Balance Sheet'!{c}4", f["date"])
        summary.formula(f"{c}6", f"='Balance Sheet'!{c}14", f["money"])
        summary.formula(f"{c}7", f"='Balance Sheet'!{c}18", f["nav"])
    summary.write("A9", "Net income for the year (SAR)")
    summary.formula("B9", f"='Income Statement'!E{net_r}", f["money"])
    summary.write("A10", "Checks")
    summary.formula("B10", "='Balance Sheet'!B24", f["bold"])
    summary.write("A11", "Journal debits equal credits")
    summary.formula("B11", "=IF(AND(" + ",".join(f"Journal!{c}=0" for c in journal_checks) + '),"yes","NO")', f["bold"])
    if invoices:
        summary.write("A12", "Invoices checked; NAV per unit if booked")
        summary.write("B12", f"{len(invoices)} invoices")
        summary.formula("C12", f"=Invoices!R{invoice_total_row}", wb.add_format({"num_format": "0.000000"}))
    summary.conditional_format("B10", {"type": "text", "criteria": "containing", "value": "PASS", "format": f["ok"]})
    summary.conditional_format("B10", {"type": "text", "criteria": "containing", "value": "FAILED", "format": f["bad"]})
    guide = [
        ("Terms", "What the agent read from the Terms and Conditions, with page and quotation."),
        ("Assumptions", "Every input (yellow) and switch, with the reason for each assumption."),
        ("Fees", "How each fee is calculated, period by period: base, rate, days, VAT."),
        ("Income Statement", "Rental income less fees and VAT, by period and for the year."),
        ("Balance Sheet", "Assets, liabilities, NAV and NAV per unit on the valuation days and at period end."),
        ("Journal", "The double-entry behind the statements."),
        ("Daily", "The day-by-day calculation every other sheet reads. Formulas only."),
    ]
    if invoices:
        guide.insert(6, ("Invoices", "Invoices the agent read, checked against the Terms, with the entries it suggests."))
    summary.write("A13", "Sheets", f["sec"])
    summary.write("B13", "", f["sec"])
    for i, (name, text) in enumerate(guide):
        summary.write(13 + i, 0, name, f["bold"])
        summary.merge_range(13 + i, 1, 13 + i, 3, text, f["txt"])
    summary.write("A22", "Limits to keep in mind", f["sec"])
    for i, text in enumerate([
        "The property is held at cost: the case study gives no new valuation, so NAV moves only with rent and fees.",
        "No subscriptions, redemptions, purchases or sales after the start, so redemption, acquisition and performance fees are zero.",
        "VAT is charged as an expense; the document does not state a rate or whether it is recoverable.",
        "Excel works in binary decimals: a figure can differ from the Python engine by one halala in rare cases.",
        "The Daily sheet covers 365 days from the start date.",
    ]):
        summary.merge_range(22 + i, 0, 22 + i, 3, text, f["note"])
        summary.set_row(22 + i, 30)
    summary.activate()
    wb.close()
