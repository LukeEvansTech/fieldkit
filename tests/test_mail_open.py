"""Mail always reaches the page. A phone may also open the same place in the app."""

import pytest
from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import clients, config, mail, pages
from fieldkit.db import DB

IPHONE = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"}
IPAD = {"user-agent": "Mozilla/5.0 (iPad; CPU OS 12_0 like Mac OS X)"}
MAC = {"user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
ELSEWHERE = ["", "deals", "//evil.test", "/\\evil.test", "/a\\b", "https://evil.test"]
ELSEWHERE += [
    "javascript:alert(1)",
    "\\\\evil.test",
    "/\t/evil.test",
    "/a\r\nX: y",
    "/\x00",
    " /deals",
]


@pytest.fixture(name="made")
def _made(tmp_path, monkeypatch):
    monkeypatch.setenv("SLEEPER_PUBLIC_URL", "http://testserver")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "sleeper", [("deals", "Deals", "/deals")])
    db = DB(tmp_path / "a.db")
    db.put(clients.LAST, "0.10.0")
    (tmp_path / "deal.html").write_text(
        '{% extends "fieldkit_base.html" %}{% block main %}The item{% endblock %}'
    )

    @app.get("/deals")
    def deals(request: Request):
        return tpl.TemplateResponse(request, "deal.html")

    mail.open_page(app, tpl, db=db, since="0.10.0")
    return TestClient(app, follow_redirects=False), config.Common.load("SLEEPER")


def lands(c, link, headers):
    r = c.get(link, headers=headers)
    assert r.status_code == 302
    return r.headers["location"]


@pytest.mark.parametrize(
    "phone, path",
    [
        ("deals", "deals"),
        ("deals/42", "deals%2F42"),
        ("roles/gf%20a%2Fb", "roles%2Fgf%2520a%252Fb"),
        ("a b+c", "a%20b%2Bc"),
    ],
)
def test_a_phone_gets_the_item_with_an_explicit_app_link(made, phone, path):
    c, common = made
    link = mail.open_link(common, "/deals", phone)
    assert link.startswith("http://testserver/open?")
    for agent in (IPHONE, IPAD):
        destination = lands(c, link, agent)
        assert destination.startswith("/deals?")
        page = c.get(destination, headers=agent)
        assert page.status_code == 200 and "The item" in page.text
        assert f'href="sleeper://open?path={path}"' in page.text
        assert "http-equiv" not in page.text


def test_anything_else_gets_the_page_with_its_query(made):
    c, common = made
    to = "/deals?day=2026-12-15&of=a%20b#top"
    assert lands(c, mail.open_link(common, to, "deals"), MAC) == to
    assert lands(c, mail.open_link(common, to, "deals"), IPHONE) == to.replace(
        "#", "&fk_open=deals#"
    )
    assert lands(c, "/open?to=/deals", IPHONE) == "/deals"  # no place in the phone app


def test_an_app_with_no_phone_app_links_the_page_itself(made):
    assert mail.open_link(made[1], "/runs/7") == "http://testserver/runs/7"


@pytest.mark.parametrize("to", ELSEWHERE)
def test_an_address_that_is_not_a_page_of_the_app_is_refused(made, to):
    c, common = made
    for agent in (IPHONE, MAC):
        r = c.get("/open", params={"to": to, "phone": "deals"}, headers=agent)
        assert r.status_code == 400 and "location" not in r.headers
    with pytest.raises(ValueError):
        mail.open_link(common, to, "deals")


def server(tmp_path, since="0.10.0"):
    """The app as a fresh process builds it, on the same database."""
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "sleeper", [("deals", "Deals", "/deals")])
    mail.open_page(app, tpl, db=lambda: DB(tmp_path / "b.db"), since=since)
    app.add_api_route("/api/v1/status", lambda: {})
    return TestClient(app, follow_redirects=False)


def calls(c, version):
    agent = {"user-agent": f"Sleeper/{version} (4; iOS 27.2)"}
    assert c.get("/api/v1/status", headers=agent).status_code == 200


LINK, WEB = "/open?to=/deals&phone=deals", "/deals?fk_open=deals"


@pytest.mark.parametrize("version", ["0.9.9", "0.10", "0.10.0", "0.10.1", "1.0"])
def test_another_phone_cannot_change_the_destination(tmp_path, version):
    c = server(tmp_path)
    assert lands(c, LINK, IPHONE) == WEB
    calls(c, version)
    assert lands(c, LINK, IPHONE) == lands(c, LINK, IPAD) == WEB
    assert lands(c, LINK, MAC) == "/deals"
    assert lands(server(tmp_path), LINK, IPHONE) == WEB
    assert clients.can_open(c.app) == (version != "0.9.9")


def test_an_app_that_never_said_is_not_opened():
    assert clients.can_open(FastAPI()) is False


def test_a_browser_is_not_a_phone_app(tmp_path):
    c = server(tmp_path)
    c.get("/api/v1/status", headers=IPHONE)
    assert lands(c, LINK, IPHONE) == WEB


def test_a_version_that_cannot_be_kept_or_read_costs_no_answer(tmp_path):
    c = server(tmp_path)
    calls(c, "0.10.0")
    broken = DB(tmp_path / "b.db")
    broken.run("DROP TABLE kv")
    c.app.fk_opens = (broken, "0.10.0")
    calls(c, "0.11.0")
    assert lands(c, LINK, IPHONE) == WEB
    c.app.fk_opens = (DB(tmp_path / "c.db"), "0.10.0")
    c.app.fk_opens[0].put(clients.LAST, "not a version")
    assert lands(c, LINK, IPHONE) == WEB


@pytest.mark.parametrize("since", ["", "v0.3.0", "0.3.0b1", "latest"])
def test_a_first_version_that_is_not_one_stops_the_app_at_once(tmp_path, since):
    with pytest.raises(ValueError):
        server(tmp_path, since)


def test_waiting_page_offers_the_original_read_and_the_list(tmp_path):
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "sleeper", [])
    text = tpl.env.from_string(
        '{% import "fieldkit_page.html" as p %}'
        '{{ p.waiting("Waiting", "Still reading", "/items/7?day=1", "/items", "Items") }}'
    ).render()
    assert 'href="/items/7?day=1">Check again' in text
    assert 'href="/items">Items' in text
    assert "<form" not in text
