"""The JSON a phone app reads: one shape for errors, pages and writes, and three routes every
app has, ``GET /api/v1/status``, ``GET /api/v1/runs`` and ``GET /api/v1/notifications``. An app
adds only its own resources under ``/api/v1``. Needs the ``web`` extra.

    api.mount(app, name="okimono", version=s.version, db=db, next_run=lambda: next_at)

There is no sign-in here. The gateway checks every request before it reaches the app: the
browser's cookie, or the phone's token, on the same route. ``/api/v1`` must never be on an
open route.

The shapes:

- Keys are ``snake_case``. Times are ISO 8601 in UTC (``2026-01-02T07:00:00Z``) or null.
- An error is ``{"error": "<sentence>"}`` with its status: raise ``Problem`` or return
  ``problem(...)``.
- A list is ``paged(...)``: ``items``, ``page``, ``pages``, ``per_page``, ``total``. Read the
  page with ``page_number``: a bad value is a 400, never a silent page 1. A list that copies a
  web page is ``from_pager(items, pager, asked)``, and what its filters may be set to is
  ``choices(...)``: ``[{"value", "label"}]``.
- A write names what it acts on in the path and carries the version it saw as ``seen`` in the
  body. A stale write is 409 with ``current``, the version the server holds; a write that is
  not allowed is 422. The comparison must be part of the write itself (one conditional
  ``UPDATE``, or read-check-write inside ``BEGIN IMMEDIATE``); ``check_seen`` and
  ``stale`` only shape the refusal once the write has found it.
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
from typing import Any, Callable, Iterable, Literal

from fastapi import Body, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from . import clients, diagnostics, guard, health, images, notify, push, reminders, runs, traces
from .config import Common
from .db import DB

VERSION = 1
PREFIX = "/api/v1"
PER_PAGE = 50
STALE = "This has changed since it was loaded. Reload it."
_PAGE = re.compile(r"[1-9][0-9]{0,8}")
_ISO = "%Y-%m-%dT%H:%M:%SZ"
_TOKEN = re.compile(r"[0-9a-fA-F]{64,200}")


class Problem(Exception):
    """An answer of ``{"error": error, **extra}`` with ``status``; ``mount`` teaches the app
    to send it. ``error`` is sent as a sentence (``runs.sentence``)."""

    def __init__(self, status: int, error: str, **extra: Any) -> None:
        error = runs.sentence(error)
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


def problem(status: int, error: str, **extra: Any) -> JSONResponse:
    """The same answer returned instead of raised; ``error`` is sent as a sentence."""
    return JSONResponse({"error": runs.sentence(error), **extra}, status_code=status)


def stale(current: Any, error: str = STALE) -> Problem:
    """The refusal of a write that has already found itself stale (a conditional ``UPDATE`` that
    matched nothing, ``verdict.Stale`` caught): 409 with ``current``, the version the server
    holds. To compare two values use ``check_seen``; for a web form, ``forms.stale``.

    It is returned, not raised: ``raise api.stale(e.current) from e``. A transaction that must
    commit first may return it for its caller to raise. A route must raise it: a ``Problem`` that
    a route returns is not sent as a 409."""
    return Problem(409, error, current=current)


def check_seen(seen: Any, current: Any) -> None:
    """Refuse a write made from a stale page, by comparing two values: ``stale(current)`` is
    raised when they differ. A write that already knows it is stale raises ``stale`` itself."""
    if seen != current:
        raise stale(current)


def page_number(request: Request) -> int:
    """``?page=`` as a whole number from 1; absent is 1, anything else is a 400."""
    text = request.query_params.get("page")
    if text is None:
        return 1
    if not _PAGE.fullmatch(text):
        raise Problem(400, "Page must be a whole number from 1.")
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


def from_pager(items: list, pager: Any, asked: int) -> dict[str, Any]:
    """``paged`` for a list that copies a web page: ``pager`` is the page's ``pages.pager`` and
    ``asked`` the page the phone asked for. The pager shows its last page for one past the end;
    the phone gets no items there, and the true ``pages``."""
    if pager.total is None:
        raise ValueError("a phone list needs a pager with a total")
    return paged(items if asked == pager.page else [], asked, pager.total, pager.per_page)


def choices(options: Iterable[Any]) -> list[dict[str, Any]]:
    """What a filter may be set to, for the phone's picker: ``[{"value", "label"}]`` from the
    choices a ``pages.select`` takes, ``(value, label)`` pairs or plain values. A picker has no
    groups: pass a grouped select's choices in the order they are drawn."""
    return [
        (
            {"value": c, "label": c}
            if isinstance(c, (str, int, float))
            else {"value": c[0], "label": c[1]}
        )
        for c in options
    ]


def iso(when: dt.datetime | str | float | None) -> str | None:
    """A time as the phone reads it: a datetime, a ledger stamp or a unix time (0 is none)."""
    if not when:
        return None
    if isinstance(when, str):
        when = runs.parse(when)
    elif not isinstance(when, dt.datetime):
        when = dt.datetime.fromtimestamp(when, dt.timezone.utc)
    return when.astimezone(dt.timezone.utc).strftime(_ISO)


def coverage(
    title: str,
    *,
    tone: Literal["plain", "ok", "warn", "bad"],
    text: str | None = None,
    last_success: dt.datetime | str | float | None = None,
    action: tuple[str, str] | None = None,
) -> dict[str, str | None]:
    """One source check for a page and its phone response. The app supplies the words and
    decides what counts as complete. The time is the last successful check of the source,
    independent of when the client fetched the page. The optional action opens a local page.
    """
    success = iso(last_success)
    if tone == "ok" and not success:
        raise ValueError("A complete check needs a last success time")
    label, path = action or (None, None)
    if action and (not label or not path or not re.fullmatch(r"/(?!/)[^\s\\]*", path)):
        raise ValueError("A coverage action needs a label and a local path")
    return {
        "title": title,
        "tone": tone,
        "text": text,
        "last_success_at": success,
        "action": label,
        "path": path,
    }


def _run(row: Any, sources: list, alive: bool, items: tuple[str, str]) -> dict[str, Any]:
    # Whether a run is alive is the lock's answer (or the app's), not the row's: a row left
    # "running" by a process that died reads as interrupted before the next sweep marks it so.
    status = row["status"]
    if status == "running" and not alive:
        status = "interrupted"
    label, tone = runs.state(status)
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
        "state_label": label,
        "tone": tone,
        "summary": runs.summary({"status": status, "listings": row["listings"]}, sources, items),
    }


Alive = Callable[[Any], bool]


def _alive(db: DB, alive: Alive | None) -> Alive:
    """The app's own answer, or the sweep lock's, read once for the whole request."""
    if alive is not None:
        return alive
    held = runs.busy(db)
    return lambda _row: held


def _rows(
    db: DB,
    ledger: runs.Ledger,
    limit: int,
    offset: int = 0,
    where: str = "",
    args: tuple = (),
) -> list[tuple[Any, list]]:
    """Ledger rows, newest first, each with its source rows. ``where`` is a condition written
    in the app's code, its values bound from ``args``."""
    rows = db.all(
        f"SELECT * FROM {ledger.runs}{_where(where)}"  # nosec B608
        " ORDER BY id DESC LIMIT ? OFFSET ?",
        *args,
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
    return [(r, by_run.get(r["id"], [])) for r in rows]


def _where(where: str) -> str:
    return f" WHERE ({where})" if where else ""


def _runs(
    db: DB,
    ledger: runs.Ledger,
    alive: Alive,
    items: tuple[str, str],
    limit: int,
    offset: int = 0,
) -> list[dict[str, Any]]:
    return [
        _run(r, sources, r["status"] == "running" and alive(r), items)
        for r, sources in _rows(db, ledger, limit, offset)
    ]


def running(
    db: DB, ledger: runs.Ledger, alive: Alive | None, where: str = "", args: Any = ()
) -> bool:
    """Whether a run is going now: the sweep lock's answer, or the app's for any row marked
    running (only rows meeting ``where``, its values bound from ``args``)."""
    if alive is None:
        return runs.busy(db)
    also = f" AND ({where})" if where else ""
    going = f"SELECT * FROM {ledger.runs} WHERE status = 'running'{also}"  # nosec B608
    return any(alive(r) for r in db.all(going, *args))


def runs_page(  # pylint: disable=too-many-arguments
    db: DB,
    ledger: runs.Ledger,
    page: int,
    *,
    items: tuple[str, str] = runs.ITEMS,
    alive: Alive | None = None,
) -> dict[str, Any]:
    """One page of a ledger as ``/api/v1/runs`` answers it. For an app with a second ledger:
    serve it from its own route, ``api.runs_page(db, runs.Ledger("draft_"), api.page_number(r),
    alive=lambda _row: runs.busy(db, "draft"))``. ``alive`` says whether a row marked running
    is still going; without it, the sweep lock's answer."""
    total = db.all(f"SELECT COUNT(*) n FROM {ledger.runs}")[0]["n"]  # nosec B608
    found = _runs(db, ledger, _alive(db, alive), items, PER_PAGE, (page - 1) * PER_PAGE)
    return paged(found, page, total, PER_PAGE)


def _state(run: dict[str, Any]) -> str:
    """A run's state word; a partial run also says its error, or how much of it failed."""
    if run["status"] != "partial":
        return str(run["state_label"])
    if run["error"]:
        return f"{run['state_label']}. {runs.sentence(run['error'])}"
    sources = run["sources"]
    failed = sum(1 for s in sources if s["error"] is not None or s["count"] is None)
    cut = sum(1 for s in sources if s["partial"])
    noun = "source" if len(sources) == 1 else "sources"
    said = [f"{failed} of {len(sources)} {noun} failed"] if failed else []
    said += [f"{cut} cut short"] if cut else []
    return f"{run['state_label']}: {', '.join(said)}" if said else str(run["state_label"])


def _lines(
    last: dict[str, Any] | None,
    success_at: str | None,
    next_at: str | None,
    version: str,
    ledger: bool,
    scheduled: bool,
    noun: str = "run",
) -> list[dict[str, Any]]:
    def line(label: str, value: str | None, at: str | None, tone: str = "plain") -> dict:
        return {"label": label, "value": value, "at": at, "tone": tone}

    out = []
    if ledger:
        if last:
            at = last["finished_at"] or last["started_at"]
            out.append(line(f"Last {noun}", _state(last), at, last["tone"]))
        else:
            out.append(line(f"Last {noun}", "None yet", None))
        # "delivered", not "success": a partial run delivers too, and reads as both otherwise
        out.append(line("Last delivered", None if success_at else "None yet", success_at))
    if scheduled:
        out.append(line(f"Next {noun}", None if next_at else "Not scheduled", next_at))
    return out + [line("Version", version, None)]


def _ours(request: Request) -> bool:
    """Whether the request is for the phone's routes, wherever the app itself is mounted."""
    return clients.under(request.scope, PREFIX)


async def _answer(handler: Any, request: Request, exc: Exception) -> Response:
    """Call a handler as the framework would: a plain function off the event loop."""
    if inspect.iscoroutinefunction(handler):
        return await handler(request, exc)  # type: ignore[no-any-return]
    got = await run_in_threadpool(handler, request, exc)
    return await got if inspect.isawaitable(got) else got  # type: ignore[no-any-return]


def _shaped(was: Any) -> Any:
    """``was`` outside the API; the error shape under it."""

    async def handler(request: Request, exc: HTTPException) -> Response:
        if not _ours(request):
            return await _answer(was, request, exc)
        answer = problem(exc.status_code, runs.sentence(str(exc.detail)))
        answer.headers.update(exc.headers or {})
        return answer

    handler.fk_was = was  # type: ignore[attr-defined]  # read by pages.errors
    return handler


def _crashed(was: Any) -> Any:
    """An unhandled failure: the error shape under the API, with nothing of the failure in it.
    The framework still raises it afterwards, so it is logged as before."""

    async def handler(request: Request, exc: Exception) -> Response:
        if _ours(request):
            return problem(500, "Something went wrong on the server.")
        if was is not None:
            return await _answer(was, request, exc)
        return PlainTextResponse("Internal Server Error", status_code=500)

    return handler


DeviceAccount = Callable[[Request], str | None]


def devices(app, db: DB | Callable[[], DB], *, device_account: DeviceAccount | None = None) -> None:
    """``PUT /api/v1/devices/{token}`` with ``{"environment": "production"|"sandbox"}`` and
    ``DELETE /api/v1/devices/{token}``, both 204: where ``push.send`` delivers. ``api.errors``
    adds them when given ``db``. When set, ``device_account`` must return the verified subject
    for each registration. Later calls can supply the resolver without adding routes twice."""
    if device_account is not None:
        app.fk_device_account = device_account
    if getattr(app, "fk_devices", False):
        return
    app.fk_devices = True

    def token_of(token: str) -> str:
        if not _TOKEN.fullmatch(token):
            raise Problem(400, "A device token is 64 to 200 hexadecimal characters.")
        return token.lower()

    def base() -> DB:
        return db if isinstance(db, DB) else db()

    same = [Depends(guard.same_origin)]  # a phone sends no Origin; another site's page does

    @app.put("/api/v1/devices/{token}", status_code=204, dependencies=same)
    def _register(request: Request, token: str, body: Any = Body(None)) -> Response:
        token = token_of(token)
        where = body.get("environment") if isinstance(body, dict) else None
        if not isinstance(where, str) or where not in push.HOSTS:
            raise Problem(400, "Environment must be production or sandbox.")
        resolve = getattr(app, "fk_device_account", None)
        account = None
        if resolve is not None:
            try:
                account = resolve(request)
            except Exception:  # pylint: disable=broad-exception-caught
                raise Problem(503, "Could not verify the account.") from None
            if not isinstance(account, str) or not account.strip():
                raise Problem(403, "A verified account is required.")
        push.register(base(), token, where, account=account)
        return Response(status_code=204)

    @app.delete("/api/v1/devices/{token}", status_code=204, dependencies=same)
    def _forget(token: str) -> Response:
        push.forget(base(), token_of(token))
        return Response(status_code=204)


def reports(app, db: DB | Callable[[], DB], common: Common | None = None) -> None:
    """``POST /api/v1/diagnostics``, 204: the crashes and hangs the phone app reports
    (``diagnostics.parse`` has the shape). They are counted on ``/metrics``, and with ``common``
    one quiet alert tells the ones not seen before. ``api.errors`` adds it when given ``db``; a
    second call on one app does nothing."""
    if getattr(app, "fk_reports", False):
        return
    app.fk_reports = True

    @app.post("/api/v1/diagnostics", status_code=204, dependencies=[Depends(guard.same_origin)])
    def _reports(body: Any = Body(None)) -> Response:
        found = diagnostics.parse(body)
        if found is None:
            raise Problem(400, "The report could not be read.")
        live = db if isinstance(db, DB) else db()
        new = diagnostics.keep(live, found)
        if new and common is not None:
            title, text = diagnostics.alert(new)
            answer = notify.send(
                common.apprise_urls, title, text, priority=notify.QUIET, db=live, common=common
            )
            if answer.startswith("failed") and not getattr(answer, "took", False):
                raise Problem(503, "The report was kept but not passed on.")  # it sends it again
            diagnostics.told(live, new)
        return Response(status_code=204)


def notification(row: Any) -> dict[str, Any]:
    """A kept alert as the phone reads it; the Notifications page shows the same words."""
    label, tone = notify.STATES.get(row["status"], (row["status"].capitalize(), "plain"))
    return {
        "id": row["id"],
        "sent_at": iso(row["sent"]),
        "title": row["title"],
        "body": row["body"],
        "open": row["open"],
        "link": row["link"],
        "priority": row["priority"],
        "state_label": label,
        "tone": tone,
    }


def notifications(app, db: DB | Callable[[], DB]) -> None:
    """``GET /api/v1/notifications?page=``: the alerts ``notify.send`` kept, newest first, 50 a
    page; empty for an app that has sent none. ``api.errors`` adds it when given ``db``; a
    second call on one app does nothing. From here on a ``notify.send`` in this process that
    is given no ``db`` keeps its alert in this one."""
    if getattr(app, "fk_notifications", False):
        return
    app.fk_notifications = True
    notify.history_in(db)  # what the phone can read, every send keeps

    @app.get("/api/v1/notifications")
    def _notifications(request: Request) -> dict[str, Any]:
        page = page_number(request)
        live = db if isinstance(db, DB) else db()
        rows, total = notify.history(live, PER_PAGE, (page - 1) * PER_PAGE)
        return paged([notification(r) for r in rows], page, total, PER_PAGE)


def timings(app) -> None:
    """Mount just the phone timing route for apps with their own API error responses.

    ``traffic.watch`` invites a report on sampled requests. ``errors`` calls this too.
    """
    if not traces.enabled() or getattr(app, "fk_phone_traces", False):
        return
    app.fk_phone_traces = True

    @app.post("/api/v1/traces", status_code=204, dependencies=[Depends(guard.same_origin)])
    async def _timings(request: Request) -> Response:
        data = bytearray()
        try:
            async for chunk in request.stream():
                if len(data) + len(chunk) > 16384:
                    return problem(413, "The timing report is too large.")
                data.extend(chunk)
        except ClientDisconnect:
            return Response(status_code=204)
        if not traces.phone(bytes(data)):
            return problem(400, "The timing report could not be read.")
        return Response(status_code=204)


def errors(
    app,
    db: DB | Callable[[], DB] | None = None,
    common: Common | None = None,
    *,
    device_account: DeviceAccount | None = None,
) -> None:
    """Answer ``Problem`` and every framework error under ``/api/v1`` as ``{"error": ...}``.
    ``mount`` calls this; an app that writes its own status and runs calls it alone. Call it
    after the app's own error handlers are registered. It also starts ``clients.watch``, and
    with ``db`` adds the phone's device routes (``devices``), the alert history
    (``notifications``) and its crash reports (``reports``, which alerts when given ``common``)."""
    clients.watch(app, PREFIX)
    timings(app)

    if db is not None:
        devices(app, db, device_account=device_account)
        notifications(app, db)
        reports(app, db, common)

    @app.exception_handler(Problem)
    def _problem(_request: Request, exc: Problem) -> JSONResponse:
        return problem(exc.status, exc.error, **exc.extra)

    # A second conversion for storage can fail after an upload passed validation.
    async def _photo_error(_request: Request, exc: images.PhotoError) -> JSONResponse:
        if exc.temporary:
            return problem(503, "Could not convert the photo. Try again.")
        return problem(422, "That photo could not be read.")

    app.exception_handlers.setdefault(images.PhotoError, _photo_error)

    # The framework's own errors (an unknown path, a wrong method, a body that does not parse)
    # take the same shape under /api/v1, so a phone never meets {"detail": ...}. Anywhere else
    # the handler the app already had (or the framework's) still answers.
    # A handler for one status code, or for a narrower HTTPException, is found before a
    # general one, so every such handler the app has is wrapped. 500 is given any unhandled
    # exception, not an HTTPException, so it has its own wrapper below.
    app.exception_handlers.setdefault(HTTPException, http_exception_handler)
    for key, was in list(app.exception_handlers.items()):
        narrower = isinstance(key, type) and issubclass(key, HTTPException)
        if narrower or (isinstance(key, int) and key != 500):
            app.add_exception_handler(key, _shaped(was))
    crashed = [key for key in (500, Exception) if key in app.exception_handlers] or [Exception]
    for key in crashed:
        app.add_exception_handler(key, _crashed(app.exception_handlers.get(key)))
    was_invalid = app.exception_handlers.get(
        RequestValidationError, request_validation_exception_handler
    )

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> Response:
        if not _ours(request):
            return await _answer(was_invalid, request, exc)
        return problem(422, "The request could not be read.")

    _invalid.fk_was = was_invalid  # type: ignore[attr-defined]  # read by pages.errors


def status_body(  # pylint: disable=too-many-arguments,too-many-locals
    db: DB | Callable[[], DB],
    *,
    name: str,
    version: str,
    ledger: runs.Ledger | None | Literal[False] = None,
    next_run: Callable[[], dt.datetime | None] | None = None,
    delivered: str = runs.DELIVERED,
    items: tuple[str, str] = runs.ITEMS,
    alive: Alive | None = None,
    noun: str = "run",
    doing: str = "Running",
    plural: str = "",
) -> dict[str, Any]:
    """What ``GET /api/v1/status`` answers, for an app that serves the route itself, such as one
    whose older phone app still reads keys of its own beside these. The arguments are ``mount``'s,
    without ``app`` and ``common``.
    """
    book = None if ledger is False else ledger or runs.Ledger()
    next_at = iso(next_run()) if next_run else None
    if book is None:
        going, last, success_at = False, None, None
        title: tuple[str | None, str] = (None, "plain")
    else:
        live = db if isinstance(db, DB) else db()
        check = _alive(live, alive)
        going = check(None) if alive is None else running(live, book, alive)
        found = _runs(live, book, check, items, 1)
        last = found[0] if found else None
        success_at = iso(book.last_success(live, delivered))
        if going:
            title = (f"{doing} now", "plain")
        elif last:
            title = (f"Last {noun} {last['state_label'].lower()}", last["tone"])
        else:
            title = (f"No {plural or noun + 's'} yet", "plain")
    return {
        "name": name,
        "version": version,
        "api": VERSION,
        "running": going,
        "last_run": last,
        "last_success_at": success_at,
        "next_run_at": next_at,
        "title": title[0],
        "tone": title[1],
        "note": "A run is going now." if going else None,
        "lines": _lines(last, success_at, next_at, version, book is not None, bool(next_run), noun),
    }


def mount(  # pylint: disable=too-many-arguments,too-many-locals
    app,
    *,
    name: str,
    version: str,
    db: DB | Callable[[], DB],
    ledger: runs.Ledger | None | Literal[False] = None,
    next_run: Callable[[], dt.datetime | None] | None = None,
    delivered: str = runs.DELIVERED,
    items: tuple[str, str] = runs.ITEMS,
    alive: Alive | None = None,
    noun: str = "run",
    doing: str = "Running",
    plural: str = "",
    common: Common | None = None,
    device_account: DeviceAccount | None = None,
    sources: health.Watch | None = None,
) -> None:
    """Add ``GET /api/v1/status`` and ``GET /api/v1/runs`` to a FastAPI app, and the
    ``Problem`` answer. ``ledger`` is for an app that keeps the ledger under a prefix;
    ``ledger=False`` is an app with no runs at all (no scheduler): status has no run and the
    runs page is empty. ``delivered`` is the condition its last-success gauge uses, so the two
    agree. ``db`` may be a function returning the database, for an app that opens it after it
    is built. ``items`` is the app's noun for what a run reads, singular and plural, as in
    ``runs.coverage``. ``alive(row)`` says whether a row marked running is still going, for an
    app whose runs do not take the sweep lock; without it, the lock's answer. ``noun`` and
    ``doing`` word the status for a ledger of something other than runs, as for
    ``pages.runs_page`` ("Last read", "Reading now"; ``plural`` when an s is not enough). ``common`` lets a crash the
    phone reports be told (``reports``). ``sources``, the app's ``health.Watch``, adds whether
    each source works (``source_routes``), by days in ``common``'s timezone.

    Status also carries the words to show, so the phone never words anything itself:
    ``title`` and ``tone`` (a headline such as "Last run failed", null with no ledger),
    ``note`` (a sentence while a run is going, else null) and ``lines``: rows of ``label``,
    ``value``, ``at`` and ``tone``. Show ``value``, then ``at`` as a time relative to now when
    it is not null. A relative time is the one thing the phone words, because it changes
    while the screen is open; everything else is sent."""
    book = None if ledger is False else ledger or runs.Ledger()
    errors(app, db, common, device_account=device_account)

    def base() -> DB:
        return db if isinstance(db, DB) else db()

    @app.get("/api/v1/status")
    def _status() -> dict[str, Any]:
        return status_body(
            base,
            name=name,
            version=version,
            ledger=ledger,
            next_run=next_run,
            delivered=delivered,
            items=items,
            alive=alive,
            noun=noun,
            doing=doing,
            plural=plural,
        )

    @app.get("/api/v1/runs")
    def _list(request: Request) -> dict[str, Any]:
        page = page_number(request)
        if book is None:
            return paged([], page, 0, PER_PAGE)
        return runs_page(base(), book, page, items=items, alive=alive)

    if sources is not None:
        source_routes(app, db, sources, common.timezone if common else "UTC")


def source_item(one: health.Health) -> dict[str, Any]:
    """One source as the phone reads it, in the words the web page uses."""
    return {
        "key": one.key,
        "name": one.name,
        "state": one.state,
        "state_label": one.label,
        "tone": one.tone,
        "text": one.sentence or None,
        "last_read_at": iso(one.worked),
        "latest": one.last.size if one.last and one.last.ok else None,
        "normal": one.usual,
    }


def source_routes(app, db: DB | Callable[[], DB], watch: health.Watch, tz: str = "UTC") -> None:
    """``GET /api/v1/source-health``, every source with whether it works, the ones that need attention
    first, and ``GET /api/v1/source-health/{key}``, one of them with its days. ``mount`` adds them when
    given ``sources=``; a phone talking to an app without them gets a 404 and shows nothing."""

    def base() -> DB:
        return db if isinstance(db, DB) else db()

    @app.get("/api/v1/source-health")
    def _sources() -> dict[str, Any]:
        found, outages = health.survey(base(), watch, tz)
        title, tone = health.headline(found)
        return {
            "title": title,
            "tone": tone,
            "outages": [out.sentence for out in outages],
            "items": [source_item(one) for one in found],
        }

    @app.get("/api/v1/source-health/{key}")
    def _source(key: str) -> dict[str, Any]:
        found = health.find(base(), watch, tz, key)
        if found is None:
            raise Problem(404, "No run reads this source now.")
        one, days, need = found
        told = health.lines(watch, one, (day for day, _ in days), need)
        return {
            **source_item(one),
            "lines": [{**line, "at": iso(line["at"]), "tone": "plain"} for line in told],
            "days": [
                {
                    "day": day.day.isoformat(),
                    "value": day.size if day.ok else None,
                    "text": wrong or "Good",
                    "tone": "bad" if not day.ok else "warn" if wrong else "ok",
                }
                for day, wrong in days
            ],
        }


def deadline_reminders(
    app: Any, db: DB, *, windows: dict[int, reminders.Window], schedule: str
) -> None:
    """Mount a master switch and independent settings for the app's reminder times."""
    defaults = {w.id: w.default for w in windows.values()}

    @app.get("/api/v1/reminders")
    def read() -> dict:
        selected = reminders.selected(db, windows)
        return {
            "enabled": reminders.enabled(db),
            "schedule": schedule,
            "windows": [
                {"id": w.id, "label": w.label, "enabled": n in selected} for n, w in windows.items()
            ],
        }

    @app.put("/api/v1/reminders")
    def change(body: Any = Body(None)) -> dict:
        if not isinstance(body, dict) or not all(
            isinstance(body.get(k), bool) for k in ("enabled", "seen")
        ):
            raise Problem(422, "Send the current and chosen reminder settings.")
        window = body.get("window")
        if "window" in body and (not isinstance(window, str) or window not in defaults):
            raise Problem(422, "Choose a listed reminder time.")
        key = reminders.KEY if window is None else f"{reminders.KEY}:{window}"
        with db.tx() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
            default = True if window is None else defaults[window]
            current = row["value"] == "true" if row else default
            if current != body["enabled"]:
                check_seen(body["seen"], current)
                connection.execute(
                    "INSERT OR REPLACE INTO kv VALUES (?, ?)",
                    (key, "true" if body["enabled"] else "false"),
                )
        return read()
