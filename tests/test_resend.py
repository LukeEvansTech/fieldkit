"""The last mail again, as it looks now, from a database nothing can write to."""

import sqlite3
from types import SimpleNamespace

import pytest
from fieldkit import editions, mail
from fieldkit.db import DB

SCHEMA = editions.SCHEMA + "CREATE TABLE IF NOT EXISTS things (id INTEGER PRIMARY KEY, name TEXT);"
ITEMS = "SELECT t.* FROM json_each(?) e JOIN things t ON t.id = e.value ORDER BY e.key"
COMMON = SimpleNamespace(
    mail_on=True, smtp_host="smtp.test", smtp_port=25, mail_from="a@x.test", mail_to="b@x.test"
)


class Relay:
    sent: list = []

    def __init__(self, *where, **how):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def has_extn(self, _name):
        return False

    def send_message(self, msg):
        Relay.sent.append(msg)
        return {}


@pytest.fixture
def relay(monkeypatch):
    Relay.sent = []
    monkeypatch.setattr(mail.smtplib, "SMTP", Relay)
    return Relay


def render(edition):
    names = ", ".join(r["name"] for r in edition.rows)
    return f"{len(edition.rows)} new", f"<p>{names}</p>", names, None


def dump(path):
    c = sqlite3.connect(path)
    try:
        return list(c.iterdump())
    finally:
        c.close()


def saved(tmp_path):
    db = DB(tmp_path / "app.db", SCHEMA)
    db.run("INSERT INTO things VALUES (1, 'old name'), (2, 'vase'), (3, 'crane')")
    editions.save(db, [1])
    editions.save(db, [3, 1])
    db.run("UPDATE things SET name = 'tiger' WHERE id = 1")
    return db.path


def test_the_newest_edition_goes_again_as_it_is_now_and_nothing_is_written(tmp_path, relay):
    path = saved(tmp_path)
    before = dump(path)
    assert mail.resend(DB(path, read_only=True), COMMON, ITEMS, render, "App") == "sent"
    (msg,) = relay.sent
    assert msg["Subject"] == "2 new (resent)" and msg["To"] == "b@x.test"
    assert msg["From"] == "App <a@x.test>"
    assert msg.get_body(("plain",)).get_content().strip() == "crane, tiger"
    assert dump(path) == before


def test_a_database_that_can_be_written_is_refused_before_anything_is_read(tmp_path, relay):
    with pytest.raises(ValueError, match="read_only"):
        mail.resend(DB(saved(tmp_path), SCHEMA), COMMON, ITEMS, lambda e: 1 / 0)
    assert not relay.sent


def test_a_render_that_writes_fails_and_sends_nothing(tmp_path, relay):
    path = saved(tmp_path)
    db, before = DB(path, read_only=True), dump(path)

    def writes(edition):
        db.put("signing_key", "made on the way")
        return render(edition)

    assert mail.resend(db, COMMON, ITEMS, writes) == "failed: OperationalError"
    assert not relay.sent and dump(path) == before


def test_a_render_that_returns_no_mail_fails_without_raising(tmp_path, relay):
    db = DB(saved(tmp_path), read_only=True)
    for wrong in (None, "four", ("s", None, "t", None), ("s", "<p>", "t", ["a.jpg"])):
        said = mail.resend(db, COMMON, ITEMS, lambda e, wrong=wrong: wrong)
        assert said.startswith("failed: ") and said.endswith("Error")
    assert not relay.sent


def test_nothing_to_resend_and_mail_off(tmp_path, relay):
    path = DB(tmp_path / "app.db", SCHEMA).path
    db = DB(path, read_only=True)
    assert editions.last(db, ITEMS) is None
    assert mail.resend(db, COMMON, ITEMS, render) == "failed: nothing to resend"
    editions.save(DB(path, SCHEMA), [9])  # every item it named has gone
    assert mail.resend(db, COMMON, ITEMS, render) == "failed: nothing to resend"
    off = SimpleNamespace(mail_on=False)
    assert mail.resend(db, off, ITEMS, lambda e: 1 / 0) == "off"
    assert not relay.sent


def test_a_read_only_database_runs_no_schema_or_migration_and_refuses_writes(tmp_path):
    path = saved(tmp_path)
    before = dump(path)
    ran = []
    db = DB(path, "CREATE TABLE added (id INTEGER);", ran.append, read_only=True)
    assert db.one("SELECT name FROM things WHERE id = 2")["name"] == "vase"
    assert db.get("absent", "default") == "default"
    for write in (lambda: db.put("k", 1), lambda: db.run("DELETE FROM things")):
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            write()
    with pytest.raises(sqlite3.OperationalError), db.tx() as c:
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("INSERT INTO things VALUES (9, 'x')")
    with pytest.raises(sqlite3.OperationalError), db.tx() as c:
        c.execute("ATTACH ? AS other", (str(path),))  # a second, writable way in
    assert not ran and dump(path) == before


def test_a_read_only_database_that_is_missing_is_not_created(tmp_path):
    db = DB(tmp_path / "absent.db", read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        db.one("SELECT 1")
    assert not (tmp_path / "absent.db").exists()
