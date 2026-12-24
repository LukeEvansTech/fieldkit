"""The alert history: what notify.send keeps, the phone's route and the shared page."""

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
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


def test_the_history_says_how_loud_each_alert_was_and_which_were_mails(tmp_path, monkeypatch):
    client, db = build(tmp_path)
    with db.tx() as c:  # a history from before the column existed
        c.executescript(notify.SCHEMA.replace(",\n    priority INTEGER DEFAULT 0", ""))
        c.execute(
            "INSERT INTO fk_notifications (sent, title, body, status)"
            " VALUES ('2026-01-01 07:00:00', 'old', '', 'sent')"
        )
    channels(monkeypatch, "sent")
    notify.send("x://", "quiet", "", priority=notify.QUIET, db=db)
    notify.send("x://", "normal", "", db=db)
    notify.keep(db, "mail", "", "sent")
    items = client.get("/api/v1/notifications").json()["items"]
    assert [(i["title"], i["priority"]) for i in items] == [
        ("mail", None),
        ("normal", 0),
        ("quiet", -1),
        ("old", 0),
    ]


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


def failing(tmp_path, monkeypatch):
    """A database, a common and the alerts sent as (title, body, priority); answer[0] is the
    channel's answer."""
    _, db = build(tmp_path)
    with db.tx() as c:
        c.executescript(runs.SCHEMA)
    seen, answer = [], ["sent"]

    def sent(_urls, title, body, _link, _link_title, priority):
        seen.append((title, body, priority))
        return answer[0]

    monkeypatch.setattr(notify, "_apprise", sent)
    common = SimpleNamespace(
        apprise_urls="x://", push_on=False, link=lambda p: p, timezone="Europe/London"
    )
    return db, common, seen, answer


def test_a_run_of_failures_sends_one_quiet_alert_until_a_good_run(tmp_path, monkeypatch):
    db, common, seen, answer = failing(tmp_path, monkeypatch)
    answer[0] = "failed: a channel refused the message"
    assert notify.failed(db, common, "the daily limit is reached", "check").startswith("failed")
    answer[0] = "sent"
    assert notify.failed(db, common, "the daily limit is reached", "check") == "sent"
    assert notify.failed(db, common, "the daily limit is reached", "check") == "off"
    words = (
        "Reason: the daily limit is reached. No more alerts about this until a check has worked."
    )
    assert seen == [("Problem: the check failed", words, notify.QUIET)] * 2
    notify.failed(db, common, "shop down", "fetch")  # another kind of run has its own mark
    notify.failed(db, None, "", "check")  # a good run clears it, told to be quiet or not
    notify.failed(db, common, "shop down", "check")
    assert [s[0] for s in seen[2:]] == ["Problem: the fetch failed", "Problem: the check failed"]


def test_runs_behind_one_service_share_one_alert_until_one_of_them_works(tmp_path, monkeypatch):
    db, common, seen, answer = failing(tmp_path, monkeypatch)

    def check(noun, why="nothing could be read", given=common):
        return notify.failed(db, given, why, noun, service="reddit")

    answer[0] = "failed: a channel refused the message"
    assert check("check of a").startswith("failed")  # it arrived nowhere, so b's is not held back
    answer[0] = "sent"
    assert check("check of b") == "sent"
    assert check("check of a") == "off" and check("check of c") == "off"
    assert notify.failed(db, common, "shop down", "fetch") == "sent"  # not behind the service
    check("check of a", "", None)  # one of them worked: the service is back
    assert check("check of c") == "sent"  # still failing, so now told under its own name
    check("check of a", "")
    assert check("check of c") == "off"  # and not again after each good run of another
    assert check("check of b") == "off"  # nor b, which has not worked since its alert
    assert check("check of a") == "sent"
    assert [s[0] for s in seen[1:]] == [
        f"Problem: the {n} failed" for n in ("check of b", "fetch", "check of c", "check of a")
    ]


def test_the_alert_for_a_service_says_what_it_holds_back(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    notify.failed(db, common, "nothing could be read", "check of b", service="Reddit")
    assert seen[0][1] == (
        "Reason: nothing could be read. "
        "No more alerts for runs that read Reddit until one of them has worked."
    )


def test_a_failure_of_its_own_does_not_hold_back_the_alert_for_the_service(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    assert notify.failed(db, common, "the subreddit is gone", "check of x") == "sent"
    assert notify.failed(db, common, "", "check of a", service="Reddit") == "off"
    for noun, said in (("check of a", "sent"), ("check of b", "off"), ("check of x", "off")):
        assert notify.failed(db, common, "nothing could be read", noun, service="Reddit") == said
    assert notify.failed(db, common, "the subreddit is gone", "check of y") == "sent"  # not held
    assert "about this until a check of x has worked" in seen[0][1]


def test_the_ledger_gives_the_service_to_the_failed_run_alert(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)

    def end(noun, count):
        run_id = runs.start(db)
        runs.source(db, run_id, "r/a", count, None if count else "HTTP 503")
        return runs.finish(db, run_id, common=common, noun=noun, service="reddit")

    assert [end("check of a", None), end("check of b", None)] == ["failed", "failed"]
    assert [s[0] for s in seen] == ["Problem: the check of a failed"]
    end("check of a", 1)
    end("check of b", None)
    assert [s[0] for s in seen[1:]] == ["Problem: the check of b failed"]


def test_the_ledger_sends_the_alert_for_a_run_it_ends_as_failed(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)

    def end(*sources, status=None, error=None, given=common):
        run_id = runs.start(db)
        for name, count, why in sources:
            runs.source(db, run_id, name, count, why)
        return runs.finish(db, run_id, status, error=error, common=given)

    down = [("a", None, "HTTP 503"), ("b", None, "HTTP 503")]
    assert end(*down, given=None) == "failed" and not seen
    end(*down)
    end(*down)
    end(("a", 1, None), ("b", None, "HTTP 503"), given=None)  # partial: it worked
    end(("a", None, "HTTP 503"), ("b", None, "TimeoutError"))
    end(("a", 1, None))
    end()
    end(("a", 1, None))
    end(("a", 0, None), status="failed", error="the model did not answer")
    end(status="skipped")  # an app's own status is neither good nor bad
    end()
    assert [s[1].split(". No more")[0] for s in seen] == [
        "Reason: 2 of its 2 sources failed",
        "Reason: 2 of its 2 sources failed",
        "Reason: nothing was read",
        "Reason: the model did not answer",
    ]


def test_a_run_that_could_not_be_recorded_is_left_to_the_apps_crash_alert(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    run_id = runs.start(db)

    def full(*_args):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(db, "run", full)
    with pytest.raises(sqlite3.OperationalError):
        runs.finish(db, run_id, common=common)
    assert not seen


def test_a_side_source_that_read_does_not_hide_a_run_the_app_calls_failed(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    for _sweep in range(2):
        run_id = runs.start(db)
        runs.source(db, run_id, "vendor a", error="HTTP 503")
        runs.source(db, run_id, "vendor b", error="TimeoutError")
        runs.source(db, run_id, "local readings", 4)
        assert runs.finish(db, run_id, "failed", common=common) == "failed"
    assert [s[1].split(". No more")[0] for s in seen] == ["Reason: 2 of its 3 sources failed"]


def test_a_mail_that_failed_sends_one_alert_until_a_mail_goes_out(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    notify.history_in(None)  # a command run by hand: no phone routes, only the db it is given
    down = "failed: SMTPConnectError"
    notify.keep(db, "Okimono: 3 new", "", down)  # without common= it is only kept
    assert not seen
    for result in (down, down, "off", down, "sent", down):
        notify.keep(db, "Okimono: 3 new", "", result, common=common)
    words = "Reason: SMTPConnectError. No more alerts about this until a mail has worked."
    assert seen == [("Problem: the mail failed", words, notify.QUIET)] * 2
    assert [r["title"] for r in notify.history(db, 2)[0]] == [
        "Problem: the mail failed",
        "Okimono: 3 new",
    ]
    run_id = runs.start(db)  # a good run is not a good mail
    runs.source(db, run_id, "a", 1)
    runs.finish(db, run_id, common=common)
    notify.keep(db, "Okimono: 3 new", "", down, common=common)
    assert len(seen) == 2


def test_only_a_good_run_that_was_recorded_clears_the_mark(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    notify.failed(db, common, "shop down")
    run_id = runs.start(db)
    runs.source(db, run_id, "a", 1)

    def broken(*_args):
        raise sqlite3.OperationalError("locked")

    with monkeypatch.context() as m:
        m.setattr(db, "run", broken)
        with pytest.raises(sqlite3.OperationalError):
            runs.finish(db, run_id)
    assert notify.failed(db, common, "shop down") == "off"
    with monkeypatch.context() as m:
        m.setattr(db, "get", broken)  # the mark cannot be read: a good run clears it all the same
        runs.finish(db, run_id)
    assert notify.failed(db, common, "shop down") == "sent" and len(seen) == 2


def test_a_run_the_app_calls_failed_after_a_read_does_not_say_nothing_was_read(
    tmp_path, monkeypatch
):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    run_id = runs.start(db)
    runs.source(db, run_id, "a", 5)
    runs.finish(db, run_id, "failed", common=common)
    assert seen[0][1].startswith("Reason: the run gave none.")


def test_a_reddit_link_in_the_history_goes_through_the_chosen_client(tmp_path, monkeypatch):
    from fieldkit import reddit

    client, db = build(tmp_path)
    channels(monkeypatch, "sent")
    post = "https://www.reddit.com/r/x/comments/abc/t/"
    notify.send("x://", "A post", "b", post, db=db)
    assert f'href="{post}"' in client.get("/notifications").text  # the default: as it is
    reddit.choose(db, "narwhal")
    assert 'href="/open/reddit?u=https%3A%2F%2Fwww.reddit.com' in client.get("/notifications").text


def sweeper(db, common, ledger=None):
    """``sweep(when, shop=worked, ...)`` records one run started then; crash=True stops it there."""
    book = ledger or runs.Ledger()

    def sweep(when, given=common, crash=False, **shops):
        run_id = book.start(db)
        db.run(f"UPDATE {book.runs} SET started = ? WHERE id = ?", when, run_id)
        book.source(db, run_id, "Steady Shop", 1)
        for name, worked in shops.items():
            why = None if worked else "URLError: https://shop.example/?key=abc"
            book.source(db, run_id, name.replace("_", " "), 1 if worked else None, why)
        if crash:
            book.finish(db, run_id, "failed", error="RuntimeError")
        else:
            book.finish(db, run_id, common=given)

    return sweep


def test_a_source_that_failed_for_three_days_is_told_once_until_it_works(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    sweep = sweeper(db, common)
    for hour in ("01", "07", "13", "19"):  # runs are not days
        sweep(f"2026-01-01 {hour}:00:00", Sample_Shop=False)
    sweep("2026-01-02 07:00:00", Sample_Shop=False)
    assert not seen
    sweep("2026-01-03 07:00:00", Sample_Shop=False)
    words = "No more alerts about it until it has worked again."
    told = ("Problem: Sample Shop has failed for 3 days", words, notify.QUIET)
    assert seen == [told]
    sweep("2026-01-03 13:00:00", Sample_Shop=False)
    sweep("2026-01-04 07:00:00", Sample_Shop=False)
    assert seen == [told]
    # It works once, in a run that then crashes: that is a recovery, and that day is not a failed one.
    sweep("2026-01-05 07:00:00", crash=True, Sample_Shop=True)
    for day in ("05", "06", "07"):
        sweep(f"2026-01-{day} 13:00:00", Sample_Shop=False)
    assert seen == [told]
    sweep("2026-01-08 07:00:00", Sample_Shop=False)
    assert seen == [told] * 2


def test_a_day_a_source_was_not_tried_is_not_a_failed_day(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    sweep = sweeper(db, common)
    sweep("2026-01-01 07:00:00", Sample_Shop=False)
    sweep("2026-01-02 07:00:00", Sample_Shop=False)
    for day in ("03", "04", "05"):
        sweep(f"2026-01-{day} 07:00:00")  # switched off
    assert not seen
    sweep("2026-01-08 07:00:00", Sample_Shop=False)
    assert [s[0] for s in seen] == ["Problem: Sample Shop has failed for 3 days"]


def test_days_are_the_apps_own(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    common.timezone = "Asia/Tokyo"
    sweep = sweeper(db, common)
    sweep("2026-01-01 14:00:00", Sample_Shop=False)  # 23:00 on the 1st
    sweep("2026-01-01 16:00:00", Sample_Shop=False)  # 01:00 on the 2nd
    sweep("2026-01-02 14:00:00", Sample_Shop=False)  # still the 2nd
    assert not seen
    sweep("2026-01-02 16:00:00", Sample_Shop=False)
    assert len(seen) == 1


def test_sources_that_get_there_together_share_an_alert_that_is_tried_again(tmp_path, monkeypatch):
    db, common, seen, answer = failing(tmp_path, monkeypatch)
    sweep = sweeper(db, common, runs.Ledger(prefix="fk_"))
    with db.tx() as c:
        c.executescript(runs.Ledger(prefix="fk_").schema)
    answer[0] = "failed: a channel refused the message"
    for day in ("01", "02", "03"):
        sweep(f"2026-01-{day} 07:00:00", Sample_Shop=False, Other_Shop=False)
    sweep("2026-01-04 07:00:00", given=None, Sample_Shop=False)  # a quiet run tells no one
    assert len(seen) == 1
    answer[0] = "sent"
    sweep("2026-01-05 07:00:00", Sample_Shop=False, Other_Shop=False)
    sweep("2026-01-06 07:00:00", Sample_Shop=False, Other_Shop=False)
    words = "Other Shop, Sample Shop. No more alerts about each until it has worked again."
    assert seen == [
        ("Problem: 2 sources have failed for 3 days", words, notify.QUIET),
        ("Problem: 2 sources have failed for 4 days or more", words, notify.QUIET),
    ]


def test_an_alert_a_phone_took_is_not_sent_again_when_only_the_channel_failed(
    tmp_path, monkeypatch
):
    db, common, seen, answer = failing(tmp_path, monkeypatch)
    common.push_on = True
    answer[0] = "failed: a channel refused the message"
    taken = [SimpleNamespace(status=200)]
    monkeypatch.setattr(push, "send", lambda *a, **k: taken)
    sweep = sweeper(db, common)
    for day in ("01", "02", "03", "04"):
        sweep(f"2026-01-{day} 07:00:00", Sample_Shop=False)
    assert len(seen) == 1


def test_a_run_that_read_nothing_sends_only_its_own_alert(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    for day in ("01", "02", "03"):
        run_id = runs.start(db)
        db.run("UPDATE runs SET started = ? WHERE id = ?", f"2026-01-{day} 07:00:00", run_id)
        runs.source(db, run_id, "Sample Shop", error="HTTP 503")
        runs.finish(db, run_id, common=common)
    assert [s[0] for s in seen] == ["Problem: the sweep failed"]
    sweeper(db, common)("2026-01-04 07:00:00", Sample_Shop=False)  # another source reads again
    assert [s[0] for s in seen[1:]] == ["Problem: Sample Shop has failed for 4 days"]


def test_a_run_cut_short_says_so_once_until_one_gets_to_its_end(tmp_path, monkeypatch):
    db, common, seen, answer = failing(tmp_path, monkeypatch)
    cut = "Stopped early: the daily limit. 30 of 40 searches done."

    def sweep(stopped=True, error=cut, status="partial", read=True, to=common, other=False):
        run_id = runs.start(db)
        runs.source(db, run_id, "Sample Shop", 30 if read else None, partial=stopped)
        if other:
            runs.source(db, run_id, "Other Shop", 5)
        else:
            runs.source(db, run_id, "Other Shop", error="HTTP 503")
        return runs.finish(db, run_id, status, error=error, common=to, stopped=stopped)

    sweep(stopped=False, error=None, status=None)  # one source of two failed: nothing said
    assert not seen
    sweep(to=None)  # a run told to be quiet says nothing and marks nothing
    answer[0] = "failed: ConnectionError"
    sweep()  # an alert that did not leave is tried again
    answer[0] = "sent"
    sweep()
    sweep()
    assert seen[1:] == [
        (
            "Problem: the sweep stopped early",
            f"{cut[:-1]}. No more alerts about this until a sweep gets to its end.",
            notify.QUIET,
        )
    ]
    sweep(status="failed", error="refused", read=False)  # its own alert; the mark stays
    sweep()
    assert [s[0] for s in seen[2:]] == ["Problem: the sweep failed"]
    sweep(stopped=False, error=None, status=None)  # partial, not cut short: the mark stays
    sweep()
    assert len(seen) == 3
    assert sweep(stopped=False, error=None, status=None, other=True) == "success"
    sweep(error=None)
    assert seen[3][:2] == (
        "Problem: the sweep stopped early",
        "It was cut short. No more alerts about this until a sweep gets to its end.",
    )


def test_a_source_that_read_a_part_has_not_failed(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    for day in ("01", "02", "03"):
        run_id = runs.start(db)
        db.run("UPDATE runs SET started = ? WHERE id = ?", f"2026-01-{day} 07:00:00", run_id)
        runs.source(db, run_id, "Sample Shop", 40, "not read for one of 41")
        runs.source(db, run_id, "Other Shop", 0, "HTTP 503")
        runs.finish(db, run_id, common=common)
    assert [s[0] for s in seen] == [
        "Problem: the sweep failed",
        "Problem: Other Shop has failed for 3 days",
    ]


def test_a_ledger_that_cannot_be_read_stops_nothing(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    book = runs.Ledger(prefix="gone_")
    assert notify.failing(db, common, 1, book) == "failed: OperationalError" and not seen


def test_a_long_list_names_ten_and_counts_the_rest(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    sweep = sweeper(db, common)
    for day in ("01", "02", "03", "04"):
        sweep(f"2026-01-{day} 07:00:00", **{f"Shop_{n:02}": False for n in range(12)})
    names = ", ".join(f"Shop {n:02}" for n in range(10))
    assert [(t, b.split(". No more")[0]) for t, b, _ in seen] == [
        ("Problem: 12 sources have failed for 3 days", f"{names} and 2 more")
    ]
    for day in ("05", "06", "07"):
        sweep(f"2026-01-{day} 07:00:00", **{f"{'x' * 110}_{n:02}": False for n in range(12)})
    assert seen[-1][1].count("x" * 110) == 6 and " and 6 more. No more" in seen[-1][1]


def test_a_mark_that_cannot_be_kept_does_not_change_the_answer(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    sweep = sweeper(db, common)
    sweep("2026-01-01 07:00:00", Sample_Shop=False)
    sweep("2026-01-02 07:00:00", Sample_Shop=False)
    sweep("2026-01-03 07:00:00", given=None, Sample_Shop=False)

    def full(*_args):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(db, "put", full)
    assert notify.failing(db, common, 3) == "sent" and len(seen) == 1


def test_shown_names_a_row_groups_rows_and_leaves_out_what_is_not_a_source(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    names = {"Feed (#12)": "Sample Feed", "a:1": "Site A", "a:2": "Site A", "b:1": "Site B"}
    names |= {"b:2": "Site B"}

    def sweep(day, **given):
        run_id = runs.start(db)
        db.run("UPDATE runs SET started = ? WHERE id = ?", f"2026-01-{day} 07:00:00", run_id)
        for name in names:
            # one search of site B works each day, never the same one two days running
            worked = name == f"b:{int(day) % 2 + 1}"
            runs.source(db, run_id, name, 1 if worked else None, None if worked else "HTTP 503")
        runs.source(db, run_id, "mail", error="SMTPConnectError")
        runs.finish(db, run_id, common=common, shown=names.get, **given)

    for day in ("01", "02", "03", "04"):
        sweep(day)
    assert [(t, b.split(". No more")[0]) for t, b, _ in seen] == [
        ("Problem: 2 sources have failed for 3 days", "Sample Feed, Site A")
    ]


def test_a_stage_that_worked_is_not_a_source_that_was_read(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    for day in ("01", "02", "03"):
        run_id = runs.start(db)
        db.run("UPDATE runs SET started = ? WHERE id = ?", f"2026-01-{day} 07:00:00", run_id)
        runs.source(db, run_id, "Sample Feed", error="HTTP 503")
        runs.source(db, run_id, "sorting", 4)
        runs.finish(
            db,
            run_id,
            error="every feed failed",
            common=common,
            shown=lambda name: None if name == "sorting" else name,
        )
    assert [s[0] for s in seen] == ["Problem: the sweep failed"]


@pytest.mark.parametrize("status", [None, "failed"])
def test_a_shown_that_raises_does_not_break_the_run(tmp_path, monkeypatch, status):
    db, common, _, _ = failing(tmp_path, monkeypatch)
    run_id = runs.start(db)
    runs.source(db, run_id, "Steady Shop", 1)
    runs.source(db, run_id, "Sample Shop", error="HTTP 503")
    assert runs.finish(db, run_id, status, common=common, shown={}.__getitem__) == (
        status or "partial"
    )


def test_a_failed_run_a_phone_was_told_of_is_not_told_again(tmp_path, monkeypatch):
    db, common, seen, answer = failing(tmp_path, monkeypatch)
    common.push_on = True
    answer[0] = "failed: a channel refused the message"
    phone = [SimpleNamespace(status=410)]
    monkeypatch.setattr(push, "send", lambda *a, **k: phone)
    assert notify.failed(db, common, "shop down").startswith("failed")
    phone[0] = SimpleNamespace(status=200)
    assert notify.failed(db, common, "shop down").startswith("failed")
    assert notify.failed(db, common, "shop down") == "off" and len(seen) == 2


def test_a_run_that_keeps_crashing_is_told_once_then_quietly_once_a_day(tmp_path, monkeypatch):
    db, common, seen, answer = failing(tmp_path, monkeypatch)
    clock = ["2026-01-01 07:00:00"]
    monkeypatch.setattr(runs, "now", lambda: clock[0])
    answer[0] = "failed: a channel refused the message"
    assert notify.crashed(db, common, ValueError("x")).startswith("failed")
    answer[0] = "sent"

    def crash(when, error):
        clock[0] = when
        run_id = runs.start(db)
        said = notify.crashed(db, common, error)
        runs.finish(db, run_id, "failed", error=type(error).__name__)
        return said

    assert crash("2026-01-01 07:15:00", ValueError("x")) == "sent"
    assert crash("2026-01-01 07:30:00", KeyError("x")) == "off"
    assert crash("2026-01-02 00:00:00", KeyError("x")) == "sent"
    assert crash("2026-01-02 00:15:00", ValueError("x")) == "off"
    run_id = runs.start(db)
    runs.source(db, run_id, "a", 1)
    runs.finish(db, run_id)
    assert crash("2026-01-02 00:45:00", ValueError("x")) == "sent"
    first = ("Problem: the sweep crashed", "ValueError", notify.NORMAL)
    still = ("Problem: the sweep is still crashing", "KeyError", notify.QUIET)
    assert seen == [first, first, still, first]


def test_a_database_that_cannot_be_written_still_tells_of_a_crash_once(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)

    def full(*_args):
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as m:
        m.setattr(db, "put", full)
        m.setattr(db, "get", full)
        assert notify.crashed(db, common, ValueError()) == "sent"
        assert notify.crashed(db, common, ValueError()) == "off"
    with monkeypatch.context() as m:
        m.setattr(db, "put", full)
        notify.failed(db, common, "")  # the good run's clearing is kept here as well
    assert notify.crashed(db, common, ValueError()) == "sent" and len(seen) == 2
    with monkeypatch.context() as m:
        m.setattr(db, "put", full)
        notify.failed(db, common, "")
    assert notify.crashed(db, common, ValueError()) == "sent" and len(seen) == 3


def test_a_failed_run_never_quotes_a_source(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    run_id = runs.start(db)
    runs.source(db, run_id, "a", error="URLError: https://shop.example/?key=abc")
    runs.finish(db, run_id, common=common)
    assert seen[0][1].startswith("Reason: its one source failed. ")


@pytest.mark.parametrize("quiet", [True, False])
def test_a_partial_run_ends_a_streak_of_crashes(tmp_path, monkeypatch, quiet):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    notify.crashed(db, common, ValueError())
    run_id = runs.start(db)
    runs.source(db, run_id, "a", 1)
    runs.source(db, run_id, "b", error="HTTP 503")
    given, read = None if quiet else common, db.get

    def locked(key, default):
        if key.startswith("fk_crashed"):
            raise sqlite3.OperationalError("locked")
        return read(key, default)

    with monkeypatch.context() as m:
        m.setattr(db, "get", locked)  # a mark that cannot be read is cleared all the same
        assert runs.finish(db, run_id, common=given) == "partial"
    assert notify.crashed(db, common, ValueError()) == "sent"
    assert [s[0] for s in seen] == ["Problem: the sweep crashed"] * 2


def test_concurrent_failed_callers_share_one_delivery_without_locking_sqlite(tmp_path, monkeypatch):
    db, common, seen, _ = failing(tmp_path, monkeypatch)
    other = DB(db.path)
    started, release = threading.Event(), threading.Event()

    def slow(*_args):
        seen.append("attempt")
        started.set()
        assert release.wait(5)
        return "sent"

    monkeypatch.setattr(notify, "_apprise", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(notify.failed, db, common, "down")
        assert started.wait(5)
        second = pool.submit(notify.failed, other, common, "down")
        try:
            other.put("independent", True)
            assert not second.done()
        finally:
            release.set()
        assert first.result() == "sent"
        assert second.result() == "off"
    assert seen == ["attempt"]
    assert notify.failed(other, common, "") == "off"
    assert notify.failed(db, common, "down") == "sent"
    assert seen == ["attempt", "attempt"]
