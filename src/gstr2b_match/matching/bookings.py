"""Puts rows of the register together that belong to one invoice.

An invoice with two tax rates or two cost centres often takes two rows, and their sum is the
invoice. The same looking thing, two rows with one number, can also be an invoice that was booked
twice, and then the credit must be claimed only once. What GSTR-2B says about the amounts decides.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from functools import reduce
from operator import add

from ..dates import financial_year
from ..documents import Amounts, BookEntry, Kind, PortalDocument
from .numbers import NumberMatch, compare_numbers, parse_number

_SAME_NUMBER = {NumberMatch.SAME, NumberMatch.STYLE}
_PERHAPS_SAME_NUMBER = _SAME_NUMBER | {NumberMatch.YEAR, NumberMatch.SHORT}


@dataclass(frozen=True, slots=True)
class Booking:
    """One purchase in the books, in one or more rows."""

    rows: tuple[BookEntry, ...]
    amounts: Amounts
    repeated: tuple[BookEntry, ...] = ()  # rows that book the same purchase again

    @property
    def key(self) -> str:
        return "+".join(row.key for row in self.rows)

    @property
    def kind(self) -> Kind:
        return self.rows[0].kind

    @property
    def gstin(self) -> str:
        return self.rows[0].gstin

    @property
    def number(self) -> str:
        return self.rows[0].number

    @property
    def dated(self) -> date:
        return self.rows[0].dated


def group_rows(entries: Iterable[BookEntry], documents: Iterable[PortalDocument]) -> list[Booking]:
    reported: dict[tuple[str, Kind, str], list[Amounts]] = defaultdict(list)
    for document in documents:
        for number in {document.number, document.original_number} - {""}:
            running = parse_number(number, financial_year(document.dated)).running
            reported[document.gstin, document.kind, running].append(document.amounts)

    candidates: dict[tuple[str, Kind, str], list[list[BookEntry]]] = defaultdict(list)
    for entry in entries:
        running = parse_number(entry.number, financial_year(entry.dated)).running
        groups = candidates[entry.gstin, entry.kind, running]
        fitting = next((group for group in groups if _belong_together(group[0], entry)), None)
        if fitting is None:
            groups.append([entry])
        else:
            fitting.append(entry)
    return [
        booking
        for key, groups in candidates.items()
        for group in groups
        for booking in _read_group(group, reported[key])
    ]


def _belong_together(first: BookEntry, second: BookEntry) -> bool:
    if financial_year(first.dated) != financial_year(second.dated):
        return False
    match = compare_numbers(
        parse_number(first.number, financial_year(first.dated)),
        parse_number(second.number, financial_year(second.dated)),
    )
    if match in _SAME_NUMBER:
        return True
    return (
        match in _PERHAPS_SAME_NUMBER
        and first.amounts == second.amounts
        and first.dated == second.dated
    )


def _read_group(rows: Sequence[BookEntry], reported: Sequence[Amounts]) -> list[Booking]:
    if len(rows) == 1:
        return [Booking(tuple(rows), rows[0].amounts)]
    total = reduce(add, (row.amounts for row in rows))
    if any(_close(total, amounts) for amounts in reported):
        return [Booking(tuple(rows), total)]
    single = next(
        (row for row in rows if any(_close(row.amounts, amounts) for amounts in reported)), None
    )
    if single is None and all(row.amounts == rows[0].amounts for row in rows):
        single = rows[0]
    if single is None:
        return [Booking(tuple(rows), total)]
    return [Booking((single,), single.amounts, tuple(row for row in rows if row is not single))]


def _close(a: Amounts, b: Amounts) -> bool:
    """Within a rupee per row that was rounded; two or three rows are usual."""
    return abs(a.taxable - b.taxable) <= 2 and abs(a.tax - b.tax) <= 2
