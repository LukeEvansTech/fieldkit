"""What an app's web pages share beside the style sheet: the base layout, the
page macros, one wording for times and the pager.

``register(env, "okimono", tabs)`` sets up an app's Jinja environment in one call:
it finds ``fieldkit_base.html`` (the layout every page extends) and
``fieldkit_page.html`` (the macros), and adds the ``ago``, ``until``,
``duration``, ``local`` and ``schedule_words`` filters and the ``fk`` global
the two templates read. ``errors(app, templates)`` installs the shared 404 page.
Use ``not_found_page`` directly in a custom handler.
DESIGN.md, "Page macros", is the specification.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from . import _came_from, _form_errors, design, runs

browser_form = _form_errors.browser_form
not_found = _form_errors.not_found
came_from = _came_from.came_from
MAX_FILTER = _came_from.MAX_FILTER

log = logging.getLogger(__name__)

TONES = ("ok", "warn", "bad")
NEVER = "never"
UNKNOWN = "unknown"
# A page of this app, or an absolute web address (a sign-out page on another
# host). Never `//host`, `/\host` or a scheme such as `javascript:`.
_URL = re.compile(r"/(?![/\\])[^\s]*|/|https?://[^\s/\\][^\s]*")


def moment(stamp: Any) -> dt.datetime | None:
    """A ledger time (``2026-12-04 10:00:00``), an ISO time or a datetime, in
    UTC when it says no zone; None for anything else."""
    if isinstance(stamp, str) and stamp.strip():
        try:
            stamp = dt.datetime.fromisoformat(stamp.strip())
        except ValueError:
            return None
    if not isinstance(stamp, dt.datetime):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=dt.timezone.utc)


def ago(stamp: Any, now: dt.datetime | None = None) -> str:
    """``just now``, ``12 min ago``, ``5 h ago`` (up to a day and a half),
    ``3 days ago``; ``never`` when there is no time to read."""
    at = moment(stamp)
    if at is None:
        return NEVER
    now = now or dt.datetime.now(dt.timezone.utc)
    minutes = int((now - at).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 36 * 60:
        return f"{minutes // 60} h ago"
    days = minutes // 1440
    return f"{days} day{'' if days == 1 else 's'} ago"


def until(stamp: Any, now: dt.datetime | None = None) -> str:
    """The future counterpart of ``ago``: ``now``, ``in 12 min``, ``in 5 h``
    (up to a day and a half), ``in 3 days``; ``never`` when there is no time
    to read. A time already past reads ``now``."""
    at = moment(stamp)
    if at is None:
        return NEVER
    now = now or dt.datetime.now(dt.timezone.utc)
    minutes = int((at - now).total_seconds() // 60)
    if minutes < 1:
        return "now"
    if minutes < 60:
        return f"in {minutes} min"
    if minutes < 36 * 60:
        return f"in {minutes // 60} h"
    days = minutes // 1440
    return f"in {days} day{'' if days == 1 else 's'}"


def local(stamp: Any, tz: str | dt.tzinfo = "UTC") -> str:
    """``Fri 4 Dec 2026, 14:05`` in the app's time zone; ``unknown`` when
    there is no time."""
    at = moment(stamp)
    if at is None:
        return UNKNOWN
    at = at.astimezone(ZoneInfo(tz) if isinstance(tz, str) else tz)
    return f"{at:%a} {at.day} {at:%b %Y, %H:%M}"


def _date(stamp: Any, tz: str | dt.tzinfo = "UTC") -> dt.date | None:
    """The day of a date, a time (in the app's zone) or an ISO string; None for anything else.
    A date with no time is that day in every zone."""
    if isinstance(stamp, dt.date) and not isinstance(stamp, dt.datetime):
        return stamp
    if isinstance(stamp, str):
        try:
            return dt.date.fromisoformat(stamp.strip())
        except ValueError:
            pass
    at = moment(stamp)
    if at is None:
        return None
    return at.astimezone(ZoneInfo(tz) if isinstance(tz, str) else tz).date()


def day(stamp: Any, tz: str | dt.tzinfo = "UTC", as_written: bool = False) -> str:
    """``Fri 4 Dec 2026``, the day in the app's time zone; ``unknown`` when there is no date.
    With ``as_written``, text that is not a date (``Jan 2026``) is returned as it is."""
    d = _date(stamp, tz)
    if d is None:
        kept = stamp.strip() if as_written and isinstance(stamp, str) else ""
        return kept or UNKNOWN
    return f"{d:%a} {d.day} {d:%b %Y}"


def duration(
    length: Any, /, clock: bool = False, seconds: bool = False, missing: str = UNKNOWN
) -> str:
    """How long something took, ``length`` in seconds: ``45 s``, ``16 min``, ``2 h 5 min``;
    with ``seconds``, the seconds past a minute too (``16 min 5 s``); with ``clock``, ``3:07``
    or ``1:02:03``. ``missing`` (``unknown``) when there is no length to read."""
    if isinstance(length, bool) or not isinstance(length, (int, float)) or not length >= 0:
        return missing
    whole = int(length)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if clock:
        return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"
    if whole < 60:
        return f"{whole} s"
    if seconds:
        parts = ((hours, "h"), (minutes, "min"), (secs, "s"))
        return " ".join(f"{n} {unit}" for n, unit in parts if n)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def count(n: int, noun: str = "", plural: str = "", sep: bool = False) -> str:
    """``1 cel``, ``468 cels``: ``plural`` defaults to ``noun`` with an s; ``sep``
    writes ``1,234 cels``. With no noun, the number alone (``1,234`` with ``sep``)."""
    if not noun:
        return f"{n:,}" if sep else str(n)
    items = (noun, plural or noun + "s")
    return f"{n:,} {items[n != 1]}" if sep else f"{n} {items[n != 1]}"


def _times(hour: str, minute: int) -> list[str] | None:
    """``07:00`` for each hour of a list such as ``19,7``, earliest first; None for any other."""
    hours = hour.split(",")
    if not all(h.isdigit() and int(h) < 24 for h in hours):
        return None
    return [f"{int(h):02}:{minute:02}" for h in sorted(hours, key=int)]


def schedule_words(cron: Any, tz: str = "") -> str:
    """A five-field cron line in plain words: ``every 15 minutes``, ``every hour``, ``every 6
    hours``, ``every 6 hours at 23 minutes past`` (a step that divides the hour or the day), ``daily at 07:00`` or ``daily at 02:00, 08:00 and 20:00``; a daily time is followed
    by ``tz`` when given (``daily at 10:00 Europe/London``). Any other line (a day of the week, a
    range, a minute past the hour) is returned as written, followed by ``tz`` in brackets when
    given (``0 10 * * 1-5 (Europe/London)``); never raises."""
    if not isinstance(cron, str):
        return "" if cron is None else str(cron)
    words = _schedule_words(cron)
    if words is None:
        return f"{cron} ({tz})" if tz and cron.strip() else cron
    return words + (f" {tz}" if tz and words.startswith("daily") else "")


def _schedule_words(cron: str) -> str | None:
    """``schedule_words`` without the zone; None for a line it cannot word."""
    parts = cron.split()
    if len(parts) != 5 or parts[2:] != ["*", "*", "*"]:
        return None
    minute, hour = parts[:2]
    if hour == "*" and minute.startswith("*/") and minute[2:].isdigit() and int(minute[2:]):
        n = int(minute[2:])
        if 60 % n:
            return None  # */7 also runs at :56 and :00, so not every 7 minutes
        return "every minute" if n == 1 else f"every {n} minutes"
    if not minute.isdigit() or int(minute) > 59:
        return None
    if hour == "*" and int(minute) == 0:
        return "every hour"
    if hour.startswith("*/") and hour[2:].isdigit() and int(hour[2:]):
        n = int(hour[2:])
        if 24 % n:
            return None  # */5 also runs at 20:00 and 00:00, so not every 5 hours
        every = "every hour" if n == 1 else f"every {n} hours"
        past = int(minute)
        return every if not past else f"{every} at {past} minute{'s' if past != 1 else ''} past"
    times = _times(hour, int(minute))
    if not times:
        return None
    joined = times[0] if len(times) == 1 else ", ".join(times[:-1]) + " and " + times[-1]
    return f"daily at {joined}"


def tone(name: Any) -> str:
    """One of the three status colours, or "" (plain) for anything else."""
    return name if name in TONES else ""


def _field(row: Any, name: str) -> Any:
    """A column of a runs row: a dict, an sqlite3.Row or an object."""
    try:
        return getattr(row, name)
    except AttributeError:
        try:
            return row[name]
        except (KeyError, IndexError, TypeError):
            return None


def run_item(
    last: Any,
    running: bool = False,
    done: str = "Last sweep",
    doing: str = "Sweeping now",
    never: str = "No sweep yet",
    now: dt.datetime | None = None,
    states: Mapping[str, tuple[str, str]] | None = None,
    tone: str | None = None,  # pylint: disable=redefined-outer-name
) -> tuple[str, str]:
    """The ``(tone, text)`` item for the app's sweep on a status line: running now, how the last one
    ended (``Last sweep 2 h ago: Partial``) or none yet. ``last`` is a runs row (status, started,
    finished, and error: a partial run's is said after the word). ``states`` maps an app's own
    statuses to ``(word, tone)``; ``tone`` replaces the run's tone, for a run that read everything
    but whose mail or alert failed."""
    if running:
        return "", doing
    if not last:
        return "warn", never
    status = _field(last, "status")
    word, colour = (states or {}).get(status) or runs.state(status)
    colour = tone or colour
    said = f"{done} {ago(_field(last, 'finished') or _field(last, 'started'), now)}"
    if status == "success":
        return colour, said
    why = runs.sentence(str(_field(last, "error") or "")) if status == "partial" else ""
    return colour, f"{said}: {word}. {why}" if why else f"{said}: {word}"


def list_filters(request: Any, names: Iterable[str]) -> dict[str, str]:
    """Keep only known list parameters for a local return link, in the order given."""
    return {k: request.query_params[k] for k in names if k in request.query_params}


def href(path: str, query: Mapping[str, Any] | None = None, **changes: Any) -> str:
    """A link to ``path`` keeping the other parameters of ``query`` (a page's
    ``request.query_params``) with ``changes`` applied; an empty or None value
    is left out.

    ``path`` is the app's own: a page of this app or an absolute http(s)
    address. Anything else is refused, so a link drawn by a macro never points
    at a script or another site by accident."""
    if not isinstance(path, str) or not _URL.fullmatch(path):
        raise ValueError(f"not a page link: {path!r}")
    merged = {**(query or {}), **changes}
    text = urlencode({k: v for k, v in merged.items() if v not in ("", None)})
    return f"{path}?{text}" if text else path


def grouped(
    items: Iterable[Any], key: Any, last: Iterable[str] = ()
) -> list[tuple[str, list[Any]]]:
    """``items`` split by ``key(item)`` into ``(title, items)`` groups for
    ``picture_grid``: groups in the order each first appears, the titles in
    ``last`` (an "Other") after the rest, items in their given order."""
    out: dict[str, list[Any]] = {}
    for item in items:
        out.setdefault(key(item), []).append(item)
    end = list(last)
    return sorted(out.items(), key=lambda g: end.index(g[0]) + 1 if g[0] in end else 0)


@dataclass(frozen=True)
class Pager:
    """One page of a list. With ``total`` the pager numbers the pages;
    without it, ``more`` says whether an older page exists and the pager reads
    Newer and Older."""

    page: int
    per_page: int
    total: int | None = None
    more: bool = False

    @property
    def pages(self) -> int | None:
        if self.total is None:
            return None
        return max(1, math.ceil(self.total / self.per_page))

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page

    @property
    def first(self) -> int:
        return self.offset + 1 if self.total else 0

    @property
    def last(self) -> int:
        return min(self.offset + self.per_page, self.total or 0)

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.more if self.pages is None else self.page < self.pages

    @property
    def window(self) -> list[int | None]:
        """The numbers to link: first, last, this page and its neighbours;
        None for a gap."""
        if self.pages is None:
            return []
        near = range(max(1, self.page - 1), min(self.pages, self.page + 1) + 1)
        out: list[int | None] = []
        for n in sorted({1, self.pages, *near}):
            if out and n - out[-1] > 1:  # type: ignore[operator]
                out.append(None)
            out.append(n)
        return out


def pager(
    page: int,
    per_page: int,
    total: int | None = None,
    more: bool = False,
) -> Pager:
    """The page asked for, kept between 1 and the last page; ``offset`` is the
    SQL OFFSET."""
    if per_page < 1:
        raise ValueError("per_page must be at least 1")
    page = max(1, page)
    if total is not None:
        page = min(page, max(1, math.ceil(total / per_page)))
    return Pager(page, per_page, total, more)


def register(
    env: Any,
    app: str,
    tabs: Iterable[tuple[str, str, str]],
    home: str = "/",
    tz: str = "UTC",
) -> None:
    """Give an app's Jinja environment (``Jinja2Templates(...).env``) the base
    layout, the page macros, the ``ago``, ``until``, ``duration``, ``local`` and
    ``schedule_words`` filters and the ``fk`` global.

    ``app`` is the app's key in ``identities.json``. ``tabs`` are
    ``(key, label, path)`` in order; a page names its own tab by passing
    ``nav=<key>``. ``tz`` is the zone ``local`` writes times in."""
    # pylint: disable-next=import-outside-toplevel
    from jinja2 import ChoiceLoader, FileSystemLoader

    auto = env.autoescape
    if not (auto("page.html") if callable(auto) else auto):
        raise ValueError("the page macros need an environment that escapes HTML")
    identity = design.IDENTITIES[app]
    shared = FileSystemLoader(design.PATH)
    zone = ZoneInfo(tz)
    fk = {
        "app": app,
        "name": identity["name"],
        "home": href(home),
        "tabs": [(key, label, href(path)) for key, label, path in tabs],
        "paper": {
            "light": design.token_hex("color-paper", False),
            "dark": design.token_hex("color-paper", True),
        },
        "href": href,
        "phone_path": lambda path: quote(path, safe=""),
        "tone": tone,
        "state": runs.state,
        "run_item": run_item,
        "moment": moment,
        "date": lambda stamp: _date(stamp, zone),
        "day": lambda stamp, as_written=False: day(stamp, zone, as_written),
        "count": count,
        "verdict": {value: word for value, (word, _) in design.VERDICT.items()},
    }
    env.loader = ChoiceLoader([env.loader, shared]) if env.loader else shared
    env.filters.update(
        ago=ago,
        until=until,
        duration=duration,
        local=lambda stamp: local(stamp, zone),
        schedule_words=schedule_words,
    )
    env.globals["fk"] = fk


# The rule lives in runs so the JSON API can use it without importing the page layer.
sentence = runs.sentence
_sentence = sentence


def not_found_page(
    request: Any,
    exc: Any,
    templates: Any,
    home_label: str = "",
    version: str = "",
    any_client: bool = False,
) -> Any:
    """The shared not-found page ``errors`` answers a 404 with, for an app whose own 404 or
    ``HTTPException`` handler keeps the other cases: ``return pages.not_found_page(request, exc,
    templates) or await http_exception_handler(request, exc)``. None when the framework's answer
    should stand: not a 404, a client that does not ask for HTML, or a path under ``/api``,
    ``/health``, ``/metrics``, ``/design`` or ``/static``. With ``any_client`` every client
    outside those paths gets the page, whatever it asks for. Arguments as for ``errors``."""
    if getattr(exc, "status_code", None) != 404:
        return None
    wants_html = any_client or "text/html" in request.headers.get("accept", "")
    if not wants_html or not _form_errors.page_path(request):
        return None
    detail = getattr(exc, "detail", None)
    said = detail if isinstance(detail, str) and detail != "Not Found" else ""
    action, path = getattr(exc, "fk_button", ("", ""))
    if not (action and isinstance(path, str) and _form_errors.LOCAL.fullmatch(path)):
        action = path = ""
    context = {
        "text": _sentence(said),
        "home_label": home_label,
        "version": version,
        "action": action,
        "path": path,
    }
    return templates.TemplateResponse(
        request, "fieldkit_error.html", context, status_code=404, headers=exc.headers
    )


def errors(
    app: Any,
    templates: Any,
    home_label: str = "",
    version: str = "",
    *,
    forms: Mapping[str, _form_errors.Target] | None = None,
) -> None:
    """Answer a browser's 404 (an unknown path, or ``HTTPException(404)`` from a route) with
    ``fieldkit_error.html``: the ``error`` panel on the base page and a button home, still a
    404. Anything else (another client, ``/api``, ``/health``, ``/metrics``, ``/design``,
    ``/static``) keeps the answer it had. ``templates`` is the app's ``Jinja2Templates``, set
    up with ``register``; ``home_label`` words the button ("Back to Okimono" when empty);
    ``version`` is the footer's. A route's own sentence is shown with a capital first letter
    and a full stop; ``not_found`` gives one its own button.

    With ``forms={"/import": ("Back to Runs", "/runs")}``, a browser's POST to that
    route gets a safe correction page for 400, 409, 413 and 422, including a missing
    field. It never shows submitted data or the exception message.

    A 404 or ``HTTPException`` handler the app registered before the call still answers
    (then this adds nothing), and so does one for its own ``HTTPException`` subclass.
    Works before or after ``api.mount``. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from fastapi.exception_handlers import http_exception_handler
    from starlette.exceptions import HTTPException

    from .api import _answer

    general = app.exception_handlers.get(HTTPException)
    while hasattr(general, "fk_was"):  # api.errors keeps the handler it wrapped
        general = general.fk_was
    if forms:
        _form_errors.install(app, templates, version, forms)
    if 404 in app.exception_handlers or general not in (None, http_exception_handler):
        return

    async def page(request: Any, exc: Any) -> Any:
        found = next(
            (h for cls in type(exc).__mro__ if (h := app.exception_handlers.get(cls)) is not None),
            http_exception_handler,
        )
        if found is not app.exception_handlers.get(HTTPException):  # a narrower handler
            return await _answer(found, request, exc)
        shown = not_found_page(request, exc, templates, home_label, version)
        return shown if shown is not None else await _answer(found, request, exc)

    app.add_exception_handler(404, page)


# What a Run now button's redirect says; an app adds its own codes through ``run_codes``.
RUN_CODES: dict[str, tuple[str, str]] = {
    "started": ("ok", "Run started."),
    "busy": ("warn", "A run is already going."),
    "failed": ("bad", "The run stopped with an error. The app's log has the details."),
}
_CODE = re.compile(r"[a-z0-9-]{1,40}")
_PAGE = re.compile(r"[1-9][0-9]{0,8}")


def page_number(request: Any) -> int:
    """``?page=`` as a whole number from 1 for a page of the app; absent is 1, anything else
    raises ``HTTPException(400)``, as the shared pages do (``api.page_number`` raises the
    phone's ``Problem`` instead)."""
    from fastapi import HTTPException  # pylint: disable=import-outside-toplevel

    text = request.query_params.get("page", "1")
    if not _PAGE.fullmatch(text):
        raise HTTPException(400, "Page must be a whole number from 1.")
    return int(text)


class _Plain(ValueError):
    """A column's link that is not a page of the app: its text is shown without the link."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def _cell(row: Any, column: Any) -> str:
    """An extra column of the Runs table: a column of the row, or what a callable makes of it."""
    if callable(column):
        value = column(row)
    else:
        try:
            value = row[column]
        except (KeyError, IndexError):
            value = None
    if value is None:
        return UNKNOWN
    if isinstance(value, tuple):
        # pylint: disable-next=import-outside-toplevel
        from markupsafe import Markup

        text, to = value
        text = UNKNOWN if text is None else str(text)
        if not isinstance(to, str) or not _form_errors.LOCAL.fullmatch(to):
            raise _Plain(text)
        return Markup('<a href="{}">{}</a>').format(href(to), text)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:,}"
    return str(value)


def _took(row: Any) -> float | None:
    if not row["finished"]:
        return None
    return (runs.parse(row["finished"]) - runs.parse(row["started"])).total_seconds()


def runs_page(  # pylint: disable=too-many-arguments,too-many-locals
    app: Any,
    templates: Any,
    *,
    db: Any = None,
    path: str = "/runs",
    ledger: runs.Ledger | None = None,
    items: tuple[str, str] = runs.ITEMS,
    columns: Iterable[tuple[str, Any]] = (),
    schedule: Any = None,
    tz: str = "UTC",
    template: str = "fieldkit_runs.html",
    alive: Any = None,
    run_now: str | None = "/runs/now",
    per_page: int = 50,
    title: str = "Runs",
    noun: str = "run",
    doing: str = "Running",
    note: str = "",
    plural: str = "",
    context: Any = None,
    tone: Any = None,
    states: Mapping[str, tuple[str, str]] | None = None,
    link: Any = None,
    status: Any = None,
    where: Any = None,
    keep: Iterable[str] = (),
    scope: Any = None,
    source_seconds: bool = False,
    rows: Any = None,
    sources: Any = None,
) -> None:
    """Add the shared Runs page, ``GET {path}``: the ledger newest first, read through the same code
    as the phone's ``/api/v1/runs``, so the page and the phone say the same. ``db`` is the database
    or a function returning it; ``ledger`` and ``alive`` as for ``api.mount``. ``columns`` are
    ``(label, column)`` pairs: the name of a column of the run row, or a callable taking the row.
    ``schedule`` is a cron line (or a callable returning one) for the next run on the status line,
    in ``tz``. ``run_now`` is the path ``run_now`` serves, None for no button. ``context(request)``
    returns more for the template: its own panels in the blocks ``before`` and ``after``,
    ``run_codes`` (``{code: sentence or (tone, sentence)}`` for the codes its start function
    returns) and anything the base page reads. ``tone(row)`` returns a tone (``ok``, ``warn``,
    ``bad``, ``plain``) for a run's Status badge, or None for its own (a run that read everything
    but whose mail failed); the newest finished run's tone is the status line's too. ``states`` maps
    an app's own statuses to ``(word, tone)``, as for ``run_badge``. Neither changes the phone's
    answer. ``link(row)`` returns a page of the app for a run (its own detail page), or None: the
    Started time links to it. ``status(request)`` returns more ``(tone, text)`` items for the status
    line, after the last and next run. A ``tone``, ``link`` or column callable that raises is left
    out with one warning a page. ``where(request)`` returns ``(condition, args)`` or None: a SQL
    condition written in the app's code, its values bound from ``args`` (never put a request's text
    in the condition), that narrows the table and its count (a search, a status). A filter that
    leaves no rows while the ledger has some says so, with a link to the page unfiltered. The status
    line never reads the request's filters: ``scope(request)``, in the same shape as ``where``,
    narrows the status line's last run and "running" (the app's ``alive`` answer; the sweep lock is
    one for all), so an app that hides rows passes the hiding condition to both ``where`` and
    ``scope``. ``keep`` names query parameters the pager and the refresh carry forward.
    ``rows(request, limit, offset)`` returns ``(list of (row, sources), total)`` newest first, for
    an app that keeps its own run table: it replaces the count, newest-run and page queries
    (``where``, ``scope`` and ``ledger`` cannot go with it; the status line's last run is its first
    row, so its own filters reach the status line), and ``db`` is needed only for the sweep lock
    when ``alive`` is not given. A row carries ``id`` (any type), ``trigger``, ``started``,
    ``finished``, ``status``, ``listings``, ``alerts``, ``error`` and what ``columns`` read; a
    source carries ``name``, ``count``, ``error``, ``seconds`` and ``partial``; times are
    ``runs.FORMAT``. A ``rows`` that raises is not caught. A column callable may return ``(text,
    path)``: the cell links to that page of the app (anything else is plain text, with the warning).
    ``source_seconds`` adds how long each source took to its Sources line. ``noun`` and ``doing``
    are the page's words for an app whose ledger is not of runs (``noun="read", doing="Reading"``
    gives "Read now", "Last read", "No reads yet"; ``plural`` when an s is not enough, "fetches");
    ``note`` is a sentence under the title (escaped; pass ``markupsafe.Markup`` for one that holds a
    link, built with ``Markup.format`` so its values are still escaped). Its ``run_codes`` word the
    notices. ``sources``, the app's ``health.Watch``, adds ``source_pages``. Needs the ``web``
    extra."""
    # pylint: disable=import-outside-toplevel
    from fastapi import Request
    from fastapi.responses import HTMLResponse

    from . import api, scheduler, source_pages

    if rows is not None and (where or scope or ledger):
        raise ValueError("runs_page: rows cannot go with where, scope or ledger")
    if db is None and (rows is None or alive is None):
        raise ValueError("runs_page: db is needed unless rows and alive are both given")
    book = ledger or runs.Ledger()
    extra, keep = list(columns), tuple(keep)

    def show(request):  # type: ignore[no-untyped-def]
        number = page_number(request)
        live = db() if callable(db) else db
        check = api._alive(live, alive)  # pylint: disable=protected-access
        hide, hide_args = (scope(request) if scope else None) or ("", ())
        hide_args = tuple(hide_args)
        if rows is not None:
            newest, total = rows(request, 1, 0)
            newest = list(newest)
            going = (
                check(None)
                if alive is None
                else any(r["status"] == "running" and alive(r) for r, _ in newest)
            )
            pg = pager(number, per_page, total)
            page_rows = list(rows(request, per_page, pg.offset)[0])
            unmatched = False
        else:
            going = (
                check(None) if alive is None else api.running(live, book, alive, hide, hide_args)
            )
            cond, args = (where(request) if where else None) or ("", ())
            args = tuple(args)
            narrowed = api._where(cond)  # pylint: disable=protected-access
            sql = f"SELECT COUNT(*) n FROM {book.runs}{narrowed}"  # nosec B608
            total = live.one(sql, *args)["n"]
            pg = pager(number, per_page, total)
            unmatched = bool(cond) and not total
            if unmatched:
                scoped = api._where(hide)  # pylint: disable=protected-access
                sql = f"SELECT 1 n FROM {book.runs}{scoped} LIMIT 1"  # nosec B608
                unmatched = live.one(sql, *hide_args) is not None
            # pylint: disable-next=protected-access
            newest = api._rows(live, book, 1, 0, hide, hide_args)
            # pylint: disable-next=protected-access
            page_rows = api._rows(live, book, per_page, pg.offset, cond, args)
        broken: set[str] = set()

        def toned(row: Any) -> str | None:
            if tone is None:
                return None
            try:
                return tone(row)  # type: ignore[no-any-return]
            except Exception as e:  # pylint: disable=broad-exception-caught
                broken.add(f"tone ({type(e).__name__})")
                return None

        last = None
        last_tone = None
        if newest:
            row = newest[0][0]
            said_status = row["status"]
            if said_status == "running" and not check(row):
                said_status = "interrupted"
            last = {
                "status": said_status,
                "started": row["started"],
                "finished": row["finished"],
            }
            last_tone = None if said_status == "running" else toned(row)
        shown = []
        for row, tried in page_rows:
            # pylint: disable-next=protected-access
            run = api._run(row, tried, row["status"] == "running" and check(row), items)
            run["started"] = row["started"]
            run["took"] = _took(row)
            run["badge_tone"] = toned(row)
            run["link"] = None
            if link is not None:
                try:
                    to = link(row)
                    run["link"] = None if to is None else href(to)
                except Exception as e:  # pylint: disable=broad-exception-caught
                    broken.add(f"link ({type(e).__name__})")
            run["cells"] = []
            for label, column in extra:
                try:
                    run["cells"].append(_cell(row, column))
                except _Plain as plain:
                    run["cells"].append(plain.text)
                    broken.add(f"link in column {label}")
                except Exception as e:  # pylint: disable=broad-exception-caught
                    run["cells"].append(UNKNOWN)
                    broken.add(f"column {label} ({type(e).__name__})")
            run["lines"] = [runs.line(s, items, source_seconds) for s in tried]
            shown.append(run)
        if broken:
            log.warning("Runs page: %s could not be read", ", ".join(sorted(broken)))
        cron = schedule() if callable(schedule) else schedule
        status_extra = []
        if cron:
            words = schedule_words(cron, "" if tz == "UTC" else tz)
            try:
                words = f"Next {noun} {until(scheduler.next_time(cron, tz))} · {words}"
            except Exception as e:  # pylint: disable=broad-exception-caught
                # a line the scheduler cannot read is still shown as written
                log.warning("Runs page: no next time for the schedule: %s", type(e).__name__)
            status_extra.append(("", words))
        more = dict(context(request)) if context else {}
        codes = {**RUN_CODES, **more.pop("run_codes", {})}
        said = codes.get(request.query_params.get("run", ""))
        notices = list(more.pop("notices", []) or [])
        if said:
            notices.append(("", said) if isinstance(said, str) else said)
        page = {
            "title": title,
            "runs": shown,
            "last": last,
            "running": going,
            "pg": pg,
            "unmatched": unmatched,
            "path": path,
            "query": list_filters(request, keep),
            "items": items,
            "labels": [label for label, _ in extra],
            "status_extra": status_extra,
            "status_items": [
                run_item(
                    last,
                    going,
                    f"Last {noun}",
                    f"{doing} now",
                    f"No {plural or noun + 's'} yet",
                    states=states,
                    tone=last_tone,
                )
            ]
            + status_extra
            + list(status(request) if status else []),
            "states": states,
            "run_now": run_now,
            "noun": noun,
            "plural": plural or noun + "s",
            "doing": doing,
            "note": note,
            "notices": notices,
            **source_pages.panel(live, sources, path, tz),
            **more,
        }
        return templates.TemplateResponse(request, template, page)

    # The framework reads the annotation to pass the request; postponed annotations would name
    # a class this module imports only here.
    show.__annotations__ = {"request": Request}
    app.add_api_route(path, show, methods=["GET"], response_class=HTMLResponse)
    source_pages.mount(app, templates, sources, db=db, path=path, back=title, tz=tz, more=context)


def notifications_page(  # pylint: disable=too-many-arguments
    app: Any,
    templates: Any,
    *,
    db: Any,
    path: str = "/notifications",
    title: str = "Notifications",
    per_page: int = 50,
    template: str = "fieldkit_notifications.html",
    context: Any = None,
) -> None:
    """Add the shared Notifications page, ``GET {path}``: the alerts ``notify.send`` kept,
    newest first, in the phone's words (``api.notification``); ``db`` is the database or a function
    returning it, ``context(request)`` more for the template. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from fastapi import Request
    from fastapi.responses import HTMLResponse

    from . import api, notify, reddit

    def show(request):  # type: ignore[no-untyped-def]
        number = page_number(request)
        live = db() if callable(db) else db
        chosen = reddit.client(live)  # read once; a Reddit link goes through it
        pg = pager(number, per_page, notify.history(live, 0)[1])
        shown = []
        for row in notify.history(live, per_page, pg.offset)[0]:
            item = api.notification(row)
            item["sent"] = row["sent"]
            web = (item["link"] or "").startswith(("https://", "http://"))  # only those link
            item["link"] = reddit.link(live, None, item["link"], chosen) if web else None
            shown.append(item)
        page = {
            "title": title,
            "alerts": shown,
            "phones": notify.phones(live),
            "pg": pg,
            "path": path,
            **(dict(context(request)) if context else {}),
        }
        return templates.TemplateResponse(request, template, page)

    show.__annotations__ = {"request": Request}  # as in runs_page
    app.add_api_route(path, show, methods=["GET"], response_class=HTMLResponse)


_KEYS = "CREATE TABLE IF NOT EXISTS fk_keys (name TEXT PRIMARY KEY, value TEXT NOT NULL)"
ASK = ("Record this?", "Press the button to record what the link in the mail says.")
MAIL_FORM = 64 * 1024  # the most a posted mail form may be: a link's fields and its state


def _mail_sig(db: Any, path: str, fields: Mapping[str, str]) -> str:
    """The signature of one mail link, under a key the database keeps (made at first use), so
    no app needs a secret of its own for it and only a link the app wrote is acted on."""
    import hashlib  # pylint: disable=import-outside-toplevel
    import hmac  # pylint: disable=import-outside-toplevel
    import secrets  # pylint: disable=import-outside-toplevel

    db.run(_KEYS)
    db.run("INSERT OR IGNORE INTO fk_keys (name, value) VALUES ('mail', ?)", secrets.token_hex(32))
    key = bytes.fromhex(db.one("SELECT value FROM fk_keys WHERE name = 'mail'")["value"])
    text = path + "?" + urlencode(sorted((str(k), str(v)) for k, v in fields.items()))
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()[:32]


def mail_link(db: Any, common: Any, path: str, **fields: Any) -> str:
    """A signed address of this app for a mail, as ``verdict.rate_link`` writes: the app's public
    address, ``path``, the fields and their signature."""
    said = {str(k): str(v) for k, v in fields.items()}
    return common.link(path) + "?" + urlencode({**said, "sig": _mail_sig(db, path, said)})


def mail_action(  # pylint: disable=too-many-arguments
    app: Any,
    templates: Any,
    *,
    db: Any,
    path: str,
    act: Any,
    undo: Any = None,
    template: str = "fieldkit_done.html",
) -> None:
    """For links in mails already sent, removed after 2027-01-15 (a new mail uses ``mail.open_link``).
    Add ``GET`` and ``POST {path}``: a link pressed in a mail that records something (a
    rating) and answers with the shared page saying what was recorded, with Undo.

    ``act(fields)`` records what the link's fields say and returns ``(title, text, back)``: the
    page's heading, a sentence, and a path of the app to open (or ""). It must **set**, never
    toggle or add, because a mail is pressed twice, late, and from two devices: the same link
    pressed again changes nothing. ``undo(fields)``, when given, puts back what was there and
    returns the same three; the page then has an Undo button. Either may raise
    ``HTTPException`` (404 for a thing that is gone).

    For an Undo that restores, and undoes only its own press, ``act`` returns a fourth value:
    a mapping of what the press replaced and the version it left
    (``{"was": "maybe", "version": "17"}``). The Undo form posts it back under the app's
    signature, merged into the fields ``undo`` receives, so ``undo`` can put ``was`` back and
    do nothing when the row's version is no longer the one the press left. A key named like a
    field of the link replaces it.

    A GET that writes is safe here for four reasons, all kept by this function: the gateway's
    sign-in is in front of the app, so a mail scanner or a preview never reaches it; only a
    link carrying the app's own signature (``mail_link``) is acted on; the write happens only
    when the browser says it is opening the page in a tab for a person
    (``guard.opened_by_person``, and a document navigation that is no prefetch), and anything
    else (a prefetch, a frame, a script, a client that says nothing) gets the same page with a button and records nothing; and the
    POST behind that button and behind Undo is refused cross-site (``guard.same_origin``).
    Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    import hmac
    from urllib.parse import parse_qsl

    from fastapi import Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse

    from . import guard

    def checked(given: Mapping[str, str]) -> tuple[dict[str, str], str]:
        fields = {k: v for k, v in given.items() if k not in ("sig", "undo")}
        sig = _mail_sig(db() if callable(db) else db, path, fields)
        if not hmac.compare_digest(given.get("sig", "").encode(), sig.encode()):
            raise HTTPException(400, "This link is not one the app sent.")
        return fields, sig

    def a_press(request: Any) -> bool:
        """A page the browser is opening in a tab, not a prefetch, a frame or a script's fetch.
        With no word from the browser either way, it is not a press: the button is offered."""
        said = request.headers
        return (
            guard.opened_by_person(request)
            and said.get("sec-fetch-mode") == "navigate"
            and said.get("sec-fetch-dest") == "document"
            and "prefetch" not in said.get("sec-purpose", "") + said.get("purpose", "")
        )

    def done(fields: dict[str, str], how: Any) -> tuple[dict[str, str], str, Any]:
        """Run ``act`` or ``undo``; what it returned as state joins the Undo form's fields,
        signed, so nothing but this press's own page can post it back."""
        title, text, back, *more = how(fields)
        kept = {**fields, **{str(k): str(v) for k, v in (more[0] if more else {}).items()}}
        return kept, _mail_sig(db() if callable(db) else db, path, kept), (title, text, back)

    def page(request: Any, fields: dict[str, str], sig: str, state: str, said: Any) -> Any:
        title, text, back = said
        shown = {"title": title, "text": text, "back": back, "path": path, "fields": fields}
        shown |= {"sig": sig, "state": state, "can_undo": undo is not None}
        return templates.TemplateResponse(request, template, shown)

    def opened(request):  # type: ignore[no-untyped-def]
        fields, sig = checked(request.query_params)
        if not a_press(request):
            return page(request, fields, sig, "ask", (*ASK, ""))
        kept, sig, said = done(fields, act)
        return page(request, kept, sig, "done", said)

    async def pressed(request):  # type: ignore[no-untyped-def]
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAIL_FORM:
                raise HTTPException(413, "This form is too large.")
        given = dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
        fields, _ = await run_in_threadpool(checked, given)  # the database, off the loop
        going_back = bool(given.get("undo")) and undo is not None
        kept, sig, said = await run_in_threadpool(done, fields, undo if going_back else act)
        return page(request, kept, sig, "undone" if going_back else "done", said)

    opened.__annotations__ = {"request": Request}  # as in runs_page
    pressed.__annotations__ = {"request": Request}
    app.add_api_route(path, opened, methods=["GET"], response_class=HTMLResponse)
    app.add_api_route(
        path,
        pressed,
        methods=["POST"],
        response_class=HTMLResponse,
        dependencies=[Depends(guard.same_origin)],
    )


def run_now(app: Any, *, start: Any, path: str = "/runs/now", back: str = "/runs") -> None:
    """Add ``POST {path}``, the Run now button: ``start(trigger)`` is the app's (usually
    ``runs.begin(db, job, trigger)``) and runs off the event loop. Refused cross-site as every write
    is (``guard.same_origin``). Answers 303 to ``back?run=started`` (True), ``back?run=busy``
    (False) or ``back?run=<code>`` for a code of the app's own, lower-case letters, digits and ``-``
    up to 40 (anything else reads ``busy``). Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from fastapi import Depends
    from fastapi.responses import RedirectResponse

    from . import guard

    href(back)  # refuse a bad path now, not on the first press
    if "?" in back or "#" in back:
        raise ValueError(f"run_now goes back to a plain path: {back!r}")

    def press() -> Any:  # a plain function: the framework runs it in its thread pool
        got = start("manual")
        if got is True:
            code = "started"
        elif isinstance(got, str) and _CODE.fullmatch(got):
            code = got
        else:
            code = "busy"
        return RedirectResponse(href(back, run=code), status_code=303)

    app.add_api_route(path, press, methods=["POST"], dependencies=[Depends(guard.same_origin)])
