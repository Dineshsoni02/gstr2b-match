"""Everything the pages can do, without any HTML.

The result of a month is calculated from the files and the answers and never stored, so it cannot
disagree with them. It stays in memory until something of the client changes.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from threading import RLock

from . import samples
from .dates import Month, financial_year
from .documents import BookEntry, PortalDocument, with_keys
from .gstin import clean_gstin, problem_with
from .matching.engine import Group, Line, Pair, match
from .reading import UnreadableFileError
from .reading.portal_excel import read_portal_excel
from .reading.portal_json import read_portal_json
from .reading.register import (
    Column,
    Header,
    find_header,
    missing_columns,
    read_register,
    suggest_columns,
)
from .reading.statement import Statement
from .reading.tables import Row, Sheet, read_sheets
from .store import Client, Store

PREVIEW_ROWS = 5


class WrongInputError(ValueError):
    """The message is shown to the accountant next to the form."""


@dataclass(frozen=True, slots=True)
class ColumnChoice:
    header: Header
    chosen: Mapping[Column, str]
    preview: Sequence[Row]


@dataclass(frozen=True, slots=True)
class Change:
    """What a newer file for the same month brought."""

    new: int = 0
    gone: int = 0
    answers_kept: int = 0
    answers_lost: int = 0  # an invoice changed, so the answer cannot be trusted any more


@dataclass(frozen=True, slots=True)
class _Keys:
    rows: set[str]
    documents: set[str]

    def have(self, pair: Pair) -> bool:
        booking_key, document_key = pair
        return set(booking_key.split("+")) <= self.rows and document_key in self.documents


class Workbench:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._results: dict[tuple[int, Month], list[Line]] = {}
        self._lock = RLock()  # the server works on several requests at once

    # Clients

    def add_client(self, gstin: str, name: str) -> Client:
        gstin, name = clean_gstin(gstin), " ".join(name.split())
        if problem := problem_with(gstin):
            raise WrongInputError(f"The GSTIN {problem}.")
        if not name:
            raise WrongInputError("The name is missing.")
        return self.store.add_client(gstin, name)

    def open_sample(self) -> Client:
        """Adds the made-up client with its files, unless it is already there."""
        for client in self.store.clients():
            if client.gstin == samples.GSTIN:
                return client
        client = self.add_client(samples.GSTIN, samples.CLIENT)
        content = samples.read(samples.REGISTER)
        header = find_header(read_sheets(content))
        self.upload_register(client, samples.MONTH, samples.REGISTER, content)
        self.choose_columns(client, samples.MONTH, suggest_columns(header.names))
        statement = (samples.STATEMENT, samples.read(samples.STATEMENT))
        self.upload_statement(client, samples.MONTH, [statement])
        return client

    def delete_client(self, client: Client) -> None:
        self.store.delete_client(client.id)
        self._forget_results(client)

    # Purchase register

    def upload_register(
        self, client: Client, month: Month, file_name: str, content: bytes
    ) -> Change | None:
        """Uses the columns of the last time. If the file has others, they have to be chosen."""
        sheets = read_sheets(content)
        header = find_header(sheets)
        before = self._keys(client, month)
        self.store.save_register_file(client.id, month, Path(file_name).name, content)
        self._forget_results(client)
        columns = self.store.columns(client.id)
        if not columns or not set(columns.values()) <= set(header.names):
            return None
        self._read_register(client, month, sheets, header, columns)
        return self._change(client, month, before) if before.rows else None

    def is_read(self, client: Client, month: Month) -> bool:
        """False without a register and also if its columns were not chosen yet."""
        register = self.store.register_file(client.id, month)
        return register is not None and register.problems is not None

    def column_choice(self, client: Client, month: Month) -> ColumnChoice | None:
        content = self.store.register_content(client.id, month)
        if content is None:
            return None
        sheets = read_sheets(content)
        header = find_header(sheets)
        # What was chosen last time wins. Only for the other columns there is a guess.
        chosen = {
            column: name
            for column, name in self.store.columns(client.id).items()
            if name in header.names
        }
        guesses = suggest_columns([n for n in header.names if n not in chosen.values()])
        rows = next(sheet.rows for sheet in sheets if sheet.name == header.sheet)
        preview = rows[header.index + 1 : header.index + 1 + PREVIEW_ROWS]
        return ColumnChoice(header, guesses | chosen, preview)

    def choose_columns(self, client: Client, month: Month, columns: Mapping[Column, str]) -> None:
        if problem := missing_columns(columns):
            raise WrongInputError(problem)
        content = self.store.register_content(client.id, month)
        if content is None:
            raise WrongInputError("Upload the purchase register first.")
        sheets = read_sheets(content)
        header = find_header(sheets)
        if not set(columns.values()) <= set(header.names):
            raise WrongInputError("The file changed. Choose the columns again.")
        self._read_register(client, month, sheets, header, columns)

    def _read_register(
        self,
        client: Client,
        month: Month,
        sheets: Sequence[Sheet],
        header: Header,
        columns: Mapping[Column, str],
    ) -> None:
        register = read_register(sheets, header, columns)
        self.store.save_register(client.id, month, columns, register)
        self._forget_results(client)

    # GSTR-2B

    def upload_statement(
        self, client: Client, month: Month, files: Sequence[tuple[str, bytes]]
    ) -> Change | None:
        statement = _read_statement([content for _, content in files])
        if statement.gstin and statement.gstin != client.gstin:
            raise UnreadableFileError(
                f"This GSTR-2B belongs to {statement.gstin}, not to {client.name}."
            )
        if statement.month and statement.month != month:
            raise UnreadableFileError(
                f"This GSTR-2B is for {statement.month.label}, not for {month.label}."
            )
        before = self._keys(client, month)
        names = ", ".join(Path(name).name for name, _ in files)
        self.store.save_statement(client.id, month, names, statement)
        self._forget_results(client)
        return self._change(client, month, before) if before.documents else None

    def _keys(self, client: Client, month: Month) -> _Keys:
        return _Keys(
            {entry.key for entry in self.store.entries(client.id, month)},
            {document.key for document in self.store.documents(client.id, month)},
        )

    def _change(self, client: Client, month: Month, before: _Keys) -> Change:
        after = self._keys(client, month)
        answers = self.store.answers(client.id)
        had = {pair for pair in answers if before.have(pair)}
        kept = {pair for pair in had if after.have(pair)}
        return Change(
            new=len(after.rows - before.rows) + len(after.documents - before.documents),
            gone=len(before.rows - after.rows) + len(before.documents - after.documents),
            answers_kept=len(kept),
            answers_lost=len(had) - len(kept),
        )

    # Result

    def is_ready(self, client: Client, month: Month) -> bool:
        has_statement = self.store.statement_file(client.id, month) is not None
        return has_statement and self.is_read(client, month)

    def lines(self, client: Client, month: Month) -> list[Line]:
        with self._lock:
            place = (client.id, month)
            if place not in self._results:
                ready = self.is_ready(client, month)
                self._results[place] = self._match(client, month) if ready else []
            return self._results[place]

    def _match(self, client: Client, month: Month) -> list[Line]:
        open_entries, open_documents = self._still_open(client, month)
        answers = self.store.answers(client.id)
        # The rows of this month come first, so that their keys do not depend on other months.
        return match(
            with_keys([*self.store.entries(client.id, month), *open_entries]),
            with_keys([*self.store.documents(client.id, month), *open_documents]),
            confirmed=[pair for pair, same in answers.items() if same],
            rejected=[pair for pair, same in answers.items() if not same],
        )

    def _still_open(
        self, client: Client, month: Month
    ) -> tuple[list[BookEntry], list[PortalDocument]]:
        """What found no partner in earlier months. Suppliers file late, and books can be late."""
        earlier = [m for m in self.store.months(client.id) if m < month]
        last = next((m for m in sorted(earlier, reverse=True) if self.is_ready(client, m)), None)
        if last is None:
            return [], []
        entries: list[BookEntry] = []
        documents: list[PortalDocument] = []
        for line in self.lines(client, last):
            if line.group is Group.BOOKS_ONLY and line.booking and not line.repeated:
                entries += line.booking.rows
            elif line.group is Group.PORTAL_ONLY and line.document:
                documents.append(line.document)
        return _carry(entries, last, month), _carry(documents, last, month)

    def answer(self, client: Client, pair: Pair, same: bool | None) -> None:
        """Whether the two are the same invoice. None takes an answer back."""
        self.store.save_answer(client.id, pair, same)
        self._forget_results(client)

    def _forget_results(self, client: Client) -> None:
        with self._lock:
            for place in [place for place in self._results if place[0] == client.id]:
                del self._results[place]


def _read_statement(files: Sequence[bytes]) -> Statement:
    if not files:
        raise UnreadableFileError("Choose a file.")
    if files[0].startswith(b"PK"):
        if len(files) > 1:
            raise UnreadableFileError("Choose one Excel file, or all JSON files of one month.")
        return read_portal_excel(files[0])
    return read_portal_json(files)


def _carry[Document: (BookEntry, PortalDocument)](
    documents: Iterable[Document], last: Month, month: Month
) -> list[Document]:
    """Section 16(4) ends the credit on 30 November after the financial year of the invoice, so
    the return for October is the last one that can use it."""
    return [
        document if document.carried_from else replace(document, carried_from=last.label)
        for document in documents
        if document.amounts.tax and month <= Month(financial_year(document.dated) + 1, 10)
    ]
