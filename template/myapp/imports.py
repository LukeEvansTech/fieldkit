"""The owner's own data, loaded from a file: this repository never carries it."""

from __future__ import annotations

import json

from fieldkit.db import DB

from . import judge

KINDS = ("owned", "profile")


def load(db: DB, kind: str, raw: bytes) -> int:
    """Swap what is stored for the records in ``raw`` (JSON), in one transaction; returns how
    many (for a profile, its lines). A file that cannot be loaded raises ``ValueError`` and changes nothing.
    """
    if kind not in KINDS:
        raise ValueError("unknown kind")
    try:
        data = json.loads(raw)
    except RecursionError as e:  # brackets nested past the parser's depth
        raise ValueError("nested too deeply") from e
    if kind == "profile":
        prof = judge.clean(data)
        db.put(judge.KEY, prof)
        return sum(len(lines) for lines in prof.values())
    if not isinstance(data, list):
        raise ValueError("a list of records is wanted")
    rows = []
    for n, record in enumerate(data, 1):
        name = record.get("name") if isinstance(record, dict) else None
        paid = record.get("paid", "") if isinstance(record, dict) else None
        if not isinstance(name, str) or not name.strip() or not isinstance(paid, str):
            raise ValueError(f"record {n} needs a name, and its paid as text")
        rows.append((name.strip(), paid.strip()))
    if len({name for name, _ in rows}) != len(rows):
        raise ValueError("a name is in the file twice")
    with db.tx() as c:
        c.execute("DELETE FROM owned")
        c.executemany("INSERT INTO owned (name, paid) VALUES (?, ?)", rows)
    return len(rows)
