"""Finds the pairs that are worth comparing, so that 10,000 invoices are not 100 million pairs."""

from collections import defaultdict
from collections.abc import Hashable, Iterator, Sequence
from datetime import date
from decimal import Decimal

from ..dates import financial_year
from ..documents import Amounts, PortalDocument
from .bookings import Booking
from .numbers import InvoiceNumber, parse_number, spellings_with_one_less


class CandidateIndex:
    """Two sides are compared if they share a key: a number, almost a number, or an amount."""

    def __init__(self, documents: Sequence[PortalDocument]) -> None:
        self._found: dict[Hashable, list[int]] = defaultdict(list)
        for position, document in enumerate(documents):
            for number, dated in _numbers(document):
                for key in _number_keys(document.gstin, number, dated):
                    self._found[key].append(position)
                running = parse_number(number, financial_year(dated)).running
                self._found["any supplier", running, _rupees(document.amounts)].append(position)
            self._found["amount", document.gstin, _rupees(document.amounts)].append(position)

    def for_booking(self, booking: Booking) -> set[int]:
        found: set[int] = set()
        for key in _number_keys(booking.gstin, booking.number, booking.dated):
            found.update(self._found.get(key, ()))
        running = parse_number(booking.number, financial_year(booking.dated)).running
        rupees = _rupees(booking.amounts)
        for near in (rupees - 1, rupees, rupees + 1):  # rounding may cross a full rupee
            found.update(self._found.get(("amount", booking.gstin, near), ()))
            found.update(self._found.get(("any supplier", running, near), ()))
        return found


def _numbers(document: PortalDocument) -> Iterator[tuple[str, date]]:
    yield document.number, document.dated
    if document.original_number:
        yield document.original_number, document.original_date or document.dated


def _number_keys(gstin: str, text: str, dated: date) -> Iterator[Hashable]:
    number: InvoiceNumber = parse_number(text, financial_year(dated))
    yield "running", gstin, number.running
    for spelling in spellings_with_one_less(number.characters):
        yield "spelling", gstin, spelling
    if len(number.last_digits) >= 3:
        yield "end", gstin, number.last_digits[-3:]


def _rupees(amounts: Amounts) -> int:
    amount: Decimal = amounts.tax or amounts.taxable
    return int(amount)
