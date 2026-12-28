"""Which listings of a source have been seen before.

A source's first read is a baseline: everything on it is recorded and nothing is new, so adding
a shop does not announce its whole catalogue. Call ``fresh`` when a source has been read and
``commit`` only once the message carrying the new ones has been sent: a failed send leaves them
new for the next run.

What the baseline stored is never announced, so it is never judged either. ``backlog`` judges it
later, a capped number a run, and ``store_unchanged`` writes each verdict only while the listing
still reads as it did when the judge was asked.
"""

from __future__ import annotations

from itertools import batched
from typing import Any, Callable, Iterable, Mapping, NamedTuple, Sequence

from .db import _NAME, DB
from .runs import now

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    PRIMARY KEY (source, key)
);
CREATE TABLE IF NOT EXISTS seen_sources (source TEXT PRIMARY KEY, baselined TEXT NOT NULL);
"""
_GROUP = 500  # keys asked for in one statement: SQLite may allow as few as 999 parameters


def baselined(db: DB, source: str) -> bool:
    return db.one("SELECT 1 FROM seen_sources WHERE source = ?", source) is not None


def fresh(db: DB, source: str, keys: Iterable[str]) -> list[str]:
    """The keys not seen before, in the order given; none while the source has no baseline."""
    if not baselined(db, source):
        return []
    asked: set[str] = set()  # every key so far, so a repeat in a later group is not new again
    out: list[str] = []
    for group in batched(keys, _GROUP):
        ask = [k for k in dict.fromkeys(group) if k not in asked]
        if not ask:
            continue
        asked.update(ask)
        marks = ", ".join("?" * len(ask))
        sql = f"SELECT key FROM seen WHERE source = ? AND key IN ({marks})"  # nosec B608
        known = {r["key"] for r in db.all(sql, source, *ask)}
        out += [k for k in ask if k not in known]
    return out


def commit(db: DB, source: str, keys: Iterable[str]) -> None:
    """Record the keys as seen and the source as baselined."""
    stamp = now()
    with db.tx() as c:
        c.executemany(
            "INSERT OR IGNORE INTO seen (source, key, first_seen) VALUES (?, ?, ?)",
            [(source, k, stamp) for k in keys],
        )
        c.execute(
            "INSERT OR IGNORE INTO seen_sources (source, baselined) VALUES (?, ?)", (source, stamp)
        )


NOT_ASKED = object()  # a judge's answer for a row it settled itself: nothing is spent or stored


class Backlog(NamedTuple):
    judged: int
    left: int
    failed: bool  # rows were waiting and none got a verdict: exit non-zero

    def line(self, more: str = "") -> str:
        out = f"backlog: {self.judged} judged, {self.left} left" + (f", {more}" if more else "")
        return out + ("; failed: nothing was judged" if self.failed else "")


def backlog(
    waiting: Callable[[], Sequence[Any]],
    judge: Callable[[Any], Any],
    store: Callable[[Any, Any], bool],
    cap: int,
) -> Backlog:
    """Judge the stored rows that have no verdict, at most ``cap`` of them.

    ``waiting()`` is the app's query for them, oldest first; it is read again at the end for
    what is left. ``judge(row)`` returns the verdict, None when it could not answer, or
    ``NOT_ASKED``. ``store(row, verdict)`` returns whether it was kept (``store_unchanged``).
    """
    asked = judged = 0
    for row in waiting():
        if asked >= cap:
            break
        got = judge(row)
        if got is NOT_ASKED:
            continue
        asked += 1
        if got is not None:
            judged += bool(store(row, got))
    left = len(waiting())
    return Backlog(judged, left, bool(left) and not judged and cap > 0)


def store_unchanged(  # pylint: disable=too-many-arguments
    db: DB,
    table: str,
    row: Any,  # a sqlite3.Row or a dict of it
    values: Mapping[str, Any],
    same: Sequence[str],
    *,
    unjudged: str = "judged",
    key: str = "id",
) -> bool:
    """Write ``values`` to the row ``row`` was read from; True when they were written.

    One UPDATE, which writes only while the ``unjudged`` column is still NULL and every ``same``
    column still holds what ``row`` has: a sweep that changed the listing while the judge was
    asked keeps its own data, and the row waits for the next run. ``values`` must fill ``unjudged``.
    """
    for name in (table, unjudged, key, *values, *same):
        if not _NAME.fullmatch(name):
            raise ValueError(f"not a table or column name: {name!r}")
    if values.get(unjudged) is None:  # else the row never leaves the waiting query
        raise ValueError(f"values must fill {unjudged!r}")
    sets = ", ".join(f"{k} = ?" for k in values)
    where = "".join(f" AND {k} IS ?" for k in same)
    with db.tx() as c:
        cur = c.execute(
            f"UPDATE {table} SET {sets} WHERE {key} = ? AND {unjudged} IS NULL{where}",
            (*values.values(), row[key], *(row[k] for k in same)),
        )
        return cur.rowcount == 1
