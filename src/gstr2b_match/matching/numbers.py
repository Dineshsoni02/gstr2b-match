"""Compares two invoice numbers the way an accountant does.

A supplier writes INV/26-27/0045. In the books it becomes INV-26-27-45, INV/45 or only 45.
Rule 46(b) of the CGST Rules allows at most 16 letters, digits, “-” and “/”, and asks for a number
that is unique within the financial year. So 45 of last year is another invoice than 45 today.
"""

import re
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

_TOKEN = re.compile(r"\d+|[^\W\d_]+")
_GST_YEARS = range(17, 60)  # GST started in July 2017
_SHORTEST_RUNNING = 3  # a running number after a year without separator has at least 3 digits


class NumberMatch(Enum):
    SAME = "same"
    STYLE = "style"  # separators, leading zeros, or another form of the same year
    YEAR = "year"  # one side leaves the year out
    SHORT = "short"  # one side leaves the prefix out, and perhaps the year
    TYPO = "typo"  # one character is wrong, missing or too much, or two are swapped
    PREFIX = "prefix"  # the same running number after another prefix
    OTHER_YEAR = "other year"  # the same but for the year, and both sides name one
    DIFFERENT = "different"


@dataclass(frozen=True, slots=True)
class InvoiceNumber:
    text: str
    characters: str  # without separators
    breaks: frozenset[int]  # where in “characters” the separators stood
    prefix: tuple[str, ...]  # everything but the year and the running number
    year: int | None  # the financial year that the number names, by its first year
    running: str  # the running number without leading zeros


@lru_cache(maxsize=65536)
def parse_number(text: str, year: int) -> InvoiceNumber:
    """The financial year of the invoice date helps to see that 26 or 2026 is a year."""
    text = text.upper().strip()
    parts = [part for part in re.split(r"[\W_]+", text) if part]
    breaks, length = [], 0
    for part in parts:
        length += len(part)
        breaks.append(length)
    tokens = [
        piece
        for part in parts
        for token in _TOKEN.findall(part)
        for piece in _split_off_year(token, year)
    ]
    named_year, used = _find_year(tokens, year)
    rest = [i for i in range(len(tokens)) if i not in used]
    digits = [i for i in rest if tokens[i].isdigit()]
    running = digits[-1] if digits else None
    return InvoiceNumber(
        text=text,
        characters="".join(parts),
        breaks=frozenset(breaks[:-1]),
        prefix=tuple(_without_zeros(tokens[i]) for i in rest if i != running),
        year=named_year,
        running=_without_zeros(tokens[running]) if running is not None else "",
    )


def _split_off_year(token: str, year: int) -> list[str]:
    """26270045 -> 2627, 0045 and 202611690 -> 2026, 11, 690."""
    if token.isdigit():
        if (
            len(token) >= 9
            and token[:4] in {str(year), str(year + 1)}
            and "01" <= token[4:6] <= "12"
        ):
            return [token[:4], token[4:6], token[6:]]
        for length in (8, 6, 4):
            if len(token) >= length + _SHORTEST_RUNNING and _follow(*_halves(token[:length])):
                return [token[:length], token[length:]]
    return [token]


def _find_year(tokens: list[str], year: int) -> tuple[int | None, set[int]]:
    """Returns the year and the positions of its tokens. It never takes the only digits."""
    digits = [i for i, token in enumerate(tokens) if token.isdigit()]
    for i in digits:
        if i + 1 in digits and len(digits) > 2:
            first, second = tokens[i][-2:], tokens[i + 1][-2:]
            if len(tokens[i]) in (2, 4) and len(tokens[i + 1]) in (2, 4) and _follow(first, second):
                return 2000 + int(first), {i, i + 1}
    if len(digits) < 2:
        return None, set()
    for i in digits:
        token = tokens[i]
        if len(token) in (4, 6, 8) and _follow(*_halves(token)):
            return 2000 + int(_halves(token)[0]), {i}
    long, short = {str(year), str(year + 1)}, {str(year)[-2:], str(year + 1)[-2:]}
    for i in digits:
        # 45/2026 ends with a year, but 45/26 can also be number 26 of series 45.
        if tokens[i] in long or (tokens[i] in short and i != digits[-1]):
            return 2000 + int(tokens[i][-2:]), {i}
    return None, set()


def _halves(token: str) -> tuple[str, str]:
    """2627 -> 26, 27 and 202627 -> 26, 27 and 20262027 -> 26, 27."""
    if len(token) == 4:
        return token[:2], token[2:]
    return token[2:4], token[-2:]


def _follow(first: str, second: str) -> bool:
    return len(first) == 2 and int(first) in _GST_YEARS and int(second) == int(first) + 1


def _without_zeros(token: str) -> str:
    return (token.lstrip("0") or "0") if token.isdigit() else token


def compare_numbers(a: InvoiceNumber, b: InvoiceNumber) -> NumberMatch:
    if a.text == b.text:
        return NumberMatch.SAME
    if a.characters == b.characters and (a.breaks <= b.breaks or b.breaks <= a.breaks):
        return NumberMatch.STYLE  # but 1/11 and 11/1 are two invoices
    if a.running and a.running == b.running:
        related = set(a.prefix) <= set(b.prefix) or set(b.prefix) <= set(a.prefix)
        if a.year is not None and b.year is not None and a.year != b.year:
            return NumberMatch.OTHER_YEAR if related else NumberMatch.DIFFERENT
        if a.prefix == b.prefix:
            return NumberMatch.STYLE if a.year == b.year else NumberMatch.YEAR
        return NumberMatch.SHORT if related else NumberMatch.PREFIX
    if min(len(a.characters), len(b.characters)) >= 3 and one_edit_apart(
        a.characters, b.characters
    ):
        return NumberMatch.TYPO
    return NumberMatch.DIFFERENT


def one_edit_apart(a: str, b: str) -> bool:
    """One character replaced, missing or added, or two neighbours swapped."""
    if len(a) > len(b):
        a, b = b, a
    if len(b) - len(a) > 1 or a == b:
        return False
    start = 0
    while start < len(a) and a[start] == b[start]:
        start += 1
    if len(a) < len(b):
        return a[start:] == b[start + 1 :]
    if a[start + 1 :] == b[start + 1 :]:
        return True
    return a[start : start + 2] == b[start : start + 2][::-1] and a[start + 2 :] == b[start + 2 :]


def spellings_with_one_less(characters: str) -> set[str]:
    """Two texts that are one edit apart always share one of these, so an index can find them."""
    return {characters} | {characters[:i] + characters[i + 1 :] for i in range(len(characters))}
