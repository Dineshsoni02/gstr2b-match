"""Compares one purchase in the books with one document in GSTR-2B and says how well they fit."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from ..dates import financial_year
from ..documents import Amounts, PortalDocument
from ..gstin import pan, problem_with
from .bookings import Booking
from .numbers import NumberMatch, compare_numbers, one_edit_apart, parse_number

# Tax is rounded to the rupee (section 170 of the CGST Act), by some programs per invoice.
ROUNDING = Decimal(1)
# Goods and bills arrive days or weeks after the invoice date.
NEAR_DAYS = 45


class AmountMatch(Enum):
    EQUAL = "equal"
    ROUNDED = "rounded"
    OTHER_HEAD = "other head"  # IGST on one side, CGST and SGST on the other
    TAX_DIFFERS = "tax differs"
    TAXABLE_DIFFERS = "taxable differs"
    DIFFERENT = "different"


class DateMatch(Enum):
    SAME = "same"
    NEAR = "near"
    FAR = "far"


class SupplierMatch(Enum):
    SAME = "same"
    OTHER_STATE = "other state"  # another registration of the same company
    TYPO = "typo"
    MISSING = "missing"
    DIFFERENT = "different"


# Points say how much more often something is seen for the same invoice than for two different
# ones, in rough powers of two. They only rank pairs. Whether a pair is safe is decided by rules.
NUMBER_POINTS = {
    NumberMatch.SAME: 20,
    NumberMatch.STYLE: 18,
    NumberMatch.YEAR: 16,
    NumberMatch.SHORT: 13,
    NumberMatch.TYPO: 6,
    NumberMatch.PREFIX: 6,
    NumberMatch.OTHER_YEAR: 4,
    NumberMatch.DIFFERENT: -4,
}
AMOUNT_POINTS = {
    AmountMatch.EQUAL: 10,
    AmountMatch.ROUNDED: 9,
    AmountMatch.OTHER_HEAD: 7,
    AmountMatch.TAX_DIFFERS: 3,
    AmountMatch.TAXABLE_DIFFERS: 3,
    AmountMatch.DIFFERENT: -8,
}
DATE_POINTS = {DateMatch.SAME: 4, DateMatch.NEAR: 1, DateMatch.FAR: -4}
SUPPLIER_POINTS = {
    SupplierMatch.SAME: 0,
    SupplierMatch.OTHER_STATE: -4,
    SupplierMatch.TYPO: -4,
    SupplierMatch.MISSING: -6,
    SupplierMatch.DIFFERENT: -12,
}
OTHER_KIND_POINTS = -12
# A pair has to reach this before it is worth a question.
ENTRY_POINTS = 8


@dataclass(frozen=True, slots=True)
class Evidence:
    supplier: SupplierMatch
    number: NumberMatch
    amounts: AmountMatch
    dates: DateMatch
    same_kind: bool
    by_original: bool  # an amended document was found under its earlier number or date
    points: int


def compare(booking: Booking, document: PortalDocument) -> Evidence:
    supplier = compare_suppliers(booking.gstin, document.gstin)
    amounts = compare_amounts(booking.amounts, document.amounts)
    same_kind = booking.kind is document.kind
    base = SUPPLIER_POINTS[supplier] + AMOUNT_POINTS[amounts] - ENTRY_POINTS
    base += 0 if same_kind else OTHER_KIND_POINTS

    def under(number: str, dated: date, by_original: bool) -> Evidence:
        numbers = compare_numbers(
            parse_number(booking.number, financial_year(booking.dated)),
            parse_number(number, financial_year(dated)),
        )
        dates = compare_dates(booking.dated, dated)
        points = base + NUMBER_POINTS[numbers] + DATE_POINTS[dates]
        return Evidence(supplier, numbers, amounts, dates, same_kind, by_original, points)

    evidence = under(document.number, document.dated, False)
    if document.original_number:
        original = under(document.original_number, document.original_date or document.dated, True)
        evidence = max(evidence, original, key=lambda found: found.points)
    return evidence


def compare_suppliers(books: str, portal: str) -> SupplierMatch:
    if books == portal:
        return SupplierMatch.SAME
    if not books:
        return SupplierMatch.MISSING
    if one_edit_apart(books, portal) and problem_with(books):
        return SupplierMatch.TYPO
    if len(books) == 15 and pan(books) == pan(portal):
        return SupplierMatch.OTHER_STATE
    return SupplierMatch.DIFFERENT


def compare_amounts(a: Amounts, b: Amounts) -> AmountMatch:
    if a == b:
        return AmountMatch.EQUAL
    same_taxable = abs(a.taxable - b.taxable) <= ROUNDING
    same_tax = abs(a.tax - b.tax) <= ROUNDING
    if same_taxable and same_tax:
        heads = ((a.igst, b.igst), (a.cgst, b.cgst), (a.sgst, b.sgst), (a.cess, b.cess))
        if all(abs(x - y) <= ROUNDING for x, y in heads):
            return AmountMatch.ROUNDED
        return AmountMatch.OTHER_HEAD
    if same_taxable:
        return AmountMatch.TAX_DIFFERS
    if same_tax and b.tax:
        return AmountMatch.TAXABLE_DIFFERS
    return AmountMatch.DIFFERENT


def compare_dates(a: date, b: date) -> DateMatch:
    days = abs((a - b).days)
    if days == 0:
        return DateMatch.SAME
    return DateMatch.NEAR if days <= NEAR_DAYS else DateMatch.FAR


def is_certain(evidence: Evidence) -> bool:
    """Two of the three facts that identify an invoice of a supplier have to agree: its number,
    its amounts and its date. The number always has to be one of them.

    A wrong automatic match is worse than a question, so everything else is a question.
    """
    if not evidence.same_kind:
        return False
    same_amounts = evidence.amounts in {
        AmountMatch.EQUAL,
        AmountMatch.ROUNDED,
        AmountMatch.OTHER_HEAD,
    }
    same_date = evidence.dates is DateMatch.SAME
    same_number = evidence.number in {NumberMatch.SAME, NumberMatch.STYLE, NumberMatch.YEAR}
    if evidence.supplier is SupplierMatch.SAME:
        if same_number:
            return same_amounts or same_date
        if evidence.number is NumberMatch.SHORT:
            return same_amounts and evidence.dates is not DateMatch.FAR
        return False
    if evidence.supplier in {SupplierMatch.OTHER_STATE, SupplierMatch.TYPO}:
        return same_number and same_amounts and same_date
    return False
