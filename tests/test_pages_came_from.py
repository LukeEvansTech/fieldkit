"""The filters of the page a form was sent from, read back from its ``Referer``."""

import pytest
from fieldkit import pages

pytest.importorskip("fastapi")
# pylint: disable=wrong-import-position
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import RedirectResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

NAMES = ("show", "q", "page")
HOST = "app.example:8443"


def request(referer=None, host=HOST):
    headers = [(b"host", host.encode())] if host is not None else []
    if referer is not None:
        headers.append((b"referer", referer.encode("latin-1")))
    return Request({"type": "http", "method": "POST", "path": "/block", "headers": headers})


def came(referer=None, path="/", **kw):
    return pages.came_from(request(referer, **kw), path, NAMES)


@pytest.mark.parametrize("scheme", ["http", "https"])  # the gateway's scheme is not known here
def test_the_filters_come_back_and_make_the_same_link(scheme):
    got = came(f"{scheme}://{HOST}/list?page=2&q=red+car&show=all", "/list")
    assert got == {"show": "all", "q": "red car", "page": "2"}
    assert list(got) == list(NAMES)
    assert pages.href("/list", got) == "/list?show=all&q=red+car&page=2"
    assert pages.href("/list", got, page=None) == "/list?show=all&q=red+car"


@pytest.mark.parametrize(
    "referer",
    [
        None,
        "",
        "https://other.example/?q=x",
        "https://app.example:9000/?q=x",  # this host, another port
        "https://app.example/?q=x",
        "https://app.example:8443.other.example/?q=x",
        "https://me:secret@app.example:8443/?q=x",
        "https://app.example:8443@other.example/?q=x",
        "//app.example:8443/?q=x",
        "/?q=x",
        "?q=x",
        "https:///?q=x",
        "ftp://app.example:8443/?q=x",
        "javascript://app.example:8443/?q=x",
        "https://app.example:8443/other?q=x",
        "https://app.example:8443//?q=x",
        "https://app.example:8443?q=x",
        "http://[/?q=x",
        "http://[::1/?q=x",
        "\xff\x00 not an address",
    ],
)
def test_any_other_address_gives_nothing(referer):
    assert came(referer) == {}


@pytest.mark.parametrize("path", ["/list/", "/lists", "/list/4", "/my/list", "/LIST"])
def test_a_path_that_is_only_like_it_gives_nothing(path):
    assert came(f"https://{HOST}{path}?q=x", "/list") == {}


@pytest.mark.parametrize("host", [None, ""])
def test_a_request_with_no_host_gives_nothing(host):
    assert came("https:///?q=x", host=host) == {}
    assert came(f"https://{HOST}/?q=x", host=host) == {}


def test_a_forwarded_host_is_not_trusted():
    sent = request("https://other.example/?q=x")
    sent.scope["headers"].append((b"x-forwarded-host", b"other.example"))
    assert pages.came_from(sent, "/", NAMES) == {}


def test_only_the_names_asked_for_are_kept():
    address = f"https://{HOST}/?q=x&notice=moved&next=//other.example&next=b"
    assert came(address) == {"q": "x"}
    assert pages.came_from(request(address), "/", (n for n in NAMES)) == {"q": "x"}
    assert pages.came_from(request(address), "/", ()) == {}


@pytest.mark.parametrize("query", ["q=a&q=b", "q=a&q=a", "q=&q=b", "show=all&q=a&%71=b"])
def test_a_filter_given_twice_gives_nothing(query):
    assert came(f"https://{HOST}/?{query}") == {}


@pytest.mark.parametrize(
    "written, text",
    [
        ("Pok%C3%A9mon+%26+%22x%22", 'Pokémon & "x"'),
        ("%E3%82%B8%E3%83%96%E3%83%AA", "ジブリ"),
        ("c%2B%2B", "c++"),
        ("%23top%3F%2F%2Fother.example", "#top?//other.example"),
    ],
)
def test_accents_and_encoded_text_round_trip(written, text):
    got = came(f"https://{HOST}/?q={written}")
    assert got == {"q": text}
    assert pages.href("/", got) == f"/?q={written}"


def test_an_empty_filter_is_read_and_left_out_of_the_link():
    got = came(f"https://{HOST}/?q=&show=all")
    assert got == {"show": "all", "q": ""}
    assert pages.href("/", got) == "/?show=all"
    assert came(f"https://{HOST}/") == {}


def test_a_filter_too_long_gives_nothing():
    longest = "é" * pages.MAX_FILTER  # counted as read, not as encoded
    assert came(pages.href(f"https://{HOST}/", {"q": longest})) == {"q": longest}
    assert came(pages.href(f"https://{HOST}/", {"q": longest + "x", "show": "all"})) == {}
    assert came(pages.href(f"https://{HOST}/", {"other": "x" * 5000, "q": "a"})) == {"q": "a"}


@pytest.mark.parametrize(
    "referer, lands",
    [
        ("http://testserver/list?q=red&page=2", "/list?q=red&page=2"),
        ("http://testserver/list?q=//other.example", "/list?q=%2F%2Fother.example"),
        ("http://testserver/list?q=a%0d%0aLocation:+//other.example&next=//other.example", None),
        ("http://other.example/list?q=red", "/list"),
        ("http://testserver@other.example/list?q=red", "/list"),
        ("//other.example/list?q=red", "/list"),
        ("javascript:alert(1)", "/list"),
    ],
)
def test_a_hostile_referer_never_changes_where_the_app_redirects(referer, lands):
    app = FastAPI()

    def block(sent):
        return RedirectResponse(
            pages.href("/list", pages.came_from(sent, "/list", NAMES)), status_code=303
        )

    block.__annotations__ = {"sent": Request}
    app.post("/block")(block)
    reply = TestClient(app).post("/block", headers={"Referer": referer}, follow_redirects=False)
    where = reply.headers["location"]
    assert reply.status_code == 303 and where.partition("?")[0] == "/list"
    assert lands is None or where == lands
    assert "\n" not in where and "next=" not in where
