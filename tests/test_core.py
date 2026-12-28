"""scheduler, notify, db, runs, seen, config and metrics."""

# The link helper is tested directly.
# pylint: disable=protected-access

import datetime as dt
import errno
import fcntl
import subprocess
import sys
import threading
import time
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import config, metrics, notify, runs, scheduler, seen
from fieldkit.db import DB, add_column

SCHEMA = runs.SCHEMA + seen.SCHEMA + "CREATE TABLE IF NOT EXISTS things (id INTEGER PRIMARY KEY);"


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "app.db", SCHEMA)


# --- scheduler ---
def test_next_time_follows_the_cron_expression():
    now = dt.datetime(2026, 11, 26, 7, 59, tzinfo=ZoneInfo("Europe/London"))
    assert scheduler.next_time("0 8 * * *", "Europe/London", now).hour == 8


def test_next_time_across_the_autumn_clock_change_is_30_minutes_away():
    # 01:45 BST on the night the clocks go back; the next half hour is 01:00 GMT, which reads
    # earlier on the wall clock. Waiting on timestamps gets the real 15 minutes.
    tz = ZoneInfo("Europe/London")
    now = dt.datetime(2026, 10, 25, 1, 45, tzinfo=tz, fold=0)
    at = scheduler.next_time("*/30 * * * *", "Europe/London", now)
    assert at.timestamp() - now.timestamp() == 15 * 60


def test_next_time_reads_a_reference_time_in_the_schedules_own_zone():
    now = dt.datetime(2026, 7, 1, 7, 30, tzinfo=dt.timezone.utc)  # 08:30 in London
    at = scheduler.next_time("0 8 * * *", "Europe/London", now)
    assert (at.day, at.hour, at.utcoffset()) == (2, 8, dt.timedelta(hours=1))


def test_start_refuses_a_schedule_that_can_never_run():
    for expr, tz in (
        ("not cron", "Europe/London"),
        ("0 8 * * *", "Mars/Olympus"),
        ("0 0 31 2 *", "Europe/London"),
    ):
        with pytest.raises(ValueError):
            scheduler.start(expr, tz, lambda: None)


# --- notify ---
def test_an_alert_is_composed_in_the_shared_shape():
    title, body, button = notify.compose(
        "New deal", "Charizard, PSA 9", ["£140", "", " ends 21:00 "], "deal"
    )
    assert (title, body, button) == ("New deal: Charizard, PSA 9", "£140 · ends 21:00", "Open deal")


def test_pushover_receives_the_link_and_label_unchanged():
    import apprise

    link = "https://shop.test/p%2Fa?q=A%26B&x=1"
    a = apprise.Apprise()
    assert a.add(
        notify._for_pushover(
            "pover://" + "u" * 30 + "@" + "t" * 30, link, "Open listing", notify.QUIET
        )
    )
    assert (a[0].supplemental_url, a[0].supplemental_url_title, a[0].priority) == (
        link,
        "Open listing",
        -1,
    )


def test_priority_reaches_pushover_only_when_it_is_not_normal():
    assert notify._for_pushover("pover://u@t", "", "Open", notify.NORMAL) == "pover://u@t"
    assert (
        notify._for_pushover("pover://u@t", "", "Open", notify.QUIET) == "pover://u@t?priority=-1"
    )
    assert notify._for_pushover("pover://u@t?sound=none", "", "Open", notify.HIGH).endswith(
        "&priority=1"
    )


def test_notify_is_off_without_channels():
    assert notify.send("", "t", "b") == "off"


def test_notify_reports_a_rejected_channel_without_echoing_it():
    res = notify.send("nonsense://secret-token", "t", "b")
    assert res.startswith("failed") and "secret-token" not in res


def test_a_rejected_channel_does_not_log_its_credentials(caplog):
    with caplog.at_level("DEBUG"):
        assert notify.send("pover://%20bad-user-key@%20bad-app-token", "t", "b").startswith(
            "failed"
        )
    assert "bad-app-token" not in caplog.text and "bad-user-key" not in caplog.text


def test_pushover_gets_the_link_as_a_button():
    url = notify._for_pushover("pover://u@t", "https://x.test/a?b=1", "Open", notify.NORMAL)
    assert url.startswith("pover://u@t?") and "url_title=Open" in url
    assert notify._for_pushover("mailto://x", "https://x.test", "Open", notify.HIGH) == "mailto://x"


# --- db ---
def test_kv_round_trip_and_default(db):
    assert db.get("missing", 7) == 7
    db.put("k", {"a": [1, 2]})
    db.put("k", {"a": [3]})
    assert db.get("k", None) == {"a": [3]}


def test_tx_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with db.tx() as c:
            c.execute("INSERT INTO things (id) VALUES (1)")
            raise RuntimeError("boom")
    assert db.one("SELECT COUNT(*) n FROM things")["n"] == 0


def test_migrate_adds_a_column_once(tmp_path):
    def migrate(c):
        add_column(c, "things", "colour", "TEXT NOT NULL DEFAULT ''")

    path = tmp_path / "m.db"
    DB(path, SCHEMA, migrate)
    again = DB(path, SCHEMA, migrate)
    again.run("INSERT INTO things (id, colour) VALUES (1, 'red')")
    with again.tx() as c:
        assert add_column(c, "things", "colour", "TEXT") is False
        with pytest.raises(ValueError):
            add_column(c, "things", "x; DROP TABLE things", "TEXT")


# --- runs ---
def test_a_run_with_one_failed_source_is_partial_and_counts_what_was_read(db):
    run_id = runs.start(db, "cli")
    runs.source(db, run_id, "Shop A", count=12, seconds=1.234)
    runs.source(db, run_id, "Shop B", error="RuntimeError: 0 items")
    assert runs.finish(db, run_id) == "partial"
    row = db.one("SELECT * FROM runs WHERE id = ?", run_id)
    assert row["listings"] == 12 and row["trigger"] == "cli" and row["finished"]
    assert runs.coverage(db, run_id) == [
        "Shop A: ok, 12 listings",
        "Shop B: FAILED (RuntimeError: 0 items)",
    ]
    assert runs.last_success(db) > 0


def test_a_run_that_read_nothing_is_not_a_success(db):
    failed = runs.start(db)
    runs.source(db, failed, "Shop A", error="blocked")
    assert runs.finish(db, failed) == "failed"
    empty = runs.start(db)
    assert runs.finish(db, empty) == "failed"
    assert runs.last_success(db) == 0.0


def test_last_success_takes_the_apps_own_definition(db):
    run_id = runs.start(db)
    runs.source(db, run_id, "Shop A", count=3)
    runs.finish(db, run_id, alerts="failed: SMTPException")
    assert runs.last_success(db) > 0
    assert runs.last_success(db, runs.DELIVERED + " AND alerts NOT LIKE 'failed%'") == 0.0
    runs.start(db)  # still running: an OR in the app's condition must not reach it
    assert runs.last_success(db, "alerts = 'sent' OR listings = 0") == 0.0


def test_a_run_cut_off_by_a_restart_is_marked(db):
    run_id = runs.start(db)
    runs.mark_interrupted(db)
    assert db.one("SELECT status FROM runs WHERE id = ?", run_id)["status"] == "interrupted"
    assert runs.last_success(db) == 0.0


# --- seen ---
def test_the_first_read_of_a_source_is_a_baseline(db):
    assert not seen.fresh(db, "shop", ["1", "2"])
    seen.commit(db, "shop", ["1", "2"])
    assert seen.fresh(db, "shop", ["3", "1", "3", "4"]) == ["3", "4"]
    # a second source has its own baseline
    assert not seen.fresh(db, "other", ["3"])


def test_uncommitted_listings_stay_new(db):
    seen.commit(db, "shop", ["1"])
    assert seen.fresh(db, "shop", ["1", "2"]) == ["2"]  # the send failed: no commit
    assert seen.fresh(db, "shop", ["1", "2"]) == ["2"]
    seen.commit(db, "shop", ["1", "2"])
    assert not seen.fresh(db, "shop", ["1", "2"])


class _Counted(DB):
    """Counts the rows ``all`` hands back and the most values one statement was given."""

    rows = most = 0

    def all(self, sql, *args):
        got = super().all(sql, *args)
        self.rows += len(got)
        self.most = max(self.most, len(args))
        return got


def test_fresh_reads_only_the_keys_it_was_given(tmp_path):
    db = _Counted(tmp_path / "app.db", SCHEMA)
    seen.commit(db, "shop", (f"old{i}" for i in range(20_000)))
    assert seen.fresh(db, "shop", ["b", "old7", "a", "old19999", "b"]) == ["b", "a"]
    assert db.rows == 2  # the two it had seen, not the 20,000 stored
    assert not seen.fresh(db, "shop", []) and db.rows == 2


def test_fresh_takes_a_generator_with_repeats_in_later_groups(tmp_path):
    db = _Counted(tmp_path / "app.db", SCHEMA)
    seen.commit(db, "shop", ["old"])
    size = seen._GROUP
    new = [f"new{i}" for i in range(2 * size, 0, -1)]  # not in the order they sort in
    # "old" and new[0] come again after the first group has been read, new[size] in its own group
    keys = (k for part in (["old"], new, ["old", new[0], new[size], "last"]) for k in part)
    assert seen.fresh(db, "shop", keys) == [*new, "last"]
    assert not list(keys)
    assert db.rows == 1 and db.most <= size + 1


# --- config ---
def test_common_reads_the_prefixed_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OKIMONO_DATA", str(tmp_path / "d"))
    monkeypatch.setenv("OKIMONO_PUBLIC_URL", "https://okimono.example.test/")
    monkeypatch.setenv("OKIMONO_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("OKIMONO_MAIL_FROM", "noreply@example.test")
    monkeypatch.setenv("OKIMONO_SMTP_PORT", " ")
    s = config.Common.load("okimono")
    assert s.db_path == tmp_path / "d" / "okimono.db" and s.data_dir.is_dir()
    assert s.link("/x") == "https://okimono.example.test/x"
    assert s.smtp_port == 25 and s.llm_model == "claude" and s.timezone == "Europe/London"
    assert s.mail_on is False  # no recipient yet
    assert s.sign_out_url == ""  # no link unless the deployment names where signing out is
    monkeypatch.setenv("OKIMONO_SIGN_OUT_URL", "/oauth2/logout")
    assert config.Common.load("okimono").sign_out_url == "/oauth2/logout"
    monkeypatch.setenv("OKIMONO_MAIL_TO", "me@example.test")
    assert config.Common.load("OKIMONO").mail_on is True


def test_env_bool(monkeypatch):
    monkeypatch.setenv("X_FLAG", "0")
    assert config.env_bool("X_FLAG", True) is False
    monkeypatch.delenv("X_FLAG")
    assert config.env_bool("X_FLAG", True) is True


# --- metrics ---
def test_render_names_the_gauges_after_the_app():
    text = metrics.render("my-app", 1764172800.4, {"listings": 12})
    assert "my_app_last_success_timestamp_seconds 1764172800\n" in text
    assert "# TYPE my_app_listings gauge\nmy_app_listings 12\n" in text
    with pytest.raises(ValueError):
        metrics.render("", 0)


def test_mount_serves_health_and_metrics():
    app = FastAPI()
    metrics.mount(app, "okimono", "1.2.3", lambda: 0.0, lambda: {"sources": 3})
    client = TestClient(app)
    assert client.get("/health").json() == {"ok": True, "version": "1.2.3"}
    body = client.get("/metrics").text
    assert "okimono_last_success_timestamp_seconds 0\n" in body and "okimono_sources 3\n" in body


def test_an_app_with_no_scheduled_work_renders_no_last_success_gauge():
    text = metrics.render("exam", None, {"questions_loaded": 30})
    assert text == "# TYPE exam_questions_loaded gauge\nexam_questions_loaded 30\n"
    app = FastAPI()
    metrics.mount(app, "exam", "1", None, lambda: {"sessions": 1})
    body = TestClient(app).get("/metrics").text
    assert "last_success" not in body and "exam_sessions 1\n" in body


# --- run words ---
@pytest.mark.parametrize(
    "status, words",
    [
        ("running", ("Running", "plain")),
        ("success", ("Succeeded", "ok")),
        ("partial", ("Partial", "warn")),
        ("failed", ("Failed", "bad")),
        ("interrupted", ("Interrupted", "bad")),
        ("skipped", ("Skipped", "plain")),  # an app's own status is its own word
    ],
)
def test_every_run_state_has_one_word_and_tone(status, words):
    assert runs.state(status) == words


def test_coverage_and_summary_use_the_apps_noun(db):
    run_id = runs.start(db)
    runs.source(db, run_id, "github", count=1)
    runs.source(db, run_id, "forgejo", count=2, partial=True)
    runs.source(db, run_id, "gitea", error="HTTP 503")
    runs.finish(db, run_id)
    prs = ("pull request", "pull requests")
    assert runs.coverage(db, run_id, prs) == [
        "forgejo: ok, 2 pull requests, cut short",
        "gitea: FAILED (HTTP 503)",
        "github: ok, 1 pull request",
    ]
    row = db.one("SELECT * FROM runs WHERE id = ?", run_id)
    sources = db.all("SELECT * FROM run_sources WHERE run_id = ?", run_id)
    assert (
        runs.summary(row, sources, prs)
        == "3 pull requests read, 1 of 3 sources failed, 1 cut short."
    )
    assert runs.summary({"status": "success", "listings": 1}, []) == "1 listing read."
    assert runs.summary({"status": "running", "listings": 0}, []) is None
    assert (
        runs.summary({"status": "interrupted", "listings": 0}, []) == "Stopped before it finished."
    )


# --- found by the audit of v0.4.0 ---
def test_a_scheduled_time_that_went_by_is_missed():
    zone = ZoneInfo("Europe/London")
    now = dt.datetime(2026, 11, 30, 8, 0, tzinfo=zone)
    seven = dt.datetime(2026, 11, 30, 7, 0, tzinfo=zone).timestamp()
    assert scheduler.missed("0 7 * * *", "Europe/London", 0.0, now)  # a fresh volume
    assert scheduler.missed("0 7 * * *", "Europe/London", seven - 3600, now)  # ran at 06:00 only
    assert not scheduler.missed("0 7 * * *", "Europe/London", seven, now)  # ran on time
    assert not scheduler.missed("0 0 1 1 * 0 2027", "Europe/London", 0.0, now)  # not due yet


def test_a_run_in_progress_accounts_for_one_scheduled_time_and_not_two():
    expr, tz = "0 6 * * *", "Europe/London"
    now = dt.datetime(2026, 1, 3, 6, 0, 6, tzinfo=dt.timezone.utc)
    one = runs.parse("2026-01-02 06:00:04").timestamp()  # only today's went by
    two = runs.parse("2026-01-01 06:00:04").timestamp()
    done = runs.parse("2026-01-03 06:00:04").timestamp()
    assert scheduler.overdue(expr, tz, one, now=now)
    assert not scheduler.overdue(expr, tz, one, running=True, now=now)
    assert scheduler.overdue(expr, tz, two, now=now)
    assert scheduler.overdue(expr, tz, two, running=True, now=now)
    for running in (False, True):  # a run by hand between two scheduled times
        assert not scheduler.overdue(expr, tz, done, running=running, now=now)


def test_a_read_is_overdue_only_once_the_grace_has_passed():
    expr, tz = "*/5 * * * *", "UTC"
    last = runs.parse("2026-01-02 11:55:02").timestamp()
    noon = runs.parse("2026-01-02 12:00:00")

    def late(seconds, **kw):
        return scheduler.overdue(expr, tz, last, now=noon + dt.timedelta(seconds=seconds), **kw)

    assert not late(-1) and late(1)
    assert not late(4, grace=5) and late(6, grace=5)
    # With a run going the grace is for the second scheduled time.
    assert not late(304, grace=5, running=True) and late(306, grace=5, running=True)


def test_overdue_across_both_clock_changes():
    zone = ZoneInfo("Europe/London")
    # 07:00 in London is 07:00 UTC before the clocks go forward and 06:00 UTC after; the
    # other way round in the autumn.
    for before, due in (
        ("2026-03-28 07:00:04", "2026-03-29 06:00:00"),
        ("2026-10-24 06:00:04", "2026-10-25 07:00:00"),
    ):
        last, at = runs.parse(before).timestamp(), runs.parse(due)
        early, late = at - dt.timedelta(seconds=1), at + dt.timedelta(seconds=1)
        assert not scheduler.overdue("0 7 * * *", "Europe/London", last, now=early)
        assert scheduler.overdue("0 7 * * *", "Europe/London", last, now=late)
        assert not scheduler.overdue("0 7 * * *", "Europe/London", last, running=True, now=late)
        day = late + dt.timedelta(days=1)
        assert scheduler.overdue("0 7 * * *", "Europe/London", last, running=True, now=day)
    # The grace is real seconds: 01:00:02 GMT less 5 s is 01:59:57 BST, not 00:59:57.
    last = runs.parse("2026-10-25 00:30:03").timestamp()
    for seconds, late_now in ((2, False), (6, True)):
        now = (runs.parse("2026-10-25 01:00:00") + dt.timedelta(seconds=seconds)).astimezone(zone)
        assert (
            scheduler.overdue("*/30 * * * *", "Europe/London", last, grace=5, now=now) is late_now
        )


def test_overdue_with_no_success_yet_or_no_scheduled_time():
    now = dt.datetime(2026, 11, 30, 8, 0, tzinfo=dt.timezone.utc)
    assert scheduler.overdue("0 7 * * *", "UTC", 0.0, now=now)
    assert scheduler.overdue("0 7 * * *", "UTC", 0.0, running=True, now=now)
    assert scheduler.overdue("0 7 * * *", "UTC", 0.0)  # now is the clock's
    once = "0 0 1 1 * 0 2027"  # a year: one time only
    assert not scheduler.overdue(once, "UTC", 0.0, now=now)  # still to come
    after = dt.datetime(2027, 1, 2, tzinfo=dt.timezone.utc)
    last = after.timestamp()
    assert not scheduler.overdue(once, "UTC", last, running=True, now=after)  # no more to come


@pytest.mark.parametrize("running", [True, False])
def test_overdue_answers_a_bad_schedule_or_zone_as_missed_does(running):
    assert scheduler.missed("not cron", "UTC", 0.0) is False
    assert scheduler.overdue("not cron", "UTC", 0.0, running=running) is False
    with pytest.raises(ValueError):
        scheduler.missed("0 7 * * *", "../x", 0.0)
    with pytest.raises(ValueError):
        scheduler.overdue("0 7 * * *", "../x", 0.0, running=running)


def test_only_one_sweep_holds_the_lock_and_a_dead_run_is_marked(db):
    dead = runs.start(db)
    with runs.only(db) as mine:
        assert mine
        assert db.one("SELECT status FROM runs WHERE id = ?", dead)["status"] == "interrupted"
        live = runs.start(db)
        with runs.only(db) as second:  # another thread, or a command run by hand
            assert second is False
        assert db.one("SELECT status FROM runs WHERE id = ?", live)["status"] == "running"
    with runs.only(db) as again:
        assert again
    assert runs.last_started(db) == 0.0  # nothing finished: both were cut off
    done = runs.start(db)
    runs.source(db, done, "Shop", count=1)
    runs.finish(db, done)
    assert runs.last_started(db) > 0


def test_printing_the_settings_does_not_print_the_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("X_DATA", str(tmp_path))
    monkeypatch.setenv("X_LLM_KEY", "sk-secret")
    monkeypatch.setenv("APPRISE_URLS", "pover://user@token")
    s = config.Common.load("X")
    assert s.llm_key == "sk-secret" and "sk-secret" not in repr(s) and "pover" not in repr(s)


# --- scheduler.stop (issue 18) ---
def test_a_started_scheduler_is_a_thread_that_can_be_stopped(monkeypatch):
    fired = []
    # Every wake-up is due at once, so only stop() can end the loop.
    monkeypatch.setattr(scheduler, "next_time", lambda *_a, **_k: dt.datetime.now(dt.timezone.utc))
    handle = scheduler.start("* * * * *", "Europe/London", lambda: fired.append(1))
    assert isinstance(handle, threading.Thread) and handle.daemon
    handle.stop(timeout=2)
    assert not handle.is_alive() and handle.stopped
    count = len(fired)
    time.sleep(0.1)
    assert len(fired) == count  # no job fires after stop


def test_stop_ends_a_loop_that_is_waiting_for_its_next_time_within_a_second():
    handle = scheduler.start("0 0 1 1 *", "Europe/London", lambda: None)
    assert handle.is_alive()  # asleep for months, in one long wait
    began = time.monotonic()
    handle.stop(timeout=5)
    assert not handle.is_alive() and time.monotonic() - began < 1


def test_stop_does_not_cut_a_running_job_short(monkeypatch):
    monkeypatch.setattr(scheduler, "next_time", lambda *_a, **_k: dt.datetime.now(dt.timezone.utc))
    started, release, done = threading.Event(), threading.Event(), []

    def job():
        started.set()
        release.wait(5)
        done.append(1)

    handle = scheduler.start("* * * * *", "Europe/London", job)
    assert started.wait(2)
    handle.stop()
    release.set()
    handle.join(2)
    assert done == [1] and not handle.is_alive()  # the job finished, and was not run again


# --- labelled series and a named last-success gauge ---
def test_a_family_renders_labelled_series_with_escaped_values():
    fam = metrics.Family(
        [({"source": 'a"b\\c\nd'}, 1764172800), ({"source": "plain"}, 0)], help="Per board."
    )
    text = metrics.render("lurcher", 5, {"source_last_ok_timestamp_seconds": fam})
    assert "# HELP lurcher_source_last_ok_timestamp_seconds Per board.\n" in text
    assert 'lurcher_source_last_ok_timestamp_seconds{source="a\\"b\\\\c\\nd"} 1764172800\n' in text
    assert 'lurcher_source_last_ok_timestamp_seconds{source="plain"} 0\n' in text
    assert "lurcher_last_success_timestamp_seconds 5\n" in text  # the default name still there


def test_the_last_success_gauge_can_be_named_and_labelled():
    # Curator: curator_last_document_timestamp_seconds{library="film"}, then a counter and gauges
    last = metrics.Family([({"library": "film"}, 7), ({"library": "tv"}, 0)])
    text = metrics.render(
        "curator",
        last,
        {
            "documents_total": metrics.Family([({"library": "film"}, 3)], kind="counter"),
            "publish_rejected": 2,
        },
        what="When the newest accepted review document for a library arrived.",
        last_success_name="last_document_timestamp_seconds",
    )
    assert text == (
        "# HELP curator_last_document_timestamp_seconds When the newest accepted review "
        "document for a library arrived.\n"
        "# TYPE curator_last_document_timestamp_seconds gauge\n"
        'curator_last_document_timestamp_seconds{library="film"} 7\n'
        'curator_last_document_timestamp_seconds{library="tv"} 0\n'
        "# TYPE curator_documents_total counter\n"
        'curator_documents_total{library="film"} 3\n'
        "# TYPE curator_publish_rejected gauge\n"
        "curator_publish_rejected 2\n"
    )
    assert "curator_last_success" not in text


def test_a_bad_label_or_type_is_refused():
    for bad in (
        metrics.Family([({"bad-name": "x"}, 1)]),
        metrics.Family([({}, 1)], kind="summary"),
    ):
        with pytest.raises(ValueError):
            metrics.render("a", 0, {"g": bad})


def test_a_plain_gauge_keeps_whole_values_and_a_large_one_is_not_rounded_to_six_digits():
    text = metrics.render("a", 0, {"gigabytes": 1234567, "ratio": 0.5})
    assert "a_gigabytes 1234567\n" in text and "a_ratio 0.5\n" in text


def test_mount_serves_a_named_labelled_last_success_gauge():
    app = FastAPI()
    metrics.mount(
        app,
        "curator",
        "1",
        lambda: metrics.Family([({"library": "film"}, 9)]),
        lambda: {"going_titles": metrics.Family([({"library": "film"}, 4)])},
        last_success_name="last_document_timestamp_seconds",
    )
    body = TestClient(app).get("/metrics").text
    assert 'curator_last_document_timestamp_seconds{library="film"} 9\n' in body
    assert 'curator_going_titles{library="film"} 4\n' in body


# --- runs: named locks, waiting and the probe ---
def _hold(path, how, seconds):
    """Hold a flock on ``path`` the way another process would, for ``seconds``."""
    got = threading.Event()

    def run():
        with open(path, "a", encoding="ascii") as f:
            fcntl.flock(f, how)
            got.set()
            time.sleep(seconds)

    t = threading.Thread(target=run)
    t.start()
    assert got.wait(2)
    return t


def test_the_default_lock_file_is_the_one_every_release_used(db):
    with runs.only(db):
        # An app still running the old code holds `<db>.lock` itself: a new one must see it.
        with open(f"{db.path}.lock", "a", encoding="ascii") as f:
            with pytest.raises(OSError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert runs.busy(db)
    assert not runs.busy(db)
    old = _hold(f"{db.path}.lock", fcntl.LOCK_EX, 0.3)
    with runs.only(db) as mine:
        assert mine is False
    old.join()


def test_a_named_lock_is_independent_and_marks_nothing_interrupted(db):
    live = runs.start(db)
    with runs.only(db, "digest") as digest:
        assert digest
        # not the sweep lock: nothing was marked, and a sweep can still be taken
        assert db.one("SELECT status FROM runs WHERE id = ?", live)["status"] == "running"
        assert runs.busy(db, "digest") and not runs.busy(db)
        with runs.only(db, "digest") as again:
            assert again is False
        with runs.only(db) as sweep:
            assert sweep
    assert db.one("SELECT status FROM runs WHERE id = ?", live)["status"] == "interrupted"
    assert (db.path.parent / "app.db.digest.lock").exists()
    for bad in ("", "../x", "a b"):
        with pytest.raises(ValueError):
            runs.busy(db, bad)


def test_only_waits_for_a_sweep_up_to_its_timeout(db):
    holder = _hold(f"{db.path}.lock", fcntl.LOCK_EX, 1.5)
    began = time.monotonic()
    with runs.only(db, wait=0.1) as too_soon:
        assert too_soon is False
    assert time.monotonic() - began < 1.2  # gave up at its own limit, not the holder's
    with runs.only(db, wait=3) as after:
        assert after
    assert time.monotonic() - began >= 1.4  # it did wait for the holder
    holder.join()


def test_the_probe_does_not_keep_the_lock_and_does_not_turn_a_starting_sweep_away(db):
    assert runs.busy(db) is False
    with runs.only(db) as mine:  # a probe leaves nothing behind
        assert mine
    probe = _hold(f"{db.path}.lock", fcntl.LOCK_SH, 0.02)  # another process's busy() in flight
    with runs.only(db) as starting:
        assert starting
    probe.join()
    reader = _hold(f"{db.path}.lock", fcntl.LOCK_SH, 0.3)
    assert runs.busy(db) is False  # two probes at once are not a sweep
    reader.join()


# --- runs: whether the newest run is still going ---
def _done(db, listings=3, ledger=runs):
    run_id = ledger.start(db)
    ledger.source(db, run_id, "a", count=listings)
    ledger.finish(db, run_id)
    return run_id


def test_latest_of_an_empty_ledger_and_of_finished_runs(db):
    assert runs.latest(db) == (False, None)
    with runs.only(db):
        assert runs.latest(db) == (False, None)  # the lock is taken before the row is written
    good = _done(db)
    going, run = runs.latest(db)
    assert not going and (run["id"], run["delivered"], run["listings"]) == (good, 1, 3)
    _done(db, 0)  # read nothing: a success by its status, not a delivery
    assert runs.latest(db)[1]["delivered"] == 0
    assert runs.latest(db, "status = 'success'")[1]["delivered"] == 1  # the app's own condition


def test_latest_is_the_run_before_one_that_is_going(db):
    with runs.only(db):
        runs.start(db)
        assert runs.latest(db) == (True, None)
    with runs.only(db):
        good = _done(db)
        runs.start(db)
        going, run = runs.latest(db)
        assert going and (run["id"], run["delivered"]) == (good, 1)


def test_latest_does_not_call_a_dead_run_going_or_a_success(db):
    _done(db)
    dead = runs.start(db)  # its process died: no lock is held
    for where in (runs.DELIVERED, "1"):
        going, run = runs.latest(db, where)
        assert not going and (run["id"], run["status"], run["delivered"]) == (dead, "running", 0)
    runs.mark_interrupted(db)
    going, run = runs.latest(db, "1")
    assert not going and (run["status"], run["delivered"]) == ("interrupted", 0)


def test_latest_with_the_lock_held_by_a_run_that_has_finished(db):
    with runs.only(db):
        done = _done(db)
        going, run = runs.latest(db)
        assert not going and (run["id"], run["delivered"]) == (done, 1)


@pytest.mark.parametrize("held", [True, False])
def test_latest_reads_the_row_again_after_asking_the_lock(db, monkeypatch, held):
    run_id = runs.start(db)

    def finishes(_db, _name):
        runs.source(db, run_id, "a", count=3)
        runs.finish(db, run_id)
        return held

    monkeypatch.setattr(runs, "busy", finishes)
    going, run = runs.latest(db)
    assert not going and (run["id"], run["status"], run["delivered"]) == (run_id, "success", 1)


def test_latest_when_the_next_run_starts_between_the_lock_and_the_second_read(db, monkeypatch):
    first, second = runs.only(db), runs.only(db)
    assert first.__enter__()  # pylint: disable=unnecessary-dunder-call
    run_id = runs.start(db)
    real = runs.busy

    def next_one_starts(db_, name):
        runs.source(db, run_id, "a", count=3)
        runs.finish(db, run_id)
        first.__exit__(None, None, None)
        free = real(db_, name)
        assert second.__enter__()  # pylint: disable=unnecessary-dunder-call
        runs.start(db)
        return free

    monkeypatch.setattr(runs, "busy", next_one_starts)
    try:
        going, run = runs.latest(db)
    finally:
        second.__exit__(None, None, None)
    assert going and (run["id"], run["status"], run["delivered"]) == (run_id, "success", 1)


def test_latest_with_the_lock_held_by_another_process(db):
    good = _done(db)
    runs.start(db)
    code = (
        "import fcntl, sys\n"
        "f = open(sys.argv[1], 'a')\n"
        "fcntl.flock(f, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "sys.stdin.read()\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code, f"{db.path}.lock"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as other:
        assert other.stdout.readline() == "held\n"
        going, run = runs.latest(db)
        assert going and run["id"] == good
        other.communicate()  # closes its input, which ends it
    assert runs.latest(db)[0] is False


def test_latest_of_a_dead_run_under_a_named_lock(db):
    good = _done(db)
    dead = runs.start(db)
    assert runs.latest(db, name="draft")[1]["id"] == dead
    with runs.only(db, "draft"):
        # Nothing marked it, so it reads as going until this process calls start.
        assert runs.latest(db, name="draft")[1]["id"] == good
        runs.start(db)
        going, run = runs.latest(db, name="draft")
        assert going and (run["id"], run["status"], run["delivered"]) == (dead, "running", 0)


def test_latest_reads_a_ledgers_own_tables_and_its_own_lock(tmp_path):
    draft = runs.Ledger("draft_")
    db = DB(tmp_path / "two.db", runs.SCHEMA + draft.schema)
    _done(db)
    good = _done(db, ledger=draft)
    draft.start(db)
    with runs.only(db, "draft"):
        assert not draft.latest(db)[0]  # the sweep lock is free
        going, run = draft.latest(db, name="draft")
        assert going and run["id"] == good
    assert not draft.latest(db, name="draft")[0]


# --- config: a named recipient variable, env_float ---
def test_an_app_can_name_its_own_mail_recipient_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("SAKUGA_DATA", str(tmp_path))
    monkeypatch.setenv("SAKUGA_DIGEST_TO", "digest@example.test")
    assert config.Common.load("SAKUGA").mail_to == ""  # the default name is not set
    s = config.Common.load("SAKUGA", mail_to="SAKUGA_DIGEST_TO")
    assert s.mail_to == "digest@example.test"
    monkeypatch.setenv("SAKUGA_MAIL_TO", "other@example.test")
    assert config.Common.load("SAKUGA").mail_to == "other@example.test"  # unchanged default
    assert config.Common.load("SAKUGA", mail_to="SAKUGA_DIGEST_TO").mail_to == "digest@example.test"


def test_env_float(monkeypatch):
    assert config.env_float("X_RATIO", 0.5) == 0.5
    monkeypatch.setenv("X_RATIO", " 1.25 ")
    assert config.env_float("X_RATIO", 0.5) == 1.25
    monkeypatch.setenv("X_RATIO", " ")
    assert config.env_float("X_RATIO", 0.5) == 0.5
    monkeypatch.setenv("X_RATIO", "high")
    with pytest.raises(ValueError):
        config.env_float("X_RATIO", 0.5)


# --- runs.Ledger: a ledger beside an app's own `runs` table ---
OWN_RUNS = "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, library TEXT, going_n INTEGER);"


def test_the_plain_ledger_is_the_module_and_keeps_its_table_names():
    assert runs.SCHEMA == runs.Ledger().schema
    assert "CREATE TABLE IF NOT EXISTS runs (" in runs.SCHEMA
    assert "CREATE TABLE IF NOT EXISTS run_sources (" in runs.SCHEMA
    assert "fk_" not in runs.SCHEMA


def test_a_prefixed_ledger_lives_beside_an_apps_own_runs_table(tmp_path):
    ledger = runs.Ledger(prefix="fk_")
    db = DB(tmp_path / "a.db", OWN_RUNS + ledger.schema)
    db.run("INSERT INTO runs (id, library, going_n) VALUES ('abc', 'film', 3)")
    with ledger.only(db) as mine:
        assert mine
        run_id = ledger.start(db, "cli")
        ledger.source(db, run_id, "film", count=40, seconds=1.5)
        ledger.source(db, run_id, "tv", error="TimeoutError")
        assert ledger.finish(db, run_id) == "partial"
    assert ledger.coverage(db, run_id) == ["film: ok, 40 listings", "tv: FAILED (TimeoutError)"]
    assert ledger.last_success(db) > 0 and ledger.last_started(db) > 0
    # the app's own table is as it was; the ledger's rows are only in the prefixed ones
    assert [dict(r) for r in db.all("SELECT * FROM runs")] == [
        {"id": "abc", "library": "film", "going_n": 3}
    ]
    assert db.one("SELECT count(*) AS n FROM fk_runs")["n"] == 1


def test_the_prefixed_ledger_marks_only_its_own_runs_interrupted_and_shares_the_lock(tmp_path):
    ledger = runs.Ledger("fk_")
    db = DB(tmp_path / "a.db", OWN_RUNS + ledger.schema)
    db.run("INSERT INTO runs (id, library, going_n) VALUES ('live', 'film', 1)")
    dead = ledger.start(db)
    with ledger.only(db) as mine:
        assert mine
        with runs.only(db) as other:  # the same sweep lock, whichever ledger asks
            assert other is False
    assert db.one("SELECT status FROM fk_runs WHERE id = ?", dead)["status"] == "interrupted"
    assert db.one("SELECT id FROM runs")["id"] == "live"


def test_a_table_prefix_that_is_not_a_name_is_refused():
    for bad in ("fk-", "1x", "a b", "x;DROP TABLE runs;--"):
        with pytest.raises(ValueError):
            runs.Ledger(bad)


# --- review fixes: stop while next_time is running; non-finite metric values ---
def test_stop_during_next_time_means_no_job_even_if_the_time_has_passed(monkeypatch):
    main, entered, release, ran = (
        threading.current_thread(),
        threading.Event(),
        threading.Event(),
        [],
    )

    def slow_next_time(*_a, **_k):
        if threading.current_thread() is not main:  # the loop; start() validates on this thread
            entered.set()
            release.wait(5)
            return dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)  # already due
        return dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)

    monkeypatch.setattr(scheduler, "next_time", slow_next_time)
    handle = scheduler.start("* * * * *", "Europe/London", lambda: ran.append(1))
    assert entered.wait(2)
    handle.stop()
    release.set()
    handle.join(2)
    assert not handle.is_alive() and not ran


@pytest.mark.parametrize(
    "value,text", [(float("nan"), "NaN"), (float("inf"), "+Inf"), (float("-inf"), "-Inf")]
)
def test_non_finite_values_render_as_prometheus_spells_them(value, text):
    plain = metrics.render("a", value, {"g": value})
    assert f"a_last_success_timestamp_seconds {text}\n" in plain and f"a_g {text}\n" in plain
    fam = metrics.Family([({"k": "v"}, value)])
    labelled = metrics.render("a", fam, {"g": fam})
    assert f'a_last_success_timestamp_seconds{{k="v"}} {text}\n' in labelled
    assert f'a_g{{k="v"}} {text}\n' in labelled
    app = FastAPI()  # one bad value does not fail the response, nor the series beside it
    metrics.mount(app, "a", "1", lambda: value, lambda: {"ok": 3, "bad": value})
    r = TestClient(app).get("/metrics")
    assert r.status_code == 200 and "a_ok 3\n" in r.text and f"a_bad {text}\n" in r.text


def test_the_last_success_help_is_what_then_the_familys_then_the_default():
    fam = metrics.Family([({"library": "film"}, 1)], help="When a document arrived.")
    name = "last_document_timestamp_seconds"
    both = metrics.render("c", fam, what="Explicit.", last_success_name=name)
    assert "# HELP c_last_document_timestamp_seconds Explicit.\n" in both
    own = metrics.render("c", fam, last_success_name=name)
    assert "# HELP c_last_document_timestamp_seconds When a document arrived.\n" in own
    default = metrics.render("c", metrics.Family([({}, 1)]), last_success_name=name)
    assert "# HELP c_last_document_timestamp_seconds Finish time of the last sweep" in default


def test_lock_failures_reach_the_job_instead_of_looking_busy(tmp_path, monkeypatch, caplog):
    db = DB(tmp_path / "fault.db", runs.SCHEMA)
    failures = []

    def job(trigger):
        try:
            with runs.only(db) as mine:
                return mine
        except OSError as exc:
            failures.append((trigger, exc.errno))
            return "failed"

    def refuse(*_args):
        raise OSError(errno.EIO, "synthetic private detail")

    with monkeypatch.context() as fault:
        fault.setattr(fcntl, "flock", refuse)
        with pytest.raises(OSError, match="Cannot acquire"):
            runs.busy(db)
        assert job("scheduled") == "failed"
        assert runs.begin(db, job) == "failed"
        assert failures == [("scheduled", errno.EIO), ("manual", errno.EIO)]
        assert "synthetic private detail" not in caplog.text
    assert job("retry") is True
