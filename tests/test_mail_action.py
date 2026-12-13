"""A link pressed in a mail: only the app's own link, only a person's press, and Undo."""

import html

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import config, pages
from fieldkit.db import DB

MAIL = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}
PRESS = {**MAIL, "sec-fetch-dest": "document", "sec-fetch-user": "?1"}
OWN = {"sec-fetch-site": "same-origin", "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}
SAME = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}


@pytest.fixture(name="made")
def _made(tmp_path, monkeypatch):
    monkeypatch.setenv("LURCHER_PUBLIC_URL", "http://testserver")
    db = DB(tmp_path / "a.db", "CREATE TABLE roles (id INTEGER PRIMARY KEY, rating TEXT);")
    db.run("INSERT INTO roles (id, rating) VALUES (7, NULL)")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "lurcher", [("roles", "Roles", "/")])

    def act(fields):
        was = rating(db)
        db.run("UPDATE roles SET rating = ? WHERE id = ?", fields["rating"], int(fields["role"]))
        said = (f"Rated {fields['rating']}", "Role 7 <b>", "/roles/7")
        return said if was is None else (*said, {"was": was})  # three values, or four

    def undo(fields):
        db.run("UPDATE roles SET rating = ? WHERE id = ?", fields.get("was"), int(fields["role"]))
        return ("Rating removed", "Role 7", "/roles/7")

    pages.mail_action(app, tpl, db=db, path="/mail/rate", act=act, undo=undo)
    common = config.Common.load("LURCHER")
    link = pages.mail_link(db, common, "/mail/rate", role=7, rating="good")
    return TestClient(app), db, link.removeprefix("http://testserver")


def rating(db):
    return db.one("SELECT rating FROM roles WHERE id = 7")["rating"]


def test_a_persons_press_records_once_and_again_changes_nothing(made):
    c, db, link = made
    r = c.get(link, headers=PRESS)
    page = html.unescape(r.text)
    assert r.status_code == 200 and rating(db) == "good"
    assert "Rated good" in page and ">Undo<" in page and "<b>" not in r.text.split("Role 7")[1][:12]
    assert c.get(link, headers=PRESS).status_code == 200 and rating(db) == "good"


def test_a_fetch_that_is_not_a_press_records_nothing_and_offers_the_button(made):
    c, db, link = made
    r = c.get(link, headers=MAIL)  # a prefetch, a preview, a frame
    assert r.status_code == 200 and rating(db) is None
    assert "Record it" in r.text and "Record this?" in r.text
    for said in ({}, {**OWN, "sec-purpose": "prefetch"}, {**OWN, "sec-fetch-dest": "empty"}):
        assert "Record it" in c.get(link, headers=said).text and rating(db) is None
    assert c.get(link, headers=OWN).status_code == 200 and rating(db) == "good"  # the web copy


def test_only_the_apps_own_link_is_acted_on(made):
    c, db, link = made
    assert c.get(link.replace("rating=good", "rating=bad"), headers=PRESS).status_code == 400
    assert c.get("/mail/rate?role=7&rating=good", headers=PRESS).status_code == 400
    assert c.get(link.replace("role=7", "role=8"), headers=PRESS).status_code == 400
    assert c.get("/mail/rate?role=7&rating=good&sig=%C3%A9", headers=PRESS).status_code == 400
    assert rating(db) is None


def test_the_button_and_undo_are_posts_refused_from_another_site(made):
    c, db, link = made
    body = link.split("?", 1)[1]
    form = {"content-type": "application/x-www-form-urlencoded"}
    cross = {**form, "origin": "https://elsewhere.example", "sec-fetch-site": "cross-site"}
    assert (
        c.post("/mail/rate", content=body, headers=cross).status_code == 403 and rating(db) is None
    )
    assert c.post("/mail/rate", content=body, headers={**form, **SAME}).status_code == 200
    assert rating(db) == "good"
    undone = c.post("/mail/rate", content=body + "&undo=1", headers={**form, **SAME})
    assert "Rating removed" in undone.text and ">Undo<" not in undone.text and rating(db) is None
    assert (
        c.post(
            "/mail/rate", content="role=7&rating=bad&sig=0", headers={**form, **SAME}
        ).status_code
        == 400
    )


def test_an_empty_field_survives_the_form(made):
    c, db, _ = made
    common = config.Common.load("LURCHER")
    link = pages.mail_link(db, common, "/mail/rate", role=7, rating="")
    body = link.split("?", 1)[1]
    said = {"content-type": "application/x-www-form-urlencoded", **SAME}
    assert c.post("/mail/rate", content=body, headers=said).status_code == 200 and rating(db) == ""


def test_undo_posts_back_what_the_press_replaced_and_only_under_the_apps_signature(made):
    c, db, link = made
    db.run("UPDATE roles SET rating = 'maybe' WHERE id = 7")
    shown = c.get(link, headers=PRESS).text
    assert rating(db) == "good" and 'name="was" value="maybe"' in shown
    sig = shown.split('name="sig" value="')[1].split('"')[0]
    said = {"content-type": "application/x-www-form-urlencoded", **SAME}
    forged = f"role=7&rating=good&was=bad&undo=1&sig={sig}"
    assert c.post("/mail/rate", content=forged, headers=said).status_code == 400
    body = f"role=7&rating=good&was=maybe&undo=1&sig={sig}"
    assert c.post("/mail/rate", content=body, headers=said).status_code == 200
    assert rating(db) == "maybe"


def test_a_form_past_the_limit_is_refused(made):
    c, db, _ = made
    said = {"content-type": "application/x-www-form-urlencoded", **SAME}
    big = "role=7&rating=" + "x" * pages.MAIL_FORM
    assert c.post("/mail/rate", content=big, headers=said).status_code == 413 and rating(db) is None
