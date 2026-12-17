"""Delivery receipts survive a restart. All transports are fakes."""

from types import SimpleNamespace

from fieldkit import delivery, notify, push
from fieldkit.db import DB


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
