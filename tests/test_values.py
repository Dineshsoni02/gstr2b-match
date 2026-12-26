"""Amounts, GSTINs and dates."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from gstr2b_match.dates import Month, financial_year, is_month_first, parse_date
from gstr2b_match.gstin import check_character, clean_gstin, problem_with
from gstr2b_match.money import format_amount, parse_amount


@pytest.mark.parametrize(
    ("typed", "amount"),
    [
        ("1,23,456.50", "123456.50"),
        ("₹ 900", "900.00"),
        ("Rs. 45", "45.00"),
        ("(250.00)", "-250.00"),
        ("250.00 Cr", "-250.00"),
        ("250.00 Dr", "250.00"),
        ("−12.5", "-12.50"),
        ("-", "0.00"),
        (None, "0.00"),
        (1180, "1180.00"),
        (0.1 + 0.2, "0.30"),
        (1234.565, "1234.57"),
        (1e-05, "0.00"),
    ],
)
def test_reads_amounts_as_registers_write_them(typed: object, amount: str) -> None:
    assert parse_amount(typed) == Decimal(amount)


@pytest.mark.parametrize("typed", ["12 kg", "1.234,56", "(250", "nan", "₹", "1e999"])
def test_refuses_what_is_not_an_amount(typed: str) -> None:
    with pytest.raises(ValueError, match="is not an amount"):
        parse_amount(typed)


def test_groups_digits_the_indian_way() -> None:
    assert format_amount(Decimal("123456789.5")) == "12,34,56,789.50"
    assert format_amount(Decimal("-999")) == "-999.00"
    assert format_amount(Decimal("1000")) == "1,000.00"


def test_check_digit_finds_every_single_wrong_character() -> None:
    right = "27AAPFU0939F1ZV"  # the example of python-stdnum, so other code worked it out
    assert problem_with(right) is None
    assert check_character(right[:14]) == right[14]
    for position in (0, 1, 2, 7, 11, 14):
        old = right[position]
        wrong = right[:position] + ("3" if old.isdigit() else "K") + right[position + 1 :]
        assert problem_with(wrong) == "fails the check digit"


def test_says_what_is_wrong_with_a_gstin() -> None:
    assert problem_with("") == "is missing"
    assert problem_with("27SAMXP1234L1Z") == "has 14 characters instead of 15"
    assert problem_with("SA27MXP1234L1ZH") == "does not have the form of a GSTIN"
    assert clean_gstin(" 27samxp1234l1zh ") == "27SAMXP1234L1ZH"


@pytest.mark.parametrize(
    "typed",
    [
        "3/4/2026",
        "03-04-26",
        "03.04.2026",
        "03-Apr-2026",
        "3 April 26",
        "2026-04-03",
        "2026-04-03T00:00:00",
        "03/04/2026 00:00",
        "46115",
        46115,
        date(2026, 4, 3),
        datetime(2026, 4, 3, 10, 30),  # noqa: DTZ001
    ],
)
def test_reads_the_third_of_april(typed: object) -> None:
    assert parse_date(typed) == date(2026, 4, 3)


@pytest.mark.parametrize("typed", ["31/02/2026", "", None, "April", "99999", "1/13/2026"])
def test_refuses_what_is_not_a_date(typed: object) -> None:
    with pytest.raises(ValueError, match="date"):
        parse_date(typed)


def test_one_american_date_decides_for_the_column() -> None:
    assert is_month_first(["11/05/2026", "11/25/2026"])
    assert not is_month_first(["11/05/2026", "25/11/2026"])
    assert not is_month_first(["25/11/2026", "11/25/2026"])  # contradictory, stays day first
    assert parse_date("11/05/2026", month_first=True) == date(2026, 11, 5)


def test_financial_year_starts_in_april() -> None:
    assert financial_year(date(2027, 3, 31)) == 2026
    assert financial_year(date(2027, 4, 1)) == 2027


def test_months_of_the_portal() -> None:
    month = Month.from_return_period("112026")
    assert (month.label, str(month)) == ("November 2026", "2026-11")
    with pytest.raises(ValueError, match="is not a month"):
        Month.from_return_period("132026")
