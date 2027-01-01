"""Whether each source of an app works, judged from its own history.

    WATCH = health.Watch()                                # one for the app, or one a ledger

    runs.finish(db, run_id, common=s, sources=WATCH)      # one alert when a source stops
    pages.runs_page(app, tpl, db=db, sources=WATCH)       # /runs/sources, and a page for each
    api.mount(app, ..., sources=WATCH)                    # the same for the phone
    metrics.mount(app, ..., sources=WATCH)                # fieldkit_source_state and the rest

The run ledger alone is enough for a source that fails. What its count means differs: new entries,
what is there now, one for a page that was read. So nothing is made of a count unless the app says
with ``Watch.counts_new`` that it is what was new, and then a source that goes quiet is found.
An app that knows more says so after a good read with ``note`` (how long the source's own list is,
what could not be read, which facts were there) and after a failed one with ``fault``. Then a list
that collapses, a read that is always cut short and a price that vanishes in a redesign are found.

A source is compared only with its own past, so nothing here is a list of exceptions. Days on
which it was wrong are left out of what is normal, or a fault would clear itself.
"""

from __future__ import annotations

import datetime as dt
import functools
import json
import logging
import re
import urllib.error
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import takewhile
from statistics import median
from typing import TYPE_CHECKING, Any, Callable, Collection, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from . import net, notify, runs
from .db import DB, fingerprint

if TYPE_CHECKING:
    from .config import Common

log = logging.getLogger(__name__)

DAYS = notify.FAILING_DAYS  # days in a row a source must be wrong before its alert
SHARED = 2  # and for a service that several sources need, which stops them all together
HISTORY = 90  # days read to judge a source
LATELY = 7  # a source no run has tried for this long is retired
USUAL = 30  # earlier days that say what is normal
# The thresholds below were replayed over two months of eleven apps' ledgers (January 2027), where
# QUIET never fired. DROP, FEW and the facts are guesses: no app had kept such figures before.
KNOWN = 3  # reads before there is a normal
DROP = 10  # entries a list must lose, as well as half of what it had
FEW = 5  # entries a search usually finds before finding none means anything
SAMPLE = 15  # entries read before a missing fact means anything
MOST = 0.5  # the share of entries giving a fact before its loss counts
GONE = 0.15  # the share below which it is lost
QUIET = 14  # days with nothing new, when MISSED would have come and no earlier gap was half as long
MISSED = 20

FAULTS = {
    "refused": "The site refused the request",
    "unreachable": "The site did not answer",
    "server": "The site had an error of its own",
    "gone": "The page it is read from has gone",
    "changed": "The site has changed and can no longer be read",
    "app": "The app itself went wrong during the read",
}
UNKNOWN = "It could not be read"
STATES = {
    "down": ("Not working", "bad"),
    "check": ("Needs a look", "warn"),
    "new": ("Not read yet", "plain"),
    "ok": ("Working", "ok"),
}


@dataclass(frozen=True)
class Watch:
    """What an app knows about its sources. Every part may be left out.

    ``ledger`` is the one its runs are in. ``names`` returns the sources read now, when the ledger
    also holds rows that are not one (a one-off search); without it they are those tried in the
    last ``LATELY`` days. ``shown`` is ``runs.finish``'s: the name to show for a row, or None for
    one that is not a source. ``naming`` returns that function afresh, for names kept in the
    database, and is used in its place. ``needs`` names a service and the sources that stop with it
    (``{"The browser": {"Shop A", "Shop B"}}``), which then share one alert. ``facts`` are the
    ones ``note`` counts, each with its words (``{"price": "the price"}``). ``swings(name)`` is
    true for a source whose list is only what one search found, so nothing but an empty one
    counts. ``words(name)`` replaces some of ``FAULTS``. ``items`` is the noun for what a source
    lists. ``counts_new`` is true when the ledger's count is the entries a read found for the first
    time, so that none for weeks is worth a look: not for a count of what is there now, nor where
    nothing for weeks is ordinary. All names and words are shown in alerts, so they come from the app's code.
    """

    ledger: runs.Ledger = field(default_factory=runs.Ledger)
    names: Callable[[], Iterable[str]] | None = None
    shown: Callable[[str], str | None] | None = None
    naming: Callable[[], Callable[[str], str | None]] | None = None
    needs: Callable[[], Mapping[str, Collection[str]]] | None = None
    facts: Mapping[str, str] = field(default_factory=dict)
    swings: Callable[[str], bool] = lambda _name: False
    words: Callable[[str], Mapping[str, str]] = lambda _name: {}
    items: tuple[str, str] = ("item", "items")
    counts_new: bool = False

    def named(self) -> Callable[[str], str | None] | None:
        """``shown`` as it is now."""
        return self.naming() if self.naming else self.shown


@dataclass(frozen=True)
class Day:
    """One source on one day. A day it worked is not a failed day, whatever else it did."""

    day: dt.date
    run: int
    started: str
    ok: bool
    items: int = 0
    cut: bool = False
    seconds: float = 0.0
    fault: str | None = None
    listed: int | None = None
    fresh: int | None = None
    tried: int = 0
    skipped: int = 0
    # how many entries gave each fact that was looked for, and how many were looked at
    facts: Mapping[str, tuple[int, int]] = field(default_factory=dict)

    @property
    def size(self) -> int:
        """What its page shows: the source's own list, or what was read that day."""
        return self.items if self.listed is None else self.listed


@dataclass(frozen=True)
class Gone:
    """Something a source no longer gives: new entries, or the fact named ``what``. It is kept once
    found (``tell``), because what was normal before it is older than ``HISTORY`` in the end."""

    what: str
    text: str
    since: str  # the last day it was given

    def days(self, now: dt.date) -> int:
        return (now - dt.date.fromisoformat(self.since)).days


@dataclass(frozen=True)
class Health:
    """One source now. ``text`` is what is wrong, with no full stop, or empty."""

    name: str
    state: str
    text: str = ""
    days: int = 0
    failed: bool = False
    since: dt.date | None = (
        None  # the first of ``days``, unless the trouble is older than what is kept
    )
    need: str = ""
    worked: str | None = None
    newest: dt.date | None = None
    usual: int | None = None
    last: Day | None = None
    gone: tuple[Gone, ...] = ()
    key: str = ""  # its name in an address

    @property
    def label(self) -> str:
        return STATES[self.state][0]

    @property
    def tone(self) -> str:
        return STATES[self.state][1]

    @property
    def sentence(self) -> str:
        return lasting(self.text, self.days)


@dataclass(frozen=True)
class Outage:
    """A service that most of the sources needing it failed without."""

    name: str
    days: int
    down: tuple[str, ...]
    needed: int
    since: dt.date | None = None

    @property
    def text(self) -> str:
        share = "All" if len(self.down) == self.needed else f"{len(self.down)} of the"
        return f"{self.name} may be down. {share} {self.needed} sources that need it failed"

    @property
    def sentence(self) -> str:
        return lasting(self.text, self.days)


def slug(name: str) -> str:
    """A name as one part of an address, or its fingerprint when it has no plain letter."""
    plain = re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")
    return plain or fingerprint(name, short=True)


def lasting(text: str, days: int) -> str:
    if not text:
        return ""
    return f"{text} at the last read." if days <= 1 else f"{text}, for {days} days."


# ---- what an app notes about a read


def _status(code: int) -> str:
    if code in (401, 402, 403, 429):
        return "refused"
    return "server" if code >= 500 else "gone" if code in (404, 410) else "changed"


_SILENT = {"TimeoutError", "GaveUp", "URLError", "ConnectionResetError", "ConnectionRefusedError"}


def _guess(error: str | None) -> str | None:
    """A key of ``FAULTS`` from how a ledger's error begins, where the app gave no ``fault``: a
    status or an exception's name. Nothing else of it is used, as it may hold an address."""
    if found := re.match(r"HTTP (\d{3})\b", error or ""):
        return _status(int(found[1]))
    return "unreachable" if (error or "").split(":")[0] in _SILENT else None


def kind(exc: BaseException) -> str:
    """Why a source could not be read, as a key of ``FAULTS``. An exception class of the app's own
    may carry one as ``fault``. The exception's text is never read: it may hold an address."""
    own = getattr(exc, "fault", None)
    if isinstance(own, str):
        return own
    status = exc.code if isinstance(exc, urllib.error.HTTPError) else getattr(exc, "status", None)
    if isinstance(status, int):
        return _status(status)
    if isinstance(exc, (net.ResponseTooLarge, net.RedirectRefused)):
        return "changed"
    if isinstance(exc, (net.RequestError, OSError)):
        return "unreachable"
    if isinstance(exc, (ValueError, LookupError, TypeError, AttributeError)):
        return "changed"
    return "app"


def _quietly(keep: Callable[..., None]) -> Callable[..., None]:
    """What is kept here only helps to judge a source later, so a write that fails never costs the
    run that made it. The ledger's own rows still say whether the source worked."""

    @functools.wraps(keep)
    def kept(*args: Any, **options: Any) -> None:
        try:
            keep(*args, **options)
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("A source's read was not noted: %s", type(e).__name__)

    return kept


@_quietly
def fault(
    db: DB, run_id: int, name: str, why: BaseException | str, ledger: runs.Ledger | None = None
) -> None:
    """Keep why a source failed: an exception, or a key of ``FAULTS``. Call it beside
    ``runs.source(..., error=...)``. Like ``note`` it never raises."""
    db.run(
        f"INSERT OR REPLACE INTO {(ledger or runs.Ledger()).reads}"  # nosec B608
        " (run_id, name, fault) VALUES (?, ?, ?)",
        run_id,
        name,
        why if isinstance(why, str) else kind(why),
    )


@_quietly
def note(  # pylint: disable=too-many-arguments
    db: DB,
    run_id: int,
    name: str,
    *,
    listed: int | None = None,
    links: Collection[str] | None = None,
    tried: int = 0,
    skipped: int = 0,
    cut: bool = False,
    sampled: int = 0,
    facts: Mapping[str, int] | None = None,
    ledger: runs.Ledger | None = None,
) -> None:
    """Keep what a good read found, beside ``runs.source(..., count=...)``.

    ``listed`` is how many entries the source has, whether or not the app wants them: the count in
    the ledger is often only what was new or kept, which may rightly be none. ``links`` are those
    entries' keys, none of them for an empty source and left out where the app cannot say; only
    their fingerprints are saved, to tell how many are new. ``skipped`` of
    the ``tried`` could not be read. ``cut`` is a read that stopped early. ``facts`` counts how
    many of the ``sampled`` entries gave each fact in ``Watch.facts``, 0 included: one left out was
    not looked for."""
    book = ledger or runs.Ledger()
    fresh = None
    if links is not None:
        key = f"fk_source_list:{book.reads}:{name}"
        marks = {fingerprint(link, short=True) for link in links}
        before = db.get(key, None)
        fresh = None if before is None else len(marks.difference(before))
        if marks:  # or the same entries would all be new once an empty read is over
            db.put(key, sorted(marks))
    db.run(
        f"INSERT OR REPLACE INTO {book.reads} (run_id, name, listed, fresh, tried, skipped, cut,"
        " sampled, facts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        run_id,
        name,
        listed,
        fresh,
        tried,
        skipped,
        int(cut),
        sampled,
        json.dumps({fact: int(n) for fact, n in (facts or {}).items()}),
    )


# ---- reading the ledger


def _columns(c: Any, table: str) -> set[str]:
    return {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}


def _facts(reads: Iterable[Mapping[str, Any]]) -> dict[str, tuple[int, int]]:
    """How many entries gave each fact over several reads, and how many were looked at for it."""
    out: dict[str, tuple[int, int]] = {}
    for read in reads:
        for fact, (given, looked_at) in read["facts"].items():
            was = out.get(fact, (0, 0))
            out[fact] = was[0] + given, was[1] + looked_at
    return out


def _run_of(rows: Sequence[Mapping[str, Any]], known: bool) -> dict[str, Any]:
    """What one run noted of a source, which can be several rows. ``known`` is whether all of them
    gave the length of their list: without one of them it would only look shorter."""
    return {
        "listed": sum(r["listed"] for r in rows) if known else None,
        "fresh": [r["fresh"] for r in rows if r["fresh"] is not None],
        "tried": sum(r["tried"] for r in rows),
        "skipped": sum(r["skipped"] for r in rows),
        "cut": all(r["cut"] for r in rows),
        "fault": next((r["fault"] for r in rows if r["fault"]), None),
        "facts": _facts(rows),
    }


def _day_of(reads: Sequence[Mapping[str, Any]], every: bool) -> dict[str, Any]:
    """What the good reads of a day noted: the last of them does not speak for the others. ``every``
    is whether they all noted something."""
    fresh = [n for r in reads for n in r["fresh"]]
    return {
        "listed": max((r["listed"] for r in reads if r["listed"] is not None), default=None),
        "fresh": sum(fresh) if fresh else None,
        "tried": sum(r["tried"] for r in reads),
        "skipped": sum(r["skipped"] for r in reads),
        "cut": every and all(r["cut"] for r in reads),
        "facts": _facts(reads),
    }


def history(db: DB, watch: Watch, tz: str) -> dict[str, list[Day]]:
    """Each source's days, the newest first, in the app's own timezone."""
    zone, book = ZoneInfo(tz), watch.ledger
    day = functools.cache(
        lambda started: runs.parse(started).astimezone(zone).date().isoformat() if started else None
    )
    shown = watch.named()
    name = functools.cache(lambda raw: (shown(raw) if shown else raw) or None)
    since = (runs.parse(runs.now()) - dt.timedelta(days=HISTORY)).strftime(runs.FORMAT)
    with db.tx() as c:
        c.create_function("fk_day", 1, day)
        c.create_function("fk_shown", 1, name)
        c.create_function("fk_fault", 1, _guess)
        has = _columns(c, book.sources)  # an app's view may leave these out
        seconds = "COALESCE(s.seconds, 0)" if "seconds" in has else "0"
        rows = c.execute(
            "WITH src AS (SELECT s.run_id AS run, r.started, fk_shown(s.name) AS name,"  # nosec B608
            f" s.count, fk_fault(s.error) AS fault, {seconds} AS seconds,"
            " (s.count IS NOT NULL AND (s.error IS NULL OR s.count != 0)) AS ok"
            f" FROM {book.sources} s JOIN {book.runs} r ON r.id = s.run_id WHERE r.started >= ?),"
            " days AS (SELECT name, fk_day(started) AS day, MAX(ok) AS ok, MAX(seconds) AS seconds,"
            " COALESCE(MAX(CASE WHEN ok THEN run END), MAX(run)) AS run,"
            " COALESCE(MAX(CASE WHEN ok THEN started END), MAX(started)) AS started,"
            " COALESCE(SUM(CASE WHEN ok THEN count END), 0) AS items,"
            " COUNT(DISTINCT CASE WHEN ok THEN run END) AS reads,"
            " MAX(fault) AS fault FROM src WHERE name IS NOT NULL GROUP BY name, 2),"
            " each AS (SELECT name, run, SUM(count) AS latest FROM src WHERE ok GROUP BY name, run)"
            " SELECT days.*, COALESCE(each.latest, 0) AS latest FROM days"
            " LEFT JOIN each ON each.name = days.name AND each.run = days.run ORDER BY day DESC",
            (since,),
        ).fetchall()
        noted = (
            c.execute(
                "SELECT fk_shown(n.name) AS shown, fk_day(r.started) AS day, n.*"  # nosec B608
                f" FROM {book.reads} n JOIN {book.runs} r ON r.id = n.run_id WHERE r.started >= ?",
                (since,),
            ).fetchall()
            if _columns(c, book.reads)
            else []
        )
        # Several rows can be one source. Its list is known only when every one of them gave its own:
        # a part that failed or did not say would only make it look shorter.
        short = (
            {
                (r["shown"], r["run_id"])
                for r in c.execute(
                    f"SELECT fk_shown(s.name) AS shown, s.run_id FROM {book.sources} s"  # nosec B608
                    f" JOIN {book.runs} r ON r.id = s.run_id LEFT JOIN {book.reads} n"
                    " ON n.run_id = s.run_id AND n.name = s.name"
                    " WHERE r.started >= ? AND n.listed IS NULL",
                    (since,),
                )
            }
            if noted
            else set()
        )
        worked: dict[str, set[int]] = {}
        if noted:
            for r in c.execute(
                f"SELECT DISTINCT fk_shown(s.name) AS shown, s.run_id FROM {book.sources} s"  # nosec B608
                f" JOIN {book.reads} n ON n.run_id = s.run_id AND n.name = s.name"
                f" JOIN {book.runs} r ON r.id = s.run_id WHERE r.started >= ?"
                " AND s.count IS NOT NULL AND (s.error IS NULL OR s.count != 0)",
                (since,),
            ):
                worked.setdefault(r["shown"], set()).add(r["run_id"])
    parts: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for r in noted:
        given = json.loads(r["facts"]) if r["sampled"] else {}
        one = dict(r) | {"facts": {fact: (n, r["sampled"]) for fact, n in given.items()}}
        parts.setdefault((r["shown"], r["day"], r["run_id"]), []).append(one)
    kept: dict[tuple[str, str], dict[int, dict[str, Any]]] = {}
    for (shown_as, on, run), its in parts.items():
        known = (shown_as, run) not in short
        kept.setdefault((shown_as, on), {})[run] = _run_of(its, known)
    found: dict[str, list[Day]] = {}
    for r in rows:
        one_day = Day(
            dt.date.fromisoformat(r["day"]),
            r["run"],
            r["started"],
            bool(r["ok"]),
            r["items"] if watch.counts_new else r["latest"],
            seconds=r["seconds"],
            fault=None if r["ok"] else r["fault"],
        )
        its_reads = kept.get((r["name"], r["day"]), {})
        good = [read for run, read in its_reads.items() if run in worked.get(r["name"], ())]
        if r["ok"] and good:
            one_day = replace(one_day, **_day_of(good, len(good) == r["reads"]))
        elif not r["ok"] and (last := its_reads.get(r["run"])):
            one_day = replace(one_day, fault=last["fault"] or one_day.fault)
        found.setdefault(r["name"], []).append(one_day)
    return found


def _now(watch: Watch, days: Mapping[str, Sequence[Day]]) -> list[str]:
    if watch.names is not None:
        return list(dict.fromkeys(watch.names()))
    newest = max((d[0].day for d in days.values()), default=dt.date.min)
    return sorted(n for n, d in days.items() if (newest - d[0].day).days < LATELY)


# ---- judging


def usual(days: Iterable[Day]) -> int | None:
    """How long the source's own list normally is, once there are enough reads to say."""
    listed = [d.listed for d in days if d.listed is not None][:USUAL]
    return round(median(listed)) if len(listed) >= KNOWN else None


def symptom(watch: Watch, name: str, day: Day, normal: Sequence[Day]) -> str:
    """What was wrong on one day, or nothing. ``normal`` are the good days before it."""
    if not day.ok:
        return {**FAULTS, **watch.words(name)}.get(day.fault or "", UNKNOWN)
    size = usual(normal)
    if day.listed is not None and size is not None:
        many = watch.items[1]
        if watch.swings(name):
            if not day.listed and size >= FEW:
                return f"The search found no {many} instead of about {size:,}"
        elif size - day.listed >= DROP and day.listed * 2 < size:
            noun = watch.items[0] if day.listed == 1 else many
            return f"It lists {day.listed:,} {noun} instead of about {size:,}"
    if day.tried >= FEW and day.skipped >= day.tried / 2:
        return f"{day.skipped:,} of the {day.tried:,} {watch.items[1]} tried could not be read"
    return "The read stopped early, so some of it was missed" if day.cut else ""


def diagnose(watch: Watch, name: str, days: Sequence[Day]) -> tuple[list[str], list[Day]]:
    """What was wrong on each day, and the days that show what is normal, both newest first."""
    wrong: list[str] = []
    normal: list[Day] = []
    for day in reversed(days):
        wrong.insert(0, symptom(watch, name, day, normal))
        spell = len(list(takewhile(bool, wrong)))
        # A list that has stayed short for a month is the new normal.
        if day.ok and (not spell or spell > USUAL):
            normal.insert(0, day)
    return wrong, normal


def _lacks(day: Day, fact: str) -> bool:
    given, looked_at = day.facts[fact]
    return given < GONE * looked_at


def _share(days: Iterable[Day], fact: str) -> tuple[int, int]:
    """How many entries gave a fact over several days, and how many were looked at."""
    counts = [d.facts[fact] for d in days]
    return sum(given for given, _ in counts), sum(looked_at for _, looked_at in counts)


def lost(watch: Watch, days: Sequence[Day], held: Sequence[Gone] = ()) -> list[Gone]:
    """The facts most entries gave until lately. ``held`` is what was found before."""
    found, was = [], {g.what: g for g in held}
    sampled = [d for d in days if d.facts]
    for fact, words in watch.facts.items():
        looked = [d for d in sampled if fact in d.facts]
        if not looked or looked[0] is not sampled[0]:
            continue  # the app does not look for it here now
        if old := was.get(fact):
            if all(_lacks(d, fact) for d in looked if d.day.isoformat() > old.since):
                found.append(old)
                continue
        gone = 0  # each day by itself: one large bad read says nothing about the days before it
        while gone < len(looked) and _lacks(looked[gone], fact):
            gone += 1
        if gone < DAYS or _share(looked[:gone], fact)[1] < SAMPLE:
            continue
        before = looked[gone:][:USUAL]
        given, known = _share(before, fact)
        # A source that never says keeps its own low level, and so never counts as losing it.
        if known >= SAMPLE * 2 and given >= MOST * known:
            text = f"Most of its {watch.items[1]} no longer give {words}"
            found.append(Gone(fact, text, before[0].day.isoformat()))
    return found


def quiet(watch: Watch, days: Sequence[Day], held: Sequence[Gone] = ()) -> list[Gone]:
    """Whether new things have stopped for far longer than this source's own pace explains."""
    days = [d for d in days if d.ok]
    listed = any(d.fresh is not None for d in days)
    if not listed and not watch.counts_new:
        return []
    # The first reads find all there already was, and a long backlog can take more than a day.
    days = days if listed else days[:-DAYS]
    new = [
        (d.day, d.fresh if listed else d.items) for d in days if d.fresh is not None or not listed
    ]
    still = list(takewhile(lambda d: not d[1], new))
    before = new[len(still) :]
    if not still:
        return []
    if old := [g for g in held if not g.what]:
        if not before or before[0][0].isoformat() <= old[0].since:
            return old
    if not before:
        return []
    long = (still[0][0] - before[0][0]).days
    span = (before[0][0] - before[-1][0]).days + 1
    pace = sum(n or 0 for _, n in before) / span
    given = [day for day, n in before if n]
    gap = max(((a - b).days for a, b in zip(given, given[1:])), default=0)
    if span < QUIET or long < max(QUIET, 2 * gap) or pace * long < MISSED:
        return []
    weekly = max(1, round(pace * 7))
    what = f"had no new {watch.items[1]}" if listed else "given nothing"
    text = f"It has {what} instead of about {weekly:,} a week"
    return [Gone("", text, before[0][0].isoformat())]


def judge(watch: Watch, name: str, days: Sequence[Day], held: Sequence[Gone] = ()) -> Health:
    """One source by itself, before asking whether others failed with it. ``held`` is what it was
    last found to have stopped giving."""
    if not days:
        return Health(name, "new")
    wrong, normal = diagnose(watch, name, days)
    down = not days[0].ok
    # A day it was read badly is not a day it failed, nor the other way round: each has its length.
    bad = [d.ok != down and bool(words) for d, words in zip(days, wrong)]
    text, long = wrong[0], len(list(takewhile(bool, bad)))
    since = days[long - 1].day if 0 < long < len(days) else None
    # A failed read says nothing about what the source had stopped giving.
    gone = list(held) if down else lost(watch, days, held) + quiet(watch, days, held)
    if gone and not down and long < DAYS:
        text, long = gone[0].text, gone[0].days(days[0].day)
    if gone:  # until all of it is back, it is the same trouble
        since = dt.date.fromisoformat(min(g.since for g in gone)) + dt.timedelta(days=1)
    size = usual(normal)
    if size is None and not any(d.listed is not None for d in days) and len(normal) >= KNOWN:
        size = round(median(d.items for d in normal[:USUAL]))
    return Health(
        name,
        "ok" if not text else "down" if down and long >= DAYS else "check",
        text,
        long if text else 0,
        down,
        since,
        worked=next((d.started for d in days if d.ok), None),
        newest=next((d.day for d in days if d.fresh), None),
        usual=size,
        last=days[0],
        gone=tuple(gone),
    )


def _outage(need: str, members: Iterable[str], days: Mapping[str, Sequence[Day]]) -> Outage | None:
    tried: dict[dt.date, set[str]] = {}
    broken: dict[dt.date, set[str]] = {}
    for name in members:
        for day in days.get(name, ()):
            tried.setdefault(day.day, set()).add(name)
            # The app's own fault says nothing about the service.
            if not day.ok and day.fault != "app":
                broken.setdefault(day.day, set()).add(name)

    def together(day: dt.date) -> bool:
        return len(broken.get(day, ())) >= max(3, len(tried[day]) * 2 / 3)

    bad = list(takewhile(together, sorted(tried, reverse=True)))
    if not bad:
        return None
    since = bad[-1] if len(bad) < len(tried) else None
    return Outage(need, len(bad), tuple(sorted(broken[bad[0]])), len(tried[bad[0]]), since)


_KEPT: dict[tuple, tuple[Watch, tuple, tuple[list[Health], list[Outage]]]] = {}


def survey(db: DB, watch: Watch, tz: str) -> tuple[list[Health], list[Outage]]:
    """Every source, the ones that need attention first, and any shared service that is down.

    A ledger can hold a hundred thousand rows and ``/metrics`` asks every minute, so the answer is
    kept until the newest run has changed or the day has."""
    book = watch.ledger
    newest = db.one(
        f"SELECT r.id, r.status, COUNT(s.name), TOTAL(s.count), COUNT(s.error)"  # nosec B608
        f" FROM {book.runs} r LEFT JOIN {book.sources} s ON s.run_id = r.id"
        f" WHERE r.id = (SELECT MAX(id) FROM {book.runs}) GROUP BY r.id"
    )
    today = runs.parse(runs.now()).astimezone(ZoneInfo(tz)).date()
    names = tuple(watch.names()) if watch.names else ()
    if watch.naming:  # a name can change in the database between two runs
        shown = watch.naming()
        rows = db.all(f"SELECT DISTINCT name FROM {book.sources}")  # nosec B608
        names += tuple(f"{r['name']}={shown(r['name'])}" for r in rows)
    stamp = (tuple(newest) if newest else (), today, names)
    place = (str(db.path), book.prefix, tz)
    if (kept := _KEPT.get(place)) and kept[0] is watch and kept[1] == stamp:
        return kept[2]
    held = {name: [Gone(**g) for g in gone] for name, gone in db.get(_held(book), {}).items()}
    answer = _survey(watch, history(db, watch, tz), held)
    _KEPT[place] = (watch, stamp, answer)
    return answer


def _held(book: runs.Ledger) -> str:
    return f"fk_sources_gone:{book.sources}"


def _survey(
    watch: Watch,
    days: Mapping[str, Sequence[Day]],
    held: Mapping[str, Sequence[Gone]] | None = None,
) -> tuple[list[Health], list[Outage]]:
    needs = watch.needs() if watch.needs else {}
    names = _now(watch, days)  # one no longer read says nothing about today
    shared = [
        o for need, all_ in needs.items() if (o := _outage(need, set(all_) & set(names), days))
    ]
    found = []
    shared_by = Counter(map(slug, names))
    for name in names:
        health = judge(watch, name, days.get(name, ()), (held or {}).get(name, ()))
        for out in shared:
            if name in out.down:
                lasted = out.days >= SHARED or health.days >= DAYS
                state = "down" if lasted else "check"
                health = replace(health, state=state, text=out.text, need=out.name)
        key = slug(name)
        if shared_by[key] > 1:  # names that differ only in their marks
            key += f"-{fingerprint(name, short=True)}"
        found.append(replace(health, key=key))
    order = list(STATES)
    return sorted(found, key=lambda h: (order.index(h.state), h.name.lower())), shared


# ---- the alert


def _last_read(health: Health, tz: str) -> str:
    if not health.worked:
        return f"No good read in the last {HISTORY} days."
    day = runs.parse(health.worked).astimezone(ZoneInfo(tz)).date()
    return f"Last good read: {day:%a} {day.day} {day:%b}."


def messages(
    found: Sequence[Health], shared: Sequence[Outage], told: Collection[str], tz: str
) -> list[tuple[str, str, list[str]]]:
    """The alerts to send: a title, a body and the sources or services each one tells of."""
    ready = []
    for out in shared:
        if out.days >= SHARED and out.name not in told:
            named = ", ".join(out.down[: notify.NAMED])
            body = (
                f"{out.sentence} They are {named}. No more alerts about it until they work again."
            )
            ready.append((f"Problem: {out.name} may be down", body, [out.name]))
    new = [h for h in found if h.text and h.days >= DAYS and not h.need and h.name not in told]
    if len(new) == 1:
        one = new[0]
        what = f"has failed for {one.days} days" if one.failed else "needs a look"
        # The title already says how long a failure has lasted.
        said = f"{one.text}. {_last_read(one, tz)}" if one.failed else one.sentence
        body = f"{said} No more alerts about it until it has recovered."
        ready.append((f"Problem: {one.name} {what}", body, [one.name]))
    elif new:
        lines: list[str] = []
        for health in new[: notify.NAMED]:
            line = f"{health.name}: {health.sentence}"
            if sum(map(len, lines)) + len(line) > 800:  # what fits in an alert
                break
            lines.append(line)
        if len(new) > len(lines):
            lines.append(f"And {len(new) - len(lines)} more.")
        lines.append("No more alerts about each until it has recovered.")
        title = f"Problem: {len(new)} sources need a look"
        ready.append((title, "\n".join(lines), [h.name for h in new]))
    return ready


def tell(
    db: DB, common: Common | None, watch: Watch, *, path: str = "/runs", open: str | None = None
) -> list[str]:  # pylint: disable=redefined-builtin
    """One quiet alert for each new problem, then none about it until it has recovered. An alert
    that reached nobody is sent again at the next run. ``runs.finish`` makes this call when it is
    given ``sources=``, in place of ``notify.failing``. With ``common`` None it sends nothing and
    only forgets what has recovered. Returns ``notify.send``'s answers; never raises."""
    book = watch.ledger
    key = f"fk_sources_told:{book.sources}"
    try:
        tz = common.timezone if common else "UTC"
        found, shared = survey(db, watch, tz)
        judged = {h.name for h in found} | set(watch.needs() if watch.needs else ())
        today = runs.parse(runs.now()).astimezone(ZoneInfo(tz)).date()
        oldest = (today - dt.timedelta(days=HISTORY)).isoformat()
        # One no run has tried lately is not judged, which is not a recovery: what is known of it
        # waits until it is tried again, or is older than anything it could be judged by.
        gone = {
            name: lost_
            for name, lost_ in db.get(_held(book), {}).items()
            if name not in judged and max(g["since"] for g in lost_) >= oldest
        }
        db.put(_held(book), gone | {h.name: [vars(g) for g in h.gone] for h in found if h.gone})
        began = {h.name: h.since for h in found if h.text} | {o.name: o.since for o in shared}
        before = db.get(key, None)
        if before is None:  # the first time: what ``notify.failing`` told of is not told again
            before = db.get(f"fk_failing_told:{book.sources}", {})
        # Trouble that began after the alert is new, whether or not anybody looked in between: the
        # run that saw it work may have been a quiet one, or have crashed.
        told = {
            name: day[:10]
            for name, day in before.items()
            if (name not in judged and day[:10] >= oldest)
            or (name in began and not (began[name] and str(began[name]) > day[:10]))
        }
        answers = []
        for title, body, about in messages(found, shared, told, tz) if common else ():
            assert common is not None  # nosec B101: for the type checker, the loop is empty without
            answer = notify.send(
                common.apprise_urls,
                title,
                body,
                common.link(f"{path}/sources"),
                "Open the sources",
                notify.QUIET,
                db=db,
                common=common,
                open=open,
            )
            answers.append(str(answer))
            if answer == "sent" or getattr(answer, "took", False):
                told |= dict.fromkeys(about, today.isoformat())
        db.put(key, told)
        return answers
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Sources not judged: %s", type(e).__name__)
        return [f"failed: {type(e).__name__}"]


# ---- what the pages, the phone and the dashboards show


def totals(found: Iterable[Health]) -> dict[str, int]:
    count = dict.fromkeys(STATES, 0)
    for health in found:
        count[health.state] += 1
    return count


def headline(found: Sequence[Health]) -> tuple[str, str]:
    """The whole list in a few words, with a tone: "1 not working, 2 need a look"."""
    count = totals(found)
    said = [f"{count['down']} not working"] if count["down"] else []
    if count["check"]:
        said.append(f"{count['check']} {'needs' if count['check'] == 1 else 'need'} a look")
    if said:
        return ", ".join(said), "bad" if count["down"] else "warn"
    if count["ok"]:
        return ("All working" if not count["new"] else f"{count['ok']} working"), "ok"
    return "None read yet", "plain"


def find(
    db: DB, watch: Watch, tz: str, key: str
) -> tuple[Health, list[tuple[Day, str]], str] | None:
    """One source with each of its days and what was wrong on it, and the service it needs."""
    health = next((h for h in survey(db, watch, tz)[0] if h.key == key), None)
    if health is None:
        return None
    days = history(db, watch, tz).get(health.name, [])
    needs = watch.needs() if watch.needs else {}
    need = next((n for n, members in needs.items() if health.name in members), "")
    return health, list(zip(days, diagnose(watch, health.name, days)[0], strict=True)), need


def lines(
    watch: Watch, health: Health, days: Iterable[Day], need: str
) -> list[dict[str, str | None]]:
    """What a source's page says about it, each with a ``value`` or a time ``at``, for the page
    and the phone alike."""

    def line(label: str, value: str | None, at: str | None = None) -> dict[str, str | None]:
        return {"label": label, "value": value, "at": at}

    days = list(days)
    listed = any(d.listed is not None for d in days)
    noun = watch.items
    out = [
        line("Last good read", None if health.worked else "Not lately", health.worked),
        line(
            "Normally lists" if listed else "Normally a day" if watch.counts_new else "Normally",
            "Not known yet" if health.usual is None else runs.count(health.usual, noun),
        ),
    ]
    if listed:
        new = health.newest
        out.append(line(f"Last new {noun[0]}", f"{new.day} {new:%b %Y}" if new else "Not known"))
    if need:
        out.append(line("Needs", need))
    for words, percent in shares(watch, days):
        out.append(line(f"Gives {words}", f"{percent}% of the {noun[1]} read"))
    return out


def shares(watch: Watch, days: Iterable[Day]) -> list[tuple[str, int]]:
    """How often its entries give each fact, in percent."""
    days, out = list(days), []
    for fact, words in watch.facts.items():
        if lately := [d for d in days if fact in d.facts][:USUAL]:
            given, looked_at = _share(lately, fact)
            out.append((words, round(100 * given / looked_at)))
    return out
