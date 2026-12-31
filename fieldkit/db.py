"""SQLite storage. One transaction per unit of work; WAL lets the web UI read while a sweep writes.

``tx()`` and ``run`` (so ``put``) open a connection of their own and close it. ``all`` and ``one``
(so ``get``) run their one statement on a connection their thread keeps: a page that asks once
per row would otherwise open hundreds, and each costs more than its statement. A thread keeps one,
for the database it read last. A kept connection stays on the file it opened, so a database file
is never swapped under a live ``DB``. It also keeps the ``-wal`` file on disk with the newest
writes in it: copy a live database with SQLite's backup, never the ``.db`` file alone.

The app owns its schema: pass the ``CREATE TABLE IF NOT EXISTS`` script and, for columns added
after a release, a ``migrate(connection)`` function that calls ``add_column``. The ``kv`` table
(JSON values by key) is always there.

Python's sqlite3 commits an ``ALTER TABLE`` at once unless a transaction is already open, so a
migration that adds a column, fills it and then fails can leave the column empty, and the retry,
seeing it there, never fills it.
``DB(path, schema, migrate, atomic_migrate=True)`` runs ``migrate`` in one write transaction: it all
lands or none does. The function must then not begin or end one itself;
``executescript`` and a ``with c:`` block both commit. The schema script stays outside it.

``DB(path, read_only=True)`` is for a command that must change nothing: it runs no schema and no
migration, and SQLite itself refuses every write to it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from . import find, traces

KV = "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);\n"
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def fingerprint(text: str, *, short: bool = False) -> str:
    """Identify the exact content behind a position that a later import can reuse.

    The app supplies its stable representation, including any ordering and link targets
    that affect the decision. Keep the 16-digit form only for existing short tokens.
    """
    digest = hashlib.sha256(text.encode()).hexdigest()
    return digest[:16] if short else digest


def matches_fingerprint(c: sqlite3.Connection, seen: str | None, current: str | None) -> bool:
    """Compare the displayed fingerprint with the one just read at the same position.

    Start BEGIN IMMEDIATE before reading the current content and write on this connection.
    The caller resolves the position and refuses ambiguous entries.
    """
    if not c.in_transaction:
        raise ValueError("check fingerprints inside the write transaction")
    return bool(current) and current == seen


def columns(c: sqlite3.Connection, table: str) -> set[str]:
    if not _NAME.fullmatch(table):
        raise ValueError(f"not a table name: {table!r}")
    return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}


def add_column(c: sqlite3.Connection, table: str, column: str, ddl: str) -> bool:
    """Add ``column`` to ``table`` unless it is there; True when it was added.

    ``ddl`` is the type and constraints, e.g. ``"INTEGER NOT NULL DEFAULT 0"``."""
    if not _NAME.fullmatch(column):
        raise ValueError(f"not a column name: {column!r}")
    if column in columns(c, table):
        return False
    c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    return True


_WAL_LIMIT = 16 * 1024 * 1024  # bytes the write-ahead log is cut back to once it has been copied in


# One connection a thread, not one a database: a ``DB`` dropped in a reference cycle would
# otherwise hold its files open until the collector ran, and a test suite makes hundreds.
_THREAD = threading.local()


class _Kept:
    """A thread's connection for one-statement reads, closed when the thread ends or reads another database."""

    def __init__(self, db: DB, c: sqlite3.Connection):
        self.db, self.c = weakref.ref(db), c
        # Not at interpreter exit: a daemon thread may still be reading on it then.
        done: Any = weakref.finalize(self, c.close)  # Any: older stubs give it no atexit to set
        done.atexit = False


class DB:
    def __init__(
        self,
        path: Path | str,
        schema: str = "",
        migrate: Callable[[sqlite3.Connection], None] | None = None,
        *,
        read_only: bool = False,
        atomic_migrate: bool = False,
    ):
        self.path = Path(path)
        self.read_only = read_only
        if read_only:
            return  # neither schema nor migration: both are writes
        with self.tx() as c:
            c.executescript(KV + schema)
            if migrate:
                if atomic_migrate:  # opt-in: some apps' migrations begin their own
                    c.execute("BEGIN IMMEDIATE")
                migrate(c)

    def _connect(self, kept: bool) -> sqlite3.Connection:
        # A kept connection is closed wherever it is let go, which need not be the thread that made it.
        if self.read_only:
            ro = f"{self.path.resolve().as_uri()}?mode=ro"
            c = sqlite3.connect(ro, uri=True, timeout=30, check_same_thread=not kept)
            c.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)  # an attached file would be writable
        else:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=not kept)
            c.execute("PRAGMA journal_mode=WAL")
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        # While a connection is kept the log is no longer removed at every close, so bound it.
        c.execute(f"PRAGMA journal_size_limit={_WAL_LIMIT}")
        c.create_function("found", -1, find.matches, deterministic=True)
        c.create_function("fold", 1, find.fold, deterministic=True)  # find.index's triggers
        return c

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with traces.span("sqlite.transaction") as active, self._transaction(active) as connection:
            yield connection

    @contextmanager
    def _transaction(self, active: traces.Span | None) -> Iterator[sqlite3.Connection]:
        if active:
            active.phase("sqlite.acquire")
        mine = vars(_THREAD)
        keep = mine.get("ask") is self  # only _read asks: its caller never holds the connection
        held = None
        if keep:
            del mine["ask"]
            # Taken out while in use, so a call made inside this one opens its own.
            held = mine.pop("c", None)
            if held and held.db() is not self:
                held = None  # another database's: letting it go closes it
        c = held.c if held else self._connect(keep)
        try:
            if active:
                active.phase("sqlite.work")
            yield c
            if active:
                active.phase("sqlite.commit")
            c.commit()
        except BaseException:
            keep = False  # a connection that failed is not used again
            if active:
                active.phase("sqlite.rollback")
            c.rollback()
            raise
        finally:
            if keep:
                mine["c"] = held or _Kept(self, c)
            else:
                if active:
                    active.phase("sqlite.close")
                c.close()

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        """A transaction on this thread's kept connection, through ``tx`` so a subclass's still applies."""
        _THREAD.ask = self
        try:
            with self.tx() as c:
                yield c
        finally:
            if vars(_THREAD).get("ask") is self:  # a refused tx() never took it
                del _THREAD.ask

    def all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._read() as c:
            return c.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        with self._read() as c:
            return c.execute(sql, args).fetchone()

    def run(self, sql: str, *args: Any) -> int:
        with self.tx() as c:  # its own connection: the row id it returns starts from nothing
            cur = c.execute(sql, args)
            return int(cur.lastrowid or 0)

    def get(self, key: str, default: Any) -> Any:
        row = self.one("SELECT value FROM kv WHERE key = ?", key)
        return json.loads(row["value"]) if row else default

    def put(self, key: str, value: Any) -> None:
        self.run(
            "INSERT INTO kv (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            key,
            json.dumps(value),
        )
