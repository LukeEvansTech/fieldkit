"""``/health`` and ``/metrics`` for a collector app.

``/health`` says the process is up, which stays true while every sweep fails. The alert that
matters reads ``<app>_last_success_timestamp_seconds`` from ``/metrics``: the finish time of the
last sweep that delivered, by the app's own definition of delivered.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from . import clients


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
) -> None:
    """Add ``GET /health`` and ``GET /metrics`` to a FastAPI app. ``last_success=None`` is an
    app with no scheduled work: no last-success gauge. ``/metrics`` also carries
    ``clients.gauges()``; the app's own gauge wins a clash of names."""
    from fastapi.responses import PlainTextResponse  # pylint: disable=import-outside-toplevel

    @app.get("/health")
    def _health() -> dict:
        return health(version)

    @app.get("/metrics", response_class=PlainTextResponse)
    def _metrics() -> str:
        done = last_success() if last_success else None
        merged = {**clients.gauges(), **(gauges() if gauges else {})}
        return render(name, done, merged, what, last_success_name)
