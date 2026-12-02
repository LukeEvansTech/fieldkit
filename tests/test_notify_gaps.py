"""notify.send says why a channel refused, without any part of its URL."""

import logging
import os
import sys
import types

from fieldkit import notify


def _fake_apprise(monkeypatch, says, result=False, add=True):
    class Fake:
        def add(self, url):  # pylint: disable=unused-argument
            return add

        def notify(self, title, body):  # pylint: disable=unused-argument
            for level, line in says:
                logging.getLogger("apprise").log(level, line)
            return result

    monkeypatch.setitem(sys.modules, "apprise", types.SimpleNamespace(Apprise=Fake))


def _secrets():
    return {n: n[0] + os.urandom(8).hex() for n in ("user", "token", "query", "path")}


def test_the_providers_words_come_back_and_no_part_of_the_url_does(monkeypatch, caplog):
    v = _secrets()
    url = f"svc://{v['user']}:{v['token']}@host.test/{v['path']}?key={v['query']}"
    says = [
        (
            logging.WARNING,
            f"Failed to send to {url}: Bad Request - bad {v['token']} for {v['user']}, error=400.",
        ),
        (logging.DEBUG, f"payload {v['query']}"),
    ]
    _fake_apprise(monkeypatch, says)
    with caplog.at_level("DEBUG"):
        res = notify.send(url, "t", "b")
    assert res.startswith("failed: a channel refused the message")
    assert "Bad Request" in res and "error=400" in res
    for secret in (*v.values(), url, "svc://"):
        assert secret not in res and secret not in caplog.text


def test_a_url_in_the_providers_text_is_replaced_even_if_not_configured(monkeypatch):
    _fake_apprise(monkeypatch, [(logging.ERROR, "see https://api.example.test/x?k=abc123 now")])
    res = notify.send("svc://aaa@bbb", "t", "b")
    assert "api.example.test" not in res and "abc123" not in res and "[url]" in res


def test_without_a_reason_the_old_text_and_the_other_results_are_unchanged(monkeypatch):
    _fake_apprise(monkeypatch, [])
    assert notify.send("svc://a@b", "t", "b") == "failed: a channel refused the message"
    _fake_apprise(monkeypatch, [], result=True)
    assert notify.send("svc://a@b", "t", "b") == "sent"
    _fake_apprise(monkeypatch, [], add=False)
    assert notify.send("svc://a@b", "t", "b") == "failed: a channel URL was rejected"
    assert notify.send("", "t", "b") == "off"


def test_the_apprise_logger_is_left_quiet_afterwards(monkeypatch):
    _fake_apprise(monkeypatch, [(logging.WARNING, "x")])
    notify.send("svc://a@b", "t", "b")
    log = logging.getLogger("apprise")
    assert log.level == logging.CRITICAL and log.propagate and not log.handlers[1:]
