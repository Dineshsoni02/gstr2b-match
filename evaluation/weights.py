"""Counts how much each fact tells about a pair. The points in evidence.py are these numbers.

A fact is worth log2(share among true pairs / share among pairs of different invoices of the same
supplier). This is the method of Fellegi and Sunter for linking records without a common key.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from math import log2

from gstr2b_match.matching.bookings import Booking, group_rows
from gstr2b_match.matching.candidates import CandidateIndex
from gstr2b_match.matching.evidence import SAME_AMOUNTS, Evidence, compare

from .generator import Case, make_case
from .kinds import Mistake

type Facts = dict[str, Counter[str]]


def show_weights(seeds: Iterable[int], invoices: int, mistakes: Mapping[Mistake, int]) -> None:
    same: Facts = defaultdict(Counter)
    different: Facts = defaultdict(Counter)
    for seed in seeds:
        for is_pair, evidence, usual in _compared(make_case(seed, invoices, mistakes)):
            counts = same if is_pair else different
            counts["number"][evidence.number.value] += 1
            counts["date"][evidence.dates.value] += 1
            amounts = evidence.amounts.value
            if evidence.amounts in SAME_AMOUNTS:
                amounts += ", usual" if usual else ", rare"
            counts["amounts"][amounts] += 1
    print(f"{'fact':28}{'same invoice':>14}{'different':>14}{'points':>8}")
    for fact, levels in same.items():
        for level, count in levels.most_common():
            share = count / levels.total()
            other = (different[fact][level] + 0.5) / different[fact].total()
            print(f"{fact + ': ' + level:28}{share:14.2%}{other:14.3%}{log2(share / other):8.1f}")


def _compared(case: Case) -> Iterator[tuple[bool, Evidence, bool]]:
    bookings = group_rows(case.entries, case.documents)
    index = CandidateIndex(bookings, case.documents)
    by_supplier = defaultdict(list)
    for document in case.documents:
        by_supplier[document.gstin].append(document)
    for booking in bookings:
        right = _document_of(case, booking)
        for document in by_supplier[booking.gstin]:
            if document.kind is booking.kind:
                usual = index.is_usual_amount(booking, document)
                yield document.key == right, compare(booking, document, usual_amount=usual), usual


def _document_of(case: Case, booking: Booking) -> str | None:
    key = booking.rows[0].key
    return case.truth.get(key) or case.repeats.get(key)
