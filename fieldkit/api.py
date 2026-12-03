"""The JSON a phone app reads: one shape for errors, pages and writes, and two routes every
app has, ``GET /api/v1/status`` and ``GET /api/v1/runs``. An app adds only its own resources
under ``/api/v1``. Needs the ``web`` extra.

    api.mount(app, name="toys", version=s.version, db=db, next_run=lambda: next_at)

There is no sign-in here. The gateway checks every request before it reaches the app: the
browser's cookie, or the phone's token, on the same route. ``/api/v1`` must never be on an
open route.

The shapes:

- Keys are ``snake_case``. Times are ISO 8601 in UTC (``2026-01-02T07:00:00Z``) or null.
- An error is ``{"error": "<sentence>"}`` with its status: raise ``Problem`` or return
  ``problem(...)``.
- A list is ``paged(...)``: ``items``, ``page``, ``pages``, ``per_page``, ``total``. Read the
  page with ``page_number``: a bad value is a 400, never a silent page 1.
- A write names what it acts on in the path and carries the version it saw as ``seen`` in the
  body. A stale write is 409 with ``current``, the version the server holds; a write that is
  not allowed is 422. The comparison must be part of the write itself (one conditional
  ``UPDATE``, or read-check-write inside ``BEGIN IMMEDIATE``); ``check_seen`` only shapes the
  refusal once the write has found it.
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
from typing import Any, Callable

from fastapi import Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException

from . import runs
from .db import DB

VERSION = 1
PREFIX = "/api/v1"
PER_PAGE = 50
_PAGE = re.compile(r"[1-9][0-9]{0,8}")
_ISO = "%Y-%m-%dT%H:%M:%SZ"


class Problem(Exception):
    """An answer of ``{"error": error, **extra}`` with ``status``; ``mount`` teaches the app
    to send it."""

    def __init__(self, status: int, error: str, **extra: Any) -> None:
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


def problem(status: int, error: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": error, **extra}, status_code=status)


def check_seen(seen: Any, current: Any) -> None:
    """Refuse a write made from a stale page: 409, with the version the server holds."""
    if seen != current:
        raise Problem(409, "This has changed since it was loaded. Reload it.", current=current)


def page_number(request: Request) -> int:
    """``?page=`` as a whole number from 1; absent is 1, anything else is a 400."""
    text = request.query_params.get("page")
    if text is None:
        return 1
    if not _PAGE.fullmatch(text):
        raise Problem(400, "page must be a whole number from 1")
    return int(text)


def paged(items: list, page: int, total: int, per_page: int = PER_PAGE) -> dict[str, Any]:
    """One page of a list. A page past the end has no items and the true ``pages``."""
    return {
        "items": items,
        "page": page,
        "pages": max(1, -(-total // per_page)),
        "per_page": per_page,
        "total": total,
    }


def iso(when: dt.datetime | str | float | None) -> str | None:
    """A time as the phone reads it: a datetime, a ledger stamp or a unix time (0 is none)."""
    if not when:
        return None
    if isinstance(when, str):
        when = runs.parse(when)
    elif not isinstance(when, dt.datetime):
        when = dt.datetime.fromtimestamp(when, dt.timezone.utc)
    return when.astimezone(dt.timezone.utc).strftime(_ISO)


def _run(row: Any, sources: list, running: bool) -> dict[str, Any]:
    # Whether a run is alive is the lock's answer, not the row's: a row left "running" by a
    # process that died reads as interrupted before the next sweep marks it so.
    status = row["status"]
    if status == "running" and not running:
        status = "interrupted"
    return {
        "id": row["id"],
        "trigger": row["trigger"],
        "started_at": iso(row["started"]),
        "finished_at": iso(row["finished"]),
        "status": status,
        "listings": row["listings"],
        "alerts": row["alerts"],
        "error": row["error"],
        "sources": [
            {
                "name": s["name"],
                "count": s["count"],
                "error": s["error"],
                "seconds": s["seconds"],
                "partial": bool(s["partial"]),
            }
            for s in sources
        ],
    }


def _runs(
    db: DB, ledger: runs.Ledger, running: bool, limit: int, offset: int = 0
) -> list[dict[str, Any]]:
    rows = db.all(
        f"SELECT * FROM {ledger.runs} ORDER BY id DESC LIMIT ? OFFSET ?",  # nosec B608
        limit,
        offset,
    )
    marks = ",".join("?" * len(rows))
    by_run: dict[int, list] = {}
    for s in db.all(
        f"SELECT * FROM {ledger.sources} WHERE run_id IN ({marks})"  # nosec B608
        " ORDER BY name",
        *[r["id"] for r in rows],
    ):
        by_run.setdefault(s["run_id"], []).append(s)
    return [_run(r, by_run.get(r["id"], []), running) for r in rows]


def _ours(request: Request) -> bool:
    """Whether the request is for the phone's routes, wherever the app itself is mounted."""
    path: str = request.scope["path"]
    root: str = request.scope.get("root_path", "")
    if root and path.startswith(root):
        path = path[len(root) :]
    return path == PREFIX or path.startswith(PREFIX + "/")


async def _answer(handler: Any, request: Request, exc: Exception) -> Response:
    """Call a handler that may be a plain function or a coroutine function."""
    got = handler(request, exc)
    return await got if inspect.isawaitable(got) else got  # type: ignore[no-any-return]


def mount(  # pylint: disable=too-many-arguments
    app,
    *,
    name: str,
    version: str,
    db: DB,
    ledger: runs.Ledger | None = None,
    next_run: Callable[[], dt.datetime | None] | None = None,
    delivered: str = runs.DELIVERED,
) -> None:
    """Add ``GET /api/v1/status`` and ``GET /api/v1/runs`` to a FastAPI app, and the
    ``Problem`` answer. ``ledger`` is for an app that keeps the ledger under a prefix;
    ``delivered`` is the condition its last-success gauge uses, so the two agree."""
    book = ledger or runs.Ledger()

    @app.exception_handler(Problem)
    def _problem(_request: Request, exc: Problem) -> JSONResponse:
        return problem(exc.status, exc.error, **exc.extra)

    # The framework's own errors (an unknown path, a wrong method, a body that does not parse)
    # take the same shape under /api/v1, so a phone never meets {"detail": ...}. Anywhere else
    # the handler the app already had (or the framework's) still answers.
    was_http = app.exception_handlers.get(HTTPException, http_exception_handler)
    was_invalid = app.exception_handlers.get(
        RequestValidationError, request_validation_exception_handler
    )

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException) -> Response:
        if not _ours(request):
            return await _answer(was_http, request, exc)
        answer = problem(exc.status_code, str(exc.detail))
        answer.headers.update(exc.headers or {})
        return answer

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> Response:
        if not _ours(request):
            return await _answer(was_invalid, request, exc)
        return problem(422, "The request could not be read.")

    @app.get("/api/v1/status")
    def _status() -> dict[str, Any]:
        running = runs.busy(db)
        last = _runs(db, book, running, 1)
        return {
            "name": name,
            "version": version,
            "api": VERSION,
            "running": running,
            "last_run": last[0] if last else None,
            "last_success_at": iso(book.last_success(db, delivered)),
            "next_run_at": iso(next_run()) if next_run else None,
        }

    @app.get("/api/v1/runs")
    def _list(request: Request) -> dict[str, Any]:
        page = page_number(request)
        total = db.all(f"SELECT COUNT(*) n FROM {book.runs}")[0]["n"]  # nosec B608
        return paged(_runs(db, book, runs.busy(db), PER_PAGE, (page - 1) * PER_PAGE), page, total)
