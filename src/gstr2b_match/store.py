"""Keeps clients, their files and the accountant's answers in one SQLite file."""

import json
import sqlite3
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from .dates import Month
from .documents import Amounts, BookEntry, Kind, PortalDocument
from .matching.engine import Pair
from .reading.register import Column, Problem, Register
from .reading.statement import Statement

_AMOUNTS = "taxable TEXT, igst TEXT, cgst TEXT, sgst TEXT, cess TEXT"
# Amounts are text, because SQLite would store decimals as binary floating point numbers.
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    gstin TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    columns TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE IF NOT EXISTS registers (
    client_id INTEGER NOT NULL REFERENCES clients ON DELETE CASCADE,
    month TEXT NOT NULL,
    file_name TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    content BLOB NOT NULL,
    problems TEXT,
    without_gst INTEGER,
    PRIMARY KEY (client_id, month)
);
CREATE TABLE IF NOT EXISTS statements (
    client_id INTEGER NOT NULL REFERENCES clients ON DELETE CASCADE,
    month TEXT NOT NULL,
    file_name TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    generated_on TEXT NOT NULL,
    not_compared TEXT NOT NULL,
    PRIMARY KEY (client_id, month)
);
CREATE TABLE IF NOT EXISTS entries (
    client_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    key TEXT, row INTEGER, kind TEXT, gstin TEXT, supplier TEXT, number TEXT, dated TEXT,
    {_AMOUNTS},
    FOREIGN KEY (client_id, month) REFERENCES registers ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS entries_of_month ON entries (client_id, month);
CREATE TABLE IF NOT EXISTS documents (
    client_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    key TEXT, kind TEXT, gstin TEXT, supplier TEXT, number TEXT, dated TEXT,
    {_AMOUNTS},
    original_number TEXT, original_date TEXT, reverse_charge INTEGER, no_credit_reason TEXT,
    filed_on TEXT,
    FOREIGN KEY (client_id, month) REFERENCES statements ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS documents_of_month ON documents (client_id, month);
CREATE TABLE IF NOT EXISTS answers (
    client_id INTEGER NOT NULL REFERENCES clients ON DELETE CASCADE,
    booking_key TEXT NOT NULL,
    document_key TEXT NOT NULL,
    same INTEGER NOT NULL,
    PRIMARY KEY (client_id, booking_key, document_key)
);
"""


@dataclass(frozen=True, slots=True)
class Client:
    id: int
    gstin: str
    name: str


@dataclass(frozen=True, slots=True)
class RegisterFile:
    file_name: str
    uploaded_at: datetime
    problems: list[Problem] | None  # None: the columns were not chosen yet
    without_gst: int


@dataclass(frozen=True, slots=True)
class StatementFile:
    file_name: str
    uploaded_at: datetime
    generated_on: str
    not_compared: dict[str, int]


class DuplicateClientError(ValueError):
    pass


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as database:
            database.executescript(_SCHEMA)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """One connection per task. Everything in it is written or, after an error, nothing."""
        with closing(sqlite3.connect(self.path)) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys = ON")
            database.execute("PRAGMA secure_delete = ON")  # overwrites deleted data with zeros
            with database:
                yield database

    # Clients

    def add_client(self, gstin: str, name: str) -> Client:
        with self._open() as database:
            try:
                cursor = database.execute(
                    "INSERT INTO clients (gstin, name) VALUES (?, ?)", (gstin, name)
                )
            except sqlite3.IntegrityError as error:
                raise DuplicateClientError(gstin) from error
        return Client(cursor.lastrowid or 0, gstin, name)

    def clients(self) -> list[Client]:
        with self._open() as database:
            rows = database.execute("SELECT id, gstin, name FROM clients ORDER BY name, id")
            return [Client(**row) for row in rows.fetchall()]

    def client(self, client_id: int) -> Client | None:
        return next((client for client in self.clients() if client.id == client_id), None)

    def delete_client(self, client_id: int) -> None:
        """Deletes everything about a client. VACUUM also gives the space back."""
        with self._open() as database:
            database.execute("DELETE FROM clients WHERE id = ?", (client_id,))
        with closing(sqlite3.connect(self.path)) as database:
            database.execute("VACUUM")

    def months(self, client_id: int) -> list[Month]:
        with self._open() as database:
            rows = database.execute(
                "SELECT month FROM registers WHERE client_id = :id "
                "UNION SELECT month FROM statements WHERE client_id = :id ORDER BY month DESC",
                {"id": client_id},
            )
            return [Month.parse(row["month"]) for row in rows]

    def columns(self, client_id: int) -> dict[Column, str]:
        """The columns that were chosen for the last register of this client."""
        with self._open() as database:
            row = database.execute("SELECT columns FROM clients WHERE id = ?", (client_id,))
            return {Column(name): text for name, text in json.loads(row.fetchone()[0]).items()}

    # Purchase register

    def save_register_file(
        self, client_id: int, month: Month, file_name: str, content: bytes
    ) -> None:
        with self._open() as database:
            place = (client_id, str(month))
            database.execute("DELETE FROM registers WHERE client_id = ? AND month = ?", place)
            database.execute(
                "INSERT INTO registers (client_id, month, file_name, uploaded_at, content) "
                "VALUES (?, ?, ?, ?, ?)",
                (*place, file_name, _now(), content),
            )

    def save_register(
        self, client_id: int, month: Month, columns: Mapping[Column, str], register: Register
    ) -> None:
        place = (client_id, str(month))
        problems = json.dumps([[problem.row, problem.message] for problem in register.problems])
        with self._open() as database:
            database.execute(
                "UPDATE clients SET columns = ? WHERE id = ?", (json.dumps(columns), client_id)
            )
            database.execute(
                "UPDATE registers SET problems = ?, without_gst = ? "
                "WHERE client_id = ? AND month = ?",
                (problems, register.without_gst, *place),
            )
            database.execute("DELETE FROM entries WHERE client_id = ? AND month = ?", place)
            _insert(database, "entries", [_entry_values(place, e) for e in register.entries])

    def register_file(self, client_id: int, month: Month) -> RegisterFile | None:
        with self._open() as database:
            row = database.execute(
                "SELECT file_name, uploaded_at, problems, without_gst FROM registers "
                "WHERE client_id = ? AND month = ?",
                (client_id, str(month)),
            ).fetchone()
        if row is None:
            return None
        problems = None
        if row["problems"] is not None:
            problems = [Problem(number, message) for number, message in json.loads(row["problems"])]
        uploaded_at = datetime.fromisoformat(row["uploaded_at"])
        return RegisterFile(row["file_name"], uploaded_at, problems, row["without_gst"] or 0)

    def register_content(self, client_id: int, month: Month) -> bytes | None:
        with self._open() as database:
            row = database.execute(
                "SELECT content FROM registers WHERE client_id = ? AND month = ?",
                (client_id, str(month)),
            ).fetchone()
        return row["content"] if row else None

    def entries(self, client_id: int, month: Month) -> list[BookEntry]:
        with self._open() as database:
            rows = database.execute(
                "SELECT * FROM entries WHERE client_id = ? AND month = ? ORDER BY row",
                (client_id, str(month)),
            )
            return [
                BookEntry(
                    row=row["row"],
                    kind=Kind(row["kind"]),
                    gstin=row["gstin"],
                    supplier=row["supplier"],
                    number=row["number"],
                    dated=date.fromisoformat(row["dated"]),
                    amounts=_amounts(row),
                    key=row["key"],
                )
                for row in rows
            ]

    # GSTR-2B

    def save_statement(
        self, client_id: int, month: Month, file_name: str, statement: Statement
    ) -> None:
        place = (client_id, str(month))
        not_compared = json.dumps(statement.not_compared)
        with self._open() as database:
            database.execute("DELETE FROM statements WHERE client_id = ? AND month = ?", place)
            database.execute(
                "INSERT INTO statements VALUES (?, ?, ?, ?, ?, ?)",
                (*place, file_name, _now(), statement.generated_on, not_compared),
            )
            _insert(
                database, "documents", [_document_values(place, d) for d in statement.documents]
            )

    def statement_file(self, client_id: int, month: Month) -> StatementFile | None:
        with self._open() as database:
            row = database.execute(
                "SELECT * FROM statements WHERE client_id = ? AND month = ?",
                (client_id, str(month)),
            ).fetchone()
        if row is None:
            return None
        uploaded_at = datetime.fromisoformat(row["uploaded_at"])
        not_compared = json.loads(row["not_compared"])
        return StatementFile(row["file_name"], uploaded_at, row["generated_on"], not_compared)

    def documents(self, client_id: int, month: Month) -> list[PortalDocument]:
        with self._open() as database:
            rows = database.execute(
                "SELECT * FROM documents WHERE client_id = ? AND month = ? ORDER BY rowid",
                (client_id, str(month)),
            )
            return [
                PortalDocument(
                    kind=Kind(row["kind"]),
                    gstin=row["gstin"],
                    supplier=row["supplier"],
                    number=row["number"],
                    dated=date.fromisoformat(row["dated"]),
                    amounts=_amounts(row),
                    original_number=row["original_number"],
                    original_date=_date(row["original_date"]),
                    reverse_charge=bool(row["reverse_charge"]),
                    no_credit_reason=row["no_credit_reason"],
                    filed_on=_date(row["filed_on"]),
                    key=row["key"],
                )
                for row in rows
            ]

    # Answers. The keys come from the content of the invoices, so an answer holds in every month.

    def save_answer(self, client_id: int, pair: Pair, same: bool | None) -> None:
        """None takes an earlier answer back."""
        with self._open() as database:
            database.execute(
                "DELETE FROM answers WHERE client_id = ? AND booking_key = ? AND document_key = ?",
                (client_id, *pair),
            )
            if same is not None:
                database.execute(
                    "INSERT INTO answers VALUES (?, ?, ?, ?)", (client_id, *pair, same)
                )

    def answers(self, client_id: int) -> dict[Pair, bool]:
        """The latest answer comes last."""
        with self._open() as database:
            rows = database.execute(
                "SELECT booking_key, document_key, same FROM answers "
                "WHERE client_id = ? ORDER BY rowid",
                (client_id,),
            )
            return {(row["booking_key"], row["document_key"]): bool(row["same"]) for row in rows}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _insert(database: sqlite3.Connection, table: str, rows: Iterable[Mapping[str, object]]) -> None:
    rows = list(rows)
    if rows:
        names = list(rows[0])
        database.executemany(
            f"INSERT INTO {table} ({', '.join(names)}) "  # noqa: S608
            f"VALUES ({', '.join(f':{name}' for name in names)})",
            rows,
        )


def _entry_values(place: Collection[object], entry: BookEntry) -> dict[str, object]:
    client_id, month = place
    return {
        "client_id": client_id,
        "month": month,
        "key": entry.key,
        "row": entry.row,
        "kind": entry.kind.value,
        "gstin": entry.gstin,
        "supplier": entry.supplier,
        "number": entry.number,
        "dated": entry.dated.isoformat(),
        **_amount_values(entry.amounts),
    }


def _document_values(place: Collection[object], document: PortalDocument) -> dict[str, object]:
    client_id, month = place
    original_date, filed_on = document.original_date, document.filed_on
    return {
        "client_id": client_id,
        "month": month,
        "key": document.key,
        "kind": document.kind.value,
        "gstin": document.gstin,
        "supplier": document.supplier,
        "number": document.number,
        "dated": document.dated.isoformat(),
        **_amount_values(document.amounts),
        "original_number": document.original_number,
        "original_date": original_date.isoformat() if original_date else None,
        "reverse_charge": document.reverse_charge,
        "no_credit_reason": document.no_credit_reason,
        "filed_on": filed_on.isoformat() if filed_on else None,
    }


def _amount_values(amounts: Amounts) -> dict[str, object]:
    names = ("taxable", "igst", "cgst", "sgst", "cess")
    return {name: str(getattr(amounts, name)) for name in names}


def _amounts(row: sqlite3.Row) -> Amounts:
    return Amounts(
        Decimal(row["taxable"]),
        Decimal(row["igst"]),
        Decimal(row["cgst"]),
        Decimal(row["sgst"]),
        Decimal(row["cess"]),
    )


def _date(text: Any) -> date | None:
    return date.fromisoformat(text) if text else None
