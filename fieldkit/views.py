"""How each page with a view switch opens: the owner's choice, made on a Settings page.

The switch on a page (its ``view`` parameter) changes that visit only. The phone keeps its own
choices (fieldkit-ios ``ListViewsSection`` and ``BrowseLayoutsSection``)::

    PAGES = [("wants", "Wants", "cards"), ("ended", "Ended", "table")]  # key, name, first view
    views.mount(app, tpl, db=db, pages=PAGES)        # once: GET and POST /settings

    {% import "fieldkit_views.html" as views with context %}
    {% set cards = views.now("wants") == "cards" %}  {# how to draw it this time #}
    {{ views.keep("wants") }}                        {# inside the page's filter form #}
    {{ views.switch("/wants", "wants") }}

A page of pictures gives its own views as a fourth part, and ``homes`` lets the owner say which
page ``/`` opens::

    PICTURES = [("today", "Today", "viewer", views.BROWSE)]
    HOME = [("/today", "Today"), ("/new", "New")]    # the first until one is chosen
    views.mount(app, tpl, db=db, pages=PICTURES, homes=HOME)
    RedirectResponse(views.home(db, HOME))           # the app's own route for /
"""

from __future__ import annotations

from typing import Any, Iterable

KEY = "views"  # kv: {page: its view}, for the pages a choice has been made for
CHOICES = (("table", "Table"), ("cards", "Cards"))  # key: the name shown; the switch's own
# A page of pictures: the phone's four layouts (fieldkit-ios BrowseLayout), Swipe as Viewer.
BROWSE = (("viewer", "Viewer"), ("photos", "Photos"), ("cards", "Cards"), ("list", "List"))
HOME = "_home"  # in the same row: the path / opens, which no page's key can be

Page = tuple[Any, ...]  # (key, name, first) or (key, name, first, choices)


def _choices(page: Page) -> tuple[tuple[str, str], ...]:
    return tuple(page[3]) if len(page) > 3 else CHOICES


def _kept(db: Any) -> dict[str, str]:
    """The choices made, without whatever else an old row holds."""
    kept = db.get(KEY, {})
    kept = kept if isinstance(kept, dict) else {}
    return {k: v for k, v in kept.items() if isinstance(v, str)}


def opens(db: Any, pages: Iterable[Page]) -> dict[str, str]:
    """{page: the view it opens in}: the kept choice, else the page's own first view."""
    kept = _kept(db)
    return {p[0]: kept[p[0]] if kept.get(p[0]) in dict(_choices(p)) else p[2] for p in pages}


def home(db: Any, choices: Iterable[tuple[str, str]]) -> str:
    """The path ``/`` opens: the one kept, else the first of ``choices`` (``(path, name)``)."""
    listed = list(choices)
    kept = _kept(db).get(HOME)
    return kept if kept in dict(listed) else listed[0][0]


def mount(  # pylint: disable=too-many-arguments
    app: Any,
    templates: Any,
    *,
    db: Any,
    pages: Iterable[Page],
    homes: Iterable[tuple[str, str]] = (),
    path: str = "/settings",
    title: str = "Settings",
    template: str = "fieldkit_settings.html",
    context: Any = None,
) -> None:
    """Add ``GET {path}``, one choice for each of ``pages`` (``(key, name, first)``: its key,
    its name on the page and the view it opens in until one is chosen; a fourth part gives the
    page views of its own, such as ``BROWSE``), and ``POST {path}``, which keeps them in one
    ``kv`` row (refused cross-site). ``homes``, ``(path, name)`` pairs, adds the choice of the
    page ``/`` opens (never ``/`` itself), which the app reads with ``views.home``. ``context(request)`` is more for
    the page, as ``people.mount`` takes it. Gives the templates the
    ``fk_views`` global ``fieldkit_views.html`` reads. ``db`` is the database or a function
    returning it. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from urllib.parse import parse_qsl, urlsplit

    from fastapi import Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse

    from . import guard, people
    from .pages import href

    # each page's views are read once: an app may hand them over as an iterator
    listed = [(p[0], p[1], p[2], _choices(p)) for p in pages]
    lands = list(homes)
    known = {p[0]: dict(_choices(p)) for p in listed} | ({HOME: dict(lands)} if lands else {})
    if any(p[2] not in known[p[0]] for p in listed):
        raise ValueError("a page opens in one of its own views")
    if any(urlsplit(target).path in ("", "/") for target in dict(lands)):
        raise ValueError("/ opens one of its pages, not itself")
    for target in [path, *dict(lands)]:
        href(target)  # refuse a bad path now, not on the first press

    def now() -> dict[str, str]:
        return opens(db() if callable(db) else db, listed)

    def keep(sent: dict[str, str]) -> None:
        live = db() if callable(db) else db
        live.put(KEY, _kept(live) | sent)  # a page not sent stays unchosen

    templates.env.globals["fk_views"] = {
        "choices": CHOICES,
        "of": lambda page: list(known[page].items()),
        "opens": lambda page: now()[page],
    }

    def show(request):  # type: ignore[no-untyped-def]
        live = db() if callable(db) else db
        # pages stays (key, name, first), as an app's own Settings template reads it
        named = [p[:3] for p in listed]
        shown = {"title": title, "pages": named, "now": now(), "choices": CHOICES, "path": path}
        shown["of"] = {k: list(v.items()) for k, v in known.items()}
        shown["homes"] = lands and {"name": HOME, "now": home(live, lands)}
        shown["newsletter"] = people.state(request)
        shown["saved"] = request.query_params.get("saved") == "1"
        shown |= dict(context(request)) if context else {}
        return templates.TemplateResponse(request, template, shown)

    async def save(request):  # type: ignore[no-untyped-def]
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > 4096:
                raise HTTPException(413, "This form is too large.")
        form = dict(parse_qsl(body.decode("utf-8", "replace")))
        # a view that does not exist is not kept, and a page left out keeps its choice
        sent = {k: form[k] for k, views in known.items() if form.get(k) in views}
        await run_in_threadpool(keep, sent)  # the database, off the loop
        return RedirectResponse(href(path, saved=1), status_code=303)

    show.__annotations__ = {"request": Request}  # as in pages.runs_page
    save.__annotations__ = {"request": Request}
    app.add_api_route(path, show, methods=["GET"], response_class=HTMLResponse)
    app.add_api_route(path, save, methods=["POST"], dependencies=[Depends(guard.same_origin)])
