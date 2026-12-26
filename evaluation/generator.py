"""Makes one purchase register and the GSTR-2B for it, and remembers what belongs together."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from random import Random

from gstr2b_match.dates import Month
from gstr2b_match.documents import BookEntry, PortalDocument, with_keys

from .kinds import ONLY_ALONE, Draft, Mistake, two_invoices_in_one_row
from .world import Supplier, make_documents, make_suppliers

MONTH = Month(2026, 11)
LAST_MONTH = Month(2026, 10)
# How often things go wrong is an assumption, no source gives a share.
MISTAKES_PER_ROW = {0: 45, 1: 42, 2: 13}
SUPPLIER_FILED_NOTHING = 0.04
NOT_REPORTED = 0.04
NOT_BOOKED = 0.05
REPORTED_LATE = 0.03  # invoices of last month that only reach this GSTR-2B


@dataclass(frozen=True, slots=True)
class Case:
    entries: list[BookEntry]
    documents: list[PortalDocument]
    truth: dict[str, str]  # key of the row -> key of the document it belongs to
    repeats: dict[str, str]  # the same for rows that book a document again
    kinds: dict[str, tuple[str, ...]]  # key of the row -> mistakes in it


def make_case(seed: int, invoices: int, mistakes: Mapping[Mistake, int]) -> Case:
    random = Random(seed)
    suppliers = make_suppliers(random, max(6, invoices // 8))
    late = make_documents(random, suppliers, round(invoices * REPORTED_LATE), LAST_MONTH)
    drafts = [
        Draft(supplier, document, [_book(document)])
        for supplier, document in make_documents(random, suppliers, invoices, MONTH)
    ]
    silent = {s.gstin for s in suppliers if random.random() < SUPPLIER_FILED_NOTHING}
    reported: set[int] = set()
    for position, draft in enumerate(drafts):
        if draft.supplier.gstin not in silent and random.random() >= NOT_REPORTED:
            reported.add(position)
            if random.random() < NOT_BOOKED:
                draft.rows = []
    for position, draft in enumerate(drafts):
        if draft.rows:
            drafts[position] = _make_mistakes(drafts, position, random, suppliers, mistakes)

    documents = [document for _, document in late]
    documents += [draft.document for position, draft in enumerate(drafts) if position in reported]
    documents = with_keys(sorted(documents, key=lambda d: (d.gstin, d.dated, d.number)))
    key_of = {(d.gstin, d.kind, d.number): d.key for d in documents}

    booked = [(row, draft, False) for draft in drafts for row in draft.rows]
    booked += [(row, draft, True) for draft in drafts for row in draft.repeats]
    random.shuffle(booked)
    entries = with_keys(
        replace(row, row=number) for number, (row, _, _) in enumerate(booked, start=2)
    )
    truth: dict[str, str] = {}
    repeats: dict[str, str] = {}
    kinds: dict[str, tuple[str, ...]] = {}
    for entry, (_, draft, repeated) in zip(entries, booked, strict=True):
        kinds[entry.key] = tuple(draft.kinds)
        document = draft.document
        key = key_of.get((document.gstin, document.kind, document.number))
        if key and not draft.others:
            (repeats if repeated else truth)[entry.key] = key
    return Case(entries, documents, truth, repeats, kinds)


def _book(document: PortalDocument) -> BookEntry:
    return BookEntry(
        row=0,
        kind=document.kind,
        gstin=document.gstin,
        supplier=document.supplier,
        number=document.number,
        dated=document.dated,
        amounts=document.amounts,
    )


def _make_mistakes(
    drafts: list[Draft],
    position: int,
    random: Random,
    suppliers: list[Supplier],
    mistakes: Mapping[Mistake, int],
) -> Draft:
    draft = drafts[position]
    wanted = random.choices(list(MISTAKES_PER_ROW), list(MISTAKES_PER_ROW.values()))[0]
    chosen: list[Mistake] = []
    for _ in range(10):
        if len(chosen) == wanted or any(mistake in ONLY_ALONE for mistake in chosen):
            break
        mistake = random.choices(list(mistakes), list(mistakes.values()))[0]
        if mistake in chosen or (chosen and mistake in ONLY_ALONE):
            continue
        copy = replace(draft, rows=list(draft.rows), kinds=list(draft.kinds), others=[])
        if mistake is two_invoices_in_one_row:
            copy.others = [
                other
                for other in drafts[position + 1 :]
                if other.supplier is draft.supplier
                and other.document.kind is draft.document.kind
                and len(other.rows) == 1
            ][:1]
        if mistake(copy, random, suppliers):
            copy.kinds.append(mistake.__name__)
            chosen.append(mistake)
            draft = copy
    return draft
