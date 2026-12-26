"""The pages without a browser: what they answer, and whom they refuse."""

import html
import io
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from openpyxl import load_workbook

from evaluation.files import register_csv, statement_json
from gstr2b_match import samples
from gstr2b_match.dates import Month
from gstr2b_match.documents import BookEntry, PortalDocument, with_keys
from gstr2b_match.store import Client
from gstr2b_match.web.app import create_app
from gstr2b_match.workbench import Workbench

from .build import amounts, document, row

NOVEMBER = Month(2026, 11)
MONTH = "/clients/1/2026-11"


@pytest.fixture
def new_web(workbench: Workbench) -> Iterator[TestClient]:
    app = create_app(workbench)
    with TestClient(app, "http://127.0.0.1:8400", raise_server_exceptions=False) as browser:
        yield browser


@pytest.fixture
def web(new_web: TestClient, client: Client) -> TestClient:
    """The pages after the first client was added."""
    assert client.id == 1
    return new_web


def text_of(response: Response) -> str:
    plain = re.sub(r"<(script|template).*?</\1>|<[^>]+>", " ", response.text, flags=re.DOTALL)
    return " ".join(html.unescape(plain).split())


def upload(web: TestClient, rows: list[BookEntry], documents: list[PortalDocument]) -> Response:
    filed = [replace(item, filed_on=date(2026, 12, 9)) for item in documents]
    statement = {"files": ("2b.json", statement_json(filed, samples.GSTIN, NOVEMBER))}
    assert web.post(f"{MONTH}/statement", files=statement).status_code == 200
    response = web.post(f"{MONTH}/register", files={"file": ("books.csv", register_csv(rows))})
    if response.url.path.endswith("/columns"):
        names = re.findall(r'<select name="(\w+)">(.*?)</select>', response.text, re.DOTALL)
        chosen = {
            name: found[1]
            for name, options in names
            if (found := re.search(r'<option value="([^"]+)" selected>', options))
        }
        response = web.post(f"{MONTH}/columns", data=chosen)
    return response


def answer(
    web: TestClient, rows: list[BookEntry], documents: list[PortalDocument], value: str
) -> Response:
    form = {
        "booking": with_keys(rows)[0].key,
        "document": with_keys(documents)[0].key,
        "answer": value,
        "group": "question",
    }
    return web.post(f"{MONTH}/answers", data=form, headers={"HX-Request": "true"})


def test_from_a_new_client_to_the_excel_file(new_web: TestClient) -> None:
    page = new_web.post("/clients", data={"gstin": samples.GSTIN.lower(), "name": "Sample Stores"})
    assert page.url.path == "/clients/1" and "No files yet" in text_of(page)
    assert "when both files are here" in text_of(new_web.get(MONTH))
    page = upload(new_web, [row("4812"), row("INV/9")], [document("4821"), document("INV/9")])
    assert "To confirm 1 ₹180.00 depends on your answers" in text_of(page)
    assert "2b.json 2 documents, generated on 14-12-2026, read" in text_of(page)
    assert "two neighbouring characters of the number are swapped" in text_of(page)
    assert "Keys: J next, K back, Y same, N different, U undo" in text_of(page)
    matched = text_of(new_web.get(f"{MONTH}?group=matched"))
    assert "Supplier, number, date and tax are the same." in matched
    assert "Keys:" not in matched
    report = new_web.get(f"{MONTH}/export.xlsx")
    assert load_workbook(io.BytesIO(report.content))["Matched"].max_row == 2
    page = new_web.post("/clients/1/delete")
    assert "The client is deleted" in text_of(page)
    assert new_web.get(MONTH).status_code == 404


def test_an_answer_returns_the_line_and_the_new_counts(web: TestClient) -> None:
    rows, documents = [row("4812"), row("4812", at=3)], [document("4821"), document("4182")]
    upload(web, rows[:1], documents)
    different = answer(web, rows, documents, "different")
    assert "Different invoices" in text_of(different)
    # The second best pair becomes a question, and the counts above the table are replaced.
    assert different.text.count('<tbody class="line') == 2
    assert "4<mark>18</mark>2" in different.text
    assert 'id="groups" hx-swap-oob="true"' in different.text
    page = text_of(web.get(f"{MONTH}?group=question"))
    assert "You said it is not 4821 of 10-11-2026" in page

    undone = answer(web, rows, documents, "undo")
    assert "Same invoice" in undone.text and undone.text.count('<tbody class="line') == 1
    assert re.search(r'<tbody id="line-[\w-]+" hx-swap-oob="delete">', undone.text)
    assert "You confirmed it" in answer(web, rows, documents, "same").text


def test_keeps_what_was_typed_if_the_gstin_is_wrong(new_web: TestClient) -> None:
    page = new_web.post("/clients", data={"gstin": "27SAMXP1234L1ZG", "name": "Sample <Stores>"})
    assert page.status_code == 422
    assert "The GSTIN fails the check digit." in page.text
    assert 'value="27SAMXP1234L1ZG"' in page.text and "Sample &lt;Stores&gt;" in page.text


def test_shows_file_errors_next_to_the_file(web: TestClient) -> None:
    for name, field in (("register", "file"), ("statement", "files")):
        page = web.post(f"{MONTH}/{name}", files={field: ("notes.pdf", b"%PDF-1.7 \x00")})
        assert page.status_code == 422
        assert re.search(r'<p class="error" role="alert">This is n[^<]+</p>', page.text)
    page = web.post(f"{MONTH}/register", files={"file": ("empty.csv", b"")})
    assert "Choose a file that is not empty." in page.text


def test_rows_that_cannot_be_read_are_named(web: TestClient) -> None:
    books = register_csv([row("INV/1"), row("INV/2", at=3)]).replace(b"10-11-2026", b"soon", 2)
    upload(web, [row("INV/9")], [document("INV/1")])
    page = web.post(f"{MONTH}/register", files={"file": ("books.csv", books)})
    assert "1 row could not be read" in text_of(page)
    assert "Row 2: “soon” is not a date" in text_of(page)


def test_a_long_result_is_loaded_while_scrolling(web: TestClient) -> None:
    value = amounts("10", "0.9", "0.9")
    page = upload(web, [row(f"INV/{n}", value=value) for n in range(1, 251)], [])
    sizes = []
    while True:
        sizes.append(page.text.count('<tbody class="line'))
        more = re.search(r'<tbody hx-get="([^"]+)" hx-trigger="revealed"', page.text)
        if more is None:
            break
        page = web.get(html.unescape(more[1]))
    assert sizes == [100, 100, 50]


def test_text_from_files_is_never_html(web: TestClient) -> None:
    supplier = "<img src=x onerror=alert(1)>"
    page = upload(web, [replace(row("INV/1"), supplier=supplier)], [])
    for text in (page.text, web.get(f"{MONTH}/suppliers").text):
        assert "&lt;img src=x onerror=alert(1)&gt;" in text and "<img" not in text


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://example.com"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:3000"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
def test_refuses_requests_from_other_sites(web: TestClient, headers: dict[str, str]) -> None:
    assert web.post("/clients/1/delete", headers=headers).status_code == 403
    assert web.get("/clients/1").status_code == 200


def test_refuses_other_host_names(web: TestClient) -> None:
    assert web.get("/", headers={"Host": "example.com"}).status_code == 400


def test_pages_load_nothing_from_elsewhere_and_are_not_cached(web: TestClient) -> None:
    page = web.get("/")
    assert "default-src 'self'" in page.headers["Content-Security-Policy"]
    assert page.headers["Cache-Control"] == "no-store"
    sources = re.findall(r'(?:src|href)="([^"]+)"', page.text)
    assert sources and all(source.startswith("/") for source in sources)


@pytest.mark.parametrize(
    ("path", "status", "message"),
    [
        ("/nothing", 404, "There is no such page."),
        ("/clients/7", 404, "There is no such client."),
        ("/clients/1/2026-13", 404, "There is no such month."),
        ("/clients/1/2026-11/columns", 404, "There is no purchase register for this month."),
        ("/clients/1/2026-11?group=other", 422, "This address or form is not complete."),
        ("/samples/..%2F__init__.py", 404, "There is no such"),
    ],
)
def test_errors_are_pages_too(web: TestClient, path: str, status: int, message: str) -> None:
    page = web.get(path)
    assert page.status_code == status
    assert message in text_of(page) and "Go to the clients" in page.text


def test_a_crash_is_a_page_too(web: TestClient, workbench: Workbench) -> None:
    workbench.store.path.unlink()
    page = web.get("/clients/1")
    assert page.status_code == 500 and "Something went wrong." in text_of(page)


def test_sample_files_can_be_downloaded(new_web: TestClient) -> None:
    page = new_web.post("/sample")
    assert page.url.path == MONTH and "To confirm" in page.text
    for name in samples.FILES:
        assert new_web.get(f"/samples/{name}").content == samples.read(name)
