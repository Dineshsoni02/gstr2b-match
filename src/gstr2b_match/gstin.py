"""GSTIN: 2 digits for the state, the 10 characters of the PAN, 2 for the registration and
1 check character (rule 10 of the CGST Rules)."""

import re
import string

ALPHABET = string.digits + string.ascii_uppercase
# The form that GSTN's own schema for GSTR-2B files asks for.
_FORM = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z][Z1-9A-J][0-9A-Z]", re.ASCII)


def clean_gstin(text: object) -> str:
    return re.sub(r"[\s-]", "", str(text or "")).upper()


def check_character(first_fourteen: str) -> str:
    """Luhn's method with 36 characters instead of 10 digits. No official source describes it,
    python-stdnum and others calculate it like this."""
    total = 0
    for position, character in enumerate(first_fourteen):
        product = ALPHABET.index(character) * (2 if position % 2 else 1)
        total += product // 36 + product % 36
    return ALPHABET[-total % 36]


def problem_with(gstin: str) -> str | None:
    """Says in a few words what is wrong, or None if the GSTIN can exist."""
    if not gstin:
        return "is missing"
    if len(gstin) != 15:
        return f"has {len(gstin)} characters instead of 15"
    if _FORM.fullmatch(gstin) is None:
        return "does not have the form of a GSTIN"
    if check_character(gstin[:14]) != gstin[14]:
        return "fails the check digit"
    return None


def pan(gstin: str) -> str:
    return gstin[2:12]
