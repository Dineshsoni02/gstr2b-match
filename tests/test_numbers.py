from random import Random

import pytest

from gstr2b_match.matching.numbers import (
    NumberMatch,
    compare_numbers,
    one_edit_apart,
    parse_number,
    spellings_with_one_less,
)


@pytest.mark.parametrize(
    ("books", "portal", "expected"),
    [
        ("INV/26-27/0045", "inv/26-27/0045 ", NumberMatch.SAME),
        ("INV-26-27-0045", "INV/26-27/0045", NumberMatch.STYLE),
        ("INV26270045", "INV/26-27/0045", NumberMatch.STYLE),
        ("INV/26-27/45", "INV/2026-27/0045", NumberMatch.STYLE),
        ("INV/45", "INV/26-27/0045", NumberMatch.YEAR),
        ("GST-118", "GST-2026-118", NumberMatch.YEAR),
        ("INV-0045", "INV-0045/2026", NumberMatch.YEAR),
        ("INV-45/26-27", "INV-0045/2026", NumberMatch.STYLE),
        ("INV-0045", "INV-0045/26", NumberMatch.DIFFERENT),  # perhaps number 26 of a series 45
        ("INV45", "INV26270045", NumberMatch.YEAR),
        ("45", "0045/26-27", NumberMatch.YEAR),
        ("45", "INV/26-27/0045", NumberMatch.SHORT),
        ("690", "GST202611690", NumberMatch.SHORT),
        ("INV/25-26/0045", "INV/26-27/0045", NumberMatch.OTHER_YEAR),
        ("GST-2026-118", "GST-2027-118", NumberMatch.OTHER_YEAR),
        ("A/45", "B/45", NumberMatch.PREFIX),
        ("GST202611690", "GST202612690", NumberMatch.PREFIX),
        ("INV/26-27/0046", "INV/26-27/0045", NumberMatch.TYPO),
        ("INV/26-27/0054", "INV/26-27/0045", NumberMatch.TYPO),
        ("2199", "199", NumberMatch.TYPO),
        ("1/11", "11/1", NumberMatch.DIFFERENT),
        ("45", "46", NumberMatch.DIFFERENT),
        ("PUR-118", "INV/26-27/0045", NumberMatch.DIFFERENT),
    ],
)
def test_compares_invoice_numbers(books: str, portal: str, expected: NumberMatch) -> None:
    a, b = parse_number(books, 2026), parse_number(portal, 2026)
    assert compare_numbers(a, b) is expected
    assert compare_numbers(b, a) is expected


def test_a_year_is_only_a_year_if_a_running_number_is_left() -> None:
    assert parse_number("2627", 2026).running == "2627"
    assert parse_number("INV/2627", 2026).running == "2627"
    assert parse_number("INV/26/27", 2026).running == "27"
    assert parse_number("no digits", 2026).running == ""


def test_edits_and_their_index_agree_with_trying_everything() -> None:
    random = Random(1)
    letters = "AB1"

    def edits(text: str) -> set[str]:
        found = {text[:i] + x + text[i:] for i in range(len(text) + 1) for x in letters}
        found |= {text[:i] + text[i + 1 :] for i in range(len(text))}
        found |= {text[:i] + x + text[i + 1 :] for i in range(len(text)) for x in letters}
        found |= {text[:i] + text[i + 1] + text[i] + text[i + 2 :] for i in range(len(text) - 1)}
        return found - {text}

    for _ in range(5000):
        a, b = ("".join(random.choices(letters, k=random.randint(1, 5))) for _ in range(2))
        assert one_edit_apart(a, b) == (b in edits(a)), (a, b)
        if one_edit_apart(a, b):
            assert spellings_with_one_less(a) & spellings_with_one_less(b), (a, b)
