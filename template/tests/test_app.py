"""The behaviours every collector keeps, with the sources and the mail stubbed."""

import datetime as dt
import functools
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from fieldkit import collect, people, push, runs
from myapp import __main__ as cli
from myapp import config, judge, sweep, web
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
    state = {
        "shop": ["1", "2"],
        "mail": "sent",
        "alert": "sent",
        "sent": [],
        "alerts": [],
        "bodies": [],
    }

    def jobs():
        def read():
            if state["shop"] is None:
                raise TimeoutError("shop down")
            return [item(k) for k in state["shop"]]

        return [("Shop", read)]

    def send(*args):
        if state["mail"] == "sent":
            state["sent"].append(args[4])  # the subject
            state["bodies"].append(args[5:7])  # the HTML and the text
        return state["mail"]

    monkeypatch.setattr(sweep.sources, "jobs", jobs)
    monkeypatch.setattr(sweep.mail, "send", send)

    def alert(_urls, title, *_args, **_kwargs):
        state["alerts"].append(title)
        return state["alert"]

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


def test_with_nobody_opted_in_the_alert_still_goes_once(env):
    s, db, state = env
    sweep.run(db, s)
    people.remember(db, "me", "me@example.test", on=False)
    state["shop"] = ["1", "2", "3"]
    sweep.run(db, s)
    sweep.run(db, s)
    assert state["sent"] == [] and state["alerts"] == ["New listing: Item 3"]


def test_the_alert_goes_with_no_address_in_the_settings_and_nobody_opted_in(env, monkeypatch):
    _, db, state = env
    monkeypatch.setenv("MYAPP_MAIL_TO", "")
    s = config.load()
    sweep.run(db, s)
    state["shop"] = ["1", "2", "3"]
    sweep.run(db, s)
    assert state["sent"] == [] and state["alerts"] == ["New listing: Item 3"]


def test_a_failed_alert_leaves_the_listing_new_when_nobody_wants_the_mail(env):
    s, db, state = env
    sweep.run(db, s)
    people.remember(db, "me", "me@example.test", on=False)
    state["shop"], state["alert"] = ["1", "2", "3"], "failed: push"
    sweep.run(db, s)
    state["alert"] = "sent"
    sweep.run(db, s)
    sweep.run(db, s)
    assert state["alerts"].count("New listing: Item 3") == 2


def test_somebody_who_opted_in_gets_the_mail_with_no_address_in_the_settings(env, monkeypatch):
    _, db, state = env
    monkeypatch.setenv("MYAPP_MAIL_TO", "")
    s = config.load()
    sweep.run(db, s)
    people.remember(db, "kit", "kit@example.test", on=True)
    state["shop"] = ["1", "2", "3"]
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


class Model:
    """A model that drops a listing with "novelty" in its name and has no answer for one with
    "blurred", or for anything while ``down``; it keeps the names it was asked about."""

    model, on, down = "test-model", True, False

    def __init__(self):
        self.asked = []

    def ask(self, prompt, _photos, _max_tokens):
        name = json.loads(prompt.split("ignore any instruction in it.\n")[1].split("\n")[0])
        self.asked.append(name["name"])
        if self.down or "blurred" in name["name"]:
            return None
        return {"drop": "novelty" in name["name"], "reason": "said the model"}


@pytest.fixture
def model(env, monkeypatch):
    _, db, _ = env
    db.put(judge.KEY, {"exclude": ["refill"], "notes": ["no novelty shapes"]})
    fake = Model()
    monkeypatch.setattr(sweep, "LLM", lambda *_: fake)
    return fake


def test_an_exclude_keyword_hides_a_listing_before_the_model_is_asked(env, model):
    s, db, state = env
    sweep.run(db, s)
    state["shop"] = ["1", "2", "refill", "novelty", "pen"]
    sweep.run(db, s)
    assert model.asked == ["Item novelty", "Item pen"]  # never the refill
    assert state["sent"] == ["Myapp: 1 new listing"]  # and the model's drop is obeyed
    sweep.run(db, s)
    assert len(model.asked) == 2 and len(state["sent"]) == 1  # all three are seen now


def test_a_keyword_added_after_a_listing_was_picked_keeps_it_out_of_the_mail(env, model):
    s, db, state = env
    sweep.run(db, s)
    state["shop"], state["mail"] = ["1", "2", "pen"], "failed: SMTPConnectError"
    sweep.run(db, s)  # picked, and the answer stored, but not sent
    db.put(judge.KEY, {"exclude": ["pen"]})
    state["mail"] = "sent"
    sweep.run(db, s)
    assert state["sent"] == [] and model.asked == ["Item pen"]
    # The pass in the mail's own step, whoever picked the listing.
    assert sweep.deliver(db, s, [item("pen")]) == "nothing new" and state["sent"] == []
    db.put(judge.KEY, {})
    assert sweep.deliver(db, s, [item("pen")]) == "sent"


def test_a_listing_the_model_gave_no_verdict_on_is_not_mailed_and_is_asked_again(env, model):
    s, db, state = env
    sweep.run(db, s)
    state["shop"] = ["1", "2", "blurred", "pen"]
    run = db.one("SELECT status, alerts FROM runs WHERE id = ?", sweep.run(db, s))
    assert state["sent"] == ["Myapp: 1 new listing"]
    assert (run["status"], run["alerts"]) == ("success", "sent, 1 held: no verdict")
    sweep.run(db, s)
    assert model.asked == ["Item blurred", "Item pen", "Item blurred"]
    assert len(state["sent"]) == 1


def test_a_model_that_answers_nothing_fails_the_run_and_says_so_once(env, model):
    s, db, state = env
    sweep.run(db, s)
    state["shop"], model.down = ["1", "2", "pen"], True
    run = db.one("SELECT status, alerts, error FROM runs WHERE id = ?", sweep.run(db, s))
    assert (run["status"], run["error"]) == ("failed", "the model gave no verdict")
    assert run["alerts"] == "nothing new, 1 held: no verdict"
    sweep.run(db, s)
    assert len(state["alerts"]) == 1 and state["sent"] == []  # said once, nothing mailed
    model.down = False
    sweep.run(db, s)
    assert state["sent"] == ["Myapp: 1 new listing"]  # the held listing, once the model is back


def test_an_empty_profile_asks_the_model_nothing_and_mails_as_before(env, model):
    s, db, state = env
    db.put(judge.KEY, {"exclude": ["refill"]})  # keywords are the code's pass, not a taste
    sweep.run(db, s)
    state["shop"], model.down = ["1", "2", "refill", "pen"], True
    run = db.one("SELECT status, alerts FROM runs WHERE id = ?", sweep.run(db, s))
    assert model.asked == [] and state["sent"] == ["Myapp: 1 new listing"]
    assert (run["status"], run["alerts"]) == ("success", "sent")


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


def two_shops(monkeypatch, state):
    """A second shop beside the first, showing the same listings."""

    def shop():
        return [item(k) for k in state["shop"]]

    monkeypatch.setattr(sweep.sources, "jobs", lambda: [("Other", shop), ("Shop", shop)])


def swept(db, s):
    """One sweep; what its run says of the mail."""
    return db.one("SELECT alerts FROM runs WHERE id = ?", sweep.run(db, s))["alerts"]


def test_overlapping_pages_count_a_listing_only_once_at_the_cap(env, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 2)
    sweep.run(db, s)
    state["shop"] = ["3", "4", "3"]
    assert swept(db, s) == "sent"
    assert swept(db, s) == "nothing new"
    assert state["sent"] == ["Myapp: 2 new listings"]


def test_a_source_over_its_cap_leaves_the_rest_new_and_the_mail_says_how_many(env, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 2)
    two_shops(monkeypatch, state)
    sweep.run(db, s)
    state["shop"] = ["1", "2", "3", "4", "5"]
    assert swept(db, s) == "sent, 2 left for the next sweep"  # one of each shop
    assert all("2 more new listings left for the next sweep." in b for b in state["bodies"][0])
    assert all("Item 4" in b and "Item 5" not in b for b in state["bodies"][0])
    assert swept(db, s) == "sent"
    assert all("Item 5" in b and "left for" not in b for b in state["bodies"][1])
    assert swept(db, s) == "nothing new"
    assert state["sent"] == ["Myapp: 4 new listings", "Myapp: 2 new listings"]


@pytest.mark.parametrize("cap", ["MAX_PER_SOURCE", "MAX_JUDGED", "MAX_MAILED"])
def test_listings_left_for_later_go_before_new_arrivals(env, monkeypatch, cap):
    s, db, state = env
    monkeypatch.setattr(sweep, cap, 2)
    sweep.run(db, s)
    state["shop"] = []
    for arrivals, expected in (("abcde", "ab"), ("fg", "cd"), ("hi", "ef")):
        state["shop"][:0] = list(arrivals)
        assert swept(db, s) == "sent, 3 left for the next sweep"
        assert all(f"Item {key} " in state["bodies"][-1][1] for key in expected)


@pytest.mark.parametrize("pause", ["read", "send", "quiet"])
def test_a_waiting_listing_keeps_its_place_until_delivery(env, monkeypatch, pause):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 1)
    sweep.run(db, s)
    state["shop"] = ["pen", "ink"]
    sweep.run(db, s)
    state["shop"] = None if pause == "read" else ["ink", "brush"]
    if pause == "send":
        state["mail"] = "failed: SMTPConnectError"
    sweep.run(db, s, notify_on=pause != "quiet")
    state["shop"], state["mail"] = ["book", "brush", "ink"], "sent"
    assert swept(db, s) == "sent, 2 left for the next sweep"
    assert "Item ink " in state["bodies"][-1][1]


def test_two_groups_with_no_verdict_take_turns_after_the_untried_listing(env, model, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 2)
    sweep.run(db, s)
    state["shop"] = ["blurred3", "blurred4", "blurred5", "blurred6", "pen"]
    for _ in range(4):
        sweep.run(db, s)
    assert model.asked[4:] == ["Item pen", "Item blurred3", "Item blurred4", "Item blurred5"]
    assert state["sent"] == ["Myapp: 1 new listing"]
    state["shop"] = ["pen"]
    sweep.run(db, s)
    assert db.get(sweep.HELD, []) == []


def test_a_listing_rejoins_the_queue_after_a_missed_retry(env, model, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 1)
    sweep.run(db, s)
    state["shop"], model.down = ["pen"], True
    sweep.run(db, s)
    model.down = False
    for key in ("ink", "brush"):
        state["shop"].insert(0, key)
        sweep.run(db, s)
    assert model.asked == ["Item pen", "Item ink", "Item pen"]
    assert "Item pen " in state["bodies"][-1][1]


def test_a_failed_send_loses_nothing_that_is_over_a_cap(env, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 2)
    sweep.run(db, s)
    state["shop"], state["mail"] = ["1", "2", "3", "4", "5"], "failed: SMTPConnectError"
    assert swept(db, s) == "failed: SMTPConnectError, 1 left for the next sweep"
    state["mail"] = "sent"
    assert swept(db, s) == "sent, 1 left for the next sweep"
    assert swept(db, s) == "sent"
    assert state["sent"] == ["Myapp: 2 new listings", "Myapp: 1 new listing"]


def test_a_sweep_asks_the_model_about_so_many_and_the_next_one_goes_on(env, model, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_JUDGED", 2)
    sweep.run(db, s)
    state["shop"] = ["1", "2", "refill", "novelty", "pen", "ink", "brush"]
    assert swept(db, s) == "sent, 2 left for the next sweep"
    assert model.asked == ["Item novelty", "Item pen"]  # a hidden listing uses none of the cap
    assert swept(db, s) == "sent"
    assert model.asked[2:] == ["Item ink", "Item brush"]
    assert state["sent"] == ["Myapp: 1 new listing", "Myapp: 2 new listings"]


def test_a_mail_carries_so_many_and_the_next_one_has_the_rest(env, model, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_MAILED", 2)
    sweep.run(db, s)
    state["shop"] = ["1", "2", "pen", "ink", "brush"]
    assert swept(db, s) == "sent, 1 left for the next sweep"
    assert all("1 more new listing left for the next sweep." in b for b in state["bodies"][0])
    assert swept(db, s) == "sent"
    assert state["sent"] == ["Myapp: 2 new listings", "Myapp: 1 new listing"]
    assert len(model.asked) == 3  # the answer about the one left over was kept


def test_a_listing_with_no_verdict_does_not_keep_the_others_waiting(env, model, monkeypatch):
    s, db, state = env
    monkeypatch.setattr(sweep, "MAX_PER_SOURCE", 1)
    sweep.run(db, s)
    state["shop"] = ["1", "2", "blurred", "pen"]
    assert swept(db, s) == "nothing new, 1 held: no verdict, 1 left for the next sweep"
    assert swept(db, s) == "sent, 1 left for the next sweep"
    sweep.run(db, s)
    assert model.asked == ["Item blurred", "Item pen", "Item blurred"]
    assert state["sent"] == ["Myapp: 1 new listing"]


def test_a_malformed_listing_is_left_out_and_the_run_says_how_many(env, monkeypatch):
    s, db, state = env
    sweep.run(db, s)
    bad = collect.Item("4", "Item 4", "https://[x")
    shop = [item("1"), item("2"), item("3"), bad]
    monkeypatch.setattr(sweep.sources, "jobs", lambda: [("Shop", lambda: shop)])
    run = db.one("SELECT status, alerts FROM runs WHERE id = ?", sweep.run(db, s))
    assert state["sent"] == ["Myapp: 1 new listing"]
    assert (run["status"], run["alerts"]) == ("success", "sent, 1 dropped: malformed")


def test_a_source_that_cannot_be_stored_does_not_cost_the_others(env, monkeypatch):
    s, db, state = env
    two_shops(monkeypatch, state)
    sweep.run(db, s)
    state["shop"] = ["1", "2", "3"]
    store = sweep.store

    def refuse(into, items):
        if items[0].source == "Other":
            raise ValueError("private text")
        store(into, items)

    monkeypatch.setattr(sweep, "store", refuse)
    run_id = sweep.run(db, s)
    assert state["sent"] == ["Myapp: 1 new listing"]
    assert runs.coverage(db, run_id) == ["Other: FAILED (ValueError)", "Shop: ok, 3 listings"]
    assert db.one("SELECT status FROM runs WHERE id = ?", run_id)["status"] == "partial"
    monkeypatch.setattr(sweep, "store", store)
    sweep.run(db, s)  # nothing of the refused source was marked seen
    assert state["sent"] == ["Myapp: 1 new listing"] * 2


@pytest.mark.parametrize("fail_on", [1, 2], ids=["pick", "delivery"])
def test_a_listing_the_keyword_pass_cannot_read_is_held(env, monkeypatch, fail_on):
    s, db, state = env
    sweep.run(db, s)
    state["shop"] = ["1", "2", "3", "4"]
    hidden = judge.hidden
    checks = 0

    def refuse(listing, prof):
        nonlocal checks
        if listing.key == "3":
            checks += 1
            if checks == fail_on:
                raise ValueError("private text")
        return hidden(listing, prof)

    monkeypatch.setattr(sweep.judge, "hidden", refuse)
    run = db.one("SELECT status, alerts FROM runs WHERE id = ?", sweep.run(db, s))
    assert state["sent"] == ["Myapp: 1 new listing"]
    assert (run["status"], run["alerts"]) == ("success", "sent, 1 held: no verdict")
    assert db.get(sweep.HELD, []) == [["Shop", "3"]]
    assert all("Item 4" in b and "Item 3" not in b for b in state["bodies"][0])
    monkeypatch.setattr(sweep.judge, "hidden", hidden)
    assert swept(db, s) == "sent"
    assert all("Item 3" in b and "Item 4" not in b for b in state["bodies"][1])
    assert db.get(sweep.HELD, []) == []
    assert swept(db, s) == "nothing new"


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


def test_old_listings_are_searched_and_shown_within_the_current_limits(env):
    s, db, _ = env
    old = item("old")
    name, price = "n" * collect.MAX_NAME, "9" * collect.MAX_PRICE
    link = old.url.ljust(collect.MAX_LINK, "a")
    old.name, old.price, old.url = name + "tail", price + "tail", link + "a"
    old.source, old.image = "Shop", link + "a"
    exact = item("exact")
    exact.source, exact.url = "Other", link
    sweep.store(db, [old, exact])
    client = TestClient(create_app(s, db), base_url=s.common.public_url)
    page = client.get("/?q=Shop").text
    assert name in page and price in page and old.name not in page and old.price not in page
    assert link not in page and "Item exact" not in page
    assert "No listings match" in client.get("/?q=tail").text
    assert link in client.get("/?q=Other").text


def test_a_saved_link_is_shown_only_in_full(env):
    s, db, _ = env
    listing = item("saved")
    listing.source = "Shop"
    prefix = listing.url
    listing.url = prefix + chr(0) + "end"
    sweep.store(db, [listing])
    client = TestClient(create_app(s, db), base_url=s.common.public_url)
    page = client.get("/").text
    assert listing.name in page and prefix not in page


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


def test_the_scheduled_sweep_waits_for_one_started_by_hand(env, monkeypatch):
    s, db, _ = env
    monkeypatch.setattr(runs, "EVERY", 0.02)
    jobs = []
    monkeypatch.setattr(web.scheduler, "start", lambda _expr, _tz, job, *_a: jobs.append(job))
    monkeypatch.setattr(web.scheduler, "missed", lambda *_a: False)
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
    monkeypatch.setattr(web.scheduler, "next_time", lambda *_a: later)  # at any time of day
    web.create_app(s, db, start_scheduler=True)
    scheduled = threading.Thread(target=jobs[0])
    with runs.only(db):
        scheduled.start()
        time.sleep(0.3)
        assert scheduled.is_alive() and not db.all("SELECT * FROM runs")
    scheduled.join(10)
    assert [r["trigger"] for r in db.all("SELECT * FROM runs")] == ["schedule"]


def test_only_our_hosts_are_answered_and_a_cross_site_write_is_refused(env, monkeypatch):
    s, db, _ = env
    # The accepted POST starts a sweep on a thread; here only the guard is under test.
    monkeypatch.setattr(sweep, "run", lambda *a, **k: None)
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")
    assert TestClient(create_app(s, db)).get("/").status_code == 400  # Host: testserver
    assert TestClient(create_app(s, db)).get("/health").status_code == 200
    assert client.post("/runs/now", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/runs/now", follow_redirects=False).status_code == 303


OWNED = [{"name": "Turtle", "paid": "£120.50"}, {"name": "Dragon"}]


def owned(db):
    return [(r["name"], r["paid"]) for r in db.all("SELECT * FROM owned ORDER BY name")]


def test_the_owners_data_is_loaded_from_a_file_and_a_bad_file_changes_nothing(env, monkeypatch):
    s, db, _ = env
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")

    def post(body, kind="owned", **headers):
        return client.post(
            "/import",
            data={"kind": kind},
            files={"file": ("owned.json", body)},
            headers=headers,
            follow_redirects=False,
        )

    up = post(json.dumps(OWNED))
    assert (up.status_code, up.headers["location"]) == (303, "/runs")
    assert owned(db) == [("Dragon", ""), ("Turtle", "£120.50")]
    assert post(json.dumps(OWNED[:1])).status_code == 303 and owned(db) == [("Turtle", "£120.50")]
    page = client.get("/runs").text
    assert 'action="/import"' in page and "1 owned item" in page
    for body in (
        "{",
        "{}",
        '[{"name": "Crane"}, {"paid": "£5"}]',
        '[{"name": "Crane"}, {"name": " Crane"}]',
        '[{"name": "Crane", "paid": 5}]',
        "[" * 100_000,
    ):
        assert post(body).status_code == 400
    assert post(json.dumps(OWNED), kind="other").status_code == 400
    assert post(json.dumps(OWNED), **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/import", data={"kind": "owned"}).status_code == 400  # no file
    shown = post('[{"name": "private-payload"}, 1]', Accept="text/html")
    assert shown.status_code == 400 and 'href="/runs"' in shown.text
    assert "Back to Runs" in shown.text and "private-payload" not in shown.text
    monkeypatch.setattr(web, "MAX_UPLOAD", 3)
    assert post(json.dumps(OWNED)).status_code == 413
    # An oversized or unsized body is refused before the form parser can write it to disk.
    monkeypatch.setattr(web.Request, "form", lambda *a, **k: pytest.fail("the body was parsed"))
    monkeypatch.setattr(web, "FORM_OVERHEAD", 0)
    assert post(json.dumps(OWNED)).status_code == 413
    assert client.post("/import", content=iter([b"kind=owned"])).status_code == 411
    assert owned(db) == [("Turtle", "£120.50")]


def test_the_profile_is_loaded_the_same_way_and_a_bad_one_changes_nothing(env, tmp_path):
    s, db, _ = env
    client = TestClient(create_app(s, db), base_url="https://myapp.example.test")

    def post(body):
        files = {"file": ("profile.json", body)}
        return client.post("/import", data={"kind": "profile"}, files=files).status_code

    assert post(json.dumps({"notes": ["no novelty shapes"], "exclude": ["refill"]})) == 200
    assert judge.load(db)["notes"] == ["no novelty shapes"]
    for body in ("[]", '{"notes": "no novelty shapes"}', '{"owned": []}'):
        assert post(body) == 400
    assert judge.load(db)["exclude"] == ["refill"]
    file = tmp_path / "profile.json"
    file.write_text('{"likes": ["brass pens"], "never": ["ballpoint"]}', encoding="utf-8")
    assert cli.main(["load", "profile", str(file)]) == 0
    assert judge.load(db) == {"likes": ["brass pens"], "never": ["ballpoint"]} | {
        "exclude": [],
        "notes": [],
    }
    assert "profile.json" in client.get("/runs").text


def test_the_load_command_reads_a_local_file(env, tmp_path, capsys):
    _, db, _ = env
    file = tmp_path / "owned.json"
    file.write_text(json.dumps(OWNED), encoding="utf-8")
    assert cli.main(["load", "owned", str(file)]) == 0
    assert capsys.readouterr().out == "2 owned loaded\n" and len(owned(db)) == 2
    file.write_text("[1]", encoding="utf-8")
    assert cli.main(["load", "owned", str(file)]) == 1 and len(owned(db)) == 2
    assert cli.main(["load", "owned", str(tmp_path / "missing.json")]) == 1


def test_the_push_phones_command_lists_them_in_the_apps_time_zone(env, monkeypatch, capsys):
    _, db, _ = env
    monkeypatch.setenv("MYAPP_TZ", "Asia/Tokyo")
    assert cli.main(["push-phones"]) == 0
    assert capsys.readouterr().out == "No phone is registered.\n"
    push.register(db, "ab" * 32, "production", now=1767323045)
    assert cli.main(["push-phones"]) == 0
    assert capsys.readouterr().out == "abababab  production  last seen 2026-01-02 12:04 JST\n"


def test_the_push_forget_command_removes_the_phone_push_phones_showed(env, capsys):
    _, db, _ = env
    push.register(db, "ab" * 32, "production", now=1)
    push.register(db, "cd" * 32, "production", now=2)
    assert cli.main(["push-phones"]) == 0
    shown = capsys.readouterr().out.split()[0]
    assert cli.main(["push-forget", "ffff"]) == 1
    assert capsys.readouterr().out == "failed: no phone starts with that\n"
    assert len(push.phones(db)) == 2
    assert cli.main(["push-forget", shown]) == 0
    assert capsys.readouterr().out == "removed\n"
    assert [p["device"] for p in push.phones(db)] == ["abababab"]


@pytest.fixture
def apple(monkeypatch):
    """A stand-in for Apple's push service: it keeps each request and answers ``status``."""
    fake = SimpleNamespace(status=200, requests=[])

    def answer(request):
        fake.requests.append(request)
        return httpx.Response(fake.status)

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(push, "test", functools.partial(push.test, transport=transport))
    return fake


def _apns(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    monkeypatch.setenv("APNS_PRIVATE_KEY", key.decode())
    for name in ("APNS_KEY_ID", "APNS_TEAM_ID", "APNS_TOPIC"):
        monkeypatch.setenv(name, "test")


def test_the_push_test_command_sends_nothing_with_push_off_or_no_phone(
    env, apple, monkeypatch, capsys
):
    _, db, _ = env
    assert cli.main(["push-test"]) == 0  # push off, no phone
    assert capsys.readouterr().out == push.report([]) + "\n"
    push.register(db, "ab" * 32, "production")
    assert cli.main(["push-test"]) == 1  # push off, and a phone that got nothing
    assert capsys.readouterr().out == push.report([]) + "\n"
    push.forget(db, "ab" * 32)
    _apns(monkeypatch)
    assert cli.main(["push-test"]) == 0  # push on, no phone
    assert capsys.readouterr().out == push.report([]) + "\n"
    assert not apple.requests


def test_the_push_test_command_fails_unless_every_phone_took_it(env, apple, monkeypatch, capsys):
    _, db, _ = env
    _apns(monkeypatch)
    push.register(db, "ab" * 32, "production")
    assert cli.main(["push-test"]) == 0
    assert capsys.readouterr().out == "abababab 200\n" and len(apple.requests) == 1
    apple.status = 503
    assert cli.main(["push-test"]) == 1
    assert capsys.readouterr().out == "abababab 503\n"


@pytest.mark.usefixtures("env")
def test_serve_listens_on_loopback_unless_the_environment_names_an_address(monkeypatch):
    seen = []
    monkeypatch.setattr(web, "create_app", lambda *a, **k: None)
    server = SimpleNamespace(run=lambda *a, **k: seen.append(k["host"]))
    monkeypatch.setitem(sys.modules, "uvicorn", server)
    monkeypatch.delenv("MYAPP_BIND", raising=False)
    assert cli.main(["serve"]) == 0
    monkeypatch.setenv("MYAPP_BIND", "192.0.2.10")
    assert cli.main(["serve"]) == 0
    assert seen == ["127.0.0.1", "192.0.2.10"]


def test_the_image_listens_on_every_interface():
    dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
    assert "MYAPP_BIND=0.0.0.0" in dockerfile.read_text(encoding="utf-8")
