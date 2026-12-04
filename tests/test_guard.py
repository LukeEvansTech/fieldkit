"""The host check and the same-origin check, through a real ASGI app."""

import logging

import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.testclient import TestClient
from fieldkit import guard
from starlette.websockets import WebSocketDisconnect


def client(hosts, **kw):
    app = FastAPI()
    for path in ("/page", "/health", "/metrics", "/other"):
        app.get(path)(lambda: "ok")
    app.add_middleware(guard.HostGuard, hosts=hosts, **kw)
    return TestClient(app)


@pytest.mark.parametrize(
    "text,name",
    [
        ("Spy.Example.com", "spy.example.com"),
        ("spy.example.com:8080", "spy.example.com"),
        ("  localhost  ", "localhost"),
        ("127.0.0.1:80", "127.0.0.1"),
        ("[::1]:8080", "::1"),
        ("[::1]", "::1"),
        ("::1", "::1"),
        ("", ""),
    ],
)
def test_hostname(text, name):
    assert guard.hostname(text) == name


def test_allowed_hosts_reads_the_setting_and_the_urls():
    got = guard.allowed_hosts(" A.example, b.example:81 ,,", "https://C.example/x", "")
    assert got == {"a.example", "b.example", "c.example"}
    assert guard.allowed_hosts("", "http://[::1]:5000/cb") == {"::1"}
    assert guard.allowed_hosts("") is None
    assert guard.allowed_hosts(" , ", "", "not a url") is None


@pytest.mark.parametrize(
    "host,status",
    [
        ("spy.example.com", 200),
        ("SPY.example.com:8080", 200),
        ("localhost:8080", 200),
        ("127.0.0.1", 200),
        ("[::1]:8080", 200),
        ("evil.example", 400),
        ("spy.example.com.evil.example", 400),
        ("test", 400),
        ("testserver", 400),
        ("", 400),
    ],
)
def test_unknown_hosts_are_refused_when_hosts_are_configured(host, status):
    reply = client(frozenset({"spy.example.com"})).get("/page", headers={"Host": host})
    assert reply.status_code == status
    if status == 400:
        assert reply.text == "Invalid host" and reply.headers["content-type"].startswith(
            "text/plain"
        )


def test_the_test_client_default_host_is_not_allowed():
    assert client(frozenset({"spy.example.com"})).get("/page").status_code == 400


@pytest.mark.parametrize("path", ["/health", "/metrics"])
def test_open_paths_answer_under_any_host(path):
    http = client(frozenset({"spy.example.com"}))
    assert http.get(path, headers={"Host": "10.1.2.3:8080"}).status_code == 200


def test_open_paths_can_be_replaced():
    http = client(frozenset({"spy.example.com"}), open_paths=("/other",))
    assert http.get("/other", headers={"Host": "10.1.2.3"}).status_code == 200
    assert http.get("/health", headers={"Host": "10.1.2.3"}).status_code == 400


def test_any_host_is_allowed_when_none_is_configured():
    assert client(None).get("/page", headers={"Host": "anything"}).status_code == 200


def test_a_refused_host_is_not_logged_above_debug(caplog):
    with caplog.at_level(logging.INFO):
        client(frozenset({"spy.example.com"})).get(
            "/page", headers={"Host": "secret-looking.example"}
        )
    assert "secret-looking" not in caplog.text


def test_a_refused_host_is_logged_at_debug(caplog):
    with caplog.at_level(logging.DEBUG, logger="fieldkit.guard"):
        client(frozenset({"spy.example.com"})).get("/page", headers={"Host": "x.example"})
    assert "x.example" in caplog.text


def test_a_refused_websocket_is_closed():
    app = FastAPI()
    app.websocket("/ws")(lambda ws: None)
    app.add_middleware(guard.HostGuard, hosts=frozenset({"spy.example.com"}))
    with pytest.raises(WebSocketDisconnect):  # the close arrives before accept
        with TestClient(app).websocket_connect("/ws", headers={"Host": "evil.example"}):
            pass


def test_warn_if_open_logs_one_warning(caplog):
    with caplog.at_level(logging.WARNING):
        guard.warn_if_open(None)
        guard.warn_if_open(frozenset({"spy.example.com"}))
    assert [r.levelname for r in caplog.records] == ["WARNING"]


def test_warn_if_open_uses_the_given_logger(caplog):
    with caplog.at_level(logging.WARNING):
        guard.warn_if_open(None, logging.getLogger("myapp"))
    assert caplog.records[0].name == "myapp"


def writes():
    app = FastAPI()
    router = APIRouter(dependencies=[Depends(guard.same_origin)])
    router.get("/r")(lambda: "ok")
    router.post("/w")(lambda: "ok")
    app.include_router(router)
    return TestClient(app, base_url="http://app.example")


@pytest.mark.parametrize(
    "headers,status",
    [
        ({}, 200),  # curl
        ({"Sec-Fetch-Site": "same-origin"}, 200),
        ({"Sec-Fetch-Site": "none"}, 200),
        ({"Origin": "http://app.example"}, 200),
        ({"Origin": "http://app.example", "Sec-Fetch-Site": "same-origin"}, 200),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "cross-site", "Origin": "http://app.example"}, 403),
        ({"Origin": "http://evil.example"}, 403),
        ({"Origin": "http://app.example:81"}, 403),
        ({"Origin": "https://app.example.evil.example"}, 403),
        ({"Origin": "http://evil.example/@app.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Origin": "http://["}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Sec-Fetch-Site": "same-site", "Origin": "http://app.example"}, 200),
        ({"Origin": "http://evil.example", "X-Forwarded-Host": "evil.example"}, 403),
        (
            {
                "Origin": "http://evil.example",
                "Host": "evil.example",
                "X-Forwarded-Host": "app.example",
            },
            200,
        ),
    ],
)
def test_same_origin_on_a_write(headers, status):
    assert writes().post("/w", headers=headers).status_code == status


def test_forwarded_host_is_not_trusted():
    headers = {
        "Origin": "http://app.example",
        "X-Forwarded-Host": "app.example",
        "Host": "other.example",
    }
    assert writes().post("/w", headers=headers).status_code == 403


@pytest.mark.parametrize(
    "headers", [{"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://evil.example"}]
)
def test_same_origin_lets_a_read_through(headers):
    assert writes().get("/r", headers=headers).status_code == 200


def opened(headers):
    seen = {}
    app = FastAPI()

    @app.get("/open")
    def open_it(request: Request):
        seen["ok"] = guard.opened_by_person(request)

    TestClient(app).get("/open", headers=headers)
    return seen["ok"]


@pytest.mark.parametrize(
    "headers,ok",
    [
        ({}, True),
        ({"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "no-cors"}, True),
        ({"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "no-cors"}, False),
        (
            {
                "Sec-Fetch-Site": "same-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-User": "?1",
            },
            True,
        ),
        (
            {
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
            },
            True,
        ),
        (
            {
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-User": "?1",
            },
            True,
        ),
        (  # another page sent the browser here by itself
            {
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
            },
            False,
        ),
        ({"Sec-Fetch-Site": "cross-site"}, False),
        (
            {
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "no-cors",
                "Sec-Fetch-Dest": "image",
            },
            False,
        ),
        (
            {
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "iframe",
            },
            False,
        ),
        (
            {
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "document",
            },
            False,
        ),
    ],
)
def test_opened_by_person(headers, ok):
    assert opened(headers) is ok


@pytest.mark.parametrize("text,url", [("faß.example", ""), ("", "https://bücher.example/x")])
def test_an_international_name_must_be_given_in_its_ascii_form(text, url):
    with pytest.raises(ValueError):
        guard.allowed_hosts(text, url)
    assert guard.allowed_hosts("XN--fa-hia.example") == {"xn--fa-hia.example"}


def test_warn_if_open_names_the_apps_setting(caplog):
    with caplog.at_level(logging.WARNING):
        guard.warn_if_open(None, setting="SUBSPY_ALLOWED_HOSTS")
    assert caplog.messages == [
        "No allowed hosts are configured (set SUBSPY_ALLOWED_HOSTS): any Host is accepted"
    ]
