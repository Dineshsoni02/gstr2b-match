from datetime import date

import pytest

from evaluation.files import register_csv, register_xlsx
from gstr2b_match.documents import BookEntry, Kind, with_keys
from gstr2b_match.reading import UnreadableFileError
from gstr2b_match.reading.register import (
    Column,
    Register,
    find_header,
    missing_columns,
    read_register,
    suggest_columns,
)
from gstr2b_match.reading.tables import read_sheets

from .build import SUPPLIER, amounts, money, row

HEADER = "GSTIN,Supplier,Invoice No,Invoice Date,Taxable Value,IGST,CGST,SGST\n"


def read(content: str | bytes) -> Register:
    sheets = read_sheets(content.encode() if isinstance(content, str) else content)
    header = find_header(sheets)
    return read_register(sheets, header, suggest_columns(header.names))


def read_line(line: str) -> BookEntry:
    register = read(HEADER + line)
    assert register.problems == []
    return register.entries[0]


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (  # template of GSTN's Matching Offline Tool
            "GSTIN of Supplier/ECO *|Trade/Legal name|Type of inward supplies *|Document type *|"
            "Document number *|Document date *|Taxable value (₹) *|Integrated tax (₹) |"
            "Central tax (₹) |State/ UT tax (₹) |Cess (₹) ",
            "gstin=0 supplier=1 kind=3 number=4 date=5 taxable=6 igst=7 cgst=8 sgst=9 cess=10",
        ),
        (  # own voucher numbers next to the numbers of the supplier
            "Voucher Date|Voucher No.|Particulars|GSTIN/UIN|Supplier Invoice No.|"
            "Supplier Invoice Date|Voucher Type|Taxable Value|IGST|CGST|SGST|Gross Total",
            "gstin=3 supplier=2 kind=6 number=4 date=5 taxable=7 igst=8 cgst=9 sgst=10 total=11",
        ),
        (
            "Date|Bill#|Vendor Name|GST Identification Number (GSTIN)|Sub Total|IGST|CGST|"
            "SGST|Total",
            "gstin=3 supplier=2 number=1 date=0 taxable=4 igst=5 cgst=6 sgst=7 total=8",
        ),
        (
            "Sr No|Party Name|Party GSTIN|Inv No|Inv Dt|Taxable Amt|IGST Rate|IGST Amt|CGST Amt|"
            "SGST Amt|Total GST|Invoice Amt",
            "gstin=2 supplier=1 number=3 date=4 taxable=5 igst=7 cgst=8 sgst=9 total=11",
        ),
    ],
)
def test_guesses_the_columns(names: str, expected: str) -> None:
    header = names.split("|")
    found = {column.value: header.index(name) for column, name in suggest_columns(header).items()}
    assert found == {part.split("=")[0]: int(part.split("=")[1]) for part in expected.split()}


def test_says_which_columns_are_missing() -> None:
    assert missing_columns({Column.GSTIN: "a", Column.DATE: "b", Column.IGST: "c"}) == (
        "Choose a column for: invoice number, taxable value or invoice total."
    )


def test_reads_a_row() -> None:
    entry = read_line(f"{SUPPLIER},Steel Supplier,INV/45,10-11-2026,1000,,90,90\n")
    assert entry == with_keys([row("INV/45")])[0]


def test_minus_signs_make_a_credit_note() -> None:
    entry = read_line(f"{SUPPLIER},Steel Supplier,CN/4,10-11-2026,-1000,,-90,-90\n")
    assert (entry.kind, entry.amounts) == (Kind.CREDIT_NOTE, amounts())


def test_problems_are_listed_with_their_row() -> None:
    register = read(
        HEADER
        + f"{SUPPLIER},A,45,31/02/2026,1000,,90,90\n"
        + f"{SUPPLIER},B,,10/11/2026,1000,,90,90\n"
        + f"{SUPPLIER},C,46,10/11/2026,a lot,,90,90\n"
        + f"{SUPPLIER},D,47,10/11/2026,-1000,,90,90\n"
        + f"{SUPPLIER},E,48,10/11/2026,1000,,90,90\n"
    )
    assert [(problem.row, problem.message) for problem in register.problems] == [
        (2, "“31/02/2026” is not a date"),
        (3, "the invoice number is missing"),
        (4, "“a lot” is not an amount"),
        (5, "some amounts are negative and some are not"),
    ]
    assert [entry.number for entry in register.entries] == ["48"]


def test_rows_without_gst_and_totals_are_left_out() -> None:
    register = read(
        HEADER
        + ",Tea stall,,05/11/2026,250,,,\n"
        + ",Forgotten GSTIN,77,05/11/2026,1000,180,,\n"
        + ",,,,,,,\n"
        + "Grand Total,,,,1250,180,,\n"
    )
    assert register.without_gst == 1
    assert [(entry.number, entry.gstin) for entry in register.entries] == [("77", "")]


def test_taxable_value_can_come_from_the_invoice_total() -> None:
    content = f"GSTIN,Invoice No,Date,IGST,Invoice Value\n{SUPPLIER},45,10/11/2026,180,1180\n"
    assert read(content).entries[0].amounts.taxable == money("1000")


def test_american_dates_are_noticed() -> None:
    lines = [f"{SUPPLIER},A,{n},11/{day}/2026,1000,,90,90\n" for n, day in ((1, 5), (2, 25))]
    assert [entry.dated for entry in read(HEADER + "".join(lines)).entries] == [
        date(2026, 11, 5),
        date(2026, 11, 25),
    ]


def test_excel_and_csv_give_the_same_entries() -> None:
    entries = [
        row("45", at=2),
        row("0046/26-27", "2026-11-12", at=3),
        row("CN/2", kind=Kind.CREDIT_NOTE, at=4),
        row("45", at=5),
    ]
    from_csv = read(register_csv(entries))
    from_excel = read(register_xlsx(entries, ["Sample Stores", "Purchase register"]))
    assert [entry.key for entry in from_csv.entries] == [e.key for e in with_keys(entries)]
    assert [entry.key for entry in from_excel.entries] == [e.key for e in with_keys(entries)]
    assert [entry.row for entry in from_excel.entries] == [4, 5, 6, 7]
    assert from_csv.problems == from_excel.problems == []


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_reads_usual_encodings_and_delimiters(encoding: str) -> None:
    text = HEADER + f"{SUPPLIER},Café Supplies,45,10/11/2026,1000,,90,90\n"
    register = read(text.replace(",", ";").encode(encoding))
    assert register.entries[0].supplier == "Café Supplies"


def test_number_that_excel_made_a_date_is_a_problem() -> None:
    from io import BytesIO

    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.worksheets[0]
    sheet.append(HEADER.strip().split(","))
    sheet.append([SUPPLIER, "A", date(2026, 11, 1), date(2026, 11, 10), 1000, None, 90, 90])
    sheet.append([SUPPLIER, "A", 45.0, date(2026, 11, 10), 1000, None, 90, 90])
    buffer = BytesIO()
    workbook.save(buffer)
    register = read(buffer.getvalue())
    assert "Excel has turned the invoice number into the date 01-11-2026" in (
        register.problems[0].message
    )
    assert [entry.number for entry in register.entries] == ["45"]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"\xd0\xcf\x11\xe0 old", "old Excel file"),
        (b"<html><table></table></html>", "web page"),
        (b"PK\x03\x04 broken", "damaged"),
        (b"\x00\x01\x02", "neither a CSV nor an Excel file"),
        (b"", "No table"),
        (b"hello", "No table"),
    ],
)
def test_wrong_files_get_a_helpful_message(content: bytes, message: str) -> None:
    with pytest.raises(UnreadableFileError, match=message):
        read(content)
