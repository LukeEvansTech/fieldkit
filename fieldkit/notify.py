"""Alerts through Apprise. An alert can carry one link, which Pushover shows as a button.

``send`` also keeps the alert in ``fk_notifications`` once the attempt is over: the history
``GET /api/v1/notifications`` and ``pages.notifications_page`` show. It keeps it in the ``db``
it is given, or in the one the app's phone routes read (``history_in``)."""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import sqlite3
import urllib.parse
from typing import TYPE_CHECKING, Any, Callable
from zoneinfo import ZoneInfo

from .db import add_column, columns

if TYPE_CHECKING:
    from .config import Common
    from .db import DB
    from .runs import Ledger

log = logging.getLogger(__name__)


QUIET, NORMAL, HIGH = -1, 0, 1  # Pushover: no sound; the default; bypasses quiet hours

KEEP = 1000  # alerts kept in the history; older ones are dropped as new ones arrive
STATES = {"sent": ("Sent", "ok"), "failed": ("Failed", "bad")}  # status: (word, tone)
SCHEMA = """
CREATE TABLE IF NOT EXISTS fk_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sent TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    open TEXT,
    link TEXT,
    status TEXT NOT NULL,
    priority INTEGER DEFAULT 0
);
"""

_HISTORY: dict[str, Any] = {}  # "db": where a send given no db keeps its alert


def history_in(db: Any) -> None:
    """Make ``db`` (a database, a function returning one, or None for none) the history of
    every ``send`` in this process that is given no ``db``. ``api.mount`` and ``api.errors``
    call it with the database the phone's route reads, so an app's alerts are kept without a
    line of its own. A send in another process (a command run by hand) still needs ``db=``."""
    _HISTORY["db"] = db


def _history_db() -> DB | None:
    try:
        db = _HISTORY.get("db")
        return db() if callable(db) else db
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Alert history not opened: %s", type(e).__name__)
        return None


def compose(what: str, subject: str, facts: list[str], thing: str = "") -> tuple[str, str, str]:
    """The title, body and button label of an alert in the shared shape (DESIGN.md, Pushover):
    '{what}: {subject}', the facts joined by ' · ', and 'Open {thing}'. Pass them to `send`."""
    body = " · ".join(f.strip() for f in facts if f and f.strip())
    return f"{what}: {subject}", body, f"Open {thing}" if thing else "Open"


def _for_pushover(url: str, link: str, link_title: str, priority: int) -> str:
    """Pushover shows a supplementary URL as a button and takes a priority; other channels get
    the link in the body and ignore the priority."""
    if not url.startswith(("pover://", "pushover://")):
        return url
    quote = urllib.parse.quote
    # Apprise decodes the supplementary URL twice and everything else once, so the link is
    # quoted twice or its own escapes (%2F, %26) would not survive.
    extra = [f"url={quote(quote(link, safe=''), safe='')}", f"url_title={quote(link_title)}"]
    extra = extra if link else []
    if priority != NORMAL:
        extra.append(f"priority={priority}")
    if not extra:
        return url
    return url + ("&" if "?" in url else "?") + "&".join(extra)


class _Answer(str):
    """``send``'s answer, which also knows whether the alert arrived anywhere (``_send``)."""

    took = False


def send(
    urls: str,
    title: str,
    body: str,
    link: str = "",
    link_title: str = "Open",
    priority: int = NORMAL,
    *,
    db: DB | None = None,
    common: Common | None = None,
    open: str | None = None,  # pylint: disable=redefined-builtin
    collapse: str | None = None,
) -> str:
    """'sent', 'off' (no channels configured) or 'failed: <reason>'. The channel URLs hold credentials and
    are never logged or returned here. Keep the root logger at INFO or above: at DEBUG the
    HTTP libraries underneath log request URLs, which for some services carry the token.
    A refusal is 'failed: a channel refused the message', followed when the channel said why by
    its words in brackets ('... error=400.'), with every value of the channel URLs taken out.

    Given ``db`` and ``common``, the same alert also goes to the phone app (``push.send``, with
    ``open`` as the in-app path and ``collapse`` to replace its earlier alert of the same value)
    after the channels. With a channel configured the answer is the channels' alone: a push
    that fails or is off changes nothing here. With none, the phone is the only way out, so the
    answer is "sent" when a phone took it and "failed: push" when there was one and none did.

    ``db`` is the one given or, without it, the one ``history_in`` named (the app's own, once
    its phone routes are mounted). With a ``db``, the alert is kept in the history after the attempt: "sent" when this answer
    is "sent" or any phone took it, else "failed". With several channels one refusal is a
    failure, as it is in the answer the app marks its own ledger by. An alert with no channel and no phone to go
    to was never a notification and is not kept. A ``link`` that is a bare path (what
    ``Common.link`` gives with no public address set) goes nowhere from an alert and is left
    out."""
    result, took = _send(urls, title, body, link, link_title, priority, db, common, open, collapse)
    answer = _Answer(result)
    answer.took = took
    return answer


def _send(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    urls: str,
    title: str,
    body: str,
    link: str,
    link_title: str,
    priority: int,
    db: DB | None,
    common: Common | None,
    opens: str | None,
    collapse: str | None,
) -> tuple[str, bool]:
    """``send``'s answer, and whether the alert arrived anywhere: a phone may have taken it
    when the channels, whose answer it is, did not."""
    if link.startswith("/"):
        link = ""
    result = _apprise(urls, title, body, link, link_title, priority)
    if db is None:
        db = _history_db()
    pushed: list = []
    tried = False  # whether there was a phone to send to, even if the push never left
    if db is not None and common is not None and common.push_on:
        try:
            from . import push  # pylint: disable=import-outside-toplevel  # push imports us

            pushed = push.send(
                db, common, title, body, open=opens, priority=priority, collapse=collapse
            )
            # push.send answers [] for no phone and for a push that could not be made (a bad
            # signing key, the extra missing): with a phone registered, that is a failure.
            tried = bool(pushed or db.all("SELECT 1 FROM fk_devices LIMIT 1"))
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("Push not sent: %s", type(e).__name__)
    if result == "off" and tried:
        result = "sent" if any(r.status == 200 for r in pushed) else "failed: push"
    took = result == "sent" or any(r.status == 200 for r in pushed)
    if db is not None and (result != "off" or tried):
        record_attempt(db, title, body, took, link=link, opens=opens, priority=priority)
    return result, took


def record_attempt(
    db: DB,
    title: str,
    body: str,
    took: bool,
    *,
    link: str,
    opens: str | None,
    priority: int = NORMAL,
) -> None:
    """Record one attempt when all its channels succeeded or a phone accepted it."""
    keep(db, title, body, "sent" if took else "failed", link=link, open=opens, priority=priority)


_CRASHED: dict[tuple[str, str], str] = {}  # marks the database could not keep, cleared ones too


def _crash_mark(db: DB, noun: str, day: str) -> None:
    """Keep the day a crash was last told, or clear it with ``""``. A database that cannot be
    written may be why the run crashes, so the day is then kept in this process."""
    key = f"fk_crashed_told:{noun}"
    own = (str(getattr(db, "path", "")), key)
    _CRASHED.pop(own, None)
    try:
        told = db.get(key, "")
    except Exception:  # pylint: disable=broad-exception-caught
        told = None  # not known, so written all the same
    try:
        if told != day:
            db.put(key, day)
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Crash mark not kept: %s", type(e).__name__)
        _CRASHED[own] = day


def crashed(  # pylint: disable=too-many-arguments
    db: DB,
    common: Common,
    error: BaseException,
    noun: str = "sweep",
    *,
    path: str = "/runs",
    open: str | None = None,  # pylint: disable=redefined-builtin
) -> str:
    """The alert an app sends at once when its run crashed: "Problem: the sweep crashed",
    with the error's type as the body (never its message, which may quote a page, an address
    or a key), a link to the runs and one collapse id, so a run that keeps crashing replaces
    its alert on the phone. Call it in the run's ``except``, before ``runs.finish(...,
    status="failed")``, so a write that fails cannot silence it; the cluster's alert on the age of the last success is the net under
    it. ``open`` is where the phone goes on a tap, for an app whose phone app has such a place;
    without it the alert opens the app.

    A run that keeps crashing, on whatever error, is told once and then at most once a day (UTC),
    quietly, as "Problem: the sweep is still crashing", until a good run with the same ``noun``
    (``failed`` with ``why`` empty, which ``runs.finish`` calls). An alert that arrived nowhere is
    tried again at the next crash. Returns ``send``'s answer, or "off" when the day's alert has
    gone, and never raises."""
    from . import runs  # pylint: disable=import-outside-toplevel

    key, day = f"fk_crashed_told:{noun}", runs.now()[:10]
    told = _CRASHED.get((str(getattr(db, "path", "")), key))
    try:
        told = db.get(key, "") if told is None else told
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Crash mark not read: %s", type(e).__name__)
    if told == day:
        return "off"
    result = send(
        common.apprise_urls,
        f"Problem: the {noun} {'is still crashing' if told else 'crashed'}",
        type(error).__name__,
        common.link(path),
        "Open the runs",
        db=db,
        common=common,
        open=open,
        collapse=f"{noun.replace(' ', '-')}-crashed",
        priority=QUIET if told else NORMAL,
    )
    if getattr(result, "took", result == "sent"):
        _crash_mark(db, noun, day)
    return result


def failed(  # pylint: disable=too-many-arguments
    db: DB,
    common: Common | None,
    why: str,
    noun: str = "sweep",
    *,
    path: str = "/runs",
    open: str | None = None,  # pylint: disable=redefined-builtin
    service: str | None = None,
    stopped: str | None = "",
) -> str:
    """The alert for a run that ended as failed without raising (a source refused every
    request): "Problem: the sweep failed", quiet, with ``why`` in plain words. Never an
    exception's message: it may quote a page, an address or a key.

    One alert for a run of failures: the next goes only after a good run, which is this call
    with ``why`` empty, and which ends a streak of crashes too. An alert that arrived nowhere is tried again at the next failure; one
    a phone took is not, whatever the channels said. The mark is per ``noun``, so an app with two kinds of run gives each its own.

    ``service`` names what every such run reads, for an app with a run (and a ``noun``) per
    search: when it is down they all fail, and one alert stands for all of them. After an alert
    with a ``service``, a failed run given the same one is silent until a run given it has
    worked; a run still failing then is told once under its own ``noun``. Nothing here can tell
    an outage from one search's own failure, so give ``service`` to every good run but only to
    a failure the service could be behind (nothing could be read): a failure with the search's
    own reason goes without it, and then neither holds the others back nor is held back by
    them. The name is shown in the alert, so write it as it reads ("Reddit"). ``common`` None sends
    nothing (a run told to be quiet); a good run still clears the mark. ``runs.finish`` makes
    this call when it is given ``common=``.

    ``stopped`` is for a run that worked but was cut short (a source's daily limit): leave
    ``why`` empty, since it is a good run, and give the app's own sentence for what it still
    did. It sends "Problem: the sweep stopped early", quiet, with that sentence, once until a
    run given neither ``why`` nor ``stopped`` (one that got to its end); a failed run between
    them changes nothing, and nor does ``stopped=None``, which is for a good run that did not
    read every source. Plain words only, as for ``why``.

    Returns ``send``'s answer, or "off" when there was nothing to send, and never raises."""
    from . import runs  # pylint: disable=import-outside-toplevel,cyclic-import

    # The lock belongs to the file descriptor, so it also works across processes and a
    # crash releases it. No SQLite transaction is open during network delivery.
    # One lock for the runs of a service: two often fail at the same moment, and the second
    # must see whether the first one's alert went out.
    key = hashlib.sha256((service or noun).encode()).hexdigest()
    try:
        with runs.only(db, name=f"alert-{key}", wait=30) as mine:
            if not mine:
                return "failed: alert busy"
            result = _failed(db, common, why, noun, path, open, service)
            if why or stopped is None:
                return result
            return _stopped(db, common, stopped, noun, path, open)
    except OSError as exc:
        log.warning("Alert lock unavailable: %s", type(exc).__name__)
        return "failed: alert lock"


def _failed(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    db: DB,
    common: Common | None,
    why: str,
    noun: str,
    path: str,
    opens: str | None,
    service: str | None,
) -> str:
    if not why:
        _crash_mark(db, noun, "")
    told: dict[str, bool | None] = {f"fk_failed_told:{noun}": None}
    if service:
        told[f"fk_failed_service:{service}"] = None
    for key in told:
        try:
            told[key] = bool(db.get(key, False))
        except Exception as e:  # pylint: disable=broad-exception-caught
            # Not known: a second alert is better than none, and a good run still clears.
            log.warning("Failed-run mark not read: %s", type(e).__name__)
    result = "off"
    if why:
        if any(told.values()) or common is None:
            return result
        result = send(
            common.apprise_urls,
            f"Problem: the {noun} failed",
            f"Reason: {why.rstrip('.')[:500]}. "
            + (
                f"No more alerts for runs that read {service} until one of them has worked."
                if service
                else f"No more alerts about this until a {noun} has worked."
            ),
            common.link(path),
            "Open the runs",
            QUIET,
            db=db,
            common=common,
            open=opens,
            collapse=f"{noun.replace(' ', '-')}-failed",
        )
        if not getattr(result, "took", result == "sent"):
            return result
    for key, was in told.items():
        if was != bool(why):
            try:
                db.put(key, bool(why))
            except Exception as e:  # pylint: disable=broad-exception-caught
                log.warning("Failed-run mark not kept: %s", type(e).__name__)
    return result


def _stopped(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    db: DB, common: Common | None, stopped: str, noun: str, path: str, opens: str | None
) -> str:
    key, told, result = f"fk_stopped_told:{noun}", None, "off"
    try:
        told = bool(db.get(key, False))
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Stopped-run mark not read: %s", type(e).__name__)  # then told again
    if stopped:
        if told or common is None:
            return result
        result = send(
            common.apprise_urls,
            f"Problem: the {noun} stopped early",
            f"{stopped.rstrip('.')[:500]}. "
            f"No more alerts about this until a {noun} gets to its end.",
            common.link(path),
            "Open the runs",
            QUIET,
            db=db,
            common=common,
            open=opens,
            collapse=f"{noun.replace(' ', '-')}-failed",
        )
        if not getattr(result, "took", result == "sent"):
            return result
    if told != bool(stopped):
        try:
            db.put(key, bool(stopped))
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("Stopped-run mark not kept: %s", type(e).__name__)
    return result


FAILING_DAYS = 3  # days a source must fail before its alert
NAMED = 10  # sources named in one alert; the rest are a number


def failing(  # pylint: disable=too-many-arguments
    db: DB,
    common: Common | None,
    run_id: int,
    ledger: Ledger | None = None,
    *,
    path: str = "/runs",
    open: str | None = None,  # pylint: disable=redefined-builtin
    shown: Callable[[str], str | None] | None = None,
) -> str:
    """One quiet alert for the sources that failed in run ``run_id`` and have now failed on three
    days with no good read between: "Problem: Sample Shop has failed for 3 days". Sources that
    get there in the same run share it. ``runs.finish`` makes this call when it is given
    ``common=``; an app with its own run table makes it once the run and its sources are written
    (not for a failed run that read nothing, when that has an alert of its own), with the ``ledger`` (``runs.Ledger(prefix=...)``) over its tables or views.

    Days are calendar days in the app's timezone. A day counts when the source was tried and
    never worked on it, so one that is switched off or not due adds nothing. A count above 0
    beside an error is a source that worked in part, which is not a failed one.

    ``shown`` turns a ledger row's name into the one to show, or into None for a row that is not
    a source (a stage of the run), which is then left out. Rows given the same name are one
    source, which worked in a run when any of them did: the searches of one site. So two sources
    that share a title need names that differ.

    Each source is told once, then not until it has worked and failed for three days again. Both
    are read from the ledger, so a good read in a run that crashed later, or was told to be
    quiet, counts too. An alert that arrived nowhere is tried again the next time the source fails;
    one a phone took is not, whatever the channels said. ``common`` None sends nothing. The alert never
    quotes a source's error, which may hold an address. Returns ``send``'s answer, or "off" when
    there was nothing to send, and never raises."""
    if common is None:
        return "off"
    from . import runs  # pylint: disable=import-outside-toplevel

    book = ledger or runs.Ledger()
    key = f"fk_failing_told:{book.sources}"
    try:
        days: dict[str, set[dt.date]] = {}
        worked: dict[str, str] = {}
        stamp = ""
        zone = ZoneInfo(common.timezone)
        # Without it, as before: an app's own ``failures`` may not take the argument.
        rows = book.failures(db, run_id, shown) if shown else book.failures(db, run_id)
        for r in rows:
            days.setdefault(r["name"], set()).add(runs.parse(r["started"]).astimezone(zone).date())
            worked[r["name"]] = r["worked"] or ""
            stamp = max(stamp, r["started"])
        for name, ok in worked.items():  # the rest of a day it worked on is not a failed day
            if ok:
                days[name].discard(runs.parse(ok).astimezone(zone).date())
        told = db.get(key, {})  # source: when the run that told of it started
        new = {
            n: len(d)
            for n, d in sorted(days.items())
            if len(d) >= FAILING_DAYS and told.get(n, "") <= worked[n]
        }
        if not new:
            return "off"
        least = min(new.values())
        if len(new) == 1:
            title = f"Problem: {next(iter(new))} has failed for {least} days"
            body = "No more alerts about it until it has worked again."
        else:
            more = " or more" if max(new.values()) > least else ""
            title = f"Problem: {len(new)} sources have failed for {least} days{more}"
            named = list(new)[:NAMED]
            while len(", ".join(named)) > 800 and len(named) > 1:  # what fits in an alert
                named.pop()
            rest = f" and {len(new) - len(named)} more" if len(new) > len(named) else ""
            body = f"{', '.join(named)}{rest}. No more alerts about each until it has worked again."
        result, took = _send(
            common.apprise_urls,
            title,
            body,
            common.link(path),
            "Open the runs",
            QUIET,
            db,
            common,
            open,
            None,  # no collapse: a later alert is about other sources
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Failing sources not told: %s", type(e).__name__)
        return f"failed: {type(e).__name__}"
    # shortcut: with several channels one refusal counts as none arriving, so the others get the
    # alert again; give each channel its own answer when an app has more than one.
    if took:
        try:
            db.put(key, told | dict.fromkeys(new, stamp))
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("Failing-sources mark not kept: %s", type(e).__name__)
    return result


def phones(db: Any) -> dict[str, Any]:
    """For a page: how many phones are registered and when Apple last accepted a real alert
    for any of them (``accepted``, in the history's time form, or None). Never raises."""
    try:
        from . import push, runs  # pylint: disable=import-outside-toplevel

        rows = push.phones(db)
        last = max((r["last_accepted"] for r in rows if r["last_accepted"]), default=None)
        at = (
            dt.datetime.fromtimestamp(last, dt.timezone.utc).strftime(runs.FORMAT) if last else None
        )
        return {"count": len(rows), "accepted": at}
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Phones not read: %s", type(e).__name__)
        return {"count": 0, "accepted": None}


def keep(
    db: DB,
    title: str,
    body: str,
    result: str,
    *,
    link: str = "",
    open: str | None = None,  # pylint: disable=redefined-builtin
    common: Common | None = None,
    priority: int | None = None,
) -> None:
    """Keep in the history something the app sent another way (its mail): ``result`` is that
    send's answer, and "off" keeps nothing. Call it after the send. Never raises. ``priority``
    is an alert's; None says this was a mail, which no phone showed.

    With ``common``, a mail that failed also sends the ``failed`` alert, "Problem: the mail
    failed", once until a mail has gone out. Leave it out in an app whose run ends as failed
    when its mail did not go: ``runs.finish`` tells that one."""
    if result == "off":
        return
    try:
        _keep(db, title, body, open, link, "sent" if result == "sent" else "failed", priority)
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Alert not kept in the history: %s", type(e).__name__)
    if common is not None:
        why = "" if result == "sent" else result.removeprefix("failed: ")
        failed(db, common, why, "mail")


def _table(c: sqlite3.Connection) -> None:
    c.executescript(SCHEMA)
    if "priority" not in columns(c, "fk_notifications"):  # a history from before v0.91.0
        c.execute("BEGIN IMMEDIATE")  # two threads may both get here: the second waits, then looks
        add_column(c, "fk_notifications", "priority", "INTEGER DEFAULT 0")


def _keep(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    db: DB,
    title: str,
    body: str,
    opens: str | None,
    link: str,
    status: str,
    priority: int | None,
) -> None:
    from . import runs  # pylint: disable=import-outside-toplevel

    with db.tx() as c:
        _table(c)
        c.execute(
            "INSERT INTO fk_notifications (sent, title, body, open, link, status, priority)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (runs.now(), title, body, opens, link or None, status, priority),
        )
        c.execute(
            "DELETE FROM fk_notifications WHERE id <= (SELECT MAX(id) FROM fk_notifications) - ?",
            (KEEP,),
        )


def history(db: DB, limit: int, offset: int = 0) -> tuple[list, int]:
    """Kept alerts, newest first, and how many there are in all."""
    with db.tx() as c:
        _table(c)
        total = c.execute("SELECT COUNT(*) FROM fk_notifications").fetchone()[0]
        rows = c.execute(
            "SELECT * FROM fk_notifications ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
    return rows, total


REFUSED = "failed: a channel refused the message"


class _Said(logging.Handler):
    """Keeps what one send's channels warned of, for that send alone."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.said: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.said.append(record.getMessage())
        except Exception:  # pylint: disable=broad-exception-caught
            pass  # a warning that cannot be formatted is no reason


def _values(url: str) -> set[str]:
    """Every value a channel URL holds, as written and decoded. The URL is split while still
    encoded, so a password written ``Ab%26Cd`` stays one value and is hidden whole as ``Ab&Cd``."""
    raw = [p for p in re.split(r"[/@:?&=#]", url.partition("://")[2]) if p]
    return {f(p) for p in raw for f in (str, urllib.parse.unquote, urllib.parse.unquote_plus)}


def _reason(said: list[str], values: set[str]) -> str:
    """The channels' warnings with every value of their URLs, and anything shaped like a URL,
    taken out. A short value (``priority=1``) is taken out of the status too: a mangled reason
    is the price of never returning part of a URL."""
    text = "; ".join(said)
    if values:
        hide = "|".join(re.escape(v) for v in sorted(values, key=len, reverse=True))
        text = re.sub(hide, "***", text)  # one pass, longest first: never a fragment
    text = re.sub(r"\S*://\S*", "***", text)
    return " ".join(text.split())[:300]


def _apprise(urls: str, title: str, body: str, link: str, link_title: str, priority: int) -> str:
    targets = [u.strip() for u in urls.split(",") if u.strip()]
    if not targets:
        return "off"
    try:
        import apprise

        # Apprise logs a rejected channel's URL, and request payloads, with the credentials in
        # them. The result string below is the record of what happened.
        logging.getLogger("apprise").setLevel(logging.CRITICAL)

        # Why a channel refused is only in what its plugin logs. Each send gives its plugins a
        # logger made here, in no registry and with no parent: no other handler or send sees it.
        ours = logging.Logger("fieldkit.notify.send", logging.WARNING)
        heard = _Said()
        ours.addHandler(heard)
        values: set[str] = set()
        a = apprise.Apprise()
        for u in targets:
            plugin = apprise.Apprise.instantiate(_for_pushover(u, link, link_title, priority))
            if not plugin or not a.add(plugin):
                return "failed: a channel URL was rejected"
            plugin.logger = ours
            values |= _values(u)
        room = 1000 - (len(link) + 1 if link else 0)
        text = f"{body[:room]}\n{link}" if link else body[:1000]
        if a.notify(title=title[:250], body=text):
            return "sent"
        why = _reason(heard.said, values)
        return f"{REFUSED} ({why})" if why else REFUSED
    except Exception as e:  # pylint: disable=broad-exception-caught
        return f"failed: {type(e).__name__}"


def channel_result(
    url: str, title: str, body: str, link: str, link_title: str, priority: int
) -> str:
    """One channel's receipt for delivery.deliver. An exception cannot prove refusal."""
    result = _apprise(url, title, body, link, link_title, priority)
    if result in ("sent", "off"):
        return result
    if result.startswith(REFUSED) or result == "failed: a channel URL was rejected":
        return "failed"
    return "unknown"
