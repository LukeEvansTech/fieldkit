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
BATCH = 50  # rows a transaction deletes, so a save never waits for more than these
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

    Rows go ``BATCH`` at a time. Each batch looks at the bookmarks and deletes in one
    transaction, so what is saved while a run is under way is kept unless it had already gone.
    Rows of another table that refer to one deleted here go or stay as their foreign key says; one
    that forbids it stops the run with an error. So does a delete that would take more rows of
    ``table`` with it (a reply that goes with its parent), since one of those may be saved.
    An old row that is unsaved goes at the next run, not at once.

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
    flag = f"coalesce(CAST(({key}) AS TEXT), '') IN (SELECT key FROM fk_bookmarks WHERE saved = 1)"

    def count(c: sqlite3.Connection, where: str) -> int:
        return int(
            c.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]
        )  # nosec B608

    if dry:
        with db.tx() as c:
            c.execute("BEGIN")  # one view of the table for both counts
            ran = Ran(count(c, f"{old} AND NOT {flag}"), count(c, f"{old} AND {flag}"))
        log.info("retention of %s: would delete %d, keep %d saved", table, *ran)
        return ran
    line, deleted, kept, more = 0, 0, 0, True
    while more:
        with db.tx() as c:
            c.execute("BEGIN IMMEDIATE")
            before = count(c, "1")
            gone = c.execute(
                f"DELETE FROM {table} WHERE rowid IN"  # nosec B608
                f" (SELECT rowid FROM {table} WHERE {old} AND NOT {flag} LIMIT {BATCH})"
            ).rowcount
            if before - count(c, "1") != gone:  # undone, with everything else in this batch
                raise ValueError(f"deleting from {table} takes other rows of it too")
            more, deleted = gone == BATCH, deleted + gone
            kept = kept if more else count(c, f"{old} AND {flag}")
            line = _record(c, line, table, days, deleted, kept)  # with the rows it counts
    log.info("retention of %s: deleted %d, kept %d saved", table, deleted, kept)
    return Ran(deleted, kept)


def _record(c: sqlite3.Connection, line: int, *what: Any) -> int:
    """Write the run's row, or bring it up to date; its id."""
    if line:
        c.execute("UPDATE fk_retention SET deleted = ?, kept = ? WHERE id = ?", (*what[2:], line))
        return line
    sql = "INSERT INTO fk_retention (content, days, deleted, kept, at) VALUES (?, ?, ?, ?, ?)"
    return int(c.execute(sql, (*what, runs.now())).lastrowid or 0)
