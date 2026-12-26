"""Says in one plain sentence why two invoices belong together, or why something is left over."""

from decimal import Decimal

from ..documents import PortalDocument
from ..gstin import problem_with
from ..money import format_amount
from .bookings import Booking
from .evidence import AmountMatch, DateMatch, Evidence, SupplierMatch
from .numbers import NumberMatch

_NUMBERS = {
    NumberMatch.STYLE: "the numbers are only written differently",
    NumberMatch.YEAR: "the numbers differ only in the year",
    NumberMatch.TYPO: "the numbers differ in one character",
    NumberMatch.PREFIX: "the running number is the same, but not the prefix",
    NumberMatch.OTHER_YEAR: "the numbers name different years",
    NumberMatch.DIFFERENT: "the numbers do not fit together",
}
_SUPPLIERS = {
    SupplierMatch.OTHER_STATE: "the books have the GSTIN of the same company in another state",
    SupplierMatch.TYPO: "one character of the GSTIN is wrong in the books",
    SupplierMatch.MISSING: "the GSTIN is missing in the books",
    SupplierMatch.DIFFERENT: "the books have the GSTIN of another supplier",
}


def explain_pair(booking: Booking, document: PortalDocument, evidence: Evidence) -> str:
    same = [
        name
        for name, agrees in (
            ("supplier", evidence.supplier is SupplierMatch.SAME),
            ("number", evidence.number is NumberMatch.SAME),
            ("date", evidence.dates is DateMatch.SAME),
            ("tax", evidence.amounts is AmountMatch.EQUAL),
        )
        if agrees
    ]
    differences = [
        _SUPPLIERS.get(evidence.supplier, ""),
        _explain_number(booking, document, evidence),
        _explain_amounts(booking, document, evidence),
        _explain_dates(booking, document, evidence),
        "" if evidence.same_kind else _explain_kinds(booking, document),
    ]
    differences = [text for text in differences if text]
    if not differences:
        return "Supplier, number, date and tax are the same."
    if not same:
        return f"{_join(differences).capitalize()}."
    return f"Same {_join(same)}; {_join(differences)}."


def _explain_number(booking: Booking, document: PortalDocument, evidence: Evidence) -> str:
    if evidence.number is NumberMatch.SHORT:
        books_are_short = len(booking.number) < len(document.number)
        return f"{'the books have' if books_are_short else 'GSTR-2B has'} only part of the number"
    if evidence.number is NumberMatch.TYPO:
        typed, reported = sorted(booking.number.upper()), sorted(document.number.upper())
        if typed == reported:
            return "two neighbouring characters of the number are swapped"
    return _NUMBERS.get(evidence.number, "")


def _explain_amounts(booking: Booking, document: PortalDocument, evidence: Evidence) -> str:
    books, portal = booking.amounts, document.amounts
    match evidence.amounts:
        case AmountMatch.EQUAL:
            return ""
        case AmountMatch.ROUNDED:
            return "the amounts differ only by rounding"
        case AmountMatch.OTHER_HEAD:
            heads = "IGST", "CGST and SGST"
            one, other = heads if books.igst > portal.igst else heads[::-1]
            return f"the books have {one}, GSTR-2B has {other}"
        case AmountMatch.TAX_DIFFERS:
            return f"the tax in GSTR-2B is {_more_or_less(portal.tax - books.tax)}"
        case AmountMatch.TAXABLE_DIFFERS:
            difference = portal.taxable - books.taxable
            return f"the taxable value in GSTR-2B is {_more_or_less(difference)}"
        case AmountMatch.DIFFERENT:
            return (
                f"the taxable value is {format_amount(books.taxable)} in the books "
                f"and {format_amount(portal.taxable)} in GSTR-2B"
            )


def _more_or_less(difference: Decimal) -> str:
    return f"{format_amount(abs(difference))} {'higher' if difference > 0 else 'lower'}"


def _explain_dates(booking: Booking, document: PortalDocument, evidence: Evidence) -> str:
    if evidence.dates is DateMatch.SAME:
        return ""
    dated = document.original_date if evidence.by_original else document.dated
    days = (booking.dated - (dated or document.dated)).days
    unit = "day" if abs(days) == 1 else "days"
    return f"the date in the books is {abs(days)} {unit} {'later' if days > 0 else 'earlier'}"


def _explain_kinds(booking: Booking, document: PortalDocument) -> str:
    return f"the books have {_a(booking.kind)}, the supplier filed {_a(document.kind)}"


def _a(noun: str) -> str:
    return f"an {noun}" if noun[0] in "aeiou" else f"a {noun}"


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def explain_books_only(booking: Booking, reported: int) -> str:
    """reported: how many documents of the supplier are in GSTR-2B"""
    if booking.amounts.tax == 0:
        return "Not in GSTR-2B. The row has no tax, so no credit depends on it."
    if problem := problem_with(booking.gstin):
        return f"Not in GSTR-2B. The GSTIN in the books {problem}."
    if not reported:
        return "GSTR-2B has nothing from this supplier."
    return f"GSTR-2B has {_others(reported)} of this supplier, but not this one."


def explain_portal_only(booked: int) -> str:
    """booked: how many documents of the supplier are in the books"""
    if not booked:
        return "The books have nothing from this supplier."
    return f"The books have {_others(booked)} of this supplier, but not this one."


def _others(count: int) -> str:
    return "another document" if count == 1 else f"{count} other documents"


def explain_repeated(first: Booking) -> str:
    return f"Booked again: the same invoice as {first.place}. The credit counts only once."


def notes_on_document(document: PortalDocument) -> list[str]:
    notes = []
    if document.carried_from:
        notes.append(f"It is in the GSTR-2B of {document.carried_from}.")
    if document.is_amendment:
        dated = f" of {document.original_date:%d-%m-%Y}" if document.original_date else ""
        notes.append(f"The supplier amended it. Before, it was {document.original_number}{dated}.")
    if document.no_credit_reason:
        notes.append(f"No credit: {document.no_credit_reason}.")
    if document.reverse_charge:
        notes.append("Reverse charge: the buyer pays this tax, not the supplier.")
    return notes
