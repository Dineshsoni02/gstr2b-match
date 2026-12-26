"""The Excel file, read back the way another program would read it."""

import io
from datetime import datetime

from openpyxl import load_workbook

from gstr2b_match import samples, view
from gstr2b_match.dates import Month
from gstr2b_match.report import write_report
from gstr2b_match.store import Client
from gstr2b_match.workbench import Workbench

from .build import STRANGER, document, row, run

CLIENT = Client(1, samples.GSTIN, "Sample Stores")
NOVEMBER = Month(2026, 11)


def test_holds_every_line_and_the_same_sums_as_the_page(workbench: Workbench) -> None:
    client = workbench.open_sample()
    lines = workbench.lines(client, samples.MONTH)
    workbook = load_workbook(io.BytesIO(write_report(client, samples.MONTH, lines)))
    for summary in view.summarise(lines).values():
        header, *rows = workbook[summary.text.title].iter_rows(values_only=True)
        assert len(rows) == summary.lines
        credit = header.index("Credit")
        assert round(sum(float(str(cells[credit])) for cells in rows), 2) == float(summary.tax)
    titles = [sheet.title for sheet in workbook.worksheets]
    assert titles == ["Summary", *(text.title for text in view.GROUPS.values()), "Ask suppliers"]


def test_books_and_portal_stand_side_by_side() -> None:
    lines = run([row("INV/4853")], [document("INV/4835")])
    workbook = load_workbook(io.BytesIO(write_report(CLIENT, NOVEMBER, lines)))
    header, cells = workbook["To confirm"].iter_rows(values_only=True)
    found = dict(zip(header, cells, strict=True))
    assert (found["Books number"], found["2B number"]) == ("INV/4853", "INV/4835")
    assert found["Books place"] == "row 2"
    assert found["Books date"] == datetime(2026, 11, 10)  # noqa: DTZ001
    assert (found["2B taxable value"], found["2B CGST"], found["Credit"]) == (1000, 90, 180)


def test_text_never_becomes_a_formula() -> None:
    lines = run([row("=1+1", gstin=STRANGER), row("+2\x0b", gstin=STRANGER)], [])
    workbook = load_workbook(io.BytesIO(write_report(CLIENT, NOVEMBER, lines)))
    numbers = [cells[3] for cells in workbook["Only in the books"].iter_rows(min_row=2)]
    assert {(cell.value, cell.data_type) for cell in numbers} == {("=1+1", "s"), ("+2", "s")}
