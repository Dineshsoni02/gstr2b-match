"""The matching as a whole. Every test is a situation that an accountant knows."""

from random import Random

from evaluation.generator import make_case
from evaluation.kinds import TUNED
from gstr2b_match.documents import Kind
from gstr2b_match.matching.engine import Group, Line, match

from .build import (
    SISTER,
    STRANGER,
    SUPPLIER,
    amounts,
    document,
    row,
    run,
    summary,
)

INTERSTATE = amounts(cgst="0", sgst="0", igst="180")
OTHER = amounts("7431.18", "668.81", "668.81")
AUTOMATIC = {Group.MATCHED, Group.DIFFERENCE}


def only(lines: list[Line]) -> Line:
    assert len(lines) == 1, summary(lines)
    return lines[0]


def test_everything_agrees() -> None:
    line = only(run([row("INV/45")], [document("INV/45")]))
    assert line.group is Group.MATCHED
    assert line.reason == "Supplier, number, date and tax are the same."


def test_number_written_differently_is_still_matched() -> None:
    line = only(run([row("INV-45")], [document("INV/26-27/0045")]))
    assert line.group is Group.MATCHED
    assert line.reason == "Same supplier, date and tax; the numbers differ only in the year."


def test_only_the_running_number_needs_equal_amounts() -> None:
    assert only(run([row("45")], [document("INV/26-27/0045")])).group is Group.MATCHED
    other = only(run([row("45", value=OTHER)], [document("INV/26-27/0045")]))
    assert other.group is Group.QUESTION
    months_ago = only(run([row("45")], [document("INV/26-27/0045", "2026-09-01")]))
    assert months_ago.group is Group.QUESTION


def test_rounded_tax_is_matched() -> None:
    line = only(
        run([row("45", value=amounts("1000", "90", "90"))],
            [document("45", value=amounts("1000.40", "90.04", "90.04"))])
    )  # fmt: skip
    assert line.group is Group.MATCHED
    assert "differ only by rounding" in line.reason


def test_an_amount_is_found_even_if_rounding_crosses_a_rupee() -> None:
    line = only(
        run([row("V-9001", value=amounts("1000", "90", "90"))],
            [document("INV/0045", value=amounts("999.80", "89.98", "89.98"))])
    )  # fmt: skip
    assert line.group is Group.QUESTION


def test_tax_and_date_must_not_both_differ() -> None:
    line = only(run([row("45", "2026-11-14", amounts("1000", "60", "60"))], [document("45")]))
    assert line.group is Group.QUESTION


def test_differences_are_named() -> None:
    later = only(run([row("45", "2026-11-14")], [document("45")]))
    assert (later.group, later.reason) == (
        Group.DIFFERENCE,
        "Same supplier, number and tax; the date in the books is 4 days later.",
    )
    head = only(run([row("45", value=INTERSTATE)], [document("45")]))
    assert (head.group, head.reason) == (
        Group.DIFFERENCE,
        "Same supplier, number and date; the books have IGST, GSTR-2B has CGST and SGST.",
    )
    rate = only(run([row("45", value=amounts("1000", "60", "60"))], [document("45")]))
    assert (rate.group, rate.reason) == (
        Group.DIFFERENCE,
        "Same supplier, number and date; the tax in GSTR-2B is 60.00 higher.",
    )
    state = only(run([row("45", gstin=SISTER)], [document("45")]))
    assert state.group is Group.DIFFERENCE
    assert "same company in another state" in state.reason


def test_typing_mistake_in_the_gstin() -> None:
    wrong = SUPPLIER.replace("1234", "1284")
    line = only(run([row("45", gstin=wrong)], [document("45")]))
    assert line.group is Group.DIFFERENCE
    assert "one character of the GSTIN is wrong" in line.reason


def test_mistyped_number_is_a_question_even_if_all_else_agrees() -> None:
    wrong = only(run([row("INV/0046")], [document("INV/0045")]))
    assert wrong.group is Group.QUESTION
    assert wrong.reason == "Same supplier, date and tax; the numbers differ in one character."
    swapped = only(run([row("INV/0054")], [document("INV/0045")]))
    assert swapped.group is Group.QUESTION
    assert swapped.reason == (
        "Same supplier, date and tax; two neighbouring characters of the number are swapped."
    )


def test_gstin_of_another_supplier_is_a_question() -> None:
    line = only(run([row("45", gstin=STRANGER)], [document("45")]))
    assert line.group is Group.QUESTION


def test_wrong_gstin_needs_number_amounts_and_date() -> None:
    for wrong in (SISTER, SUPPLIER.replace("1234", "1284")):
        assert only(run([row("45", gstin=wrong)], [document("45")])).group is Group.DIFFERENCE
        later = only(run([row("45", "2026-11-14", gstin=wrong)], [document("45")]))
        assert later.group is Group.QUESTION


def test_same_number_but_another_amount_and_date_is_a_question() -> None:
    line = only(run([row("45", "2026-11-20", OTHER)], [document("45")]))
    assert line.group is Group.QUESTION


def test_other_invoice_of_the_supplier_is_not_suggested() -> None:
    lines = run([row("45", "2026-11-20", OTHER)], [document("873")])
    assert summary(lines) == {("books-only", "45", ""), ("portal-only", "", "873")}


def test_a_regular_bill_is_not_taken_for_the_next_one() -> None:
    """The supplier bills the same amount every week, so the amount says little."""
    lines = run(
        [row("INV/101", "2026-11-03"), row("INV/103", "2026-11-17", at=3)],
        [document("INV/101", "2026-11-03"), document("INV/102", "2026-11-10")],
    )
    assert summary(lines) == {
        ("matched", "INV/101", "INV/101"),
        ("books-only", "INV/103", ""),
        ("portal-only", "", "INV/102"),
    }


def test_two_equal_candidates_are_a_question() -> None:
    lines = run([row("45")], [document("A/45"), document("B/45")])
    question = next(line for line in lines if line.group is Group.QUESTION)
    assert "Not certain" in question.notes[0]
    assert {line.group for line in lines} == {Group.QUESTION, Group.PORTAL_ONLY}


def test_an_answer_can_settle_the_rest() -> None:
    rows, documents = [row("45")], [document("A/45"), document("B/45")]
    question = next(line for line in run(rows, documents) if line.group is Group.QUESTION)
    assert question.booking
    assert question.document
    lines = run(rows, documents, rejected=((question.booking.key, question.document.key),))
    assert {line.group for line in lines} == {Group.MATCHED, Group.PORTAL_ONLY}


def test_best_for_all_not_best_for_each() -> None:
    """0046 was typed for 0045. Looking up numbers would pair it with the wrong invoice."""
    rows = [row("0046", "2026-11-03", OTHER, at=2)]
    documents = [document("0045", "2026-11-03", OTHER), document("0046", "2026-11-09")]
    lines = run(rows, documents)
    assert ("question", "0046", "0045") in summary(lines)
    assert ("portal-only", "", "0046") in summary(lines)


def test_rejected_pair_never_comes_back() -> None:
    rows, documents = [row("INV/0054")], [document("INV/0045")]
    line = only(run(rows, documents))
    assert line.booking
    assert line.document
    lines = run(rows, documents, rejected=((line.booking.key, line.document.key),))
    assert summary(lines) == {("books-only", "INV/0054", ""), ("portal-only", "", "INV/0045")}


def test_confirmed_pair_is_matched_whatever_it_looks_like() -> None:
    rows, documents = [row("PUR-9", value=OTHER)], [document("INV/0045")]
    books, portal = run(rows, documents)
    assert books.booking
    assert portal.document
    line = only(run(rows, documents, confirmed=((books.booking.key, portal.document.key),)))
    assert (line.group, line.confirmed) == (Group.DIFFERENCE, True)


def test_invoice_in_two_rows_is_compared_by_its_sum() -> None:
    parts = amounts("600", "54", "54"), amounts("400", "36", "36")
    line = only(run([row("45", value=parts[0]), row("45", value=parts[1])], [document("45")]))
    assert line.group is Group.MATCHED
    assert line.booking
    assert len(line.booking.rows) == 2
    assert line.notes == ("Booked in 2 rows, compared by their sum.",)


def test_two_equal_halves_are_one_invoice_and_not_a_repeat() -> None:
    half = amounts("500", "45", "45")
    line = only(run([row("45", value=half), row("45", value=half)], [document("45")]))
    assert line.group is Group.MATCHED


def test_two_rows_whose_sum_does_not_fit_are_a_question() -> None:
    parts = amounts("600", "54", "54"), amounts("500", "45", "45")
    line = only(run([row("45", value=parts[0]), row("45", value=parts[1])], [document("45")]))
    assert line.group is Group.QUESTION
    assert "the taxable value is 1,100.00 in the books and 1,000.00 in GSTR-2B" in line.reason


def test_booked_twice_counts_once() -> None:
    lines = run([row("INV/45", at=2), row("INV-45", at=3)], [document("INV/45")])
    assert summary(lines) == {("matched", "INV/45", "INV/45"), ("books-only", "INV-45", "")}
    repeated = next(line for line in lines if line.repeated)
    assert repeated.reason == (
        "Booked again: the same invoice as row 2. The credit counts only once."
    )


def test_booked_twice_on_another_day_counts_once() -> None:
    lines = run([row("45", "2026-11-19", at=2), row("45", at=3)], [document("45")])
    matched = next(line for line in lines if line.group is Group.MATCHED)
    assert matched.booking
    assert matched.booking.rows[0].row == 3  # the row with the date of the invoice
    assert [line.repeated for line in lines if not line.document] == [True]


def test_booked_twice_and_in_two_rows() -> None:
    parts = amounts("600", "54", "54"), amounts("400", "36", "36")
    rows = [row("45", value=parts[0], at=2), row("45", value=parts[1], at=3)]
    lines = run([*rows, row("45", value=parts[0], at=4)], [document("45")])
    assert summary(lines) == {("matched", "45", "45"), ("books-only", "45", "")}


def test_row_that_seems_repeated_may_be_another_invoice() -> None:
    """The supplier bills the same amount twice a month, and 0025 was typed as 0035."""
    rows = [row("0035", "2026-11-02", at=2), row("0035", "2026-11-04", at=3)]
    documents = [document("0025", "2026-11-02"), document("0035", "2026-11-04")]
    lines = run(rows, documents)
    pairs = {
        (line.booking.rows[0].row, line.document.number, line.group)
        for line in lines
        if line.booking and line.document
    }
    assert pairs == {(3, "0035", Group.MATCHED), (2, "0025", Group.QUESTION)}


def test_credit_note_is_never_matched_with_an_invoice() -> None:
    note = document("45", kind=Kind.CREDIT_NOTE)
    line = only(run([row("45")], [note]))
    assert line.group is Group.QUESTION
    assert "the books have an invoice, the supplier filed a credit note" in line.reason
    assert only(run([row("45", kind=Kind.CREDIT_NOTE)], [note])).group is Group.MATCHED


def test_invoice_and_credit_note_with_one_number_stay_apart() -> None:
    rows = [row("45", at=2), row("45", kind=Kind.CREDIT_NOTE, at=3)]
    lines = run(rows, [document("45"), document("45", kind=Kind.CREDIT_NOTE)])
    assert [line.group for line in lines] == [Group.MATCHED, Group.MATCHED]
    assert all(
        line.booking and line.document and line.booking.kind is line.document.kind for line in lines
    )


def test_amended_document_is_found_under_its_old_number() -> None:
    line = only(run([row("45")], [document("45R", before="45")]))
    assert line.group is Group.MATCHED
    assert line.notes == ("The supplier amended it. Before, it was 45 of 10-11-2026.",)


def test_amendment_replaces_the_document_in_the_same_file() -> None:
    lines = run([row("45")], [document("45"), document("45", value=OTHER, before="45")])
    line = only(lines)
    assert line.group is Group.DIFFERENCE
    assert line.document
    assert line.document.is_amendment


def test_same_number_of_last_year_is_another_invoice() -> None:
    lines = run([row("45", "2026-11-10")], [document("45", "2026-03-10", OTHER)])
    assert Group.MATCHED not in {line.group for line in lines}
    assert Group.DIFFERENCE not in {line.group for line in lines}


def test_reasons_for_leftovers() -> None:
    lines = run(
        [
            row("45", gstin=SUPPLIER.replace("1234", "1284"), at=2),
            row("46", value=amounts("800", "0", "0"), at=3),
        ],
        [document("99", value=OTHER, gstin=STRANGER, reason="the supplier filed too late")],
    )
    reasons = {line.booking.number if line.booking else "": line for line in lines}
    assert "fails the check digit" in reasons["45"].reason
    assert "no credit depends on it" in reasons["46"].reason
    assert reasons[""].reason == "The books have nothing from this supplier."
    assert reasons[""].notes == ("No credit: the supplier filed too late.",)


def test_no_row_and_no_document_is_lost_or_used_twice() -> None:
    case = make_case(seed=3, invoices=400, mistakes=TUNED)
    shuffled = list(case.entries)
    Random(5).shuffle(shuffled)
    results = [match(case.entries, case.documents), match(shuffled, case.documents)]
    for lines in results:
        rows = [entry.row for line in lines if line.booking for entry in line.booking.rows]
        assert sorted(rows) == sorted(entry.row for entry in case.entries)
        documents = [line.document.key for line in lines if line.document]
        replaced = {d.original_number for d in case.documents if d.is_amendment}
        assert len(documents) == len(set(documents))
        assert set(documents) >= {d.key for d in case.documents if d.number not in replaced}
    # The order of the rows in the file does not matter for what is matched automatically.
    certain = [
        {line.document.key for line in lines if line.document and line.group in AUTOMATIC}
        for lines in results
    ]
    assert certain[0] == certain[1]


def test_leftovers_say_what_else_the_supplier_reported() -> None:
    known = [row("45"), row("901", value=OTHER), row("7", gstin=STRANGER)]
    lines = run(known, [document("45"), document("46", value=amounts("80", "7", "7"))])
    reasons = {
        (line.booking or line.document).number: line.reason  # type: ignore[union-attr]
        for line in lines
        if line.pair is None
    }
    assert reasons == {
        "901": "GSTR-2B has 2 other documents of this supplier, but not this one.",
        "7": "GSTR-2B has nothing from this supplier.",
        "46": "The books have 2 other documents of this supplier, but not this one.",
    }


def test_a_rejected_document_is_remembered_with_the_row() -> None:
    first = only(run([row("4812")], [document("4821")]))
    assert first.pair is not None
    lines = run([row("4812")], [document("4821")], rejected=(first.pair,))
    books = next(line for line in lines if line.group is Group.BOOKS_ONLY)
    assert [item.number for item in books.rejected] == ["4821"]
