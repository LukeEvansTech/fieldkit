"""The behaviours every collector keeps, with the sources and the mail stubbed."""

import pytest
from fastapi.testclient import TestClient
from fieldkit import collect, runs
from myapp import config, sweep
from myapp.db import open_db
from myapp.web import create_app


def item(key):
    return collect.Item(key, f"Item {key}", f"https://shop.example/{key}", "£10.00")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MYAPP_DATA", str(tmp_path))
    monkeypatch.setenv("MYAPP_PUBLIC_URL", "https://myapp.example.test")
    monkeypatch.setenv("MYAPP_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("MYAPP_MAIL_FROM", "noreply@example.test")
    monkeypatch.setenv("MYAPP_MAIL_TO", "me@example.test")
    s = config.load()
    state = {"shop": ["1", "2"], "mail": "sent", "sent": [], "alerts": []}

    def jobs():
        def read():
            if state["shop"] is None:
                raise TimeoutError("shop down")
            return [item(k) for k in state["shop"]]

        return [("Shop", read)]

    def send(*args):
        if state["mail"] == "sent":
            state["sent"].append(args[4])  # the subject
        return state["mail"]

    monkeypatch.setattr(sweep.sources, "jobs", jobs)
    monkeypatch.setattr(sweep.mail, "send", send)

    def alert(_urls, title, *_args, **_kwargs):
        state["alerts"].append(title)
        return "sent"

    monkeypatch.setattr(sweep.notify, "send", alert)
    return s, open_db(s.common.db_path), state


def test_the_first_sweep_is_a_baseline_and_new_listings_are_mailed_once(env):
    s, db, state = env
    sweep.run(db, s)
    assert state["sent"] == []
    state["shop"] = ["1", "2", "3"]
    sweep.run(db, s)
    sweep.run(db, s)
    assert state["sent"] == ["Myapp: 1 new listing"]


def test_a_failed_send_leaves_the_listing_new(env):
    s, db, state = env
    sweep.run(db, s)
    state["shop"], state["mail"] = ["1", "2", "3"], "failed: SMTPConnectError"
    run_id = sweep.run(db, s)
    assert db.one("SELECT alerts FROM runs WHERE id = ?", run_id)["alerts"].startswith("failed")
    sweep.run(db, s)
    assert state["alerts"] == ["Problem: the mail failed"]  # said once, not at every sweep
    state["mail"] = "sent"
    sweep.run(db, s)
    assert state["sent"] == ["Myapp: 1 new listing"]


def test_a_failed_source_is_not_a_success_and_retires_nothing(env):
    s, db, state = env
    sweep.run(db, s)
    before = runs.last_success(db)
    state["shop"] = None
    run_id = sweep.run(db, s)
    assert db.one("SELECT status FROM runs WHERE id = ?", run_id)["status"] == "failed"
    assert runs.coverage(db, run_id) == ["Shop: FAILED (TimeoutError)"]
    assert runs.last_success(db) == before
    assert db.one("SELECT COUNT(*) n FROM listings")["n"] == 2


def test_failed_runs_say_so_once_until_one_works_and_a_crash_says_so(env, monkeypatch):
    s, db, state = env
    state["shop"] = None
    sweep.run(db, s, notify_on=False)
    assert state["alerts"] == []
    sweep.run(db, s)
    sweep.run(db, s)
    assert state["alerts"] == ["Problem: the sweep failed"]
    state["shop"] = ["1"]
    sweep.run(db, s)
    state["shop"] = None
    sweep.run(db, s)
    assert state["alerts"] == ["Problem: the sweep failed"] * 2

    def broken():
        raise RuntimeError("no jobs")

    monkeypatch.setattr(sweep.sources, "jobs", broken)
    sweep.run(db, s)
    assert state["alerts"][2:] == ["Problem: the sweep crashed"]


def test_pages_health_and_metrics(env):
    s, db, _ = env
    sweep.run(db, s)
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")
    page = client.get("/").text
    assert "Item 1" in page and 'href="/notifications"' in page
    found = client.get("/?q=ITEM+1").text
    assert "Item 1" in found and "Item 2" not in found and 'data-live="results"' in found
    none = client.get("/?q=%25").text  # a wildcard is only a character
    assert "No listings match" in none and 'id="results"' in none
    assert "Succeeded" in client.get("/runs").text
    assert "No notifications yet" in client.get("/notifications").text
    assert client.get("/nowhere", headers={"Accept": "text/html"}).status_code == 404
    assert client.get("/design/app.css").status_code == 200
    assert client.get("/health").json()["ok"] is True
    body = client.get("/metrics").text
    assert "myapp_listings 2" in body and "myapp_last_success_timestamp_seconds 0" not in body
    assert 'fieldkit_run_last_status{status="success"} 1' in body
    assert "fieldkit_schedule_interval_seconds " in body
    assert client.get("/img/..%2Fmyapp.db").status_code == 404


def test_the_phone_reads_status_and_runs(env):
    s, db, _ = env
    sweep.run(db, s)
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")
    status = client.get("/api/v1/status").json()
    assert (status["name"], status["last_run"]["status"]) == ("myapp", "success")
    assert status["next_run_at"]
    assert client.get("/api/v1/runs").json()["total"] == 1
    assert client.get("/api/v1/nowhere").json() == {"error": "Not Found."}


def test_the_mail_is_in_the_notification_history(env):
    s, db, state = env
    sweep.run(db, s)  # the baseline announces nothing
    state["shop"] = ["1", "2", "3"]
    sweep.run(db, s)
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")
    got = client.get("/api/v1/notifications").json()
    assert [(n["title"], n["state_label"]) for n in got["items"]] == [
        ("Myapp: 1 new listing", "Sent")
    ]


def test_a_sweep_does_not_start_while_another_holds_the_lock(env):
    s, db, _ = env
    with runs.only(db):  # the scheduled sweep, or a command run by hand in another process
        assert sweep.run(db, s) == 0
    assert sweep.run(db, s) > 0


def test_only_our_hosts_are_answered_and_a_cross_site_write_is_refused(env, monkeypatch):
    s, db, _ = env
    # The accepted POST starts a sweep on a thread; here only the guard is under test.
    monkeypatch.setattr(sweep, "run", lambda *a, **k: None)
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")
    assert TestClient(create_app(s, db)).get("/").status_code == 400  # Host: testserver
    assert TestClient(create_app(s, db)).get("/health").status_code == 200
    assert client.post("/runs/now", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/runs/now", follow_redirects=False).status_code == 303
