"""Dates as registers write them, months, and the Indian financial year."""

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

_EXCEL_DAY_ZERO = date(1899, 12, 30)
_EXCEL_DAYS = range(36526, 73051)  # the years 2000 to 2099
_NUMERIC = re.compile(r"(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{2}|\d{4})")
_ISO = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_NAMED = re.compile(r"(\d{1,2})[-/. ]*([A-Za-z]{3,9})[-/. ,]*(\d{2}|\d{4})")
_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_abbr) if name}


def parse_date(value: object, *, month_first: bool = False) -> date:
    """Reads a date. 03/04/2026 is 3 April, as usual in India, unless month_first is set."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _without_time(value)
    if re.fullmatch(r"\d{5}(\.\d+)?", text) and int(float(text)) in _EXCEL_DAYS:
        return _EXCEL_DAY_ZERO + timedelta(days=int(float(text)))
    try:
        if found := _ISO.fullmatch(text):
            return date(int(found[1]), int(found[2]), int(found[3]))
        if found := _NUMERIC.fullmatch(text):
            day, month = (2, 1) if month_first else (1, 2)
            return date(_full_year(found[3]), int(found[month]), int(found[day]))
        if found := _NAMED.fullmatch(text):
            return date(_full_year(found[3]), _MONTHS[found[2][:3].lower()], int(found[1]))
    except (ValueError, KeyError):
        pass
    raise ValueError(f"“{text}” is not a date" if text else "the date is missing")


def is_month_first(values: Iterable[object]) -> bool:
    """A column like 11/25/2026 was written by a computer set to US dates.

    One such value decides for the whole column, because 11/05/2026 would otherwise silently
    become 11 May.
    """
    pairs = [
        (int(found[1]), int(found[2]))
        for value in values
        if isinstance(value, str) and (found := _NUMERIC.fullmatch(_without_time(value)))
    ]
    return any(second > 12 for _, second in pairs) and all(first <= 12 for first, _ in pairs)


def _without_time(value: object) -> str:
    text = " ".join(str(value or "").split())
    return re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?( ?[AP]M)?$", "", text, flags=re.IGNORECASE)


def _full_year(text: str) -> int:
    return int(text) if len(text) == 4 else 2000 + int(text)


def financial_year(day: date) -> int:
    """The year in which the financial year starts: 2026 for April 2026 to March 2027."""
    return day.year if day.month >= 4 else day.year - 1


@dataclass(frozen=True, order=True, slots=True)
class Month:
    year: int
    month: int

    @classmethod
    def parse(cls, text: str) -> "Month":
        """Reads 2026-11."""
        found = re.fullmatch(r"(20\d{2})-(0[1-9]|1[0-2])", text)
        if found is None:
            raise ValueError(f"“{text}” is not a month")
        return cls(int(found[1]), int(found[2]))

    @classmethod
    def from_return_period(cls, text: str) -> "Month":
        """Reads 112026, the way GSTR-2B files write November 2026."""
        return cls.parse(f"{text[2:]}-{text[:2]}")

    @property
    def label(self) -> str:
        return f"{calendar.month_name[self.month]} {self.year}"

    def __str__(self) -> str:
        return f"{self.year}-{self.month:02d}"
