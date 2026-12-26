"""Files, answers and months of a client, from the upload to the result."""

from dataclasses import replace
from datetime import date

import pytest

from evaluation.files import register_csv, register_xlsx, statement_json
from gstr2b_match import samples
from gstr2b_match.dates import Month
from gstr2b_match.documents import BookEntry, PortalDocument
from gstr2b_match.matching.engine import Line, Pair
from gstr2b_match.reading import UnreadableFileError
from gstr2b_match.reading.register import Column
from gstr2b_match.store import Client, DuplicateClientError
from gstr2b_match.workbench import Change, Workbench, WrongInputError

from .build import STRANGER, amounts, document, row, summary

OCTOBER, NOVEMBER = Month(2026, 10), Month(2026, 11)
TYPO = ("question", "4812", "4821")  # one swap, so the program has to ask


def upload_books(
    workbench: Workbench, client: Client, rows: list[BookEntry], month: Month = NOVEMBER
) -> Change | None:
    change = workbench.upload_register(client, month, "books.xlsx", register_xlsx(rows, ()))
    choice = workbench.column_choice(client, month)
    assert choice is not None
    if not workbench.is_read(client, month):
        workbench.choose_columns(client, month, choice.chosen)
    return change


def upload_portal(
    workbench: Workbench, client: Client, documents: list[PortalDocument], month: Month = NOVEMBER
) -> Change | None:
    filed = [replace(item, filed_on=date(2026, 12, 9)) for item in documents]
    content = statement_json(filed, client.gstin, month)
    return workbench.upload_statement(client, month, [("2b.json", content)])


def pair_of(lines: list[Line], number: str) -> Pair:
    line = next(line for line in lines if line.booking and line.booking.number == number)
    assert line.pair is not None
    return line.pair


def test_columns_are_asked_once_and_remembered(workbench: Workbench, client: Client) -> None:
    books = [row("INV/1")]
    workbench.upload_register(client, OCTOBER, "october.csv", register_csv(books))
    assert not workbench.is_read(client, OCTOBER)
    choice = workbench.column_choice(client, OCTOBER)
    assert choice is not None and choice.chosen[Column.NUMBER] == "Supplier Invoice No."
    workbench.choose_columns(client, OCTOBER, choice.chosen)
    workbench.upload_register(client, NOVEMBER, "november.csv", register_csv(books))
    assert workbench.is_read(client, NOVEMBER)

    renamed = register_csv(books).replace(b"Supplier Invoice No.", b"Bill No.")
    workbench.upload_register(client, NOVEMBER, "renamed.csv", renamed)
    assert not workbench.is_read(client, NOVEMBER)
    new_choice = workbench.column_choice(client, NOVEMBER)
    assert new_choice is not None
    assert new_choice.chosen == {**choice.chosen, Column.NUMBER: "Bill No."}


def test_refuses_columns_without_the_necessary_ones(workbench: Workbench, client: Client) -> None:
    workbench.upload_register(client, NOVEMBER, "books.csv", register_csv([row("INV/1")]))
    with pytest.raises(WrongInputError, match="invoice number"):
        workbench.choose_columns(client, NOVEMBER, {Column.GSTIN: "GSTIN/UIN"})


def test_answers_survive_a_newer_file(workbench: Workbench, client: Client) -> None:
    other = amounts("777", "70", "70")
    upload_books(workbench, client, [row("4812"), row("9143", value=other)])
    documents = [document("4821"), document("9134", value=other)]
    upload_portal(workbench, client, documents)
    lines = workbench.lines(client, NOVEMBER)
    assert summary(lines) == {TYPO, ("question", "9143", "9134")}
    workbench.answer(client, pair_of(lines, "4812"), True)
    workbench.answer(client, pair_of(lines, "9143"), False)
    answered = {
        ("matched", "4812", "4821"),
        ("books-only", "9143", ""),
        ("portal-only", "", "9134"),
    }
    assert summary(workbench.lines(client, NOVEMBER)) == answered

    late = document("INV/7", gstin=STRANGER)
    change = upload_portal(workbench, client, [late, *reversed(documents)])
    assert change == Change(new=1, gone=0, answers_kept=2, answers_lost=0)
    assert summary(workbench.lines(client, NOVEMBER)) == answered | {("portal-only", "", "INV/7")}

    change = upload_books(workbench, client, [row("9143", value=other), row("4812")])
    assert change == Change(new=0, gone=0, answers_kept=2, answers_lost=0)
    assert summary(workbench.lines(client, NOVEMBER)) == answered | {("portal-only", "", "INV/7")}


def test_asks_again_if_the_invoice_changed(workbench: Workbench, client: Client) -> None:
    upload_books(workbench, client, [row("4812")])
    upload_portal(workbench, client, [document("4821")])
    workbench.answer(client, pair_of(workbench.lines(client, NOVEMBER), "4812"), True)
    change = upload_portal(workbench, client, [document("4821", value=amounts("1000.40"))])
    assert change == Change(new=1, gone=1, answers_kept=0, answers_lost=1)
    assert summary(workbench.lines(client, NOVEMBER)) == {TYPO}


def test_an_answer_can_be_taken_back(workbench: Workbench, client: Client) -> None:
    upload_books(workbench, client, [row("4812")])
    upload_portal(workbench, client, [document("4821")])
    pair = pair_of(workbench.lines(client, NOVEMBER), "4812")
    workbench.answer(client, pair, False)
    books_only = workbench.lines(client, NOVEMBER)[0]
    assert [item.number for item in books_only.rejected] == ["4821"]
    workbench.answer(client, pair, None)
    assert summary(workbench.lines(client, NOVEMBER)) == {TYPO}


def test_open_invoices_take_part_in_the_next_month(workbench: Workbench, client: Client) -> None:
    filed_late = row("INV/1", "2026-10-20", at=2)
    booked_late = document("INV/2", "2026-10-25", amounts("50", "4.5", "4.5"))
    upload_books(workbench, client, [filed_late], OCTOBER)
    upload_portal(workbench, client, [booked_late], OCTOBER)
    upload_books(workbench, client, [row("INV/2", "2026-10-25", amounts("50", "4.5", "4.5"))])
    upload_portal(workbench, client, [document("INV/1", "2026-10-20")])

    lines = workbench.lines(client, NOVEMBER)
    assert summary(lines) == {("matched", "INV/1", "INV/1"), ("matched", "INV/2", "INV/2")}
    texts = {line.booking.place + " | " + " ".join(line.notes) for line in lines if line.booking}
    assert texts == {
        "row 2 of October 2026 | ",
        "row 2 | It is in the GSTR-2B of October 2026.",
    }


def test_only_open_credit_is_carried_into_the_next_month(
    workbench: Workbench, client: Client
) -> None:
    october = [
        row("INV/1", "2026-10-20", at=2),
        row("INV/1", "2026-10-20", at=3),  # booked again
        row("INV/2", "2026-10-21", amounts("800", "0", "0"), at=4),  # no tax, so no credit
    ]
    upload_books(workbench, client, october, OCTOBER)
    upload_portal(workbench, client, [document("INV/1", "2026-10-20")], OCTOBER)
    upload_books(workbench, client, [row("INV/9")])
    upload_portal(workbench, client, [document("INV/9")])
    assert summary(workbench.lines(client, OCTOBER)) == {
        ("matched", "INV/1", "INV/1"),
        ("books-only", "INV/1", ""),
        ("books-only", "INV/2", ""),
    }
    assert summary(workbench.lines(client, NOVEMBER)) == {("matched", "INV/9", "INV/9")}


def test_a_rejected_pair_does_not_come_back_next_month(
    workbench: Workbench, client: Client
) -> None:
    upload_books(workbench, client, [row("4812", "2026-10-20")], OCTOBER)
    upload_portal(workbench, client, [document("4821", "2026-10-20")], OCTOBER)
    workbench.answer(client, pair_of(workbench.lines(client, OCTOBER), "4812"), False)
    upload_books(workbench, client, [row("INV/1", gstin=STRANGER)])
    upload_portal(workbench, client, [document("INV/1", gstin=STRANGER)])
    assert summary(workbench.lines(client, NOVEMBER)) == {
        ("matched", "INV/1", "INV/1"),
        ("books-only", "4812", ""),
        ("portal-only", "", "4821"),
    }


def test_open_invoices_end_with_the_right_to_the_credit(
    workbench: Workbench, client: Client
) -> None:
    """Section 16(4): 30 November after the financial year, so October is the last return."""
    march, october, november = Month(2026, 3), Month(2026, 10), Month(2026, 11)
    upload_books(workbench, client, [row("INV/1", "2026-03-20")], march)
    upload_portal(workbench, client, [], march)
    for month in (october, november):
        upload_books(workbench, client, [row("INV/9", "2026-10-01")], month)
        upload_portal(workbench, client, [document("INV/9", "2026-10-01")], month)
    assert ("books-only", "INV/1", "") in summary(workbench.lines(client, october))
    assert ("books-only", "INV/1", "") not in summary(workbench.lines(client, november))


def test_refuses_files_of_another_client_or_month(workbench: Workbench, client: Client) -> None:
    content = statement_json([], STRANGER, NOVEMBER)
    with pytest.raises(UnreadableFileError, match=f"belongs to {STRANGER}, not to Sample Stores"):
        workbench.upload_statement(client, NOVEMBER, [("2b.json", content)])
    content = statement_json([], client.gstin, OCTOBER)
    with pytest.raises(UnreadableFileError, match="is for October 2026, not for November 2026"):
        workbench.upload_statement(client, NOVEMBER, [("2b.json", content)])


def test_an_unreadable_file_changes_nothing(workbench: Workbench, client: Client) -> None:
    upload_books(workbench, client, [row("INV/1")])
    upload_portal(workbench, client, [document("INV/1")])
    before = summary(workbench.lines(client, NOVEMBER))
    with pytest.raises(UnreadableFileError):
        workbench.upload_register(client, NOVEMBER, "books.xlsx", b"PK\x03\x04 broken")
    with pytest.raises(UnreadableFileError):
        workbench.upload_statement(client, NOVEMBER, [("2b.json", b"{")])
    assert summary(workbench.lines(client, NOVEMBER)) == before


def test_amounts_and_dates_come_back_exactly(workbench: Workbench, client: Client) -> None:
    books = row("INV/1", value=amounts("12345678.10", "0.05", "0.05"))
    upload_books(workbench, client, [books])
    stored = workbench.store.entries(client.id, NOVEMBER)
    assert [replace(entry, key="") for entry in stored] == [books]


def test_deleting_a_client_removes_every_trace(workbench: Workbench, client: Client) -> None:
    kept = workbench.add_client(STRANGER, "Other Stores")
    for owner in (client, kept):
        upload_books(workbench, owner, [row("4812")])
        upload_portal(workbench, owner, [document("4821")])
    workbench.answer(client, pair_of(workbench.lines(client, NOVEMBER), "4812"), True)
    workbench.delete_client(client)

    assert workbench.store.clients() == [kept]
    assert workbench.store.answers(client.id) == {}
    assert summary(workbench.lines(kept, NOVEMBER)) == {TYPO}
    workbench.delete_client(kept)
    content = workbench.store.path.read_bytes()
    for trace in ("Sample Stores", client.gstin, "Steel Supplier", "4812", "4821", "books.xlsx"):
        assert trace.encode() not in content
    assert list(workbench.store.path.parent.iterdir()) == [workbench.store.path]


def test_a_client_needs_a_valid_gstin_and_a_name(workbench: Workbench, client: Client) -> None:
    with pytest.raises(WrongInputError, match="fails the check digit"):
        workbench.add_client("27SAMXP1234L1ZG", "Sample Stores")
    with pytest.raises(WrongInputError, match="name is missing"):
        workbench.add_client(STRANGER, "  ")
    with pytest.raises(DuplicateClientError):
        workbench.add_client(client.gstin.lower(), "Again")


def test_the_sample_client_shows_every_group(workbench: Workbench) -> None:
    sample = workbench.open_sample()
    groups = [line.group for line in workbench.lines(sample, samples.MONTH)]
    assert {group: groups.count(group) for group in set(groups)}.keys() == {
        "matched",
        "difference",
        "question",
        "books-only",
        "portal-only",
    }
    assert workbench.open_sample() == sample
    newer = [(samples.NEWER_STATEMENT, samples.read(samples.NEWER_STATEMENT))]
    change = workbench.upload_statement(sample, samples.MONTH, newer)
    assert change is not None and (change.new, change.gone) == (1, 1)
