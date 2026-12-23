"""The fieldkit_* metrics every app serves under one name."""

import datetime as dt

from fastapi import FastAPI
from fastapi.testclient import TestClient

from fieldkit import __version__, metrics, notify, push, runs
from fieldkit.db import DB


def test_an_app_with_nothing_but_a_name_still_says_what_it_runs():
    app = FastAPI()
    metrics.mount(app, "exam", "1.2.3", None)
    body = TestClient(app).get("/metrics").text
    assert f'fieldkit_build_info{{app="exam",version="1.2.3",fieldkit="{__version__}"}} 1\n' in body
    assert "fieldkit_last_success" not in body and "fieldkit_run" not in body


def test_the_shared_names_carry_the_apps_own_last_success_and_its_ledger(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    stamps = iter(["2026-01-01 07:00:00", "2026-01-01 07:00:42"])
    monkeypatch.setattr(runs, "now", lambda: next(stamps))
    run_id = runs.start(db)
    runs.source(db, run_id, "Hobby Den", count=18)
    runs.source(db, run_id, "Model Yard", error="TimeoutError")
    runs.finish(db, run_id)
    monkeypatch.setattr(runs, "now", lambda: "2026-01-01 07:01:00")
    notify.keep(db, "New deal", "", "sent")
    notify.keep(db, "Sweep failed", "", "failed: x")
    push.register(db, "ab" * 32, "production")
    app = FastAPI()
    metrics.mount(  # the app's own gauge keeps another name; the shared one does not
        app,
        "briefing",
        "2.0.0",
        lambda: 1767250842.4,
        last_success_name="last_fetch_success_timestamp_seconds",
        db=lambda: db,
        schedule="0 7 * * *",
    )
    body = TestClient(app).get("/metrics").text
    for line in [
        "briefing_last_fetch_success_timestamp_seconds 1767250842",
        "fieldkit_last_success_timestamp_seconds 1767250842",
        "fieldkit_schedule_interval_seconds 86400",
        "fieldkit_run_in_progress 0",
        "fieldkit_run_last_started_timestamp_seconds 1767250800",
        "fieldkit_run_last_duration_seconds 42",
        'fieldkit_run_last_status{status="partial"} 1',
        "fieldkit_run_last_items 18",
        "fieldkit_run_last_sources 2",
        "fieldkit_run_last_sources_failed 1",
        'fieldkit_notification_last_timestamp_seconds{status="failed"} 1767250860',
        'fieldkit_notification_last_timestamp_seconds{status="sent"} 1767250860',
        "fieldkit_phones_registered 1",
    ]:
        assert line + "\n" in body, line


def test_a_database_with_none_of_it_and_one_that_breaks_never_fail_the_scrape(tmp_path, caplog):
    empty = metrics.shared("okimono", "1", db=DB(tmp_path / "empty.db"))
    assert empty.count("\n") == 3 and "fieldkit_build_info" in empty
    assert not caplog.records  # a missing table is an app without that part, not a fault
    broken = metrics.shared("okimono", "1", db=lambda: 1 / 0, schedule="not a cron line")
    assert "fieldkit_build_info" in broken and "ZeroDivisionError" in caplog.text


def test_the_interval_is_the_longest_wait_between_runs():
    monday = dt.datetime(2026, 1, 5, tzinfo=dt.timezone.utc)
    assert metrics.interval("*/30 * * * *", now=monday) == 1800
    assert metrics.interval("0 7 * * 1-5", now=monday) == 3 * 86400
    new_york = dt.datetime(2026, 1, 5, 1, tzinfo=dt.timezone.utc)  # Sunday evening there
    assert metrics.interval("*/30 * * * 1-5", "America/New_York", new_york) == 174600
    ends = dt.datetime(2026, 12, 13, 12, tzinfo=dt.timezone.utc)
    assert metrics.interval("0 7 * * * 0 2026", now=ends) == 86400  # daily, until the year is out
    assert metrics.interval("0 7 * * * 0 2027", now=ends) == 86400  # and one yet to start
    half_hours = "*/30 * * * 1-5"  # no run from Friday 23:30 to Monday 00:00
    assert metrics.interval(half_hours, now=dt.datetime(2026, 1, 7, tzinfo=dt.timezone.utc)) == 1800
    repeated = dt.datetime(2026, 10, 25, 1, 15, tzinfo=dt.timezone.utc)  # 01:15 for the second time
    assert metrics.interval("*/30 * * * *", "Europe/London", repeated) == 1800
    friday = dt.datetime(2026, 1, 9, 10, 31, tzinfo=dt.timezone.utc)
    assert metrics.interval(half_hours, now=friday) == 1800  # the weekend ahead excuses nothing
    for day, hour in [(10, 12), (12, 0)]:  # in the weekend, and just after it
        at = dt.datetime(2026, 1, day, hour, 10, tzinfo=dt.timezone.utc)
        assert metrics.interval(half_hours, now=at) == 174600


def test_in_progress_reads_the_lock_the_apps_runs_take(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    with runs.only(db, "edition"):
        assert "fieldkit_run_in_progress 0" in metrics.shared("briefing", "1", db=db)
        named = metrics.shared("briefing", "1", db=db, lock=("fetch", "edition"))
        assert "fieldkit_run_in_progress 1" in named
    assert "fieldkit_run_in_progress 0" in metrics.shared("briefing", "1", db=db, lock="edition")


def test_runs_that_take_no_lock_are_going_when_the_app_says_and_where_picks_the_last(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    rows = "INSERT INTO runs (id, started, finished, status, trigger, listings) VALUES (?, ?, ?, ?, 's', ?)"
    db.run(rows, 1, "2026-01-01 07:00:00", "2026-01-01 07:00:10", "success", 4)
    db.run(rows, 2, "2026-01-01 08:00:00", "2026-01-01 08:00:01", "skipped", 0)
    db.run(rows, 3, "2026-01-01 09:00:00", None, "running", 0)
    said = metrics.shared(
        "subspy", "1", db=db, alive=lambda r: r["id"] == 3, where="status != 'skipped'"
    )
    assert "fieldkit_run_in_progress 1" in said and "fieldkit_run_last_items 4" in said
    quiet = metrics.shared("subspy", "1", db=db, alive=lambda r: False)
    assert "fieldkit_run_in_progress 0" in quiet and "fieldkit_run_last_items 0" in quiet


def test_a_failed_run_is_a_metric_whether_or_not_its_alert_left(tmp_path):
    db = DB(tmp_path / "a.db", runs.SCHEMA)
    rows = "INSERT INTO runs (id, started, finished, status, trigger, listings) VALUES (?, ?, ?, ?, 's', 0)"
    db.run(rows, 1, "2026-01-01 07:00:00", "2026-01-01 07:00:10", "success")
    assert "run_last_failure" not in metrics.shared("okimono", "1", db=db)
    db.run(rows, 2, "2026-01-01 08:00:00", "2026-01-01 08:00:10", "failed")
    db.run(rows, 3, "2026-01-01 09:00:00", "2026-01-01 09:00:00", "interrupted")
    db.run(rows, 4, "2026-01-01 10:00:00", "2026-01-01 10:00:10", "success")
    said = metrics.shared("okimono", "1", db=db)
    assert 'fieldkit_run_last_failure_timestamp_seconds{status="failed"} 1767254410' in said
    assert 'fieldkit_run_last_failure_timestamp_seconds{status="interrupted"} 1767258000' in said
    assert 'fieldkit_run_last_status{status="success"} 1' in said


def test_a_second_ledger_has_the_same_series_under_its_own_label(tmp_path):
    edition = runs.Ledger("edition_")
    db = DB(tmp_path / "a.db", runs.SCHEMA + edition.schema)
    row = "INSERT INTO {} (id, started, finished, status, trigger, listings) VALUES (1, ?, ?, ?, 's', 2)"
    db.run(row.format("runs"), "2026-01-01 07:00:00", "2026-01-01 07:00:10", "success")
    db.run(row.format(edition.runs), "2026-01-01 08:00:00", "2026-01-01 08:00:10", "failed")
    with runs.only(db, "edition"):
        said = metrics.shared("briefing", "1", db=db, ledgers={"edition": (edition, "edition")})
    assert 'fieldkit_run_last_status{status="success"} 1' in said
    assert 'fieldkit_run_last_status{status="failed",ledger="edition"} 1' in said
    assert (
        "fieldkit_run_in_progress 0" in said
        and 'fieldkit_run_in_progress{ledger="edition"} 1' in said
    )
    assert (
        'fieldkit_run_last_failure_timestamp_seconds{status="failed",ledger="edition"} 1767254410'
        in said
    )
    assert said.count("# TYPE fieldkit_run_last_status ") == 1
    gone = metrics.shared("briefing", "1", db=db, ledgers={"draft": runs.Ledger("draft_")})
    assert 'fieldkit_run_last_status{status="success"} 1' in gone and "draft" not in gone
    only = DB(tmp_path / "b.db", edition.schema)  # no main ledger at all
    only.run(row.format(edition.runs), "2026-01-01 08:00:00", "2026-01-01 08:00:10", "failed")
    said = metrics.shared("briefing", "1", db=only, ledgers={"edition": edition})
    assert 'fieldkit_run_last_status{status="failed",ledger="edition"} 1' in said
