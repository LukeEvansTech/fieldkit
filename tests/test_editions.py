"""Old messages keep their selection even when the source rows or the latest mail change."""

import pytest
from fieldkit import editions
from fieldkit.db import DB

SCHEMA = (
    editions.SCHEMA + "CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, stamp TEXT);"
)
ITEMS = (
    "SELECT r.* FROM json_each(?) e JOIN entries r ON r.id = json_extract(e.value, '$[0]')"
    " AND r.stamp = json_extract(e.value, '$[1]') ORDER BY e.key"
)


def test_order_survives_a_restart_and_an_id_reused_by_another_item(tmp_path):
    db = DB(tmp_path / "archive", SCHEMA)
    db.run("INSERT INTO entries VALUES (1, 'a'), (2, 'b'), (3, 'c')")
    saved = editions.save(db, [(3, "c"), (2, "b"), (1, "a")])
    db = DB(db.path, SCHEMA)
    db.run("UPDATE entries SET stamp = 'another' WHERE id = 2")
    latest = editions.save(db, [])
    old = editions.read(db, str(saved), ITEMS)
    assert old is not None and old.missing == 1 and old.created
    assert [row["id"] for row in old.rows] == [3, 1]
    db.run("DELETE FROM entries")
    gone = editions.read(db, str(saved), ITEMS)
    empty = editions.read(db, str(latest), ITEMS)
    assert gone is not None and gone.missing == 3 and not gone.rows
    assert empty is not None and not empty.rows and empty.missing == 0


def test_only_explicit_unchanged_retries_reuse_the_link(tmp_path):
    db = DB(tmp_path / "archive", SCHEMA)
    saved = editions.save(db, [1, 2])
    assert editions.save(db, [1, 2], retry=saved) == saved
    assert editions.save(db, [2, 1], retry=saved) != saved
    assert editions.save(db, [1, 2]) != saved
    db.run("DELETE FROM mail_editions")
    assert editions.save(db, [1, 2], retry=saved) > saved


@pytest.mark.parametrize("key", ["", "1 ", "-1", "1.0", "١", "0", "9", "1" * 13])
def test_invalid_or_unknown_links_cannot_open_another_edition(tmp_path, key):
    db = DB(tmp_path / "archive", SCHEMA)
    editions.save(db, [])
    assert editions.read(db, key, ITEMS) is None
