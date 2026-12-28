"""Pages sent to the archive: once each, the least tried first, and never in the way of a save."""

import json

import pytest
from fieldkit import archive, net
from fieldkit.db import DB

TOKEN = "invented-" + "token"


class Archive:
    """What the service holds, and what it says next instead of doing its work."""

    def __init__(self):
        self.held, self.calls, self.say, self.lose, self.bad = [], [], None, False, {}

    def __call__(self, method, url, *, json_body, bearer, **_kw):
        assert method == "POST" and url.startswith("https://api.raindrop.io/") and bearer == TOKEN
        path = url.rpartition("/v1/")[2]
        self.calls.append(path)
        link = (json_body.get("urls") or [json_body.get("link")])[0]
        if link in self.bad and path == "raindrop":
            return net.Response(self.bad[link], {}, b"{}", 0, 1, 0)
        if isinstance(self.say, int):
            return net.Response(self.say, {}, b"their words", 0, 1, 0)
        if self.say:
            raise self.say
        if path == "import/url/exists":
            at = [i for i, one in enumerate(self.held) if one["link"] == json_body["urls"][0]]
            return self.answer({"result": bool(at), "ids": at})
        self.held.append(json_body)
        if self.lose:
            raise net.GaveUp("POST api.raindrop.io: timed out")
        return self.answer({"result": True, "item": {"_id": len(self.held) - 1}})

    @staticmethod
    def answer(body):
        return net.Response(200, {}, json.dumps(body).encode(), 0, 1, 0)

    def links(self):
        return [one["link"].rpartition("/")[2] for one in self.held]


@pytest.fixture(name="there")
def _there(monkeypatch):
    service = Archive()
    monkeypatch.setattr(net, "request", service)
    return service


@pytest.fixture(name="waits", autouse=True)
def _waits(monkeypatch):
    slept = []
    monkeypatch.setattr(archive.time, "sleep", slept.append)
    return slept


@pytest.fixture(name="db")
def _db(tmp_path):
    return DB(tmp_path / "a.db", archive.SCHEMA)


def put(db, *keys):
    with db.tx() as c:
        for key in keys:
            archive.queue(c, key)


def rows(db):
    return {r["key"]: dict(r) for r in db.all("SELECT * FROM fk_archive")}


def page(key):
    return f"https://news.example/{key}", f"Story {key}"


def test_an_item_is_sent_once_with_its_address_title_and_tag(db, there):
    put(db, 1)
    assert archive.oldest(db) > 0 and not there.calls
    assert archive.run(db, TOKEN, "briefing", page) is None
    assert there.held == [
        {
            "link": "https://news.example/1",
            "title": "Story 1",
            "tags": ["briefing"],
            "pleaseParse": {},
        }
    ]
    assert rows(db)["1"]["archive_id"] == "0" and rows(db)["1"]["sent"] and not archive.oldest(db)
    with db.tx() as c:
        archive.drop(c, 1)  # the archive keeps its copy, and this its record of it
    put(db, 1)
    archive.run(db, TOKEN, "briefing", page)
    assert there.calls == ["import/url/exists", "raindrop"]


@pytest.mark.parametrize("down", [503, 429, 401, 404, net.GaveUp("POST x: timed out")])
def test_an_outage_ends_the_pass_says_why_and_costs_nothing(db, there, caplog, down):
    put(db, *range(5))
    there.say = down
    why = archive.run(db, TOKEN, "t", page)
    assert why == (f"HTTP {down}" if isinstance(down, int) else "GaveUp")
    assert len(there.calls) == archive.STOP and archive.oldest(db) > 0
    assert "their words" not in caplog.text and TOKEN not in caplog.text
    there.say = None
    assert archive.run(db, TOKEN, "t", page) is None
    assert there.links() == ["3", "4", "0", "1", "2"]  # the least tried first


def test_an_answer_that_was_lost_makes_no_second_copy(db, there):
    put(db, 1)
    there.lose = True
    assert archive.run(db, TOKEN, "t", page) == "GaveUp"
    assert archive.run(db, TOKEN, "t", page) is None
    assert len(there.held) == 1 and rows(db)["1"]["archive_id"] == "0"


def test_a_refused_address_is_not_tried_again_and_holds_up_nothing(db, there):
    put(db, 1)
    there.say = 400
    assert archive.run(db, TOKEN, "t", page) == "HTTP 400"
    assert rows(db)["1"]["refused"] and archive.oldest(db) == 0
    there.say = None
    put(db, 1, 2)
    archive.run(db, TOKEN, "t", page)
    assert there.links() == ["2"]


def test_an_archive_that_refuses_everything_is_not_believed_for_long(db, there):
    put(db, *range(9))
    there.say = 400
    archive.run(db, TOKEN, "t", page)
    assert sum(r["refused"] for r in rows(db).values()) == archive.STOP and archive.oldest(db) > 0


@pytest.mark.parametrize("status", [500, 200])  # 200: an answer with no item in it
def test_one_address_that_always_fails_holds_up_nothing_and_is_given_up(db, there, status):
    put(db, "bad")
    there.bad = {page("bad")[0]: status}
    for n in range(archive.GIVE_UP):
        assert archive.oldest(db) > 0
        put(db, n)
        assert archive.run(db, TOKEN, "t", page) == ("HTTP 500" if status == 500 else "KeyError")
        assert there.links()[-1] == str(n)
    assert rows(db)["bad"]["refused"] and archive.oldest(db) == 0
    assert archive.run(db, TOKEN, "t", page) is None


@pytest.mark.parametrize("status", [401, 429, 503])
def test_an_archive_that_makes_nothing_refuses_nothing(db, there, status):
    put(db, *range(5))
    there.bad = {page(str(n))[0]: status for n in range(5)}
    for _ in range(4 * archive.GIVE_UP):
        archive.run(db, TOKEN, "t", page)
    assert not any(r["refused"] for r in rows(db).values()) and archive.oldest(db) > 0
    there.bad = {page("0")[0]: status}  # it recovers, but for one more failure
    archive.run(db, TOKEN, "t", page)
    archive.run(db, TOKEN, "t", page)
    there.bad = {}
    archive.run(db, TOKEN, "t", page)
    assert len(there.held) == 5


def test_an_item_dropped_before_its_turn_is_not_sent(db, there, monkeypatch):
    put(db, 1, 2)

    def drop(_seconds):
        with db.tx() as c:
            archive.drop(c, 2)

    monkeypatch.setattr(archive.time, "sleep", drop)
    archive.run(db, TOKEN, "t", page)
    assert there.links() == ["1"] and list(rows(db)) == ["1"]


def test_an_item_with_no_page_yet_waits_and_uses_up_no_turn(db, there):
    put(db, 1, 2, 3)
    archive.run(db, TOKEN, "t", lambda key: None if key == "1" else page(key), batch=2)
    assert there.links() == ["2", "3"] and archive.oldest(db) > 0
    archive.run(db, TOKEN, "t", page)
    assert there.links() == ["2", "3", "1"]


def test_a_pass_sends_a_batch_with_a_pause_between_two(db, there, waits):
    put(db, *range(5))
    archive.run(db, TOKEN, "t", page, batch=3)
    assert len(there.held) == 3 and waits == [archive.PAUSE] * 2


@pytest.fixture(name="reads")
def _reads(db, monkeypatch):
    """The keys each read of the queue brought back."""
    seen, read = [], db.all

    def counted(sql, *args):
        got = read(sql, *args)
        seen.append([row["key"] for row in got])
        return got

    monkeypatch.setattr(db, "all", counted)
    return seen


def test_with_no_token_nothing_is_sent_and_the_queue_is_not_read(db, there, monkeypatch):
    put(db, 1)

    def read(*_args):
        raise AssertionError("the queue was read")

    with monkeypatch.context() as m:
        m.setattr(db, "all", read)
        m.setattr(db, "one", read)
        assert archive.run(db, "", "t", page) is None
    assert not there.calls and archive.oldest(db) > 0


def test_a_pass_over_a_long_queue_reads_one_window_in_order(db, there, reads):
    with db.tx() as c:  # the order of the keys, of the times and of the tries all differ
        c.executemany(
            "INSERT INTO fk_archive (key, queued, tries) VALUES (?, ?, ?)",
            [(f"{n:04}", f"2026-01-01T00:{n * 7 % 60:02}:00Z", n % 3) for n in range(2000)],
        )
    want = [
        r["key"]
        for r in sorted(rows(db).values(), key=lambda r: (r["tries"], r["queued"], r["key"]))
    ]
    reads.clear()
    assert archive.run(db, TOKEN, "t", page) is None
    assert there.links() == want[: archive.BATCH]
    assert reads == [want[: archive.WINDOW]]


def test_a_window_with_no_pages_yet_does_not_hide_what_waits_behind_it(db, there, reads):
    late = [f"a{n:03}" for n in range(archive.WINDOW)]
    put(db, *late, "b1", "b2")
    with db.tx() as c:
        c.execute("UPDATE fk_archive SET queued = '2026-01-01T00:00:00Z'")
    assert archive.run(db, TOKEN, "t", lambda key: None if key in late else page(key)) is None
    assert there.links() == ["b1", "b2"] and reads == [late, ["b1", "b2"]]


def test_an_item_that_fails_waits_for_the_next_pass_though_a_later_read_finds_it(
    db, there, reads, monkeypatch
):
    monkeypatch.setattr(archive, "WINDOW", 2)
    put(db, *range(4))
    with db.tx() as c:
        c.execute("UPDATE fk_archive SET queued = '2026-01-01T00:00:00Z'")
    there.bad = {page("0")[0]: 500}
    assert archive.run(db, TOKEN, "t", page) == "HTTP 500"
    assert there.links() == ["1", "2", "3"] and reads == [["0", "1"], ["2", "3"], ["0"]]
    assert there.calls.count("raindrop") == 4 and rows(db)["0"]["tries"] == 1
    there.bad = {}
    assert archive.run(db, TOKEN, "t", page) is None
    assert there.links() == ["1", "2", "3", "0"]


def test_a_pass_ends_though_items_are_queued_as_fast_as_it_asks(db, there):
    waiting = [str(n) for n in range(archive.WINDOW + 10)]
    put(db, *waiting)
    asked = []

    def none_yet(key):
        asked.append(key)
        assert len(asked) <= len(waiting), "it asks about items queued after it began"
        put(db, f"new{len(asked)}")

    assert archive.run(db, TOKEN, "t", none_yet) is None
    assert sorted(asked) == sorted(waiting) and not there.calls


def test_an_item_queued_during_a_pass_waits_for_the_next(db, there, monkeypatch):
    monkeypatch.setattr(archive, "WINDOW", 1)
    put(db, 1, 2)

    def saves_another(key):
        put(db, 3)
        return page(key)

    archive.run(db, TOKEN, "t", saves_another)
    assert there.links() == ["1", "2"]
    archive.run(db, TOKEN, "t", page)
    assert there.links() == ["1", "2", "3"]


def test_an_item_with_no_page_is_asked_about_once_though_its_tries_go_up(db, monkeypatch):
    monkeypatch.setattr(archive, "WINDOW", 1)
    put(db, 1, 2)
    asked = []

    def tried_elsewhere(key):
        asked.append(key)
        if len(asked) < 9:
            db.run("UPDATE fk_archive SET tries = tries + 1 WHERE key = ?", key)

    archive.run(db, TOKEN, "t", tried_elsewhere)
    assert asked == ["1", "2"]


def test_a_database_made_before_the_index_gets_it_and_the_read_uses_it(tmp_path, monkeypatch):
    old = archive.SCHEMA.partition("CREATE INDEX")[0]
    put(DB(tmp_path / "old.db", old), 1)
    db, plans, read = DB(tmp_path / "old.db", archive.SCHEMA), [], DB.all

    def explained(self, sql, *args):
        plans.extend(r["detail"] for r in read(self, "EXPLAIN QUERY PLAN " + sql, *args))
        return read(self, sql, *args)

    monkeypatch.setattr(DB, "all", explained)
    archive.run(db, TOKEN, "t", lambda _key: None)
    # SQLite says "COVERING INDEX" or "INDEX" by version; either way it is this index and no sort
    assert len(plans) == 1 and "INDEX fk_archive_waiting " in plans[0]
