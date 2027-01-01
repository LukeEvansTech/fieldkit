"""The run ledger: one row per sweep, one row per source it tried.

Include ``SCHEMA`` in the app's schema; add the app's own counters with ``db.add_column``.
A source that failed has ``count`` NULL and an ``error``; a source that read nothing it should
have is a failure, not a zero. ``last_success`` is what the last-success gauge reports.

An app that already has a table called ``runs`` keeps the ledger beside it with
``ledger = runs.Ledger(prefix="fk_")``, which has these same functions over ``fk_runs`` and
``fk_run_sources``.
"""

from __future__ import annotations

import datetime as dt
import errno
import fcntl
import functools
import logging
import os
import re
import threading
import time
from contextlib import AbstractContextManager, contextmanager
from typing import TYPE_CHECKING, Any, Callable, Iterator

from . import scheduler, traces
from .db import DB

if TYPE_CHECKING:
    from .config import Common
    from .health import Watch

log = logging.getLogger(__name__)

FORMAT = "%Y-%m-%d %H:%M:%S"
# A sweep counts only when it read something.
DELIVERED = "status IN ('success', 'partial') AND listings > 0"

LONGEST = 3600.0  # seconds a scheduled run waits for the lock, at most
EVERY = 5.0  # seconds between its tries

# The words for a run, one place for the pages and the phone. A tone is one of
# the three status colours, or "plain".
ITEMS = ("listing", "listings")
STATES = {
    "running": ("Running", "plain"),
    "success": ("Succeeded", "ok"),
    "partial": ("Partial", "warn"),
    "failed": ("Failed", "bad"),
    "interrupted": ("Interrupted", "bad"),
}


def state(status: str) -> tuple[str, str]:
    """A run status as its word and tone; a status an app added itself is its own word, plain."""
    return STATES.get(status, (status.capitalize(), "plain"))


def count(n: int, items: tuple[str, str] = ITEMS) -> str:
    """``1 listing``, ``6,907 listings``: ``items`` is the app's noun, singular and plural."""
    return f"{n:,} {items[0] if n == 1 else items[1]}"


def summary(run: Any, sources: list[Any], items: tuple[str, str] = ITEMS) -> str | None:
    """One sentence on what a finished run read; None while it runs. ``run`` has ``status`` and
    ``listings``; ``sources`` are its source rows."""
    if run["status"] == "running":
        return None
    if run["status"] == "interrupted":
        return "Stopped before it finished."
    text = f"{count(run['listings'], items)} read"
    failed = sum(1 for s in sources if s["error"] is not None or s["count"] is None)
    cut = sum(1 for s in sources if s["partial"])
    if failed:
        text += (
            f", {failed} of {len(sources)} {'source' if len(sources) == 1 else 'sources'} failed"
        )
    if cut:
        text += f", {cut} cut short"
    return text + "."


_SCHEMA = """
CREATE TABLE IF NOT EXISTS {runs} (
    id INTEGER PRIMARY KEY,
    started TEXT NOT NULL,
    finished TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    trigger TEXT NOT NULL DEFAULT 'schedule',
    listings INTEGER NOT NULL DEFAULT 0,
    alerts TEXT NOT NULL DEFAULT '',
    error TEXT
);
CREATE TABLE IF NOT EXISTS {sources} (
    run_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    count INTEGER,
    error TEXT,
    seconds REAL NOT NULL DEFAULT 0,
    partial INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, name)
);
CREATE TABLE IF NOT EXISTS {reads} (
    run_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    fault TEXT,
    listed INTEGER,
    fresh INTEGER,
    tried INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    cut INTEGER NOT NULL DEFAULT 0,
    sampled INTEGER NOT NULL DEFAULT 0,
    facts TEXT NOT NULL DEFAULT '{{}}',
    PRIMARY KEY (run_id, name)
);
"""


def now() -> str:
    """UTC, in the form SQLite's own date functions read."""
    return dt.datetime.now(dt.timezone.utc).strftime(FORMAT)


def parse(stamp: str) -> dt.datetime:
    return dt.datetime.strptime(stamp, FORMAT).replace(tzinfo=dt.timezone.utc)


SWEEP = "sweep"
_LOCK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_POLL = 0.05  # seconds between tries while waiting for a lock
_GRACE = 0.05  # a probe holds the lock for microseconds; a sweep starting then tries once more


class _Claim:
    """The lock one ``begin`` waits for, and whether its own worker holds it now."""

    def __init__(self, path: str) -> None:
        self.path = os.path.realpath(path)
        self.held = False


_worker = threading.local()  # .claim, only on a thread ``begin`` started


def _lock_path(db: DB, name: str) -> str:
    if not _LOCK_NAME.fullmatch(name):
        raise ValueError(f"not a lock name: {name!r}")
    # The default keeps the file name every release has used, so an old app and a new one
    # still exclude each other during a rollout.
    return f"{db.path}.lock" if name == SWEEP else f"{db.path}.{name}.lock"


def _try(f, flags: int) -> bool:
    try:
        fcntl.flock(f, flags | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
            return False
        raise OSError(exc.errno, "Cannot acquire the run lock") from None
    return True


@contextmanager
def _hold(db: DB, name: str, wait: float, mark: Callable[[DB], None] | None) -> Iterator[bool]:
    path = _lock_path(db, name)
    with open(path, "a", encoding="ascii") as f:
        deadline = time.monotonic() + wait
        retried = False
        while not _try(f, fcntl.LOCK_EX):
            left = deadline - time.monotonic()
            if left <= 0 and retried:
                yield False
                return
            retried = True
            time.sleep(_POLL if left > _POLL else max(left, _GRACE))
        claim: _Claim | None = getattr(_worker, "claim", None)
        if claim and claim.path != os.path.realpath(path):
            claim = None  # another lock than the one ``begin`` was asked about
        if claim:
            claim.held = True
        try:
            if mark and name == SWEEP:
                mark(db)
            yield True
        finally:
            if claim:
                claim.held = False


def busy(db: DB, name: str = SWEEP) -> bool:
    """Whether someone holds the lock now, without keeping it: for a page that says "sweep
    running". It is a reading, not a reservation: the answer can be stale as you act on it.

    True means the lock was held when asked (never a false alarm from another probe). False means
    it was free then; a sweep can start a moment later. The probe takes the lock for microseconds,
    so a sweep starting in that instant is let in by ``only``'s second try, not turned away."""
    with open(_lock_path(db, name), "a", encoding="ascii") as f:
        return not _try(f, fcntl.LOCK_SH)


def _why(rows: list[Any]) -> str:
    """Why a run with these sources failed, for its alert. Never a source's own error: an app may
    have stored an exception's message there, with an address or a key in it."""
    if not rows:
        return "nothing was read"
    down = sum(1 for r in rows if r["error"] is not None or r["count"] is None)
    if not down:
        return "the run gave none"  # every source was read: the app said "failed", with no error
    return f"{down} of its {len(rows)} sources failed" if len(rows) > 1 else "its one source failed"


def _read_any(rows: list[Any], shown: Callable[[str], str | None] | None) -> bool:
    """Whether any source of a run was read, in whole or in part."""
    try:
        return any(
            (r["count"] or (r["error"] is None and r["count"] is not None))
            and (shown is None or shown(r["name"]))
            for r in rows
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Sources not named: %s", type(e).__name__)  # the app's own function
        return False


class Ledger:
    """The ledger's functions over tables named ``<prefix>runs`` and ``<prefix>run_sources``.

    The module's own functions are ``Ledger()``, with no prefix. The columns keep their names,
    so a ``where`` for ``last_success`` is written as it would be for the plain ledger. The
    lock files belong to the database, not the tables, so they are the same for every prefix."""

    def __init__(self, prefix: str = "") -> None:
        if prefix and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", prefix):
            raise ValueError(f"not a table prefix: {prefix!r}")
        self.prefix = prefix
        self.runs = f"{prefix}runs"
        self.sources = f"{prefix}run_sources"
        self.reads = f"{prefix}source_reads"  # what health.note and health.fault keep
        self.schema = _SCHEMA.format(runs=self.runs, sources=self.sources, reads=self.reads)

    def mark_interrupted(self, db: DB) -> None:
        """A sweep cut off by a restart never finishes. ``only`` calls this when it is safe to;
        called on its own it also marks a sweep still alive in another process."""
        db.run(
            f"UPDATE {self.runs} SET status = 'interrupted', finished = started"  # nosec B608
            " WHERE status = 'running'"
        )

    def only(self, db: DB, name: str = SWEEP, wait: float = 0.0) -> AbstractContextManager[bool]:
        """Hold this database's sweep lock: ``with runs.only(db) as mine:`` and sweep only when
        ``mine``. False means another thread or process is sweeping. The lock is a file beside the
        database, so it also holds between the server and a command run by hand. Whoever gets it
        knows no sweep is alive, so runs still marked running are marked interrupted.

        ``name`` is a second, independent lock (``<db>.<name>.lock``), for work that must not
        overlap itself but may overlap a sweep, such as a digest; it marks nothing interrupted.
        ``wait`` is how many seconds to keep trying before giving up: with 0 it makes one
        attempt, and one more a moment later in case a ``busy`` probe was holding the file."""
        return _hold(db, name, wait, self.mark_interrupted)

    def last_started(self, db: DB, where: str = "TRUE") -> float:
        """Unix time the last run that was not cut off started, or 0. ``where`` leaves out runs
        that do not stand for a scheduled one (a check of one item), so ``scheduler.missed`` is
        not misled: a fixed SQL condition on the runs table (never user input)."""
        row = db.one(
            f"SELECT started FROM {self.runs}"  # nosec B608
            f" WHERE status NOT IN ('running', 'interrupted') AND ({where}) ORDER BY id DESC LIMIT 1"
        )
        return parse(row["started"]).timestamp() if row else 0.0

    def checkpoint(
        self, db: DB, name: str, *, scope: tuple[str, str | int] | None = None
    ) -> float | None:
        """Start time of the latest complete, non-empty read of this source, in Unix seconds.

        A partial run can include complete sources. A failed or interrupted run cannot advance
        any checkpoint. Scope by an app's run column (for example, a search ID) when separate
        jobs read the same source. Apply any overlap to the returned time in the caller.
        """
        condition = ""
        values: tuple[str | int, ...] = ()
        if scope is not None:
            column, value = scope
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", column):
                raise ValueError("invalid checkpoint column")
            condition, values = f" AND r.{column} = ?", (value,)
        row = db.one(
            f"SELECT r.started FROM {self.sources} s JOIN {self.runs} r ON r.id = s.run_id "  # nosec B608
            "WHERE s.name = ? AND s.error IS NULL AND s.count > 0 AND s.partial = 0 "
            "AND r.status IN ('success', 'partial')"
            f"{condition} ORDER BY s.run_id DESC LIMIT 1",
            name,
            *values,
        )
        return parse(row["started"]).timestamp() if row else None

    def start(self, db: DB, trigger: str = "schedule") -> int:
        return db.run(f"INSERT INTO {self.runs} (started, trigger) VALUES (?, ?)", now(), trigger)

    def source(
        self,
        db: DB,
        run_id: int,
        name: str,
        count: int | None = None,
        error: str | None = None,
        seconds: float = 0.0,
        partial: bool = False,
    ) -> None:
        db.run(
            f"INSERT OR REPLACE INTO {self.sources}"  # nosec B608
            " (run_id, name, count, error, seconds, partial) VALUES (?, ?, ?, ?, ?, ?)",
            run_id,
            name,
            count,
            error,
            round(seconds, 2),
            int(partial),
        )

    def finish(
        self,
        db: DB,
        run_id: int,
        status: str | None = None,
        alerts: str = "",
        error: str | None = None,
        *,
        common: Common | None = None,
        noun: str = "sweep",
        path: str = "/runs",
        open: str | None = None,  # pylint: disable=redefined-builtin
        shown: Callable[[str], str | None] | None = None,
        service: str | None = None,
        stopped: bool = False,
        sources: Watch | None = None,
    ) -> str:
        """Close the run and return its status.

        Unless given, the status comes from the sources: ``success`` when all read, ``partial``
        when some failed or a read was cut short, ``failed`` when all failed or none ran.
        ``listings`` includes usable items from partial reads.

        With ``common``, a run that ends as failed sends the app's ``notify.failed`` alert, once
        for a run of failures; ``noun``, ``path``, ``open`` and ``service`` go to it. Its reason is ``error``
        or, without one, how many sources failed, so ``error`` must be plain words or an
        exception's type, never its message. It also sends the ``notify.failing`` alert, for a source that
        has failed for three days, unless the run failed with nothing read: the failed run's
        alert covers that one. ``shown`` goes to it: the name to show for a row, or None for one
        that is not a source, which then does not count as something read either (the status is
        not changed by it). Leave ``common`` out for a run told to be quiet, and after
        ``notify.crashed``, which has already said it; give ``noun`` every time, because a
        good run clears the mark either way.

        ``stopped=True`` says a run that ends as partial was cut short (a source's daily
        limit), with ``error`` the sentence for what it still did: ``common`` then sends
        ``notify.failed``'s "stopped early" alert, once until a run ends as success. Without it
        a partial run sends nothing, as when one source of many failed, and does not end the
        streak.

        ``sources``, the app's ``health.Watch``, sends ``health.tell``'s alert in place of
        ``notify.failing``'s: it also finds a source that is read and gives nothing useful, and
        names a service that several need. ``shown`` is then the watch's own."""
        rows = db.all(
            f"SELECT name, count, error, partial FROM {self.sources} WHERE run_id = ?",  # nosec B608
            run_id,
        )
        read = [r for r in rows if r["error"] is None and r["count"] is not None]
        if status is None:
            if error or not read:
                status = "failed"
            else:
                complete = len(read) == len(rows) and not any(r["partial"] for r in read)
                status = "success" if complete else "partial"
        db.run(
            f"UPDATE {self.runs} SET finished = ?, status = ?, listings = ?,"  # nosec B608
            " alerts = ?, error = ? WHERE id = ?",
            now(),
            status,
            sum(r["count"] for r in read),
            alerts,
            error,
            run_id,
        )
        # Only once the run is recorded: a write that raises is a crash, which the app reports.
        why = (error or _why(rows)) if status == "failed" else ""
        if why or status in ("success", "partial"):
            from . import notify  # pylint: disable=import-outside-toplevel,cyclic-import

            # A partial run did not get to its end: only a success ends a stopped-early streak.
            early = None if status == "partial" else ""
            if stopped and status == "partial":
                early = error or "It was cut short"
            notify.failed(
                db, common, why, noun, path=path, open=open, service=service, stopped=early
            )
            shown = sources.named() if sources else shown
            if sources and (status != "failed" or _read_any(rows, shown)):
                from . import health  # pylint: disable=import-outside-toplevel,cyclic-import

                health.tell(db, common, sources, path=path, open=open)
            elif status != "failed" or _read_any(rows, shown):
                notify.failing(db, common, run_id, self, path=path, open=open, shown=shown)
        return status

    def failures(
        self, db: DB, run_id: int, shown: Callable[[str], str | None] | None = None
    ) -> list[Any]:
        """For ``notify.failing``: each source that failed in this run, with every failure it has
        had (``name``, ``started``) since it last ``worked`` (when that run started, or None).
        With ``shown``, by the names it gives: a source worked in a run when any of its rows did."""
        if shown:
            names = functools.cache(lambda name: shown(name) or None)
            with db.tx() as c:
                c.create_function("fk_shown", 1, names)
                return c.execute(
                    "WITH src AS (SELECT s.run_id, r.started, fk_shown(s.name) AS shown,"  # nosec B608
                    " MAX(s.count IS NOT NULL AND (s.error IS NULL OR s.count != 0)) AS ok"
                    f" FROM {self.sources} s JOIN {self.runs} r ON r.id = s.run_id"
                    " GROUP BY s.run_id, 3 HAVING shown IS NOT NULL),"
                    " good AS (SELECT shown, MAX(started) AS worked FROM src WHERE ok GROUP BY shown)"
                    " SELECT src.shown AS name, src.started, good.worked"
                    " FROM src LEFT JOIN good ON good.shown = src.shown"
                    " WHERE NOT src.ok AND (good.worked IS NULL OR src.started > good.worked)"
                    " AND src.shown IN (SELECT shown FROM src WHERE run_id = ? AND NOT ok)",
                    (run_id,),
                ).fetchall()
        bad = "(s.count IS NULL OR (s.error IS NOT NULL AND s.count = 0))"
        both = f"{self.sources} s JOIN {self.runs} r ON r.id = s.run_id"
        return db.all(
            f"SELECT s.name, r.started, w.worked FROM {both}"  # nosec B608
            f" LEFT JOIN (SELECT s.name, MAX(r.started) AS worked FROM {both}"
            f" WHERE NOT {bad} GROUP BY s.name) w ON w.name = s.name"
            f" WHERE {bad} AND (w.worked IS NULL OR r.started > w.worked) AND s.name IN"
            f" (SELECT s.name FROM {self.sources} s WHERE s.run_id = ? AND {bad})",
            run_id,
        )

    def coverage(self, db: DB, run_id: int, items: tuple[str, str] = ITEMS) -> list[str]:
        """One line per source for the app's pages (never a mail): what was read and what failed. ``items`` is
        the app's noun, singular and plural."""
        return [
            line(r, items)
            for r in db.all(
                f"SELECT * FROM {self.sources} WHERE run_id = ? ORDER BY name",  # nosec B608
                run_id,
            )
        ]

    def last_success(self, db: DB, where: str = DELIVERED) -> float:
        """Unix time the last delivering run finished, or 0. ``where`` is the app's own definition
        of delivering, a fixed SQL condition on the runs table (never user input)."""
        row = db.one(
            f"SELECT finished FROM {self.runs} WHERE finished IS NOT NULL"  # nosec B608
            f" AND ({where}) ORDER BY finished DESC LIMIT 1"
        )
        return parse(row["finished"]).timestamp() if row else 0.0

    def latest(
        self, db: DB, delivered: str = DELIVERED, name: str = SWEEP
    ) -> tuple[bool, Any | None]:
        """Whether the newest run is really still going, and the newest run that is not.

        ``(True, the run before it)`` when the newest row says running and the lock ``name`` is
        held; ``(False, the newest run)`` otherwise. The run is None when there is none. A row can
        say running after its process died, and a run is recorded as finished before its lock is
        released, so the row is read again after the lock is asked. A new running row found then
        is going too: its run started after the first read, whatever the lock said.

        The run is its whole row, with ``delivered`` first: 1 when it meets ``delivered``, the
        app's own definition of delivering, a fixed SQL condition on the runs table (never user
        input). A returned run whose ``status`` still says running was cut off; like an
        interrupted one it has never delivered, whatever the condition says.

        ``name`` is the lock these runs take, when it is not the sweep's (see ``busy``). Nothing
        marks a dead run under a named lock, so call ``start`` straight after taking one: until
        then the dead run reads as going. Read this before the app's own rows, so a run finishing
        in between cannot vouch for older ones."""
        query = (
            "SELECT (status NOT IN ('running', 'interrupted')"  # nosec B608
            f" AND ({delivered})) AS delivered, * FROM {self.runs} ORDER BY id DESC LIMIT 2"
        )
        rows = db.all(query)
        going = False
        if rows and rows[0]["status"] == "running":
            newest, held = rows[0]["id"], busy(db, name)
            rows = db.all(query)
            going = bool(rows) and rows[0]["status"] == "running"
            going = going and (held or rows[0]["id"] != newest)
        return going, next(iter(rows[1:] if going else rows), None)


_PLAIN = Ledger()
SCHEMA = _PLAIN.schema
mark_interrupted = _PLAIN.mark_interrupted
only = _PLAIN.only
last_started = _PLAIN.last_started
checkpoint = _PLAIN.checkpoint
start = _PLAIN.start
source = _PLAIN.source
finish = _PLAIN.finish
coverage = _PLAIN.coverage
last_success = _PLAIN.last_success
latest = _PLAIN.latest


def line(source: Any, items: tuple[str, str] = ITEMS, seconds: bool = False) -> str:
    """One source row as a coverage line: ``Hobby Den: ok, 18 listings``, ``Model Yard: FAILED
    (HTTP 503)``. With ``seconds``, how long the source took when it was measured (above 0):
    ``Hobby Den: ok, 18 listings, 12 s``."""
    took = ""
    if seconds and isinstance(source["seconds"], (int, float)) and source["seconds"] > 0:
        from .pages import duration  # pylint: disable=import-outside-toplevel,cyclic-import

        took = f", {duration(source['seconds'], seconds=True)}"
    if source["error"] is not None or source["count"] is None:
        return f"{source['name']}: FAILED ({source['error'] or 'no result'}){took}"
    cut = ", cut short" if source["partial"] else ""
    return f"{source['name']}: ok, {count(source['count'], items)}{cut}{took}"


def begin(
    db: DB,
    job: Callable[[str], bool | str],
    trigger: str = "manual",
    name: str = SWEEP,
    wait: float = 2.0,
) -> bool | str:
    """Start ``job(trigger)`` on a daemon thread and say whether it got going, for "Run now".

    The job takes the lock itself, ``with runs.only(db) as mine:``, and returns False when
    ``mine`` is False (another run holds it); it may return a short code of its own (``"off"``).
    ``begin`` returns True once the job itself is seen holding the lock ``name``; the job's own
    result if it ends first; True if neither within ``wait`` seconds (the thread is still
    starting). A lock someone else holds, a scheduled run or a second "Run now", is never read
    as this job's. A job that raises is logged and reads ``"failed"``; nothing it raises is
    raised here. ``begin`` never takes the lock: the lock is per open file, so a hold here would
    refuse the job's own. Only a lock taken on the job's own thread is seen: a job that takes it
    on another thread or in a child process is answered by its result or by ``wait``."""
    result: list[bool | str] = []
    claim = _Claim(_lock_path(db, name))

    @traces.background
    def work() -> None:
        _worker.claim = claim
        try:
            result.append(job(trigger))
        except Exception:  # pylint: disable=broad-exception-caught
            traces.outcome("error")
            log.exception("%s run crashed", trigger)
            result.append("failed")

    worker = threading.Thread(target=work, name=f"run-{trigger}", daemon=True)
    worker.start()
    deadline = time.monotonic() + wait
    while True:
        if result:
            return result[0]
        if claim.held or time.monotonic() >= deadline:
            return True
        time.sleep(_POLL * 1.5)  # polled, so a job that ends at once gives its own answer


def scheduled(  # pylint: disable=too-many-arguments
    db: DB,
    common: Common,
    expr: str,
    job: Callable[[str], bool | str],
    noun: str = "sweep",
    *,
    path: str = "/runs",
    open: str | None = None,  # pylint: disable=redefined-builtin
) -> bool | str:
    """Run ``job("schedule")``, waiting for the lock when another run holds it, for the job given
    to ``scheduler.start``, which would otherwise lose that run without a word:

        scheduler.start(s.schedule, c.timezone, lambda: runs.scheduled(db, c, s.schedule, job))

    ``job`` is the one ``begin`` takes: it takes the lock itself and returns False, exactly, when
    refused; any other answer ends the wait and is returned. It is tried again every ``EVERY``
    seconds, for ``LONGEST`` or a quarter of the time to the next run on ``expr`` (in
    ``common.timezone``), whichever is shorter. This holds the scheduler's own thread, so no
    second scheduled run queues behind it, and ``Handle.stop`` ends the wait at once.

    Giving up logs an error, calls ``notify.failed`` once (``noun``, ``path`` and ``open`` go to
    it) and returns False. It adds no row to the ledger: that would be newer than the run still
    going, and read as the last one. A job that raises is the scheduler's to log."""
    answer = job("schedule")
    if answer is not False:
        return answer
    now_ = dt.datetime.now(dt.timezone.utc)
    try:
        gap = scheduler.next_time(expr, common.timezone, now_).timestamp() - now_.timestamp()
        wait = min(LONGEST, gap / 4)
    except scheduler.CroniterError:  # this was the schedule's last time
        wait = LONGEST
    me = threading.current_thread()
    # Off the scheduler's thread (a test, a command) nothing can stop the wait.
    pause = me.pause if isinstance(me, scheduler.Handle) else threading.Event().wait
    until = time.monotonic() + wait
    while True:
        if pause(min(EVERY, until - time.monotonic())):  # first: a stop is never a failed run
            log.info("scheduled %s not started: the scheduler was stopped", noun)
            return False
        if time.monotonic() >= until:  # after the pause: a thread that woke late starts nothing
            break
        answer = job("schedule")
        if answer is not False:
            return answer
    from . import notify  # pylint: disable=import-outside-toplevel,cyclic-import
    from .pages import duration  # pylint: disable=import-outside-toplevel,cyclic-import

    why = f"Another {noun} was still running after {duration(wait)}"
    traces.outcome("error")
    log.error("scheduled %s not started: %s", noun, why)
    notify.failed(db, common, why, noun=noun, path=path, open=open)
    return False


def sentence(text: str) -> str:
    """A refusal as a sentence: surrounding space stripped, the first character upper-cased
    and a full stop added. No capital when the first word is not purely letters and
    apostrophes (an identifier: ``role_key``, ``v2``, ``/api``) or already has a capital after
    its first letter (``eBay token expired``); no full stop after ``.``, ``!``, ``?``, ``:``,
    ``…`` or a closing quote or bracket (``"``, ``'``, ``)``, ``]``, ``}``). Nothing else
    changes: ``no such role`` reads ``No such role.``, ``"quoted"`` stays ``"quoted"`` (a
    leading quote or ``/`` has no capital), ``role_key missing`` reads ``role_key missing.``;
    an empty or blank text stays ``""``."""
    text = text.strip()
    if not text:
        return ""
    first = text.split()[0]
    if all(c.isalpha() or c in "'’" for c in first) and not any(c.isupper() for c in first[1:]):
        text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?:…\"')]}" else text + "."
