"""Amounts in rupees. They are Decimal everywhere, never float."""

import re
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0.00")
PAISA = Decimal("0.01")

_CURRENCY = r"(?:₹|INR|RS\.?)?\s*"
_AMOUNT = re.compile(
    rf"(?P<open>\()?\s*{_CURRENCY}(?P<minus>[-−])?\s*{_CURRENCY}"
    r"(?P<digits>\d[\d,]*(?:\.\d*)?|\.\d+)\s*(?P<close>\))?\s*(?P<side>DR|CR)?\.?",
    re.IGNORECASE,
)
_NOTHING = {"", "-", "--", "–", "NIL", "NA", "N/A"}


def parse_amount(value: object) -> Decimal:
    """Reads an amount the way registers write it: 1,23,456.50 or ₹ 900 or (250.00) or 250 Cr.

    Cr means minus: the ledgers for purchases and input tax are debited by an invoice and
    credited by a credit note.
    """
    if value is None:
        return ZERO
    if isinstance(value, float):
        value = repr(value)  # Decimal(0.1) would carry the binary error along
    text = " ".join(str(value).split())
    if text.upper() in _NOTHING:
        return ZERO
    found = _AMOUNT.fullmatch(text)
    if found is None:
        return _parse_exponent(text)
    if bool(found["open"]) != bool(found["close"]):
        raise ValueError(f"“{text}” is not an amount")
    amount = Decimal(found["digits"].replace(",", ""))
    negative = bool(found["minus"]) ^ bool(found["open"]) ^ ((found["side"] or "").upper() == "CR")
    return _to_paisa(-amount if negative else amount)


def _parse_exponent(text: str) -> Decimal:
    """Python and Excel write very small or large numbers like 1e-05."""
    if re.fullmatch(r"-?\d+(\.\d+)?[eE][-+]?\d{1,2}", text) is None:
        raise ValueError(f"“{text}” is not an amount")
    return _to_paisa(Decimal(text))


def _to_paisa(amount: Decimal) -> Decimal:
    return amount.quantize(PAISA, rounding=ROUND_HALF_UP)


def format_amount(amount: Decimal) -> str:
    """Groups digits the Indian way: 1234567.5 becomes 12,34,567.50."""
    whole, _, paise = f"{abs(amount):.2f}".partition(".")
    head, groups = whole[:-3], [whole[-3:]]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{'-' if amount < 0 else ''}{','.join(groups)}.{paise}"
