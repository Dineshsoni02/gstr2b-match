"""Writes registers and GSTR-2B files, for the samples and for the tests of the readers.

The GSTR-2B files follow the JSON schema and the workbook of GSTN's Matching Offline Tool 2.9.
"""

import csv
import io
import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from gstr2b_match.dates import Month
from gstr2b_match.documents import BookEntry, Kind, PortalDocument
from gstr2b_match.reading.statement import REJECTED

REGISTER_HEADER = (
    "Voucher Date",
    "Voucher No.",
    "Particulars",
    "GSTIN/UIN",
    "Supplier Invoice No.",
    "Supplier Invoice Date",
    "Voucher Type",
    "Taxable Value",
    "IGST Amount",
    "CGST Amount",
    "SGST Amount",
    "Cess Amount",
    "Gross Total",
)
TOO_LATE = "the supplier filed after the yearly cut-off date"
OTHER_PLACE = "the place of supply is in another state than you"


def _register_rows(entries: Iterable[BookEntry]) -> list[list[Any]]:
    """A purchase return has minus signs, as in many accounting programs."""
    rows: list[list[Any]] = []
    for number, entry in enumerate(entries, start=1):
        sign = -1 if entry.kind is Kind.CREDIT_NOTE else 1
        a = entry.amounts
        values = [a.taxable, a.igst, a.cgst, a.sgst, a.cess, a.taxable + a.tax]
        voucher = "Purchase Return" if sign < 0 else "Purchase"
        rows.append(
            [entry.dated, f"V-{number:04d}", entry.supplier, entry.gstin, entry.number]
            + [entry.dated, voucher]
            + [sign * value for value in values]
        )
    return rows


def register_xlsx(entries: Iterable[BookEntry], title: Sequence[str]) -> bytes:
    workbook = Workbook()
    sheet = _first_sheet(workbook, "Purchase Register")
    for line in title:
        sheet.append([line])
    sheet.append(REGISTER_HEADER)
    header = sheet.max_row
    for cell in sheet[header]:
        cell.font = Font(bold=True)
    rows = _register_rows(entries)
    for row in rows:
        sheet.append(row)
    totals = [sum(row[i] for row in rows) for i in range(7, 13)]
    sheet.append(["Grand Total", None, None, None, None, None, None, *totals])
    for column, width in zip("ABCDEFGHIJKLM", (12, 11, 26, 19, 20, 14, 16, *[14] * 6), strict=True):
        sheet.column_dimensions[column].width = width
    for row_cells in sheet.iter_rows(min_row=header + 1):
        row_cells[0].number_format = row_cells[5].number_format = "dd-mm-yyyy"
        for cell in row_cells[7:]:
            cell.number_format = "#,##0.00"
    sheet.freeze_panes = f"A{header + 1}"
    return _save(workbook)


def register_csv(entries: Iterable[BookEntry]) -> bytes:
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(REGISTER_HEADER)
    for row in _register_rows(entries):
        writer.writerow([f"{cell:%d-%m-%Y}" if i in (0, 5) else cell for i, cell in enumerate(row)])
    return text.getvalue().encode("utf-8-sig")


def statement_json(
    documents: Iterable[PortalDocument], gstin: str, month: Month, *, generated: int = 14
) -> bytes:
    """The portal generates GSTR-2B on the 14th of the next month, and again on request."""
    tables: dict[bool, dict[str, dict[str, dict[str, Any]]]] = {False: {}, True: {}}
    for document in documents:
        is_note = document.kind is not Kind.INVOICE
        name = ("cdnr" if is_note else "b2b") + ("a" if document.is_amendment else "")
        table = tables[document.no_credit_reason == REJECTED].setdefault(name, {})
        supplier = table.setdefault(
            document.gstin,
            {
                "ctin": document.gstin,
                "trdnm": document.supplier,
                "supfildt": f"{document.filed_on:%d-%m-%Y}",
                "supprd": f"{document.dated:%m%Y}",
                "nt" if is_note else "inv": [],
            },
        )
        supplier["nt" if is_note else "inv"].append(_json_document(document))
    data: dict[str, object] = {
        "gstin": gstin,
        "rtnprd": f"{month.month:02d}{month.year}",
        "version": "4.0",
        "gendt": f"{generated}-{month.month % 12 + 1:02d}-{month.year + month.month // 12}",
        "docdata": {name: list(suppliers.values()) for name, suppliers in tables[False].items()},
    }
    if tables[True]:
        data["docRejdata"] = {name: list(rows.values()) for name, rows in tables[True].items()}
    return json.dumps({"chksum": "SYNTHETIC", "data": data}, indent=1).encode()


def _json_document(document: PortalDocument) -> dict[str, object]:
    a = document.amounts
    total = a.taxable + a.tax
    raw: dict[str, object] = {"dt": f"{document.dated:%d-%m-%Y}", "val": float(total)}
    if document.kind is Kind.INVOICE:
        raw |= {"inum": document.number, "typ": "R"}
        original = {"oinum": document.original_number}
        original_date = "oidt"
    else:
        note_type = "C" if document.kind is Kind.CREDIT_NOTE else "D"
        raw |= {"ntnum": document.number, "typ": note_type, "suptyp": "R"}
        original = {"onttyp": note_type, "ontnum": document.original_number}
        original_date = "ontdt"
    if document.original_date:
        raw |= {**original, original_date: f"{document.original_date:%d-%m-%Y}"}
    late, other = document.no_credit_reason == TOO_LATE, document.no_credit_reason == OTHER_PLACE
    return raw | {
        "pos": document.gstin[:2] if other else "27",
        "rev": "Y" if document.reverse_charge else "N",
        "itcavl": "N" if late or other else "Y",
        "rsn": "C" if late else "P" if other else "",
        "diffprcnt": 1,
        "txval": float(a.taxable),
        "igst": float(a.igst),
        "cgst": float(a.cgst),
        "sgst": float(a.sgst),
        "cess": float(a.cess),
    }


_TAX_HEADS = ["Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)"]
_AFTER_TAX = [
    "GSTR-1/IFF/GSTR-5 Period",
    "GSTR-1/IFF/GSTR-5 Filing Date",
    "ITC Availability",
    "Reason",
    "Applicable % of Tax Rate",
    "Source",
    "IRN",
    "IRN Date",
]


def statement_xlsx(documents: Sequence[PortalDocument], gstin: str, month: Month) -> bytes:
    workbook = Workbook()
    cover = _first_sheet(workbook, "Read me")
    cover["A1"] = "Goods and Services Tax  - GSTR-2B"
    cover.merge_cells("A1:F3")
    first_year = month.year if month.month >= 4 else month.year - 1
    facts = {
        "Financial Year": f"{first_year}-{(first_year + 1) % 100}",
        "Tax Period": month.label.split()[0],
        "GSTIN": gstin,
        "Trade/Legal name": "Sample Stores (synthetic)",
        "Date of generation": f"14/{month.month % 12 + 1:02d}/{month.year + month.month // 12}",
    }
    for row, (name, value) in enumerate(facts.items(), start=4):
        cover.cell(row, 1, name)
        cover.cell(row, 3, value)
    invoices = [d for d in documents if d.kind is Kind.INVOICE]
    notes = [d for d in documents if d.kind is not Kind.INVOICE]
    _statement_sheet(workbook, "B2B", [d for d in invoices if not d.is_amendment])
    _statement_sheet(workbook, "B2BA", [d for d in invoices if d.is_amendment])
    _statement_sheet(workbook, "B2B-CDNR", [d for d in notes if not d.is_amendment])
    _statement_sheet(workbook, "B2B-CDNRA", [d for d in notes if d.is_amendment])
    return _save(workbook)


def _statement_sheet(workbook: Workbook, name: str, documents: list[PortalDocument]) -> None:
    sheet = workbook.create_sheet(name)
    is_note, is_amended = "CDNR" in name, name.endswith("A")
    word = "Note" if is_note else "Invoice"
    details = [f"{word} number", f"{word} type", f"{word} Date", f"{word} Value(₹)"]
    if is_note:
        details.insert(2, "Note Supply type")
    group = "Credit note/Debit note details" if is_note else "Invoice Details"
    top = [("GSTIN of supplier", []), ("Trade/Legal name", []), (group, details)]
    top += [("Place of supply", []), ("Supply Attract Reverse Charge", [])]
    top += [("Taxable Value (₹)", []), ("Tax Amount", _TAX_HEADS), *((n, []) for n in _AFTER_TAX)]
    original = [f"{word} number", f"{word} Date"]
    if is_note:
        original.insert(0, "Note type")

    sheet["A1"] = "Goods and Services Tax  - GSTR-2B"
    sheet["A4"] = "Taxable inward supplies received from registered persons"
    row, column = 5, 1
    if is_amended:
        sheet.cell(5, 1, "Original Details")
        sheet.cell(5, len(original) + 1, "Revised Details")
        row = 6
        for text in original:
            sheet.cell(row, column, text)
            column += 1
    for text, below in top:
        sheet.cell(row, column, text)
        for offset, lower in enumerate(below):
            sheet.cell(row + 1, column + offset, lower)
        column += max(1, len(below))
    for cells in sheet.iter_rows(min_row=5, max_row=row + 1):
        for cell in cells:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="DDE3EA")
            cell.alignment = Alignment(wrap_text=True)
    for document in documents:
        sheet.append(_statement_row(document, is_note, is_amended))


def _statement_row(document: PortalDocument, is_note: bool, is_amended: bool) -> list[object]:
    a = document.amounts
    note_type = "Credit Note" if document.kind is Kind.CREDIT_NOTE else "Debit Note"
    row: list[object] = []
    if is_amended:
        row = [note_type] if is_note else []
        row += [document.original_number, f"{document.original_date:%d/%m/%Y}"]
    kinds = [note_type, "Regular"] if is_note else ["Regular"]
    row += [document.gstin, document.supplier, document.number, *kinds]
    row += [f"{document.dated:%d/%m/%Y}", a.taxable + a.tax, "Maharashtra"]
    row += ["Yes" if document.reverse_charge else "No", a.taxable, a.igst, a.cgst, a.sgst, a.cess]
    row += [f"{document.dated:%b'%y}", f"{document.filed_on:%d/%m/%Y}"]
    row += ["No" if document.no_credit_reason else "Yes", document.no_credit_reason]
    return [*row, "100%", "", "", ""]


def _first_sheet(workbook: Workbook, name: str) -> Worksheet:
    sheet = workbook.worksheets[0]
    sheet.title = name
    return sheet


def _save(workbook: Workbook) -> bytes:
    workbook.properties.creator = "gstr2b-match samples"
    workbook.properties.created = datetime(2026, 12, 14)  # noqa: DTZ001
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
