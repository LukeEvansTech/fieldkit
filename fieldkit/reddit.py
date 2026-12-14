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

from typing import Any
from urllib.parse import quote, urlsplit

PATH = "/open/reddit"
CLIENTS = {"standard": "Default", "narwhal": "Narwhal 2"}  # key: the name shown; the phone's
_SCHEMA = "CREATE TABLE IF NOT EXISTS fk_settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)"


def is_reddit(url: str) -> bool:
    """An https address on reddit.com, a name under it, or redd.it: the phone's rule."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and (
        host in ("reddit.com", "redd.it") or host.endswith(".reddit.com")
    )


def client_url(url: str, client: str) -> str:
    """The address that opens ``url`` in ``client``; unchanged for the default, for a client
    this does not know and for an address that is not Reddit's."""
    if client == "narwhal" and is_reddit(url):
        return "narwhal://open-url/" + quote(url, safe="-_.~!*'()")  # as encodeURIComponent
    return url


def client(db: Any) -> str:
    """The app's choice: a key of ``CLIENTS``, ``standard`` until one is chosen."""
    db.run(_SCHEMA)
    row = db.one("SELECT value FROM fk_settings WHERE name = 'reddit_client'")
    return row["value"] if row and row["value"] in CLIENTS else "standard"


def choose(db: Any, key: str) -> None:
    """Keep the app's choice. Raises ``ValueError`` for a key that is not in ``CLIENTS``."""
    if key not in CLIENTS:
        raise ValueError("not a Reddit client")
    db.run(_SCHEMA)
    db.run("INSERT OR REPLACE INTO fk_settings (name, value) VALUES ('reddit_client', ?)", key)


def link(db: Any, common: Any, url: str) -> str:
    """What a mail or a page writes for ``url``: the address itself with the default choice
    or when it is not Reddit's, otherwise the app's opening page for it."""
    if not is_reddit(url) or client(db) == "standard":
        return url
    return f"{common.link(PATH)}?u={quote(url, safe='')}"


def mount(app: Any, templates: Any, *, db: Any, template: str = "fieldkit_open.html") -> None:
    """Add ``GET /open/reddit``: with ``?u=`` it opens that Reddit address, and without it
    is the setting. ``POST`` keeps the choice (refused cross-site).

    An iPhone or iPad with a client chosen gets a page that opens the client at once, with
    the client and Reddit itself as buttons in case it does not; anything else is sent
    straight to Reddit. Only a Reddit address is ever opened, so this redirects nowhere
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
        if url and (chosen == "standard" or not ("iPhone" in agent or "iPad" in agent)):
            return RedirectResponse(url, status_code=302)
        shown = {
            "url": url,
            "open": client_url(url, chosen),
            "chosen": chosen,
            "clients": list(CLIENTS.items()),
            "path": PATH,
            "saved": request.query_params.get("saved") == "1",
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
