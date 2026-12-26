"""What a GSTR-2B file holds, no matter whether it came as JSON or as Excel."""

from dataclasses import dataclass, field
from datetime import date

from ..dates import Month, parse_date
from ..documents import PortalDocument

# Tables that a purchase register has no counterpart for. They are counted, never dropped silently.
NOT_COMPARED = {
    "isd": "credit from an input service distributor",
    "isda": "amended credit from an input service distributor",
    "impg": "import of goods",
    "impgsez": "import of goods from an SEZ",
    "ecom": "supplies through an e-commerce operator",
    "ecoma": "amended supplies through an e-commerce operator",
}

REJECTED = "you rejected it in the Invoice Management System"


@dataclass(slots=True)
class Statement:
    gstin: str = ""
    month: Month | None = None
    generated_on: date | None = None
    documents: list[PortalDocument] = field(default_factory=list)
    not_compared: dict[str, int] = field(default_factory=dict)  # table -> number of documents


def generation_date(text: object) -> date | None:
    """Only shown to tell an older file from a newer one, so a strange one is no error."""
    try:
        return parse_date(text)
    except ValueError:
        return None
