"""What people do today: look up every row of the register by GSTIN and invoice number."""

import re
from collections.abc import Callable, Iterable

from gstr2b_match.documents import BookEntry, PortalDocument


def as_typed(number: str) -> str:
    return number.strip().upper()


def cleaned(number: str) -> str:
    """Only letters and digits, without zeros at the front."""
    return re.sub(r"[^A-Z0-9]", "", number.upper()).lstrip("0")


def look_up(
    entries: Iterable[BookEntry],
    documents: Iterable[PortalDocument],
    clean: Callable[[str], str],
) -> dict[str, str]:
    """Like VLOOKUP: every row gets the first document with the same GSTIN and number."""
    first: dict[tuple[str, str], str] = {}
    for document in documents:
        first.setdefault((document.gstin, clean(document.number)), document.key)
    found = {}
    for entry in entries:
        key = first.get((entry.gstin, clean(entry.number)))
        if key:
            found[entry.key] = key
    return found
