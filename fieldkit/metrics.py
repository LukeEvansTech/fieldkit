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

from . import __version__, clients, diagnostics
from . import health as sourcing  # ``health`` here answers /health
from . import llm, runs, traffic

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
    sources = db.all(f"SELECT * FROM {ledger.sources} WHERE run_id = ?", last["id"])  # nosec B608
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
    if all("partial" in s.keys() and s["partial"] is not None for s in sources):
        out["run_last_sources_partial"] = sum(1 for s in sources if _outcome(s) == "partial")
    return out


SOURCES = 200  # sources shown for one ledger, the ones tried most recently
SOURCE_DAYS = 7  # a source no run has tried for this long is retired


def _outcome(row: Any) -> str:
    if row["error"] is not None or row["count"] is None:
        return "failed"
    if row["partial"]:
        return "partial"
    return "empty" if row["count"] == 0 else "complete"


def _sources(db: Any, ledger: runs.Ledger) -> dict[str, float | Family]:
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=SOURCE_DAYS)
    rows = db.all(  # with MAX, SQLite reads the other columns from the row that holds it
        f"SELECT s.*, MAX(s.run_id) FROM {ledger.sources} s JOIN {ledger.runs} r"  # nosec B608
        " ON r.id = s.run_id WHERE r.started >= ? GROUP BY s.name"
        " ORDER BY MAX(s.run_id) DESC, s.name LIMIT ?",
        since.strftime(runs.FORMAT),
        SOURCES,
    )
    if not rows:
        return {}
    names = [r["name"] for r in rows]
    worked = {}
    for name in names:  # one at a time, newest first: it stops at the first run that worked
        row = db.one(
            f"SELECT COALESCE(r.finished, r.started) AS at FROM {ledger.sources} s"  # nosec B608
            f" JOIN {ledger.runs} r ON r.id = s.run_id WHERE s.name = ? AND s.count > 0"
            " ORDER BY s.run_id DESC LIMIT 1",
            name,
        )
        if row:
            worked[name] = runs.parse(row["at"]).timestamp()
    out: dict[str, float | Family] = {
        "source_last_read_timestamp_seconds": Family(
            [({"source": n}, worked.get(n, 0)) for n in names],
            help="When each source last gave something (0: never).",
        )
    }
    # An app's ledger view may have measurements for only its newer runs. Check
    # after selecting the latest attempt so an older measurement never stands in.
    outcomes = [r for r in rows if "partial" in r.keys() and r["partial"] is not None]
    if outcomes:
        out["source_last_status"] = Family(
            [({"source": r["name"], "status": _outcome(r)}, 1) for r in outcomes],
            help="Outcome of the latest attempt at each recently tried source.",
        )
    timed = [r for r in rows if "seconds" in r.keys() and r["seconds"] is not None]
    if timed:
        out["source_last_duration_seconds"] = Family(
            [({"source": r["name"]}, r["seconds"]) for r in timed],
            help="How long the newest try at each source took.",
        )
    return out


def _watched(db: Any, watch: sourcing.Watch, tz: str) -> dict[str, float | Family]:
    """Whether each source works, for every source the app reads: the names are the app's own."""
    found = sourcing.survey(db, watch, tz)[0][:SOURCES]

    def family(pick: Callable[[sourcing.Health], float | None], helped: str) -> Family:
        values = [({"source": one.name}, pick(one)) for one in found]
        return Family([(labels, v) for labels, v in values if v is not None], help=helped)

    return {
        "source_state": Family(
            [({"source": one.name, "state": one.state}, 1) for one in found],
            help="Whether each source works: ok, check, down or new.",
        ),
        "source_wrong_days": family(lambda h: h.days, "Days in a row with the present problem."),
        "source_latest_items": family(
            lambda h: h.last.size if h.last and h.last.ok else None,
            "What the source listed, or gave, on its latest day.",
        ),
        "source_normal_items": family(lambda h: h.usual, "What it normally lists, or gives a day."),
        "source_last_good_timestamp_seconds": family(
            lambda h: runs.parse(h.worked).timestamp() if h.worked else 0,
            "When the last run that read each source began (0: not lately).",
        ),
    }


def _alerts(db: Any) -> dict[str, float | Family]:
    rows = db.all("SELECT status, MAX(sent) AS sent FROM fk_notifications GROUP BY status")
    stamps = [({"status": r["status"]}, runs.parse(r["sent"]).timestamp()) for r in rows]
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    day = {"sent": 0, "failed": 0} | {
        r["status"]: r["n"]
        for r in db.all(
            "SELECT status, COUNT(*) AS n FROM fk_notifications WHERE sent >= ? GROUP BY status",
            since.strftime(runs.FORMAT),
        )
    }
    return {
        "notification_last_timestamp_seconds": Family(
            stamps, help="When the newest alert of each outcome (sent, failed) was sent."
        ),
        "notifications_last_day": Family(
            [({"status": s}, n) for s, n in day.items()],
            help="Alerts in the last 24 hours, by outcome.",
        ),
    }


def _models(db: Any) -> dict[str, float | Family]:
    used = llm.totals(db)
    if not used:
        return {}
    return {
        "model_calls_total": Family(
            [
                ({"model": m, "outcome": o}, u.get(o, 0))
                for m, u in used.items()
                for o in llm.OUTCOMES
            ],
            kind="counter",
            help="Calls to each model, by outcome.",
        ),
        "model_spend_usd_total": Family(
            [({"model": m}, u.get("cost", 0)) for m, u in used.items()],
            kind="counter",
            help="What each model has cost, in US dollars, as the proxy priced it.",
        ),
    }


def _diagnostics(db: Any) -> dict[str, float | Family]:
    rows = db.all(
        "SELECT kind, version, build, os, COUNT(*) AS n FROM fk_diagnostics"
        " GROUP BY kind, version, build, os ORDER BY MAX(rowid) DESC LIMIT ?",
        diagnostics.CAP,
    )
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    cutoff = since.strftime(runs.FORMAT)
    recent = {
        r["kind"]: r["n"]
        for r in db.all(
            "SELECT kind, COUNT(*) AS n FROM fk_diagnostics WHERE received >= ? GROUP BY kind",
            cutoff,
        )
    }
    out: dict[str, float | Family] = {
        "phone_diagnostics_last_day": Family(
            [({"kind": kind}, recent.get(kind, 0)) for kind in diagnostics.KINDS],
            help="Reports received in the last 24 hours, by kind.",
        ),
        "phone_diagnostics_total": Family(
            [({k: r[k] for k in ("kind", "version", "build", "os")}, r["n"]) for r in rows],
            kind="counter",
            help="Crashes and hangs the phone app reported, by version, build and iOS version.",
        ),
    }

    if recent.get("hang") and db.one(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fk_hang_durations'"
    ):
        longest = db.one(
            "SELECT MAX(ms) AS ms FROM fk_hang_durations JOIN fk_diagnostics USING(id)"
            " WHERE received >= ? AND kind = 'hang'",
            cutoff,
        )["ms"]
        if longest is not None:
            out["phone_longest_hang_last_day_seconds"] = Family(
                [({}, longest / 1000)], help="Longest measured hang reported in the last 24 hours."
            )
    return out


def _response_times() -> list[str]:
    rows = traffic.durations()
    if not rows:
        return []
    name = "fieldkit_http_response_start_seconds"
    lines = [
        f"# HELP {name} Time from entering the app to starting an HTTP response, by client.",
        f"# TYPE {name} histogram",
    ]
    for client, (counts, seconds) in rows.items():
        for bound, n in zip(traffic.BOUNDS, counts, strict=True):
            lines.append(_series(name + "_bucket", {"client": client, "le": _number(bound)}, n))
        lines.append(_series(name + "_sum", {"client": client}, seconds))
        lines.append(_series(name + "_count", {"client": client}, counts[-1]))
    return lines


def _apns(db: Any) -> dict[str, float | Family]:
    # Start at zero even before the first real alert. Do not create tables on a scrape.
    if not db.one("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fk_devices'"):
        return {}
    totals = {}
    if db.one("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fk_apns_attempts'"):
        totals = {
            r["outcome"]: r["total"] for r in db.all("SELECT outcome, total FROM fk_apns_attempts")
        }
    outcomes = ("accepted", "retired", "refused", "transport_error")
    return {
        "apns_attempts_total": Family(
            [({"outcome": key}, totals.get(key, 0)) for key in outcomes],
            kind="counter",
            help="Real APNs requests per device, including those without an answer.",
        )
    }


def _phones(db: Any) -> dict[str, float | Family]:
    found: dict[str, float | Family] = {
        "phones_registered": db.one("SELECT COUNT(*) AS n FROM fk_devices")["n"]
    }
    try:  # a table made before the column has no such time yet
        last = db.one("SELECT MAX(last_accepted) AS t FROM fk_devices")["t"]
    except Exception as e:  # pylint: disable=broad-exception-caught
        if "no such column" not in str(e):
            log.warning("When a phone last took an alert was left out: %s", type(e).__name__)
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
    sources: sourcing.Watch | None = None,
) -> str:
    """Prometheus text of the metrics every app has under one name, ``fieldkit_*``, for the one
    dashboard and the one alert rule that read every app. ``mount`` adds it; an app that writes
    its own ``/metrics`` appends it.

    Always: ``fieldkit_build_info{app,version,fieldkit}`` (the last is this library's version), and
    once there is something to count, requests and unhandled exceptions (``traffic``), the phone's
    requests by version and status class (``clients.answers``) and model calls and spend
    (``llm.record``; with ``db`` they outlive a restart). Given ``last_success`` (the app's own, whatever
    its own gauge is called): ``fieldkit_last_success_timestamp_seconds``. Given ``schedule``, a
    cron line in ``tz``: ``fieldkit_schedule_interval_seconds`` (``interval``). Given ``db`` (the
    database or a function returning it), read from what fieldkit already keeps there, each
    left out while its table does not exist: the last finished run of ``ledger`` (started,
    finished, duration, status, items, sources and sources failed), the newest run that failed
    and that was interrupted (``fieldkit_run_last_failure_timestamp_seconds{status}``, there
    whether or not the app's own alert left), when each source last gave something and how long
    its newest try took (at most ``SOURCES`` of them) and whether a run is going
    (``lock`` is the name its runs take with ``runs.only``, or several: any held counts;
    ``alive(row)`` instead, for runs that take no lock, says whether a row marked running is,
    as for ``api.mount``). ``where`` is a SQL condition written in the app's code, never from a
    request, that narrows which run is the last (``"status != 'skipped'"``). ``ledgers`` names
    an app's other ledgers, ``{"edition": runs.Ledger("edition_")}`` or, with the lock its runs
    take, ``{"edition": (runs.Ledger("edition_"), "edition")}``: each adds the same
    ``fieldkit_run_*`` series with ``ledger="edition"``, beside the main ledger's unlabelled ones;
    ``sources``, the app's ``health.Watch``, adds whether each source works
    (``fieldkit_source_state``) and what it gives against normal;
    the newest alert of each outcome and how many went in the last day; the phones registered; the
    crashes and hangs they reported. Nothing here fails a scrape: a
    part that cannot be read is logged by its exception's type and left out."""
    found: dict[str, float | Family] = {
        "build_info": Family(
            [({"app": app, "version": version, "fieldkit": __version__}, 1)],
            help="The app, the version it runs and its version of the library.",
        )
    }
    if last_success is not None:
        if not isinstance(last_success, Family) and math.isfinite(last_success):
            last_success = round(last_success)
        found["last_success_timestamp_seconds"] = last_success
    parts: list[Callable[[], dict[str, float | Family]]] = [
        traffic.gauges,  # type: ignore[list-item]
        clients.answers,  # type: ignore[list-item]
        lambda: _models((db() if callable(db) else db) if db is not None else None),
    ]
    if schedule:
        parts.append(lambda: {"schedule_interval_seconds": interval(schedule, tz)})
    if db is not None:

        def live() -> Any:
            return db() if callable(db) else db

        def tried(book: runs.Ledger) -> dict[str, float | Family]:
            try:
                return _sources(live(), book)
            except Exception as e:  # pylint: disable=broad-exception-caught
                if "no such table" not in str(e):
                    log.warning("The sources' metrics were left out: %s", type(e).__name__)
                return {}

        def books() -> dict[str, float | Family]:
            out: dict[str, float | Family] = {}
            try:  # a main ledger that cannot be read does not cost the others theirs
                out = _ledger(live(), ledger or runs.Ledger(), lock, alive, where)
            except Exception as e:  # pylint: disable=broad-exception-caught
                if not ledgers:
                    raise
                if "no such table" not in str(e):
                    log.warning("The main ledger's metrics were left out: %s", type(e).__name__)
            out |= tried(ledger or runs.Ledger())
            for name, book in (ledgers or {}).items():  # the same series, labelled ledger=name
                its, held = book if isinstance(book, tuple) else (book, lock)
                try:  # one ledger that cannot be read costs its own series, not the others'
                    read = _ledger(live(), its, held) | tried(its)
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
            lambda: _apns(live()),
            lambda: _diagnostics(live()),
        ]
        if sources is not None:
            watch = sources
            parts.append(lambda: _watched(live(), watch, tz))
    for part in parts:
        try:
            found |= part()
        except Exception as e:  # pylint: disable=broad-exception-caught
            if "no such table" not in str(e):  # an app that has no ledger, alerts or phones
                log.warning("A shared metric was left out: %s", type(e).__name__)
    lines: list[str] = []
    for key, value in found.items():
        lines += _family(f"fieldkit_{key}", value)
    lines += _response_times()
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
    sources: sourcing.Watch | None = None,
) -> None:
    """Add ``GET /health`` and ``GET /metrics`` to a FastAPI app. ``last_success=None`` is an
    app with no scheduled work: no last-success gauge. ``/metrics`` also carries
    ``clients.gauges()``; the app's own gauge wins a clash of names. After the app's own come
    the ``fieldkit_*`` metrics every app shares (``shared``): pass ``db``, ``schedule`` and
    ``tz`` (and ``ledger`` for a prefixed one, ``lock`` for runs that take another lock than
    ``sweep``, ``alive`` for runs that take none, ``where`` to choose the last run, ``ledgers`` for an
    app's other ledgers, ``sources`` for whether each source works) for all of them."""
    from fastapi.responses import PlainTextResponse  # pylint: disable=import-outside-toplevel

    traffic.watch(app)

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
            sources=sources,
        )
