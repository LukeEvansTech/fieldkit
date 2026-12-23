"""One-statement reads share their thread's connection; a write or a transaction has its own."""

import gc
import os
import sqlite3
import subprocess  # nosec B404: this interpreter, fixed arguments
import sys
import threading
from contextlib import contextmanager

import pytest
from fieldkit import db as fkdb
from fieldkit.db import DB

SCHEMA = "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, v TEXT UNIQUE);"


@pytest.fixture(name="made")
def _made(monkeypatch):
    """Every connection opened after this point, in order."""
    made = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(sqlite3, "connect", connect)
    return made


def closed(c):
    try:
        c.execute("SELECT 1")
    except sqlite3.ProgrammingError as e:
        return "closed database" in str(e)  # not the error for the wrong thread's connection
    return False


def test_a_page_that_asks_once_per_row_opens_one_connection(tmp_path, made):
    db = DB(tmp_path / "t.db", SCHEMA)
    for n in range(50):
        db.run("INSERT INTO t (v) VALUES (?)", str(n))
    db.put("last", 49)
    made.clear()
    for n in range(50):
        assert db.one("SELECT v FROM t WHERE id = ?", n + 1)["v"] == str(n)
        assert db.get("last", None) == 49
        assert len(db.all("SELECT * FROM t")) == 50
    assert len(made) == 1


def test_a_write_has_its_own_connection_and_is_committed_when_it_returns(tmp_path, made):
    db = DB(tmp_path / "t.db", SCHEMA)
    db.one("SELECT 1")
    made.clear()
    assert db.run("INSERT INTO t (v) VALUES ('a')") == 1
    db.put("k", 1)
    assert len(made) == 2 and all(closed(c) for c in made)
    other = sqlite3.connect(tmp_path / "t.db")
    assert other.execute("SELECT v FROM t").fetchall() == [("a",)]
    other.close()


def test_a_write_that_adds_no_row_returns_none_of_an_earlier_one(tmp_path):
    db = DB(tmp_path / "t.db", SCHEMA)
    assert db.run("INSERT INTO t (v) VALUES ('a')") == 1
    assert db.run("INSERT OR IGNORE INTO t (v) VALUES ('a')") == 0
    assert db.run("UPDATE t SET v = 'b'") == 0


def test_a_transaction_has_its_own_connection_and_takes_its_state_with_it(tmp_path, made):
    db = DB(tmp_path / "t.db", SCHEMA)
    db.one("SELECT 1")
    made.clear()
    for before in range(2):  # a second temporary table of the same name is no clash
        with db.tx() as c:
            c.execute("CREATE TEMP TABLE scratch (x)")
            c.execute("INSERT INTO t (v) VALUES (?)", (str(before),))
            assert db.one("SELECT COUNT(*) n FROM t")["n"] == before  # committed rows only
    assert len(made) == 2 and all(closed(c) for c in made)
    assert db.one("SELECT COUNT(*) n FROM sqlite_temp_master")["n"] == 0
    assert db.one("SELECT COUNT(*) n FROM t")["n"] == 2


def test_a_part_read_answer_does_not_hold_later_reads_to_its_moment(tmp_path):
    db = DB(tmp_path / "t.db", SCHEMA)
    db.run("INSERT INTO t (v) VALUES ('a')")
    db.run("INSERT INTO t (v) VALUES ('b')")
    assert db.one("SELECT v FROM t ORDER BY id")["v"] == "a"  # one of two rows read
    other = sqlite3.connect(tmp_path / "t.db")
    other.execute("INSERT INTO t (v) VALUES ('c')")
    other.commit()
    busy = other.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    other.close()
    assert busy == 0  # no reader was in the way of the checkpoint
    assert db.one("SELECT COUNT(*) n FROM t")["n"] == 3


def test_a_subclass_tx_still_wraps_every_call(tmp_path, made):
    class Mine(DB):
        @contextmanager
        def tx(self):
            with super().tx() as c:
                c.create_function("twice", 1, lambda n: n * 2)
                yield c

    db = Mine(tmp_path / "t.db", SCHEMA)
    made.clear()
    assert [db.one("SELECT twice(?) n", n)["n"] for n in (1, 2, 3)] == [2, 4, 6]
    assert db.all("SELECT twice(4) n")[0]["n"] == 8
    assert len(made) == 1


def test_a_subclass_tx_that_opens_another_database_first_keeps_the_two_apart(tmp_path):
    other = DB(tmp_path / "other.db", SCHEMA)

    class Mine(DB):
        @contextmanager
        def tx(self):
            with other.tx() as o:  # its own connection each time, so this table goes with it
                o.execute("CREATE TEMP TABLE scratch (n)")
                with super().tx() as c:
                    yield c

    db = Mine(tmp_path / "t.db", SCHEMA)
    assert [db.one("SELECT ? n", n)["n"] for n in (1, 2, 3)] == [1, 2, 3]


def test_an_interrupted_read_lets_go_of_its_connection_and_its_lock(tmp_path, made):
    stop = []

    class Mine(DB):
        @contextmanager
        def tx(self):
            with super().tx() as c:
                yield c
                if stop:
                    raise KeyboardInterrupt  # as Ctrl-C can land: after the statement

    db = Mine(tmp_path / "t.db", SCHEMA)
    made.clear()
    stop.append(True)
    with pytest.raises(KeyboardInterrupt):
        db.all("INSERT INTO t (v) VALUES ('a') RETURNING id")
    stop.clear()
    assert len(made) == 1 and closed(made[0])  # kept, it would hold the write lock
    assert db.all("SELECT v FROM t") == []


def test_work_started_inside_a_read_gets_its_own_connection(tmp_path, made):
    class Asks(DB):
        def note(self):
            with self.tx() as c:  # a transaction, so never the kept connection
                c.execute("CREATE TEMP TABLE scratch (x)")
            return self.one("SELECT COUNT(*) n FROM t")["n"]

        @contextmanager
        def tx(self):
            with super().tx() as c:
                c.create_function("rows", 0, self.note)
                yield c

    db = Asks(tmp_path / "t.db", SCHEMA)
    db.run("INSERT INTO t (v) VALUES ('a')")
    db.one("SELECT 1")  # from here this thread has its kept connection
    made.clear()
    assert db.one("SELECT rows() n")["n"] == 1
    assert db.one("SELECT rows() n")["n"] == 1
    assert len(made) == 4 and all(closed(c) for c in made)  # two for each call, closed after it


def test_a_refused_read_leaves_the_next_transaction_its_own_connection(tmp_path, made):
    class Refuses(DB):
        refuse = False

        @contextmanager
        def tx(self):
            if self.refuse:
                raise RuntimeError("not now")
            with super().tx() as c:
                yield c

    db = Refuses(tmp_path / "t.db", SCHEMA)
    db.refuse = True
    with pytest.raises(RuntimeError):
        db.one("SELECT 1")
    db.refuse = False
    made.clear()
    with db.tx() as c:
        c.execute("CREATE TEMP TABLE scratch (x)")
    assert len(made) == 1 and closed(made[0])


def test_a_failed_statement_drops_the_connection(tmp_path, made):
    db = DB(tmp_path / "t.db", SCHEMA)
    made.clear()
    with pytest.raises(sqlite3.OperationalError):
        db.one("SELECT * FROM nowhere")
    assert db.one("SELECT COUNT(*) n FROM t")["n"] == 0
    assert len(made) == 2 and closed(made[0]) and not closed(made[1])


def test_a_connection_that_cannot_roll_back_is_closed_not_kept(tmp_path, monkeypatch):
    class Broken(sqlite3.Connection):
        def commit(self):
            raise sqlite3.OperationalError("disk I/O error")

        def rollback(self):
            raise sqlite3.OperationalError("disk I/O error")

    db = DB(tmp_path / "t.db", SCHEMA)
    made = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        made.append(real(*args, factory=Broken, **kwargs))
        return made[-1]

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(sqlite3.OperationalError):
        db.all("INSERT INTO t (v) VALUES ('a') RETURNING id")
    monkeypatch.setattr(sqlite3, "connect", real)
    assert len(made) == 1 and closed(made[0])
    other = sqlite3.connect(tmp_path / "t.db", timeout=0)
    other.execute("INSERT INTO t (v) VALUES ('b')")  # no lock was left behind
    other.commit()
    other.close()
    assert [r["v"] for r in db.all("SELECT v FROM t")] == ["b"]


def test_each_thread_keeps_its_own_and_closes_it_when_it_ends(tmp_path, made):
    db = DB(tmp_path / "t.db", SCHEMA)
    made.clear()
    db.one("SELECT 1")
    seen = []

    def work():
        for _ in range(5):
            seen.append(db.one("SELECT 1 n")["n"])

    worker = threading.Thread(target=work)
    worker.start()
    worker.join()
    gc.collect()
    assert seen == [1] * 5 and len(made) == 2
    assert not closed(made[0]) and closed(made[1])


def test_a_thread_keeps_one_connection_however_many_databases_it_reads(tmp_path, made):
    # All still referenced, as a test suite's are until the collector finds them.
    dbs = [DB(tmp_path / f"{n}.db", SCHEMA) for n in range(40)]
    made.clear()
    for db in dbs:
        db.one("SELECT 1")
    assert [closed(c) for c in made] == [True] * 39 + [False]
    dbs[0].one("SELECT 1")  # back to an earlier one: a new connection, and the last one's closed
    assert len(made) == 41 and [closed(c) for c in made[-2:]] == [True, False]


def test_a_read_never_answers_from_another_database(tmp_path):
    a, b = DB(tmp_path / "a.db", SCHEMA), DB(tmp_path / "b.db", SCHEMA)
    b.run("INSERT INTO t (v) VALUES ('b')")
    for _ in range(3):
        assert a.one("SELECT count(*) n FROM t")["n"] == 0
        assert b.one("SELECT count(*) n FROM t")["n"] == 1


EXITING = """
import atexit, os, sys, threading, time
atexit.register(time.sleep, 0.3)  # runs last: the reader has this long to meet a closed connection
from fieldkit.db import DB
db, read = DB(sys.argv[1]), threading.Event()
def work():
    try:
        while True:
            db.one("SELECT 1")
            read.set()
    except Exception as e:
        os.write(2, f"reader: {e}".encode())
threading.Thread(target=work, daemon=True).start()
db.one("SELECT 1")
assert read.wait(5)
"""


def test_a_thread_still_reading_as_the_program_exits_keeps_its_connection(tmp_path):
    out = subprocess.run(  # nosec B603: fixed arguments
        [sys.executable, "-c", EXITING, str(tmp_path / "t.db")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert out.returncode == 0 and "reader" not in out.stderr, out.stderr


def test_the_log_is_cut_back_after_a_large_transaction(tmp_path, monkeypatch):
    monkeypatch.setattr(fkdb, "_WAL_LIMIT", 64 * 1024)
    db = DB(tmp_path / "t.db", "CREATE TABLE IF NOT EXISTS big (v BLOB);")
    db.one("SELECT 1")  # a kept connection, so the log outlives each write
    with db.tx() as c:
        for _ in range(60):
            c.execute("INSERT INTO big (v) VALUES (?)", (os.urandom(100_000),))
    log = tmp_path / "t.db-wal"
    assert log.stat().st_size > 5_000_000
    db.run("INSERT INTO big (v) VALUES (?)", b"x")
    assert log.stat().st_size <= 64 * 1024
