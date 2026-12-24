"""Judging what a baseline stored: the cap, the unchanged guard and the result line."""

import pytest
from fieldkit import seen
from fieldkit.db import DB

SCHEMA = """CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, image TEXT, judged TEXT, liked INTEGER);"""
WAITING = "SELECT * FROM listings WHERE judged IS NULL ORDER BY id"
SAME = ("name", "image")


def _db(tmp_path, names):
    db = DB(tmp_path / "test.db", SCHEMA)
    for name in names:
        db.run("INSERT INTO listings (name) VALUES (?)", name)
    return db


def _store(db):
    return lambda row, liked: seen.store_unchanged(
        db, "listings", row, {"liked": liked, "judged": "now"}, SAME
    )


def test_the_cap_bounds_the_judge_and_the_rest_are_left(tmp_path):
    db = _db(tmp_path, "abcde")
    asked = []
    done = seen.backlog(
        lambda: db.all(WAITING), lambda r: asked.append(r["name"]) or 3, _store(db), 2
    )
    assert asked == ["a", "b"]
    assert done == (2, 3, False)
    assert done.line() == "backlog: 2 judged, 3 left"
    assert done.line("mail sent") == "backlog: 2 judged, 3 left, mail sent"
    assert [r["liked"] for r in db.all("SELECT liked FROM listings ORDER BY id")][:3] == [
        3,
        3,
        None,
    ]


def test_no_answer_spends_the_cap_and_a_row_not_asked_does_not(tmp_path):
    db = _db(tmp_path, ["free", "down", "ok", "late"])
    answers = {"free": seen.NOT_ASKED, "down": None, "ok": 1, "late": 1}
    done = seen.backlog(lambda: db.all(WAITING), lambda r: answers[r["name"]], _store(db), 2)
    assert done == (1, 3, False)  # free cost nothing, down and ok were the two asked


def test_nothing_judged_fails_unless_nothing_waited_or_the_cap_was_zero(tmp_path):
    db = _db(tmp_path, "ab")

    def waiting():
        return db.all(WAITING)

    down = seen.backlog(waiting, lambda r: None, _store(db), 5)
    assert down == (0, 2, True)
    assert (
        down.line("mail none") == "backlog: 0 judged, 2 left, mail none; failed: nothing was judged"
    )
    assert not seen.backlog(waiting, lambda r: 1, _store(db), 0).failed
    assert seen.backlog(waiting, lambda r: 1, _store(db), 5) == (2, 0, False)
    assert seen.backlog(waiting, lambda r: 1, _store(db), 5) == (0, 0, False)


def test_a_listing_changed_or_judged_since_it_was_read_keeps_its_own_data(tmp_path):
    db = _db(tmp_path, ["renamed", "judged", "same"])
    renamed, judged, same = db.all(WAITING)
    db.run("UPDATE listings SET name = 'new name' WHERE id = ?", renamed["id"])
    db.run("UPDATE listings SET judged = 'sweep', liked = 0 WHERE id = ?", judged["id"])
    store = _store(db)
    assert not store(renamed, 3)
    assert not store(judged, 3)
    assert store(same, 3)  # its image is NULL on both sides: still the same
    assert not store(same, 1)  # and only once
    rows = db.all("SELECT judged, liked FROM listings ORDER BY id")
    assert [tuple(r) for r in rows] == [(None, None), ("sweep", 0), ("now", 3)]


def test_a_changed_listing_is_left_for_the_next_run(tmp_path):
    db = _db(tmp_path, "ab")

    def judge(_row):  # a sweep renames the listing while the model is asked
        db.run("UPDATE listings SET name = 'moved' WHERE id = 1")
        return 2

    assert seen.backlog(lambda: db.all(WAITING), judge, _store(db), 5) == (1, 1, False)


@pytest.mark.parametrize("bad", ["listings; DROP TABLE listings", "", "a b"])
def test_names_are_names(tmp_path, bad):
    db = _db(tmp_path, "a")
    row = db.one(WAITING)
    for args in [(bad, row, {"judged": 1}, SAME), ("listings", row, {bad: 1}, SAME)]:
        with pytest.raises(ValueError, match="name"):
            seen.store_unchanged(db, *args)
    with pytest.raises(ValueError, match="name"):
        seen.store_unchanged(db, "listings", row, {"judged": 1}, [bad])
    with pytest.raises(ValueError, match="name"):
        seen.store_unchanged(db, "listings", row, {"judged": 1}, SAME, unjudged=bad)


@pytest.mark.parametrize("values", [{}, {"liked": 1}, {"liked": 1, "judged": None}])
def test_values_must_fill_the_unjudged_column(tmp_path, values):
    db = _db(tmp_path, "a")
    with pytest.raises(ValueError, match="must fill 'judged'"):
        seen.store_unchanged(db, "listings", db.one(WAITING), values, SAME)
    assert len(db.all(WAITING)) == 1
