"""The alert history: what notify.send keeps, the phone's route and the shared page."""

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import api, notify, pages, push, runs
from fieldkit.db import DB

FIXTURE = Path(__file__).parent / "fixtures" / "phone" / "notifications.json"
DEAL = (
    "New deal: Charizard, Base Set, PSA 9",
    "£140 · 38% under market · ends 21:00",
    "https://shop.example/deals/42?ref=a&b=1",
)


def build(tmp_path):
    db = DB(tmp_path / "app.db")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("alerts", "Notifications", "/notifications")])
    pages.notifications_page(app, tpl, db=lambda: db)
    api.mount(app, name="okimono", version="1", db=db, ledger=False)
    return TestClient(app), db


def channels(monkeypatch, result):
    monkeypatch.setattr(notify, "_apprise", lambda *a: result)


def test_an_app_that_has_sent_nothing_has_an_empty_history(tmp_path):
    client, _ = build(tmp_path)
    assert client.get("/api/v1/notifications").json() == api.paged([], 1, 0)
    assert "<h3>No notifications yet</h3>" in client.get("/notifications").text
    assert client.get("/api/v1/notifications?page=0").status_code == 400
    assert client.get("/notifications?page=x").status_code == 400


def test_the_route_is_the_recorded_answer_and_the_page_says_the_same(tmp_path, monkeypatch):
    client, db = build(tmp_path)
    stamps = iter(["2026-01-01 07:01:12", "2026-01-02 07:00:52"])
    monkeypatch.setattr(runs, "now", lambda: next(stamps))
    channels(monkeypatch, "sent")
    assert notify.send("x://", *DEAL, db=db, open="deals/42") == "sent"
    channels(monkeypatch, "failed: a channel refused the message")
    assert notify.send("x://", "Sweep failed: Model Yard", "", db=db).startswith("failed")
    got = client.get("/api/v1/notifications").json()
    assert got == json.loads(FIXTURE.read_text(encoding="utf-8"))
    page = client.get("/notifications").text
    assert 'href="https://shop.example/deals/42?ref=a&amp;b=1"' in page
    assert "Sweep failed: Model Yard" in page and ">Failed<" in page and ">Sent<" in page


def test_nothing_is_kept_without_a_database_or_with_nowhere_to_send(tmp_path, monkeypatch):
    _, db = build(tmp_path)
    channels(monkeypatch, "off")
    assert notify.send("", "t", "b", db=db) == "off"
    notify.history_in(None)  # an app that mounted no phone routes
    channels(monkeypatch, "sent")
    assert notify.send("x://", "t", "b") == "sent"
    assert notify.history(db, 10) == ([], 0)


def test_a_send_given_no_database_is_kept_where_the_phone_reads(tmp_path, monkeypatch):
    client, _ = build(tmp_path)  # api.mount names the history
    channels(monkeypatch, "sent")
    assert notify.send("x://", "kept without a line of the app's", "") == "sent"
    assert client.get("/api/v1/notifications").json()["total"] == 1
    notify.history_in(lambda: 1 / 0)  # a history that cannot be opened stops nothing
    assert notify.send("x://", "still sent", "") == "sent"


def test_a_phone_that_took_it_is_sent_and_a_refusal_everywhere_is_failed(tmp_path, monkeypatch):
    _, db = build(tmp_path)
    common = SimpleNamespace(push_on=True)
    channels(monkeypatch, "off")
    asked = {}
    monkeypatch.setattr(
        push, "send", lambda *a, **k: asked.update(k) or [push.Result("abcdef12", 200, "")]
    )
    notify.send("", "to the phone", "b", db=db, common=common, open="deals/42", collapse="42")
    assert (asked["open"], asked["collapse"]) == ("deals/42", "42")  # one call does both
    monkeypatch.setattr(push, "send", lambda *a, **k: [push.Result("abcdef12", 400, "BadTopic")])
    notify.send("", "refused", "b", db=db, common=common)
    monkeypatch.setattr(push, "send", lambda *a, **k: [])
    notify.send("", "no phone registered", "b", db=db, common=common)
    push.register(db, "ab" * 32, "production")
    notify.send("", "never left", "b", db=db, common=common)  # a bad key, the extra missing
    rows, total = notify.history(db, 10)
    assert total == 3 and [(r["title"], r["status"]) for r in rows] == [
        ("never left", "failed"),
        ("refused", "failed"),
        ("to the phone", "sent"),
    ]


def test_only_the_newest_are_kept_and_a_broken_history_never_stops_an_alert(tmp_path, monkeypatch):
    _, db = build(tmp_path)
    channels(monkeypatch, "sent")
    monkeypatch.setattr(notify, "KEEP", 3)
    for n in range(5):
        notify.send("x://", f"alert {n}", "", db=db)
    rows, total = notify.history(db, 10)
    assert total == 3 and [r["title"] for r in rows] == ["alert 4", "alert 3", "alert 2"]
    assert rows[0]["id"] == 5  # ids keep rising past what was dropped
    monkeypatch.setattr(notify, "_keep", lambda *a: 1 / 0)
    assert notify.send("x://", "still sent", "", db=db) == "sent"


def test_a_mail_is_kept_by_its_own_answer(tmp_path):
    _, db = build(tmp_path)
    notify.keep(db, "Okimono: 3 new listings", "", "off")
    notify.keep(db, "Okimono: 3 new listings", "", "sent", link="https://okimono.example/")
    notify.keep(db, "Okimono: 2 new listings", "", "failed: SMTPServerDisconnected")
    rows, total = notify.history(db, 10)
    assert total == 2 and [r["status"] for r in rows] == ["failed", "sent"]


def test_a_link_that_is_not_a_web_address_is_shown_as_text(tmp_path, monkeypatch):
    client, db = build(tmp_path)
    channels(monkeypatch, "sent")
    notify.send("x://", "Odd link", "", "javascript:alert(1)", db=db)
    page = client.get("/notifications").text
    assert "Odd link" in page and "javascript:" not in page


def test_a_bare_path_is_no_link_from_an_alert(tmp_path, monkeypatch):
    _, db = build(tmp_path)
    seen = []
    monkeypatch.setattr(
        notify, "_apprise", lambda urls, title, body, link, *more: seen.append(link) or "sent"
    )
    notify.send("x://", "A", "b", "/deals/42", db=db)  # Common.link with no public address
    notify.send("x://", "B", "b", "https://app.example/deals/42", db=db)
    assert seen == ["", "https://app.example/deals/42"]
    assert [r["link"] for r in notify.history(db, 5)[0]] == ["https://app.example/deals/42", None]


def test_a_crashed_run_sends_one_alert_with_the_errors_type_and_never_its_text(
    tmp_path, monkeypatch
):
    _, db = build(tmp_path)
    seen = []

    def sent(urls, title, body, link, link_title, *_):
        seen.append((urls, title, body, link, link_title))
        return "sent"

    monkeypatch.setattr(notify, "_apprise", sent)
    common = SimpleNamespace(
        apprise_urls="x://", push_on=False, link=lambda p: "https://app.example" + p
    )
    said = notify.crashed(db, common, RuntimeError("token=abc at https://shop.example"), "check")
    assert said == "sent"
    assert seen == [
        (
            "x://",
            "Problem: the check crashed",
            "RuntimeError",
            "https://app.example/runs",
            "Open the runs",
        )
    ]
    kept = notify.history(db, 5)[0][0]
    assert kept["title"] == "Problem: the check crashed" and "abc" not in str(dict(kept))


def test_a_reddit_link_in_the_history_goes_through_the_chosen_client(tmp_path, monkeypatch):
    from fieldkit import reddit

    client, db = build(tmp_path)
    channels(monkeypatch, "sent")
    post = "https://www.reddit.com/r/x/comments/abc/t/"
    notify.send("x://", "A post", "b", post, db=db)
    assert f'href="{post}"' in client.get("/notifications").text  # the default: as it is
    reddit.choose(db, "narwhal")
    assert 'href="/open/reddit?u=https%3A%2F%2Fwww.reddit.com' in client.get("/notifications").text
