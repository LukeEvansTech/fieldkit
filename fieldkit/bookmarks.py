"""What the owner has saved: one flag per item, the button that sets it, and the list of it all.

    db = DB(path, SCHEMA + bookmarks.SCHEMA)
    bookmarks.page(app, tpl, db=db, items=articles)

The app owns its content; this owns the flag. A key is the app's own text for an item ("42").
Saving says which way ("saved", "not saved"), never "the other way", and the newest press wins,
so the same press sent twice changes nothing and one a phone kept while it had no signal cannot
undo a later one. ``retention`` deletes old content and leaves alone what is saved here.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any, Callable, NamedTuple, Sequence

from . import pages
from .db import DB

# An unsaved item keeps its row: the time of that press is what an older one is held against.
SCHEMA = """
CREATE TABLE IF NOT EXISTS fk_bookmarks (
    key TEXT PRIMARY KEY,
    saved INTEGER NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS fk_bookmarks_saved ON fk_bookmarks (saved, at);
"""
KEY = 500  # characters in a key taken from a request
AGREES = dt.timedelta(seconds=30)  # how long a request may take to arrive from a right clock
GONE = "That item is no longer here."


class State(NamedTuple):
    """How an item stands: saved or not, and when that was pressed (UTC, to the millisecond)."""

    saved: bool
    at: str


def _stamp(at: str | dt.datetime | None) -> str:
    """The time of a press as it is stored, so times compare as text: now for none, and now for
    one a fast clock puts in the future, which would otherwise win over every press until then."""
    now = dt.datetime.now(dt.timezone.utc)
    when = now if at is None else pages.moment(at)
    if when is None:
        raise ValueError("not a time")
    try:
        when = min(when.astimezone(dt.timezone.utc), now)
    except OverflowError:  # the first or last day there is, in another zone
        raise ValueError("not a time") from None
    return when.isoformat(sep=" ", timespec="milliseconds").removesuffix("+00:00")


def _pressed(at: Any, sent: Any) -> dt.datetime | None:
    """When a phone's press was made, by this server's clock: ``sent - at`` ago, both read off
    the phone's own. A clock that is wrong is wrong in both, so a press sent again lands on the
    same moment and cannot pass one made since. A clock that agrees with this one is believed as
    it is, or a slow request would count as time since the press. None for no time: now."""
    if at is None:
        return None
    made, left = pages.moment(at), pages.moment(sent) if sent is not None else None
    if made is None or (left is None and sent is not None):
        raise ValueError("not a time")
    if left is None:
        return made
    try:
        now = dt.datetime.now(dt.timezone.utc)
        if dt.timedelta() <= now - left <= AGREES:
            return made
        return now - max(left - made, dt.timedelta())
    except OverflowError:
        raise ValueError("not a time") from None


def _link(url: Any) -> str:
    """An address the app's pages would draw (http(s) or its own), else none."""
    try:
        return pages.href(str(url)) if url else ""
    except ValueError:
        return ""


def put(
    db: DB,
    key: Any,
    saved: bool,
    at: str | dt.datetime | None = None,
    also: Callable[[sqlite3.Connection, str, bool], object] | None = None,
) -> State:
    """Record that ``key`` is saved, or is not, and return how it stands afterwards.

    ``at`` is when the person pressed (now without it). A press older than the one on record
    changes nothing, and the answer says what is on record.

    ``also(connection, key, saved)`` runs in the same transaction when the flag changes: the
    place to copy content that can change or vanish. What it raises undoes the save. Use
    ``execute`` there, never ``executescript`` or ``commit``."""
    key, when = str(key), _stamp(at)
    if not key:
        raise ValueError("an item needs a key")
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT saved, at FROM fk_bookmarks WHERE key = ?", (key,)).fetchone()
        if row and when < row[1]:
            return State(bool(row[0]), row[1])
        c.execute(
            "INSERT INTO fk_bookmarks (key, saved, at) VALUES (?, ?, ?)"
            " ON CONFLICT (key) DO UPDATE SET saved = excluded.saved, at = excluded.at",
            (key, int(saved), when),
        )
        if also and bool(row and row[0]) != bool(saved):
            also(c, key, bool(saved))
    return State(bool(saved), when)


def saved(db: DB | sqlite3.Connection, keys: Sequence[Any]) -> dict[str, str]:
    """Which of these keys are saved, each with when. Give it the connection of the app's own
    transaction when a write depends on the answer (a saved copy is never fetched again)."""
    sql = (
        "SELECT key, at FROM fk_bookmarks"
        " WHERE saved = 1 AND key IN (SELECT value FROM json_each(?))"
    )
    wanted = json.dumps([str(k) for k in keys])
    rows = db.execute(sql, (wanted,)) if isinstance(db, sqlite3.Connection) else db.all(sql, wanted)
    return {r[0]: r[1] for r in rows}


def listed(db: DB, limit: int, offset: int = 0) -> tuple[list[tuple[str, str]], int]:
    """``([(key, when saved), ...], how many in all)``, the last saved first."""
    rows = db.all(
        "SELECT key, at FROM fk_bookmarks WHERE saved = 1 ORDER BY at DESC, key LIMIT ? OFFSET ?",
        limit,
        offset,
    )
    total = db.all("SELECT COUNT(*) FROM fk_bookmarks WHERE saved = 1")[0][0]
    return [(r[0], r[1]) for r in rows], total


def page(  # pylint: disable=too-many-arguments,too-many-locals
    app: Any,
    templates: Any,
    *,
    db: DB | Callable[[], DB],
    items: Callable[[list[str]], Any],
    also: Callable[[sqlite3.Connection, str, bool], object] | None = None,
    path: str = "/saved",
    title: str = "Saved",
    per_page: int = 50,
    template: str = "fieldkit_saved.html",
    context: Any = None,
) -> None:
    """Add the page listing everything saved and the routes that save, for the web and the phone.

    ``items(keys)`` returns the items still there, in any order, as mappings: ``key``, ``name``,
    ``url``, ``photo`` and ``facts`` (all but ``key`` and ``name`` may be left out). Saving a
    key it does not return is refused. An item saved and since gone stays in the list, named as
    gone, so it can be unsaved. ``also`` is ``put``'s. ``context(request)`` returns more for the
    template, as on the other shared pages.

    ``GET {path}`` is the page. ``POST {path}`` is where ``p.save`` posts: ``key``, ``saved``
    (1 or 0) and ``back``, the page of this app to return to.

    The phone reads ``GET /api/v1/saved?page=``, the usual page of a list, each item with those
    five fields and ``saved_at``. It writes ``PUT /api/v1/saved/{key}`` with ``{"saved": true,
    "at": "2026-01-02T07:00:00.000Z", "sent": "2026-01-02T09:30:00.000Z"}``: when it was pressed
    and when this try was sent, both by the phone's clock, so a clock that is wrong cannot win.
    Without them the press was made now.
    The answer is ``key``, ``saved`` and ``saved_at`` as they stand, always 200: a press that
    came too late is told what is on record. It carries no ``seen``, because the time decides.
    404 is an item the app does not have. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from urllib.parse import parse_qsl

    from fastapi import Body, Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse

    from . import api, guard

    def base() -> DB:
        return db if isinstance(db, DB) else db()

    def shown(rows: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
        there = {str(i["key"]): dict(i) for i in items([k for k, _ in rows])} if rows else {}
        return [
            {
                "key": key,
                "name": str(item["name"]),
                "url": _link(item.get("url")),
                "photo": _link(item.get("photo")),
                "facts": str(item.get("facts") or ""),
                "saved_at": at,
            }
            for key, at in rows
            for item in [there.get(key, {"name": GONE})]
        ]

    def write(key: str, flag: bool, at: dt.datetime | None = None) -> State | None:
        """None for an item the app does not have; one that is gone can still be unsaved."""
        if flag and not any(str(i["key"]) == key for i in items([key])):
            return None
        return put(base(), key, flag, at, also)

    def show(request):  # type: ignore[no-untyped-def]
        number, live = pages.page_number(request), base()
        pg = pages.pager(number, per_page, listed(live, 0)[1])
        undo = request.query_params.get("unsaved", "")[:KEY]
        if undo and (saved(live, [undo]) or not items([undo])):
            undo = ""
        view = {
            "title": title,
            "items": shown(listed(live, per_page, pg.offset)[0]),
            "pg": pg,
            "path": path,
            "undo": shown([(undo, "")])[0] if undo else None,
            **(dict(context(request)) if context else {}),
        }
        return templates.TemplateResponse(request, template, view)

    async def pressed(request):  # type: ignore[no-untyped-def]
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > pages.MAIL_FORM:
                raise HTTPException(413, "This form is too large.")
        given = dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
        key, flag, back = given.get("key", ""), given.get("saved"), given.get("back") or path
        if not 0 < len(key) <= KEY or flag not in ("0", "1") or not back.startswith("/"):
            raise HTTPException(400, "Not an item and whether it is saved.")
        try:
            back = pages.href(back)
        except ValueError:
            raise HTTPException(400, "Not a page of this app.") from None
        if await run_in_threadpool(write, key, flag == "1") is None:
            raise HTTPException(404, GONE)
        return RedirectResponse(back, status_code=303)

    def phone_list(request):  # type: ignore[no-untyped-def]
        try:
            number = api.page_number(request)
        except api.Problem as e:  # an app may use this page and not api.mount
            return api.problem(e.status, e.error)
        rows, total = listed(base(), api.PER_PAGE, (number - 1) * api.PER_PAGE)
        out = [i | {"saved_at": api.iso(pages.moment(i["saved_at"]))} for i in shown(rows)]
        return api.paged(out, number, total)

    def phone_write(key: str, body: Any = Body(None)) -> Any:
        given = body if isinstance(body, dict) else {}
        flag = given.get("saved")
        if not isinstance(flag, bool) or not 0 < len(key) <= KEY:
            return api.problem(400, "Saved must be true or false.")
        try:
            at = _pressed(given.get("at"), given.get("sent"))
            _stamp(at)
        except ValueError:
            return api.problem(400, "At and sent must be times.")
        state = write(key, flag, at)
        if state is None:
            return api.problem(404, GONE)
        return {"key": key, "saved": state.saved, "saved_at": api.iso(pages.moment(state.at))}

    for route in (show, pressed, phone_list):
        route.__annotations__ = {"request": Request}  # as in pages.notifications_page
    phone_write.__annotations__ = {"key": str, "body": Any}
    same = [Depends(guard.same_origin)]
    app.add_api_route(path, show, methods=["GET"], response_class=HTMLResponse)
    app.add_api_route(path, pressed, methods=["POST"], dependencies=same)
    app.add_api_route(f"{api.PREFIX}/saved", phone_list, methods=["GET"])
    app.add_api_route(
        f"{api.PREFIX}/saved/{{key:path}}", phone_write, methods=["PUT"], dependencies=same
    )
