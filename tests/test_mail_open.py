"""The mail's "Open in <App>" button: the phone app on an iPhone, the page elsewhere."""

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import config, mail, pages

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
    mail.open_page(app, tpl)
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
def test_a_phone_gets_the_app_at_the_alerts_place(made, phone, path):
    c, common = made
    link = mail.open_link(common, "/deals", phone)
    assert link.startswith("http://testserver/open?")
    for agent in (IPHONE, IPAD):
        assert lands(c, link, agent) == f"sleeper://open?path={path}"


def test_anything_else_gets_the_page_with_its_query(made):
    c, common = made
    to = "/deals?day=2026-12-15&of=a%20b#top"
    assert lands(c, mail.open_link(common, to, "deals"), MAC) == to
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
