"""The app's schema. The run ledger, the seen-before store and the model's answer cache come
from fieldkit."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fieldkit import llm_cache, runs, seen
from fieldkit.db import DB

SCHEMA = runs.SCHEMA + seen.SCHEMA + llm_cache.SCHEMA + """
CREATE TABLE IF NOT EXISTS listings (
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    price TEXT NOT NULL DEFAULT '',
    image TEXT NOT NULL DEFAULT '',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (source, key)
);
CREATE TABLE IF NOT EXISTS owned (
    name TEXT PRIMARY KEY,
    paid TEXT NOT NULL DEFAULT ''
);
"""


def migrate(c: sqlite3.Connection) -> None:
    """Columns added after the first release go here, one ``add_column`` each."""
    del c


def open_db(path: Path) -> DB:
    db = DB(path, SCHEMA, migrate)
    with runs.only(db):  # marks a sweep a restart cut off, unless one is alive right now
        pass
    return db
