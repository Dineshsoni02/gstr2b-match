"""What the pages and the Excel file show."""

from decimal import Decimal

import pytest

from gstr2b_match import view
from gstr2b_match.documents import BookEntry, Kind, PortalDocument
from gstr2b_match.matching.engine import Group, Line

from .build import SISTER, STRANGER, SUPPLIER, amounts, document, money, row, run

CREDIT_NOTE = Kind.CREDIT_NOTE


def marked(number: str, reported: str) -> tuple[str, str]:
    """Runs one pair and puts the parts that the other side does not have into brackets."""
    line = next(line for line in run([row(number)], [document(reported)]) if line.pair)
    assert line.booking and line.document
    books, portal = (
        "".join(f"[{text}]" if differs else text for text, differs in view.number_parts(line, side))
        for side in (line.booking, line.document)
    )
    return books, portal


@pytest.mark.parametrize(
    ("books", "portal"),
    [
        ("INV/45", "INV/45"),
        ("inv/45", "INV/45"),
        ("INV/4[53]", "INV/4[35]"),
        ("INV/[1]45", "INV/[7]45"),
        ("45", "[INV/]45"),
        ("INV-0045/26[-27]", "INV-0045/2[02]6"),
        ("[PUR-118]", "[INV/45]"),
    ],
)
def test_marks_the_characters_that_differ(books: str, portal: str) -> None:
    typed, reported = (text.replace("[", "").replace("]", "") for text in (books, portal))
    assert marked(typed, reported) == (books, portal)


def test_credit_notes_and_documents_without_credit() -> None:
    lines = run(
        [row("INV/1"), row("CN/1", kind=CREDIT_NOTE), row("INV/2"), row("INV/3", gstin=STRANGER)],
        [
            document("INV/1"),
            document("CN/1", value=amounts("100", "9", "9"), kind=CREDIT_NOTE),
            document("INV/2", reason="the supplier filed after the yearly cut-off date"),
        ],
    )
    summaries = view.summarise(lines)
    assert summaries[Group.MATCHED].tax == money("180")
    assert summaries[Group.MATCHED].without_credit == 1
    assert summaries[Group.QUESTION].lines + summaries[Group.DIFFERENCE].lines == 1
    assert view.credit_of(next(line for line in lines if line.group is Group.BOOKS_ONLY)) == 180
    noted = [summary for summary in summaries.values() if summary.credit_notes]
    assert [(summary.tax, summary.credit_notes) for summary in noted] == [
        (money("-18"), money("18"))
    ]


def test_a_double_booking_puts_no_credit_at_stake() -> None:
    lines = run([row("INV/1", at=2), row("INV/1", at=3)], [document("INV/1")])
    books_only = view.summarise(lines)[Group.BOOKS_ONLY]
    assert (books_only.lines, books_only.tax) == (1, money("0"))


def numbers(lines: list[Line], **filters: str) -> list[str]:
    chosen = view.select(lines, view.Filters(Group.DIFFERENCE, **filters))
    return [line.document.number for line in chosen if line.document]


def test_search_filter_and_order() -> None:
    lines = run(
        [
            row("INV/1", "2026-11-03"),
            row("INV/2", value=amounts("150000", "13500", "13500")),
            row("INV/3", gstin=SISTER),
        ],
        [
            document("INV/1", "2026-11-09"),
            document("INV/2", value=amounts("150000", "13600", "13600")),
            document("INV/3"),
        ],
    )
    assert numbers(lines) == ["INV/1", "INV/2", "INV/3"]
    assert numbers(lines, sort="tax") == ["INV/2", "INV/1", "INV/3"]
    assert numbers(lines, difference="date") == ["INV/1"]
    assert numbers(lines, difference="tax") == ["INV/2"]
    assert numbers(lines, difference="gstin") == ["INV/3"]
    assert numbers(lines, search="1,50,000") == ["INV/2"]
    assert numbers(lines, search="steel inv/3") == ["INV/3"]
    assert numbers(lines, search=SISTER.lower()) == ["INV/3"]
    assert numbers(lines, search="nothing") == []


def test_long_lists_come_in_chunks() -> None:
    lines = run([row(f"INV/{n}", gstin=STRANGER) for n in range(1, 251)], [])
    filters = view.Filters(Group.BOOKS_ONLY)
    chunks = [view.chunk_of(lines, filters, start) for start in (0, 100, 200)]
    assert [(len(chunk.lines), chunk.next_start) for chunk in chunks] == [
        (100, 100),
        (100, 200),
        (50, None),
    ]
    assert len({view.line_id(line) for chunk in chunks for line in chunk.lines}) == 250


def requests_for(
    rows: list[BookEntry], documents: list[PortalDocument]
) -> list[view.SupplierRequest]:
    return view.supplier_requests(run(rows, documents), "Sample Stores", "27SAMXP1234L1ZH")


def test_asks_every_supplier_once_for_all_that_is_missing() -> None:
    half = amounts("500", "45", "45")
    requests = requests_for(
        [
            row("INV/8", "2026-11-20"),
            row("INV/7", "2026-11-05", half, at=3),
            row("INV/7", "2026-11-05", amounts("300", "27", "27"), at=4),  # a second tax rate
            row("INV/9", gstin=STRANGER, value=amounts("9000", "810", "810")),
            row("INV/1"),
        ],
        [document("INV/1")],
    )
    assert [(r.gstin, r.invoices, r.tax) for r in requests] == [
        (STRANGER, 1, money("1620")),
        (SUPPLIER, 2, money("324")),
    ]
    assert requests[1].message == (
        "Hello,\n\n"
        "These invoices are in our books, but not in our GSTR-2B:\n\n"
        "- INV/7 of 05-11-2026, taxable value 800.00, GST 144.00\n"
        "- INV/8 of 20-11-2026, taxable value 1,000.00, GST 180.00\n\n"
        "Please check if you reported them in your GSTR-1 with our GSTIN 27SAMXP1234L1ZH. "
        "If not, please add them to your next return and tell us when it is filed.\n\n"
        "Thank you\nSample Stores"
    )
    assert "This invoice is in our books" in requests[0].message


def test_does_not_ask_for_what_no_credit_depends_on() -> None:
    no_tax = amounts("1000", "0", "0")
    rows = [
        row("INV/1", at=2),
        row("INV/1", at=3),  # booked again
        row("CN/1", kind=CREDIT_NOTE),
        row("INV/2", value=no_tax),
    ]
    assert requests_for(rows, [document("INV/1")]) == []


def test_warns_before_a_wrong_gstin_is_asked() -> None:
    requests = requests_for([row("INV/1", gstin=SUPPLIER[:-1] + "Q")], [])
    assert [request.problem for request in requests] == ["fails the check digit"]
    assert sum((request.tax for request in requests), Decimal(0)) == 180
