"""Matches a purchase register with GSTR-2B and sorts the result into groups."""

from collections import defaultdict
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
from .wording import explain_books_only, explain_pair, explain_repeated, notes_on_document

# If the whole result is nearly as good without a pair, something else fits nearly as well.
MARGIN = 5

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


def match(
    entries: Iterable[BookEntry],
    documents: Iterable[PortalDocument],
    confirmed: Collection[Pair] = (),
    rejected: Collection[Pair] = (),
) -> list[Line]:
    documents = _without_replaced(documents)
    bookings = group_rows(entries, documents)
    chosen = _confirmed_pairs(bookings, documents, confirmed)
    evidence = _plausible_pairs(bookings, documents, chosen, set(rejected))

    points = {
        booking: {document: found.points for document, found in options.items()}
        for booking, options in evidence.items()
    }
    lines = [
        _pair_line(bookings[b], documents[d], compare(bookings[b], documents[d]), confirmed=True)
        for b, d in chosen.items()
    ]
    for b, choice in best_assignment(points, loss_limit=MARGIN).items():
        chosen[b] = choice.column
        rival = _rival(b, choice.column, evidence, documents) if choice.loss < MARGIN else None
        found = evidence[b][choice.column]
        lines.append(_pair_line(bookings[b], documents[choice.column], found, rival=rival))

    holder = {d: bookings[b] for b, d in chosen.items()}
    for b, booking in enumerate(bookings):
        lines += _repeated_lines(booking)
        if b not in chosen:
            lines.append(_books_only_line(booking, evidence.get(b, {}), holder))
    lines += [
        Line(
            Group.PORTAL_ONLY,
            None,
            document,
            "Nothing in the books fits.",
            tuple(notes_on_document(document)),
        )
        for d, document in enumerate(documents)
        if d not in holder
    ]
    return lines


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


def _confirmed_pairs(
    bookings: Sequence[Booking], documents: Sequence[PortalDocument], confirmed: Collection[Pair]
) -> dict[int, int]:
    booking_at = {booking.key: position for position, booking in enumerate(bookings)}
    document_at = {document.key: position for position, document in enumerate(documents)}
    chosen: dict[int, int] = {}
    for booking_key, document_key in confirmed:
        b, d = booking_at.get(booking_key), document_at.get(document_key)
        if b is not None and d is not None and b not in chosen and d not in chosen.values():
            chosen[b] = d
    return chosen


def _plausible_pairs(
    bookings: Sequence[Booking],
    documents: Sequence[PortalDocument],
    chosen: dict[int, int],
    rejected: set[Pair],
) -> dict[int, dict[int, Evidence]]:
    index = CandidateIndex(documents)
    taken = set(chosen.values())
    plausible: dict[int, dict[int, Evidence]] = {}
    for b, booking in enumerate(bookings):
        if b in chosen:
            continue
        options = {}
        for d in sorted(index.for_booking(booking) - taken):
            if rejected and (booking.key, documents[d].key) in rejected:
                continue
            found = compare(booking, documents[d])
            if found.points > 0:
                options[d] = found
        if options:
            plausible[b] = options
    return plausible


def _rival(
    b: int,
    d: int,
    evidence: dict[int, dict[int, Evidence]],
    documents: Sequence[PortalDocument],
) -> str:
    """Names what else fits nearly as well, to show the accountant why there is a question."""
    others = {other: found.points for other, found in evidence[b].items() if other != d}
    if others:
        other = max(others, key=lambda position: others[position])
        if others[other] > evidence[b][d].points - MARGIN:
            return f"{documents[other].number} of {documents[other].dated:%d-%m-%Y} fits as well"
    return "another purchase in the books fits as well"


def _pair_line(
    booking: Booking,
    document: PortalDocument,
    evidence: Evidence,
    *,
    rival: str | None = None,
    confirmed: bool = False,
) -> Line:
    notes = notes_on_document(document)
    if len(booking.rows) > 1:
        notes.insert(0, f"Booked in {len(booking.rows)} rows, compared by their sum.")
    if rival:
        notes.insert(0, f"Not certain: {rival}.")
    if confirmed or (rival is None and is_certain(evidence)):
        group = Group.DIFFERENCE if _has_difference(evidence) else Group.MATCHED
    else:
        group = Group.QUESTION
    reason = explain_pair(booking, document, evidence)
    return Line(group, booking, document, reason, tuple(notes), evidence, confirmed)


def _has_difference(evidence: Evidence) -> bool:
    return (
        evidence.supplier is not SupplierMatch.SAME
        or evidence.amounts not in {AmountMatch.EQUAL, AmountMatch.ROUNDED}
        or evidence.dates is not DateMatch.SAME
        or not evidence.same_kind
    )


def _repeated_lines(booking: Booking) -> list[Line]:
    return [
        Line(
            Group.BOOKS_ONLY,
            Booking((row,), row.amounts),
            None,
            explain_repeated(booking.rows[0].row),
            repeated=True,
        )
        for row in booking.repeated
    ]


def _books_only_line(
    booking: Booking, options: dict[int, Evidence], holder: dict[int, Booking]
) -> Line:
    """A row that would certainly belong to a document that another row already has is a repeat."""
    for d, evidence in options.items():
        if d in holder and is_certain(evidence):
            reason = explain_repeated(holder[d].rows[0].row)
            return Line(Group.BOOKS_ONLY, booking, None, reason, repeated=True)
    return Line(Group.BOOKS_ONLY, booking, None, explain_books_only(booking))
