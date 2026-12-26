"""Matches a purchase register with GSTR-2B and sorts the result into groups."""

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from ..dates import financial_year
from ..documents import BookEntry, Kind, PortalDocument
from .assignment import best_assignment
from .bookings import Booking, group_rows
from .candidates import CandidateIndex
from .evidence import AmountMatch, DateMatch, Evidence, SupplierMatch, compare, is_certain
from .numbers import InvoiceNumber, NumberMatch, compare_numbers, parse_number
from .wording import (
    explain_books_only,
    explain_pair,
    explain_portal_only,
    explain_repeated,
    notes_on_document,
)

# If the whole result is nearly as good without a pair, something else fits nearly as well.
MARGIN = 5
# Once the clear pairs are gone, two leftovers of one supplier more likely belong together.
SECOND_LOOK_BONUS = 8

type Pair = tuple[str, str]  # key of the booking, key of the document


class Group(StrEnum):
    MATCHED = "matched"
    DIFFERENCE = "difference"
    QUESTION = "question"
    BOOKS_ONLY = "books-only"
    PORTAL_ONLY = "portal-only"


@dataclass(frozen=True, slots=True)
class Line:
    group: Group
    booking: Booking | None
    document: PortalDocument | None
    reason: str
    notes: tuple[str, ...] = ()
    evidence: Evidence | None = None
    confirmed: bool = False  # by the accountant
    repeated: bool = False  # the row books an invoice again
    rejected: tuple[PortalDocument, ...] = ()  # the accountant said that they are not the same

    @property
    def pair(self) -> Pair | None:
        return (self.booking.key, self.document.key) if self.booking and self.document else None


def match(
    entries: Iterable[BookEntry],
    documents: Iterable[PortalDocument],
    confirmed: Collection[Pair] = (),
    rejected: Collection[Pair] = (),
) -> list[Line]:
    documents = _without_replaced(documents)
    bookings = group_rows(entries, documents)
    matching = _Matching(bookings, documents, rejected)
    matching.take_confirmed(confirmed)
    matching.assign(bookings)
    matching.assign_leftovers()
    matching.report_leftovers()
    return matching.lines


def _without_replaced(documents: Iterable[PortalDocument]) -> list[PortalDocument]:
    """If the same file has a document and its amendment, only the amendment counts."""
    documents = list(documents)
    earlier: dict[tuple[str, Kind], list[InvoiceNumber]] = defaultdict(list)
    for document in documents:
        if document.is_amendment:
            year = financial_year(document.original_date or document.dated)
            number = parse_number(document.original_number, year)
            earlier[document.gstin, document.kind].append(number)

    def is_replaced(document: PortalDocument) -> bool:
        number = parse_number(document.number, financial_year(document.dated))
        return not document.is_amendment and any(
            compare_numbers(number, other) in {NumberMatch.SAME, NumberMatch.STYLE}
            for other in earlier.get((document.gstin, document.kind), [])
        )

    return [document for document in documents if not is_replaced(document)]


class _Matching:
    def __init__(
        self,
        bookings: Sequence[Booking],
        documents: Sequence[PortalDocument],
        rejected: Collection[Pair],
    ) -> None:
        self.bookings = bookings
        self.repeated = {  # row that books an invoice again -> the first booking of it
            _alone(row): booking for booking in bookings for row in booking.repeated
        }
        self.documents = documents
        self.rejected = set(rejected)
        self.rejected_for: dict[str, list[PortalDocument]] = defaultdict(list)
        document_with = {document.key: document for document in documents}
        for booking_key, document_key in rejected:
            if document := document_with.get(document_key):
                self.rejected_for[booking_key].append(document)
        self.index = CandidateIndex(bookings, documents)
        self.placed: set[str] = set()  # keys of bookings that have a document
        self.holder: dict[int, Booking] = {}  # document -> booking that has it
        self.lines: list[Line] = []

    def take_confirmed(self, confirmed: Collection[Pair]) -> None:
        booking_at = {booking.key: booking for booking in [*self.bookings, *self.repeated]}
        document_at = {document.key: d for d, document in enumerate(self.documents)}
        for booking_key, document_key in confirmed:
            booking, d = booking_at.get(booking_key), document_at.get(document_key)
            if booking is None or d is None or booking.key in self.placed or d in self.holder:
                continue  # a newer file changed one side, or another answer came first
            self._place(booking, d, self._compare(booking, d), certain=True, confirmed=True)

    def assign(self, bookings: Sequence[Booking], *, bonus: int = 0) -> None:
        """Pairs bookings with free documents so that the points of all pairs are highest."""
        evidence = {
            b: {
                d: found
                for d in sorted(self.index.candidates(booking) - self.holder.keys())
                if (found := self._compare(booking, d)).points + bonus > 0
                and (booking.key, self.documents[d].key) not in self.rejected
            }
            for b, booking in enumerate(bookings)
            if booking.key not in self.placed
        }
        points = {
            b: {d: found.points + bonus for d, found in options.items()}
            for b, options in evidence.items()
        }
        for b, choice in best_assignment(points, loss_limit=MARGIN).items():
            booking, d = bookings[b], choice.column
            doubt = ""
            if first := self.repeated.get(booking):
                doubt = f"{first.place} has the same number"
            elif choice.loss < min(MARGIN, points[b][d]):
                doubt = self._rival(bookings, evidence, b, d)
            certain = not doubt and not bonus and is_certain(booking, evidence[b][d])
            self._place(booking, d, evidence[b][d], certain=certain, doubt=doubt)

    def assign_leftovers(self) -> None:
        """Looks at the rest again, less strictly, and only asks. A row that seems to repeat
        another one takes part, because it can be an invoice with a mistyped number."""
        self.assign([*self.bookings, *self.repeated], bonus=SECOND_LOOK_BONUS)

    def report_leftovers(self) -> None:
        reported = Counter(document.gstin for document in self.documents)
        booked = Counter(booking.gstin for booking in self.bookings)
        for booking in [*self.bookings, *self.repeated]:
            if booking.key not in self.placed:
                first = self.repeated.get(booking) or self._same_as(booking)
                reason = (
                    explain_repeated(first)
                    if first
                    else explain_books_only(booking, reported[booking.gstin])
                )
                self.lines.append(
                    Line(
                        Group.BOOKS_ONLY,
                        booking,
                        None,
                        reason,
                        repeated=first is not None,
                        rejected=tuple(self.rejected_for[booking.key]),
                    )
                )
        for d, document in enumerate(self.documents):
            if d not in self.holder:
                notes = tuple(notes_on_document(document))
                reason = explain_portal_only(booked[document.gstin])
                self.lines.append(Line(Group.PORTAL_ONLY, None, document, reason, notes))

    def _same_as(self, booking: Booking) -> Booking | None:
        """Finds the booking that already has the document to which this one certainly belongs."""
        for d in sorted(self.index.candidates(booking) & self.holder.keys()):
            if is_certain(booking, self._compare(booking, d)):
                return self.holder[d]
        return None

    def _compare(self, booking: Booking, d: int) -> Evidence:
        document = self.documents[d]
        usual = self.index.is_usual_amount(booking, document)
        return compare(booking, document, usual_amount=usual)

    def _rival(
        self,
        bookings: Sequence[Booking],
        evidence: dict[int, dict[int, Evidence]],
        b: int,
        d: int,
    ) -> str:
        """Names what else fits nearly as well, to show the accountant why there is a question."""
        needed = evidence[b][d].points - MARGIN
        documents = {other: e.points for other, e in evidence[b].items() if other != d}
        if documents and max(documents.values()) > needed:
            other = self.documents[max(documents, key=lambda key: documents[key])]
            return f"{other.number} of {other.dated:%d-%m-%Y} fits as well"
        rows = {other: e[d].points for other, e in evidence.items() if other != b and d in e}
        if rows and max(rows.values()) > needed:
            rival = bookings[max(rows, key=lambda key: rows[key])]
            return f"{rival.place} in the books fits as well"
        return "other pairs would fit as well"

    def _place(
        self,
        booking: Booking,
        d: int,
        evidence: Evidence,
        *,
        certain: bool,
        doubt: str = "",
        confirmed: bool = False,
    ) -> None:
        document = self.documents[d]
        notes = notes_on_document(document)
        if len(booking.rows) > 1:
            notes.insert(0, f"Booked in {len(booking.rows)} rows, compared by their sum.")
        if doubt:
            notes.insert(0, f"Not certain: {doubt}.")
        group = Group.QUESTION
        if certain:
            group = Group.DIFFERENCE if _has_difference(evidence) else Group.MATCHED
        self.lines.append(
            Line(
                group,
                booking,
                document,
                explain_pair(booking, document, evidence),
                tuple(notes),
                evidence,
                confirmed,
                rejected=tuple(self.rejected_for[booking.key]),
            )
        )
        self.placed.add(booking.key)
        self.holder[d] = booking


def _alone(row: BookEntry) -> Booking:
    return Booking((row,), row.amounts)


def _has_difference(evidence: Evidence) -> bool:
    return (
        evidence.supplier is not SupplierMatch.SAME
        or evidence.amounts not in {AmountMatch.EQUAL, AmountMatch.ROUNDED}
        or evidence.dates is not DateMatch.SAME
        or not evidence.same_kind
    )
