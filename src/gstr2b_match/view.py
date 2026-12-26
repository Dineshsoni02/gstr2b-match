"""Prepares the result of a month for the pages and for the Excel file."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import groupby

from .documents import Amounts, Kind, PortalDocument, credit
from .gstin import problem_with
from .matching.bookings import Booking
from .matching.engine import Group, Line
from .matching.evidence import AmountMatch, DateMatch, SupplierMatch
from .matching.numbers import NumberMatch
from .money import ZERO, format_amount

CHUNK = 100  # lines


@dataclass(frozen=True, slots=True)
class GroupText:
    title: str
    hint: str  # what the amount of tax under the title means
    advice: str
    nothing: str


# In the order in which they need work.
GROUPS = {
    Group.QUESTION: GroupText(
        "To confirm",
        "depends on your answers",
        "Probably the same invoice, but something does not fit. Your answers stay when you upload "
        "a newer file.",
        "No open questions.",
    ),
    Group.DIFFERENCE: GroupText(
        "With a difference",
        "in GSTR-2B",
        "The same invoice, but tax, date or GSTIN differ. Correct the books, or ask the supplier "
        "to amend it.",
        "No pair differs in tax, date or GSTIN.",
    ),
    Group.BOOKS_ONLY: GroupText(
        "Only in the books",
        "cannot be claimed yet",
        "The suppliers have not reported these. Credit is only possible once they do. What stays "
        "open is compared again next month.",
        "Everything in the books is in GSTR-2B.",
    ),
    Group.PORTAL_ONLY: GroupText(
        "Only in GSTR-2B",
        "is not in the books",
        "The suppliers reported these, but nothing in the books fits. Find out if the purchase is "
        "real before you book it.",
        "Everything in GSTR-2B is in the books.",
    ),
    Group.MATCHED: GroupText(
        "Matched",
        "in both",
        "Nothing to do. If a pair is wrong, say so, and the rest is matched again.",
        "Nothing matches. Check if both files belong to this client and month.",
    ),
}


@dataclass(frozen=True, slots=True)
class Summary:
    text: GroupText
    lines: int
    tax: Decimal  # credit notes are taken off
    credit_notes: Decimal
    without_credit: int  # documents for which GSTR-2B gives no credit


def summarise(lines: Iterable[Line]) -> dict[Group, Summary]:
    members: dict[Group, list[Line]] = {group: [] for group in GROUPS}
    for line in lines:
        members[line.group].append(line)
    return {
        group: Summary(
            text,
            len(members[group]),
            sum((credit_of(line) for line in members[group]), ZERO),
            -sum((credit_of(line) for line in members[group] if credit_of(line) < 0), ZERO),
            sum(1 for line in members[group] if line.document and line.document.no_credit_reason),
        )
        for group, text in GROUPS.items()
    }


def credit_of(line: Line) -> Decimal:
    """Credit according to GSTR-2B or, if the document is missing there, according to the books."""
    if line.document:
        return ZERO if line.document.no_credit_reason else credit(line.document)
    if line.booking and not line.repeated:
        return sum((credit(row) for row in line.booking.rows), ZERO)
    return ZERO


def side_of(line: Line) -> PortalDocument | Booking:
    """The document in GSTR-2B if there is one, because it has the right GSTIN and date."""
    side = line.document or line.booking
    if side is None:
        raise ValueError("a line has at least one side")
    return side


def supplier_name(line: Line) -> str:
    in_books = next((row.supplier for row in line.booking.rows), "") if line.booking else ""
    return (line.document.supplier if line.document else "") or in_books


def differences(line: Line) -> set[str]:
    """What the accountant has to look at, for the filter and for the marks."""
    found = set()
    if line.evidence:
        if line.evidence.amounts not in {AmountMatch.EQUAL, AmountMatch.ROUNDED}:
            found.add("tax")
        if line.evidence.dates is not DateMatch.SAME:
            found.add("date")
        if line.evidence.supplier is not SupplierMatch.SAME:
            found.add("gstin")
    return found


@dataclass(frozen=True, slots=True)
class Filters:
    group: Group | None = None
    search: str = ""
    difference: str = ""  # tax, date or gstin
    sort: str = ""  # by supplier, or “tax”


def select(lines: Iterable[Line], filters: Filters) -> list[Line]:
    words = filters.search.lower().replace(",", "").split()
    chosen = [
        line
        for line in lines
        if line.group is filters.group
        and (not filters.difference or filters.difference in differences(line))
        and all(word in _searchable(line) for word in words)
    ]
    if filters.sort == "tax":
        return sorted(chosen, key=lambda line: -abs(credit_of(line)))
    return sorted(chosen, key=lambda line: (supplier_name(line).lower(), side_of(line).dated))


@dataclass(frozen=True, slots=True)
class Chunk:
    """A part of a long list, the next one follows while scrolling."""

    filters: Filters
    lines: list[Line]
    found: int  # in the whole list
    next_start: int | None


def chunk_of(lines: Iterable[Line], filters: Filters, start: int = 0) -> Chunk:
    found = select(lines, filters)
    end = start + CHUNK
    return Chunk(filters, found[start:end], len(found), end if end < len(found) else None)


def _searchable(line: Line) -> str:
    texts = [supplier_name(line)]
    for side in (line.booking, line.document):
        if side:
            texts += [side.number, side.gstin, str(side.amounts.taxable), str(side.amounts.tax)]
    return " ".join(texts).lower()


def line_id(line: Line) -> str:
    keys = [side.key for side in (line.booking, line.document) if side]
    return "line-" + "-".join(keys).replace("+", "-")


def number_parts(line: Line, side: Booking | PortalDocument) -> list[tuple[str, bool]]:
    """Cuts the number of one side into parts and says which ones the other side does not have."""
    if line.booking is None or line.document is None or line.evidence is None:
        return [(side.number, False)]
    if line.evidence.number is NumberMatch.DIFFERENT:
        return [(side.number, True)]
    in_books, in_portal = _common_places(line.booking.number, line.document.number)
    common = in_books if side is line.booking else in_portal
    places = groupby(enumerate(side.number), key=lambda item: item[0] not in common)
    return [("".join(letter for _, letter in part), differs) for differs, part in places]


def _common_places(books: str, portal: str) -> tuple[set[int], set[int]]:
    books, portal = books.upper(), portal.upper()
    if len(books) == len(portal):
        # One wrong character or two swapped ones are easiest to see place by place.
        same = {i for i, (a, b) in enumerate(zip(books, portal, strict=True)) if a == b}
        if len(books) - len(same) <= 2:
            return same, same
    blocks = SequenceMatcher(None, books, portal, autojunk=False).get_matching_blocks()
    return (
        {start + i for start, _, length in blocks for i in range(length)},
        {start + i for _, start, length in blocks for i in range(length)},
    )


def tax_heads(amounts: Amounts) -> str:
    names = ("IGST", amounts.igst), ("CGST", amounts.cgst), ("SGST", amounts.sgst)
    return " + ".join(name for name, amount in names if amount) or "no tax"


@dataclass(frozen=True, slots=True)
class SupplierRequest:
    """Invoices that one supplier has not reported, and a message that asks for them."""

    supplier: str
    gstin: str
    problem: str | None  # with the GSTIN in the books
    invoices: int
    tax: Decimal
    message: str


def supplier_requests(lines: Iterable[Line], client: str, gstin: str) -> list[SupplierRequest]:
    missing: dict[str, list[Booking]] = {}
    for line in lines:
        booking = line.booking
        if booking is None or line.group is not Group.BOOKS_ONLY or line.repeated:
            continue
        if booking.amounts.tax and booking.kind is not Kind.CREDIT_NOTE:
            missing.setdefault(booking.gstin, []).append(booking)
    requests = [
        SupplierRequest(
            bookings[0].rows[0].supplier,
            supplier_gstin,
            problem_with(supplier_gstin),
            len(bookings),
            sum((booking.amounts.tax for booking in bookings), ZERO),
            _message(bookings, client, gstin),
        )
        for supplier_gstin, bookings in missing.items()
    ]
    return sorted(requests, key=lambda request: -request.tax)


def _message(bookings: Iterable[Booking], client: str, gstin: str) -> str:
    listed = [
        f"- {b.number} of {b.dated:%d-%m-%Y}, "
        f"taxable value {format_amount(b.amounts.taxable)}, GST {format_amount(b.amounts.tax)}"
        for b in sorted(bookings, key=lambda booking: booking.dated)
    ]
    these, them = ("This invoice is", "it") if len(listed) == 1 else ("These invoices are", "them")
    return "\n".join(
        [
            "Hello,",
            "",
            f"{these} in our books, but not in our GSTR-2B:",
            "",
            *listed,
            "",
            f"Please check if you reported {them} in your GSTR-1 with our GSTIN {gstin}. "
            f"If not, please add {them} to your next return and tell us when it is filed.",
            "",
            "Thank you",
            client,
        ]
    )
