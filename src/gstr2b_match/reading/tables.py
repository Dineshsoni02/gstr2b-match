"""Turns a CSV or Excel file into rows of cells, without giving them a meaning yet."""

import csv
import io
import zipfile
from dataclasses import dataclass
from statistics import median

import openpyxl

from . import UnreadableFileError

_ZIP = b"PK\x03\x04"
_OLD_EXCEL = b"\xd0\xcf\x11\xe0"

type Row = tuple[object, ...]


@dataclass(frozen=True, slots=True)
class Sheet:
    name: str
    rows: list[Row]


def read_sheets(content: bytes) -> list[Sheet]:
    """Looks at the content and not at the file name, which is often wrong."""
    if content.startswith(_ZIP):
        return _read_excel(content)
    if content.startswith(_OLD_EXCEL):
        raise UnreadableFileError(
            "This is an old Excel file (.xls) or it has a password. "
            "Open it in Excel and save it as .xlsx without a password."
        )
    if content.lstrip()[:1] == b"<":
        raise UnreadableFileError(
            "This file holds a web page, even if its name ends in .xls. "
            "Open it in Excel and save it as .xlsx."
        )
    return [Sheet("CSV", _read_csv(content))]


def _read_excel(content: bytes) -> list[Sheet]:
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheets = []
        for worksheet in workbook.worksheets:
            worksheet.reset_dimensions()  # some programs write a wrong size into the file
            sheets.append(Sheet(worksheet.title, list(worksheet.iter_rows(values_only=True))))
        return sheets
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, OSError, SyntaxError) as error:
        raise UnreadableFileError("This file is damaged or not an Excel file.") from error


def _read_csv(content: bytes) -> list[Row]:
    text = _decode(content)
    if "\0" in text:
        raise UnreadableFileError("This is neither a CSV nor an Excel file.")
    lines = text.splitlines()[:50]
    delimiter = max(",;\t|", key=lambda candidate: _typical_width(lines, candidate))
    return [tuple(row) for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]


def _decode(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", errors="replace")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _typical_width(lines: list[str], delimiter: str) -> float:
    widths = [len(row) for row in csv.reader(lines, delimiter=delimiter) if any(row)]
    return median(widths) if widths else 0
