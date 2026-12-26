"""The main path in a real browser, against the program as a user starts it."""

import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from openpyxl import load_workbook
from playwright.sync_api import ConsoleMessage, Page, Request, expect, sync_playwright

from gstr2b_match import samples

PORT = 8400
ADDRESS = f"http://127.0.0.1:{PORT}"
MONTH = f"{ADDRESS}/clients/1/{samples.MONTH}"


def _port_answers() -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", PORT)) == 0


@pytest.fixture
def program(tmp_path: Path) -> Iterator[None]:
    if _port_answers():  # perhaps with real clients in it
        pytest.fail(f"Port {PORT} is in use. Stop the program before you run the browser test.")
    command = [sys.executable, "-m", "gstr2b_match", "--data", str(tmp_path / "data")]
    with subprocess.Popen(command) as process:
        try:
            deadline = time.monotonic() + 30
            while not _port_answers():
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
            yield
        finally:
            process.terminate()


@pytest.fixture
def page(program: None) -> Iterator[Page]:  # noqa: ARG001
    """Fails if a page reports an error, or if it wants anything from another server."""
    problems: list[str] = []

    def note_error(text: ConsoleMessage) -> None:
        if text.type == "error":
            problems.append(text.text)

    def note_foreign(request: Request) -> None:
        if not request.url.startswith(f"{ADDRESS}/"):
            problems.append(request.url)

    with sync_playwright() as playwright:
        chromium = playwright.chromium
        # Playwright's own browser if it is installed, otherwise the Chrome of this computer.
        channel = None if Path(chromium.executable_path).exists() else "chrome"
        browser = chromium.launch(channel=channel)
        context = browser.new_context(viewport={"width": 1280, "height": 860})
        context.grant_permissions(["clipboard-read", "clipboard-write"])
        page = context.new_page()
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on("console", note_error)
        page.on("request", note_foreign)
        yield page
        browser.close()
    assert problems == []


def count_in(page: Page, title: str) -> int:
    return int(page.locator(".groups a", has_text=title).locator(".number").inner_text())


def test_main_path(page: Page, tmp_path: Path) -> None:
    page.goto(ADDRESS)
    page.get_by_label("GSTIN").fill(samples.GSTIN)
    page.get_by_label("Name").fill("Sample Stores")
    page.get_by_role("button", name="Add client").click()
    expect(page.get_by_role("heading", name="Sample Stores")).to_be_visible()

    # Both files, with the columns in between
    page.goto(MONTH)
    page.locator("input[name=file]").set_input_files(samples.path_of(samples.REGISTER))
    expect(page.get_by_label("Invoice number of the supplier")).to_have_value(
        "Supplier Invoice No."
    )
    page.get_by_role("button", name="Use these columns").click()
    page.locator("input[name=files]").set_input_files(samples.path_of(samples.STATEMENT))
    expect(page.locator(".groups [aria-current]")).to_contain_text("To confirm")
    questions, books_only = count_in(page, "To confirm"), count_in(page, "Only in the books")
    lines = page.locator(".line")
    expect(lines).to_have_count(questions)

    # Two answers without the mouse
    page.keyboard.press("j")
    page.keyboard.press("y")
    expect(lines.nth(0)).to_contain_text("You confirmed it")
    expect(lines.nth(1).get_by_role("button", name="Same invoice")).to_be_focused()
    page.keyboard.press("n")
    expect(lines.nth(1)).to_contain_text("Different invoices")
    expect(page.locator(".groups [aria-current] .number")).to_have_text(str(questions - 2))
    assert count_in(page, "Only in the books") == books_only + 1

    # A newer file for the same month keeps them, and they can still be taken back
    page.locator("input[name=files]").set_input_files(samples.path_of(samples.NEWER_STATEMENT))
    expect(page.get_by_role("status")).to_contain_text("1 new, 1 gone. 2 answers kept.")
    assert count_in(page, "To confirm") == questions - 2
    page.get_by_role("link", name="Only in the books").click()
    rejected = page.locator(".line", has_text="You said it is not")
    rejected.get_by_role("button", name="Undo").click()
    expect(page.locator(".groups a", has_text="To confirm")).to_contain_text(str(questions - 1))

    # Search and messages to suppliers
    page.goto(f"{MONTH}?group=books-only")
    supplier = lines.last.locator("strong").inner_text()
    page.get_by_role("searchbox").fill(supplier)
    expect(page.locator("#result").get_by_role("status")).to_contain_text("found")
    expect(lines.filter(has_not_text=supplier)).to_have_count(0)
    page.get_by_role("link", name="Ask suppliers").click()
    page.get_by_role("button", name="Copy message").first.click()
    expect(page.get_by_role("button", name="Copied")).to_be_visible()
    assert "in our books, but not in our GSTR-2B" in page.evaluate("navigator.clipboard.readText()")

    # The Excel file knows the answer
    page.goto(MONTH)
    with page.expect_download() as download:
        page.get_by_role("link", name="Save as Excel").click()
    download.value.save_as(tmp_path / "report.xlsx")
    rows = [
        cells
        for sheet in load_workbook(tmp_path / "report.xlsx").worksheets
        for cells in sheet.iter_rows(values_only=True)
    ]
    assert sum(cells[-1] == "yes" for cells in rows) == 1

    page.goto(f"{ADDRESS}/clients/1")
    page.get_by_text("Delete this client").click()
    page.get_by_role("button", name="Delete client and data").click()
    expect(page.get_by_role("status")).to_contain_text("deleted")
    expect(page.get_by_text("Sample Stores")).to_have_count(0)


def test_pages_fit_on_a_phone(page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(ADDRESS)
    page.get_by_role("button", name="Try it with made-up data").click()
    groups = ("question", "difference", "books-only", "portal-only", "matched")
    addresses = [f"{MONTH}?group={group}" for group in groups]
    addresses += [f"{MONTH}/suppliers", f"{MONTH}/columns", f"{ADDRESS}/clients/1", ADDRESS]
    for address in addresses:
        page.goto(address)
        width = page.evaluate("document.documentElement.scrollWidth")
        assert width <= 390, address
