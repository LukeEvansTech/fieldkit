"""Charts drawn on the server, with no script: data in, geometry and words out.

``line`` turns named series of ``(when, value[, label[, url]])`` points into what the
``chart`` page macro draws: positions in percent of the plot (the picture is an
SVG stretched to its box, so the axis labels are HTML and stay readable at any
width), "nice" value ticks, date ticks, and the figures as table rows.
``trend`` says in one sentence whether a measure went up or down, and
``rolling_median`` smooths a noisy series for the line beside its points."""

from __future__ import annotations

import datetime as dt
import math
import statistics
from typing import Any, Iterable, Mapping, Sequence

DRAWS = ("points", "line", "both")
MONTHS = (1, 2, 3, 6, 12)


def _day(when: Any) -> float:
    """A date, datetime or ISO string as days since 0001-01-01 (a datetime keeps its hour)."""
    if isinstance(when, str):
        when = dt.datetime.fromisoformat(when)
    if isinstance(when, dt.datetime):
        if when.tzinfo:
            when = when.astimezone(dt.timezone.utc).replace(tzinfo=None)
        midnight = dt.datetime.combine(when.date(), dt.time())
        # a day's last instants stay in that day: the sum has no room to tell them from the next
        return when.toordinal() + min((when - midnight).total_seconds() / 86400, 1 - 1e-9)
    if isinstance(when, dt.date):
        return float(when.toordinal())
    raise TypeError(f"not a date: {when!r}")


def _date(day: float) -> dt.date:
    return dt.date.fromordinal(int(math.floor(day)))


def _long(day: float) -> str:
    d = _date(day)
    return f"{d.day} {d:%b %Y}"


def amount(value: float, money: str = "", step: float = 1.0) -> str:
    """A value as a label: thousands grouped, pence only when the step or the value needs them.
    With no ``money`` it is a count or a measure, so it ends at its last digit that says
    something: "30.5" and "12", where a price reads "$30.50" and, on an axis of pence, "$12.00"."""
    places = 2 if step < 1 or not round(float(value), 2).is_integer() else 0
    sign = "-" if round(float(value), places) < 0 else ""  # no "-0" for what rounds to zero
    text = f"{abs(value):,.{places}f}"
    if places and not money:
        text = text.rstrip("0").rstrip(".")
    return f"{sign}{money}{text}"


def _link(url: Any) -> str:
    """A point's address, often someone else's text: "" for one a page would not draw."""
    if not url:
        return ""
    from . import pages  # pylint: disable=import-outside-toplevel

    try:
        return pages.href(url)
    except ValueError:
        return ""


def _points(raw: Iterable[Sequence[Any]]) -> list[tuple[float, float, str, str]]:
    out = []
    for p in raw:
        value = p[1]
        if value is None or not math.isfinite(float(value)):
            continue
        label = str(p[2] or "").strip() if len(p) > 2 else ""
        out.append((_day(p[0]), float(value), label, str(p[3] or "") if len(p) > 3 else ""))
    return sorted(out, key=lambda p: p[0])


def value_ticks(lo: float, hi: float, most: int = 5, whole: bool = False) -> list[float]:
    """At most ``most`` round ticks (steps of 1, 2, 2.5 or 5 times a power of ten) covering lo..hi.
    ``whole`` keeps every tick a whole number, for an axis of counts: no step under 1 and none
    of 2.5, and none below nought for values that are all nought."""
    ticks = _ticks(lo, hi, most, whole) if hi > lo else []
    if len(set(ticks)) < max(2, len(ticks)):
        # One value, all equal, or too close for ticks kept to ten places (or for a float) to
        # tell apart: give it room above and below, enough of it to survive the rounding.
        pad = abs(lo) * 0.1 if abs(lo) >= 1e-8 else 1.0
        ticks = _ticks(max(0.0, lo - pad) if whole and lo >= 0 else lo - pad, hi + pad, most, whole)
    return ticks


def _ticks(lo: float, hi: float, most: int, whole: bool = False) -> list[float]:
    raw = (hi - lo) / (most - 1)
    mag = 10 ** math.floor(math.log10(raw))
    if whole:
        mag = max(mag, 1.0)
    step = 10 * mag
    for m in (1, 2, 2.5, 5, 10):
        if whole and m * mag % 1:
            continue
        if math.ceil(hi / (m * mag) - 1e-9) - math.floor(lo / (m * mag) + 1e-9) <= most - 1:
            step = m * mag
            break
    first = math.floor(lo / step + 1e-9)
    last = math.ceil(hi / step - 1e-9)
    return [round((first + i) * step, 10) for i in range(last - first + 1)]


def date_ticks(lo: float, hi: float, most: int = 5) -> list[tuple[float, str]]:
    """At most ``most`` ticks on whole days or month starts within lo..hi, each with its label."""
    span = hi - lo
    for step in (1, 2, 7, 14):
        if span / step < most:
            start = math.ceil(lo)
            ticks = [start + i * step for i in range(int((hi - start) // step) + 1)]
            return [(t, f"{_date(t).day} {_date(t):%b}") for t in ticks]
    first, last = _date(lo), _date(hi)
    months = (last.year - first.year) * 12 + last.month - first.month
    step = next((m for m in MONTHS if months / m < most), 12 * math.ceil(months / 12 / most))
    out: list[tuple[float, str]] = []
    index = first.year * 12 + first.month - 1
    while True:
        index += 1
        if index % step:
            continue
        d = dt.date(index // 12, index % 12 + 1, 1)
        if d > last:
            break
        new_year = not out or d.month == 1
        out.append((float(d.toordinal()), f"{d:%b %Y}" if new_year else f"{d:%b}"))
    return out


def line(
    series: Sequence[Mapping[str, Any]],
    *,
    money: str = "",
    refs: Sequence[tuple[float, str]] = (),
    most: int = 5,
    marks: Sequence[tuple[float, str]] = (),
) -> dict[str, Any]:
    """Geometry for the ``chart`` macro.

    Each series is ``{"name", "points", "draw", "table"}``: points are
    ``(when, value)``, ``(when, value, label)`` or ``(when, value, label, url)`` in
    any order, ``when`` a date, datetime or ISO string; a ``url`` makes the dot and
    its row of the figures a link; one ``pages.href`` refuses, or in a series kept out
    of the table (a dot is for a pointer only), is left out;
    ``draw`` is ``points`` (default), ``line`` or ``both``; ``table`` (default true)
    puts its points in the figures table.
    ``money`` prefixes every value (``"$"``). ``refs`` are ``(value, label)``
    level lines, such as today's cheapest price. ``marks`` are ``(value, label)``
    for a value axis the caller has already placed and worded (``reports.drawn``,
    from the marks the phone is sent). They are the axis when there are two or
    more, rising, with every value and level between the first and the last;
    otherwise it is ``value_ticks``, worded by ``amount``. Positions are percent of
    the plot, y from the top. With no points at all ``points`` is 0 and nothing
    else is worth drawing."""
    drawn = [(s, _points(s.get("points") or ())) for s in series]
    every = [p for _, pts in drawn for p in pts]
    out: dict[str, Any] = {"points": len(every), "series": [], "x": [], "y": [], "refs": []}
    out["rows"], out["legend"] = [], len(drawn) > 1 or bool(refs)
    if not every:
        return out
    x0, x1 = min(p[0] for p in every), max(p[0] for p in every)
    if x1 - x0 < 1:  # one day: put it in the middle of three
        x0, x1 = x0 - 1, x1 + 1
    values = [p[1] for p in every] + [float(v) for v, _ in refs]
    lo, hi = min(values), max(values)
    ys, said = value_ticks(lo, hi, most), []
    at = [float(v) for v, _ in marks]
    span = at[-1] - at[0] if at else 0.0
    slack = 1e-9 + span * 1e-6  # a tick is rounded, so a value can pass the last one by a hair
    rising = all(a < b for a, b in zip(at, at[1:])) and 0 < span < math.inf
    if rising and at[0] - slack <= lo and hi <= at[-1] + slack:
        ys, said = at, [str(label) for _, label in marks]
    y0, y1 = ys[0], ys[-1]
    step = ys[1] - ys[0]

    def px(day: float) -> float:
        return round((day - x0) / (x1 - x0) * 100, 2)

    def py(value: float) -> float:
        return round(100 - (value - y0) / (y1 - y0) * 100, 2)

    ticks = date_ticks(x0, x1, most)
    # On a phone every other date label is left out (``minor``); the last keeps inside the plot.
    out["x"] = [
        {"at": px(t), "label": label, "minor": i % 2 == 1, "last": px(t) > 92}
        for i, (t, label) in enumerate(ticks)
    ]
    out["y"] = [
        {"at": py(v), "label": said[i] if said else amount(v, money, step)}
        for i, v in enumerate(ys)
    ]
    out["refs"] = [{"at": py(float(v)), "label": label} for v, label in refs]
    for slot, (s, pts) in enumerate(drawn):
        draw = s.get("draw") or "points"
        if draw not in DRAWS:
            raise ValueError(f"draw must be one of {DRAWS}, not {draw!r}")
        name = str(s.get("name") or "")
        dots = []
        for day, value, label, address in pts:
            url = _link(address)
            link = {"url": url} if url and s.get("table", True) else {}
            words = [_long(day), amount(value, money)] + ([label] if label else [])
            dots.append({"x": px(day), "y": py(value), "title": " · ".join(words)} | link)
            if s.get("table", True):
                out["rows"].append(
                    {
                        "day": day,
                        "date": _long(day),
                        "series": name,
                        "value": amount(value, money),
                        "label": label,
                    }
                    | link
                )
        path = "".join(f"{'L' if i else 'M'}{d['x']} {d['y']}" for i, d in enumerate(dots))
        out["series"].append(
            {
                "name": name,
                "slot": slot % 3,
                "draw": draw,
                "d": path if draw != "points" and len(dots) > 1 else "",
                "dots": dots if draw != "line" or len(dots) == 1 else [],
            }
        )
    out["rows"].sort(key=lambda r: r["day"], reverse=True)
    out["labels"] = any(r["label"] for r in out["rows"])
    out["named"] = len({r["series"] for r in out["rows"]}) > 1
    return out


def rolling_median(points: Iterable[Sequence[Any]], size: int = 5) -> list[tuple[dt.date, float]]:
    """Each point's value replaced by the median of it and the ``size - 1`` points before it."""
    pts = _points(points)
    return [
        (_date(day), statistics.median(v for _, v, *_ in pts[max(0, i - size + 1) : i + 1]))
        for i, (day, *_) in enumerate(pts)
    ]


def trend(
    points: Iterable[Sequence[Any]],
    *,
    days: int = 30,
    now: Any = None,
    money: str = "",
    least: int = 2,
    what: str = "Median sold price",
    noun: str = "sale",
    plural: str = "",
) -> dict[str, Any]:
    """The median of the last ``days`` days against the ``days`` before, as
    numbers and one finished sentence (``text``). ``change`` is the percent
    change, None when either window has fewer than ``least`` points, or when
    the earlier median is nothing or less: then the two are said side by side.
    ``now`` defaults to today; pass it so the answer does not hang on the clock."""
    # today counts in full, whatever time of it ``now`` is
    end = math.floor(_day(now if now is not None else dt.date.today())) + 1
    pts = _points(points)
    recent = [v for d, v, *_ in pts if end - days <= d < end]
    before = [v for d, v, *_ in pts if end - 2 * days <= d < end - days]
    plural = plural or noun + "s"

    def n(k: int) -> str:
        return f"{k} {noun if k == 1 else plural}"

    out: dict[str, Any] = {"recent": len(recent), "before": len(before), "change": None}
    out["median"] = statistics.median(recent) if recent else None
    out["was"] = statistics.median(before) if before else None
    span = f"the last {days} days"
    if len(recent) < least:
        out["text"] = (
            f"Too few {plural} in {span} to show a trend ({n(len(recent))})."
            if recent
            else f"No {plural} in {span}."
        )
        return out
    now_words = f"{what} over {span} is {amount(out['median'], money)}"
    if len(before) < least:
        out["text"] = (
            f"{now_words} ({n(len(recent))}); too few {plural} in the {days} days before "
            f"to compare ({len(before)})."
        )
        return out
    if out["was"] <= 0:  # no percent of nothing, and one of a loss points the wrong way
        out["text"] = (
            f"{now_words}, against {amount(out['was'], money)} over the {days} days before "
            f"({len(recent)} and {n(len(before))})."
        )
        return out
    change = (out["median"] - out["was"]) / out["was"] * 100
    out["change"] = round(change, 1)
    pct = round(abs(change))
    move = "level with" if pct == 0 else f"{'up' if change > 0 else 'down'} {pct}% on"
    out["text"] = (
        f"{now_words}, {move} the {days} days before " f"({len(recent)} and {n(len(before))})."
    )
    return out
