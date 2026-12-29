"""In-process scheduler: one daemon thread per cron expression, which ``start`` hands back so an
app can stop it (with its lifespan, or at the end of a test)."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from typing import Callable
from zoneinfo import ZoneInfo

from croniter import CroniterError, croniter

from . import traces

log = logging.getLogger(__name__)


def next_time(expr: str, tz: str, now: dt.datetime | None = None) -> dt.datetime:
    zone = ZoneInfo(tz)
    base = now.astimezone(zone) if now else dt.datetime.now(zone)
    return croniter(expr, base).get_next(dt.datetime)


def missed(expr: str, tz: str, last: float, now: dt.datetime | None = None) -> bool:
    """Whether a scheduled time has passed since ``last``, the unix time the last run that was
    not cut off started (``runs.last_started``). Ask at start-up: a restart just before a sweep,
    or during one, otherwise costs that sweep until the schedule comes round again."""
    zone = ZoneInfo(tz)
    base = now.astimezone(zone) if now else dt.datetime.now(zone)
    try:
        return croniter(expr, base).get_prev(dt.datetime).timestamp() > last
    except ValueError:  # a schedule whose first time is still to come
        return False


def overdue(
    expr: str,
    tz: str,
    last: float,
    *,
    running: bool = False,
    grace: float = 0.0,
    now: dt.datetime | None = None,
) -> bool:
    """Whether a scheduled read is overdue, for a page: ``missed`` for ``last``, the unix time of
    the last success (``runs.last_success``), with two allowances.

    ``running`` says a run is going now (``runs.latest``). It accounts for the first scheduled time
    after ``last``, not for a second. ``grace`` is how many seconds after a scheduled time to wait
    before it counts, for a page read just as a run starts.

    A ``last`` of 0, no success yet, is overdue as soon as the schedule has had a time (with
    ``running``, two). A caller that words "never" differently asks that first."""
    # In UTC: taking seconds from a local time is wrong across a clock change.
    at = now.astimezone(dt.timezone.utc) if now else dt.datetime.now(dt.timezone.utc)
    if running:
        try:
            last = next_time(expr, tz, dt.datetime.fromtimestamp(last, dt.timezone.utc)).timestamp()
        except CroniterError:  # no time after ``last``, or not a schedule: as ``missed`` answers
            return False
    return missed(expr, tz, last, at - dt.timedelta(seconds=grace))


class Handle(threading.Thread):
    """The scheduler's thread. It is a ``Thread`` (daemon, started), so a caller that joined it
    or checked ``is_alive`` still works; ``stop`` is the new part."""

    def __init__(self, expr: str, tz: str, job: Callable[[], object], name: str) -> None:
        super().__init__(name=f"scheduler-{name}", daemon=True)
        self._expr, self._tz, self._job, self._label = expr, tz, job, name
        self._halt = threading.Event()
        self._gate = threading.Lock()  # makes "not stopped, so dispatch" one step against stop()

    def stop(self, timeout: float | None = None) -> None:
        """End the loop. After ``stop`` returns no new job starts: the loop wakes at once and
        exits. A job already running, or one the loop had committed to before this call, is not
        interrupted; pass ``timeout`` to wait up to that long for the thread, and so that job, to
        finish (``is_alive`` says whether it did)."""
        with self._gate:
            self._halt.set()
        if timeout is not None and self is not threading.current_thread() and self.is_alive():
            self.join(timeout)

    def pause(self, seconds: float) -> bool:
        """Wait inside a job on this thread; True as soon as the scheduler is stopped."""
        return self._halt.wait(seconds)

    @property
    def stopped(self) -> bool:
        return self._halt.is_set()

    def run(self) -> None:
        while not self._halt.is_set():
            at = next_time(self._expr, self._tz)
            log.info("next %s at %s", self._label, at.isoformat())
            # Timestamps, not wall-clock datetimes: across the autumn clock change the next time can
            # read earlier than now in the same zone while being 30 minutes away.
            while (wait := at.timestamp() - time.time()) > 0:
                if self._halt.wait(min(wait, 60)):
                    return
            with self._gate:  # the time may have passed while next_time or the log held us up
                if self._halt.is_set():
                    return
            with traces.span("scheduled.run", root=True):
                try:
                    self._job()
                except Exception:  # pylint: disable=broad-exception-caught
                    traces.outcome("error")
                    log.exception("scheduled %s crashed", self._label)


def start(expr: str, tz: str, job: Callable[[], object], name: str = "sweep") -> Handle:
    """Run ``job`` on the cron schedule on a daemon thread; ``.stop()`` on the result ends it."""
    if not croniter.is_valid(expr):
        raise ValueError(f"invalid {name} schedule: {expr!r}")
    # Here, not in the thread: an unknown timezone, or an expression with no next time
    # (31 February), must stop the app at start-up instead of leaving it with no sweeps.
    try:
        next_time(expr, tz)
    except Exception as e:
        raise ValueError(f"invalid {name} schedule: {expr!r} in {tz!r}") from e
    handle = Handle(expr, tz, job, name)
    handle.start()
    return handle
