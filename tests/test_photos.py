"""Photos for owned items: links to fetch, a fetch that resumes, and a photo that was given."""

import pytest
from fieldkit import images, photos
from fieldkit.db import DB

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
    assert row(db, "K1") == {"url": B, "photo": "a.jpg", "fetched": A}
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


def test_a_photo_given_between_the_read_and_the_write_keeps_its_place(db, monkeypatch):
    photos.links(db, {"K1": A})
    one = db.one

    def read_then_give(sql, *args):
        old = one(sql, *args)
        photos.give(db, "K1", "mine.jpg")
        return old

    monkeypatch.setattr(db, "one", read_then_give)
    photos.links(db, {"K1": B})
    assert row(db, "K1") == {"url": "", "photo": "mine.jpg", "fetched": ""}
