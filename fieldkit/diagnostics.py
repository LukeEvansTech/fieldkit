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
    reason TEXT NOT NULL,
    told INTEGER NOT NULL DEFAULT 0
);
"""
_SHAPE = {
    "id": re.compile(r"[0-9A-Za-z-]{8,64}"),
    "version": re.compile(r"\d{1,4}(?:\.\d{1,4}){0,3}", re.ASCII),
    "build": re.compile(r"\d{1,6}", re.ASCII),
    "os": re.compile(r"\d{1,3}(?:\.\d{1,3}){0,2}", re.ASCII),
}


class Report(NamedTuple):
    id: str
    kind: str
    version: str
    build: str
    os: str
    reason: str
    hang_ms: int | None = None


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
        said = said.encode("utf-8", "replace").decode()  # half a character cannot be stored
        ms = row.get("hang_ms")
        if (
            row["kind"] != "hang"
            or not isinstance(ms, int)
            or isinstance(ms, bool)
            or not 1 <= ms <= 86_400_000
        ):
            ms = None
        out.append(
            Report(row["id"], row["kind"], row["version"], row["build"], row["os"], said, ms)
        )
    return out


def keep(db: DB, reports: list[Report]) -> list[Report]:
    """Store the reports and return the ones not told yet: a phone sends again when it did not
    hear the answer, or when the alert failed (``told``)."""
    # shortcut: never pruned, since the counter must not fall; keep totals apart past ~100,000 rows
    with db.tx() as c:
        c.execute(SCHEMA)
        measured = []
        for r in reports:
            inserted = c.execute(
                "INSERT OR IGNORE INTO fk_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                (r.id, runs.now(), r.kind, r.version, r.build, r.os, r.reason),
            )
            if inserted.rowcount and r.hang_ms is not None:
                measured.append((r.id, r.hang_ms))
        # Older servers insert by position into fk_diagnostics, including during a rollback.
        if measured:
            c.execute(
                "CREATE TABLE IF NOT EXISTS fk_hang_durations ("
                "id TEXT PRIMARY KEY REFERENCES fk_diagnostics(id) ON DELETE CASCADE, ms INTEGER NOT NULL)"
            )
            c.executemany("INSERT OR IGNORE INTO fk_hang_durations VALUES (?, ?)", measured)
        marks = ",".join("?" * len(reports))
        waiting = {
            row["id"]
            for row in c.execute(
                f"SELECT id FROM fk_diagnostics WHERE told = 0 AND id IN ({marks})",  # nosec B608
                [r.id for r in reports],
            )
        }
    return [r for r in reports if r.id in waiting]


def told(db: DB, reports: list[Report]) -> None:
    """Their alert went, so it is not sent again."""
    with db.tx() as c:
        c.executemany("UPDATE fk_diagnostics SET told = 1 WHERE id = ?", [(r.id,) for r in reports])


def alert(reports: list[Report]) -> tuple[str, str]:
    """The title and body of the one alert for ``reports``, which has at least one."""
    first, more = reports[0], len(reports) - 1
    facts = [f"Version {first.version} ({first.build})", f"iOS {first.os}", first.reason]
    facts += [f"and {more} more"] if more else []
    return f"Problem: the phone app {KINDS[first.kind]}", " · ".join(f for f in facts if f)
