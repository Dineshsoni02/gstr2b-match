"""Writes the result of a month into an Excel file."""

import io
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from . import view
from .dates import Month
from .documents import PortalDocument
from .matching.bookings import Booking
from .matching.engine import Line
from .store import Client

type Value = str | int | Decimal | date | None

_SIDE = ("number", "date", "type", "taxable value", "IGST", "CGST", "SGST", "cess")
_COLUMNS = {
    "Supplier": 26,
    "GSTIN": 19,
    "Books place": 12,
    **{f"Books {name}": 14 for name in _SIDE},
    **{f"2B {name}": 14 for name in _SIDE},
    "Credit": 14,
    "Why": 60,
    "Notes": 50,
    "Confirmed by you": 10,
}
_BOLD = Font(bold=True)
_HEADER = PatternFill("solid", fgColor="E3ECE8")


def write_report(client: Client, month: Month, lines: Sequence[Line]) -> bytes:
    workbook = Workbook()
    summary = workbook.worksheets[0]
    summary.title = "Summary"
    _write_summary(summary, client, month, lines)
    for group, text in view.GROUPS.items():
        sheet = workbook.create_sheet(text.title)
        _write_table(sheet, _COLUMNS, map(_row, view.select(lines, view.Filters(group))))
    requests = view.supplier_requests(lines, client.name, client.gstin)
    _write_table(
        workbook.create_sheet("Ask suppliers"),
        {"Supplier": 26, "GSTIN": 19, "Invoices": 9, "Tax": 14, "Message": 90},
        ((r.supplier, r.gstin, r.invoices, r.tax, r.message) for r in requests),
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _write_summary(sheet: Worksheet, client: Client, month: Month, lines: Sequence[Line]) -> None:
    rows: list[tuple[Value, ...]] = [
        ("Client", client.name),
        ("GSTIN", client.gstin),
        ("GSTR-2B of", month.label),
        (),
        ("Group", "Lines", "Tax", "What the tax means"),
        *(
            (summary.text.title, summary.lines, summary.tax, summary.text.hint)
            for summary in view.summarise(lines).values()
        ),
        (),
        ("Credit notes are taken off. This is not tax advice.",),
    ]
    for number, values in enumerate(rows, start=1):
        _write_row(sheet, number, values)
    for cell in sheet[5]:
        cell.font, cell.fill = _BOLD, _HEADER
    for column, width in zip("ABCD", (22, 22, 16, 26), strict=True):
        sheet.column_dimensions[column].width = width


def _write_table(
    sheet: Worksheet, columns: dict[str, int], rows: Iterable[Sequence[Value]]
) -> None:
    _write_row(sheet, 1, tuple(columns))
    for number, values in enumerate(rows, start=2):
        _write_row(sheet, number, values)
    for cell in sheet[1]:
        cell.font, cell.fill = _BOLD, _HEADER
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for index, width in enumerate(columns.values(), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions


def _write_row(sheet: Worksheet, number: int, values: Iterable[Value]) -> None:
    for column, value in enumerate(values, start=1):
        cell = sheet.cell(number, column)
        assert isinstance(cell, Cell)  # noqa: S101 - there are no merged cells
        if isinstance(value, str):
            # A supplier may be called “=1+1”. Excel must not calculate what others wrote.
            cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell.data_type = "s"
            if "\n" in value:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        else:
            cell.value = value
            if isinstance(value, Decimal):
                cell.number_format = "#,##0.00"
            elif isinstance(value, date):
                cell.number_format = "dd-mm-yyyy"


def _row(line: Line) -> list[Value]:
    return [
        view.supplier_name(line),
        view.side_of(line).gstin,
        line.booking.place if line.booking else None,
        *_side(line.booking),
        *_side(line.document),
        view.credit_of(line),
        line.reason,
        " ".join([*line.notes, *(f"You said it is not {d.number}." for d in line.rejected)]),
        "yes" if line.confirmed else None,
    ]


def _side(side: Booking | PortalDocument | None) -> list[Value]:
    if side is None:
        return [None] * len(_SIDE)
    a = side.amounts
    return [side.number, side.dated, side.kind.value, a.taxable, a.igst, a.cgst, a.sgst, a.cess]
