"""Dates: valuation days, business days, month and quarter ends. No model, no guessing."""
import re
from datetime import date, datetime, timedelta
from typing import Iterable

from src.core.models import ValuationTerms

WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
SAUDI_WEEKEND = (4, 5)          # Friday and Saturday


def is_business_day(d: date, holidays: Iterable[date] = (), weekend: tuple[int, ...] = SAUDI_WEEKEND) -> bool:
    return d.weekday() not in weekend and d not in set(holidays)


def last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def valuation_dates(valuation: ValuationTerms, year: int, holidays: Iterable[date] = ()) -> list[date]:
    """The valuation days of `year` as the document defines them: the last <weekday> of each listed month, and when
    that is not a business day, the previous same weekday that is one. A rule the engine does not know is an error."""
    if valuation.weekday == "unknown" and valuation.occurrence != "last":
        # Fixed dates from the reader have no weekday (e.g. "30th of June and 31st of December").
        dates = []
        for part in re.split(r"\s*(?:,\s*(?:and\s+)?|\band\b|&)\s*", valuation.occurrence.lower()):
            part = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", part.strip()).replace(" of ", " ")
            for fmt in ("%d %B", "%B %d", "%d %b", "%b %d"):
                try:
                    dates.append(datetime.strptime(f"{year} {part}", "%Y " + fmt).date())
                    break
                except ValueError:
                    continue
            else:
                raise ValueError("Review the valuation schedule: an explicit calendar date is needed for each month.")
        if sorted(d.month for d in dates) != sorted(set(valuation.months)):
            raise ValueError("Review the valuation schedule: the fixed dates do not match the valuation months.")
        if valuation.if_not_business_day not in ("unknown", "none", "not_specified"):
            raise ValueError("Review the holiday adjustment for these fixed valuation dates.")
        return sorted(dates)
    if valuation.weekday not in WEEKDAYS:
        raise ValueError(f"unknown valuation weekday {valuation.weekday!r}")
    if valuation.occurrence != "last":
        raise ValueError(f"valuation occurrence {valuation.occurrence!r} is not supported (only 'last')")
    weekday = WEEKDAYS[valuation.weekday]
    out = []
    for month in valuation.months:
        d = last_weekday_of_month(year, month, weekday)
        while not is_business_day(d, holidays):
            d -= timedelta(days=7)
        out.append(d)
    return sorted(out)


def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def month_ends(start: date, end: date) -> set[date]:
    """Every last day of a month inside [start, end], plus `end` itself."""
    out = {end}
    for d in daterange(start, end):
        if (d + timedelta(days=1)).month != d.month:
            out.add(d)
    return out


def quarter_ends(start: date, end: date) -> set[date]:
    return {d for d in month_ends(start, end) if d.month in (3, 6, 9, 12) and (d + timedelta(days=1)).month != d.month}


def days_inclusive(start: date, end: date) -> int:
    return (end - start).days + 1
