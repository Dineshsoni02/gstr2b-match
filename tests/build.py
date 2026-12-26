"""Short ways to write down a row of the register and a document in GSTR-2B."""

from datetime import date
from decimal import Decimal

from gstr2b_match.documents import Amounts, BookEntry, Kind, PortalDocument, with_keys
from gstr2b_match.matching.engine import Line, Pair, match

SUPPLIER = "27AABXC1234D1Z4"
SISTER = "24AABXC1234D1ZA"  # the same company in another state
STRANGER = "29ZZZXZ9999Z1Z8"


def money(text: str) -> Decimal:
    return Decimal(text).quantize(Decimal("0.01"))


def amounts(taxable: str = "1000", cgst: str = "90", sgst: str = "90", igst: str = "0") -> Amounts:
    return Amounts(money(taxable), money(igst), money(cgst), money(sgst))


def row(
    number: str,
    day: str = "2026-11-10",
    value: Amounts | None = None,
    gstin: str = SUPPLIER,
    kind: Kind = Kind.INVOICE,
    at: int = 2,
) -> BookEntry:
    dated = date.fromisoformat(day)
    return BookEntry(at, kind, gstin, "Steel Supplier", number, dated, value or amounts())


def document(
    number: str,
    day: str = "2026-11-10",
    value: Amounts | None = None,
    gstin: str = SUPPLIER,
    kind: Kind = Kind.INVOICE,
    before: str = "",
    reason: str = "",
) -> PortalDocument:
    dated = date.fromisoformat(day)
    return PortalDocument(
        kind,
        gstin,
        "Steel Supplier",
        number,
        dated,
        value or amounts(),
        original_number=before,
        original_date=dated if before else None,
        no_credit_reason=reason,
    )


def run(
    rows: list[BookEntry],
    documents: list[PortalDocument],
    confirmed: tuple[Pair, ...] = (),
    rejected: tuple[Pair, ...] = (),
) -> list[Line]:
    return match(with_keys(rows), with_keys(documents), confirmed, rejected)


def summary(lines: list[Line]) -> set[tuple[str, str, str]]:
    """(group, number in the books, number in GSTR-2B) of every line."""
    return {
        (
            line.group.value,
            line.booking.number if line.booking else "",
            line.document.number if line.document else "",
        )
        for line in lines
    }
