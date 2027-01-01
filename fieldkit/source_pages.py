"""The Sources pages: every source with whether it works, and one page for each.

``pages.runs_page(..., sources=WATCH)`` adds them, with a panel on the Runs page that leads here.
What they say comes from ``health``, and the phone is sent the same words."""

from __future__ import annotations

import logging
from typing import Any

from . import chart, health

log = logging.getLogger(__name__)


def panel(live: Any, watch: health.Watch | None, path: str, tz: str) -> dict[str, Any]:
    """What the Runs page's panel shows; nothing for an app with no watch."""
    if watch is None:
        return {"sources_path": "", "sources_line": []}
    return {"sources_path": f"{path}/sources", "sources_line": _line(live, watch, tz)}


def _line(live: Any, watch: health.Watch, tz: str) -> list[tuple[str, str]]:
    try:
        count = health.totals(health.survey(live, watch, tz)[0])
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Runs page: the sources could not be judged: %s", type(e).__name__)
        return [("warn", "Their state could not be read")]
    wrong = count["down"] + count["check"]
    said = [
        ("bad", count["down"], "not working"),
        ("warn", count["check"], "to look at"),
        ("" if wrong else "ok", count["ok"], "working"),
        ("", count["new"], "not read yet"),
    ]
    return [(tone, f"{n} {words}") for tone, n, words in said if n] or [("", "None read yet")]


def mount(  # pylint: disable=too-many-arguments
    app: Any,
    templates: Any,
    watch: health.Watch | None,
    *,
    db: Any,
    path: str = "/runs",
    back: str = "Runs",
    title: str = "Sources",
    tz: str = "UTC",
    more: Any = None,
) -> None:
    """Add ``GET {path}/sources``, every source with whether it works, and a page for each with
    its days and a chart (``health``). ``runs_page`` makes this call, which does nothing without a watch. They
    are under the Runs page so that a gateway that lets it through needs no change."""
    # pylint: disable=import-outside-toplevel
    from fastapi import HTTPException, Request
    from fastapi.responses import HTMLResponse

    if watch is None:
        return
    here = f"{path}/sources"

    def shared(request: Any) -> dict[str, Any]:
        own = dict(more(request)) if more else {}  # the Runs page's ``context``
        own.pop("run_codes", None)
        return {**own, "title": title, "back": back, "runs_path": path, "path": here}

    def every(request):  # type: ignore[no-untyped-def]
        live = db() if callable(db) else db
        found, outages = health.survey(live, watch, tz)
        page = {
            "sources": found,
            "outages": outages,
            "totals": health.totals(found),
            "states": health.STATES,
            "days": health.DAYS,
            "listed": any(h.last and h.last.listed is not None for h in found),
        }
        return templates.TemplateResponse(
            request, "fieldkit_sources.html", {**shared(request), **page}
        )

    def one(request, key: str):  # type: ignore[no-untyped-def]
        live = db() if callable(db) else db
        found = health.find(live, watch, tz, key)
        if found is None:
            raise HTTPException(404)
        source, days, need = found
        points = [(d.day, d.size) for d, _ in days if d.ok]
        listed = any(d.listed is not None for d, _ in days)
        if listed:  # the days before the list's length was kept say something else
            points = [(d.day, d.listed) for d, _ in days if d.listed is not None]
        page = {
            "source": source,
            "days": days,
            "lines": health.lines(watch, source, (d for d, _ in days), need),
            "listed": listed,
            "items": watch.items,
            "chart": chart.line([{"name": source.name, "draw": "both", "points": points}]),
        }
        return templates.TemplateResponse(
            request, "fieldkit_source.html", {**shared(request), **page}
        )

    every.__annotations__ = {"request": Request}
    one.__annotations__ = {"request": Request, "key": str}
    app.add_api_route(here, every, methods=["GET"], response_class=HTMLResponse)
    app.add_api_route(here + "/{key}", one, methods=["GET"], response_class=HTMLResponse)
