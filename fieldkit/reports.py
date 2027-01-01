"""Reports: figures about what an app has collected, as sections the shared Reports page
draws and the phone reads from ``GET /api/v1/reports``. An app writes only its queries.

    def build():
        agents = db.all("SELECT agent, COUNT(*) n FROM homes GROUP BY agent ORDER BY n DESC")
        acres = [r["acres"] for r in db.all("SELECT acres FROM homes")]
        return [
            reports.stats("Homes", [("Listed now", 128), ("Reduced", "12 of 128", "9%", "warn")]),
            reports.bars("Listings per agent", [(r["agent"], r["n"]) for r in agents]),
            reports.bars("Acres", reports.bands(acres, [1, 5, 25, 100], unit=" acres")),
            reports.trend("Asking price", {"Houses": houses, "Land": land}, money="£"),
            reports.table("Largest cuts", ["Home", "Was", "Now", "Cut"], cuts),
        ]

    reports.mount(app, tpl, build=build, context=lambda request: {**chrome, "nav": "reports"})

Each function returns a plain dict, the section as it is sent, so the page and the phone are
given the same thing. Every string in one is text: the page escapes it and the phone prints
it. Two-word keys are camelCase (``emptyText``, ``figuresLabel``), as the phone reads them.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import chart, pages

EMPTY = "Nothing to show yet."


def _section(kind: str, title: str, note: str, empty: str, **content: Any) -> dict[str, Any]:
    """What every section carries: ``empty`` is what both sides show when it has nothing."""
    out: dict[str, Any] = {"kind": kind, "title": str(title)}
    if note:
        out["note"] = str(note)
    return out | {"empty": str(empty or EMPTY)} | content


def _known(value: Any) -> bool:
    """Whether there is a number to draw: not None (a NULL from SQL), and not NaN or infinite."""
    return value is not None and math.isfinite(value)


def _toned(row: dict[str, Any], more: Sequence[Any]) -> dict[str, Any]:
    """The optional fourth field of an item or a row: one of the three status tones."""
    if len(more) > 1 and pages.tone(more[1]):
        row["tone"] = more[1]
    return row


def stats(
    title: str, items: Iterable[Sequence[Any]], *, note: str = "", empty: str = ""
) -> dict[str, Any]:
    """Figures as tiles. ``items`` are ``(label, value[, note[, tone]])``. ``value`` is sent
    as text: a number as ``chart.amount`` writes it ("1,234"), no number as "none". ``note`` is a
    word or a share under it, and ``tone`` (``ok``, ``warn``, ``bad``) its colour."""
    out = []
    for label, value, *more in items:
        if not isinstance(value, str):
            value = chart.amount(value) if _known(value) else "none"
        item = {"label": str(label), "value": str(value)}
        if more and more[0]:
            item["note"] = str(more[0])
        out.append(_toned(item, more))
    return _section("stats", title, note, empty, items=out)


def bars(
    title: str,
    rows: Iterable[Sequence[Any]],
    *,
    of: float | None = None,
    money: str = "",
    unit: str = "",
    note: str = "",
    empty: str = "",
) -> dict[str, Any]:
    """A bar for each row, in the order given: ranked for a count per thing, in band order for
    a distribution (``bands``). ``rows`` are ``(label, value[, text[, tone]])``; ``text`` is how
    the value is worded, ``chart.amount(value, money)`` then ``unit`` ("%", " acres") unless
    given. ``share``, the bar's length from 0 to 1, is the value against ``of`` (100 for a
    percentage) or, without it, against the largest value. A row with no number for a value
    (None, from a NULL in SQL) is left out."""
    rows = [tuple(r) for r in rows if _known(r[1])]
    whole = float(of) if of is not None else max((float(r[1]) for r in rows), default=0.0)
    out = []
    for label, value, *more in rows:
        share = min(1.0, max(0.0, float(value) / whole)) if whole > 0 else 0.0
        text = str(more[0] if more and more[0] else chart.amount(value, money) + unit)
        if not isinstance(value, (int, float)):
            value = float(value)  # a Decimal, which JSON would send as text
        row = {"label": str(label), "value": value, "text": text, "share": round(share, 4)}
        out.append(_toned(row, more))
    return _section("bars", title, note, empty, rows=out)


def bands(
    values: Iterable[float | None], edges: Iterable[float], *, money: str = "", unit: str = ""
) -> list[tuple[str, int]]:
    """How many of ``values`` fall in each band the ``edges`` cut, as ``(label, count)`` rows
    for ``bars``, in band order. ``[10, 25, 100]`` gives "Under 10", "10 to 25", "25 to 100"
    and "100 or more": a value on an edge is in the band that starts there, and a None is left
    out. ``money`` and ``unit`` word the edges ("Under £100", "10 to 25 acres")."""
    cuts = sorted(edges)
    if not cuts:
        raise ValueError("bands needs at least one edge")
    counts = [0] * (len(cuts) + 1)
    for value in values:
        if value is not None and math.isfinite(value):  # as _known, spelt out for the type checker
            counts[bisect.bisect_right(cuts, value)] += 1

    def said(edge: float) -> str:
        return str(chart.amount(edge, money) + unit)

    labels = [f"Under {said(cuts[0])}"]
    labels += [f"{chart.amount(lo, money)} to {said(hi)}" for lo, hi in zip(cuts, cuts[1:])]
    return list(zip(labels + [f"{said(cuts[-1])} or more"], counts))


def _at(day: float) -> str:
    """A chart's day as the phone reads it: a date, or an instant in UTC when it has a time."""
    whole, part = divmod(day, 1)
    date = dt.date.fromordinal(int(whole))
    if not part:
        return date.isoformat()
    seconds = min(86399, round(part * 86400))  # never into the next day: its words name this one
    at = dt.datetime.combine(date, dt.time()) + dt.timedelta(seconds=seconds)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def panel(
    title: str,
    points: Iterable[Sequence[Any]],
    *,
    money: str = "",
    sentence: str = "",
    empty: str = "",
    line: tuple[str, Iterable[Sequence[Any]]] | None = None,
    refs: Sequence[tuple[float, str]] = (),
) -> dict[str, Any]:
    """One chart as the phone's ``TrendPanel`` decodes it and ``drawn`` plots it. ``points``
    are ``(when, value[, label])`` as ``chart.line`` takes them, sent oldest first, each with
    the words a chart's dot shows ("14 Oct 2026 · $12.50 · label"). ``line`` is ``(label,
    points)`` for a line beside them (a rolling median) and ``refs`` are ``(value, label)``
    level lines. The axis marks are ``chart.value_ticks`` over every value, worded by
    ``chart.amount``. ``sentence`` is the finding, and ``empty`` what is shown with no point.
    The tone is always plain: whether a rise is good is for the app to say, and none does."""
    out: dict[str, Any] = {"title": str(title), "sentence": str(sentence), "tone": "plain"}
    out |= {"emptyText": str(empty or EMPTY), "points": [], "ticks": [], "refs": []}
    # pylint: disable=protected-access
    pts = chart._points(points)
    if not pts:
        return out
    over = chart._points(line[1]) if line else []
    refs = [(float(v), label) for v, label in refs if _known(v)]
    out["points"] = [
        {
            "at": _at(day),
            "value": value,
            "label": " · ".join(
                [chart._long(day), chart.amount(value, money)] + ([label] if label else [])
            ),
        }
        for day, value, label, _ in pts
    ]
    if line:
        out["line"] = {
            "label": str(line[0]),
            "points": [{"at": _at(day), "value": value} for day, value, *_ in over],
        }
    values = [p[1] for p in pts + over] + [v for v, _ in refs]
    marks = chart.value_ticks(min(values), max(values))  # as chart.line places its axis
    step = marks[1] - marks[0]
    out["ticks"] = [{"value": v, "label": chart.amount(v, money, step)} for v in marks]
    out["refs"] = [
        {"label": str(label), "value": v, "valueLabel": chart.amount(v, money)} for v, label in refs
    ]
    return out


def trend(
    title: str,
    series: Mapping[str, Iterable[Sequence[Any]]] | Iterable[Sequence[Any]],
    *,
    money: str = "",
    days: int = 30,
    note: str = "",
    empty: str = "",
    now: Any = None,
    what: str = "Median",
    noun: str = "reading",
    plural: str = "",
    figures: str = "Show the figures",
) -> dict[str, Any]:
    """Values over time, one chart for each series: small multiples, never two series in one
    chart. ``series`` maps a name to its points, ``(when, value[, label])``, or is one list of
    points for a single chart with no name of its own. Each chart's sentence is
    ``chart.trend``'s, the median of the last ``days`` days against the ``days`` before, in
    the words ``what``, ``noun`` and ``plural`` give it ("Median asking price", "listing");
    ``now`` is as there. ``figures`` names the fold under each chart that lists its points in
    words, sent as ``figuresLabel`` so the page and the phone call it the same; ``""`` leaves
    the key out, and the fold with it on both."""
    named = series.items() if isinstance(series, Mapping) else [("", series)]
    panels = []
    for name, points in named:
        points = list(points)
        one = panel(name, points, money=money, empty=empty)
        if one["points"]:
            one["sentence"] = chart.trend(
                points, days=days, now=now, money=money, what=what, noun=noun, plural=plural
            )["text"]
        panels.append(one)
    more = {"figuresLabel": str(figures)} if figures else {}
    return _section("trend", title, note, empty, panels=panels, **more)


def table(
    title: str,
    head: Iterable[Any],
    rows: Iterable[Iterable[Any]],
    *,
    note: str = "",
    empty: str = "",
) -> dict[str, Any]:
    """Rows of text under ``head``. Every cell is sent as a string (None as ""), and the first
    column names the row."""
    cells = [["" if c is None else str(c) for c in row] for row in rows]
    return _section("table", title, note, empty, head=[str(h) for h in head], rows=cells)


def drawn(one: Mapping[str, Any]) -> dict[str, Any]:
    """``chart.line`` geometry for one panel, worked out as the page is drawn from what the
    phone is sent, so the JSON carries none. The words stay the panel's own: its axis marks,
    and each point's label on its dot. The ``report`` macro lists those labels in a fold under
    the chart, as the phone does, so no series is put in ``chart.line``'s own figures."""

    def placed(points: Iterable[Mapping[str, Any]]) -> list[tuple[str, float]]:
        return [(p["at"], p["value"]) for p in points]

    series: list[dict[str, Any]] = []
    if over := one.get("line"):
        series.append({"name": over["label"], "points": placed(over["points"]), "draw": "line"})
    series.append({"name": one["title"], "points": placed(one["points"])})
    c = chart.line(
        [s | {"table": False} for s in series], refs=[(r["value"], r["label"]) for r in one["refs"]]
    )
    if not c["points"]:
        return c
    if len(c["y"]) == len(one["ticks"]):
        for mark, tick in zip(c["y"], one["ticks"]):
            mark["label"] = tick["label"]
    for dot, point in zip(c["series"][-1]["dots"], one["points"]):  # both oldest first
        dot["title"] = point.get("label") or dot["title"]
    return c


def mount(
    app: Any,
    templates: Any,
    *,
    build: Callable[[], Iterable[Mapping[str, Any]]],
    path: str = "/reports",
    title: str = "Reports",
    template: str = "fieldkit_reports.html",
    context: Any = None,
    page: bool = True,
) -> None:
    """Add the shared Reports page, ``GET {path}``, and ``GET /api/v1/reports``, which the
    phone reads: ``{"generated": <now>, "sections": build()}``. ``build()`` takes no arguments
    and returns the sections in the order to show them; it is called for each request, and the
    app closes over its own database. ``context(request)`` returns more for the template, as
    for ``pages.notifications_page``. ``page=False`` adds the phone's route alone, for an app
    that draws the sections on a page of its own with the ``report`` macro. Either way the
    templates are given the ``fk_reports`` global that macro reads. Needs the ``web`` extra."""
    from fastapi import Request
    from fastapi.responses import HTMLResponse

    from . import api

    templates.env.globals["fk_reports"] = {"chart": drawn}

    # shortcut: a query that raises in build() fails the whole page or answer; give a section
    # its own failure state when one flaky query should not hide the rest.
    @app.get(f"{api.PREFIX}/reports")
    def _reports() -> dict[str, Any]:
        return {"generated": api.iso(dt.datetime.now(dt.timezone.utc)), "sections": list(build())}

    if not page:
        return

    def show(request):  # type: ignore[no-untyped-def]
        shown = {"title": title, "sections": list(build())}
        shown |= dict(context(request)) if context else {}
        return templates.TemplateResponse(request, template, shown)

    show.__annotations__ = {"request": Request}  # as in pages.runs_page
    app.add_api_route(path, show, methods=["GET"], response_class=HTMLResponse)
