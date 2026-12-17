"""The shared not-found page: a browser's 404 gets a page, everything else keeps its answer."""

import pytest
from fastapi import FastAPI
from fastapi import HTTPException as FastHTTPException
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import PlainTextResponse
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import api, pages
from fieldkit.db import DB
from starlette.exceptions import HTTPException

BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
TABS = [("shelf", "Shelf", "/"), ("log", "Log", "/log")]


class Gone(HTTPException):
    pass


def build(tmp_path, *, with_api=None, **kw):
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", TABS)

    @app.get("/deals/{n}")
    def deal(n: int):
        if n == 1:
            raise FastHTTPException(404, "No deal has that number.")
        if n == 2:
            raise Gone(404, "Moved on.")
        if n == 3:
            raise pages.not_found("no deal 3", "Open the deals", "/deals?sort=new")
        if n == 4:
            raise pages.not_found("", "Away", "//elsewhere.example")
        if n == 5:
            raise pages.not_found("gone", "Away", "https://elsewhere.example/")
        if n == 6:
            raise FastHTTPException(404, {"why": "dict"})
        return {"n": n}

    if with_api == "before":
        api.mount(app, name="okimono", version="1.0", db=DB(tmp_path / "a.db"), ledger=False)
    pages.errors(app, tpl, **kw)
    if with_api == "after":
        api.mount(app, name="okimono", version="1.0", db=DB(tmp_path / "a.db"), ledger=False)
    return app


def test_a_browser_gets_the_page_for_an_unknown_path(tmp_path):
    client = TestClient(build(tmp_path, version="1.2.3"))
    got = client.get("/nope", headers=BROWSER)
    assert got.status_code == 404
    assert got.headers["content-type"].startswith("text/html")
    html = got.text
    assert "<title>Page not found · Okimono</title>" in html
    assert '<div class="state error" role="alert">\n  <h3>Page not found</h3>' in html
    assert '<p class="muted">There is no page at this address.</p>' in html
    assert '<a class="btn" href="/">Back to Okimono</a>' in html
    assert '<span class="num">1.2.3</span>' in html


def test_a_routes_own_404_sentence_is_shown_escaped(tmp_path):
    client = TestClient(build(tmp_path, home_label="Open the shelf"))
    html = client.get("/deals/1", headers=BROWSER).text
    assert '<p class="muted">No deal has that number.</p>' in html
    assert '<a class="btn" href="/">Open the shelf</a>' in html


def test_other_clients_and_paths_keep_the_frameworks_answer(tmp_path):
    client = TestClient(build(tmp_path))
    assert client.get("/nope").json() == {"detail": "Not Found"}
    assert client.get("/deals/1").json() == {"detail": "No deal has that number."}
    for path in ("/api/x", "/health", "/metrics/x", "/design/x.css", "/static/a.js"):
        got = client.get(path, headers=BROWSER)
        assert got.status_code == 404 and got.json() == {"detail": "Not Found"}
    # a method the route lacks is not a 404 and is left alone
    assert client.post("/deals/3", headers=BROWSER).json() == {"detail": "Method Not Allowed"}


@pytest.mark.parametrize("order", ["before", "after"])
def test_the_page_and_the_phone_api_together(tmp_path, order):
    client = TestClient(build(tmp_path, with_api=order))
    assert client.get("/api/v1/nope", headers=BROWSER).json() == {"error": "Not Found."}
    assert client.get("/api/v1/nope").json() == {"error": "Not Found."}
    assert client.get("/api/v1/status").json()["name"] == "okimono"
    page = client.get("/nope", headers=BROWSER)
    assert page.status_code == 404 and "<h3>Page not found</h3>" in page.text
    assert client.get("/nope").json() == {"detail": "Not Found"}


def test_an_apps_own_handlers_still_answer(tmp_path):
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", TABS)

    @app.exception_handler(404)
    def own(_request, _exc):
        return PlainTextResponse("ours", status_code=404)

    pages.errors(app, tpl)
    assert TestClient(app).get("/nope", headers=BROWSER).text == "ours"

    general = FastAPI()
    pages.register(tpl.env, "okimono", TABS)

    @general.exception_handler(HTTPException)
    def mine(_request, exc):
        return PlainTextResponse(f"mine {exc.status_code}", status_code=exc.status_code)

    pages.errors(general, tpl)
    assert TestClient(general).get("/nope", headers=BROWSER).text == "mine 404"


def test_a_handler_for_an_apps_own_exception_still_answers(tmp_path):
    app = build(tmp_path)

    @app.exception_handler(Gone)
    def gone(_request, _exc):
        return PlainTextResponse("gone", status_code=404)

    client = TestClient(app)
    assert client.get("/deals/2", headers=BROWSER).text == "gone"
    assert "<h3>Page not found</h3>" in client.get("/deals/1", headers=BROWSER).text


def test_a_route_can_name_its_own_button(tmp_path):
    client = TestClient(build(tmp_path))
    html = client.get("/deals/3", headers=BROWSER).text
    assert '<p class="muted">No deal 3.</p>' in html
    assert '<a class="btn" href="/deals?sort=new">Open the deals</a>' in html
    assert client.get("/deals/3").json() == {"detail": "no deal 3"}


@pytest.mark.parametrize("n", [4, 5])
def test_a_button_off_the_site_goes_home_instead(tmp_path, n):
    html = TestClient(build(tmp_path)).get(f"/deals/{n}", headers=BROWSER).text
    assert '<a class="btn" href="/">Back to Okimono</a>' in html
    assert "elsewhere" not in html and "Away" not in html


def test_the_detail_is_shown_as_a_sentence_and_other_details_are_left_alone(tmp_path):
    client = TestClient(build(tmp_path))
    assert '<p class="muted">Gone.</p>' in client.get("/deals/5", headers=BROWSER).text
    assert '<p class="muted">There is no page at this address.</p>' in (
        client.get("/deals/4", headers=BROWSER).text
    )
    html = client.get("/deals/6", headers=BROWSER).text
    assert '<p class="muted">There is no page at this address.</p>' in html
    assert client.get("/deals/6").json() == {"detail": {"why": "dict"}}


def test_an_app_with_its_own_404_handler_can_answer_with_the_shared_page(tmp_path):
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", TABS)

    @app.get("/deals/{n}")
    def deal(n: int):
        raise pages.not_found(f"no deal {n}", "Open the deals", "/deals")

    @app.exception_handler(404)
    async def own(request, exc):
        shown = pages.not_found_page(request, exc, tpl, version="9.9")
        return shown if shown is not None else await http_exception_handler(request, exc)

    client = TestClient(app)
    got = client.get("/deals/7", headers=BROWSER)
    assert got.status_code == 404
    assert '<p class="muted">No deal 7.</p>' in got.text
    assert '<a class="btn" href="/deals">Open the deals</a>' in got.text
    assert '<span class="num">9.9</span>' in got.text
    assert '<a class="btn" href="/">Back to Okimono</a>' in client.get("/x", headers=BROWSER).text
    assert client.get("/deals/7").json() == {"detail": "no deal 7"}
    assert client.get("/api/x", headers=BROWSER).json() == {"detail": "Not Found"}


def test_the_shared_page_is_only_for_a_404():
    request = type("R", (), {"headers": BROWSER, "scope": {"path": "/x"}})()
    assert pages.not_found_page(request, HTTPException(403), None) is None


@pytest.mark.parametrize("order", ["before", "after"])
def test_only_a_browser_post_to_a_configured_form_gets_a_correction_page(tmp_path, order):
    app = build(tmp_path, with_api=order, forms={"/import": ("Back to Runs", "/runs")})

    @app.api_route("/import", methods=["GET", "POST"])
    @app.post("/other")
    @app.post("/api/v1/upload")
    def upload(code: int):
        raise FastHTTPException(code, "private contents", headers={"X-Trace": "kept"})

    client = TestClient(app)
    for code in (400, 409, 413, 422):
        url = f"/import?code={code}"
        response = client.post(url, headers=BROWSER)
        assert response.status_code == code and response.headers["X-Trace"] == "kept"
        assert 'href="/runs">Back to Runs</a>' in response.text
        assert "private contents" not in response.text and 'role="alert"' in response.text
        assert client.get(url, headers=BROWSER).json() == {"detail": "private contents"}
        for accept in ("*/*", "application/json", "text/html;q=0.0, application/json"):
            assert client.post(url, headers={"accept": accept}).json() == {
                "detail": "private contents"
            }
    invalid = client.post("/import?code=secret", headers=BROWSER)
    assert invalid.status_code == 422 and "Check the form" in invalid.text
    assert "secret" not in invalid.text
    assert "detail" in client.post("/import").json()
    assert "detail" in client.post("/other?code=400", headers=BROWSER).json()
    assert "error" in client.post("/api/v1/upload?code=400", headers=BROWSER).json()
    assert "error" in client.post("/api/v1/upload", headers=BROWSER).json()
    assert client.get("/gone", headers=BROWSER).status_code == 404


def test_form_errors_keep_app_handlers_and_reject_offsite_corrections(tmp_path):
    with pytest.raises(ValueError):
        build(tmp_path, forms={"/import": ("Go", "//other.test")})
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", TABS)

    @app.exception_handler(409)
    def ours(_request, _exc):
        return PlainTextResponse("kept edits", status_code=409)

    @app.post("/import")
    def upload():
        raise FastHTTPException(409)

    pages.errors(app, tpl, forms={"/import": ("Back", "/")})
    assert TestClient(app).post("/import", headers=BROWSER).text == "kept edits"


def test_a_dynamic_form_returns_only_to_a_local_path_with_known_filters(tmp_path):
    def target(request):
        item = request.path_params["item"]
        path = pages.href(f"/items/{item}", pages.list_filters(request, ("q", "show")))
        return "Edit photo", path if item != "bad" else "//other.test"

    client = TestClient(app := build(tmp_path, forms={"/items/{item}/photo": target}))

    @app.post("/items/{item}/photo")
    def upload(item: str):
        raise FastHTTPException(413, item)

    reply = client.post("/items/12/photo?return=unsafe&q=a%26b&show=all", headers=BROWSER)
    assert reply.status_code == 413
    assert 'href="/items/12?q=a%26b&amp;show=all">Edit photo' in reply.text
    assert "unsafe" not in reply.text
    unsafe = client.post("/items/bad/photo", headers=BROWSER)
    assert "other.test" not in unsafe.text and 'href="/">Back home' in unsafe.text


def test_a_router_prefix_is_part_of_the_form_path(tmp_path):
    from fastapi import APIRouter

    def correction(request):
        return "Try again", pages.href("/items/" + request.path_params["item"])

    app = build(
        tmp_path, forms={"/admin/import": ("Load", "/runs"), "/admin/items/{item}": correction}
    )
    router = APIRouter()

    @router.post("/import")
    def upload(code: int):
        return code

    @router.post("/items/{item}")
    def photo(item: str):
        raise FastHTTPException(413, item)

    app.include_router(router, prefix="/admin")
    app.include_router(router, prefix="/other")
    client = TestClient(app)
    refused = client.post("/admin/import?code=secret", headers=BROWSER)
    assert refused.status_code == 422 and "secret" not in refused.text
    assert 'href="/runs">Load' in refused.text
    assert "detail" in client.post("/other/import", headers=BROWSER).json()
    assert 'href="/items/10">Try again' in client.post("/admin/items/10", headers=BROWSER).text
    failed = client.post("/admin/items/a%20b", headers=BROWSER)
    assert failed.status_code == 413 and 'href="/">Back home' in failed.text
    assert "detail" in client.post("/other/items/10", headers=BROWSER).json()


def test_form_handlers_leave_websocket_errors_alone(tmp_path):
    from starlette.testclient import WebSocketDenialResponse

    app = build(tmp_path, forms={"/import": ("Load", "/runs")})

    @app.websocket("/import")
    async def refused():
        raise FastHTTPException(400, "no socket")

    with pytest.raises(WebSocketDenialResponse) as answer:
        with TestClient(app).websocket_connect("/import", headers=BROWSER):
            pytest.fail("handshake accepted")
    assert answer.value.status_code == 400 and answer.value.json() == {"detail": "no socket"}


def test_html_error_recomputes_content_headers_and_reads_all_offers(tmp_path):
    app = build(tmp_path, forms={"/upload": ("Retry", "/items")})

    @app.post("/upload")
    def upload():
        raise FastHTTPException(
            400,
            "private",
            headers={
                "Content-Type": "application/json",
                "content-length": "4",
                "X-Trace": "kept",
            },
        )

    reply = TestClient(app).post(
        "/upload", headers=[("accept", "application/json"), ("accept", "text/html")]
    )
    assert reply.headers["content-type"].startswith("text/html")
    assert reply.headers["content-length"] == str(len(reply.content))
    assert reply.headers["x-trace"] == "kept"
    assert reply.status_code == 400 and "private" not in reply.text
