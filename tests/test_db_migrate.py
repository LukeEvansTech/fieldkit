"""A migration's columns and the data that fills them, when it fails part way and is tried again."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fieldkit.db import DB, add_column, columns

SCHEMA = "CREATE TABLE IF NOT EXISTS things (id INTEGER PRIMARY KEY, name TEXT NOT NULL);"


def fill(c):
    """The shape the apps use: old rows are filled only by the run that adds the column."""
    if add_column(c, "things", "label", "TEXT NOT NULL DEFAULT ''"):
        c.execute("UPDATE things SET label = upper(name)")


def fill_then_fail(c):
    fill(c)
    raise RuntimeError("a later step failed")


@pytest.fixture(name="path")
def _path(tmp_path):
    """A database from the release before ``label``."""
    path = tmp_path / "app.db"
    DB(path, SCHEMA).run("INSERT INTO things (name) VALUES ('red')")
    return path


def test_a_failed_migration_takes_its_column_back_and_a_retry_fills_it(path):
    with pytest.raises(RuntimeError, match="a later step"):
        DB(path, SCHEMA, fill_then_fail, atomic_migrate=True)
    with DB(path).tx() as c:
        assert columns(c, "things") == {"id", "name"}
    db = DB(path, SCHEMA, fill, atomic_migrate=True)
    assert db.one("SELECT label FROM things")["label"] == "RED"


def test_openers_at_once_after_a_failure_fill_the_column_once(path):
    with pytest.raises(RuntimeError, match="a later step"):
        DB(path, SCHEMA, fill_then_fail, atomic_migrate=True)
    together, filled = Barrier(4), []

    def migrate(c):
        if add_column(c, "things", "label", "TEXT NOT NULL DEFAULT ''"):
            c.execute("UPDATE things SET label = upper(name)")
            filled.append(True)

    def reopen(_):
        together.wait(timeout=30)
        return DB(path, SCHEMA, migrate, atomic_migrate=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for db in pool.map(reopen, range(4)):
            assert db.one("SELECT label FROM things")["label"] == "RED"
    assert filled == [True]


def test_a_migration_that_starts_its_own_transaction_still_can(path):
    def migrate(c):
        assert not c.in_transaction
        c.execute("BEGIN IMMEDIATE")
        fill(c)

    assert DB(path, SCHEMA, migrate).one("SELECT label FROM things")["label"] == "RED"
    with pytest.raises(sqlite3.OperationalError, match="within a transaction"):
        DB(path, SCHEMA, migrate=lambda c: c.execute("BEGIN"), atomic_migrate=True)
