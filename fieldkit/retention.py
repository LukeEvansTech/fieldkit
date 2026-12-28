"""Delete old content on a schedule, never what is saved.

    db = DB(path, SCHEMA + bookmarks.SCHEMA + retention.SCHEMA)
    scheduler.start("30 4 * * *", tz, lambda: retention.run(db, "articles", 14, key="item_id"),
                    "retention")

Nothing is deleted unless an app calls ``run``, and then only rows of the table it names. Name a
table that holds the content and nothing else: votes, scores and what was sent stay elsewhere.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import sqlite3
from contextlib import closing
from typing import Any, NamedTuple

from . import pages, runs
from .db import DB

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS fk_retention (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    content TEXT NOT NULL,
    days INTEGER NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0,
    kept INTEGER NOT NULL DEFAULT 0
);
"""
BATCH = 50  # rows a transaction looks at and deletes, so a save never waits for more than these
_FIRST = -(2**63)  # below every rowid
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class Ran(NamedTuple):
    """How many old rows were deleted (or, in a dry run, would be) and how many were kept
    because they are saved."""

    deleted: int
    kept: int


def run(  # pylint: disable=too-many-arguments
    db: DB,
    table: str,
    days: int,
    *,
    key: str = "id",
    created: str = "created",
    dry: bool = False,
    now: dt.datetime | None = None,
) -> Ran:
    """Delete the rows of ``table`` more than ``days`` days old, except those saved in
    ``bookmarks``. A row exactly ``days`` days old stays until the next run.

    ``key`` gives a row's bookmark key and ``created`` its time (UTC text, ``2026-01-02
    07:00:00`` or ISO). Both are SQL over the table's columns, written in the app's code and
    never taken from a request: ``key="'thread/' || id"`` where the app saves ``thread/7``.
    **They must make the same text the app saves**, or a saved row is not recognised and is
    deleted: test it in the app, and read ``kept`` in a dry run first. A row whose time cannot
    be read is never deleted.

    Rows go ``BATCH`` at a time, in the order of their rowid, and each batch carries on from the
    last. It is chosen before the write lock is taken; the transaction then looks at the bookmarks
    of those rows again and deletes, so what is saved while a run is under way is kept unless it
    had already gone. A row the run has passed is not looked at again.
    Rows of another table that refer to one deleted here go or stay as their foreign key says; one
    that forbids it stops the run with an error. So does a delete that would take more rows of
    ``table`` with it (a reply that goes with its parent), since one of those may be saved.
    An old row that is unsaved goes at the next run, not at once, also when the unsave comes
    during a run that has passed the row.

    Each run adds a row to ``fk_retention`` with its counts. ``dry=True`` counts, and writes
    and deletes nothing; it does not try what a foreign key would do."""
    if not _NAME.fullmatch(table):
        raise ValueError(f"not a table name: {table!r}")
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days must be a whole number from 1")  # 0 would delete everything
    limit = (pages.moment(now) or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)
    # The pattern first: strftime also reads a bare number, as a day in another calendar.
    old = (
        f"(CASE WHEN ({created}) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*'"
        f" THEN CAST(strftime('%s', {created}) AS INTEGER) END) < {int(limit.timestamp())}"
    )

    def old_rows(what: str, where: str) -> str:
        """The old rows, each (``o.id``) beside its bookmark (``b.key``, NULL when not saved).
        The app's SQL stays in the inner SELECT, where a column of ours cannot take its name."""
        return (
            f"SELECT {what} FROM (SELECT rowid AS id, coalesce(CAST(({key}) AS TEXT), '') AS name"
            f" FROM {table} WHERE {old} AND {where}) AS o"  # nosec B608
            " LEFT JOIN fk_bookmarks AS b ON b.key = o.name AND b.saved = 1"
        )

    if dry:
        both, kept = db.all(old_rows("COUNT(*), COUNT(b.key)", "1"))[0]
        log.info("retention of %s: would delete %d, keep %d saved", table, both - kept, kept)
        return Ran(both - kept, kept)
    walk = old_rows("o.id, b.key IS NOT NULL", "rowid > ?") + " ORDER BY o.id"
    line, deleted, kept, last, more = 0, 0, 0, _FIRST, True
    while more:
        with db.tx() as c:
            took = _watch(c, table)
            batch: list[int] = []
            with closing(c.execute(walk, (last,))) as rows:  # no lock yet: a save need not wait
                for last, is_saved in rows:
                    if is_saved:
                        kept += 1
                        continue
                    batch.append(last)
                    if len(batch) == BATCH:
                        break
            more = len(batch) == BATCH
            c.execute("BEGIN IMMEDIATE")
            # Again, now that nobody else can write: one may have been saved, or changed, since.
            checked = c.execute(old_rows("o.id, b.key IS NOT NULL", f"rowid IN ({_list(batch)})"))
            there = checked.fetchall()
            going = [row for row, is_saved in there if not is_saved]
            gone = c.execute(
                f"DELETE FROM {table} WHERE rowid IN ({_list(going)})"  # nosec B608
            ).rowcount
            if len(took) != gone:  # undone, with everything else in this batch
                raise ValueError(f"deleting from {table} takes other rows of it too")
            deleted, kept = deleted + gone, kept + len(there) - len(going)
            line = _record(c, line, table, days, deleted, kept)  # with the rows it counts
    log.info("retention of %s: deleted %d, kept %d saved", table, deleted, kept)
    return Ran(deleted, kept)


def _list(rows: list[int]) -> str:
    return ",".join(map(str, rows))


def _watch(c: sqlite3.Connection, table: str) -> list[None]:
    """A list that grows by one for every row of ``table`` this connection deletes, those a
    foreign key or a trigger takes included. Counting the table would read all of it each time."""
    took: list[None] = []
    c.create_function("fk_retention_took", 0, lambda: took.append(None))
    c.execute(
        f"CREATE TEMP TRIGGER fk_retention_watch AFTER DELETE ON main.{table}"
        " BEGIN SELECT fk_retention_took(); END"
    )
    return took


def _record(c: sqlite3.Connection, line: int, *what: Any) -> int:
    """Write the run's row, or bring it up to date; its id."""
    if line:
        c.execute("UPDATE fk_retention SET deleted = ?, kept = ? WHERE id = ?", (*what[2:], line))
        return line
    sql = "INSERT INTO fk_retention (content, days, deleted, kept, at) VALUES (?, ?, ?, ?, ?)"
    return int(c.execute(sql, (*what, runs.now())).lastrowid or 0)
