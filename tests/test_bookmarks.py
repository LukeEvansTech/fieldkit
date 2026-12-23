"""Saving an item: the newest press wins, the Saved page, and the phone's routes."""

import datetime as dt
import json
import re
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import bookmarks, pages
from fieldkit.db import DB

SAME = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
OTHER = {"origin": "http://elsewhere.example", "sec-fetch-site": "cross-site"}
FIXTURE = Path(__file__).parent / "fixtures" / "phone" / "saved.json"
EARLY, LATE = "2026-01-02T07:00:00.000Z", "2026-01-02T08:00:00.000Z"


@pytest.fixture(name="db")
def _db(tmp_path):
    db = DB(tmp_path / "a.db", bookmarks.SCHEMA + "CREATE TABLE items (id INTEGER, name TEXT);")
    db.run("INSERT INTO items VALUES (1, 'Trains return'), (2, '<b>Rain</b>'), (3, 'Harbour')")
    return db


@pytest.fixture(name="web")
def _web(tmp_path, db):
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [("saved", "Saved", "/saved")])

    def items(keys):
        marks = ",".join("?" * len(keys))
        rows = db.all(f"SELECT * FROM items WHERE id IN ({marks})", *keys)  # nosec B608
        bad = {3: "javascript:alert(1)"}
        return [
            {"key": r["id"], "name": r["name"], "url": bad.get(r["id"], f"/items/{r['id']}")}
            for r in rows
        ]

    bookmarks.page(app, tpl, db=lambda: db, items=items, per_page=2)
    return TestClient(app)


def rows(db):
    return [tuple(r) for r in db.all("SELECT key, saved, at FROM fk_bookmarks ORDER BY key")]


def test_saving_twice_is_saving_once(db):
    told = []
    also = lambda c, key, on: told.append((key, on))  # noqa: E731  pylint: disable=C3001
    first = bookmarks.put(db, 1, True, EARLY, also)
    assert bookmarks.put(db, 1, True, EARLY, also) == first == (True, "2026-01-02 07:00:00.000")
    assert rows(db) == [("1", 1, "2026-01-02 07:00:00.000")] and told == [("1", True)]
    bookmarks.put(db, 1, False, LATE, also)
    assert told == [("1", True), ("1", False)] and not bookmarks.saved(db, [1])


def test_a_press_older_than_the_one_on_record_changes_nothing(db):
    bookmarks.put(db, 1, False, LATE)  # on the web, while the phone had no signal
    assert bookmarks.put(db, 1, True, EARLY) == (False, "2026-01-02 08:00:00.000")
    assert bookmarks.saved(db, [1]) == {}
    # presses one phone kept, in order and then again: the last one stands
    for on, at in ((True, EARLY), (False, LATE), (True, EARLY)):
        bookmarks.put(db, 2, on, at)
    assert bookmarks.saved(db, [1, 2]) == {}


def test_a_newer_save_holds_against_an_unsave_sent_between_the_two(db):
    bookmarks.put(db, 1, True, "2026-01-02T06:00:00Z")
    bookmarks.put(db, 1, True, LATE)
    assert bookmarks.put(db, 1, False, EARLY).saved


def test_a_fast_clock_does_not_win_for_ever(db):
    assert bookmarks.put(db, 1, True, "2999-01-01T00:00:00Z").at < "2999"
    assert not bookmarks.put(db, 1, False).saved
    # another zone is the same moment
    assert bookmarks.put(db, 2, True, "2026-01-02T08:00:00+01:00").at == "2026-01-02 07:00:00.000"
    for bad in ("soon", ""):
        with pytest.raises(ValueError):
            bookmarks.put(db, 1, True, bad)
    with pytest.raises(ValueError):
        bookmarks.put(db, "", True)


@pytest.mark.parametrize("off", [dt.timedelta(minutes=5), dt.timedelta(minutes=-5)])
def test_a_wrong_clock_cannot_bring_an_old_press_back(web, db, off):
    now = dt.datetime.now(dt.timezone.utc)

    def send(on, pressed):  # seconds ago, by a phone whose clock is wrong by ``off``
        clock = [(now + off - dt.timedelta(seconds=s)).isoformat() for s in (pressed, 0)]
        body = {"saved": on, "at": clock[0], "sent": clock[1]}
        return web.put("/api/v1/saved/1", json=body).json()["saved"]

    assert send(False, 60) is False  # its answer is lost
    bookmarks.put(db, 1, True, now - dt.timedelta(seconds=30))  # saved on the web since
    assert send(False, 60) is True  # sent again
    assert send(False, 10) is False
    assert send(True, 20) is False  # out of order


def test_a_slow_request_does_not_make_its_press_newer(web):
    now = dt.datetime.now(dt.timezone.utc)

    def send(on, pressed, sent):  # seconds ago, by a right clock
        at, left = ((now - dt.timedelta(seconds=s)).isoformat() for s in (pressed, sent))
        return web.put("/api/v1/saved/1", json={"saved": on, "at": at, "sent": left}).json()

    assert send(True, 5, 5)["saved"] is True  # five seconds on its way
    assert send(False, 4, 0)["saved"] is False  # pressed a second after it


def test_two_presses_at_once_leave_the_newer_one(db):
    inside, go = threading.Event(), threading.Event()

    def also(_c, _key, _on):
        inside.set()
        go.wait(10)

    newer = threading.Thread(target=bookmarks.put, args=(db, 1, True, LATE, also))
    newer.start()
    assert inside.wait(10)
    older = threading.Thread(target=bookmarks.put, args=(db, 1, False, EARLY))
    older.start()
    older.join(0.3)  # it waits to read what is on record
    go.set()
    newer.join(10)
    older.join(10)
    assert rows(db) == [("1", 1, "2026-01-02 08:00:00.000")]


def test_what_also_raises_undoes_the_save_and_what_it_wrote(db):
    def also(c, key, _on):
        c.execute("DELETE FROM items WHERE id = ?", (key,))
        raise RuntimeError("no copy")

    with pytest.raises(RuntimeError):
        bookmarks.put(db, 1, True, also=also)
    assert rows(db) == [] and db.one("SELECT 1 FROM items WHERE id = 1")


def test_saved_answers_inside_the_apps_own_transaction(db):
    bookmarks.put(db, 1, True)
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        assert list(bookmarks.saved(c, [1, 2])) == ["1"]


def test_the_page_lists_the_last_saved_first_and_keeps_one_that_is_gone(web, db):
    assert "Nothing saved yet" in web.get("/saved").text
    for n, key in enumerate((1, 2, 9)):
        bookmarks.put(db, key, True, f"2026-01-02T0{n}:00:00Z")
    html = web.get("/saved").text
    assert html.index(bookmarks.GONE) < html.index("&lt;b&gt;Rain&lt;/b&gt;")
    assert "Trains return" not in html and "Trains return" in web.get("/saved?page=2").text
    assert 'aria-label="Unsave: ' + bookmarks.GONE in html  # it can still be taken off
    bookmarks.put(db, 3, True)
    html = web.get("/saved").text
    assert "Harbour" in html and "javascript:" not in html


def test_the_button_saves_and_the_page_offers_undo(web, db):
    def post(**form):
        return web.post("/saved", data=form, headers=SAME, follow_redirects=False)

    done = post(key="1", saved="1", back="/items/1?from=today")
    assert done.status_code == 303 and done.headers["location"] == "/items/1?from=today"
    assert list(bookmarks.saved(db, [1])) == ["1"]
    back = re.search(r'name="back" value="([^"]+)"', web.get("/saved").text)
    assert back and back[1] == "/saved?unsaved=1"
    done = post(key="1", saved="0", back=back[1])
    html = web.get(done.headers["location"]).text
    assert "Unsaved: Trains return" in html and "Undo" in html
    assert post(key="1", saved="1").headers["location"] == "/saved"  # undone
    assert "Undo" not in web.get("/saved?unsaved=1").text  # an old address offers nothing
    assert "Undo" not in web.get("/saved?unsaved=9").text


def test_the_button_refuses_what_is_not_its_own(web, db):
    ok = {"key": "1", "saved": "1"}
    assert web.post("/saved", data=ok, headers=OTHER).status_code == 403
    for form in (
        {"key": "1"},
        {"key": "1", "saved": "yes"},
        {"key": "", "saved": "1"},
        {"key": "x" * 501, "saved": "1"},
        {**ok, "back": "//elsewhere.example"},
        {**ok, "back": "https://elsewhere.example/"},
        {**ok, "back": "/a\r\nX: y"},
    ):
        assert web.post("/saved", data=form, headers=SAME).status_code == 400
    assert web.post("/saved", data={"key": "9", "saved": "1"}, headers=SAME).status_code == 404
    big = {**ok, "back": "/" + "x" * pages.MAIL_FORM}
    assert web.post("/saved", data=big, headers=SAME).status_code == 413
    assert rows(db) == []


def test_the_phone_saves_lists_and_is_told_what_is_on_record(web):
    def put(key, **body):
        return web.put(f"/api/v1/saved/{key}", json=body)

    assert put("1", saved=True, at=EARLY).json() == {
        "key": "1",
        "saved": True,
        "saved_at": "2026-01-02T07:00:00Z",
    }
    assert put("1", saved=False, at=LATE).json()["saved"] is False
    late = put("1", saved=True, at=EARLY)  # sent again, long after
    assert late.status_code == 200 and late.json()["saved"] is False
    assert put("1", saved=True).json()["saved"] is True
    assert web.get("/api/v1/saved?page=2").json()["items"] == []
    assert list(web.get("/api/v1/saved?page=x").json()) == ["error"]


def test_the_phones_list_is_the_fixture_the_swift_package_decodes(tmp_path, db):
    app, tpl = FastAPI(), Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [])
    one = {"key": 1, "name": "Trains return", "url": "/items/1", "photo": "/photos/1.jpg"}
    one["facts"] = "Example Rail News"
    bookmarks.page(app, tpl, db=db, items=lambda _keys: [one])
    bookmarks.put(db, 9, True, EARLY)
    bookmarks.put(db, 1, True, LATE)
    assert TestClient(app).get("/api/v1/saved").json() == json.loads(FIXTURE.read_text())


def test_the_phone_is_refused_in_the_familys_shape(web, db):
    first, last = "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"
    times = [("soon", None), (5, None), (EARLY, "later"), (first, None), (last, None)]
    wrong = [{"saved": True, "at": at, "sent": sent} for at, sent in [*times, (first, last)]]
    for body in ({}, {"saved": 1}, [], *wrong):
        got = web.put("/api/v1/saved/1", json=body)
        assert got.status_code == 400 and list(got.json()) == ["error"]
    assert web.put("/api/v1/saved/9", json={"saved": True}).json() == {"error": bookmarks.GONE}
    assert web.put("/api/v1/saved/1", json={"saved": True}, headers=OTHER).status_code == 403
    assert rows(db) == []
    assert web.put("/api/v1/saved/9", json={"saved": False}).status_code == 200  # gone, unsaved


def test_a_key_that_is_an_address_works(tmp_path, db):
    app, tpl = FastAPI(), Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [])
    bookmarks.page(app, tpl, db=db, items=lambda keys: [{"key": k, "name": k} for k in keys])
    key = "https://shop.example/a b?c=1#d"
    got = TestClient(app).put(
        "/api/v1/saved/https%3A%2F%2Fshop.example%2Fa%20b%3Fc%3D1%23d", json={"saved": True}
    )
    assert got.json()["key"] == key and list(bookmarks.saved(db, [key])) == [key]
