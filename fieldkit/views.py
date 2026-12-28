"""How each page with the Table / Cards switch opens: the owner's choice, made on a Settings page.

The switch on a page (its ``view`` parameter) changes that visit only. The phone keeps its own
choices (fieldkit-ios ``ListViewsSection``)::

    PAGES = [("wants", "Wants", "cards"), ("ended", "Ended", "table")]  # key, name, first view
    views.mount(app, tpl, db=db, pages=PAGES)        # once: GET and POST /settings

    {% import "fieldkit_views.html" as views with context %}
    {% set cards = views.now("wants") == "cards" %}  {# how to draw it this time #}
    {{ views.keep("wants") }}                        {# inside the page's filter form #}
    {{ views.switch("/wants", "wants") }}
"""

from __future__ import annotations

from typing import Any, Iterable

KEY = "views"  # kv: {page: "table" or "cards"}, for the pages a choice has been made for
CHOICES = (("table", "Table"), ("cards", "Cards"))  # key: the name shown; the switch's own
_KNOWN = dict(CHOICES)


def _kept(db: Any) -> dict[str, str]:
    """The choices made, without whatever else an old row holds."""
    kept = db.get(KEY, {})
    kept = kept if isinstance(kept, dict) else {}
    return {k: v for k, v in kept.items() if isinstance(v, str) and v in _KNOWN}


def opens(db: Any, pages: Iterable[tuple[str, str, str]]) -> dict[str, str]:
    """{page: the view it opens in}: the kept choice, else the page's own first view."""
    kept = _kept(db)
    return {k: kept.get(k, first) for k, _, first in pages}


def mount(  # pylint: disable=too-many-arguments
    app: Any,
    templates: Any,
    *,
    db: Any,
    pages: Iterable[tuple[str, str, str]],
    path: str = "/settings",
    title: str = "Settings",
    template: str = "fieldkit_settings.html",
) -> None:
    """Add ``GET {path}``, one choice for each of ``pages`` (``(key, name, first)``: its key,
    its name on the page and the view it opens in until one is chosen), and ``POST {path}``,
    which keeps them in one ``kv`` row (refused cross-site). Gives the templates the
    ``fk_views`` global ``fieldkit_views.html`` reads. ``db`` is the database or a function
    returning it. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from urllib.parse import parse_qsl

    from fastapi import Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse

    from . import guard, people
    from .pages import href

    listed = list(pages)
    if any(first not in _KNOWN for _, _, first in listed):
        raise ValueError("a page opens as a table or as cards")
    href(path)  # refuse a bad path now, not on the first press

    def now() -> dict[str, str]:
        return opens(db() if callable(db) else db, listed)

    def keep(sent: dict[str, str]) -> None:
        live = db() if callable(db) else db
        live.put(KEY, _kept(live) | sent)  # a page not sent stays unchosen

    templates.env.globals["fk_views"] = {"choices": CHOICES, "opens": lambda page: now()[page]}

    def show(request):  # type: ignore[no-untyped-def]
        shown = {"title": title, "pages": listed, "now": now(), "choices": CHOICES, "path": path}
        shown["newsletter"] = people.state(request)
        shown["saved"] = request.query_params.get("saved") == "1"
        return templates.TemplateResponse(request, template, shown)

    async def save(request):  # type: ignore[no-untyped-def]
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > 4096:
                raise HTTPException(413, "This form is too large.")
        form = dict(parse_qsl(body.decode("utf-8", "replace")))
        # a view that does not exist is not kept, and a page left out keeps its choice
        sent = {k: form[k] for k, _, _ in listed if form.get(k) in _KNOWN}
        await run_in_threadpool(keep, sent)  # the database, off the loop
        return RedirectResponse(href(path, saved=1), status_code=303)

    show.__annotations__ = {"request": Request}  # as in pages.runs_page
    save.__annotations__ = {"request": Request}
    app.add_api_route(path, show, methods=["GET"], response_class=HTMLResponse)
    app.add_api_route(path, save, methods=["POST"], dependencies=[Depends(guard.same_origin)])
