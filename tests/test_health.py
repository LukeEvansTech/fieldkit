"""Each way a source can stop working, and the alerts that must and must not follow.

``tests/fixtures/phone/sources.json`` and ``source.json`` are the exact answers; the Swift package
decodes the same files."""

import datetime as dt
import json
import urllib.error
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import api, config, design, health, metrics, net, notify, pages, runs
from fieldkit.db import DB

FIXTURES = Path(__file__).parent / "fixtures" / "phone"
START = dt.datetime(2027, 1, 2, 7, tzinfo=dt.timezone.utc)
BROWSER = ("Ash & Co", "Beech", "Cedar", "Dell")
GOOD = {
    "listed": 40,
    "fresh": 1,
    "tried": 18,
    "sampled": 18,
    "facts": {"price": 17, "state": 18},
}


def watch(**changes):
    return health.Watch(
        **{
            "needs": lambda: {"The browser": BROWSER},
            "facts": {"price": "a price", "state": "a sale status"},
            "swings": lambda name: name.startswith("Search"),
            "items": ("advert", "adverts"),
            **changes,
        }
    )


@pytest.fixture(name="book")
def _book(tmp_path, monkeypatch):
    """One run a day. A source is given what it found, a count alone, or the fault it had."""
    for name in ("APP_APPRISE_URLS", "APPRISE_URLS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_DATA", str(tmp_path))
    data = SimpleNamespace(
        db=DB(tmp_path / "app.db", runs.SCHEMA),
        common=config.Common.load("APP"),
        watch=watch(),
        sent=[],
        answer="sent",
        day=0,
    )

    def send(_urls, title, body, *_args, **_options):
        data.sent.append((title, body))
        return data.answer

    monkeypatch.setattr(notify, "send", send)

    def run(hours=0, quiet=False, **reads):
        stamp = (START + dt.timedelta(days=data.day, hours=hours)).strftime(runs.FORMAT)
        monkeypatch.setattr(runs, "now", lambda: stamp)
        key = runs.start(data.db)
        for name, read in reads.items():
            name = {"Ash": "Ash & Co"}.get(name, name.replace("_", " "))
            if isinstance(read, str):
                health.fault(data.db, key, name, read)
                runs.source(data.db, key, name, error="ValueError: https://private.example")
            elif isinstance(read, int):
                runs.source(data.db, key, name, count=read)
            else:
                read = {**GOOD, **read}
                fresh = read.pop("fresh")
                health.note(data.db, key, name, **read)
                where = "WHERE run_id = ? AND name = ?"
                data.db.run(f"UPDATE source_reads SET fresh = ? {where}", fresh, key, name)
                runs.source(data.db, key, name, count=3, seconds=4)
        before = len(data.sent)
        common = None if quiet else data.common
        runs.finish(data.db, key, common=common, sources=data.watch)
        data.day += not hours
        return data.sent[before:]

    def look(name):
        found, _ = health.survey(data.db, data.watch, data.common.timezone)
        return next(h for h in found if h.name == name)

    data.run, data.look = run, look
    return data


def test_one_failed_day_is_shown_and_not_told(book):
    for read in ({}, {}, "refused", {}, "refused", "unreachable"):
        assert not book.run(Plain=read, Quay={})
    plain = book.look("Plain")
    assert (plain.state, plain.days, plain.text) == ("check", 2, "The site did not answer")


def test_three_failed_days_send_one_alert_until_it_recovers(book):
    book.run(Plain={}, Quay={})
    told = [book.run(Plain="refused", Quay={}) for _ in range(6)]
    assert [len(t) for t in told] == [0, 0, 1, 0, 0, 0]
    assert told[2][0] == (
        "Problem: Plain has failed for 3 days",
        "The site refused the request. Last good read: Sat 2 Jan. "
        "No more alerts about it until it has recovered.",
    )
    assert book.look("Plain").state == "down"
    assert not book.run(Plain={}, Quay={}) and book.look("Plain").state == "ok"
    assert [len(book.run(Plain="changed", Quay={})) for _ in range(3)] == [0, 0, 1]


def test_the_ledger_alone_is_enough_for_a_source_that_fails(book, monkeypatch):
    """An app that keeps no more than it did, and a failure it gave no reason for."""
    for n in range(3):
        stamp = (START + dt.timedelta(days=n)).strftime(runs.FORMAT)
        monkeypatch.setattr(runs, "now", lambda stamp=stamp: stamp)
        key = runs.start(book.db)
        runs.source(book.db, key, "Plain", error="HTTP 503 from https://private.example")
        runs.source(book.db, key, "Quay", count=2)
        runs.finish(book.db, key, common=book.common, sources=health.Watch())
    assert [title for title, _ in book.sent] == ["Problem: Plain has failed for 3 days"]
    assert book.sent[0][1].startswith(
        "The site had an error of its own. No good read in the last 90 days."
    )
    assert "private" not in book.sent[0][1]


def test_a_day_it_worked_is_not_a_failed_day(book):
    for _ in range(4):
        book.run(hours=1, Plain="refused", Quay={})
        assert not book.run(hours=2, Plain={}) and not book.run(hours=3, Plain="refused", Quay={})
        book.day += 1
    assert book.look("Plain").state == "ok"


def test_an_alert_that_reached_nobody_is_sent_again_and_a_quiet_run_sends_none(book):
    book.answer = "failed: push"
    told = [len(book.run(Plain="changed", Quay={}, quiet=n == 3)) for n in range(5)]
    assert told == [0, 0, 1, 0, 1]
    book.answer = "sent"
    assert [len(book.run(Plain="changed", Quay={})) for _ in range(2)] == [1, 0]


def test_sources_that_break_together_share_an_alert(book):
    book.run(Plain={}, Quay={}, Rye={})
    for _ in range(2):
        book.run(Plain="gone", Quay="server", Rye={})
    ((title, body),) = book.run(Plain="gone", Quay="server", Rye={})
    assert title == "Problem: 2 sources need a look"
    assert "Plain: The page it is read from has gone, for 3 days." in body
    assert "Quay: The site had an error of its own, for 3 days." in body


def test_a_shared_service_is_named_once_and_sooner(book):
    good = dict.fromkeys(("Ash", "Beech", "Cedar", "Dell", "Plain"), {})
    down = {**good, **dict.fromkeys(("Ash", "Beech", "Cedar", "Dell"), "refused")}
    book.run(**good)
    assert not book.run(**down)
    assert (book.look("Beech").state, book.look("Beech").need) == ("check", "The browser")
    ((title, body),) = book.run(**down)
    assert title == "Problem: The browser may be down"
    assert body.startswith(
        "The browser may be down. All 4 sources that need it failed, for 2 days. They are Ash & Co"
    )
    assert not any(book.run(**down) for _ in range(3))
    assert book.look("Plain").state == "ok"
    # One that stays down once the service is back has a fault of its own.
    ((title, _),) = book.run(**{**good, "Dell": "refused"})
    assert title == "Problem: Dell has failed for 6 days"


@pytest.mark.parametrize("fault,names", [("refused", 2), ("app", 4)])
def test_a_few_failures_or_our_own_do_not_blame_the_service(book, fault, names):
    good = dict.fromkeys(("Ash", "Beech", "Cedar", "Dell", "Plain"), {})
    for _ in range(2):
        assert not book.run(**{**good, **dict.fromkeys(list(good)[:names], fault)})
    assert book.look("Beech").need == ""


@pytest.mark.parametrize(
    "broken,words",
    [
        ({"listed": 15}, "It lists 15 adverts instead of about 40, for 3 days."),
        ({"skipped": 9}, "9 of the 18 adverts tried could not be read"),
        ({"cut": True}, "The read stopped early"),
        ({"facts": {"price": 0, "state": 18}}, "Most of its adverts no longer give a price"),
        ({"facts": {"price": 17, "state": 1}}, "no longer give a sale status"),
    ],
)
def test_a_read_that_succeeds_can_still_be_broken(book, broken, words):
    for _ in range(5):
        assert not book.run(Plain={})
    told = [book.run(Plain=broken) for _ in range(12)]
    assert [len(t) for t in told] == [0, 0, 1] + [0] * 9
    title, body = told[2][0]
    assert title == "Problem: Plain needs a look" and words in body and "3 days" in body
    assert book.look("Plain").state == "check"


@pytest.mark.parametrize(
    "usual,later",
    [
        ({"facts": {"price": 17, "state": 0}}, {"facts": {"price": 17, "state": 0}}),  # never says
        ({}, {"facts": {"price": 17}}),  # no longer looked for
        ({"listed": 12, "sampled": 2}, {"listed": 5, "sampled": 2, "facts": {}}),  # a small one
        ({"listed": 40}, {"listed": 22}),
        ({"skipped": 0}, {"skipped": 4}),
        ({"facts": {"price": 7, "state": 18}}, {"facts": {"price": 1, "state": 18}}),
    ],
)
def test_ordinary_changes_stay_quiet(book, usual, later):
    for _ in range(6):
        book.run(Plain=usual)
    assert not any(book.run(Plain=later) for _ in range(6))
    assert book.look("Plain").state == "ok"


def test_a_list_that_stays_short_becomes_normal(book):
    for _ in range(5):
        book.run(Plain={})
    assert sum(len(book.run(Plain={"listed": 15})) for _ in range(40)) == 1
    assert (book.look("Plain").state, book.look("Plain").usual) == ("ok", 15)


def test_too_little_history_says_nothing_is_normal(book):
    book.run(Plain={})
    book.run(Plain={"listed": 2})
    assert book.look("Plain").state == "ok" and book.look("Plain").usual is None


def test_new_entries_that_stop_are_judged_by_the_sources_own_pace(book):
    for _ in range(20):
        book.run(Plain={"fresh": 2}, Quay={"fresh": 0})
    told = [book.run(Plain={"fresh": 0}, Quay={"fresh": 0}) for _ in range(20)]
    assert [i for i, t in enumerate(told) if t] == [13]
    assert "no new adverts instead of about 14 a week, for 14 days." in told[13][0][1]
    assert book.look("Quay").state == "ok"


def test_a_count_alone_finds_a_source_that_goes_quiet(book):
    """Where the ledger counts what is new, none is the usual answer on most reads."""
    book.watch = watch(counts_new=True)
    for n in range(40):
        book.run(Busy=5, Slow=int(n % 9 == 0), Bursts=30 if n % 12 == 0 else 0)
    told = [book.run(Busy=0, Slow=0, Bursts=0) for _ in range(14)]
    assert [len(t) for t in told] == [0] * 13 + [1]
    assert "Busy" in told[13][0][0] and "given nothing instead of about 35 a week" in told[13][0][1]
    # Twice its longest wait so far, and it may yet have had nothing to give.
    assert book.look("Bursts").state == "ok"


def test_nothing_is_made_of_a_count_or_a_partial_read_the_app_did_not_explain(book):
    """Live entries, one a page, a camera that is away: only the app knows what its count means."""
    for n in range(40):
        for name, count in (("Live", 2), ("Camera", 200)):
            key = runs.start(book.db)
            stamp = (START + dt.timedelta(days=n)).strftime(runs.FORMAT)
            book.db.run("UPDATE runs SET started = ? WHERE id = ?", stamp, key)
            runs.source(book.db, key, name, count=count if n < 20 else 0, partial=True)
        book.day = n + 1
    assert not book.run(Live=0, Camera=0)
    assert {h.state for h in health.survey(book.db, book.watch, "UTC")[0]} == {"ok"}


def test_the_backlog_of_a_first_read_sets_no_pace(book):
    book.watch = watch(counts_new=True)
    for stored in (60, 90):  # more than one day's reads could store
        book.run(Plain=stored)
    for n in range(30):
        book.run(Plain=int(n % 7 == 0))
    assert not any(book.run(Plain=0) for _ in range(60))


def test_a_count_shown_is_one_reads_and_not_a_days(book):
    for _ in range(4):
        for hour in range(5):
            book.run(hours=hour + 1, Plain=5)
        book.day += 1
    assert (book.look("Plain").last.size, book.look("Plain").usual) == (5, 5)
    book.watch = watch(counts_new=True)
    assert book.look("Plain").usual == 25


def test_days_it_failed_do_not_lengthen_what_came_after(book):
    for read in ({}, {}, {}, "refused", "refused"):
        book.run(Plain=read, Quay={})
    assert not book.run(Plain={"cut": True}, Quay={})
    assert book.look("Plain").days == 1


def test_a_search_is_only_judged_for_finding_nothing(book):
    for a in (700, 107, 41, 32, 191):
        reads = {"Search_big": a, "Search_empty": 0}
        assert not book.run(**{n: {"listed": v, "fresh": None} for n, v in reads.items()})
    none = {"listed": 0, "fresh": None, "tried": 0, "sampled": 0, "facts": {}}
    told = [book.run(Search_big=none, Search_empty=none) for _ in range(3)]
    assert [len(t) for t in told] == [0, 0, 1]
    assert "The search found no adverts instead of about 107, for 3 days." in told[2][0][1]
    assert book.look("Search empty").state == "ok"


def test_a_source_no_run_tries_is_retired_unless_the_app_names_it(book):
    book.run(Plain={}, Quay={})
    for _ in range(7):
        book.run(Quay={})
    assert [h.name for h in health.survey(book.db, book.watch, "UTC")[0]] == ["Quay"]
    book.watch = watch(names=lambda: ["Plain", "Later"])
    found = {h.name: h.state for h in health.survey(book.db, book.watch, "UTC")[0]}
    assert found == {"Plain": "ok", "Later": "new"}


def test_rows_shown_under_one_name_are_one_source(book):
    book.watch = watch(shown=lambda raw: None if raw == "stage" else raw.split(" ")[0])
    for _ in range(4):
        assert not book.run(Shop_one="refused", Shop_two={}, stage="refused")
    assert [(h.name, h.state) for h in health.survey(book.db, book.watch, "UTC")[0]] == [
        ("Shop", "ok")
    ]


def test_days_a_fact_was_not_looked_for_are_not_days_without_it(book):
    for _ in range(6):
        book.run(Plain={})
    told = [book.run(Plain={"sampled": 100, "facts": {"state": 100}}) for _ in range(4)]
    assert not any(told) and book.look("Plain").state == "ok"
    _, days, _ = health.find(book.db, book.watch, "UTC", "plain")
    assert health.shares(book.watch, [d for d, _ in days])[0] == ("a price", 94)


def test_one_large_bad_read_is_one_bad_day(book):
    for _ in range(6):
        book.run(Plain={})
    bad = {"sampled": 300, "facts": {"price": 0, "state": 300}}
    assert [len(book.run(Plain=bad)) for _ in range(4)] == [0, 0, 1, 0]


def test_searches_shown_as_one_source_are_counted_together(book):
    book.watch = watch(shown=lambda raw: raw.split(" ")[0], swings=lambda _name: False)
    both = {"Shop_one": {"listed": 30}, "Shop_two": {"listed": 20}}
    for _ in range(4):
        book.run(**both)
    assert (book.look("Shop").last.listed, book.look("Shop").last.tried) == (50, 36)
    # one of them failing does not make the other's list a shorter one
    assert not any(book.run(**{**both, "Shop_one": "refused"}) for _ in range(4))
    assert book.look("Shop").state == "ok" and book.look("Shop").last.listed is None
    # nor one that does not say how long its list is, or that notes nothing at all
    for silent in ({"listed": None}, 5):
        assert not any(book.run(**{**both, "Shop_one": silent}) for _ in range(4))
        assert book.look("Shop").state == "ok" and book.look("Shop").last.listed is None
    told = [book.run(Shop_one={"listed": 0}, Shop_two={"listed": 20}) for _ in range(3)]
    assert "It lists 20 adverts instead of about 50" in told[2][0][1]


def test_searches_that_look_for_different_facts_are_not_mixed(book):
    book.watch = watch(shown=lambda raw: raw.split(" ")[0])
    prices = {"facts": {"price": 18}}
    for _ in range(6):
        book.run(Shop_one=prices)
    for _ in range(4):
        assert not book.run(Shop_one=prices, Shop_two={"sampled": 300, "facts": {}})
    _, days, _ = health.find(book.db, book.watch, "UTC", "shop")
    assert health.shares(book.watch, [d for d, _ in days]) == [("a price", 100)]


def test_names_that_differ_only_in_marks_have_a_page_each(book):
    book.run(**{"Ash + Co": 1, "Ash": 2, "日本": 3})
    found = {h.name: h.key for h in health.survey(book.db, book.watch, "UTC")[0]}
    assert len(set(found.values())) == 3 and all(k.isascii() for k in found.values())
    for name, key in found.items():
        assert health.find(book.db, book.watch, "UTC", key)[0].name == name


def test_names_kept_in_the_database_are_read_afresh(book):
    titles = {"7": "Old name"}
    book.watch = watch(naming=lambda: dict(titles).get)
    run = {"7": "refused", "left": "refused"}
    for _ in range(2):
        book.run(**run)
    titles["7"] = "New name"
    key = runs.start(book.db)
    runs.source(book.db, key, "7", error="x")
    runs.source(book.db, key, "8", count=1)
    titles["8"] = "Other"
    runs.finish(book.db, key, common=book.common, sources=book.watch)
    assert [h.name for h in health.survey(book.db, book.watch, "UTC")[0]] == ["New name", "Other"]
    titles["7"] = "Newer name"  # between two runs, with the page already drawn once
    found = health.survey(book.db, book.watch, "UTC")[0]
    assert found[0].name == "Newer name"
    assert health.find(book.db, book.watch, "UTC", found[0].key)[1]


def test_what_the_older_alert_told_is_not_told_again(book):
    for _ in range(3):
        book.run(Plain="refused", Quay={}, quiet=True)
    book.db.run("DELETE FROM kv")
    book.db.put("fk_failing_told:run_sources", {"Plain": runs.now()})
    assert not book.run(Plain="refused", Quay={})


def test_a_run_that_read_nothing_has_only_its_own_alert(book):
    told = [book.run(Plain="refused") for _ in range(4)]
    assert [t[0][0] for t in told if t] == ["Problem: the sweep failed"]


@pytest.mark.parametrize("seen", ["quiet", "crashed"])
def test_a_recovery_nobody_was_told_of_still_ends_the_trouble(book, seen):
    for _ in range(3):
        book.run(Plain="refused", Quay={})
    assert len(book.sent) == 1
    if seen == "quiet":
        book.run(Plain={}, Quay={}, quiet=True)
    else:  # the source was read, and the run never got to its end
        stamp = (START + dt.timedelta(days=book.day)).strftime(runs.FORMAT)
        key = book.db.run("INSERT INTO runs (started, status) VALUES (?, 'interrupted')", stamp)
        runs.source(book.db, key, "Plain", count=3)
        book.day += 1
    assert [len(book.run(Plain="refused", Quay={})) for _ in range(4)] == [0, 0, 1, 0]


def test_a_source_nobody_tried_for_a_while_has_not_recovered(book):
    """A camera fails, is away for over a week, and comes back still failing."""
    for _ in range(3):
        book.run(Plain="refused", Quay={})
    for _ in range(health.LATELY + 2):
        book.run(Quay={})
    assert [h.name for h in health.survey(book.db, book.watch, "UTC")[0]] == ["Quay"]
    assert not any(book.run(Plain="refused", Quay={}) for _ in range(4))
    book.run(Plain={}, Quay={})
    assert [len(book.run(Plain="refused", Quay={})) for _ in range(3)] == [0, 0, 1]


def test_trouble_older_than_the_history_is_not_told_again(book):
    book.run(Plain={}, Quay={})
    assert sum(len(book.run(Plain="refused", Quay={})) for _ in range(health.HISTORY + 20)) == 1


@pytest.mark.parametrize("then", [{"fresh": 0}, {"facts": {"price": 0, "state": 18}}])
def test_what_stopped_long_ago_has_not_come_back(book, then):
    """What was normal before it is no longer in the history by then."""
    for _ in range(20):
        book.run(Plain={"fresh": 2})
    told = sum(len(book.run(Plain={"fresh": 2, **then})) for _ in range(health.HISTORY + 30))
    assert told == 1 and book.look("Plain").state == "check"
    assert book.look("Plain").days == health.HISTORY + 30
    book.run(Plain="refused", Quay={})  # a failed day in between is not a recovery
    book.run(Plain={"fresh": 2, **then})
    assert book.look("Plain").state == "check"
    for _ in range(3):
        assert not book.run(Plain={"fresh": 2})
    assert book.look("Plain").state == "ok" and not book.db.get("fk_sources_gone:run_sources", 0)


def test_a_failed_day_does_not_start_an_old_loss_again(book):
    none = {"facts": {"price": 0, "state": 18}}
    for _ in range(6):
        book.run(Plain={}, Quay={})
    told = [book.run(Plain=read, Quay={}) for read in [none] * 4 + ["refused", none, none]]
    assert [len(t) for t in told] == [0, 0, 1, 0, 0, 0, 0]


def test_each_of_several_losses_is_remembered(book):
    for _ in range(6):
        book.run(Plain={})
    for _ in range(health.HISTORY + 14):
        book.run(Plain={"facts": {"price": 0, "state": 0}})
    assert not book.run(Plain={"facts": {"price": 18, "state": 0}})
    plain = book.look("Plain")
    assert plain.state == "check" and "a sale status" in plain.text
    book.run(Plain={})
    assert book.look("Plain").state == "ok"


def test_days_it_was_read_badly_are_not_days_it_failed(book):
    for read in ({}, {}, {}, {"cut": True}, {"cut": True}):
        book.run(Plain=read, Quay={})
    assert not book.run(Plain="refused", Quay={})
    plain = book.look("Plain")
    assert (plain.state, plain.days, plain.failed) == ("check", 1, True)


def test_every_read_of_a_day_counts_what_was_new(book):
    for _ in range(20):
        book.run(Plain={"fresh": 2})
    for _ in range(16):  # all of it in the morning
        book.run(hours=1, Plain={"fresh": 2})
        assert not book.run(hours=9, Plain={"fresh": 0})
        book.day += 1
    assert book.look("Plain").state == "ok"


@pytest.mark.parametrize(
    "later",
    [
        {"cut": True},
        {"listed": 12},
        {"skipped": 12},
        {"facts": {"price": 2, "state": 2}},
        "refused",
    ],
)
def test_a_days_last_read_does_not_speak_for_all_of_them(book, later):
    for _ in range(6):
        book.run(Plain={})
    for _ in range(5):
        book.run(hours=1, Plain={}, Quay={})
        assert not book.run(hours=9, Plain=later, Quay={})
        book.day += 1
        assert book.look("Plain").state == "ok"


def test_a_source_no_longer_read_blames_no_service(book):
    down = dict.fromkeys(("Beech", "Cedar", "Dell"), "refused")
    for _ in range(2):
        book.run(**down, Plain={}, quiet=True)
    for _ in range(health.LATELY):
        book.run(Plain={}, quiet=True)
    assert not book.run(Plain={})
    assert not health.survey(book.db, book.watch, "UTC")[1]


def test_a_ledger_under_a_prefix_or_from_before_the_table(tmp_path):
    book = runs.Ledger("draft_")
    db = DB(tmp_path / "app.db", book.schema)
    key = book.start(db)
    book.source(db, key, "Plain", count=1)
    health.note(db, key, "Plain", listed=9, links=["a", "b"], ledger=book)
    assert health.survey(db, health.Watch(ledger=book), "UTC")[0][0].last.listed == 9
    db.run("DROP TABLE draft_source_reads")
    found = health.history(db, health.Watch(ledger=book), "UTC")
    assert found["Plain"][0].listed is None and found["Plain"][0].items == 1


def test_a_note_that_cannot_be_kept_never_costs_the_run(tmp_path, caplog):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    db.run("DROP TABLE source_reads")
    key = runs.start(db)
    health.note(db, key, "Plain", listed=3, links=["https://private.example"])
    health.fault(db, key, "Quay", ValueError("https://private.example"))
    health.note(db, key, "Rye", links=[object()])  # not what it takes
    runs.source(db, key, "Plain", count=3)
    assert health.survey(db, health.Watch(), "UTC")[0][0].state == "ok"
    assert caplog.text.count("not noted") == 3 and "private" not in caplog.text


def test_new_entries_are_counted_by_fingerprint(tmp_path):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    for run, links in enumerate((["a", "b"], ["b", "c", "d"], [], ["b", "c", "d"]), 1):
        health.note(db, run, "Plain", links=[f"https://shop.example/{x}" for x in links])
    rows = db.all("SELECT fresh FROM source_reads ORDER BY run_id")
    assert [r["fresh"] for r in rows] == [None, 2, 0, 0]
    assert "shop.example" not in str([tuple(r) for r in db.all("SELECT * FROM kv")])


@pytest.mark.parametrize(
    "said,words",
    [
        ("HTTP 403", "The site refused the request"),
        ("TimeoutError", "The site did not answer"),
        ("URLError: https://private.example", "The site did not answer"),
        ("no listings", "It could not be read"),
        ("not HTTP 403", "It could not be read"),
    ],
)
def test_the_start_of_a_ledgers_error_is_enough(tmp_path, said, words):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    runs.source(db, runs.start(db), "Plain", error=said)
    assert health.survey(db, health.Watch(), "UTC")[0][0].text == words


def error(cls, **values):
    exc = cls("https://user:secret@private.example")
    for name, value in values.items():
        setattr(exc, name, value)
    return exc


@pytest.mark.parametrize(
    "exc,code",
    [
        (error(ValueError, fault="refused"), "refused"),
        (error(net.StatusError, status=403), "refused"),
        (error(net.StatusError, status=404), "gone"),
        (error(net.GaveUp, status=502), "server"),
        (error(net.GaveUp), "unreachable"),
        (urllib.error.HTTPError("https://x.example", 429, "", Message(), None), "refused"),
        (TimeoutError("x"), "unreachable"),
        (KeyError("x"), "changed"),
        (RuntimeError("x"), "app"),
    ],
)
def test_faults_are_codes_and_never_the_providers_words(exc, code):
    assert health.kind(exc) == code and code in health.FAULTS


@pytest.fixture(name="client")
def _client(book, tmp_path):
    (tmp_path / "templates").mkdir()
    tpl = Jinja2Templates(directory=tmp_path / "templates")
    app = FastAPI()
    design.mount(app)
    pages.register(tpl.env, "okimono", [("runs", "Runs", "/runs")])
    pages.errors(app, tpl)
    pages.runs_page(app, tpl, db=book.db, sources=book.watch, context=lambda _r: {"nav": "runs"})
    metrics.mount(app, "app", "1", lambda: 1, db=book.db, sources=book.watch)
    api.mount(app, name="app", version="1", db=book.db, common=book.common, sources=book.watch)
    return TestClient(app)


def test_every_surface_says_the_same(book, client):
    for n in range(5):
        book.run(Plain="changed" if n > 1 else {}, Quay={}, Ash={"listed": 15} if n > 3 else {})
    runs_page = client.get("/runs").text
    assert "1 not working" in runs_page and "1 to look at" in runs_page
    page = client.get("/runs/sources").text
    assert page.index("Plain") < page.index("Ash &amp; Co") < page.index("Quay")
    assert "The site has changed and can no longer be read, for 3 days." in page
    one = client.get("/runs/sources/ash-co").text
    assert "It lists 15 adverts instead of about 40 at the last read." in one
    assert "The browser" in one and "94% of the adverts read" in one
    assert client.get("/runs/sources/nobody").status_code == 404
    text = client.get("/metrics").text
    assert 'fieldkit_source_state{source="Plain",state="down"} 1' in text
    assert 'fieldkit_source_wrong_days{source="Plain"} 3' in text
    assert 'fieldkit_source_latest_items{source="Quay"} 40' in text
    assert 'fieldkit_source_latest_items{source="Plain"}' not in text
    assert client.get("/api/v1/source-health/nobody").json() == {
        "error": "No run reads this source now."
    }
    for name, path in (
        ("sources", "/api/v1/source-health"),
        ("source", "/api/v1/source-health/ash-co"),
    ):
        assert client.get(path).json() == json.loads((FIXTURES / f"{name}.json").read_text())


def test_an_app_that_only_counts_has_pages_too(book, client):
    assert "No sources yet" in client.get("/runs/sources").text
    assert client.get("/api/v1/source-health").json()["title"] == "None read yet"
    for n in range(4):
        book.run(Plain=n + 1, Quay=0)
    page = client.get("/runs/sources").text
    assert ">Latest</th>" in page and "Last new one" not in page
    one = client.get("/runs/sources/plain").text
    assert "Normally" in one and "Not readable" not in one and "Gives" not in one
    assert client.get("/api/v1/source-health").json()["title"] == "All working"


def test_an_app_without_a_watch_has_none_of_it(tmp_path, book):
    tpl = Jinja2Templates(directory=tmp_path)
    app = FastAPI()
    pages.register(tpl.env, "okimono", [("runs", "Runs", "/runs")])
    pages.runs_page(app, tpl, db=book.db)
    metrics.mount(app, "app", "1", lambda: 1, db=book.db)
    api.mount(app, name="app", version="1", db=book.db)
    client = TestClient(app)
    assert "See each source" not in client.get("/runs").text
    assert client.get("/runs/sources").status_code == 404
    assert client.get("/api/v1/source-health").status_code == 404
    assert "fieldkit_source_state" not in client.get("/metrics").text


def test_a_ledger_that_cannot_be_judged_costs_only_its_own_part(book, client, monkeypatch, caplog):
    book.run(Plain=1)

    def broken(*_args):
        raise RuntimeError("https://private.example")

    monkeypatch.setattr(health, "survey", broken)
    assert "could not be read" in client.get("/runs").text
    assert "fieldkit_run_last_sources" in client.get("/metrics").text
    book.run(Plain=1)
    assert book.db.one("SELECT status FROM runs ORDER BY id DESC")["status"] == "success"
    assert "RuntimeError" in caplog.text and "private.example" not in caplog.text


def test_the_answer_is_kept_until_the_ledger_changes(book, monkeypatch):
    book.run(Plain=1)
    book.look("Plain")
    asked = []
    real = health.history
    monkeypatch.setattr(health, "history", lambda *a: (asked.append(1), real(*a))[1])
    assert book.look("Plain").state == "ok" and not asked
    book.run(Plain="refused", Quay=1)
    assert book.look("Plain").state == "check" and asked
