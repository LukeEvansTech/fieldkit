"""The shared Runs page, Run now and runs.begin: the page says what the phone says."""

import html
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import api, pages, runs
from fieldkit.db import DB

TABS = [("shelf", "Shelf", "/"), ("runs", "Runs", "/runs")]
SAME = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}


def add(db, run_id, status, listings=0, error=None, finished="2026-01-02 07:00:52"):
    db.run(
        "INSERT INTO runs (id, started, finished, status, trigger, listings, error)"
        " VALUES (?, '2026-01-02 07:00:00', ?, ?, 'schedule', ?, ?)",
        run_id,
        None if status == "running" else finished,
        status,
        listings,
        error,
    )


def build(tmp_path, **kw):
    db = DB(
        tmp_path / "app.db",
        runs.SCHEMA + "ALTER TABLE runs ADD COLUMN alerted INTEGER;",
    )
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", TABS)
    pages.runs_page(app, tpl, db=lambda: db, **kw)
    api.mount(app, name="okimono", version="1", db=db)
    return TestClient(app), db


def test_no_runs_is_the_empty_state(tmp_path):
    client, _ = build(tmp_path)
    page = client.get("/runs").text
    assert "<h3>No runs yet</h3>" in page and "<table>" not in page
    assert 'http-equiv="refresh"' not in page
    assert '<button class="btn primary" type="submit">Run now</button>' in page
    assert 'action="/runs/now"' in page


def test_every_state_reads_as_the_phone_reads_it(tmp_path):
    client, db = build(tmp_path)
    for n, status in enumerate(("success", "partial", "failed", "interrupted", "running"), 1):
        add(
            db,
            n,
            status,
            listings=1234 if n == 1 else 2,
            error="HTTP 503" if n == 3 else None,
        )
    runs.source(db, 2, "Model Yard", error="HTTP 503")
    runs.source(db, 2, "Hobby Den", count=2)
    page = html.unescape(client.get("/runs").text)
    phone = client.get("/api/v1/runs").json()["items"]
    assert [r["state_label"] for r in phone] == [
        "Interrupted",  # marked running, the lock is free
        "Interrupted",
        "Failed",
        "Partial",
        "Succeeded",
    ]
    for r in phone:
        assert f'">{r["state_label"]}</span>' in page
        if r["summary"]:
            assert r["summary"] in page
    assert '<td data-label="Read" class="num">1,234</td>' in page
    assert '<td data-label="Summary" class="wide">1,234 listings read.' in page
    assert '<p class="failed">HTTP 503</p>' in page
    assert "Model Yard: FAILED (HTTP 503)</li>" in page and "Hobby Den: ok, 2 listings</li>" in page
    assert "Last run" in page and "Interrupted" in page
    assert 'http-equiv="refresh"' not in page


def test_a_live_run_refreshes_results_and_presses_the_button(tmp_path):
    client, db = build(tmp_path)
    with runs.only(db):
        add(db, 1, "running")
        page = client.get("/runs").text
    assert 'http-equiv="refresh"' not in page
    assert 'href="/runs" data-runs-refresh="/runs"' in page
    assert 'data-runs-panel="results"' in page
    assert 'class="scroll" tabindex="0" role="region" aria-label="Runs"' in page
    assert 'disabled aria-pressed="true">Running</button>' in page
    assert ">Running</span>" in page and "Running now" in page


def test_live_page_exposes_a_changed_or_cleared_count_at_the_same_destination(tmp_path):
    counts = {"shelf": 7}
    client, db = build(tmp_path, context=lambda _: {"nav": "runs", "counts": counts})
    with runs.only(db):
        assert '<a href="/">Shelf <b class="num">7</b></a>' in client.get("/runs").text
    counts["shelf"] = 0
    assert '<a href="/">Shelf <b class="num">0</b></a>' in client.get("/runs").text
    counts.clear()
    assert '<a href="/">Shelf</a>' in client.get("/runs").text


def test_extra_columns_by_name_and_by_callable(tmp_path):
    columns = [
        ("Alerted", "alerted"),
        ("Search", lambda row: f"#{row['id']}"),
        ("Gone", "nope"),
    ]
    client, db = build(tmp_path, columns=columns)
    add(db, 1, "success")
    db.run("UPDATE runs SET alerted = 4321")
    page = client.get("/runs").text
    assert "<th>Alerted</th><th>Search</th><th>Gone</th>" in page
    assert '<td data-label="Alerted">4,321</td>' in page
    assert '<td data-label="Search">#1</td>' in page
    assert '<td data-label="Gone">unknown</td>' in page


def test_paging_and_a_bad_page(tmp_path):
    client, db = build(tmp_path, per_page=2)
    for n in range(1, 6):
        add(db, n, "success", listings=n)
    page = client.get("/runs?page=2").text
    assert "Showing 3 to 4 of 5 runs" in page and 'href="/runs?page=3"' in page
    assert "5 runs" in page
    assert "Showing 5 to 5 of 5" in client.get("/runs?page=99").text  # kept to the last page
    assert client.get("/runs?page=x").status_code == 400
    assert client.get("/runs?page=0").status_code == 400


def test_no_button_without_run_now(tmp_path):
    client, _ = build(tmp_path, run_now=None)
    assert "Run now" not in client.get("/runs").text


def test_notices_from_the_redirect(tmp_path):
    codes = {"off": ("warn", "Sweeps are switched off."), "late": "Too late today."}
    client, _ = build(tmp_path, context=lambda _r: {"run_codes": codes})
    assert "Run started." in client.get("/runs?run=started").text
    assert "A run is already going." in client.get("/runs?run=busy").text
    assert '<p class="notice warn" role="status">Sweeps are switched off.</p>' in (
        client.get("/runs?run=off").text
    )
    assert (
        '<p class="notice" role="status">Too late today.</p>' in client.get("/runs?run=late").text
    )
    assert 'class="notice' not in client.get("/runs?run=whatever").text


def test_the_schedule_is_on_the_status_line(tmp_path):
    client, _ = build(tmp_path, schedule=lambda: "0 2,14 * * *")
    page = client.get("/runs").text
    # "Next run now" in the minute before a run, "Next run in …" otherwise
    assert "Next run " in page and " · daily at 02:00 and 14:00" in page


# runs.begin


def test_begin_says_true_while_the_job_holds_the_lock(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    release = threading.Event()

    def job(_trigger):
        with runs.only(db) as mine:
            if not mine:
                return False
            release.wait(5)
            return True

    assert runs.begin(db, job) is True
    assert runs.busy(db)
    release.set()


def test_begin_passes_a_refusal_and_a_code_through(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)

    def job(_trigger):
        with runs.only(db) as mine:
            return mine

    with runs.only(db):
        assert runs.begin(db, job) is False
    assert runs.begin(db, lambda _t: "off") == "off"
    assert runs.begin(db, lambda t: t == "manual") is True


def test_begin_never_raises(tmp_path, caplog):
    db = DB(tmp_path / "a.db", runs.SCHEMA)

    def job(_trigger):
        raise RuntimeError("boom")

    assert runs.begin(db, job) == "failed"
    assert "crashed" in caplog.text


def test_begin_gives_up_waiting_with_true(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    started = time.monotonic()
    assert runs.begin(db, lambda _t: time.sleep(1) or False, wait=0.2) is True
    assert time.monotonic() - started < 0.9


def test_begin_does_not_take_a_scheduled_run_for_its_own(tmp_path):
    """The schedule takes a lock that was free when begin was called, before the job tries."""
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    asked, taken, release = threading.Event(), threading.Event(), threading.Event()

    def scheduled():
        assert asked.wait(5)
        with runs.only(db) as mine:
            assert mine
            taken.set()
            release.wait(5)

    def job(_trigger):
        asked.set()
        assert taken.wait(5)
        time.sleep(0.3)  # several of begin's looks, all at the other run's lock
        with runs.only(db) as mine:
            return mine

    other = threading.Thread(target=scheduled)
    other.start()
    try:
        assert runs.begin(db, job, wait=5) is False
    finally:
        release.set()
        other.join(5)


def test_two_begins_at_once_start_one_run(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    together, release = threading.Barrier(2), threading.Event()
    answers = []

    def job(_trigger):
        together.wait(5)  # both were asked for while the lock was free
        with runs.only(db) as mine:
            if mine:
                release.wait(5)
                return True
        time.sleep(0.3)  # refused, and slow to say so
        return False

    asks = [
        threading.Thread(target=lambda: answers.append(runs.begin(db, job, wait=4)))
        for _ in range(2)
    ]
    for ask in asks:
        ask.start()
    for ask in asks:
        ask.join(10)
    release.set()
    assert sorted(answers) == [False, True]


def test_begin_does_not_take_a_lock_of_another_name_for_the_one_asked_about(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    other = DB(tmp_path / "b.db", runs.SCHEMA)

    def job(_trigger):
        with runs.only(db, "digest") as mine, runs.only(other) as elsewhere:
            assert mine and elsewhere
            time.sleep(0.3)  # several of begin's looks
        return "off"

    assert runs.begin(db, job, wait=5) == "off"


def test_a_lock_the_job_let_go_no_longer_counts(tmp_path):
    """An app's job may take the lock for a moment to open its database, then be refused it."""
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    seen, done = [], threading.Event()

    def job(_trigger):
        claim = runs._worker.claim  # pylint: disable=protected-access
        seen.append(claim.held)
        with runs.only(db):
            seen.append(claim.held)
        seen.append(claim.held)
        with pytest.raises(RuntimeError), runs.only(db):
            raise RuntimeError("boom")
        seen.append(claim.held)
        done.set()
        return True

    assert runs.begin(db, job) is True
    assert done.wait(5) and seen == [False, True, False, False]


def test_begin_sees_its_job_get_a_named_lock_it_waited_for(tmp_path, monkeypatch):
    """Held by another when asked; the job waits, gets it, and is seen at once. The job opens the
    database by another spelling of its path."""
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    monkeypatch.chdir(tmp_path)
    same = DB("a.db", runs.SCHEMA)
    tried, release = threading.Event(), threading.Event()

    def job(_trigger):
        tried.set()
        with runs.only(same, "digest", wait=5) as mine:
            release.wait(10)
            return mine

    answers = []
    with runs.only(db, "digest"):
        ask = threading.Thread(
            target=lambda: answers.append(runs.begin(db, job, name="digest", wait=30))
        )
        ask.start()
        assert tried.wait(5)
        ask.join(0.3)
        assert ask.is_alive() and not answers  # still the other run's lock
    ask.join(5)
    assert answers == [True] and not release.is_set()
    release.set()


# pages.run_now


@pytest.fixture
def pressed():
    calls = []
    answer = {"value": True}

    def start(trigger):
        calls.append(trigger)
        return answer["value"]

    app = FastAPI()
    pages.run_now(app, start=start)
    return TestClient(app, follow_redirects=False), calls, answer


@pytest.mark.parametrize(
    ("value", "code"),
    [
        (True, "started"),
        (False, "busy"),
        ("off", "off"),
        ("<script>", "busy"),
        (None, "busy"),
    ],
)
def test_run_now_redirects_with_the_code(pressed, value, code):
    client, calls, answer = pressed
    answer["value"] = value
    got = client.post("/runs/now", headers=SAME)
    assert (got.status_code, got.headers["location"]) == (303, f"/runs?run={code}")
    assert calls == ["manual"]


def test_run_now_refuses_another_site_and_reads(pressed):
    client, calls, _ = pressed
    got = client.post("/runs/now", headers={"sec-fetch-site": "cross-site"})
    assert got.status_code == 403 and got.json() == {"detail": "Cross-site request refused"}
    got = client.post("/runs/now", headers={"origin": "https://evil.example"})
    assert got.status_code == 403
    assert client.get("/runs/now").status_code == 405
    assert calls == []


def test_run_now_refuses_a_bad_back_path():
    with pytest.raises(ValueError):
        pages.run_now(FastAPI(), start=lambda _t: True, back="//elsewhere.example")


# api.Problem


def test_a_refusal_is_sent_as_a_sentence():
    assert api.Problem(422, "no such role").error == "No such role."
    assert str(api.Problem(422, "  done already ")) == "Done already."
    assert api.problem(404, "gone").body == b'{"error":"Gone."}'
    assert api.problem(409, "Changed. Reload it.", current=3).body == (
        b'{"error":"Changed. Reload it.","current":3}'
    )


def test_the_refresh_keeps_the_page_and_drops_the_notice(tmp_path):
    client, db = build(tmp_path, per_page=1)
    add(db, 1, "success")
    with runs.only(db):
        add(db, 2, "running")
        page = client.get("/runs?run=started&page=2").text
    assert 'data-runs-refresh="/runs?page=2"' in page


def test_a_column_that_raises_shows_the_missing_mark(tmp_path, caplog):
    client, db = build(tmp_path, columns=[("Broken", lambda row: 1 / 0)])
    add(db, 1, "success")
    add(db, 2, "success")
    got = client.get("/runs")
    assert got.status_code == 200 and '<td data-label="Broken">unknown</td>' in got.text
    assert caplog.text.count("column Broken (ZeroDivisionError) could not be read") == 1


@pytest.mark.parametrize("schedule, tz", [("0 0 31 2 *", "UTC"), ("0 6 * * *", "Nowhere/Land")])
def test_a_schedule_with_no_next_time_is_still_shown(tmp_path, caplog, schedule, tz):
    client, _ = build(tmp_path, schedule=schedule, tz=tz)
    got = client.get("/runs")
    assert got.status_code == 200 and "Next " not in got.text
    assert "no next time for the schedule: " in caplog.text


@pytest.mark.parametrize("back", ["/runs?x=1", "/runs#top"])
def test_run_now_refuses_a_back_path_with_a_query_or_fragment(back):
    with pytest.raises(ValueError):
        pages.run_now(FastAPI(), start=lambda _t: True, back=back)


def test_a_sentence_keeps_a_word_with_an_inner_capital():
    assert api.Problem(422, "eBay token expired").error == "eBay token expired."


def _alerted(row):
    return "bad" if row["alerts"] == "failed" else None


def test_a_tone_marks_a_run_whose_mail_failed_and_the_status_line_follows(tmp_path):
    client, db = build(tmp_path, tone=_alerted)
    add(db, 1, "success")
    add(db, 2, "success")
    db.run("UPDATE runs SET alerts = 'failed' WHERE id = 2")
    page = client.get("/runs").text
    assert page.count('<span class="badge bad">Succeeded</span>') == 1  # run 2
    assert page.count('<span class="badge ok">Succeeded</span>') == 1  # run 1: None, default
    assert '<i class="dot bad"></i>Last run' in page
    phone = client.get("/api/v1/runs").json()["items"]
    assert [r["tone"] for r in phone] == ["ok", "ok"]  # the phone's answer is unchanged


def test_without_a_tone_the_newest_run_keeps_its_own(tmp_path):
    client, db = build(tmp_path, tone=_alerted)
    add(db, 1, "partial")
    page = client.get("/runs").text
    assert '<span class="badge warn">Partial</span>' in page
    assert '<i class="dot warn"></i>Last run' in page


def test_a_tone_that_raises_keeps_the_default_with_one_warning(tmp_path, caplog):
    client, db = build(tmp_path, tone=lambda row: 1 / 0)
    add(db, 1, "success")
    add(db, 2, "failed")
    got = client.get("/runs")
    assert got.status_code == 200
    assert '<span class="badge bad">Failed</span>' in got.text
    assert '<span class="badge ok">Succeeded</span>' in got.text
    assert caplog.text.count("tone (ZeroDivisionError) could not be read") == 1


def test_an_apps_own_status_is_worded_by_states(tmp_path):
    client, db = build(tmp_path, states={"skipped": ("Skipped", "warn")})
    add(db, 1, "skipped")
    page = client.get("/runs").text
    assert '<span class="badge warn">Skipped</span>' in page
    assert '<i class="dot warn"></i>Last run' in page and "Skipped" in page


def test_the_summary_takes_the_whole_row_on_a_phone():
    from fieldkit import design  # pylint: disable=import-outside-toplevel

    sheet = (design.PATH / "app.css").read_text(encoding="utf-8")
    assert "td.wide {\n    grid-column: 1 / -1;" in sheet


def test_a_run_links_to_its_own_page(tmp_path, caplog):
    def link(row):
        if row["id"] == 3:
            raise KeyError("boom")
        return f"/runs/{row['id']}?a=1&b=2" if row["id"] == 1 else None

    client, db = build(tmp_path, link=link)
    for n in (1, 2, 3):
        add(db, n, "success")
    page = client.get("/runs").text
    assert page.count('<a href="/runs/1?a=1&amp;b=2"><time class="when"') == 1
    assert page.count("<a href=") - page.count('<a href="/') == 0
    assert page.count('<td><time class="when"') == 2  # None and the raising one: no link
    assert caplog.text.count("link (KeyError) could not be read") == 1
    assert "boom" not in caplog.text


def test_a_link_off_the_site_is_dropped(tmp_path, caplog):
    client, db = build(tmp_path, link=lambda _row: "javascript:alert(1)")
    add(db, 1, "success")
    page = client.get("/runs").text
    assert "javascript" not in page and "link (ValueError) could not be read" in caplog.text


def test_status_items_follow_the_librarys_own(tmp_path):
    client, db = build(
        tmp_path,
        schedule="0 7 * * *",
        status=lambda request: [("warn", "2 searches off"), ("", request.url.path)],
    )
    add(db, 1, "success")
    page = client.get("/runs").text
    at = [page.index(s) for s in ("Last run", "Next run", "2 searches off", "/runs</span>")]
    assert at == sorted(at)
    assert '<i class="dot warn"></i>2 searches off' in page


def _by_status(request):
    wanted = request.query_params.get("status")
    return ("status = ?", (wanted,)) if wanted else None


def test_a_filter_narrows_the_rows_and_the_count(tmp_path):
    client, db = build(tmp_path, where=_by_status, keep=("status",))
    for n, state in enumerate(("success", "failed", "success", "failed", "failed"), 1):
        add(db, n, state)
    page = client.get("/runs?status=failed").text
    assert page.count('<span class="badge bad">Failed</span>') == 3
    assert ">Succeeded</span>" not in page.split("<table>")[1]
    assert "3 runs" in page
    whole = client.get("/runs").text  # None: no filter
    assert "5 runs" in whole and whole.count(">Succeeded</span>") >= 2


def test_the_pager_and_refresh_keep_only_the_named_parameters(tmp_path):
    client, db = build(tmp_path, per_page=1, where=_by_status, keep=("status",))
    for n in (1, 2, 3):
        add(db, n, "failed")
    page = client.get("/runs?status=failed&sort=new&run=started").text
    assert 'href="/runs?status=failed&amp;page=2"' in page
    assert "sort=" not in page.split("pager")[-1]
    with runs.only(db):
        add(db, 4, "running")
        live = client.get("/runs?status=running&sort=new&page=1").text
    assert 'data-runs-refresh="/runs?status=running"' in live


def test_bound_values_cannot_inject(tmp_path):
    client, db = build(tmp_path, where=_by_status, keep=("status",))
    add(db, 1, "success")
    page = client.get("/runs", params={"status": "x' OR 1=1 --"}).text
    assert "<table>" not in page and "<h3>No runs match</h3>" in page


HIDE = ("alerted IS NOT 1", ())


def _hidden(db, run_id, status):
    add(db, run_id, status)
    db.run("UPDATE runs SET alerted = 1 WHERE id = ?", run_id)


def test_scope_keeps_a_hidden_run_off_the_status_line(tmp_path):
    client, db = build(tmp_path, where=lambda _r: HIDE, scope=lambda _r: HIDE)
    add(db, 1, "success")
    _hidden(db, 2, "failed")
    page = client.get("/runs").text
    status = page.split("<table>")[0]
    assert '<i class="dot ok"></i>Last run' in status and "dot bad" not in status
    assert ">Failed</span>" not in page and "1 run" in page


def test_without_scope_the_status_line_reads_the_newest_of_all(tmp_path):
    client, db = build(tmp_path, where=lambda _r: HIDE)
    add(db, 1, "success")
    _hidden(db, 2, "failed")
    status = client.get("/runs").text.split("<table>")[0]
    assert '<i class="dot bad"></i>Last run' in status


def _alive(row):
    return row["status"] == "running"


def test_scope_keeps_a_hidden_running_row_from_reading_as_running(tmp_path):
    client, db = build(tmp_path, where=lambda _r: HIDE, scope=lambda _r: HIDE, alive=_alive)
    add(db, 1, "success")
    _hidden(db, 2, "running")
    page = client.get("/runs").text
    assert 'http-equiv="refresh"' not in page and "Running now" not in page


def test_without_scope_a_hidden_running_row_reads_as_running(tmp_path):
    client, db = build(tmp_path, alive=_alive)
    _hidden(db, 1, "running")
    assert "Running now" in client.get("/runs").text


def test_a_filter_with_no_rows_says_so_and_links_to_all(tmp_path):
    client, db = build(tmp_path, where=_by_status, keep=("status",))
    add(db, 1, "success")
    page = client.get("/runs?status=failed").text
    assert "<h3>No runs match</h3>" in page and "No runs yet" not in page
    assert '<a class="btn" href="/runs">Show all</a>' in page


def test_an_empty_ledger_still_says_no_runs_yet_under_a_filter(tmp_path):
    client, db = build(tmp_path, where=lambda _r: HIDE, scope=lambda _r: HIDE)
    _hidden(db, 1, "success")  # only hidden rows: nothing to show all of
    page = client.get("/runs").text
    assert "<h3>No runs yet</h3>" in page and "Show all" not in page


def test_a_column_may_link_to_a_page_of_the_app(tmp_path, caplog):
    cols = [
        ("Search", lambda row: (f"Search <{row['id']}>", f"/searches/{row['id']}?a=1&b=2")),
        ("Off", lambda row: ("Elsewhere", "https://example.com/x")),
        ("Script", lambda row: ("Bad", "javascript:alert(1)")),
    ]
    client, db = build(tmp_path, columns=cols)
    add(db, 1, "success")
    add(db, 2, "success")
    page = client.get("/runs").text
    assert (
        '<td data-label="Search"><a href="/searches/1?a=1&amp;b=2">Search &lt;1&gt;</a></td>'
        in page
    )
    assert '<td data-label="Off">Elsewhere</td>' in page
    assert '<td data-label="Script">Bad</td>' in page
    assert "example.com" not in page and "javascript" not in page
    assert caplog.text.count("could not be read") == 1
    assert "link in column Off" in caplog.text and "link in column Script" in caplog.text


def test_source_lines_can_carry_their_time(tmp_path):
    client, db = build(tmp_path, source_seconds=True)
    add(db, 1, "partial")
    runs.source(db, 1, "Yahoo", count=3, seconds=12.4)
    runs.source(db, 1, "Bing", error="HTTP 503", seconds=75)
    runs.source(db, 1, "Unmeasured", count=1)
    page = client.get("/runs").text
    assert "<li>Yahoo: ok, 3 listings, 12 s</li>" in page
    assert "<li>Bing: FAILED (HTTP 503), 1 min 15 s</li>" in page
    assert "<li>Unmeasured: ok, 1 listing</li>" in page
    assert runs.line(db.one("SELECT * FROM run_sources WHERE name = 'Yahoo'")) == (
        "Yahoo: ok, 3 listings"
    )


def _as_rows(db, text_ids=True):
    """An app's own run table, as plain mappings: the ledger's rows with text ids."""

    def rows(_request, limit, offset):
        found = []
        # pylint: disable-next=protected-access
        for row, sources in api._rows(db, runs.Ledger(), limit, offset):
            mapped = dict(row)
            if text_ids:
                mapped["id"] = f"run-{row['id']:04}"
            found.append((mapped, [dict(s) for s in sources]))
        return found, db.one("SELECT COUNT(*) n FROM runs")["n"]

    return rows


def _own(tmp_path, data, **kw):
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", TABS)
    kw.setdefault("db", data)
    pages.runs_page(app, tpl, rows=_as_rows(data), **kw)
    return TestClient(app)


def _seed(db):
    add(db, 1, "success", listings=6907)
    runs.source(db, 1, "Yahoo", count=6907, seconds=12)
    add(db, 2, "partial", listings=3)
    runs.source(db, 2, "Model Yard", error="HTTP 503", seconds=4)
    runs.source(db, 2, "Hobby Den", count=3, partial=True)
    add(db, 3, "failed", error="boom")
    add(db, 4, "running")


def test_an_apps_own_rows_render_byte_for_byte_as_the_ledger(tmp_path):
    kw = {
        "columns": [("Alerts", "alerted")],
        "tone": lambda row: "warn" if row["listings"] == 3 else None,
        "source_seconds": True,
    }
    ledger, db = build(tmp_path, **kw)
    _seed(db)
    own = _own(tmp_path, db, **kw)
    a, b = ledger.get("/runs").text, own.get("/runs").text
    assert "<table>" in a and a.count("<tr>") == 5
    assert a.split("<main")[1] == b.split("<main")[1]
    assert "6,907 listings read." in b and "Yahoo: ok, 6,907 listings, 12 s" in b


def test_text_ids_link_to_their_own_page(tmp_path):
    _, db = build(tmp_path)
    add(db, 1, "success")
    own = _own(tmp_path, db, link=lambda row: f"/runs/{row['id']}")
    assert '<a href="/runs/run-0001"><time class="when"' in own.get("/runs").text


def test_own_rows_page_with_their_total(tmp_path):
    _, db = build(tmp_path)
    for n in range(1, 4):
        add(db, n, "success")
    own = _own(tmp_path, db, per_page=2)
    second = own.get("/runs?page=2").text
    assert "3 runs" in second and second.count("<tr>") == 2  # head and one row
    assert own.get("/runs?page=x").status_code == 400


def test_own_rows_running_is_the_sweep_lock_without_alive(tmp_path):
    _, db = build(tmp_path)
    add(db, 1, "running")
    own = _own(tmp_path, db)
    assert "Running now" not in own.get("/runs").text  # lock free: interrupted
    with runs.only(db):
        assert "Running now" in own.get("/runs").text


def test_own_rows_running_is_alive_when_given_and_needs_no_db(tmp_path):
    _, db = build(tmp_path)
    add(db, 1, "running")
    own = _own(tmp_path, db, db=None, alive=_alive)
    page = own.get("/runs").text
    assert "Running now" in page and "data-runs-refresh=" in page


@pytest.mark.parametrize(
    "kw",
    [
        {"where": _by_status},
        {"scope": lambda _r: HIDE},
        {"ledger": runs.Ledger()},
        {"db": None},  # the sweep lock needs it when alive is not given
    ],
)
def test_own_rows_refuse_what_they_replace(kw):
    args = {"db": object(), "rows": lambda *_a: ([], 0), **kw}
    with pytest.raises(ValueError, match="runs_page"):
        pages.runs_page(FastAPI(), None, **args)


def test_an_app_whose_ledger_is_not_of_runs_words_the_page_itself(tmp_path):
    c, db = build(tmp_path, noun="read", doing="Reading", note="These are not runs of a loop.")
    empty = html.unescape(c.get("/runs").text)
    assert "No reads yet" in empty and "A read is recorded each time one starts." in empty
    assert "Read now" in empty and "Run now" not in empty
    add(db, 1, "success", listings=3)
    page = html.unescape(c.get("/runs").text)
    assert "Last read" in page and "These are not runs of a loop." in page
    assert "Last run" not in page and "1 read" in page


def test_a_noun_that_does_not_take_an_s_gives_its_plural(tmp_path):
    c, db = build(tmp_path, noun="fetch", doing="Fetching", plural="fetches")
    wrong = "fetch" + "s"  # what an s alone would give
    empty = html.unescape(c.get("/runs").text)
    assert "No fetches yet" in empty and wrong not in empty
    add(db, 1, "success", listings=3)
    add(db, 2, "success", listings=3)
    page = html.unescape(c.get("/runs").text)
    assert "2 fetches" in page and wrong not in page


def test_a_note_that_is_markup_keeps_its_link_and_plain_text_is_escaped(tmp_path):
    from markupsafe import Markup

    note = Markup('See <a href="{}">the drafts</a>.').format("/drafts?a=1&b=2")
    assert (
        '<a href="/drafts?a=1&amp;b=2">the drafts</a>'
        in build(tmp_path, note=note)[0].get("/runs").text
    )
    (tmp_path / "b").mkdir()
    plain = build(tmp_path / "b", note="<b>x</b>")[0].get("/runs").text
    assert "<b>x</b>" not in plain and "&lt;b&gt;x&lt;/b&gt;" in plain
