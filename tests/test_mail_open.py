"""The mail's "Open in <App>" button: the phone app on an iPhone, the page elsewhere."""

import pytest
from fastapi import FastAPI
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


LINK, APP = "/open?to=/deals&phone=deals", "sleeper://open?path=deals"


@pytest.mark.parametrize(
    "version, place",
    [("0.9.9", "/deals"), ("0.10", APP), ("0.10.0", APP), ("0.10.1", APP), ("1.0", APP)],
)
def test_a_phone_goes_to_the_app_only_from_the_version_that_opens_it(tmp_path, version, place):
    c = server(tmp_path)
    assert lands(c, LINK, IPHONE) == "/deals"  # no phone on record
    calls(c, version)
    assert lands(c, LINK, IPHONE) == lands(c, LINK, IPAD) == place
    assert lands(c, LINK, MAC) == "/deals"
    assert lands(server(tmp_path), LINK, IPHONE) == place  # after a restart


def test_the_last_phone_to_call_decides(tmp_path):
    c = server(tmp_path)
    for version, place in (("0.9.0", "/deals"), ("0.10.0", APP), ("0.9.0", "/deals")):
        calls(c, version)
        assert lands(c, LINK, IPHONE) == place


def test_an_app_that_never_said_is_not_opened():
    assert clients.can_open(FastAPI()) is False


def test_a_browser_is_not_a_phone_app(tmp_path):
    c = server(tmp_path)
    c.get("/api/v1/status", headers=IPHONE)
    assert lands(c, LINK, IPHONE) == "/deals"


def test_a_version_that_cannot_be_kept_or_read_costs_no_answer(tmp_path):
    c = server(tmp_path)
    calls(c, "0.10.0")
    broken = DB(tmp_path / "b.db")
    broken.run("DROP TABLE kv")
    c.app.fk_opens = (broken, "0.10.0")
    calls(c, "0.11.0")
    assert lands(c, LINK, IPHONE) == "/deals"
    c.app.fk_opens = (DB(tmp_path / "c.db"), "0.10.0")
    c.app.fk_opens[0].put(clients.LAST, "not a version")
    assert lands(c, LINK, IPHONE) == "/deals"


@pytest.mark.parametrize("since", ["", "v0.3.0", "0.3.0b1", "latest"])
def test_a_first_version_that_is_not_one_stops_the_app_at_once(tmp_path, since):
    with pytest.raises(ValueError):
        server(tmp_path, since)
