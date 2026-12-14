"""Which Reddit client a Reddit link opens in: one setting per app, kept on the server.

The phone has the same choice in its own settings (fieldkit-ios ``RedditClient``); this is the
one for links in a mail and on a page. The keys, names and the rule that makes a client's
address are the phone's, so the two agree::

    reddit.mount(app, tpl, db=db)                    # once: the opening page and the setting
    href = reddit.link(db, c, item.url)              # wherever a mail or a page writes a link

A mail client drops a link that is not http(s), so a mail never carries ``narwhal://``. The
link goes to the app (``/open/reddit?u=...``), and the app's page hands a phone to the client.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any
from urllib.parse import quote

PATH = "/open/reddit"
CLIENTS = {"standard": "Default", "narwhal": "Narwhal 2"}  # key: the name shown; the phone's
_REDDIT = re.compile(
    r"https://(?:(?:[a-z0-9-]+\.)*reddit\.com|redd\.it)(?:[/?#][!-\[\]-~]*)?",
    re.I | re.A,  # ASCII only: a dotless i is another name
)
_SCHEMA = "CREATE TABLE IF NOT EXISTS fk_settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)"


def is_reddit(url: str) -> bool:
    """An https address on reddit.com, a name under it, or redd.it: the phone's rule, and
    stricter. No user name, port, backslash, space or control character, so the address can
    only mean what it reads as in every browser."""
    return bool(_REDDIT.fullmatch(url))


def client_url(url: str, client: str) -> str:
    """The address that opens ``url`` in ``client``; unchanged for the default, for a client
    this does not know and for an address that is not Reddit's."""
    if client == "narwhal" and is_reddit(url):
        return "narwhal://open-url/" + quote(url, safe="-_.~!*'()")  # as encodeURIComponent
    return url


def client(db: Any) -> str:
    """The app's choice: a key of ``CLIENTS``, ``standard`` until one is chosen."""
    try:  # a read only: a page of links must write nothing
        row = db.one("SELECT value FROM fk_settings WHERE name = 'reddit_client'")
    except sqlite3.OperationalError:  # no choice has been kept yet
        return "standard"
    return row["value"] if row and row["value"] in CLIENTS else "standard"


def choose(db: Any, key: str) -> None:
    """Keep the app's choice. Raises ``ValueError`` for a key that is not in ``CLIENTS``."""
    if key not in CLIENTS:
        raise ValueError("not a Reddit client")
    db.run(_SCHEMA)
    db.run("INSERT OR REPLACE INTO fk_settings (name, value) VALUES ('reddit_client', ?)", key)


def link(db: Any, common: Any, url: str, chosen: str | None = None) -> str:
    """What a mail or a page writes for ``url``: the address itself with the default choice
    or when it is not Reddit's, otherwise the app's opening page for it. A page of many links
    reads the choice once, ``chosen = reddit.client(db)``, and passes it to each. With no
    ``common`` (a page of the app itself) the opening page is linked by its path."""
    if not is_reddit(url) or (chosen or client(db)) == "standard":
        return url
    return f"{common.link(PATH) if common else PATH}?u={quote(url, safe='')}"


def mount(
    app: Any, templates: Any, *, db: Any, version: str = "", template: str = "fieldkit_open.html"
) -> None:
    """Add ``GET /open/reddit``: with ``?u=`` it opens that Reddit address, and without it
    is the setting. ``POST`` keeps the choice (refused cross-site). ``version`` is the app's,
    for the page's footer and its style sheet's address, as ``pages.errors`` takes it.

    An iPhone or iPad with a client chosen gets a page that opens the client at once, with
    the client and Reddit itself as buttons in case it does not; anything else is sent
    straight to Reddit. An iPad says it is a Mac, so a Mac gets the page too and the shared
    script sends a screen with touch to the client and any other to Reddit. Only a Reddit address is ever opened, so this redirects nowhere
    else. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from urllib.parse import parse_qsl

    from fastapi import Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse

    from . import guard

    def live() -> Any:
        return db() if callable(db) else db

    def opened(request):  # type: ignore[no-untyped-def]
        url, chosen = request.query_params.get("u", ""), client(live())
        if url and not is_reddit(url):
            raise HTTPException(400, "Not a Reddit address.")
        agent = request.headers.get("user-agent", "")
        phone = "iPhone" in agent or "iPad" in agent
        # An iPad calls itself a Mac, so for a Mac the page's script decides (by touch).
        if url and (chosen == "standard" or not (phone or "Macintosh" in agent)):
            return RedirectResponse(url, status_code=302)
        shown = {
            "phone": phone,
            "url": url,
            "open": client_url(url, chosen),
            "chosen": chosen,
            "clients": list(CLIENTS.items()),
            "path": PATH,
            "saved": request.query_params.get("saved") == "1",
            "version": version,
        }
        return templates.TemplateResponse(request, template, shown)

    async def kept(request):  # type: ignore[no-untyped-def]
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > 4096:
                raise HTTPException(413, "This form is too large.")
        key = dict(parse_qsl(body.decode("utf-8", "replace"))).get("client", "")
        if key not in CLIENTS:
            raise HTTPException(400, "Not a Reddit client.")
        await run_in_threadpool(choose, live(), key)
        return RedirectResponse(f"{PATH}?saved=1", status_code=303)

    opened.__annotations__ = {"request": Request}
    kept.__annotations__ = {"request": Request}
    app.add_api_route(PATH, opened, methods=["GET"], response_class=HTMLResponse)
    app.add_api_route(PATH, kept, methods=["POST"], dependencies=[Depends(guard.same_origin)])
