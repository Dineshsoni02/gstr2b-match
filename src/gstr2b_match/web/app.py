"""Builds the web application and guards it.

There is no login, because only this computer can reach the pages. But every web site that is open
in the same browser can send requests to this computer too, so requests from other sites are
refused.
"""

from collections.abc import Awaitable, Callable
from datetime import date, datetime
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import view
from ..money import format_amount
from ..workbench import Workbench
from .routes import make_router

HERE = Path(__file__).parent
# Nothing may be loaded from another server, and nothing may be sent to one.
CONTENT_POLICY = (
    "default-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "object-src 'none'"
)


def create_app(workbench: Workbench) -> FastAPI:
    app = FastAPI(title="gstr2b-match", docs_url=None, redoc_url=None, openapi_url=None)
    templates = _make_templates(workbench)

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method != "GET" and not _comes_from_these_pages(request):
            return PlainTextResponse("This request comes from another web site.", 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CONTENT_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        # Tax data stays out of the cache of the browser.
        is_static = request.url.path.startswith("/static/")
        response.headers["Cache-Control"] = "no-cache" if is_static else "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def show_error(request: Request, error: HTTPException) -> Response:
        # The router knows no texts of its own, only “Not Found” and the like.
        is_own_text = error.detail != HTTPStatus(error.status_code).phrase
        message = error.detail if is_own_text else "There is no such page."
        return templates.TemplateResponse(
            request, "error.html", {"message": message}, error.status_code
        )

    @app.exception_handler(RequestValidationError)
    async def show_invalid(request: Request, _: RequestValidationError) -> Response:
        message = "This address or form is not complete."
        return templates.TemplateResponse(request, "error.html", {"message": message}, 422)

    @app.exception_handler(Exception)
    async def show_crash(request: Request, _: Exception) -> Response:
        message = "Something went wrong. The window in which the program runs says what."
        return templates.TemplateResponse(request, "error.html", {"message": message}, 500)

    # With a name of its own that points to 127.0.0.1, another site could read the pages.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.include_router(make_router(workbench, templates))
    return app


def _comes_from_these_pages(request: Request) -> bool:
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    origin = request.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == request.headers.get("host")


def _make_templates(workbench: Workbench) -> Jinja2Templates:
    templates = Jinja2Templates(directory=HERE / "templates")
    environment = templates.env
    environment.trim_blocks = environment.lstrip_blocks = True
    environment.filters["money"] = format_amount
    environment.filters["day"] = _day
    environment.filters["moment"] = _moment
    environment.filters["count"] = _count
    environment.filters["cell"] = _cell
    environment.globals["view"] = view
    environment.globals["data_file"] = str(workbench.store.path.resolve())
    return templates


def _day(day: date) -> str:
    return f"{day:%d-%m-%Y}"


def _moment(moment: datetime) -> str:
    local = moment.astimezone()
    return f"{local.day} {local:%b %Y, %H:%M}"


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}" if number == 1 else f"{number:,} {noun}s"


def _cell(value: object) -> str:
    """A cell of an uploaded file, for the preview."""
    return _day(value) if isinstance(value, date) else "" if value is None else str(value)
