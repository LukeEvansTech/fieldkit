"""What a search box matches, on the server: the rule the pages' ``finder`` and the phone's
``matching`` follow, for a list in pages, which only the server can search whole.

``DB`` offers it to SQL as well: ``WHERE found(?, name, place)``, ahead of any LIMIT.

A table that keeps growing can have an index, so ``found`` reads only the rows that might match:
``index`` makes it at start-up and ``narrow`` gives the ``WHERE`` that uses it.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from functools import lru_cache

# a phone types the curly ones, most sources write the straight
_QUOTES = {"‘": "'", "’": "'", "“": '"', "”": '"'}
MAX_FOLD = 200_000  # characters of one text that a search reads: more than any article has
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")  # all that reaches SQL as a table or column name


def fold(text: str) -> str:
    """ "Pokémon" -> "pokemon": what both sides of a match are compared as.

    Only the first ``MAX_FOLD`` characters are read."""
    text = text[:MAX_FOLD]
    if text.isascii():  # most of what a search reads: no accent or curly quote to look for
        return text.lower()
    text = unicodedata.normalize("NFKD", text)
    for char in set(text):  # each character once: a search folds whole articles
        if char in _QUOTES or unicodedata.category(char).startswith("M"):
            text = text.replace(char, _QUOTES.get(char, ""))
    return text.lower()


@lru_cache(maxsize=16)  # SQL asks once per row, with the same query
def _words(q: str) -> list[str]:
    return fold(q).split()


def matches(q: str | None, *texts: object) -> bool:
    """Every word of ``q`` is somewhere in the texts, ignoring case, accents and curly quotes.

    A blank ``q`` matches everything; a text that is None is skipped. Each text is read up to
    ``MAX_FOLD`` characters."""
    words = _words(q or "")
    if not words:
        return True
    text = " ".join(fold(str(t)) for t in texts if t is not None)  # the limit is for each text
    return all(word in text for word in words)


def _index(table: str, column: str) -> str:
    for name in (table, column):
        if not _NAME.fullmatch(name):
            raise ValueError(f"not a table or column name: {name!r}")
    return f"{table}_{column}_fts"


def index(c: sqlite3.Connection, table: str, column: str) -> None:
    """Make the trigram index of ``table.column`` as ``fold`` reads it, kept in step by triggers.

    Call it at each start, from ``DB``'s ``migrate``. The index is checked against the table and
    filled again only when SQLite finds it broken or behind (a new one over old rows, a copied
    database): a start that finds it sound writes nothing, so a full disk does not stop the app.
    Every write to the table must come from a ``DB`` connection, which has ``fold``; the table
    needs its rowid.

    Write a row again with ``ON CONFLICT ... DO UPDATE``, never ``INSERT OR REPLACE``: SQLite
    runs no delete trigger for the row a replace removes, so its old text stays in the index.
    Searches stay right, but the next start finds the index behind and fills it again in full.

    The index is named ``{table}_{column}_fts``. Two pairs that make one name (``a_b``, ``c``
    and ``a``, ``b_c``) cannot both be indexed: the second is a ValueError."""
    fts = _index(table, column)
    held = c.execute(
        "SELECT tbl_name FROM sqlite_master WHERE type = 'trigger' AND lower(name) = ?",
        (f"{fts}_add".lower(),),
    ).fetchone()
    if held and held[0].lower() != table.lower():
        raise ValueError(f"{fts} is already the index of a column of {held[0]}")
    text = "fold(CAST(coalesce({}%s, '') AS TEXT))" % column
    drop = f"INSERT INTO {fts} ({fts}, rowid, text) VALUES ('delete', old.rowid, {text.format('old.')});"
    add = f"INSERT INTO {fts} (rowid, text) VALUES (new.rowid, {text.format('new.')});"
    for sql in (  # one at a time: executescript would commit what the caller has begun
        # The view is what the index is checked against and filled from: the table's text, folded.
        f"CREATE VIEW IF NOT EXISTS {fts}_text AS SELECT rowid AS id, {text.format('')} AS text"
        f" FROM {table}",
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {fts}"
        f" USING fts5(text, content='{fts}_text', content_rowid='id', tokenize='trigram')",
        f"CREATE TRIGGER IF NOT EXISTS {fts}_add AFTER INSERT ON {table} BEGIN {add} END",
        f"CREATE TRIGGER IF NOT EXISTS {fts}_del AFTER DELETE ON {table} BEGIN {drop} END",
        f"CREATE TRIGGER IF NOT EXISTS {fts}_upd AFTER UPDATE ON {table}"
        f" WHEN old.rowid IS NOT new.rowid OR old.{column} IS NOT new.{column}"
        f" BEGIN {drop} {add} END",
    ):
        c.execute(sql)
    try:
        c.execute(f"INSERT INTO {fts} ({fts}, rank) VALUES ('integrity-check', 1)")
    except sqlite3.DatabaseError:
        c.execute(f"INSERT INTO {fts} ({fts}) VALUES ('rebuild')")


def narrow(q: str | None, table: str, column: str) -> tuple[str, list[str]]:
    """The ``WHERE`` fragment, and its parameters, for the rows of ``table`` that ``index`` says
    may match ``q``: ``WHERE found(?, column) AND {fragment}``.

    It only narrows, and ``found`` still decides. The index holds three letters in a row, so a
    shorter word narrows nothing: a query of only those gives ``("1", [])``."""
    fts = _index(table, column)
    long = [w for w in _words(q or "") if len(w) > 2 and w.isprintable()]
    if not long:
        return "1", []
    phrases = " ".join('"' + w.replace('"', '""') + '"' for w in long)
    return f"{table}.rowid IN (SELECT rowid FROM {fts} WHERE {fts} MATCH ?)", [phrases]
