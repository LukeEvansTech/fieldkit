"""Old content is deleted and what is saved never is, whenever the save arrives."""

import datetime as dt
import sqlite3
import threading
import time
from contextlib import contextmanager

import pytest
from fieldkit import bookmarks, retention
from fieldkit.db import DB

NOW = dt.datetime(2026, 1, 20, 12, 0, 0, tzinfo=dt.timezone.utc)
OLD, NEW = "2026-01-01 09:00:00", "2026-01-19 09:00:00"
EDGE = "2026-01-06 12:00:00"  # exactly 14 days before NOW

SCHEMA = """
CREATE TABLE items (id INTEGER PRIMARY KEY, vote TEXT);
CREATE TABLE articles (item_id INTEGER PRIMARY KEY REFERENCES items (id), created TEXT, text TEXT);
CREATE TABLE pictures (
    id INTEGER PRIMARY KEY, article INTEGER REFERENCES articles (item_id) ON DELETE CASCADE);
"""


@pytest.fixture(name="db")
def _db(tmp_path):
    return DB(tmp_path / "a.db", bookmarks.SCHEMA + retention.SCHEMA + SCHEMA)


def add(db, *created):
    with db.tx() as c:
        for n, at in enumerate(created, 1):
            c.execute("INSERT INTO items VALUES (?, 'good')", (n,))
            c.execute("INSERT INTO articles VALUES (?, ?, 'words')", (n, at))
            c.execute("INSERT INTO pictures (article) VALUES (?)", (n,))


def left(db):
    return [r[0] for r in db.all("SELECT item_id FROM articles ORDER BY item_id")]


def run(db, **more):
    return retention.run(db, "articles", 14, key="item_id", **{"now": NOW, **more})


def test_only_old_unsaved_content_goes_and_nothing_beside_it(db):
    add(db, OLD, OLD, NEW)
    bookmarks.put(db, 2, True)
    assert run(db) == (1, 1) and left(db) == [2, 3]
    assert len(db.all("SELECT 1 FROM items WHERE vote = 'good'")) == 3
    assert [r[0] for r in db.all("SELECT article FROM pictures")] == [2, 3]
    line = dict(db.all("SELECT * FROM fk_retention")[0])
    assert line.pop("at") and line == {
        "id": 1,
        "content": "articles",
        "days": 14,
        "deleted": 1,
        "kept": 1,
    }


def test_exactly_fourteen_days_old_stays_and_a_second_more_goes(db):
    add(db, EDGE, "2026-01-06 11:59:59", "2026-01-06T12:00:00Z", "2026-01-06T12:59:59+01:00")
    assert run(db) == (2, 0) and left(db) == [1, 3]


def test_unsaving_an_old_item_deletes_it_at_the_next_run_not_at_once(db):
    add(db, OLD)
    bookmarks.put(db, 1, True)
    run(db)
    bookmarks.put(db, 1, False)
    assert left(db) == [1]
    bookmarks.put(db, 1, True)  # a mistaken tap, undone
    assert run(db) == (0, 1) and left(db) == [1]
    bookmarks.put(db, 1, False)
    assert run(db) == (1, 0) and left(db) == []


def test_a_dry_run_counts_and_changes_nothing(db):
    add(db, OLD, OLD, NEW)
    bookmarks.put(db, 2, True)
    assert run(db, dry=True) == (1, 1)
    assert left(db) == [1, 2, 3] and not db.all("SELECT 1 FROM fk_retention")


def test_an_item_saved_between_two_batches_is_kept(db, monkeypatch):
    monkeypatch.setattr(retention, "BATCH", 2)
    add(db, *[OLD] * 5)
    was, done = retention._record, []  # pylint: disable=protected-access

    def record(c, *what):
        # the first batch still holds the write lock: this save waits for it, then wins
        if not done:
            done.append(threading.Thread(target=bookmarks.put, args=(db, 5, True)))
            done[0].start()
        return was(c, *what)

    monkeypatch.setattr(retention, "_record", record)
    tx = DB.tx

    def turn(self):
        if done and threading.current_thread() is threading.main_thread():
            done[0].join(10)  # the save lands before the next batch begins
        return tx(self)

    monkeypatch.setattr(DB, "tx", turn)
    assert run(db) == (4, 1)
    monkeypatch.undo()
    assert left(db) == [5]
    assert [tuple(r) for r in db.all("SELECT deleted, kept FROM fk_retention")] == [(4, 1)]


def test_a_save_under_way_is_waited_for(db):
    add(db, OLD)
    inside, go = threading.Event(), threading.Event()

    def also(_c, _key, _on):
        inside.set()
        go.wait(10)

    saving = threading.Thread(target=bookmarks.put, args=(db, 1, True), kwargs={"also": also})
    saving.start()
    assert inside.wait(10)
    ran = []
    running = threading.Thread(target=lambda: ran.append(run(db)))
    running.start()
    running.join(0.3)
    assert running.is_alive()  # it cannot look at the bookmarks until the save is in
    go.set()
    saving.join(10)
    running.join(10)
    assert ran == [(0, 1)] and left(db) == [1]


def test_a_time_that_cannot_be_read_is_never_deleted(db):
    add(db, None, "", "soon", "2450000", 5, "12:00", "2026-13-45 00:00:00", OLD)
    assert run(db) == (1, 0) and left(db) == [1, 2, 3, 4, 5, 6, 7]


def test_nothing_goes_for_a_wrong_age_table_or_a_missing_list_of_bookmarks(db, tmp_path):
    add(db, OLD)
    for days in (0, -1, True, 1.5, None):
        with pytest.raises(ValueError):
            retention.run(db, "articles", days, key="item_id", now=NOW)
    with pytest.raises(ValueError):
        retention.run(db, "articles; DROP TABLE items", 14)
    assert left(db) == [1]
    bare = DB(tmp_path / "b.db", retention.SCHEMA + "CREATE TABLE a (id INTEGER, created TEXT);")
    bare.run("INSERT INTO a VALUES (1, ?)", OLD)
    with pytest.raises(sqlite3.OperationalError):
        retention.run(bare, "a", 14, now=NOW)
    assert len(bare.all("SELECT 1 FROM a")) == 1


def test_rows_something_depends_on_stop_the_run_and_stay(db):
    add(db, OLD)
    db.run("ALTER TABLE items ADD COLUMN created TEXT")
    db.run("UPDATE items SET created = ?", OLD)
    with pytest.raises(sqlite3.IntegrityError):
        retention.run(db, "items", 14, now=NOW)
    assert len(db.all("SELECT 1 FROM items")) == 1 and not db.all("SELECT 1 FROM fk_retention")


def test_a_table_whose_rows_take_one_another_is_refused_and_keeps_them_all(db):
    db.run(
        "CREATE TABLE posts (id INTEGER PRIMARY KEY, created TEXT,"
        " parent INTEGER REFERENCES posts (id) ON DELETE CASCADE)"
    )
    db.run("INSERT INTO posts VALUES (1, ?, NULL), (2, ?, 1), (3, ?, 1)", OLD, OLD, NEW)
    bookmarks.put(db, 2, True)
    with pytest.raises(ValueError):
        retention.run(db, "posts", 14, now=NOW)
    assert len(db.all("SELECT 1 FROM posts")) == 3 and not db.all("SELECT 1 FROM fk_retention")


def test_a_time_with_no_zone_is_utc(db, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        add(db, EDGE, "2026-01-06 11:59:59")
        assert run(db, now=NOW.replace(tzinfo=None)) == (1, 0) and left(db) == [1]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_key_the_app_makes_from_a_column_named_like_ours(db):
    db.run("CREATE TABLE notes (key TEXT, saved INTEGER, created TEXT)")
    db.run("INSERT INTO notes VALUES ('7', 0, ?), ('8', 0, ?)", OLD, OLD)
    bookmarks.put(db, "note/7", True)
    assert retention.run(db, "notes", 14, key="'note/' || key", now=NOW) == (1, 1)
    assert [r[0] for r in db.all("SELECT key FROM notes")] == ["7"]


def work(tmp_path, monkeypatch, size):
    """SQLite's steps, in hundreds, for a run over ``size`` old articles, the first half saved."""
    db = DB(tmp_path / f"{size}.db", bookmarks.SCHEMA + retention.SCHEMA + SCHEMA)
    add(db, *[OLD] * size)
    with db.tx() as c:
        # without it SQLite reads every picture for each article deleted, whatever a run does
        c.execute("CREATE INDEX pictures_article ON pictures (article)")
        c.execute(
            "INSERT INTO fk_bookmarks SELECT item_id, 1, ? FROM articles WHERE item_id <= ?",
            (OLD, size // 2),
        )
    ticks, tx = [], DB.tx

    @contextmanager
    def counted(self):
        with tx(self) as c:
            c.set_progress_handler(lambda: ticks.append(1), 100)  # append's None: carry on
            yield c

    with monkeypatch.context() as m:
        m.setattr(DB, "tx", counted)
        assert run(db) == (size // 2, size // 2)
    assert left(db) == list(range(1, size // 2 + 1))
    line = db.all("SELECT deleted, kept FROM fk_retention")
    assert [tuple(r) for r in line] == [(size // 2, size // 2)]
    return len(ticks)


def test_twice_the_articles_is_twice_the_work_when_the_oldest_are_saved(tmp_path, monkeypatch):
    small, middle, large = (work(tmp_path, monkeypatch, n) for n in (500, 1000, 2000))
    assert small > 100  # it did count
    assert middle < 2.6 * small and large < 2.6 * middle  # four times, when each batch began again


def test_an_item_saved_after_its_batch_was_chosen_is_kept_and_counted(db, monkeypatch):
    monkeypatch.setattr(retention, "BATCH", 2)
    add(db, *[OLD] * 5)
    tx, saves = DB.tx, [3]

    @contextmanager
    def late(self):
        with tx(self) as c:

            def seen(sql):
                # the second batch is chosen and its lock not yet taken
                if sql == "BEGIN IMMEDIATE" and len(left(db)) == 3 and saves:
                    bookmarks.put(db, saves.pop(), True)

            if saves:
                c.set_trace_callback(seen)
            yield c

    monkeypatch.setattr(DB, "tx", late)
    assert run(db) == (4, 1) and not saves
    assert left(db) == [3]


def test_an_item_unsaved_once_the_run_has_passed_it_waits_for_the_next(db, monkeypatch):
    monkeypatch.setattr(retention, "BATCH", 2)
    add(db, *[OLD] * 5)
    bookmarks.put(db, 1, True)
    tx, opened = DB.tx, []

    def turn(self):
        opened.append(1)
        if len(opened) == 2:  # the second batch is about to begin
            monkeypatch.undo()
            bookmarks.put(db, 1, False)
        return tx(self)

    monkeypatch.setattr(DB, "tx", turn)
    assert run(db) == (4, 1) and left(db) == [1]
    assert run(db) == (1, 0) and left(db) == []


def test_rows_taken_through_another_table_or_a_trigger_are_refused_too(db):
    db.run("CREATE TABLE posts (id INTEGER PRIMARY KEY, created TEXT, parent INTEGER)")
    db.run("INSERT INTO posts VALUES (1, ?, NULL), (2, ?, 1)", OLD, OLD)
    db.run(
        "CREATE TRIGGER replies AFTER DELETE ON posts"
        " BEGIN DELETE FROM posts WHERE parent = old.id; END"
    )
    db.run(
        "CREATE TABLE threads (id INTEGER PRIMARY KEY, created TEXT,"
        " link INTEGER REFERENCES links (id) ON DELETE CASCADE)"
    )
    db.run(
        "CREATE TABLE links (id INTEGER PRIMARY KEY,"
        " thread INTEGER REFERENCES threads (id) ON DELETE CASCADE)"
    )
    db.run("INSERT INTO threads VALUES (1, ?, NULL)", OLD)
    db.run("INSERT INTO links VALUES (1, 1)")
    db.run("INSERT INTO threads VALUES (2, ?, 1)", OLD)
    bookmarks.put(db, 2, True)
    for table in ("posts", "threads"):
        with pytest.raises(ValueError):
            retention.run(db, table, 14, now=NOW)
        assert len(db.all(f"SELECT 1 FROM {table}")) == 2
    assert not db.all("SELECT 1 FROM fk_retention")


def table(db, *rows, more="", then=""):
    """A table ``t`` of (id, created, slug) rows, with the app's own trigger on a delete."""
    db.run(f"CREATE TABLE t (id INTEGER PRIMARY KEY, created TEXT, slug TEXT {more})")
    with db.tx() as c:
        c.executemany("INSERT INTO t VALUES (?, ?, ?)", rows)
    if then:
        db.run(f"CREATE TRIGGER app AFTER DELETE ON t BEGIN {then}; END")


def test_rows_added_during_a_run_wait_for_the_next_so_it_ends(db, monkeypatch):
    table(
        db,
        *[(n, OLD, "") for n in range(1, 61)],
        then="INSERT INTO t (created, slug) VALUES (old.created, 'tomb')",
    )
    tx, opened = DB.tx, []

    def turn(self):
        opened.append(1)
        assert len(opened) < 20, "the run does not end"
        return tx(self)

    with monkeypatch.context() as m:
        m.setattr(DB, "tx", turn)
        assert retention.run(db, "t", 14, now=NOW) == (60, 0)
    assert db.all("SELECT COUNT(*) FROM t WHERE slug = 'tomb'")[0][0] == 60


@pytest.mark.parametrize(
    "more, then",
    [
        ("UNIQUE", "UPDATE OR REPLACE t SET slug = 'c' WHERE id = 2"),
        ("UNIQUE", "INSERT OR REPLACE INTO t VALUES (2, '2026-01-19 09:00:00', 'c')"),
        ("UNIQUE ON CONFLICT REPLACE", "UPDATE t SET slug = 'c' WHERE id = 2"),
        # rows added as well, so the table does not look as if too many had gone
        (
            "UNIQUE",
            "UPDATE OR REPLACE t SET slug = 'c' WHERE id = 2;"
            " INSERT INTO t (created) VALUES (old.created), (old.created)",
        ),
    ],
)
def test_a_saved_row_a_trigger_replaces_stops_the_run(db, more, then):
    table(db, (1, OLD, "a"), (2, NEW, "b"), (3, NEW, "c"), more=more, then=then)
    bookmarks.put(db, 3, True)
    with pytest.raises(ValueError):
        retention.run(db, "t", 14, now=NOW)
    assert [r[0] for r in db.all("SELECT id FROM t ORDER BY id")] == [1, 2, 3]


def test_a_collation_in_the_key_still_finds_what_is_saved(db):
    table(db, (1, OLD, "A"), (2, OLD, "B"))
    bookmarks.put(db, "a", True)
    for dry in (True, False):
        ran = retention.run(db, "t", 14, key="slug COLLATE NOCASE", now=NOW, dry=dry)
        assert ran == (1, 1)
    assert [r[0] for r in db.all("SELECT slug FROM t")] == ["A"]


def test_a_virtual_table_is_cleared_too(db):
    db.run("CREATE VIRTUAL TABLE words USING fts5 (name, created)")
    db.run("INSERT INTO words VALUES ('a', ?), ('b', ?), ('c', ?)", OLD, OLD, NEW)
    bookmarks.put(db, "b", True)
    assert retention.run(db, "words", 14, key="name", now=NOW) == (1, 1)
    assert [r[0] for r in db.all("SELECT name FROM words ORDER BY name")] == ["b", "c"]


def test_a_column_named_rowid_is_only_a_column(db):
    db.run("CREATE TABLE odd (name TEXT, created TEXT, rowid TEXT)")
    bad = "0) OR (1=1"
    rows = [("a", OLD, bad), ("b", OLD, bad), ("c", NEW, "x")]
    with db.tx() as c:
        c.executemany("INSERT INTO odd VALUES (?, ?, ?)", rows)
    bookmarks.put(db, "b", True)  # it shares its value with one that goes
    assert retention.run(db, "odd", 14, key="name", now=NOW) == (1, 1)
    assert [r[0] for r in db.all("SELECT name FROM odd ORDER BY name")] == ["b", "c"]


def test_the_first_and_last_rowid_there_can_be_are_reached(db, monkeypatch):
    monkeypatch.setattr(retention, "BATCH", 1)
    table(db, (-(2**63), OLD, ""), (0, OLD, ""), (2**63 - 1, OLD, ""))
    assert retention.run(db, "t", 14, now=NOW) == (3, 0)


def test_an_item_fetched_again_after_its_batch_was_chosen_is_kept(db, monkeypatch):
    add(db, OLD, OLD)
    tx, fresh = DB.tx, [1]

    @contextmanager
    def late(self):
        with tx(self) as c:

            def seen(sql):
                if sql == "BEGIN IMMEDIATE" and fresh:
                    db.run("UPDATE articles SET created = ? WHERE item_id = ?", NEW, fresh.pop())

            if fresh:
                c.set_trace_callback(seen)
            yield c

    monkeypatch.setattr(DB, "tx", late)
    assert run(db) == (1, 0) and not fresh  # young now, so neither deleted nor kept as saved
    assert left(db) == [1]


@pytest.mark.parametrize(
    "then",
    [
        "UPDATE OR REPLACE t SET slug = 'c' WHERE id = 2",
        # it runs before the trigger that counts, which then never sees row 1 go: one row
        # deleted and one counted, though two are gone
        "DELETE FROM t WHERE id = 3; SELECT RAISE(IGNORE)",
    ],
)
def test_a_saved_row_lost_to_a_trigger_of_the_connection_stops_the_run(tmp_path, then):
    class Own(DB):
        @contextmanager
        def tx(self):
            with super().tx() as c:
                if c.execute("SELECT 1 FROM sqlite_master WHERE name = 't'").fetchone():
                    c.execute(
                        "CREATE TEMP TRIGGER own AFTER DELETE ON main.t WHEN old.id = 1"
                        f" BEGIN {then}; END"
                    )
                yield c

    db = Own(tmp_path / "own.db", bookmarks.SCHEMA + retention.SCHEMA)
    table(db, (1, OLD, "a"), (2, NEW, "b"), (3, NEW, "c"), more="UNIQUE")
    bookmarks.put(db, 3, True)
    with pytest.raises(ValueError):
        retention.run(db, "t", 14, now=NOW)
    assert [r[0] for r in db.all("SELECT id FROM t ORDER BY id")] == [1, 2, 3]


@pytest.mark.parametrize("key", ["slug", "slug COLLATE NOCASE"])
def test_a_bookmark_with_no_key_does_not_stop_the_rest(db, key):
    table(db, (1, OLD, "a"), (2, OLD, "b"))
    bookmarks.put(db, "b", True)
    db.run("INSERT INTO fk_bookmarks VALUES (NULL, 1, ?)", OLD)  # an import by hand: put cannot
    for dry in (True, False):
        assert retention.run(db, "t", 14, key=key, now=NOW, dry=dry) == (1, 1)
    assert [r[0] for r in db.all("SELECT slug FROM t")] == ["b"]
