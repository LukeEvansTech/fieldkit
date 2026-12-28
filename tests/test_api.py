"""The phone's JSON: status, the run ledger, and the shapes of an error, a page and a refusal.

``tests/fixtures/phone/*.json`` are the exact answers; the Swift package decodes the same files.
"""

import asyncio
import datetime as dt
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi import HTTPException as FastHTTPException
from fastapi import Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from fieldkit import api, pages, runs
from fieldkit.db import DB
from starlette.exceptions import HTTPException

FIXTURES = Path(__file__).parent / "fixtures" / "phone"
NEXT = dt.datetime(2026, 1, 3, 7, 0, tzinfo=dt.timezone(dt.timedelta(hours=1)))


def test_coverage_distinguishes_source_success_from_the_fetch():
    assert api.coverage("Waiting", tone="plain") == {
        "title": "Waiting",
        "tone": "plain",
        "text": None,
        "action": None,
        "path": None,
        "last_success_at": None,
    }
    checked = api.coverage(
        "All checked", tone="ok", last_success=NEXT, action=("Open devices", "/devices")
    )
    assert checked["last_success_at"] == "2026-01-03T06:00:00Z"
    assert (checked["action"], checked["path"]) == ("Open devices", "/devices")
    with pytest.raises(ValueError):
        api.coverage("All checked", tone="ok", last_success=0)


@pytest.mark.parametrize("path", ("", "//other", "https://other.example", "javascript:void(0)"))
def test_coverage_actions_stay_in_the_app(path):
    with pytest.raises(ValueError):
        api.coverage("Start here", tone="plain", action=("Add device", path))


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def run(db, ledger, run_id, started, finished, status, listings=0, error=None, alerts=""):
    db.run(
        f"INSERT INTO {ledger.runs} (id, started, finished, status, trigger, listings, alerts, error)"
        " VALUES (?, ?, ?, ?, 'schedule', ?, ?, ?)",
        run_id,
        started,
        finished,
        status,
        listings,
        alerts,
        error,
    )


def seed(db, ledger):
    """Three invented days: a clean sweep, one with a shop down, one where every shop failed."""
    run(
        db,
        ledger,
        1,
        "2025-12-31 07:00:00",
        "2025-12-31 07:00:41",
        "failed",
        error="no source read",
    )
    ledger.source(db, 1, "Hobby Den", error="TimeoutError", seconds=30)
    run(db, ledger, 2, "2026-01-01 07:00:00", "2026-01-01 07:01:12", "partial", 18, alerts="sent")
    ledger.source(db, 2, "Hobby Den", count=18, seconds=3.4)
    ledger.source(db, 2, "Model Yard", error="HTTP 503", seconds=20.01)
    run(db, ledger, 3, "2026-01-02 07:00:00", "2026-01-02 07:00:52", "success", 43, alerts="sent")
    ledger.source(db, 3, "Hobby Den", count=19, seconds=3.1)
    ledger.source(db, 3, "Model Yard", count=24, seconds=6.25, partial=True)


@pytest.fixture(params=["", "fk_"])
def made(tmp_path, request):
    ledger = runs.Ledger(request.param)
    db = DB(tmp_path / "app.db", ledger.schema)
    app = FastAPI()
    api.mount(app, name="okimono", version="1.2.3", db=db, ledger=ledger, next_run=lambda: NEXT)

    @app.put("/api/v1/things/{key}")
    async def put(key: str, request: Request):
        body = await request.json()
        if key == "locked":
            raise api.Problem(422, "This one cannot be changed.")
        api.check_seen(body.get("seen"), 7)
        return {"key": key, "version": 8}

    @app.post("/api/v1/counts")
    def counts(body: dict[str, int]):
        return body

    @app.get("/pages/{number}")
    def page(number: int):
        return {"number": number}

    @app.get("/api/v1/gone")
    def gone():
        return api.problem(404, "No such thing.")

    return TestClient(app), db, ledger


def test_status_with_no_runs(made):
    client, _, _ = made
    assert client.get("/api/v1/status").json() == {
        "name": "okimono",
        "version": "1.2.3",
        "api": 1,
        "running": False,
        "last_run": None,
        "last_success_at": None,
        "next_run_at": "2026-01-03T06:00:00Z",  # given in another zone, answered in UTC
        "title": "No runs yet",
        "tone": "plain",
        "note": None,
        "lines": [
            {"label": "Last run", "value": "None yet", "at": None, "tone": "plain"},
            {"label": "Last delivered", "value": "None yet", "at": None, "tone": "plain"},
            {"label": "Next run", "value": None, "at": "2026-01-03T06:00:00Z", "tone": "plain"},
            {"label": "Version", "value": "1.2.3", "at": None, "tone": "plain"},
        ],
    }


def test_status_words_while_a_run_is_going_and_after_it_died(made):
    client, db, ledger = made
    seed(db, ledger)
    with ledger.only(db):
        ledger.start(db, "manual")
        got = client.get("/api/v1/status").json()
        assert (got["title"], got["tone"], got["note"]) == (
            "Running now",
            "plain",
            "A run is going now.",
        )
        assert got["lines"][0] == {
            "label": "Last run",
            "value": "Running",
            "at": got["last_run"]["started_at"],  # no finish yet: the start
            "tone": "plain",
        }
        assert (got["last_run"]["state_label"], got["last_run"]["summary"]) == ("Running", None)
    got = client.get("/api/v1/status").json()
    assert (got["title"], got["tone"], got["note"]) == ("Last run interrupted", "bad", None)
    assert got["last_run"]["summary"] == "Stopped before it finished."


def test_status_without_a_schedule_has_no_next_run_line(tmp_path):
    app = FastAPI()
    api.mount(app, name="okimono", version="1", db=DB(tmp_path / "a.db", runs.Ledger().schema))
    lines = TestClient(app).get("/api/v1/status").json()["lines"]
    assert [x["label"] for x in lines] == ["Last run", "Last delivered", "Version"]
    app = FastAPI()
    db = DB(tmp_path / "b.db", runs.Ledger().schema)
    api.mount(app, name="okimono", version="1", db=db, next_run=lambda: None)
    assert TestClient(app).get("/api/v1/status").json()["lines"][2] == {
        "label": "Next run",
        "value": "Not scheduled",
        "at": None,
        "tone": "plain",
    }


def test_a_run_is_worded_with_the_apps_noun(tmp_path):
    app = FastAPI()
    db = DB(tmp_path / "a.db", runs.Ledger().schema)
    api.mount(app, name="prwatch", version="1", db=db, items=("pull request", "pull requests"))
    seed(db, runs.Ledger())
    got = [r["summary"] for r in TestClient(app).get("/api/v1/runs").json()["items"]]
    assert got == [
        "43 pull requests read, 1 cut short.",
        "18 pull requests read, 1 of 2 sources failed.",
        "0 pull requests read, 1 of 1 source failed.",
    ]


def test_a_second_ledger_is_served_from_the_apps_own_route(tmp_path):
    poll, draft = runs.Ledger(), runs.Ledger("draft_")
    db = DB(tmp_path / "a.db", poll.schema + draft.schema)
    app = FastAPI()
    api.mount(app, name="understudy", version="1", db=db, ledger=poll)

    @app.get("/api/v1/draft-runs")
    def draft_runs(request: Request):
        return api.runs_page(
            db, draft, api.page_number(request), alive=lambda _row: runs.busy(db, "draft")
        )

    seed(db, draft)
    client = TestClient(app)
    assert client.get("/api/v1/runs").json()["total"] == 0
    assert client.get("/api/v1/draft-runs").json() == fixture("runs.json")
    with draft.only(db, "draft"):
        draft.start(db)
        assert client.get("/api/v1/draft-runs").json()["items"][0]["status"] == "running"
    assert client.get("/api/v1/draft-runs").json()["items"][0]["status"] == "interrupted"
    assert client.get("/api/v1/draft-runs?page=x").json() == {
        "error": "Page must be a whole number from 1."
    }


def test_the_app_says_which_runs_are_alive(tmp_path):
    """Runs that are polls of one search each never take the sweep lock."""
    db = DB(tmp_path / "a.db", runs.Ledger().schema)
    app = FastAPI()
    going: set[int] = set()
    api.mount(app, name="subspy", version="1", db=db, alive=lambda row: row["id"] in going)
    client = TestClient(app)
    first, second = runs.start(db), runs.start(db)
    going.add(first)
    got = client.get("/api/v1/status").json()
    assert (got["running"], got["title"], got["last_run"]["status"]) == (
        True,
        "Running now",
        "interrupted",  # the newest row's poll died; the older one is still going
    )
    assert [r["status"] for r in client.get("/api/v1/runs").json()["items"]] == [
        "interrupted",
        "running",
    ]
    going.add(second)
    assert client.get("/api/v1/status").json()["last_run"]["status"] == "running"
    going.clear()
    assert client.get("/api/v1/status").json()["running"] is False


def test_an_app_with_no_runs_at_all():
    app = FastAPI()
    api.mount(app, name="examprep", version="0.3.0", db=lambda: None, ledger=False)
    client = TestClient(app)
    assert client.get("/api/v1/status").json() == {
        "name": "examprep",
        "version": "0.3.0",
        "api": 1,
        "running": False,
        "last_run": None,
        "last_success_at": None,
        "next_run_at": None,
        "title": None,
        "tone": "plain",
        "note": None,
        "lines": [{"label": "Version", "value": "0.3.0", "at": None, "tone": "plain"}],
    }
    assert client.get("/api/v1/runs?page=2").json() == {
        "items": [],
        "page": 2,
        "pages": 1,
        "per_page": 50,
        "total": 0,
    }


def test_the_page_size_is_read_when_the_page_is_served(made, monkeypatch):
    client, db, ledger = made
    for n in range(1, 4):
        run(db, ledger, n, "2026-01-01 07:00:00", "2026-01-01 07:00:10", "success", 1)
    monkeypatch.setattr(api, "PER_PAGE", 2)
    got = client.get("/api/v1/runs").json()
    assert (len(got["items"]), got["per_page"], got["pages"]) == (2, 2, 2)


def test_status_and_runs_are_the_recorded_answers(made):
    client, db, ledger = made
    seed(db, ledger)
    assert client.get("/api/v1/status").json() == fixture("status.json")
    assert client.get("/api/v1/runs").json() == fixture("runs.json")


def test_an_app_can_put_its_own_keys_beside_the_shared_status(made):
    client, db, ledger = made
    seed(db, ledger)
    shared = api.status_body(
        db, name="okimono", version="1.2.3", ledger=ledger, next_run=lambda: NEXT
    )
    assert shared == client.get("/api/v1/status").json()


def test_a_run_in_progress_is_running_only_while_the_lock_is_held(made):
    client, db, ledger = made
    seed(db, ledger)
    with ledger.only(db) as mine:
        assert mine
        ledger.start(db, "manual")
        got = client.get("/api/v1/status").json()
        assert (got["running"], got["last_run"]["status"]) == (True, "running")
        assert got["last_run"]["finished_at"] is None
        assert got["last_success_at"] == "2026-01-02T07:00:52Z"
    # The process died without finishing: the row still says running, the lock says no.
    got = client.get("/api/v1/status").json()
    assert (got["running"], got["last_run"]["status"]) == (False, "interrupted")
    assert client.get("/api/v1/runs").json()["items"][0]["status"] == "interrupted"
    assert db.one(f"SELECT status FROM {ledger.runs} WHERE id = 4")["status"] == "running"


def test_a_run_marked_interrupted_reads_as_interrupted(made):
    client, db, ledger = made
    ledger.start(db)
    ledger.mark_interrupted(db)
    last = client.get("/api/v1/status").json()["last_run"]
    assert last["status"] == "interrupted"
    assert last["finished_at"] == last["started_at"]


def test_runs_are_paged_newest_first(made):
    client, db, ledger = made
    for n in range(1, 53):
        run(db, ledger, n, "2026-01-01 07:00:00", "2026-01-01 07:00:10", "success", 1)
    first = client.get("/api/v1/runs").json()
    assert [r["id"] for r in first["items"]][:2] == [52, 51]
    assert (len(first["items"]), first["page"], first["pages"], first["total"]) == (50, 1, 2, 52)
    last = client.get("/api/v1/runs?page=2").json()
    assert ([r["id"] for r in last["items"]], last["page"], last["pages"]) == ([2, 1], 2, 2)
    past = client.get("/api/v1/runs?page=3").json()
    assert (past["items"], past["page"], past["pages"], past["total"]) == ([], 3, 2, 52)


def test_no_runs_is_one_empty_page(made):
    client, _, _ = made
    assert client.get("/api/v1/runs").json() == {
        "items": [],
        "page": 1,
        "pages": 1,
        "per_page": 50,
        "total": 0,
    }


@pytest.mark.parametrize("page", ["0", "-1", "two", "1.0", "", " 1", "01", "9999999999"])
def test_a_bad_page_is_refused_not_read_as_page_one(made, page):
    client, _, _ = made
    got = client.get("/api/v1/runs", params={"page": page})
    assert got.status_code == 400
    assert got.json() == {"error": "Page must be a whole number from 1."}


def test_an_error_is_one_shape(made):
    client, _, _ = made
    got = client.get("/api/v1/gone")
    assert (got.status_code, got.json()) == (404, {"error": "No such thing."})
    got = client.put("/api/v1/things/locked", json={"seen": 7})
    assert (got.status_code, got.json()) == (422, {"error": "This one cannot be changed."})


def test_the_frameworks_own_errors_take_the_same_shape_under_the_api(made):
    client, _, _ = made
    got = client.post("/api/v1/status")
    assert (got.status_code, got.json()) == (405, {"error": "Method Not Allowed."})
    assert got.headers["allow"] in ("GET", "GET, HEAD")  # HEAD too from FastAPI 0.170
    got = client.get("/api/v1/nowhere")
    assert (got.status_code, got.json()) == (404, {"error": "Not Found."})
    got = client.post("/api/v1/counts", json={"a": "not a number"})
    assert (got.status_code, got.json()) == (422, {"error": "The request could not be read."})


def test_pages_outside_the_api_keep_the_frameworks_answers(made):
    client, _, _ = made
    assert client.get("/nowhere").json() == {"detail": "Not Found"}
    got = client.get("/pages/two")
    assert got.status_code == 422 and "detail" in got.json()


def test_a_stale_write_is_refused_with_the_current_version(made):
    client, _, _ = made
    assert client.put("/api/v1/things/a", json={"seen": 7}).json() == {"key": "a", "version": 8}
    for body in ({"seen": 6}, {}):
        got = client.put("/api/v1/things/a", json=body)
        assert got.status_code == 409
        assert got.json() == {
            "error": "This has changed since it was loaded. Reload it.",
            "current": 7,
        }


@pytest.mark.parametrize("current", (None, 0, 7, {"id": 3, "seen": "a"}))
def test_a_write_that_found_itself_stale_raises_the_same_refusal(current):
    app = FastAPI()
    api.errors(app)

    def work():
        return api.stale(current)  # as from inside a transaction that must still commit

    @app.put("/api/v1/raised")
    def raised():
        try:
            raise LookupError("stale")
        except LookupError as e:
            raise api.stale(current) from e

    @app.put("/api/v1/returned")
    def returned():
        out = work()
        if isinstance(out, api.Problem):
            raise out
        return out

    @app.put("/api/v1/checked")
    def checked():
        api.check_seen("something else", current)

    client = TestClient(app)
    want = {"error": "This has changed since it was loaded. Reload it.", "current": current}
    for path in ("raised", "returned", "checked"):
        got = client.put(f"/api/v1/{path}")
        assert (got.status_code, got.json()) == (409, want)


def test_a_stale_refusal_is_returned_and_may_say_its_own_sentence():
    got = api.stale(4)
    assert isinstance(got, api.Problem)
    assert (got.status, got.error, got.extra) == (409, api.STALE, {"current": 4})
    assert api.STALE == "This has changed since it was loaded. Reload it."
    # sent as a sentence, like every other error
    assert api.stale(4, "somebody voted first").error == runs.sentence("somebody voted first")
    assert api.stale(4, "Somebody voted first.").error == "Somebody voted first."


def test_times():
    assert api.iso(None) is None and api.iso(0.0) is None and api.iso("") is None
    assert api.iso("2026-01-02 07:00:52") == "2026-01-02T07:00:52Z"
    assert api.iso(1767337252.0) == "2026-01-02T07:00:52Z"


def test_an_apps_own_error_pages_survive_and_a_mounted_app_is_still_recognised(tmp_path):
    inner = FastAPI()

    @inner.exception_handler(HTTPException)
    def own(_request, exc):
        return PlainTextResponse(f"our page for {exc.status_code}", status_code=exc.status_code)

    api.mount(inner, name="okimono", version="1", db=DB(tmp_path / "a.db", runs.Ledger().schema))
    outer = FastAPI()
    outer.mount("/collector", inner)
    client = TestClient(outer)
    assert client.get("/collector/nowhere").text == "our page for 404"
    got = client.post("/collector/api/v1/status")
    assert (got.status_code, got.json()) == (405, {"error": "Method Not Allowed."})
    assert client.get("/collector/api/v1/status").json()["name"] == "okimono"
    assert client.get("/collector/api/v10/x").text == "our page for 404"


@pytest.mark.parametrize("own", [None, 500, Exception])
def test_an_unhandled_failure_keeps_the_shape_and_says_nothing_of_itself(tmp_path, own):
    app = FastAPI()
    if own is not None:
        app.add_exception_handler(
            own, lambda _request, _exc: PlainTextResponse("our crash page", status_code=500)
        )

    @app.get("/boom")
    @app.get("/api/v1/boom")
    def boom():
        raise RuntimeError("the secret detail")

    api.mount(app, name="okimono", version="1", db=DB(tmp_path / "a.db", runs.Ledger().schema))
    client = TestClient(app, raise_server_exceptions=False)
    got = client.get("/api/v1/boom")
    assert (got.status_code, got.json()) == (500, {"error": "Something went wrong on the server."})
    page = client.get("/boom")
    assert page.status_code == 500
    assert page.text == ("Internal Server Error" if own is None else "our crash page")


def test_handlers_found_before_the_general_one_are_wrapped_too(tmp_path):
    app = FastAPI()
    off_loop = []

    @app.exception_handler(404)
    def missing(_request, _exc):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            off_loop.append(True)
        return PlainTextResponse("our 404 page", status_code=404)

    @app.exception_handler(FastHTTPException)
    def narrower(_request, exc):
        return PlainTextResponse("our page", status_code=exc.status_code)

    @app.get("/teapot")
    @app.get("/api/v1/teapot")
    def teapot():
        raise FastHTTPException(418, "No coffee here.")

    api.mount(app, name="okimono", version="1", db=DB(tmp_path / "a.db", runs.Ledger().schema))
    client = TestClient(app)
    assert client.get("/nowhere").text == "our 404 page"
    assert off_loop == [True]  # a plain handler still runs off the event loop
    assert client.get("/api/v1/nowhere").json() == {"error": "Not Found."}
    assert client.get("/teapot").text == "our page"
    assert client.get("/api/v1/teapot").json() == {"error": "No coffee here."}


def test_a_root_path_the_proxy_already_stripped_is_not_stripped_again(tmp_path):
    app = FastAPI()
    api.mount(app, name="okimono", version="1", db=DB(tmp_path / "a.db", runs.Ledger().schema))
    client = TestClient(app, root_path="/a")
    assert client.get("/api/v1/nowhere").json() == {"error": "Not Found."}
    assert client.get("/api/v1/status").json()["name"] == "okimono"


def test_errors_alone_shapes_an_app_that_writes_its_own_status():
    app = FastAPI()
    api.errors(app)

    @app.get("/api/v1/thing")
    def thing():
        raise api.Problem(422, "This one cannot be changed.")

    client = TestClient(app)
    assert client.get("/api/v1/thing").json() == {"error": "This one cannot be changed."}
    assert client.get("/api/v1/status").json() == {"error": "Not Found."}
    assert client.get("/nowhere").json() == {"detail": "Not Found"}


def test_the_database_may_be_opened_after_mount(tmp_path):
    app, opened = FastAPI(), []
    api.mount(app, name="okimono", version="1", db=lambda: opened[0])
    opened.append(DB(tmp_path / "a.db", runs.Ledger().schema))
    client = TestClient(app)
    assert client.get("/api/v1/status").json()["last_run"] is None
    assert client.get("/api/v1/runs").json()["total"] == 0


def test_a_partial_last_run_says_how_much_failed(made):
    client, db, ledger = made
    run(db, ledger, 1, "2026-01-01 07:00:00", "2026-01-01 07:01:12", "partial", 18)
    ledger.source(db, 1, "Hobby Den", count=18, seconds=3.4)
    ledger.source(db, 1, "Model Yard", error="HTTP 503", seconds=20.01)
    ledger.source(db, 1, "Toy Shed", count=2, seconds=1, partial=True)
    got = client.get("/api/v1/status").json()
    assert got["title"] == "Last run partial"
    assert [(x["label"], x["value"]) for x in got["lines"][:2]] == [
        ("Last run", "Partial: 1 of 3 sources failed, 1 cut short"),
        ("Last delivered", None),  # the same run: it delivered, so only its time is shown
    ]
    db.run(f"UPDATE {ledger.runs} SET error = 'Stopped early: the daily limit'")
    got = client.get("/api/v1/status").json()
    assert got["lines"][0]["value"] == "Partial. Stopped early: the daily limit."


def test_status_takes_the_apps_word_for_a_run(tmp_path):
    app = FastAPI()
    db = DB(tmp_path / "a.db", runs.Ledger().schema)
    api.mount(app, name="loops", version="1", db=db, noun="read", doing="Reading")
    status = TestClient(app).get("/api/v1/status").json()
    assert status["title"] == "No reads yet" and status["lines"][0]["label"] == "Last read"


def test_a_web_pager_becomes_the_phones_page():
    rows = ["c"]  # the web page past the end shows the last page's rows
    assert api.from_pager(rows, pages.pager(2, 2, total=3), 2) == api.paged(rows, 2, 3, 2)
    past = api.from_pager(rows, pages.pager(9, 2, total=3), 9)
    assert past == {"items": [], "page": 9, "pages": 2, "per_page": 2, "total": 3}
    none = api.from_pager([], pages.pager(1, 50, total=0), 1)
    assert none == {"items": [], "page": 1, "pages": 1, "per_page": 50, "total": 0}
    assert api.from_pager([], pages.pager(2, 50, total=0), 2)["page"] == 2
    with pytest.raises(ValueError):
        api.from_pager(rows, pages.pager(1, 2, more=True), 1)


def test_a_selects_choices_become_the_pickers():
    assert api.choices([("ai", "AI"), (3, "Example")]) == [
        {"value": "ai", "label": "AI"},
        {"value": 3, "label": "Example"},
    ]
    assert api.choices(["new", 7]) == [{"value": "new", "label": "new"}, {"value": 7, "label": 7}]
    top, groups = [("", "All")], [("Cards", [("mtg", "Magic")]), ("Other", ["misc"])]
    flat = api.choices([*top, *(c for _, group in groups for c in group)])
    assert [c["value"] for c in flat] == ["", "mtg", "misc"]
    assert api.choices([]) == []
