"""GSTR-2B as JSON and as Excel. The samples follow the schema and workbook of GSTN's own tool."""

import io
import json
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from evaluation.files import OTHER_PLACE, TOO_LATE, register_csv, statement_json, statement_xlsx
from gstr2b_match.dates import Month
from gstr2b_match.documents import Kind, PortalDocument, with_keys
from gstr2b_match.reading import UnreadableFileError
from gstr2b_match.reading.portal_excel import read_portal_excel
from gstr2b_match.reading.portal_json import read_portal_json
from gstr2b_match.reading.statement import REJECTED

from .build import STRANGER, SUPPLIER, amounts, document, money, row

CLIENT = "27SAMXP1234L1ZH"
NOVEMBER = Month(2026, 11)
FILED = date(2026, 12, 9)
INTERSTATE = amounts("2500.55", "0", "0", "450.10")
DOCUMENTS = [
    replace(item, filed_on=FILED)
    for item in (
        document("INV/45"),
        document("0046/26-27", "2026-11-12", INTERSTATE, STRANGER, reason=TOO_LATE),
        document("INV/47", reason=OTHER_PLACE),
        document("INV/40R", before="INV/40"),
        document("CN/3", kind=Kind.CREDIT_NOTE),
        document("DN/4", kind=Kind.DEBIT_NOTE),
        document("CN/2A", kind=Kind.CREDIT_NOTE, before="CN/2"),
        replace(document("INV/50"), reverse_charge=True),
    )
]


def sorted_by_number(documents: list[PortalDocument]) -> list[PortalDocument]:
    return sorted(documents, key=lambda item: item.number)


def raw(documents: list[PortalDocument] = DOCUMENTS) -> dict[str, Any]:
    root: dict[str, Any] = json.loads(statement_json(documents, CLIENT, NOVEMBER))
    return root


def test_json_and_excel_give_the_same_documents() -> None:
    from_json = read_portal_json([statement_json(DOCUMENTS, CLIENT, NOVEMBER)])
    from_excel = read_portal_excel(statement_xlsx(DOCUMENTS, CLIENT, NOVEMBER))
    expected = sorted_by_number(with_keys(DOCUMENTS))
    assert sorted_by_number(from_json.documents) == expected
    assert sorted_by_number(from_excel.documents) == expected
    for statement in (from_json, from_excel):
        assert (statement.gstin, statement.month) == (CLIENT, NOVEMBER)
        assert statement.generated_on == date(2026, 12, 14)


def test_a_strange_generation_date_does_not_stop_the_file() -> None:
    for strange in ({"gendt": "soon"}, {"gendt": None}):
        root = raw()
        root["data"] |= strange
        statement = read_portal_json([json.dumps(root).encode()])
        assert statement.generated_on is None
        assert len(statement.documents) == len(DOCUMENTS)


def test_rejected_documents_are_kept_with_their_reason() -> None:
    rejected = replace(document("INV/60", reason=REJECTED), filed_on=FILED)
    content = statement_json([*DOCUMENTS, rejected], CLIENT, NOVEMBER)
    assert "docRejdata" in json.loads(content)["data"]
    found = {item.number: item for item in read_portal_json([content]).documents}
    assert found["INV/60"].no_credit_reason == REJECTED
    assert found["INV/45"].no_credit_reason == ""


def test_other_tables_are_counted_and_not_dropped_silently() -> None:
    root = raw()
    root["data"]["docdata"]["impg"] = [{"boenum": "1"}, {"boenum": "2"}]
    root["data"]["docdata"]["isd"] = [{"ctin": SUPPLIER, "doclist": [{}, {}, {}]}]
    statement = read_portal_json([json.dumps(root).encode()])
    assert statement.not_compared == {"impg": 2, "isd": 3}


def test_files_made_before_october_2024_have_amounts_per_rate() -> None:
    root = raw([DOCUMENTS[0]])
    invoice = root["data"]["docdata"]["b2b"][0]["inv"][0]
    for name in ("txval", "igst", "cgst", "sgst", "cess"):
        del invoice[name]
    invoice["items"] = [
        {"num": 1, "rt": 18, "txval": 600, "cgst": 54, "sgst": 54},
        {"num": 2, "rt": 18, "txval": 400.10, "cgst": 36, "sgst": 36},
    ]
    found = read_portal_json([json.dumps(root).encode()]).documents[0]
    assert found.amounts == amounts("1000.10", "90", "90")


def test_amounts_do_not_pass_through_binary_numbers() -> None:
    exact = "12345678901234567.89"  # more digits than a float can hold
    content = json.dumps(raw([DOCUMENTS[0]])).replace('"txval": 1000.0', f'"txval": {exact}')
    assert read_portal_json([content.encode()]).documents[0].amounts.taxable == money(exact)


def test_supplier_without_a_name_is_fine() -> None:
    root = raw([DOCUMENTS[0]])
    root["data"]["docdata"]["b2b"][0]["trdnm"] = None
    assert read_portal_json([json.dumps(root).encode()]).documents[0].supplier == ""


def test_split_statement_needs_all_its_files() -> None:
    parts = []
    for item in DOCUMENTS[:2]:
        root = raw([item])
        root["data"]["fc"] = 2
        parts.append(json.dumps(root).encode())
    cover = json.dumps(
        {"data": {"gstin": CLIENT, "rtnprd": "112026", "itcsumm": {}, "fc": 2}}
    ).encode()
    assert len(read_portal_json([cover, *parts]).documents) == 2
    with pytest.raises(UnreadableFileError, match="split this GSTR-2B into 2 files, but 1"):
        read_portal_json([cover, parts[0]])


def test_files_of_two_months_do_not_mix() -> None:
    other = statement_json(DOCUMENTS, CLIENT, Month(2026, 10))
    with pytest.raises(UnreadableFileError, match="different months"):
        read_portal_json([statement_json(DOCUMENTS, CLIENT, NOVEMBER), other])


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"not json", "not a GSTR-2B file"),
        (b"[1, 2]", "not a GSTR-2B file"),
        (b'{"data": {"gstin": "x"}}', "not a GSTR-2B file"),
        (b'{"data": {"gstin": "x", "rtnprd": "112026", "b2b": []}}', "is not GSTR-2B"),
        (b'{"data": {"gstin": "x", "rtnprd": "2026", "docdata": {}}}', "not a month"),
    ],
)
def test_wrong_json_gets_a_helpful_message(content: bytes, message: str) -> None:
    with pytest.raises(UnreadableFileError, match=message):
        read_portal_json([content])


def test_broken_document_is_named() -> None:
    root = raw([DOCUMENTS[0]])
    root["data"]["docdata"]["b2b"][0]["inv"][0]["dt"] = "31-02-2026"
    with pytest.raises(UnreadableFileError, match=r"INV/45 in table B2B .* is not a date"):
        read_portal_json([json.dumps(root).encode()])


def test_empty_month_has_no_documents() -> None:
    root = {"data": {"gstin": CLIENT, "rtnprd": "112026", "docdata": {}}}
    assert read_portal_json([json.dumps(root).encode()]).documents == []


def test_excel_with_one_row_per_rate_is_added_up() -> None:
    workbook = load_workbook(io.BytesIO(statement_xlsx([DOCUMENTS[0]], CLIENT, NOVEMBER)))
    sheet = workbook["B2B"]
    sheet.insert_cols(9)  # older files have the rate before the taxable value
    sheet["I5"] = "Rate(%)"
    sheet.append([cell.value for cell in sheet[7]])
    sheet["I7"], sheet["I8"] = 18, 5
    sheet["J8"], sheet["L8"], sheet["M8"] = 200, 5, 5
    buffer = io.BytesIO()
    workbook.save(buffer)
    (found,) = read_portal_excel(buffer.getvalue()).documents
    assert found.amounts == amounts("1200", "95", "95")


def test_excel_has_sheets_for_rejected_documents() -> None:
    workbook = load_workbook(io.BytesIO(statement_xlsx([DOCUMENTS[0]], CLIENT, NOVEMBER)))
    workbook["B2B"].title = "B2B-Rejected"
    buffer = io.BytesIO()
    workbook.save(buffer)
    (found,) = read_portal_excel(buffer.getvalue()).documents
    assert (found.number, found.no_credit_reason) == ("INV/45", REJECTED)


def test_excel_counts_sheets_that_are_not_compared() -> None:
    workbook = load_workbook(io.BytesIO(statement_xlsx(DOCUMENTS, CLIENT, NOVEMBER)))
    for name in ("IMPG", "ECO", "ECO-Rejected"):
        sheet = workbook.create_sheet(name)
        sheet.append(["Date", "Place"])
        sheet.append(["03/11/2026", "INNSA1"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    assert read_portal_excel(buffer.getvalue()).not_compared == {"impg": 1, "ecom": 2}


def test_other_excel_files_are_refused() -> None:
    buffer = io.BytesIO()
    Workbook().save(buffer)
    with pytest.raises(UnreadableFileError, match="no sheet called B2B"):
        read_portal_excel(buffer.getvalue())
    with pytest.raises(UnreadableFileError, match="no sheet called B2B"):
        read_portal_excel(register_csv([row("45")]))
