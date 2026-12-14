"""The Reddit client setting: the phone's rule, the stored choice, the link and the page."""

from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import config, pages, reddit
from fieldkit.db import DB

POST = "https://www.reddit.com/r/x/comments/abc/t/"
PHONE = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) Safari"}
SAME = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
FORM = {"content-type": "application/x-www-form-urlencoded"}


@pytest.fixture(name="made")
def _made(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFING_PUBLIC_URL", "http://testserver")
    db = DB(tmp_path / "a.db", "")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [("today", "Today", "/")])
    reddit.mount(app, tpl, db=db)
    return TestClient(app, follow_redirects=False), db, config.Common.load("BRIEFING")


def test_the_phones_rule_for_what_is_reddit_and_for_narwhals_address():
    assert reddit.client_url(POST, "narwhal") == (
        "narwhal://open-url/https%3A%2F%2Fwww.reddit.com%2Fr%2Fx%2Fcomments%2Fabc%2Ft%2F"
    )
    assert reddit.client_url(POST, "standard") == POST
    for other in (
        "http://www.reddit.com/r/x",
        "https://notreddit.com/r/x",
        "https://example.com/?reddit.com",
        "nonsense",
        "https://redd\u0131t.com/a",  # a dotless i is another name
        "https://REDD\u0130T.com/a",
        "https://evil.example\\@reddit.com/r/x",
        "https://user@reddit.com/r/x",
        "https://reddit.com:8443/r/x",
        "https://reddit.com/r/x y",
        "https://reddit.com/r/x\n",
    ):
        assert not reddit.is_reddit(other) and reddit.client_url(other, "narwhal") == other
    assert reddit.is_reddit("https://redd.it/abc") and reddit.is_reddit(
        "https://OLD.reddit.com/r/x"
    )


def test_the_link_is_the_address_itself_until_a_client_is_chosen(made):
    _, db, common = made
    assert reddit.client(db) == "standard" and reddit.link(db, common, POST) == POST
    reddit.choose(db, "narwhal")
    link = reddit.link(db, common, POST)
    assert link.startswith("http://testserver/open/reddit?u=https%3A%2F%2Fwww.reddit.com%2F")
    assert reddit.link(db, common, "https://example.com/a") == "https://example.com/a"
    with pytest.raises(ValueError):
        reddit.choose(db, "apollo")


def test_a_phone_gets_the_client_and_anything_else_goes_to_reddit(made):
    c, db, common = made
    reddit.choose(db, "narwhal")
    path = reddit.link(db, common, POST).removeprefix("http://testserver")
    page = c.get(path, headers=PHONE)
    assert page.status_code == 200 and "Open in Narwhal 2" in page.text
    assert 'content="0;url=narwhal://open-url/https%3A%2F%2Fwww.reddit.com' in page.text
    assert f'href="{POST}"' in page.text  # the way out when the client is not there
    desk = c.get(path, headers={"user-agent": "Mozilla/5.0 (Windows NT 10.0)"})
    assert desk.status_code == 302 and desk.headers["location"] == POST
    mac = c.get(path, headers={"user-agent": "Mozilla/5.0 (Macintosh)"})  # or an iPad
    assert mac.status_code == 200 and "http-equiv" not in mac.text
    assert 'data-open="narwhal://open-url/' in mac.text and f'data-else="{POST}"' in mac.text
    reddit.choose(db, "standard")
    assert c.get(path, headers=PHONE).headers["location"] == POST


def test_only_a_reddit_address_is_ever_opened(made):
    c, db, _ = made
    reddit.choose(db, "narwhal")
    for bad in ("https://evil.example/", "javascript:alert(1)", "https://reddit.com.evil.example/"):
        assert c.get("/open/reddit", params={"u": bad}, headers=PHONE).status_code == 400


def test_the_setting_page_keeps_a_choice_and_refuses_another_site(made):
    c, db, _ = made
    page = c.get("/open/reddit")
    assert "Open Reddit links in" in page.text and '<option value="standard" selected>' in page.text
    cross = {**FORM, "origin": "https://elsewhere.example", "sec-fetch-site": "cross-site"}
    assert c.post("/open/reddit", content="client=narwhal", headers=cross).status_code == 403
    assert (
        c.post("/open/reddit", content="client=apollo", headers={**FORM, **SAME}).status_code == 400
    )
    saved = c.post("/open/reddit", content="client=narwhal", headers={**FORM, **SAME})
    assert saved.status_code == 303 and reddit.client(db) == "narwhal"
    assert "Saved." in c.get(saved.headers["location"]).text


def test_reading_the_choice_writes_nothing_and_a_page_reads_it_once(made, tmp_path):
    _, db, common = made
    fresh = DB(tmp_path / "fresh.db", "")
    assert reddit.client(fresh) == "standard"
    assert not fresh.all("SELECT name FROM sqlite_master WHERE name = 'fk_settings'")
    assert reddit.link(fresh, common, POST, "narwhal").startswith(
        "http://testserver/open/reddit?u="
    )
    assert reddit.link(db, common, POST, "standard") == POST


def test_the_mounted_page_carries_the_apps_version(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFING_PUBLIC_URL", "http://testserver")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [("today", "Today", "/")])
    reddit.mount(app, tpl, db=DB(tmp_path / "a.db", ""), version="1.4.0")
    assert "/design/app.css?v=1.4.0" in TestClient(app).get("/open/reddit").text


def test_a_page_of_the_app_links_the_opening_page_by_its_path(made):
    _, db, _ = made
    assert reddit.link(db, None, POST, "narwhal") == "/open/reddit?u=" + quote(POST, safe="")
