"""Delivery receipts survive a restart. All transports are fakes."""

from types import SimpleNamespace

import pytest
from fieldkit import delivery, notify, push, runs
from fieldkit.db import DB, fingerprint


def test_retry_only_the_missing_channel_after_restart(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="one://private,two://private", push_on=True)
    calls = []

    def channel(url, *_args):
        calls.append(url)
        if url.startswith("one") and calls.count(url) == 1:
            return "failed: a channel refused the message"
        return "sent"

    def phone(*_args, **_kwargs):
        calls.append("phone")
        return [SimpleNamespace(status=200)]

    monkeypatch.setattr(notify, "_apprise", channel)
    monkeypatch.setattr(push, "send", phone)
    first = delivery.deliver(db, common, "item-1", "Title", "Body")
    assert first.channels == ("failed", "sent") and first.phone == "sent"
    assert first.required == "failed"
    for _ in range(2):
        assert delivery.deliver(DB(db.path), common, "item-1", "Title", "Body").required == "sent"
    assert calls == ["one://private", "two://private", "phone", "one://private"]
    assert notify.history(db, 10)[1] == 2
    assert "private" not in str([tuple(r) for r in db.all("SELECT * FROM kv")])
    delivery.deliver(db, common, "item-2", "Title", "Body")
    assert calls.count("phone") == 2


def test_retry_phone_failure_but_never_guess_about_an_unanswered_call(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="one://private", push_on=True)
    calls = []
    statuses = iter([503, 200, 0])

    def phone(*_args, **_kwargs):
        return [SimpleNamespace(status=next(statuses), reason="ReadTimeout")]

    monkeypatch.setattr(notify, "_apprise", lambda *_: calls.append("channel") or "sent")
    monkeypatch.setattr(push, "send", phone)
    first = delivery.deliver(db, common, "event", "Title", "Body")
    assert first.required == "sent" and first.phone == "failed"
    assert delivery.deliver(db, common, "event", "Title", "Body").phone == "sent"
    assert calls == ["channel"]
    common.apprise_urls = ""
    for _ in range(2):
        assert delivery.deliver(db, common, "new", "Title", "Body").required == "unknown"
    assert notify.history(db, 10)[1] == 3


def test_total_refusal_remains_retryable_and_a_distinct_event_can_send(tmp_path, monkeypatch):
    db = DB(tmp_path / "alerts.db")
    common = SimpleNamespace(apprise_urls="test://one", push_on=True)
    answers = iter(["failed: a channel refused the message", "sent"])
    phones = iter([503, 200])
    monkeypatch.setattr(notify, "_apprise", lambda *_: next(answers))
    monkeypatch.setattr(push, "send", lambda *_a, **_kw: [SimpleNamespace(status=next(phones))])
    assert delivery.deliver(db, common, "same", "Title", "Body").required == "failed"
    assert delivery.deliver(db, common, "same", "Title", "Body").required == "sent"
    assert [row["status"] for row in notify.history(db, 10)[0]] == ["sent", "failed"]


def test_partial_channels_and_failed_retry_do_not_claim_success(tmp_path, monkeypatch):
    db = DB(tmp_path / "alerts.db")
    common = SimpleNamespace(apprise_urls="test://one,test://two", push_on=False)
    refused = "failed: a channel refused the message"
    answers = iter(["sent", refused, refused, "sent"])
    monkeypatch.setattr(notify, "_apprise", lambda *_: next(answers))
    for status in ["failed", "failed", "sent"]:
        assert delivery.deliver(db, common, "same", "Title", "Body").required == status
    assert [r["status"] for r in notify.history(db, 10)[0]] == ["sent", "failed", "failed"]


def test_phone_rejected_before_transmission_can_retry(tmp_path, monkeypatch):
    db = DB(tmp_path / "alerts.db")
    common = SimpleNamespace(apprise_urls="", push_on=True)
    answers = iter(
        [
            push.Result("device", 0, "PayloadTooLarge"),
            push.Result("device", 0, "OutOfTime"),
            push.Result("device", 200, ""),
        ]
    )
    monkeypatch.setattr(push, "send", lambda *_a, **_kw: [next(answers)])
    for status in ["failed", "failed", "sent", "sent"]:
        assert delivery.deliver(db, common, "same", "Title", "Body").required == status
    assert notify.history(db, 10)[1] == 3


def test_a_broken_phone_preserves_accepted_channels_and_history(tmp_path, monkeypatch):
    db = DB(tmp_path / "alerts.db")
    common = SimpleNamespace(apprise_urls="test://one", push_on=True)
    calls = []

    def broken(*_args, **_kwargs):
        calls.append("phone")
        raise RuntimeError("private")

    monkeypatch.setattr(notify, "_apprise", lambda *_: calls.append("channel") or "sent")
    monkeypatch.setattr(push, "send", broken)
    for _ in range(2):
        result = delivery.deliver(db, common, "same", "Title", "Body")
        assert result.required == "sent" and result.phone == "unknown"
    assert calls == ["channel", "phone"]
    assert [r["status"] for r in notify.history(db, 10)[0]] == ["sent"]


def _receipts(db):
    return db.one("SELECT COUNT(*) n FROM kv WHERE key LIKE 'fk_delivery:%'")["n"]


def test_retire_only_what_cannot_replay_and_keep_the_rest_after_restart(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one", push_on=False)
    calls = []
    answers = {"failed": "failed: a channel refused the message", "unknown": "failed: ReadTimeout"}

    def channel(_url, title, *_args):
        calls.append(title)
        return answers.get(title, "sent")

    monkeypatch.setattr(notify, "_apprise", channel)
    done = [f"done-{n}" for n in range(40)]
    for event in [*done, "replayable", "failed", "unknown"]:
        delivery.deliver(db, common, event, event, "Body")
    db.put("app-key", "kept")

    assert delivery.retire(db, done) == (40, ())

    db = DB(db.path)
    assert _receipts(db) == 3 and db.get("app-key", None) == "kept"
    calls.clear()
    answers.clear()
    results = [
        delivery.deliver(db, common, event, event, "Body").required
        for event in ["replayable", "failed", "failed", "unknown"]
    ]
    assert results == ["sent", "sent", "sent", "unknown"]
    assert calls == ["failed"]  # retried once; the others were not sent again
    # The app's guarantee: a retired event that does replay is delivered again.
    delivery.deliver(db, common, done[0], done[0], "Body")
    assert calls == ["failed", done[0]]


def test_naming_an_unfinished_event_does_not_retire_it(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one,test://two", push_on=False)
    refused = "failed: a channel refused the message"
    answers = {"failed": refused, "unknown": "failed: ReadTimeout"}
    monkeypatch.setattr(
        notify,
        "_apprise",
        lambda url, title, *_: answers.get(title, "sent") if url.endswith("two") else "sent",
    )
    for event in ["unknown", "done", "failed"]:
        delivery.deliver(db, common, event, event, "Body")
    named = ["unknown", "done", "never-seen", "failed", "done"]
    assert delivery.retire(db, iter(named)) == (1, ("unknown", "failed"))
    assert delivery.retire(db, named) == (0, ("unknown", "failed"))
    assert _receipts(db) == 2


def test_a_delivery_cut_off_between_two_paths_is_not_retired(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one,test://two", push_on=True)
    calls = []

    def channel(url, *_args):
        calls.append(url)
        if len(calls) == 1:
            put = db.put

            def died(key, value):
                put(key, value)
                raise KeyboardInterrupt

            monkeypatch.setattr(db, "put", died)  # dies once the first acceptance is stored
        return "sent"

    monkeypatch.setattr(notify, "_apprise", channel)
    monkeypatch.setattr(push, "send", lambda *_a, **_kw: [SimpleNamespace(status=200)])
    with pytest.raises(KeyboardInterrupt):
        delivery.deliver(db, common, "event", "Title", "Body")
    db = DB(db.path)
    assert delivery.retire(db, ["event"]) == (0, ("event",))
    assert delivery.deliver(db, common, "event", "Title", "Body") == (("sent", "sent"), "sent")
    assert calls == ["test://one", "test://two"]
    assert delivery.retire(db, ["event"]) == (1, ())


def test_an_event_with_no_phone_to_send_to_can_be_retired(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db", push.SCHEMA)
    common = SimpleNamespace(apprise_urls="test://one", push_on=True)
    monkeypatch.setattr(notify, "_apprise", lambda *_: "sent")
    monkeypatch.setattr(push, "send", lambda *_a, **_kw: [])
    assert delivery.deliver(db, common, "event", "Title", "Body").phone == "off"
    assert delivery.retire(db, ["event"]) == (1, ())


def test_retire_keeps_a_finished_event_while_its_lock_is_held_and_does_not_wait(
    tmp_path, monkeypatch
):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one", push_on=False)
    monkeypatch.setattr(notify, "_apprise", lambda *_: "sent")
    assert delivery.deliver(db, common, "event", "Title", "Body").required == "sent"
    slept = []  # a clock that only sleeping moves, so a busy machine cannot fail this
    clock = SimpleNamespace(monotonic=lambda: sum(slept), sleep=slept.append)
    with runs.only(db, name="delivery-" + fingerprint("event")[:2]) as mine:
        assert mine
        monkeypatch.setattr(runs, "time", clock)
        assert delivery.retire(db, ["event"]) == (0, ("event",))
    assert sum(slept) <= 0.1  # only's one second try, never a wait
    assert delivery.retire(db, ["event"]) == (1, ())


def test_events_that_share_a_lock_keep_their_own_receipts(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one", push_on=False)
    lock = fingerprint("event")[:2]
    names = (f"other-{n}" for n in range(100_000))
    other, absent = [e for e, _ in zip((n for n in names if fingerprint(n)[:2] == lock), "ab")]
    calls = []
    during = []

    def channel(_url, title, *_args):
        calls.append(title)
        during.append(delivery.retire(db, [absent]))
        return "sent"

    monkeypatch.setattr(notify, "_apprise", channel)
    for event in ["event", other]:
        delivery.deliver(db, common, event, event, "Body")
    assert during == [(0, (absent,))] * 2  # not checked: it has no receipt
    assert delivery.retire(db, ["event", absent]) == (1, ())
    assert delivery.deliver(db, common, other, other, "Body").required == "sent"
    assert calls == ["event", other]


def test_a_replaced_channel_that_failed_keeps_the_receipt(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://old", push_on=False)
    answers = {"test://old": "failed: a channel refused the message"}
    monkeypatch.setattr(notify, "_apprise", lambda url, *_: answers.get(url, "sent"))
    assert delivery.deliver(db, common, "event", "Title", "Body").required == "failed"
    common.apprise_urls = "test://new"
    assert delivery.deliver(db, common, "event", "Title", "Body").required == "sent"
    assert delivery.retire(db, ["event"]) == (0, ("event",))
    # Only the old channel, configured again and accepting, clears it.
    common.apprise_urls = "test://old"
    answers.clear()
    assert delivery.deliver(db, common, "event", "Title", "Body").required == "sent"
    assert delivery.retire(db, ["event"]) == (1, ())


def test_receipts_of_an_earlier_version(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one,test://two", push_on=False)
    one, two = fingerprint("test://one"), fingerprint("test://two")
    old = {
        "done": {one: "sent", two: "sent"},
        "failed": {one: "sent", two: "failed"},
        "cut": {one: "sent"},  # stopped before the second path, which it does not name
    }
    for event, records in old.items():
        db.put("fk_delivery:" + fingerprint(event), records)
    calls = []
    monkeypatch.setattr(notify, "_apprise", lambda url, *_: calls.append(url) or "sent")
    assert delivery.retire(db, ["done", "failed"]) == (1, ("failed",))
    for event in ["failed", "cut"]:
        assert delivery.deliver(db, common, event, "Title", "Body").required == "sent"
    assert calls == ["test://two"] * 2
    assert delivery.retire(db, list(old)) == (2, ())


def test_retire_bounds_each_lock_and_transaction(tmp_path, monkeypatch):
    db = DB(tmp_path / "app.db")
    monkeypatch.setattr(delivery, "_lock", lambda _key: "delivery-00")
    events = [f"event-{n}" for n in range(250)]
    with db.tx() as c:
        c.executemany(
            "INSERT INTO kv VALUES (?, ?)",
            [("fk_delivery:" + fingerprint(e), '{"phone": "sent"}') for e in events],
        )
    held = []
    opened = []
    only = runs.only
    tx = db.tx
    monkeypatch.setattr(runs, "only", lambda *a, **kw: held.append(kw["name"]) or only(*a, **kw))
    monkeypatch.setattr(db, "tx", lambda: opened.append(len(held)) or tx())
    assert delivery.retire(db, events) == (250, ())
    assert held == ["delivery-00"] * 3 and opened == [1, 2, 3]  # 100, 100 and 50


def test_retire_refuses_one_string_and_an_empty_key(tmp_path):
    db = DB(tmp_path / "app.db")
    with pytest.raises(TypeError):
        delivery.retire(db, "event")
    with pytest.raises(ValueError):
        delivery.retire(db, ["event", ""])
    assert delivery.retire(db, []) == (0, ())


def _unfinished(tmp_path, monkeypatch):
    """One event whose second channel failed, one where it never answered, and one fully sent."""
    db = DB(tmp_path / "app.db")
    common = SimpleNamespace(apprise_urls="test://one,test://two", push_on=False)
    answers = {"failed": "failed: a channel refused the message", "unknown": "failed: ReadTimeout"}
    calls = []

    def channel(url, title, *_args):
        calls.append((title, url))
        return answers.get(title, "sent") if url.endswith("two") else "sent"

    monkeypatch.setattr(notify, "_apprise", channel)
    states = [
        delivery.deliver(db, common, event, event, "Body").channels[1]
        for event in ["failed", "unknown", "sent"]
    ]
    assert states == ["failed", "unknown", "sent"]
    return db, common, answers, calls


def test_abandon_removes_a_receipt_whatever_state_its_paths_are_in(tmp_path, monkeypatch):
    db, *_ = _unfinished(tmp_path, monkeypatch)
    db.put("fk_delivery:" + fingerprint("cut"), {"one": "sent", "two": "pending"})
    db.put("fk_delivery:" + fingerprint("off"), {"phone": "off"})
    db.put("app-key", "kept")
    unsettled = ("failed", "unknown", "cut")
    assert delivery.retire(db, unsettled) == (0, unsettled)
    named = ["sent", "never-seen", "off", *unsettled, "failed"]
    assert delivery.abandon(db, iter(named)) == (5, ())
    assert _receipts(db) == 0 and db.get("app-key", None) == "kept"
    assert delivery.abandon(db, named) == (0, ())


def test_an_abandoned_event_delivered_again_is_sent_on_every_path(tmp_path, monkeypatch):
    db, common, answers, calls = _unfinished(tmp_path, monkeypatch)
    answers.clear()
    calls.clear()
    events = ["failed", "unknown", "sent"]
    assert delivery.abandon(db, events) == (3, ())
    for event in events:
        assert delivery.deliver(db, common, event, event, "Body").channels == ("sent", "sent")
    assert calls == [(event, url) for event in events for url in ["test://one", "test://two"]]


def test_abandon_keeps_an_event_while_its_lock_is_held_and_does_not_wait(tmp_path, monkeypatch):
    db, *_ = _unfinished(tmp_path, monkeypatch)
    slept = []  # a clock that only sleeping moves, so a busy machine cannot fail this
    clock = SimpleNamespace(monotonic=lambda: sum(slept), sleep=slept.append)
    with runs.only(db, name="delivery-" + fingerprint("failed")[:2]) as mine:
        assert mine
        monkeypatch.setattr(runs, "time", clock)
        assert delivery.abandon(db, ["failed", "unknown"]) == (1, ("failed",))
    assert sum(slept) <= 0.1  # only's one second try, never a wait
    assert db.get("fk_delivery:" + fingerprint("failed"), None)
    assert delivery.abandon(db, ["failed"]) == (1, ())


def test_abandoning_some_events_leaves_retry_and_suppression_for_the_rest(tmp_path, monkeypatch):
    db, common, answers, calls = _unfinished(tmp_path, monkeypatch)
    answers["given-up"] = answers["failed"]
    done = [f"done-{n}" for n in range(40)]
    for event in [*done, "given-up"]:
        delivery.deliver(db, common, event, event, "Body")
    assert delivery.abandon(db, [*done[:30], "given-up"]) == (31, ())

    db = DB(db.path)
    assert _receipts(db) == 13  # ten done, and the failed, unknown and sent ones
    calls.clear()
    answers.clear()
    rest = [*done[30:], "sent", "failed", "failed", "unknown"]
    results = [delivery.deliver(db, common, event, event, "Body").required for event in rest]
    assert results == ["sent"] * 13 + ["unknown"]
    assert calls == [("failed", "test://two")]  # retried once; nothing else was sent again


def test_abandon_refuses_one_string_and_an_empty_key(tmp_path):
    db = DB(tmp_path / "app.db")
    db.put("fk_delivery:" + fingerprint("event"), {"phone": "failed"})
    with pytest.raises(TypeError):
        delivery.abandon(db, "event")
    with pytest.raises(ValueError):
        delivery.abandon(db, ["event", ""])
    assert _receipts(db) == 1
    assert delivery.abandon(db, []) == (0, ())
