"""Reads the purchase register: finds the header, suggests the columns, checks every row."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from ..dates import is_month_first, parse_date
from ..documents import Amounts, BookEntry, Kind, with_keys
from ..gstin import clean_gstin
from ..money import parse_amount
from . import UnreadableFileError
from .tables import Row, Sheet

HEADER_SEARCH_ROWS = 30


class Column(StrEnum):
    GSTIN = "gstin"
    SUPPLIER = "supplier"
    NUMBER = "number"
    DATE = "date"
    KIND = "kind"
    TAXABLE = "taxable"
    IGST = "igst"
    CGST = "cgst"
    SGST = "sgst"
    CESS = "cess"
    TOTAL = "total"


TAX_COLUMNS = (Column.IGST, Column.CGST, Column.SGST, Column.CESS)
AMOUNT_COLUMNS = (Column.TAXABLE, *TAX_COLUMNS, Column.TOTAL)

# Better descriptions first: a register may hold “Voucher no.” and “Supplier invoice no.”.
# The order of the columns matters too: “Supplier invoice no.” is not the name of the supplier.
_HEADERS: dict[Column, tuple[str, ...]] = {
    Column.GSTIN: (r"supplier.*gstin|gstin.*supplier|party.*gstin", r"gstin", r"gst (no|num)"),
    Column.NUMBER: (
        r"supplier.*(inv|bill|doc|ref).*(no|num)",
        r"(inv|bill|doc)\w* ?(no|num)",
        r"^(inv|bill|doc|ref)\w*$",
        r"ref\w* ?(no|num)",
        r"(voucher|vch) ?(no|num)",
    ),
    Column.DATE: (
        r"supplier.*(inv|bill|doc).*(date|dt)",
        r"(inv|bill|doc)\w* ?(date|dt)",
        r"date",
    ),
    Column.KIND: (r"(doc|inv|note)\w* type", r"(voucher|vch) type", r"type"),
    Column.TAXABLE: (
        r"taxable",
        r"assessable|basic (value|amount)|net (value|amount)|sub ?total",
    ),
    Column.IGST: (r"igst|integrated tax",),
    Column.CGST: (r"cgst|central tax",),
    Column.SGST: (r"sgst|state.*tax|utgst",),
    Column.CESS: (r"cess",),
    Column.TOTAL: (
        r"(inv|bill|doc)\w* (value|amount|amt|total)",
        r"gross|(grand )?total( value| amount)?$",
    ),
    Column.SUPPLIER: (
        r"trade.*name|legal name|supplier.*name|name of (the )?supplier|(party|vendor).*name",
        r"supplier|party|vendor|particulars",
        r"name",
    ),
}
# A column that says “IGST rate” or “total GST” holds something else.
_NEVER = re.compile(r"\brate\b|%|percent|inward|total (gst|tax)|(gst|tax) total")


@dataclass(frozen=True, slots=True)
class Header:
    sheet: str
    index: int  # position of the header among the rows of the sheet
    names: tuple[str, ...]  # one per column, made unique


@dataclass(frozen=True, slots=True)
class Problem:
    row: int
    message: str


@dataclass(slots=True)
class Register:
    entries: list[BookEntry] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    without_gst: int = 0  # rows without GSTIN and without tax: nothing to look for in GSTR-2B


def find_header(sheets: Sequence[Sheet]) -> Header:
    """Takes the row in which the most columns are recognised, in any of the sheets."""
    best: tuple[int, Header] | None = None
    for sheet in sheets:
        for index, row in enumerate(sheet.rows[:HEADER_SEARCH_ROWS]):
            names = _unique_names(row)
            score = len(suggest_columns(names))
            if score and (best is None or score > best[0]):
                best = score, Header(sheet.name, index, names)
    if best is not None:
        return best[1]
    for sheet in sheets:
        for index, row in enumerate(sheet.rows[:HEADER_SEARCH_ROWS]):
            if sum(1 for cell in row if _text(cell)) >= 4:
                return Header(sheet.name, index, _unique_names(row))
    raise UnreadableFileError("No table was found in this file.")


def _unique_names(row: Row) -> tuple[str, ...]:
    names: list[str] = []
    for position, cell in enumerate(row, start=1):
        name = _text(cell) or f"Column {position}"
        earlier = sum(1 for other in names if other == name or other.startswith(f"{name} ("))
        names.append(f"{name} ({earlier + 1})" if earlier else name)
    return tuple(names)


def suggest_columns(names: Sequence[str]) -> dict[Column, str]:
    """Guesses the columns from their names. The accountant confirms or changes the guess."""
    plain = {name: _plain(name) for name in names}
    chosen: dict[Column, str] = {}
    for column, patterns in _HEADERS.items():
        for pattern in patterns:
            found = [
                name
                for name in names
                if name not in chosen.values()
                and re.search(pattern, plain[name])
                and not _NEVER.search(plain[name])
            ]
            if found:
                chosen[column] = found[0]
                break
    return chosen


def _plain(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9%]+", " ", name.lower().replace("gst in", "gstin")).split())


def missing_columns(columns: Mapping[Column, str]) -> str | None:
    """Says what has to be chosen before the register can be read."""
    names = {Column.GSTIN: "GSTIN", Column.NUMBER: "invoice number", Column.DATE: "invoice date"}
    missing = [name for column, name in names.items() if column not in columns]
    if Column.TAXABLE not in columns and Column.TOTAL not in columns:
        missing.append("taxable value or invoice total")
    if not {Column.IGST, Column.CGST, Column.SGST} & columns.keys():
        missing.append("at least one tax column")
    return f"Choose a column for: {', '.join(missing)}." if missing else None


def read_register(
    sheets: Sequence[Sheet], header: Header, columns: Mapping[Column, str]
) -> Register:
    rows = next(sheet.rows for sheet in sheets if sheet.name == header.sheet)
    positions = {column: header.names.index(name) for column, name in columns.items()}
    body = rows[header.index + 1 :]
    date_position = positions[Column.DATE]
    month_first = is_month_first(row[date_position] for row in body if len(row) > date_position)

    register = Register()
    for number, row in enumerate(body, start=header.index + 2):
        cells = {
            column: row[position] if position < len(row) else None
            for column, position in positions.items()
        }
        if _is_empty_or_total(cells, row):
            continue
        try:
            amounts = {column: parse_amount(cells.get(column)) for column in AMOUNT_COLUMNS}
            taxes = [amounts[column] for column in TAX_COLUMNS]
            if not _text(cells.get(Column.GSTIN)) and not any(taxes):
                register.without_gst += 1
                continue
            if Column.TAXABLE not in cells:
                amounts[Column.TAXABLE] = amounts[Column.TOTAL] - sum(taxes)
            register.entries.append(_entry(number, cells, amounts, month_first))
        except ValueError as error:
            register.problems.append(Problem(number, str(error)))
    register.entries = with_keys(register.entries)
    return register


def _is_empty_or_total(cells: Mapping[Column, object], row: Row) -> bool:
    if _text(cells.get(Column.GSTIN)) or _text(cells.get(Column.NUMBER)):
        return False
    texts = [_text(cell) for cell in row]
    return not any(texts) or any(re.match(r"(grand |sub ?-?)?total", text, re.I) for text in texts)


def _entry(
    number: int,
    cells: Mapping[Column, object],
    amounts: Mapping[Column, Decimal],
    month_first: bool,
) -> BookEntry:
    return BookEntry(
        row=number,
        kind=_kind(_text(cells.get(Column.KIND)), amounts),
        gstin=clean_gstin(cells.get(Column.GSTIN)),
        supplier=_text(cells.get(Column.SUPPLIER)),
        number=_document_number(cells.get(Column.NUMBER)),
        dated=parse_date(cells.get(Column.DATE), month_first=month_first),
        amounts=Amounts(
            taxable=abs(amounts[Column.TAXABLE]),
            igst=abs(amounts[Column.IGST]),
            cgst=abs(amounts[Column.CGST]),
            sgst=abs(amounts[Column.SGST]),
            cess=abs(amounts[Column.CESS]),
        ),
    )


def _kind(text: str, amounts: Mapping[Column, Decimal]) -> Kind:
    """Many registers mark a return only by a minus in front of the amounts."""
    used = [amounts[column] for column in (Column.TAXABLE, *TAX_COLUMNS)]
    if min(used) < 0:
        if max(used) > 0:
            raise ValueError("some amounts are negative and some are not")
        return Kind.CREDIT_NOTE
    if re.search(r"credit|\bcr\b|\bcn\b|return|^c$", text, re.IGNORECASE):
        return Kind.CREDIT_NOTE
    if re.search(r"debit|\bdr\b|\bdn\b|^d$", text, re.IGNORECASE):
        return Kind.DEBIT_NOTE
    return Kind.INVOICE


def _document_number(cell: object) -> str:
    if isinstance(cell, date | datetime):
        raise ValueError(
            f"Excel has turned the invoice number into the date {cell:%d-%m-%Y}. "
            "Format the column as text and type the number again"
        )
    text = _text(cell)
    if not text:
        raise ValueError("the invoice number is missing")
    return text


def _text(cell: object) -> str:
    if isinstance(cell, float) and cell.is_integer():
        cell = int(cell)  # Excel keeps invoice 45 as 45.0
    return " ".join(str(cell).split()) if cell is not None else ""
