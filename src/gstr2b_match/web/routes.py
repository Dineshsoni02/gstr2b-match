"""The pages, and the parts of pages that HTMX asks for."""

from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import date
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.datastructures import FormData

from .. import samples, view
from ..dates import Month
from ..matching.engine import Group, Line, Pair
from ..reading import UnreadableFileError
from ..reading.register import Column
from ..reading.statement import NOT_COMPARED
from ..report import write_report
from ..store import Client, DuplicateClientError
from ..workbench import Change, Workbench, WrongInputError

MAX_FILE_SIZE = 50 * 1024 * 1024
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

COLUMN_LABELS = {
    Column.GSTIN: "GSTIN of the supplier",
    Column.SUPPLIER: "Name of the supplier",
    Column.NUMBER: "Invoice number of the supplier",
    Column.DATE: "Invoice date",
    Column.KIND: "Type, for example credit note",
    Column.TAXABLE: "Taxable value",
    Column.IGST: "IGST",
    Column.CGST: "CGST",
    Column.SGST: "SGST or UTGST",
    Column.CESS: "Cess",
    Column.TOTAL: "Invoice total",
}


def make_router(workbench: Workbench, templates: Jinja2Templates) -> APIRouter:
    router = APIRouter()
    store = workbench.store

    def render(
        request: Request, template: str, status_code: int = 200, /, **context: object
    ) -> HTMLResponse:
        return templates.TemplateResponse(request, template, context, status_code)

    def get_client(client_id: int) -> Client:
        client = next((client for client in store.clients() if client.id == client_id), None)
        if client is None:
            raise HTTPException(404, "There is no such client.")
        return client

    def get_month(month: str) -> Month:
        try:
            return Month.parse(month)
        except ValueError as error:
            raise HTTPException(404, "There is no such month.") from error

    type OfClient = Annotated[Client, Depends(get_client)]
    type OfMonth = Annotated[Month, Depends(get_month)]

    # Clients

    def home_page(request: Request, status_code: int = 200, /, **context: object) -> HTMLResponse:
        clients = [(client, store.months(client.id)) for client in store.clients()]
        context |= {"clients": clients, "samples": samples.FILES}
        return render(request, "home.html", status_code, **context)

    @router.get("/")
    def show_home(request: Request, deleted: bool = False) -> HTMLResponse:
        return home_page(request, deleted=deleted)

    @router.post("/clients")
    def add_client(
        request: Request, gstin: Annotated[str, Form()] = "", name: Annotated[str, Form()] = ""
    ) -> Response:
        try:
            client = workbench.add_client(gstin, name)
        except WrongInputError as error:
            return home_page(request, 422, error=str(error), gstin=gstin, name=name)
        except DuplicateClientError:
            message = "There is already a client with this GSTIN."
            return home_page(request, 422, error=message, gstin=gstin, name=name)
        return RedirectResponse(f"/clients/{client.id}", 303)

    @router.post("/sample")
    def open_sample() -> RedirectResponse:
        return RedirectResponse(_address(workbench.open_sample(), samples.MONTH), 303)

    @router.get("/samples/{name}")
    def download_sample(name: str) -> FileResponse:
        if name not in samples.FILES:
            raise HTTPException(404, "There is no such sample.")
        return FileResponse(samples.path_of(name), filename=name)

    @router.get("/clients/{client_id}")
    def show_client(request: Request, client: OfClient) -> HTMLResponse:
        overview = [
            (
                month,
                view.summarise(workbench.lines(client, month))
                if workbench.is_ready(client, month)
                else {},
            )
            for month in store.months(client.id)
        ]
        choices = _recent_months(24)
        return render(request, "client.html", client=client, overview=overview, choices=choices)

    @router.get("/clients/{client_id}/open")
    def open_month(client: OfClient, month: str) -> RedirectResponse:
        return RedirectResponse(_address(client, get_month(month)), 303)

    @router.post("/clients/{client_id}/delete")
    def delete_client(client: OfClient) -> RedirectResponse:
        workbench.delete_client(client)
        return RedirectResponse("/?deleted=true", 303)

    # The files of a month

    def month_page(
        request: Request,
        client: Client,
        month: Month,
        filters: view.Filters | None = None,
        status_code: int = 200,
        **context: object,
    ) -> HTMLResponse:
        lines = workbench.lines(client, month)
        summaries = view.summarise(lines)
        filters = filters or view.Filters()
        if filters.group is None:
            group = next((g for g, summary in summaries.items() if summary.lines), Group.QUESTION)
            filters = replace(filters, group=group)
        return render(
            request,
            "month.html",
            status_code,
            client=client,
            month=month,
            register=store.register_file(client.id, month),
            register_rows=len(store.entries(client.id, month)),
            statement=store.statement_file(client.id, month),
            statement_documents=len(store.documents(client.id, month)),
            not_compared_names=NOT_COMPARED,
            is_ready=workbench.is_ready(client, month),
            summaries=summaries,
            chunk=view.chunk_of(lines, filters),
            **context,
        )

    @router.get("/clients/{client_id}/{month}")
    def show_month(
        request: Request,
        client: OfClient,
        month: OfMonth,
        filters: Annotated[view.Filters, Depends()],
        change: Annotated[Change, Depends()],
        newer_file: bool = False,
    ) -> HTMLResponse:
        return month_page(request, client, month, filters, change=change if newer_file else None)

    @router.post("/clients/{client_id}/{month}/register")
    def upload_register(
        request: Request, client: OfClient, month: OfMonth, file: Annotated[UploadFile, File()]
    ) -> Response:
        try:
            content = _read_upload(file)
            change = workbench.upload_register(client, month, file.filename or "", content)
        except UnreadableFileError as error:
            message = str(error)
            return month_page(request, client, month, None, 422, register_error=message)
        if not workbench.is_read(client, month):
            return RedirectResponse(f"{_address(client, month)}/columns", 303)
        return RedirectResponse(_address(client, month, change), 303)

    @router.post("/clients/{client_id}/{month}/statement")
    def upload_statement(
        request: Request,
        client: OfClient,
        month: OfMonth,
        files: Annotated[list[UploadFile], File()],
    ) -> Response:
        try:
            contents = [(file.filename or "", _read_upload(file)) for file in files]
            change = workbench.upload_statement(client, month, contents)
        except UnreadableFileError as error:
            message = str(error)
            return month_page(request, client, month, None, 422, statement_error=message)
        return RedirectResponse(_address(client, month, change), 303)

    @router.get("/clients/{client_id}/{month}/columns")
    def show_columns(request: Request, client: OfClient, month: OfMonth) -> HTMLResponse:
        return columns_page(request, client, month)

    def columns_page(
        request: Request, client: Client, month: Month, status_code: int = 200, error: str = ""
    ) -> HTMLResponse:
        choice = workbench.column_choice(client, month)
        if choice is None:
            raise HTTPException(404, "There is no purchase register for this month.")
        return render(
            request,
            "columns.html",
            status_code,
            client=client,
            month=month,
            choice=choice,
            labels=COLUMN_LABELS,
            error=error,
        )

    @router.post("/clients/{client_id}/{month}/columns")
    def choose_columns(
        request: Request,
        client: OfClient,
        month: OfMonth,
        form: Annotated[FormData, Depends(_read_form)],
    ) -> Response:
        columns = {column: str(form[column]) for column in Column if form.get(column)}
        try:
            workbench.choose_columns(client, month, columns)
        except WrongInputError as error:
            return columns_page(request, client, month, 422, str(error))
        return RedirectResponse(_address(client, month), 303)

    # The result of a month

    @router.get("/clients/{client_id}/{month}/lines")
    def show_lines(
        request: Request,
        client: OfClient,
        month: OfMonth,
        filters: Annotated[view.Filters, Depends()],
        start: int = 0,
    ) -> HTMLResponse:
        chunk = view.chunk_of(workbench.lines(client, month), filters, start)
        template = "lines.html" if start else "table.html"
        return render(request, template, client=client, month=month, chunk=chunk)

    @router.post("/clients/{client_id}/{month}/answers")
    def save_answer(
        request: Request,
        client: OfClient,
        month: OfMonth,
        booking: Annotated[str, Form()],
        document: Annotated[str, Form()],
        answer: Annotated[str, Form()],
        group: Annotated[Group, Form()],
    ) -> Response:
        """Returns the pair in its new state, and what the answer changed elsewhere."""
        pair = booking, document
        before = workbench.lines(client, month)
        workbench.answer(client, pair, {"same": True, "different": False}.get(answer))
        if "hx-request" not in request.headers:
            return RedirectResponse(f"{_address(client, month)}?group={group.value}", 303)
        after = workbench.lines(client, month)
        appeared, settled = _changed_questions(before, after, pair)
        return render(
            request,
            "answered.html",
            client=client,
            month=month,
            group=group,
            line=_find(after, pair) or _find(before, pair),
            answer=answer,
            appeared=appeared if group is Group.QUESTION else [],
            settled=settled if group is Group.QUESTION else [],
            summaries=view.summarise(after),
        )

    @router.get("/clients/{client_id}/{month}/suppliers")
    def show_suppliers(request: Request, client: OfClient, month: OfMonth) -> HTMLResponse:
        lines = workbench.lines(client, month)
        requests = view.supplier_requests(lines, client.name, client.gstin)
        return render(request, "suppliers.html", client=client, month=month, requests=requests)

    @router.get("/clients/{client_id}/{month}/export.xlsx")
    def export(client: OfClient, month: OfMonth) -> Response:
        content = write_report(client, month, workbench.lines(client, month))
        name = f"gstr2b-match-{client.gstin}-{month}.xlsx"
        headers = {"Content-Disposition": f'attachment; filename="{name}"'}
        return Response(content, media_type=EXCEL, headers=headers)

    return router


async def _read_form(request: Request) -> FormData:
    return await request.form()


def _read_upload(file: UploadFile) -> bytes:
    content = file.file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise UnreadableFileError("This file is larger than 50 MB.")
    if not content:
        raise UnreadableFileError("Choose a file that is not empty.")
    return content


def _address(client: Client, month: Month, change: Change | None = None) -> str:
    query = f"?{urlencode({'newer_file': True, **asdict(change)})}" if change else ""
    return f"/clients/{client.id}/{month}{query}"


def _find(lines: Sequence[Line], pair: Pair) -> Line | None:
    return next((line for line in lines if line.pair == pair), None)


def _changed_questions(
    before: Sequence[Line], after: Sequence[Line], answered: Pair
) -> tuple[list[Line], list[Line]]:
    """An answer frees or takes an invoice, so other questions can appear or be settled."""
    asked, asking = (
        {line.pair: line for line in lines if line.group is Group.QUESTION}
        for lines in (before, after)
    )
    appeared = [line for pair, line in asking.items() if pair not in asked and pair != answered]
    settled = [line for pair, line in asked.items() if pair not in asking and pair != answered]
    return appeared, settled


def _recent_months(count: int) -> list[Month]:
    """The last finished month first, because its GSTR-2B is the newest there is."""
    today = date.today()  # noqa: DTZ011 - the calendar of this computer is the right one
    newest = today.year * 12 + today.month - 2
    return [Month(index // 12, index % 12 + 1) for index in range(newest, newest - count, -1)]
