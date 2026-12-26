"""Reads GSTR-2B as JSON.

The field names follow the schema inside GSTN's own Matching Offline Tool, version 2.9.
"""

import json
from collections.abc import Iterator, Sequence
from decimal import Decimal
from typing import Any

from ..dates import Month, parse_date
from ..documents import Amounts, Kind, PortalDocument, with_keys
from ..gstin import clean_gstin
from ..money import ZERO, parse_amount
from . import UnreadableFileError
from .statement import NOT_COMPARED, REJECTED, Statement, generation_date

type Json = dict[str, Any]

# table -> (list with the documents, field for the number, field for the date)
_TABLES = {
    "b2b": ("inv", "inum", "dt"),
    "b2ba": ("inv", "inum", "dt"),
    "cdnr": ("nt", "ntnum", "dt"),
    "cdnra": ("nt", "ntnum", "dt"),
}
_REASONS = {
    "C": "the supplier filed after the yearly cut-off date",
    "P": "the place of supply is in another state than you",
}


def read_portal_json(files: Sequence[bytes]) -> Statement:
    """Large statements are split by the portal, so several files can belong together."""
    parts = [_load(content) for content in files]
    first = parts[0]
    if any((part["gstin"], part["rtnprd"]) != (first["gstin"], first["rtnprd"]) for part in parts):
        raise UnreadableFileError("These files belong to different months or GSTINs.")
    with_documents = [part for part in parts if part.get("docdata") or part.get("docRejdata")]
    expected = max(int(part.get("fc") or 1) for part in parts)
    if 1 < expected > len(with_documents):
        raise UnreadableFileError(
            f"The portal split this GSTR-2B into {expected} files, but {len(with_documents)} "
            "with invoices arrived. Choose all of them together."
        )
    statement = Statement(
        gstin=clean_gstin(first["gstin"]),
        month=_month(first["rtnprd"]),
        generated_on=generation_date(first.get("gendt")),
    )
    documents: list[PortalDocument] = []
    for part in with_documents:
        for name, rejected in (("docdata", False), ("docRejdata", True)):
            tables = part.get(name) or {}
            documents += _documents(tables, rejected)
            for table in NOT_COMPARED:
                if count := _count(tables.get(table) or []):
                    statement.not_compared[table] = statement.not_compared.get(table, 0) + count
    statement.documents = with_keys(documents)
    return statement


def _load(content: bytes) -> Json:
    try:
        root = json.loads(content.decode("utf-8-sig"), parse_float=Decimal)
        data = root["data"]
        if not {"gstin", "rtnprd"} <= data.keys():
            raise KeyError
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise UnreadableFileError(
            "This is not a GSTR-2B file. Download it from the GST portal as JSON or Excel."
        ) from error
    if not any(name in data for name in ("docdata", "docRejdata", "itcsumm", "cpsumm")):
        raise UnreadableFileError("This file is from the portal, but it is not GSTR-2B.")
    return dict(data)


def _month(period: object) -> Month:
    try:
        return Month.from_return_period(str(period))
    except ValueError as error:
        raise UnreadableFileError(f"“{period}” is not a month that GSTR-2B can have.") from error


def _documents(tables: Json, rejected: bool) -> Iterator[PortalDocument]:
    for table, (list_name, number_field, date_field) in _TABLES.items():
        for supplier in tables.get(table) or []:
            for raw in supplier.get(list_name) or []:
                try:
                    yield _document(supplier, raw, number_field, date_field, rejected)
                except (ValueError, KeyError) as error:
                    number = raw.get(number_field, "without a number")
                    raise UnreadableFileError(
                        f"Document {number} in table {table.upper()} cannot be read: {error}."
                    ) from error


def _document(
    supplier: Json, raw: Json, number_field: str, date_field: str, rejected: bool
) -> PortalDocument:
    original_date = raw.get("oidt") or raw.get("ontdt")
    return PortalDocument(
        kind=_kind(raw) if number_field == "ntnum" else Kind.INVOICE,
        gstin=clean_gstin(supplier["ctin"]),
        supplier=str(supplier.get("trdnm") or ""),
        number=str(raw[number_field]).strip(),
        dated=parse_date(raw[date_field]),
        amounts=_amounts(raw),
        original_number=str(raw.get("oinum") or raw.get("ontnum") or "").strip(),
        original_date=parse_date(original_date) if original_date else None,
        reverse_charge=raw.get("rev") == "Y",
        no_credit_reason=REJECTED if rejected else _no_credit_reason(raw),
        filed_on=parse_date(supplier["supfildt"]) if supplier.get("supfildt") else None,
    )


def _kind(raw: Json) -> Kind:
    return Kind.CREDIT_NOTE if raw.get("typ") == "C" else Kind.DEBIT_NOTE


def _amounts(raw: Json) -> Amounts:
    """Files made before October 2024 only have the amounts per tax rate."""
    lines = [raw] if "txval" in raw else raw.get("items") or [raw]

    def total(name: str) -> Decimal:
        return abs(sum((parse_amount(line.get(name)) for line in lines), ZERO))

    return Amounts(total("txval"), total("igst"), total("cgst"), total("sgst"), total("cess"))


def _no_credit_reason(raw: Json) -> str:
    available = raw.get("itcavl", "Y")
    if available == "Y":
        return ""
    if available == "N":
        reason = str(raw.get("rsn") or "")
        return _REASONS.get(reason, reason or "the portal gives no reason")
    return f"the portal marks the credit as “{available}”, look it up there"


def _count(table: Any) -> int:
    """Some tables list documents directly, others per supplier."""
    if not isinstance(table, list):
        return 0
    return sum(
        next((len(value) for value in entry.values() if isinstance(value, list)), 1)
        for entry in table
        if isinstance(entry, dict)
    )
