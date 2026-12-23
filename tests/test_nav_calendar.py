from datetime import date

import pytest

from src.core.models import ValuationTerms
from src.services.nav_engine import calendar as cal


def valuation(**kw):
    base = dict(frequency="semi_annual", months=[6, 12], weekday="wednesday", occurrence="last",
                if_not_business_day="previous_wednesday_that_is_a_business_day")
    return ValuationTerms(**{**base, **kw})


def test_valuation_days_of_2026_are_the_last_wednesday_of_june_and_december():
    assert cal.valuation_dates(valuation(), 2026) == [date(2026, 6, 24), date(2026, 12, 30)]


def test_a_holiday_moves_the_valuation_day_to_the_previous_wednesday():
    assert cal.valuation_dates(valuation(), 2026, holidays=[date(2026, 6, 24)]) == [date(2026, 6, 17), date(2026, 12, 30)]


def test_last_weekday_of_month():
    assert cal.last_weekday_of_month(2026, 12, 2) == date(2026, 12, 30)      # Wednesday
    assert cal.last_weekday_of_month(2026, 2, 2) == date(2026, 2, 25)
    assert cal.last_weekday_of_month(2026, 6, 2) == date(2026, 6, 24)


def test_fixed_dates_without_weekday_or_holiday_adjustment():
    rule = valuation(weekday="unknown", occurrence="30th of june and 31st of december",
                     if_not_business_day="unknown")
    assert cal.valuation_dates(rule, 2026, [date(2026, 6, 30)]) == [date(2026, 6, 30), date(2026, 12, 31)]
    with pytest.raises(ValueError):
        cal.valuation_dates(rule.model_copy(update={"months": [3, 9]}), 2026)


def test_the_saudi_weekend_is_friday_and_saturday():
    assert not cal.is_business_day(date(2026, 6, 26))      # Friday
    assert not cal.is_business_day(date(2026, 6, 27))      # Saturday
    assert cal.is_business_day(date(2026, 6, 28))          # Sunday
    assert not cal.is_business_day(date(2026, 6, 28), holidays=[date(2026, 6, 28)])


def test_an_unknown_rule_is_an_error_not_a_guess():
    with pytest.raises(ValueError):
        cal.valuation_dates(valuation(weekday="unknown"), 2026)
    with pytest.raises(ValueError):
        cal.valuation_dates(valuation(occurrence="first"), 2026)


def test_month_and_quarter_ends_of_2026():
    assert cal.quarter_ends(date(2026, 1, 1), date(2026, 12, 31)) == {
        date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30), date(2026, 12, 31)}
    months = cal.month_ends(date(2026, 1, 1), date(2026, 12, 31))
    assert len(months) == 12 and date(2026, 2, 28) in months
    assert date(2026, 7, 15) in cal.month_ends(date(2026, 1, 1), date(2026, 7, 15))     # the end date counts


def test_days_inclusive():
    assert cal.days_inclusive(date(2026, 1, 1), date(2026, 6, 24)) == 175
    assert cal.days_inclusive(date(2026, 6, 25), date(2026, 12, 30)) == 189
    assert cal.days_inclusive(date(2026, 1, 1), date(2026, 12, 31)) == 365
