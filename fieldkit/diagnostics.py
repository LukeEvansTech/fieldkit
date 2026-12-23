"""Crashes and hangs the phone app reports to its own server: kept in ``fk_diagnostics``, counted
on ``/metrics`` by version, build and iOS version, and told once each. ``api.diagnostics`` is the
route. A report says what stopped and why in the system's words, and names no device or person.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NamedTuple

from . import runs

if TYPE_CHECKING:
    from .db import DB

KINDS = {"crash": "crashed", "hang": "stopped responding"}
KEEP = 1000  # reports; the oldest go first
MOST = 50  # in one request
CAP = 32  # series
SCHEMA = """
CREATE TABLE IF NOT EXISTS fk_diagnostics (
    id TEXT PRIMARY KEY,
    received TEXT NOT NULL,
    kind TEXT NOT NULL,
    version TEXT NOT NULL,
    build TEXT NOT NULL,
    os TEXT NOT NULL,
    reason TEXT NOT NULL
);
"""
_SHAPE = {
    "id": re.compile(r"[0-9A-Za-z-]{8,64}"),
    "version": re.compile(r"\d{1,4}(?:\.\d{1,4}){0,3}"),
    "build": re.compile(r"\d{1,6}"),
    "os": re.compile(r"\d{1,3}(?:\.\d{1,3}){0,2}"),
}


class Report(NamedTuple):
    id: str
    kind: str
    version: str
    build: str
    os: str
    reason: str


def parse(body: Any) -> list[Report] | None:
    """The reports in ``{"reports": [{id, kind, version, build, os, reason}]}``; None when any
    of it is not one."""
    rows = body.get("reports") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not 0 < len(rows) <= MOST:
        return None
    out = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("kind")) not in KINDS:
            return None
        if not all(isinstance(row.get(k), str) and p.fullmatch(row[k]) for k, p in _SHAPE.items()):
            return None
        reason = row.get("reason")
        said = " ".join(reason.split())[:200] if isinstance(reason, str) else ""
        out.append(Report(row["id"], row["kind"], row["version"], row["build"], row["os"], said))
    return out


def keep(db: DB, reports: list[Report]) -> list[Report]:
    """Store the reports and return the ones not seen before: a phone sends again when it did not
    hear the answer."""
    with db.tx() as c:
        c.execute(SCHEMA)
        new = [
            r
            for r in reports
            if c.execute(
                "INSERT OR IGNORE INTO fk_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?)",
                (r.id, runs.now(), *r[1:]),
            ).rowcount
        ]
        c.execute(
            "DELETE FROM fk_diagnostics WHERE rowid <= (SELECT MAX(rowid) FROM fk_diagnostics) - ?",
            (KEEP,),
        )
    return new


def alert(reports: list[Report]) -> tuple[str, str]:
    """The title and body of the one alert for ``reports``, which has at least one."""
    first, more = reports[0], len(reports) - 1
    facts = [f"Version {first.version} ({first.build})", f"iOS {first.os}", first.reason]
    facts += [f"and {more} more"] if more else []
    return f"Problem: the phone app {KINDS[first.kind]}", " · ".join(f for f in facts if f)
