"""Keep the order and identity of what an email offered, independently of delivery."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Sequence

from .db import DB

# This is Sakuga's original schema. Links to its existing editions keep the same IDs.
SCHEMA = """
CREATE TABLE IF NOT EXISTS mail_editions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created TEXT NOT NULL DEFAULT (datetime('now')),
    selection TEXT NOT NULL
);
"""


def save(db: DB, selection: Sequence[Any], *, retry: int | None = None) -> int:
    """Commit the ordered references before sending. Only a retry of an unchanged
    selection can reuse an earlier link. The caller decides whether a retry is safe."""
    encoded = json.dumps(list(selection), allow_nan=False)
    if retry is not None and db.one(
        "SELECT 1 FROM mail_editions WHERE id = ? AND selection = ?", retry, encoded
    ):
        return retry
    return db.run("INSERT INTO mail_editions (selection) VALUES (?)", encoded)


@dataclass(frozen=True)
class Edition:
    created: str
    selection: list[Any]
    rows: list[sqlite3.Row]

    @property
    def missing(self) -> int:
        return len(self.selection) - len(self.rows)


def read(db: DB, key: str, query: str) -> Edition | None:
    """Resolve one saved link. Supply a fixed SELECT joining json_each(?) in key order.
    Match at most one current row per reference, including a generation if IDs can recur.
    A missing edition differs from a known one whose entries have all disappeared."""
    if not key.isascii() or not key.isdigit() or len(key) > 12:
        return None
    saved = db.one("SELECT created, selection FROM mail_editions WHERE id = ?", int(key))
    if saved is None:
        return None
    raw = saved["selection"]
    return Edition(saved["created"], json.loads(raw), db.all(query, raw))


def last(db: DB, query: str) -> Edition | None:
    """The newest saved selection, resolved as ``read`` does; None before the first save.
    It was saved before its send, so it is the last mail made, whether or not it went."""
    newest = db.one("SELECT id FROM mail_editions ORDER BY id DESC LIMIT 1")
    return read(db, str(newest["id"]), query) if newest else None
