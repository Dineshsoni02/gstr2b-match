"""Finds the pairs that are worth comparing, so that 10,000 invoices are not 100 million pairs."""

from collections import Counter, defaultdict
from collections.abc import Hashable, Iterator, Sequence
from datetime import date

from ..dates import financial_year
from ..documents import Amounts, PortalDocument
from ..gstin import pan
from .bookings import Booking
from .numbers import parse_number, spellings_with_one_less

# A courier may bill the same amount a thousand times. Then only the date makes a pair plausible.
_OFTEN = 10


class CandidateIndex:
    """Two sides are compared if they share a key: a number, almost a number, or an amount."""

    def __init__(self, bookings: Sequence[Booking], documents: Sequence[PortalDocument]) -> None:
        self._documents = documents
        self._found: dict[Hashable, list[int]] = defaultdict(list)
        self._suppliers: dict[str, set[str]] = defaultdict(set)
        self._related: dict[str, set[str]] = {}
        for position, document in enumerate(documents):
            rupees = _rupees(document.amounts)
            for number, dated in _numbers(document):
                for key in _number_keys(document.gstin, number, dated):
                    self._found[key].append(position)
                running = parse_number(number, financial_year(dated)).running
                self._found["any supplier", running, rupees].append(position)
            self._found["amount", document.gstin, rupees].append(position)
        for gstin in {document.gstin for document in documents}:
            for key in _supplier_keys(gstin):
                self._suppliers[key].add(gstin)
        self._billed = Counter((d.gstin, int(d.amounts.taxable)) for d in documents)
        self._booked = Counter((b.gstin, int(b.amounts.taxable)) for b in bookings)

    def candidates(self, booking: Booking) -> set[int]:
        found: set[int] = set()
        rupees = _rupees(booking.amounts)
        nearby = (rupees - 1, rupees, rupees + 1)  # rounding may cross a full rupee
        for gstin in self._related_suppliers(booking.gstin):
            for key in _number_keys(gstin, booking.number, booking.dated):
                found.update(self._found.get(key, ()))
            for near in nearby:
                found.update(self._with_amount(gstin, near, booking.dated))
        running = parse_number(booking.number, financial_year(booking.dated)).running
        for near in nearby:
            found.update(self._found.get(("any supplier", running, near), ()))
        return found

    def _with_amount(self, gstin: str, rupees: int, dated: date) -> list[int]:
        found = self._found.get(("amount", gstin, rupees), [])
        if len(found) <= _OFTEN:
            return found
        return [d for d in found if self._documents[d].dated == dated]

    def is_usual_amount(self, booking: Booking, document: PortalDocument) -> bool:
        """An equal amount says little if the supplier bills it again and again."""
        billed = self._billed[document.gstin, int(document.amounts.taxable)]
        booked = self._booked[booking.gstin, int(booking.amounts.taxable)]
        return billed > 1 or booked > 1

    def _related_suppliers(self, gstin: str) -> set[str]:
        """The supplier itself, its registrations in other states, and GSTINs one typo away."""
        if gstin not in self._related:
            found = {gstin}
            for key in _supplier_keys(gstin):
                found |= self._suppliers.get(key, set())
            self._related[gstin] = found
        return self._related[gstin]


def _supplier_keys(gstin: str) -> set[str]:
    return spellings_with_one_less(gstin) | {f"PAN {pan(gstin)}"} if gstin else set()


def _numbers(document: PortalDocument) -> Iterator[tuple[str, date]]:
    yield document.number, document.dated
    if document.original_number:
        yield document.original_number, document.original_date or document.dated


def _number_keys(gstin: str, text: str, dated: date) -> Iterator[Hashable]:
    number = parse_number(text, financial_year(dated))
    yield "running", gstin, number.running
    for spelling in spellings_with_one_less(number.characters):
        yield "spelling", gstin, spelling


def _rupees(amounts: Amounts) -> int:
    return int(amounts.tax or amounts.taxable)
