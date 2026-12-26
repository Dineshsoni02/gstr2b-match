"""Reads GSTR-2B as Excel.

The sheets and headings follow the workbook that GSTN's own Matching Offline Tool 2.9 writes.
Headings changed over the years, so columns are found by their heading and not by position.
"""

import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

from ..dates import Month, parse_date
from ..documents import Amounts, Kind, PortalDocument, with_keys
from ..gstin import clean_gstin
from ..money import parse_amount
from . import UnreadableFileError
from .statement import REJECTED, Statement, generation_date
from .tables import Row, Sheet, read_sheets

# GSTN's tool has no sheet for rejected documents. The portal calls them B2B-Rejected and so on:
# https://blog.saginfotech.com/new-categories-gst-itc-rejections-gstr-2b-module
_SHEETS = {"b2b", "b2ba", "b2bcdnr", "b2bcdnra"}
_OTHER_SHEETS = {"eco": "ecom", "ecoa": "ecoma"}
_HEADINGS = {
    "gstin": r"gstin of supplier",
    "supplier": r"trade|legal",
    "number": r"(invoice|note|document) number",
    "type": r"(credit note/debit note|note) .*\bnote type|^note type",
    "dated": r"(invoice|note|document) date",
    "taxable": r"taxable value",
    "igst": r"integrated tax",
    "cgst": r"central tax",
    "sgst": r"state.*tax",
    "cess": r"cess",
    "filed_on": r"filing date",
    "reverse_charge": r"reverse charge",
    "available": r"itc availability",
    "reason": r"^reason",
}
_NEEDED = ("gstin", "number", "dated", "taxable", "igst", "cgst", "sgst")


def read_portal_excel(content: bytes) -> Statement:
    sheets = read_sheets(content)
    statement = Statement()
    documents: dict[tuple[object, ...], PortalDocument] = {}
    recognised = False
    for sheet in sheets:
        name = re.sub(r"[^a-z0-9]", "", sheet.name.lower())
        rejected = name.endswith("rejected")
        table = name.removesuffix("rejected")
        if name == "readme":
            _read_cover(sheet, statement)
        elif table in _SHEETS:
            recognised = True
            for document in _documents(sheet, rejected):
                _add(documents, document)
        elif count := sum(1 for row in sheet.rows if any(_looks_like_date(cell) for cell in row)):
            other = _OTHER_SHEETS.get(table, table)
            statement.not_compared[other] = statement.not_compared.get(other, 0) + count
    if not recognised:
        raise UnreadableFileError(
            "This Excel file has no sheet called B2B, so it is not GSTR-2B. "
            "Download it from the GST portal as JSON or Excel."
        )
    statement.documents = with_keys(documents.values())
    return statement


def _add(documents: dict[tuple[object, ...], PortalDocument], new: PortalDocument) -> None:
    """Files made before October 2024 have one row per tax rate."""
    key = (new.kind, new.gstin, new.number, new.dated, new.original_number, new.no_credit_reason)
    if known := documents.get(key):
        new = replace(known, amounts=known.amounts + new.amounts)
    documents[key] = new


def _read_cover(sheet: Sheet, statement: Statement) -> None:
    facts: dict[str, str] = {}
    for row in sheet.rows[:15]:
        texts = [_text(cell) for cell in row if _text(cell)]
        if len(texts) >= 2:
            facts.setdefault(texts[0].lower().rstrip(" :*"), texts[1])
    statement.gstin = clean_gstin(facts.get("gstin"))
    statement.generated_on = generation_date(facts.get("date of generation"))
    year = re.match(r"20\d{2}", facts.get("financial year", ""))
    period = facts.get("tax period", "")
    if year and re.fullmatch(r"[A-Za-z]{3,9}", period):
        month = parse_date(f"1 {period} {year[0]}").month
        statement.month = Month(int(year[0]) + (month < 4), month)


def _documents(sheet: Sheet, rejected: bool) -> Iterator[PortalDocument]:
    labels, body_start = _find_labels(sheet)
    if not labels:
        return
    revised = {i: label for i, label in enumerate(labels) if not label.startswith("original")}
    original = {
        i: label.removeprefix("original details").strip()
        for i, label in enumerate(labels)
        if label.startswith("original")
    }
    columns = {field: _find(revised, pattern) for field, pattern in _HEADINGS.items()}
    if missing := [field for field in _NEEDED if columns[field] is None]:
        raise UnreadableFileError(
            f"Sheet {sheet.name} has no column for: {', '.join(missing)}. Try the JSON file."
        )
    original_number = _find(original, _HEADINGS["number"])
    original_date = _find(original, _HEADINGS["dated"])

    for number, row in enumerate(sheet.rows[body_start:], start=body_start + 1):
        cells = {
            field: row[position] if position is not None and position < len(row) else None
            for field, position in columns.items()
        }
        if not _is_gstin_like(cells["gstin"]):
            continue
        try:
            document = _document(cells, rejected)
            if original_number is not None and original_date is not None:
                document = replace(
                    document,
                    original_number=_text(row[original_number]),
                    original_date=parse_date(row[original_date]),
                )
        except ValueError as error:
            raise UnreadableFileError(
                f"Row {number} of sheet {sheet.name} cannot be read: {error}."
            ) from error
        yield document


def _document(cells: dict[str, object], rejected: bool) -> PortalDocument:
    note_type = _text(cells["type"]).lower()
    kind = Kind.INVOICE
    if note_type:
        kind = Kind.CREDIT_NOTE if note_type.startswith("c") else Kind.DEBIT_NOTE

    def amount(field: str) -> Decimal:
        return abs(parse_amount(cells[field]))

    available = _text(cells["available"]).lower() != "no"
    reason = "" if available else _text(cells["reason"]) or "the portal gives no reason"
    return PortalDocument(
        kind=kind,
        gstin=clean_gstin(cells["gstin"]),
        supplier=_text(cells["supplier"]),
        number=_text(cells["number"]),
        dated=parse_date(cells["dated"]),
        amounts=Amounts(
            amount("taxable"), amount("igst"), amount("cgst"), amount("sgst"), amount("cess")
        ),
        reverse_charge=_text(cells["reverse_charge"]).lower() in {"yes", "y"},
        no_credit_reason=REJECTED if rejected else reason,
        filed_on=parse_date(cells["filed_on"]) if _text(cells["filed_on"]) else None,
    )


def _find_labels(sheet: Sheet) -> tuple[list[str], int]:
    """Joins the two or three heading rows into one label per column."""
    top = next(
        (
            index
            for index, row in enumerate(sheet.rows[:15])
            if any("gstin of supplier" in _text(cell).lower() for cell in row)
        ),
        None,
    )
    if top is None:
        return [], 0
    body_start = next(
        (
            index
            for index, row in enumerate(sheet.rows)
            if index > top and any(_is_gstin_like(cell) for cell in row)
        ),
        len(sheet.rows),
    )
    if body_start == len(sheet.rows):
        return [], 0
    width = max(len(row) for row in sheet.rows[top:body_start])
    above = sheet.rows[top - 1] if top else ()
    headings = [_padded(row, width) for row in sheet.rows[top:body_start]]
    parts = _spread(_padded(above, width)) if any(map(_is_part, above)) else [""] * width
    labels = []
    for column in range(width):
        lower = [row[column] for row in headings[1:] if row[column]]
        upper = headings[0][column] or (_spread(headings[0])[column] if lower else "")
        words = [parts[column], upper, *lower]
        labels.append(" ".join(" ".join(words).lower().split()))
    return labels, body_start


def _is_part(cell: object) -> bool:
    return _text(cell).lower().startswith(("original", "revised"))


def _spread(texts: list[str]) -> list[str]:
    """A merged heading only has its text in the first cell."""
    current, spread = "", []
    for text in texts:
        current = text or current
        spread.append(current)
    return spread


def _padded(row: Row, width: int) -> list[str]:
    return [_text(cell) for cell in row] + [""] * (width - len(row))


def _find(labels: dict[int, str], pattern: str) -> int | None:
    for position, label in labels.items():
        if re.search(pattern, label.removeprefix("revised details").strip()):
            return position
    return None


def _is_gstin_like(cell: object) -> bool:
    return re.fullmatch(r"[0-9A-Z]{15}", _text(cell).upper()) is not None


def _looks_like_date(cell: object) -> bool:
    if isinstance(cell, date | datetime):
        return True
    return re.fullmatch(r"\d{2}[-/]\d{2}[-/]\d{4}", _text(cell)) is not None


def _text(cell: object) -> str:
    return " ".join(str(cell).split()) if cell is not None else ""
