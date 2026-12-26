"""The two sides that are compared: rows of the purchase register and documents in GSTR-2B."""

import hashlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum

from .money import ZERO


class Kind(StrEnum):
    INVOICE = "invoice"
    CREDIT_NOTE = "credit note"
    DEBIT_NOTE = "debit note"


@dataclass(frozen=True, slots=True)
class Amounts:
    """Never negative. Whether credit goes up or down follows from the kind of document."""

    taxable: Decimal = ZERO
    igst: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    cess: Decimal = ZERO

    @property
    def tax(self) -> Decimal:
        return self.igst + self.cgst + self.sgst + self.cess

    def __add__(self, other: "Amounts") -> "Amounts":
        return Amounts(
            self.taxable + other.taxable,
            self.igst + other.igst,
            self.cgst + other.cgst,
            self.sgst + other.sgst,
            self.cess + other.cess,
        )


@dataclass(frozen=True, slots=True)
class BookEntry:
    """One row of the purchase register."""

    row: int
    kind: Kind
    gstin: str
    supplier: str
    number: str
    dated: date
    amounts: Amounts
    key: str = ""
    carried_from: str = ""  # “October 2026” if it was still open after that month

    @property
    def place(self) -> str:
        """Tells the accountant where to find the row."""
        return f"row {self.row}" + (f" of {self.carried_from}" if self.carried_from else "")


@dataclass(frozen=True, slots=True)
class PortalDocument:
    """One document that a supplier reported and the portal put into GSTR-2B."""

    kind: Kind
    gstin: str
    supplier: str
    number: str
    dated: date
    amounts: Amounts
    original_number: str = ""  # only for amendments: what the document was called before
    original_date: date | None = None
    reverse_charge: bool = False
    no_credit_reason: str = ""  # why GSTR-2B gives no credit for it
    filed_on: date | None = None
    key: str = ""
    carried_from: str = ""  # as above

    @property
    def is_amendment(self) -> bool:
        return bool(self.original_number)


def credit(document: BookEntry | PortalDocument) -> Decimal:
    """Input tax credit that the document stands for. A credit note takes credit away."""
    tax = document.amounts.tax
    return -tax if document.kind is Kind.CREDIT_NOTE else tax


def with_keys[Document: (BookEntry, PortalDocument)](
    documents: Iterable[Document],
) -> list[Document]:
    """Gives every document a key made from its content.

    Decisions of the accountant are stored under these keys. They survive a newer file in which
    the rows moved, but not one in which the document itself changed. Equal rows are numbered.
    """
    seen: Counter[str] = Counter()
    keyed = []
    for document in documents:
        parts = [document.kind, document.gstin, document.number.upper(), document.dated]
        amounts = document.amounts
        parts += [amounts.taxable, amounts.igst, amounts.cgst, amounts.sgst, amounts.cess]
        if isinstance(document, PortalDocument):
            parts += [document.original_number.upper(), document.original_date]
        digest = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:20]
        seen[digest] += 1
        keyed.append(replace(document, key=f"{digest}-{seen[digest]}"))
    return keyed
