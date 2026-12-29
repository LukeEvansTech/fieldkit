"""runs.scheduled: a scheduled run waits for the lock instead of being lost. Real locks, and the
real scheduler thread where the thread matters."""

import datetime as dt
import logging
import threading
import time
from types import SimpleNamespace

import pytest
from fieldkit import notify, runs, scheduler
from fieldkit.db import DB

COMMON = SimpleNamespace(timezone="Europe/London")
DAILY = "0 7 * * *"


@pytest.fixture(name="db")
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "EVERY", 0.02)
    return DB(tmp_path / "app.db", runs.SCHEMA)


@pytest.fixture(name="told")
def _told(monkeypatch):
    calls = []

    def failed(_db, _common, why, *args, **kwargs):
        if why:  # a good run calls it with no reason, to end a streak
            calls.append(((why, *args), kwargs))
        return "sent"

    monkeypatch.setattr(notify, "failed", failed)
    return calls


@pytest.fixture(name="due")
def _due(monkeypatch):
    """The scheduler's own next time is always now; the one ``scheduled`` asks for is far off."""

    def next_time(_expr, _tz, now=None):
        return now + dt.timedelta(hours=8) if now else dt.datetime.now(dt.timezone.utc)

    monkeypatch.setattr(scheduler, "next_time", next_time)


def sweeper(db):
    """An app's job, and the event set each time it was refused."""
    refused = threading.Event()

    def job(trigger):
        with runs.only(db) as mine:
            if not mine:
                refused.set()
                return False
            run_id = runs.start(db, trigger)
            runs.source(db, run_id, "Shop", count=1)
            runs.finish(db, run_id)
            return True

    return job, refused


def rows(db):
    return [(r["trigger"], r["status"]) for r in db.all("SELECT * FROM runs ORDER BY id")]


@pytest.mark.usefixtures("due")
def test_it_waits_on_the_schedulers_thread_and_runs_once_the_lock_is_free(db, told):
    job, refused = sweeper(db)
    fired, answers = [], []

    def scheduled():
        fired.append(threading.current_thread())
        answers.append(runs.scheduled(db, COMMON, DAILY, job))
        handle.stop()

    with runs.only(db):
        handle = scheduler.start(DAILY, "Europe/London", scheduled)
        assert refused.wait(5)
        refused.clear()
        assert refused.wait(5)  # tried again
        # Always due, yet no second one is queued; and nothing is recorded while it waits.
        assert fired == [handle] and not rows(db)
        assert runs.begin(db, job) is False  # a run started by hand is still refused at once
    handle.join(5)
    assert not handle.is_alive() and answers == [True] and fired == [handle]
    assert rows(db) == [("schedule", "success")] and not told


def test_giving_up_is_logged_and_told_once_and_leaves_no_row(db, told, monkeypatch, caplog):
    monkeypatch.setattr(runs, "LONGEST", 0.2)
    job, _ = sweeper(db)
    with runs.only(db):
        assert runs.scheduled(db, COMMON, DAILY, job, "fetch", path="/f", open="runs") is False
    why = "Another fetch was still running after 0 s"
    assert told == [((why,), {"noun": "fetch", "path": "/f", "open": "runs"})]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors == [f"scheduled fetch not started: {why}"]
    assert not rows(db)


@pytest.mark.usefixtures("due")
def test_stop_ends_the_wait_at_once_and_tells_nobody(db, told, monkeypatch):
    monkeypatch.setattr(runs, "EVERY", 60.0)  # so only stop() can end the pause
    job, refused = sweeper(db)
    with runs.only(db):
        handle = scheduler.start(
            DAILY, "Europe/London", lambda: runs.scheduled(db, COMMON, DAILY, job)
        )
        assert refused.wait(5)
        began = time.monotonic()
        handle.stop(timeout=5)
        assert not handle.is_alive() and time.monotonic() - began < 1
    assert not rows(db) and not told


@pytest.mark.usefixtures("due")
def test_a_stop_during_the_last_try_tells_nobody(db, told, monkeypatch):
    clock, tries = [0.0], []
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def job(trigger):
        tries.append(trigger)
        if len(tries) == 2:
            clock[0] = runs.LONGEST + 1  # past the limit by the time it answers
            threading.current_thread().stop()
        return False

    handle = scheduler.start(DAILY, "Europe/London", lambda: runs.scheduled(db, COMMON, DAILY, job))
    handle.join(5)
    assert not handle.is_alive() and len(tries) == 2 and not told


def test_a_thread_that_wakes_after_the_limit_starts_nothing(db, told, monkeypatch):
    clock, asked = [0.0], []

    def wakes_late(_event, _seconds):
        clock[0] += 7200
        return False

    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(threading.Event, "wait", wakes_late)
    assert runs.scheduled(db, COMMON, DAILY, lambda t: bool(asked.append(t))) is False
    assert asked == ["schedule"] and len(told) == 1


def test_the_last_time_of_a_schedule_is_waited_for_too(db, told, monkeypatch):
    monkeypatch.setattr(runs, "LONGEST", 5.0)
    answers = [False, False, True]
    past = "0 7 1 1 * 0 2026"  # with a year: no time is left
    with pytest.raises(scheduler.CroniterError):
        scheduler.next_time(past, "UTC", dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc))
    monkeypatch.setattr(scheduler, "next_time", _none_left)
    assert runs.scheduled(db, COMMON, past, lambda _t: answers.pop(0)) is True
    assert not answers and not told


def _none_left(*_args):
    raise scheduler.CroniterError("no time left")


@pytest.mark.parametrize(
    "expr, words",
    [
        ("0 2,8,14,20 * * *", "1 h"),
        ("0 * * * *", "15 min"),
        ("0,10 9 * * *", "2 min"),
    ],
)
def test_the_wait_is_an_hour_or_a_quarter_of_the_gap(db, told, monkeypatch, expr, words):
    clock = [0.0]

    class Now(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, 9, 0, tzinfo=dt.timezone.utc).astimezone(tz)

    def pause(_event, seconds):
        assert seconds <= 5
        clock[0] += seconds
        return False

    monkeypatch.setattr(runs, "EVERY", 5.0)
    monkeypatch.setattr(runs.dt, "datetime", Now)
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(threading.Event, "wait", pause)
    assert runs.scheduled(db, COMMON, expr, lambda _t: False) is False
    assert clock[0] == pytest.approx({"1 h": 3600, "15 min": 900, "2 min": 150}[words])
    assert told[0][0][0] == f"Another sweep was still running after {words}"


@pytest.mark.parametrize("answer", [True, "off", None, 0])
def test_any_answer_but_false_is_the_jobs_own_and_is_not_repeated(db, told, answer):
    asked = []
    assert runs.scheduled(db, COMMON, DAILY, lambda t: asked.append(t) or answer) is answer
    assert asked == ["schedule"] and not told


def test_a_job_that_raises_is_left_to_the_scheduler(db, told):
    def job(_trigger):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        runs.scheduled(db, COMMON, DAILY, job)
    assert not told


# runs.last_started(where=)


def test_last_started_leaves_out_the_runs_a_condition_does(db):
    def add(started, status, trigger):
        db.run(
            "INSERT INTO runs (started, finished, status, trigger) VALUES (?, ?, ?, ?)",
            started,
            started,
            status,
            trigger,
        )

    add("2026-01-01 07:00:00", "failed", "schedule")
    add("2026-01-01 09:00:00", "success", "one card")
    add("2026-01-01 10:00:00", "interrupted", "schedule")
    at = {h: runs.parse(f"2026-01-01 {h}:00:00").timestamp() for h in ("07", "09")}
    assert runs.last_started(db) == at["09"]
    assert runs.last_started(db, "trigger NOT IN ('one card', 'some cards')") == at["07"]
    # an OR in the app's condition cannot bring back a run that was cut off
    assert runs.last_started(db, where="trigger = 'schedule' OR TRUE") == at["09"]
    assert runs.last_started(db, "trigger = 'other'") == 0.0
