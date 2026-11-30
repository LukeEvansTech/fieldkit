"""In-process scheduler: one daemon thread per cron expression."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from zoneinfo import ZoneInfo

from croniter import croniter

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


def start(expr: str, tz: str, job, name: str = "sweep") -> threading.Thread:
    if not croniter.is_valid(expr):
        raise ValueError(f"invalid {name} schedule: {expr!r}")
    # Here, not in the thread: an unknown timezone, or an expression with no next time
    # (31 February), must stop the app at start-up instead of leaving it with no sweeps.
    try:
        next_time(expr, tz)
    except Exception as e:
        raise ValueError(f"invalid {name} schedule: {expr!r} in {tz!r}") from e

    def loop() -> None:
        while True:
            at = next_time(expr, tz)
            log.info("next %s at %s", name, at.isoformat())
            # Timestamps, not wall-clock datetimes: across the autumn clock change the next time can
            # read earlier than now in the same zone while being 30 minutes away.
            while (wait := at.timestamp() - time.time()) > 0:
                time.sleep(min(wait, 60))
            try:
                job()
            except Exception:  # pylint: disable=broad-exception-caught
                log.exception("scheduled %s crashed", name)

    t = threading.Thread(target=loop, name=f"scheduler-{name}", daemon=True)
    t.start()
    return t
