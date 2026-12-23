"""Read the Terms and Conditions by rules, with no model.

Saudi public-fund Terms and Conditions follow the CMA template: a fee table in section 9, a summary page near the
front, a valuation section. The rules below find each fee by its label, take the first percent or amount after it,
and record the page and a quote. A fee that appears in several places (the summary, the table, the example) is
read at each place and the places are compared: a disagreement becomes a warning, not a silent choice.

Where the layout is too irregular to read by rules (the developer tables) the item goes to `not_parsed`.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from src.core.models import (
    Evidence, FeeTerm, RedemptionTier, Terms, ValuationTerms, WorkedExample,
)

from .arabic import contains, find_phrase, skeleton, squash

PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*[.:]?\s*%")
PERCENT_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*[.:]?\s*%[^\d%]{0,12}?(\d+(?:\.\d+)?)\s*[.:]?\s*%")
AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*\.?\s*ريال")


@dataclass(frozen=True)
class FeeSpec:
    key: str
    name_en: str
    name_ar: str
    labels: tuple[str, ...]
    kind: str                                   # percent | percent_range | fixed_amount
    window: int = 250                           # how far after the label the value may be
    tail: int = 220                             # how far after the value the wording about it runs
    period: str = "per_year"
    payer: str = "fund"
    default_basis: str = "unknown"
    detect_basis: bool = False
    not_followed_by: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)


SPECS = (
    FeeSpec("subscription_fee", "Subscription fee", "رسوم الاشتراك", ("رسوم الاشتراك",), "percent",
            window=200, period="one_time", payer="unitholder", default_basis="subscription_amount"),
    FeeSpec("management_fee", "Management fee", "رسوم الإدارة", ("رسوم الإدارة",), "percent",
            window=200, tail=300, detect_basis=True, not_followed_by=("العقار",)),
    FeeSpec("operating_expenses", "Administrative, professional and operating expenses (expected ceiling)",
            "النفقات الإدارية والمهنية والتشغيلية والنفقات الأخرى",
            ("الإدارية والمهنية والتشغيلية والنفقات الأخرى",), "percent",
            window=450, default_basis="net_asset_value"),
    FeeSpec("custody_fee", "Custody fee", "مقابل خدمات الحفظ", ("مقابل خدمات الحفظ",), "fixed_amount", window=250),
    FeeSpec("spv_setup_fee", "Special-purpose company set-up cost (holds the fund's assets)",
            "مصاريف تأسيس شركة ذات غرض خاص لحفظ أصول الصندوق", ("لغرض حفظ أصول الصندوق",), "fixed_amount",
            window=150, period="one_time"),
    FeeSpec("spv_additional_setup_fee", "Additional special-purpose company set-up cost",
            "مصاريف تأسيس شركة ذات غرض خاص إضافية", ("ذات غرض خاص إضافية",), "fixed_amount",
            window=150, period="one_time"),
    FeeSpec("audit_fee", "Auditor fee", "رسوم مراجع الحسابات", ("رسوم مراجع الحسابات",), "fixed_amount", window=150),
    FeeSpec("board_remuneration", "Independent board members' remuneration (maximum, all members)",
            "مكافآت أعضاء مجلس الإدارة المستقلين", ("أعضاء مجالس الإدارة المستقلين",), "fixed_amount", window=200),
    FeeSpec("regulatory_fee", "Regulatory fee (Capital Market Authority)", "رسوم رقابية",
            ("رسوم رقابية",), "fixed_amount", window=150),
    FeeSpec("tadawul_fee", "Tadawul information publishing fee", "رسوم نشر المعلومات على موقع تداول",
            ("على موقع تداول",), "fixed_amount", window=150),
    FeeSpec("acquisition_fee", "Developer acquisition fee (property bought from outside the developer group)",
            "رسوم استحواذ", ("رسوم الاستحواذ على عقار جديد", "رسوم استحواذ"), "percent_range",
            window=120, period="per_event", default_basis="purchase_price"),
    FeeSpec("disposal_fee", "Developer property sale fee", "رسوم بيع العقار", ("رسوم بيع العقار",), "percent",
            window=120, period="per_event", default_basis="sale_price"),
)

VAT_PHRASE = "ضريبة القيمة المضافة"
BASIS_PHRASES = (
    ("assets_after_expenses_and_liabilities", "بعد خصم المصاريف الأخرى والالتزامات"),
    ("net_asset_value", "من صافي قيمة أصول الصندوق"),
    ("fund_assets", "من أصول الصندوق"),
)
MONTHS = {skeleton(n): m for n, m in (
    ("يناير", 1), ("فبراير", 2), ("مارس", 3), ("أبريل", 4), ("مايو", 5), ("يونيو", 6), ("يوليو", 7),
    ("أغسطس", 8), ("سبتمبر", 9), ("أكتوبر", 10), ("نوفمبر", 11), ("ديسمبر", 12))}
WEEKDAYS = (("sunday", "أحد"), ("monday", "اثنين"), ("tuesday", "ثلاثاء"), ("wednesday", "أربعاء"),
            ("thursday", "خميس"), ("friday", "جمعة"), ("saturday", "سبت"))
VALUATION_ANCHORS = ("يوم التثمين", "يوم التعامل", "تثمين أصول")

REDEMPTION_TIERS = (
    ("before the end of year 2", "قبل نهاية السنة الثانية"),
    ("year 3", "السنة الثالثة"),
    ("year 4", "السنة الرابعة"),
    ("year 5 and after", "السنة الخامسة وما بعدها"),
)


def _decimal(text: str) -> Decimal:
    return Decimal(text.replace(",", "").rstrip("."))


def _frequency(text: str) -> str:
    for name, phrase in (("quarterly", "ربع سنوي"), ("semi_annual", "نصف سنوي"), ("one_time", "مرة واحدة")):
        if contains(text, phrase):
            return name
    return "annual" if contains(text, "سنوي") else "unknown"


def _value_after(text: str, end: int, window: int, kind: str):
    """The first value of `kind` within `window` characters after `end`: (low, high or None, value end index)."""
    seg = text[end:end + window]
    # A rate is stated in words after its label. A number between the label and the value means a results table
    # ("رسوم الإدارة 76,846 0.12%": last year's amount and its share), which is not a rate.
    clean = lambda m: m is not None and not re.search(r"\d", seg[:m.start()])
    if kind == "fixed_amount":
        m = AMOUNT.search(seg)
        return (_decimal(m.group(1)), None, end + m.end()) if clean(m) else None
    if kind == "percent_range":
        m = PERCENT_RANGE.search(seg)
        if clean(m):
            return _decimal(m.group(1)), _decimal(m.group(2)), end + m.end()
    m = PERCENT.search(seg)
    if clean(m) and Decimal(0) < _decimal(m.group(1)) <= 100:
        return _decimal(m.group(1)), None, end + m.end()
    return None


def _reads_of(pages: list[str], spec: FeeSpec) -> list[dict]:
    reads = []
    seen = set()
    for page_no, text in enumerate(pages, 1):
        for label in spec.labels:
            for start, end in find_phrase(text, label, spec.not_followed_by):
                got = _value_after(text, end, spec.window, spec.kind)
                if not got:
                    continue
                low, high, value_end = got
                if (page_no, low, high) in seen:
                    continue
                seen.add((page_no, low, high))
                wording = text[start:value_end + spec.tail]
                after = text[value_end:value_end + spec.tail]
                basis = spec.default_basis
                if spec.detect_basis:
                    basis = next((b for b, p in BASIS_PHRASES if contains(after, p)), "unknown")
                reads.append({
                    "page": page_no, "low": low, "high": high, "basis": basis,
                    "frequency": _frequency(after), "vat": contains(wording, VAT_PHRASE) or None,
                    "quote": squash(text[start:value_end]),
                })
    return reads


def _fee_from_reads(spec: FeeSpec, reads: list[dict], warnings: list[str]) -> Optional[FeeTerm]:
    if not reads:
        return None
    counts = Counter((r["low"], r["high"]) for r in reads)
    (low, high), _ = counts.most_common(1)[0]
    if len(counts) > 1:
        detail = "; ".join(
            f"{v[0]}{'-' + str(v[1]) if v[1] else ''} on page {', '.join(str(r['page']) for r in reads if (r['low'], r['high']) == v)}"
            for v in counts)
        warnings.append(f"{spec.key}: the document gives different values ({detail}); the most frequent was used.")
    chosen = [r for r in reads if (r["low"], r["high"]) == (low, high)]
    bases = {r["basis"] for r in reads if r["basis"] != "unknown"}
    if spec.detect_basis and len(bases) > 1:
        where = "; ".join(f"{b}: page {', '.join(str(r['page']) for r in reads if r['basis'] == b)}" for b in sorted(bases))
        warnings.append(f"{spec.key}: the document words the base differently ({where}).")
    freq = next((r["frequency"] for r in chosen if r["frequency"] not in ("unknown", "annual")), None) \
        or next((r["frequency"] for r in chosen if r["frequency"] != "unknown"), "unknown")
    basis = next((r["basis"] for r in chosen if r["basis"] != "unknown"), spec.default_basis)
    return FeeTerm(
        key=spec.key, name_en=spec.name_en, name_ar=spec.name_ar, kind=spec.kind, value=low, value_max=high,
        period=spec.period, paid_frequency="one_time" if spec.period == "one_time" else freq, basis=basis,
        payer=spec.payer, vat_applies=True if any(r["vat"] for r in chosen) else None,
        evidence=[Evidence(page=r["page"], quote=r["quote"]) for r in chosen],
    )


def _redemption_tiers(pages: list[str], warnings: list[str]) -> list[RedemptionTier]:
    reads = []
    for page_no, text in enumerate(pages, 1):
        for _, end in find_phrase(text, "رسوم الاسترداد"):
            seg = text[end:end + 900]
            tiers = {}
            for label, phrase in REDEMPTION_TIERS:
                hit = find_phrase(seg, phrase)
                if not hit:
                    continue
                after = seg[hit[0][1]:hit[0][1] + 140]
                m = PERCENT.search(after)
                if m and (not contains(after[:m.start()], "لا يوجد")):
                    tiers[label] = (_decimal(m.group(1)), squash(seg[hit[0][0]:hit[0][1] + m.end()]))
                elif contains(after, "لا يوجد رسوم"):
                    tiers[label] = (Decimal(0), squash(seg[hit[0][0]:hit[0][1] + 40]))
            if len(tiers) >= 3:
                reads.append((page_no, tiers))
    if not reads:
        return []
    by_values = Counter(tuple(sorted((k, v[0]) for k, v in t.items())) for _, t in reads)
    best = by_values.most_common(1)[0][0]
    if len(by_values) > 1:
        warnings.append("redemption_fee: the tiers differ between places in the document; the most frequent was used.")
    chosen = [(p, t) for p, t in reads if tuple(sorted((k, v[0]) for k, v in t.items())) == best]
    out = []
    for label, _ in REDEMPTION_TIERS:
        values = [(p, t[label]) for p, t in chosen if label in t]
        if values:
            out.append(RedemptionTier(label=label, percent=values[0][1][0],
                                      evidence=[Evidence(page=p, quote=v[1]) for p, v in values]))
    return out


def _weekday_in(text: str) -> Optional[str]:
    """The weekday named last in `text`, matched as a whole word ("أحد" would otherwise hit inside "الوحدات")."""
    names = {skeleton(form): name for name, ar in WEEKDAYS for form in (ar, "ال" + ar)}
    for word in reversed(re.findall(r"[ء-ي]+", text)):
        if skeleton(word) in names:
            return names[skeleton(word)]
    return None


def _months_listed(text: str) -> list[int]:
    """The month names listed straight after "من كل شهر" (يونيو وديسمبر), stopping at the first other word."""
    months = []
    for word in re.findall(r"[ء-ي]+", text):
        word = word[1:] if word.startswith("و") and skeleton(word) not in MONTHS else word
        month = MONTHS.get(skeleton(word))
        if month is None:
            break
        months.append(month)
    return sorted(set(months))


def _valuation(pages: list[str], warnings: list[str]) -> Optional[ValuationTerms]:
    found = []
    for page_no, text in enumerate(pages, 1):
        for start, end in find_phrase(text, "من كل شهر"):
            before = text[max(0, start - 160):start]
            if not any(contains(before, a) for a in VALUATION_ANCHORS):
                continue          # e.g. the subscription cut-off dates, which name other months
            weekday = _weekday_in(before[-60:])
            months = _months_listed(text[end:end + 60])
            if contains(text[end:end + 40], "لتقييم"):
                continue          # "of May for the June valuation": a cut-off date, not the valuation day
            if weekday and months:
                page_text = text
                fallback = contains(page_text, "يوم الأربعاء السابق له مباشرة")
                found.append({
                    "page": page_no, "weekday": weekday, "months": months,
                    "occurrence": "last" if contains(before, "آخر يوم") else "unknown",
                    "fallback": fallback, "quote": squash(text[max(0, start - 45):end + 40]),
                    "semi": contains(text, "نصف سنوي (كل ستة شهور)") or contains(text, "نصف سنوي كل ستة"),
                })
    if not found:
        return None
    key = lambda f: (f["weekday"], tuple(f["months"]))      # not "last": one place may only say "the Wednesday of"
    counts = Counter(key(f) for f in found)
    best = counts.most_common(1)[0][0]
    if len(counts) > 1:
        warnings.append("valuation: the document gives different valuation days in different places.")
    chosen = [f for f in found if key(f) == best]
    months = list(best[1])
    freq = "semi_annual" if len(months) == 2 and months[1] - months[0] == 6 else \
        "quarterly" if len(months) == 4 else "annual" if len(months) == 1 else "unknown"
    return ValuationTerms(
        frequency=freq, months=months, weekday=best[0],
        occurrence="last" if any(f["occurrence"] == "last" for f in chosen) else "unknown",
        if_not_business_day="previous_wednesday_that_is_a_business_day" if any(f["fallback"] for f in chosen) else "unknown",
        evidence=[Evidence(page=f["page"], quote=f["quote"]) for f in chosen],
    )


def _worked_example(pages: list[str], warnings: list[str]) -> Optional[WorkedExample]:
    for page_no, text in enumerate(pages, 1):
        for _, end in find_phrase(text, "جدول افتراضي"):
            # the table runs over a page break: take the start of the next page too
            seg = text[end:end + 1800] + "\n" + (pages[page_no][:900] if page_no < len(pages) else "")
            amounts = [_decimal(m.group(1)) for m in AMOUNT.finditer(seg)]
            # fund column then unitholder column: assets, (50,000), fee, (500), other fees, (325), nav, (49,175)
            if len(amounts) < 8:
                continue
            total, fee, other, nav = amounts[0], amounts[2], amounts[4], amounts[6]
            consistent = total - fee - other == nav
            if not consistent:
                warnings.append("worked_example: the document's own example does not add up (assets - fees != NAV).")
            return WorkedExample(
                total_assets=total, management_fee=fee, other_fees=other, nav=nav,
                management_fee_rate_percent=(fee / total * 100).quantize(Decimal("0.0001")),
                other_fees_rate_percent=(other / total * 100).quantize(Decimal("0.0001")),
                arithmetic_consistent=consistent,
                evidence=[Evidence(page=page_no, quote=squash(seg[:160]))],
            )
    return None


def _fund_meta(pages: list[str], terms: Terms) -> None:
    lines = [l.strip() for l in pages[0].splitlines() if l.strip()] if pages else []
    if lines:
        terms.fund_name_ar = lines[0]
    terms.fund_name_en = next((l for l in lines if re.fullmatch(r"[A-Za-z][A-Za-z &.]*Fund", l)), None)
    for page_no, text in enumerate(pages, 1):
        for _, end in find_phrase(text, "عملة الصندوق"):
            if contains(text[end:end + 60], "الريال السعودي"):
                terms.currency = "SAR"
        for _, end in find_phrase(text, "سعر الوحدة عند بدء الصندوق"):
            m = AMOUNT.search(text[end:end + 60])
            if m and terms.initial_unit_price is None:
                terms.initial_unit_price = _decimal(m.group(1))
        if terms.day_count is None:
            m = re.search(r"365\s*يوم", text)
            if m:
                terms.day_count = 365


NOT_PARSED = (
    ("developer_performance_fee", "رسوم أداء المطور", "Developer performance fee: depends on each developer and on the project's internal rate of return (table)."),
    ("property_and_leasing_fees", "وتنطبق على العقارات المؤجرة والمدرة للدخل", "Property-management and leasing fees for rented, income-producing property (table with ranges): applies to this case's property."),
    ("development_fees", "رسوم تطوير العقار", "Property development fees (table)."),
)


def read_terms(pages: list[str]) -> Terms:
    terms = Terms()
    _fund_meta(pages, terms)
    for spec in SPECS:
        fee = _fee_from_reads(spec, _reads_of(pages, spec), terms.warnings)
        if fee:
            terms.fees.append(fee)
    terms.redemption_tiers = _redemption_tiers(pages, terms.warnings)
    terms.valuation = _valuation(pages, terms.warnings)
    terms.worked_example = _worked_example(pages, terms.warnings)
    for _key, phrase, note in NOT_PARSED:
        for page_no, text in enumerate(pages, 1):
            if find_phrase(text, phrase):
                terms.not_parsed.append(f"{note} (page {page_no})")
                break
    return terms
