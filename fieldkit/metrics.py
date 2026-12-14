"""``/health`` and ``/metrics`` for a collector app.

``/health`` says the process is up, which stays true while every sweep fails. The alert that
matters reads ``<app>_last_success_timestamp_seconds`` from ``/metrics``: the finish time of the
last sweep that delivered, by the app's own definition of delivered.

``/metrics`` also carries the metrics every app has under one name, ``fieldkit_*`` (``shared``),
so one dashboard and one alert rule read every app; the scrape's own labels tell the apps apart.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from . import clients, runs

log = logging.getLogger(__name__)


def _name(app: str) -> str:
    name = re.sub(r"[^a-z0-9_]", "_", app.lower())
    if not name or name[0].isdigit():
        raise ValueError(f"not a metric prefix: {app!r}")
    return name


_LABEL = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
Labels = Mapping[str, str]


@dataclass(frozen=True)
class Family:
    """A metric with labelled series: ``Family([({"library": "film"}, 3), ...], help="...")``.

    ``samples`` pairs a label mapping with a value; an empty mapping is an unlabelled series.
    ``kind`` is ``gauge`` or ``counter``. Pass a plain number instead where one series will do."""

    samples: Sequence[tuple[Labels, float]]
    kind: str = "gauge"
    help: str = ""


def _number(value: float) -> str:
    """15 significant digits (``%g`` would turn a timestamp into ``1.7642e+09``)."""
    value = float(value)
    if not math.isfinite(value):  # Prometheus's spelling, so one bad value cannot fail a scrape
        return "NaN" if math.isnan(value) else ("+Inf" if value > 0 else "-Inf")
    return f"{value:.15g}"


def _escape(value: str) -> str:
    """A label value in Prometheus text: backslash, double quote and newline are escaped."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _series(metric: str, labels: Labels, value: float) -> str:
    for key in labels:
        if not _LABEL.fullmatch(key) or key.startswith("__"):
            raise ValueError(f"not a label name: {key!r}")
    tag = ",".join(f'{k}="{_escape(str(v))}"' for k, v in labels.items())
    return f"{metric}{{{tag}}} {_number(value)}" if tag else f"{metric} {_number(value)}"


def _family(metric: str, value: float | Family, helped: str = "") -> list[str]:
    fam = value if isinstance(value, Family) else Family([({}, value)])
    if fam.kind not in ("gauge", "counter"):
        raise ValueError(f"not a metric type: {fam.kind!r}")
    text = (helped or fam.help).replace("\\", "\\\\").replace("\n", "\\n")
    lines = [f"# HELP {metric} {text}"] if text else []
    lines.append(f"# TYPE {metric} {fam.kind}")
    return lines + [_series(metric, labels, v) for labels, v in fam.samples]


def render(
    app: str,
    last_success: float | Family | None,
    gauges: Mapping[str, float | Family] | None = None,
    what: str = "",
    last_success_name: str = "last_success_timestamp_seconds",
) -> str:
    """Prometheus text: the last-success gauge, then ``<app>_<name>`` for each of ``gauges``.

    A value is a number or a ``Family`` of labelled series. ``last_success_name`` renames the
    first one (the ``<app>_`` prefix is still added) for an app whose alert already reads another
    name. ``last_success=None`` leaves the gauge out, for an app with no scheduled work."""
    p = _name(app)
    lines = []
    if last_success is not None:
        if not isinstance(last_success, Family) and math.isfinite(last_success):
            last_success = round(last_success)  # a whole second, as always
        own = last_success.help if isinstance(last_success, Family) else ""
        helped = what or own or "Finish time of the last sweep that delivered."
        lines = _family(f"{p}_{_name(last_success_name)}", last_success, helped)
    for key, value in (gauges or {}).items():
        lines += _family(f"{p}_{_name(key)}", value)
    return "\n".join(lines) + "\n"


def interval(schedule: str, tz: str = "UTC", now: dt.datetime | None = None) -> float:
    """The longer, in seconds, of a cron line's wait that has just ended and the one going on
    now. It is what "late" is measured against, so ``*/30 * * * 1-5`` answers half an hour in
    the week, and the whole weekend while it lasts and until Monday's first run has had its
    turn. A wait still to come never counts: it would excuse a failure today."""
    from zoneinfo import ZoneInfo  # pylint: disable=import-outside-toplevel

    from croniter import croniter  # pylint: disable=import-outside-toplevel

    # shortcut: a rule on this alone clears over a long gap (a weekend) though nothing has
    # succeeded, add a metric for when the last run was due once a schedule has such gaps.
    zone = ZoneInfo(tz)
    base = now.astimezone(zone) if now else dt.datetime.now(zone)
    # a second on, by the clock that has no repeated hour
    after = (base.astimezone(dt.timezone.utc) + dt.timedelta(seconds=1)).astimezone(zone)
    at: list[float] = []
    for back, turns in ((True, 2), (False, 3)):
        # its own walk each way; a run due this very second is one that has been
        times = croniter(schedule, after if back else base)
        try:  # two back, then on to the next (further, for a schedule yet to start)
            while len(at) < turns:
                at.append(times.get_prev(float) if back else times.get_next(float))
        except ValueError:
            pass  # a schedule that starts or ends: the waits it has
    at.sort()
    return max(b - a for a, b in zip(at, at[1:]))


def _ledger(
    db: Any,
    ledger: runs.Ledger,
    lock: str | tuple[str, ...],
    alive: Callable[[Any], bool] | None = None,
    where: str = "",
) -> dict[str, float | Family]:
    if alive:  # runs that take no lock: a row marked running that the app says is going
        going = db.all(f"SELECT * FROM {ledger.runs} WHERE status = 'running'")  # nosec B608
        held = any(alive(row) for row in going)
    else:
        held = any(runs.busy(db, name) for name in ((lock,) if isinstance(lock, str) else lock))
    also = f" AND ({where})" if where else ""
    out: dict[str, float | Family] = {
        "run_in_progress": Family([({}, float(held))], help="1 while a run is going.")
    }
    # shortcut: an interrupted run is stamped at its start (the ledger sets finished = started),
    # keep the time it was found out once a rule needs that to the minute.
    broke = db.all(
        f"SELECT status, MAX(finished) AS at FROM {ledger.runs}"  # nosec B608
        f" WHERE status IN ('failed', 'interrupted') AND finished IS NOT NULL{also}"
        " GROUP BY status"
    )
    if broke:
        out["run_last_failure_timestamp_seconds"] = Family(
            [({"status": r["status"]}, runs.parse(r["at"]).timestamp()) for r in broke],
            help="The newest run that failed, and that was interrupted.",
        )
    last = db.one(
        f"SELECT * FROM {ledger.runs} WHERE finished IS NOT NULL{also}"  # nosec B608
        " ORDER BY id DESC LIMIT 1"
    )
    if not last:
        return out
    began, ended = runs.parse(last["started"]), runs.parse(last["finished"])
    sources = db.all(
        f"SELECT count, error FROM {ledger.sources} WHERE run_id = ?", last["id"]  # nosec B608
    )
    failed = sum(1 for s in sources if s["error"] is not None or s["count"] is None)
    out |= {
        "run_last_started_timestamp_seconds": began.timestamp(),
        "run_last_finished_timestamp_seconds": ended.timestamp(),
        "run_last_duration_seconds": (ended - began).total_seconds(),
        "run_last_status": Family(
            [({"status": last["status"]}, 1)], help="The last finished run, by its status."
        ),
        "run_last_items": last["listings"],
        "run_last_sources": len(sources),
        "run_last_sources_failed": failed,
    }
    return out


def _alerts(db: Any) -> dict[str, float | Family]:
    rows = db.all("SELECT status, MAX(sent) AS sent FROM fk_notifications GROUP BY status")
    stamps = [({"status": r["status"]}, runs.parse(r["sent"]).timestamp()) for r in rows]
    return {
        "notification_last_timestamp_seconds": Family(
            stamps, help="When the newest alert of each outcome (sent, failed) was sent."
        )
    }


def _phones(db: Any) -> dict[str, float | Family]:
    found: dict[str, float | Family] = {
        "phones_registered": db.one("SELECT COUNT(*) AS n FROM fk_devices")["n"]
    }
    try:  # a table made before the column has no such time yet
        last = db.one("SELECT MAX(last_accepted) AS t FROM fk_devices")["t"]
    except Exception:  # pylint: disable=broad-exception-caught
        last = None
    if last is not None:
        found["phone_last_accepted_timestamp_seconds"] = round(last)
    return found


def shared(  # pylint: disable=too-many-arguments
    app: str,
    version: str,
    last_success: float | Family | None = None,
    *,
    db: Any = None,
    ledger: runs.Ledger | None = None,
    schedule: str = "",
    tz: str = "UTC",
    lock: str | tuple[str, ...] = runs.SWEEP,
    alive: Callable[[Any], bool] | None = None,
    where: str = "",
    ledgers: Mapping[str, runs.Ledger | tuple[runs.Ledger, str | tuple[str, ...]]] | None = None,
) -> str:
    """Prometheus text of the metrics every app has under one name, ``fieldkit_*``, for the one
    dashboard and the one alert rule that read every app. ``mount`` adds it; an app that writes
    its own ``/metrics`` appends it.

    Always: ``fieldkit_build_info{app,version}``. Given ``last_success`` (the app's own, whatever
    its own gauge is called): ``fieldkit_last_success_timestamp_seconds``. Given ``schedule``, a
    cron line in ``tz``: ``fieldkit_schedule_interval_seconds`` (``interval``). Given ``db`` (the
    database or a function returning it), read from what fieldkit already keeps there, each
    left out while its table does not exist: the last finished run of ``ledger`` (started,
    finished, duration, status, items, sources and sources failed), the newest run that failed
    and that was interrupted (``fieldkit_run_last_failure_timestamp_seconds{status}``, there
    whether or not the app's own alert left) and whether one is going
    (``lock`` is the name its runs take with ``runs.only``, or several: any held counts;
    ``alive(row)`` instead, for runs that take no lock, says whether a row marked running is,
    as for ``api.mount``). ``where`` is a SQL condition written in the app's code, never from a
    request, that narrows which run is the last (``"status != 'skipped'"``). ``ledgers`` names
    an app's other ledgers, ``{"edition": runs.Ledger("edition_")}`` or, with the lock its runs
    take, ``{"edition": (runs.Ledger("edition_"), "edition")}``: each adds the same
    ``fieldkit_run_*`` series with ``ledger="edition"``, beside the main ledger's unlabelled ones;
    the newest alert of each outcome; the phones registered. Nothing here fails a scrape: a
    part that cannot be read is logged by its exception's type and left out."""
    found: dict[str, float | Family] = {
        "build_info": Family(
            [({"app": app, "version": version}, 1)], help="The app and the version it runs."
        )
    }
    if last_success is not None:
        if not isinstance(last_success, Family) and math.isfinite(last_success):
            last_success = round(last_success)
        found["last_success_timestamp_seconds"] = last_success
    parts: list[Callable[[], dict[str, float | Family]]] = []
    if schedule:
        parts.append(lambda: {"schedule_interval_seconds": interval(schedule, tz)})
    if db is not None:

        def live() -> Any:
            return db() if callable(db) else db

        def books() -> dict[str, float | Family]:
            out: dict[str, float | Family] = {}
            try:  # a main ledger that cannot be read does not cost the others theirs
                out = _ledger(live(), ledger or runs.Ledger(), lock, alive, where)
            except Exception as e:  # pylint: disable=broad-exception-caught
                if not ledgers:
                    raise
                if "no such table" not in str(e):
                    log.warning("The main ledger's metrics were left out: %s", type(e).__name__)
            for name, book in (ledgers or {}).items():  # the same series, labelled ledger=name
                its, held = book if isinstance(book, tuple) else (book, lock)
                try:  # one ledger that cannot be read costs its own series, not the others'
                    read = _ledger(live(), its, held)
                except Exception as e:  # pylint: disable=broad-exception-caught
                    log.warning("The %s ledger's metrics were left out: %s", name, type(e).__name__)
                    continue
                for key, value in read.items():
                    one = value if isinstance(value, Family) else Family([({}, value)])
                    main = out.get(key, Family([], help=one.help))
                    main = main if isinstance(main, Family) else Family([({}, main)])
                    more = [({**labels, "ledger": name}, v) for labels, v in one.samples]
                    out[key] = Family([*main.samples, *more], main.kind, main.help or one.help)
            return out

        parts += [
            books,
            lambda: _alerts(live()),
            lambda: _phones(live()),
        ]
    for part in parts:
        try:
            found |= part()
        except Exception as e:  # pylint: disable=broad-exception-caught
            if "no such table" not in str(e):  # an app that has no ledger, alerts or phones
                log.warning("A shared metric was left out: %s", type(e).__name__)
    lines: list[str] = []
    for key, value in found.items():
        lines += _family(f"fieldkit_{key}", value)
    return "\n".join(lines) + "\n"


def health(version: str) -> dict:
    return {"ok": True, "version": version}


def mount(
    app,
    name: str,
    version: str,
    last_success: Callable[[], float | Family] | None,
    gauges: Callable[[], Mapping[str, float | Family]] | None = None,
    what: str = "",
    last_success_name: str = "last_success_timestamp_seconds",
    *,
    db: Any = None,
    ledger: runs.Ledger | None = None,
    schedule: str = "",
    tz: str = "UTC",
    lock: str | tuple[str, ...] = runs.SWEEP,
    alive: Callable[[Any], bool] | None = None,
    where: str = "",
    ledgers: Mapping[str, runs.Ledger | tuple[runs.Ledger, str | tuple[str, ...]]] | None = None,
) -> None:
    """Add ``GET /health`` and ``GET /metrics`` to a FastAPI app. ``last_success=None`` is an
    app with no scheduled work: no last-success gauge. ``/metrics`` also carries
    ``clients.gauges()``; the app's own gauge wins a clash of names. After the app's own come
    the ``fieldkit_*`` metrics every app shares (``shared``): pass ``db``, ``schedule`` and
    ``tz`` (and ``ledger`` for a prefixed one, ``lock`` for runs that take another lock than
    ``sweep``, ``alive`` for runs that take none, ``where`` to choose the last run, ``ledgers`` for an
    app's other ledgers) for all of them."""
    from fastapi.responses import PlainTextResponse  # pylint: disable=import-outside-toplevel

    @app.get("/health")
    def _health() -> dict:
        return health(version)

    @app.get("/metrics", response_class=PlainTextResponse)
    def _metrics() -> str:
        done = last_success() if last_success else None
        merged = {**clients.gauges(), **(gauges() if gauges else {})}
        own = render(name, done, merged, what, last_success_name)
        return own + shared(
            name,
            version,
            done,
            db=db,
            ledger=ledger,
            schedule=schedule,
            tz=tz,
            lock=lock,
            alive=alive,
            where=where,
            ledgers=ledgers,
        )
