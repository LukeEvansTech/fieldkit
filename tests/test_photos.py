"""Photos for owned items: links to fetch, a fetch that resumes, and a photo that was given."""

import sqlite3

import pytest
from fieldkit import images, photos
from fieldkit.db import DB, add_column

A, B = "https://shop.example/a.jpg", "https://shop.example/b.jpg"


@pytest.fixture(name="db")
def _db(tmp_path):
    return DB(tmp_path / "a.db", photos.SCHEMA)


def row(db, item):
    return dict(db.one("SELECT url, photo, fetched FROM piece_photos WHERE id = ?", item))


def test_links_count_what_changed_and_refuse_all_for_one_bad_link(db):
    assert photos.links(db, {"K1": A, "K2": A}) == 2
    assert photos.links(db, {"K1": A, "K2": B}) == 1
    for bad in ({"K3": "http://shop.example/a.jpg", "K4": A}, {"K3": 1}, {1: A}, [A]):
        with pytest.raises(ValueError):
            photos.links(db, bad)
    assert db.one("SELECT COUNT(*) n FROM piece_photos")["n"] == 2


def test_fetch_keeps_the_old_photo_until_the_new_one_is_in(db, tmp_path, monkeypatch):
    got = {A: "a.jpg", B: ""}
    asked = []

    def download(url, img_dir, referer=""):
        asked.append((url, img_dir, referer))
        return got[url]

    monkeypatch.setattr(images, "download", download)
    photos.links(db, {"K1": A})
    photos.fetch(db, tmp_path)
    assert row(db, "K1") == {"url": A, "photo": "a.jpg", "fetched": A}
    assert asked == [(A, tmp_path, A)]

    photos.fetch(db, tmp_path)  # nothing owed: nothing asked for
    assert len(asked) == 1

    photos.links(db, {"K1": B})
    photos.fetch(db, tmp_path)  # the new link fails: the old photo stays, the link stays owed
    assert row(db, "K1") == {"url": B, "photo": "a.jpg", "fetched": f"try 1: {B}"}
    got[B] = "b.jpg"
    photos.fetch(db, tmp_path)  # as a restart would call it
    assert row(db, "K1") == {"url": B, "photo": "b.jpg", "fetched": B}


def test_a_given_photo_is_kept_from_links_and_from_a_fetch_under_way(db, tmp_path, monkeypatch):
    photos.links(db, {"K1": A, "K2": A})
    photos.give(db, "K1", "mine.jpg")
    assert photos.links(db, {"K1": B}) == 0
    assert row(db, "K1") == {"url": "", "photo": "mine.jpg", "fetched": ""}

    def download(*_asked, **_how):  # the photo is given while its link is being fetched
        photos.give(db, "K2", "mine.jpg")
        return "a.jpg"

    monkeypatch.setattr(images, "download", download)
    photos.fetch(db, tmp_path)
    assert row(db, "K2") == {"url": "", "photo": "mine.jpg", "fetched": ""}

    photos.give(db, "K3", "first.jpg")  # an item with no row yet
    assert row(db, "K3")["photo"] == "first.jpg"


def test_a_link_changed_during_its_fetch_is_still_owed(db, tmp_path, monkeypatch):
    photos.links(db, {"K1": A})

    def download(*_asked, **_how):
        photos.links(db, {"K1": B})
        return "a.jpg"

    monkeypatch.setattr(images, "download", download)
    photos.fetch(db, tmp_path)
    assert row(db, "K1") == {"url": B, "photo": "", "fetched": ""}


def test_a_photo_given_just_before_the_write_keeps_its_place_and_is_not_counted(db, monkeypatch):
    photos.links(db, {"K1": A, "K2": A})
    tx = db.tx

    def give_then_write():
        monkeypatch.setattr(db, "tx", tx)
        photos.give(db, "K1", "mine.jpg")
        return tx()

    monkeypatch.setattr(db, "tx", give_then_write)
    assert photos.links(db, {"K1": B, "K2": B}) == 1
    assert row(db, "K1") == {"url": "", "photo": "mine.jpg", "fetched": ""}


def test_links_are_one_transaction_and_count_only_changed_rows(db, monkeypatch):
    photos.links(db, {"same": A, "moved": A})
    photos.give(db, "mine", "mine.jpg")
    opened = []
    tx = db.tx
    monkeypatch.setattr(db, "tx", lambda: opened.append(1) or tx())
    new = {f"N{i}": A for i in range(100)}
    assert photos.links(db, new | {"same": A, "moved": B, "mine": B}) == 101
    assert len(opened) == 1
    assert row(db, "mine") == {"url": "", "photo": "mine.jpg", "fetched": ""}
    assert photos.links(db, {}) == 0


def test_links_that_fail_halfway_change_nothing(db):
    photos.links(db, {"K1": A})
    db.run(
        "CREATE TRIGGER full BEFORE INSERT ON piece_photos WHEN NEW.id = 'K3'"
        " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    with pytest.raises(sqlite3.Error):
        photos.links(db, {"K1": B, "K2": A, "K3": A, "K4": A})
    assert [r["id"] for r in db.all("SELECT id FROM piece_photos")] == ["K1"]
    assert row(db, "K1")["url"] == A


def test_a_photo_that_stops_the_app_is_tried_three_times_then_reported(
    db, tmp_path, monkeypatch, caplog
):
    asked = []

    def download(url, *_asked, **_how):
        asked.append(url)
        if url == A:
            raise SystemExit  # the process dies: nothing after the download runs
        return "b.jpg"

    monkeypatch.setattr(images, "download", download)
    photos.links(db, {"K1": A, "K2": B})
    for n in (1, 2, 3):
        with pytest.raises(SystemExit):
            photos.fetch(DB(db.path, photos.SCHEMA), tmp_path)  # each start opens it again
        assert row(db, "K1") == {"url": A, "photo": "", "fetched": f"try {n}: {A}"}
    photos.fetch(db, tmp_path)  # the link behind it gets its turn
    assert asked == [A, A, A, B]
    assert row(db, "K2")["photo"] == "b.jpg"
    assert "no more tries: 1" in caplog.text
    assert "shop.example" not in caplog.text

    assert photos.links(db, {"K1": A}) == 0  # the same link again is no new try
    photos.fetch(db, tmp_path)
    assert len(asked) == 4


def test_a_link_that_fails_is_reported_from_its_last_try_on(db, tmp_path, monkeypatch, caplog):
    asked = []
    monkeypatch.setattr(images, "download", lambda url, *_a, **_k: asked.append(url) or "")
    photos.links(db, {"K1": A})
    photos.fetch(db, tmp_path, tries=2)
    assert "no more tries" not in caplog.text
    for _ in range(2):
        caplog.clear()
        photos.fetch(db, tmp_path, tries=2)
        assert "no more tries: 1" in caplog.text
    assert len(asked) == 2


def test_a_photo_given_during_the_last_try_is_not_reported(db, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(images, "download", lambda *_a, **_k: photos.give(db, "K1", "me.jpg") or "")
    photos.links(db, {"K1": A})
    photos.fetch(db, tmp_path, tries=1)
    assert row(db, "K1")["photo"] == "me.jpg"
    assert "no more tries" not in caplog.text


def test_a_changed_link_starts_from_zero(db, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(images, "download", lambda url, *_a, **_k: asked.append(url) or "")
    photos.links(db, {"K1": A})
    for _ in range(4):
        photos.fetch(db, tmp_path)
    assert asked == [A] * 3
    photos.links(db, {"K1": B})
    assert row(db, "K1")["fetched"] == ""
    photos.links(db, {"K1": A})  # back again before the other was tried
    for _ in range(4):
        photos.fetch(db, tmp_path)
    assert asked == [A] * 6


def test_a_photo_given_after_the_read_is_neither_marked_nor_fetched(db, tmp_path, monkeypatch):
    photos.links(db, {"K1": A, "K2": A, "K3": A})
    asked = []

    def download(url, *_asked, **_how):  # while the first is fetched, the other two change
        asked.append(url)
        photos.give(db, "K2", "mine.jpg")
        photos.links(db, {"K3": B})
        return "a.jpg"

    monkeypatch.setattr(images, "download", download)
    photos.fetch(db, tmp_path)
    assert asked == [A]
    assert row(db, "K2") == {"url": "", "photo": "mine.jpg", "fetched": ""}
    assert row(db, "K3") == {"url": B, "photo": "", "fetched": ""}


def test_a_try_another_process_recorded_after_the_read_is_not_made_twice(db, tmp_path, monkeypatch):
    photos.links(db, {"K1": A, "K2": B})
    asked = []

    def download(url, *_asked, **_how):  # while the first is fetched, the other process tries K2
        asked.append(url)
        db.run("UPDATE piece_photos SET fetched = ? WHERE id = 'K2'", f"try 1: {B}")
        return "a.jpg"

    monkeypatch.setattr(images, "download", download)
    photos.fetch(db, tmp_path)
    assert asked == [A]
    assert row(db, "K2") == {"url": B, "photo": "", "fetched": f"try 1: {B}"}


@pytest.mark.parametrize("okimono", [False, True])
def test_a_database_an_app_or_an_earlier_release_wrote_works_as_it_is(
    tmp_path, monkeypatch, okimono
):
    """The rows of 0.102 and later, Endgame's with its tries, and Okimono's extra column."""
    before = DB(
        tmp_path / "old.db",
        "CREATE TABLE piece_photos (id TEXT PRIMARY KEY, url TEXT NOT NULL DEFAULT '',"
        " photo TEXT NOT NULL DEFAULT '', fetched TEXT NOT NULL DEFAULT '');",
    )
    with before.tx() as c:
        if okimono:
            add_column(c, "piece_photos", "attempt", "TEXT NOT NULL DEFAULT ''")
        c.executemany(
            "INSERT INTO piece_photos (id, url, photo, fetched) VALUES (?, ?, ?, ?)",
            [
                ("done", A, "a.jpg", A),
                ("owed", A, "", ""),
                ("moved", B, "a.jpg", A),
                ("given", "", "mine.jpg", ""),
                ("twice", A, "", f"try 2: {A}"),
                ("spent", A, "old.jpg", f"try 3: {A}"),
                ("newer", B, "", f"try 3: {A}"),
            ],
        )
        if okimono:
            c.execute("UPDATE piece_photos SET attempt = 'start' WHERE id = 'owed'")
    db = DB(before.path, photos.SCHEMA)
    monkeypatch.setattr(images, "download", lambda *_a, **_k: "new.jpg")
    photos.fetch(db, tmp_path)
    got = {r["id"]: (r["photo"], r["fetched"]) for r in db.all("SELECT * FROM piece_photos")}
    assert got == {
        "done": ("a.jpg", A),
        "owed": ("new.jpg", A),
        "moved": ("new.jpg", B),
        "given": ("mine.jpg", ""),
        "twice": ("new.jpg", A),
        "spent": ("old.jpg", f"try 3: {A}"),
        "newer": ("new.jpg", B),
    }
    assert photos.links(db, {"extra": A, "given": A}) == 1
