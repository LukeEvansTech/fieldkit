"""The verdict on an item: one set of values, words and colours for every app and surface.

A verdict is Good or Bad, with Maybe between them only where an app has three. The page's
rating buttons and what the phone is sent all read ``WORDS``, so
no app has words of its own (no "Want it", no "Not for me"). An action that is not a verdict
keeps its own word: Skip, Block, Keep.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import sqlite3
from typing import Any, Callable, Iterator, Sequence

from . import clients, design, pages

# value: (the word shown, its tone). The tone is a status colour: ok green, warn amber, bad red.
WORDS = design.VERDICT


def values(maybe: bool = False) -> list[str]:
    """The values in the order they are drawn: good, maybe (with ``maybe``), bad."""
    return [v for v in WORDS if maybe or v != "maybe"]


def choices(maybe: bool = False) -> list[dict[str, str]]:
    """For an app's JSON: ``[{"value": "good", "label": "Good", "tone": "ok"}, ...]``."""
    return [{"value": v, "label": WORDS[v][0], "tone": WORDS[v][1]} for v in values(maybe)]


def mail(  # pylint: disable=too-many-arguments
    db: Any, common: Any, path: str, maybe: bool = False, field: str = "rating", **fields: Any
) -> list[tuple[str, str, str]]:
    """Not for a new mail, which has no link that records anything, and to be removed after
    2027-01-15 with ``pages.mail_action``. One signed link per value, to the route given to
    ``pages.mail_action``. ``verdict.mail(db, c, "/mail/rate", role=7)`` signs ``role=7`` and
    ``rating=good`` (then ``bad``); ``field`` names the value's field."""
    return [
        (WORDS[v][0], pages.mail_link(db, common, path, **{**fields, field: v}), WORDS[v][1])
        for v in values(maybe)
    ]


class Stale(Exception):
    """The verdict changed since the caller read it; ``current`` is its version now."""

    def __init__(self, current: int):
        super().__init__("stale")
        self.current = current


# The stored verdict as its place in _KNOWN: a number, whatever the connection or the database
# makes of text.
_KNOWN = ("", *WORDS)
_WHICH = (
    "CASE coalesce({0}, '') WHEN '' THEN 0 "
    + " ".join(f"WHEN '{v}' THEN {n}" for n, v in enumerate(WORDS, 1))
    + " ELSE -1 END"
)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@contextlib.contextmanager
def _held(db: Any) -> Iterator[Any]:
    """The connection ``put`` writes on: the app's own, inside its transaction, or a new one."""
    if isinstance(db, sqlite3.Connection):
        if not db.in_transaction:
            raise ValueError("a connection given to put must be inside a transaction")
        # A savepoint: what fails here is undone even if the app catches it and commits.
        db.execute("SAVEPOINT fk_put")
        try:
            yield db
            db.execute("RELEASE fk_put")
        except BaseException:
            if db.in_transaction:  # a conflict clause may already have ended it
                # A rollback that fails is raised: the app must not commit what is left.
                db.execute("ROLLBACK TO fk_put")
                db.execute("RELEASE fk_put")
            raise
        return
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        yield c


def put(  # pylint: disable=too-many-arguments,too-many-locals
    db: Any,
    table: str,
    key: Any,
    rating: str,
    seen: int | None = None,
    *,
    maybe: bool = False,
    value: str = "vote",
    version: str = "vote_rev",
    when: str = "voted",
    id: str = "id",  # pylint: disable=redefined-builtin
    where: str = "",
    at: str | None = None,
    also: Callable[[Any, str, str], object] | None = None,
) -> tuple[str, int] | None:
    """Set the verdict on one row of the app's own table ("" for none), the one way the page,
    the mail's link and the phone write it: ``(what it replaced, the version it left)``, or
    None for no such row.

    Setting what is already there changes nothing, the version included, so a link pressed
    twice is harmless. With ``seen``, the version the caller read, ``Stale`` is raised when it
    is no longer the version: checked and written in one transaction, so an Undo or an old
    page cannot take back a verdict made since. The table needs three columns, named by
    ``value`` (text, NULL for none), ``version`` (a whole number; start a new row's from the
    clock, so a reused id cannot take an old write) and ``when`` (set to now on a change).
    ``where`` narrows which rows can be rated (``"rejected = 0"``). The names and ``where``
    are written in the app's code, never taken from a request.

    ``also(connection, was, rating)`` runs inside the same transaction, after the verdict is
    written: the place for what must change with it (reasons beside a Bad, a score summed
    from the votes). When it returns ``True`` (that and nothing else) for a rating that did not change (a reason added
    to an item already Bad), the version and the time move as for a change. What it raises
    undoes the whole write, so it uses ``execute`` and ``executemany`` only: ``executescript``
    and its own ``commit`` end the transaction. ``at`` (UTC; kept in the database's own form, whichever form it arrives in) is the time to keep in place of now (an Undo putting back
    the verdict it replaced, with its time; a time the phone was told).

    ``db`` may instead be a ``sqlite3.Connection`` already inside the app's own transaction
    (checks the app makes before it writes): ``put`` then reads and writes on it and the app's
    commit or rollback covers it all."""
    if rating not in ("", *values(maybe)):
        raise ValueError("not a verdict")
    for name in (table, value, version, when, id):
        if not _NAME.fullmatch(name):
            raise ValueError("not a column or table name")
    only = f" AND ({where})" if where else ""
    if at is not None:  # an unreadable time is refused, never quietly replaced by now
        read = dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
        if read.tzinfo:
            read = read.astimezone(dt.timezone.utc)
        at = read.strftime("%Y-%m-%d %H:%M:%S")
    with _held(db) as c:
        read = c.cursor()
        read.row_factory = None  # a plain tuple, whatever the app's connection makes of rows
        row = read.execute(
            f"SELECT {_WHICH.format(value)} AS v, {value} AS raw, {version} AS n FROM {table} WHERE {id} = ?{only}",  # nosec B608
            (key,),
        ).fetchone()
        if not row:
            return None
        rev = int(row[2] or 0)
        was = _KNOWN[int(row[0])] if int(row[0]) >= 0 else str(row[1])  # an old word stays
        if seen is not None and seen != rev:
            raise Stale(rev)
        sql = (
            f"UPDATE {table} SET {value} = ?, {version} = ?,"  # nosec B608
            f" {when} = coalesce(?, datetime('now')) WHERE {id} = ?"
        )
        if was != rating:
            rev += 1
            c.execute(sql, (rating or None, rev, at, key))
        # After the write, so a score it sums again reads the new verdict.
        if also is not None and also(c, was, rating) is True and was == rating:
            rev += 1
            c.execute(sql, (rating or None, rev, at, key))
        return was, rev


def told(template: str, good: Sequence[str], bad: Sequence[str], none: str = "- none yet") -> str:
    """What a model is told of the owner's taste: ``template`` with ``{good}`` and ``{bad}``
    filled by the lines given (the newest rated items of each kind, as the app words them),
    or "" when there are none of either. Braces inside a line stay text."""
    if not good and not bad:
        return ""
    said = {"good": "\n".join(good) or none, "bad": "\n".join(bad) or none}
    return re.sub(r"\{(good|bad)\}", lambda m: said[m[1]], template)


def rate_link(db: Any, common: Any, path: str, keys: Sequence[Any]) -> str:
    """The address of the page rating a mail's items: the
    page ``rate_page`` mounts at ``path``, listing the items with these keys in this order,
    signed so the page rates only what the mail listed. "" for no keys: no link is drawn. A
    list past ``RATE_LIST`` characters in the address keeps the keys that fit, the first (roughly 120
    web addresses or 64-character hashes as keys, or 880 six-digit numbers). An empty key is left out.
    """
    from urllib.parse import quote  # pylint: disable=import-outside-toplevel

    said = ""
    for k in dict.fromkeys(str(k) for k in keys if str(k) != ""):  # as many as fit, once each
        more = (said + "," if said else "") + quote(str(k), safe="")
        if len(quote(more, safe="")) > RATE_LIST:  # as it goes in the address
            break
        said = more
    return pages.mail_link(db, common, path, k=said) if said else ""


def rate_app_link(db: Any, common: Any, path: str, keys: Sequence[Any]) -> str:
    """The mail's "Open in <App>" address (``open=`` on ``fieldkit_mail.html``'s ``frame``) when
    its items are to be rated: ``rate_link``'s, marked ``app=1``. A mail client
    drops a link that is not http(s), so the page hands an iPhone or iPad on to
    ``<app>://rate?k=&sig=`` (the app's key in ``identities.json``), whose Rate screen reads and
    presses through ``GET /api/v1/rate`` and ``POST /api/v1/rate/{item}``; anything else,
    an iPad that names itself a Mac included, gets the page, and so does every phone until
    the last one to call had the ``since=`` version given to ``mail.open_page``. "" for no keys."""
    web = rate_link(db, common, path, keys)
    return f"{web}&app=1" if web else ""


RATE_LIST = 8000  # characters of keys in one link: well inside a form and an address
_VERSION = re.compile(r"[0-9]{1,19}")
SAID = {
    "changed": "That rating was changed elsewhere; the page shows what is recorded now.",
    "gone": "That item is no longer here.",
}


def rate_page(  # pylint: disable=too-many-arguments,too-many-locals
    app: Any,
    templates: Any,
    *,
    db: Any,
    path: str,
    items: Callable[[list[str]], Any],
    rate: Callable[[str, str, int | None], tuple[str, int] | None],
    maybe: bool = False,
    title: str = "Rate these",
    template: str = "fieldkit_rate.html",
    context: Any = None,
    reasons: Sequence[Any] = (),
) -> None:
    """Add ``GET`` and ``POST {path}``: one page rating every item a mail listed, opened by the
    mail's "Open in <App>" button (``rate_app_link``, or ``rate_link`` with no phone app).

    ``items(keys)`` returns the items still there, in any order, as mappings: ``key``,
    ``name``, ``url``, ``photo`` and ``facts`` (each may be ""), ``rating`` ("" for none) and
    ``version``. An item may also carry ``links``, a list of more places to go, each ``{"label", "url"}``
    ("UK store"), drawn after its facts; one with no label, or an address the item's own ``url``
    could not have, is left out. ``rate(key, rating, seen)`` is the app's ``verdict.put`` for one item (its
    table, columns and ``also=``) and returns what that returns. Keys arrive as text.
    ``context(request)`` returns more for the template, as on the other shared pages (the
    version, the sign-out link).

    ``reasons`` (values or ``(value, text)`` pairs, as ``rating`` draws them) make every Bad
    carry one: the item's ``reasons`` are the ones chosen, a press sends ``rate`` the rating
    ``bad:<value>`` (plain ``bad`` is refused), and the app's ``rate`` decides what a press on
    a chosen reason does (through ``put``'s ``also``). Every press on such a form reloads the
    item, as its fold's label names the reasons. Reason values travel as text.

    A press sets the verdict; a press on the one already recorded takes it off. With script
    the press is posted in place and the page stays; without, the form posts and the page
    comes back to the same item. A press on a page older than the item's last change records
    nothing and shows what is recorded now. The POST is refused cross-site
    (``guard.same_origin``) and for a key the signed link does not list.

    The phone reads the same list at ``GET /api/v1/rate?k=&sig=`` (``title``, ``choices`` as
    ``choices`` gives them, ``reasons`` as ``{value, label}``, ``listed``, and ``items``, each
    with its ``item``, its place in the link, and its chosen ``reasons`` and, only when it has any, its ``links``, in one page, with the
    page fields every phone list has) and presses with ``POST /api/v1/rate/{item}`` and
    ``{"k", "sig", "rating", "seen"}``: 200 with ``rating``, ``reasons`` and ``version``, 409
    with ``current``, ``rating`` and ``reasons`` when changed elsewhere, 404 when gone, 400
    for a link the app did not sign. Versions are text. One per
    app. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    import hmac
    import json
    from urllib.parse import parse_qsl, unquote, urlencode

    from fastapi import Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

    from . import api, guard

    two = (list, tuple, sqlite3.Row)  # a (value, text) pair or row; anything else is a bare value
    pairs = [(str(c[0]), str(c[1])) if isinstance(c, two) else (str(c), str(c)) for c in reasons]
    why = [v for v, _ in pairs]
    allowed = [v for v in values(maybe) if not (why and v == "bad")] + [f"bad:{v}" for v in why]

    def listed(given: Any) -> list[str]:
        if "k" not in given and "sig" not in given:
            return []  # the bare address: a page saying to open it from a mail
        k = given.get("k", "")
        live = db() if callable(db) else db
        sig = pages._mail_sig(live, path, {"k": k})  # pylint: disable=protected-access
        if not hmac.compare_digest(given.get("sig", "").encode(), sig.encode()):
            raise HTTPException(400, "This link is not one the app sent.")
        return [unquote(part) for part in k.split(",") if part]

    def found(keys: list[str]) -> list[Any]:
        there = {str(item["key"]): dict(item) for item in items(list(keys))} if keys else {}
        for item in there.values():
            more = item.get("links")  # a text column of that name is the app's own, not this
            given = [dict(x) for x in more] if isinstance(more, (list, tuple)) else []
            named = [(str(x.get("label") or "").strip(), link(x.get("url"))) for x in given]
            item["links"] = [{"label": label, "url": url} for label, url in named if label and url]
        for item in there.values() if why else ():  # only a Bad's own reasons count
            bad = (item.get("rating") or "") == "bad"
            item["reasons"] = [str(r) for r in item.get("reasons") or []] if bad else []
        return [there[k] for k in dict.fromkeys(keys) if k in there]

    def link(url: Any) -> str:
        try:  # an address the app's pages would draw (http(s) or its own), else no link
            return pages.href(str(url)) if url else ""
        except ValueError:
            return ""

    def opened(request):  # type: ignore[no-untyped-def]
        given = request.query_params
        keys = listed(given)
        agent = request.headers.get("user-agent", "")
        phone = given.get("app") == "1" and ("iPhone" in agent or "iPad" in agent)
        if keys and phone and clients.can_open(app):
            # shortcut: an iPad that calls itself a Mac gets the page, as reddit.mount's does.
            scheme = templates.env.globals["fk"]["app"]
            signed = urlencode({"k": given["k"], "sig": given["sig"]})
            return RedirectResponse(f"{scheme}://rate?{signed}", status_code=302)
        shown = [  # (its anchor, it, its link, its picture)
            (keys.index(str(item["key"])), item, link(item.get("url")), link(item.get("photo")))
            for item in found(keys)
        ]
        page = {"title": title, "items": shown, "path": path, "maybe": maybe}
        page |= {"k": given.get("k", ""), "sig": given.get("sig", ""), "listed": len(set(keys))}
        page |= {"said": SAID.get(given.get("said", ""), ""), "at": given.get("at", "")}
        page |= dict(context(request)) if context else {}
        page["rate_reasons"] = pairs  # what the POST accepts, whatever the context holds
        if given.get("said") == "gone":  # its item is not drawn: the line goes at the top
            page["notices"] = [*(page.get("notices") or []), ("warn", SAID["gone"])]
        return templates.TemplateResponse(request, template, page)

    gone: tuple[str, str, int, list] = ("gone", "", 0, [])

    def record(key: str, rating: str, seen: int) -> tuple[str, str, int, list]:
        """(what happened, the verdict now, its version, its reasons): "" for recorded. A
        press on the verdict recorded at the version the page saw takes it off, in one write."""
        now = found([key])
        if not now:
            return gone
        if int(now[0]["version"]) == seen and (now[0]["rating"] or "") == rating:
            rating = ""
        said = ""
        try:
            got = rate(key, rating, seen)
        except Stale:
            said = "changed"
        else:
            if got is None:
                return gone
            if not why:
                return ("", rating, got[1], [])
        now = found([key])  # what the app's rule made of it
        if not now:
            return gone
        chosen = now[0]["reasons"] if why else []
        return (said, now[0]["rating"] or "", int(now[0]["version"]), chosen)

    def phone_listed(given: Any) -> list[str]:
        """The phone always comes from a link: both fields, as the ASCII the app signed."""
        k, sig = given.get("k"), given.get("sig")
        if not all(isinstance(v, str) and v.isascii() for v in (k, sig)):
            raise HTTPException(400, "This link is not one the app sent.")
        return listed({"k": k, "sig": sig})

    def phone_items(request):  # type: ignore[no-untyped-def]
        try:
            keys, page = phone_listed(request.query_params), api.page_number(request)
        except HTTPException as e:
            return api.problem(e.status_code, str(e.detail))
        except api.Problem as e:
            return api.problem(e.status, e.error)
        shown = [
            {
                "item": keys.index(str(t["key"])),
                "key": str(t["key"]),
                "name": str(t.get("name") or ""),
                "url": link(t.get("url")),
                "photo": link(t.get("photo")),
                "facts": str(t.get("facts") or ""),
                "rating": t.get("rating") or "",
                "reasons": t["reasons"] if why else [],
                "version": str(t["version"]),
            }
            | ({"links": t["links"]} if t["links"] else {})
            for t in found(keys)
        ]
        # One page holds the whole list: the signed link already bounds it (RATE_LIST).
        listing = api.paged(shown if page == 1 else [], page, len(shown), max(1, len(shown)))
        offered = [{"value": v, "label": label} for v, label in pairs]
        said = {"title": title, "choices": choices(maybe), "reasons": offered}
        return said | {"listed": len(set(keys))} | listing

    async def read(request: Any) -> bytes:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > pages.MAIL_FORM:
                raise HTTPException(413, "This form is too large.")
        return body

    async def phone_press(request, item: int):  # type: ignore[no-untyped-def]
        try:
            given = json.loads(await read(request))
            keys = await run_in_threadpool(phone_listed, given if isinstance(given, dict) else {})
        except HTTPException as e:
            return api.problem(e.status_code, str(e.detail))
        except (ValueError, RecursionError):  # not JSON, or nested past what Python reads
            return api.problem(400, "The body is not JSON.")
        rating, seen = given.get("rating"), str(given.get("seen", ""))
        if not 0 <= item < len(keys) or rating not in allowed or not _VERSION.fullmatch(seen):
            return api.problem(400, "Not an item of that mail, a verdict and its version.")
        said, now, version, chosen = await run_in_threadpool(record, keys[item], rating, int(seen))
        if said == "gone":
            return api.problem(404, SAID["gone"])
        if said == "changed":
            return api.problem(
                409, SAID["changed"], current=str(version), rating=now, reasons=chosen
            )
        return {"rating": now, "reasons": chosen, "version": str(version)}

    async def pressed(request):  # type: ignore[no-untyped-def]
        body = await read(request)
        given = dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
        keys = await run_in_threadpool(listed, given)
        # The item is its place in the signed list: a key's own text could change in the form.
        item, rating, seen = (given.get(n, "") for n in ("item", "rating", "seen"))
        at = int(item) if re.fullmatch("[0-9]{1,4}", item) else len(keys)
        if at >= len(keys) or rating not in allowed or not _VERSION.fullmatch(seen):
            raise HTTPException(400, "Not an item of that mail, a verdict and its version.")
        key = keys[at]
        said, now, version, _ = await run_in_threadpool(record, key, rating, int(seen))
        if "application/json" in request.headers.get("accept", ""):
            code = {"": 200, "changed": 409, "gone": 404}[said]
            # The version as text: a clock-made one is past what a script's number holds.
            answer = {"rating": now, "version": str(version), "said": SAID.get(said, "")}
            return JSONResponse(answer, status_code=code)
        back = pages.href(path, k=given["k"], sig=given["sig"], said=said, at=at if said else "")
        return RedirectResponse(f"{back}#rate-{at}", status_code=303)

    opened.__annotations__ = {"request": Request}  # as in pages.mail_action
    pressed.__annotations__ = {"request": Request}
    phone_press.__annotations__ = {"request": Request, "item": int}
    if getattr(app, "fk_rate", False):  # the phone's routes are fixed, and signed for one path
        raise ValueError("One rate_page per app.")
    app.fk_rate = True
    app.add_api_route(path, opened, methods=["GET"], response_class=HTMLResponse)
    same = [Depends(guard.same_origin)]
    app.add_api_route(path, pressed, methods=["POST"], dependencies=same)
    phone_items.__annotations__ = {"request": Request}
    app.add_api_route(f"{api.PREFIX}/rate", phone_items, methods=["GET"])
    app.add_api_route(
        f"{api.PREFIX}/rate/{{item}}", phone_press, methods=["POST"], dependencies=same
    )
