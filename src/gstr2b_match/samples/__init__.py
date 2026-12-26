"""A made-up client to try everything at once. evaluation/samples.py writes the files."""

from pathlib import Path

from ..dates import Month

CLIENT = "Sample Stores"
GSTIN = "27SAMXP1234L1ZH"
MONTH = Month(2026, 11)
REGISTER = "purchase-register-2026-11.xlsx"
STATEMENT = "gstr2b-2026-11.json"
NEWER_STATEMENT = "gstr2b-2026-11-newer.json"

FILES = {
    REGISTER: "Purchase register, Excel",
    "purchase-register-2026-11.csv": "The same register, CSV",
    STATEMENT: "GSTR-2B, JSON",
    "gstr2b-2026-11.xlsx": "The same GSTR-2B, Excel",
    NEWER_STATEMENT: "A newer GSTR-2B for the same month",
}


def path_of(name: str) -> Path:
    return Path(__file__).parent / name


def read(name: str) -> bytes:
    return path_of(name).read_bytes()
