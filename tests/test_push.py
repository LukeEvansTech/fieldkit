"""Apple push: the provider token, the request per device, dead tokens, payload size, the
device routes, and notify.send still answering for its channels alone. No network: every
request goes to a transport the test holds, and every key is made at run time."""

import base64
import http.server
import json
import logging
import pathlib
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import api, config, metrics, notify, pages, push
from fieldkit.db import DB

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "phone"
PHONE = "a1" * 32  # 64 hex characters
OTHER = "b2" * 40


@pytest.fixture(autouse=True)
def fresh():
    push.reset()
    yield
    push.reset()


@pytest.fixture(name="key")
def fixture_key():
    return ec.generate_private_key(ec.SECP256R1())


def pem(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def common(key=None, **env):
    base = {
        "APNS_KEY_ID": "KEY1234567",
        "APNS_TEAM_ID": "TEAM123456",
        "APNS_TOPIC": "com.example.okimono",
    }
    if key is not None:
        base["APNS_PRIVATE_KEY"] = pem(key)
    return config.Common.load("okimono", env={**base, **env}, mkdir=False)


@pytest.fixture(name="db")
def fixture_db(tmp_path):
    return DB(tmp_path / "t.db")


def unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class Apple:
    """A stand-in for APNs: records each request and answers from ``answers`` by token."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        token = request.url.path.rsplit("/", 1)[-1]
        status, reason = self.answers.get(token, (200, ""))
        return httpx.Response(status, json={"reason": reason} if reason else None)

    @property
    def transport(self):
        return httpx.MockTransport(self)


def test_priorities_are_notifys():
    assert (push.QUIET, push.NORMAL, push.HIGH) == (notify.QUIET, notify.NORMAL, notify.HIGH)


def test_settings_turn_push_on_and_hide_the_key(key):
    s = common(key)
    assert s.push_on
    assert "BEGIN" not in repr(s) and "apns_key=" not in repr(s)
    assert not common().push_on  # no key
    assert not config.Common.load("okimono", env={}, mkdir=False).push_on
    b64 = base64.b64encode(pem(key).encode()).decode()
    assert common(None, APNS_PRIVATE_KEY_B64=b64).apns_key == pem(key).strip()
    with pytest.raises(ValueError, match="APNS_PRIVATE_KEY_B64") as e:
        common(None, APNS_PRIVATE_KEY_B64="not base64!")
    assert "not base64!" not in str(e.value)


def test_the_provider_token_is_es256_signed_with_the_key(key):
    jwt = push.provider_token(common(key), now=1_700_000_000)
    head, claims, sig = jwt.split(".")
    assert json.loads(unb64(head)) == {"alg": "ES256", "kid": "KEY1234567"}
    assert json.loads(unb64(claims)) == {"iss": "TEAM123456", "iat": 1_700_000_000}
    raw = unb64(sig)
    assert len(raw) == 64
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


def test_the_provider_token_is_reused_then_renewed_by_age(key):
    s = common(key)
    first = push.provider_token(s, now=1000)
    assert push.provider_token(s, now=1000 + push.RENEW - 1) == first
    renewed = push.provider_token(s, now=1000 + push.RENEW)
    assert renewed != first
    assert json.loads(unb64(renewed.split(".")[1]))["iat"] == 1000 + push.RENEW


def test_each_device_is_sent_to_its_own_environment(db, key):
    push.register(db, PHONE, "production", now=time.time() - 1)
    push.register(db, OTHER, "sandbox")
    apple = Apple()
    got = push.send(
        db,
        common(key),
        "New deal: Goku",
        "£140 · ends 21:00",
        open="deals/42",
        collapse="deal-42",
        transport=apple.transport,
    )
    assert got == [push.Result(OTHER[:8], 200, ""), push.Result(PHONE[:8], 200, "")]
    hosts = {r.url.path.rsplit("/", 1)[-1]: r.url.host for r in apple.requests}
    assert hosts == {PHONE: "api.push.apple.com", OTHER: "api.sandbox.push.apple.com"}
    r = apple.requests[0]
    assert r.method == "POST" and r.url.path == f"/3/device/{OTHER}" and r.url.port is None
    assert r.headers["apns-topic"] == "com.example.okimono"
    assert r.headers["apns-push-type"] == "alert"
    assert r.headers["apns-priority"] == "10"
    assert r.headers["apns-collapse-id"] == "deal-42"
    assert (
        r.headers["authorization"].startswith("bearer ")
        and r.headers["authorization"].count(".") == 2
    )
    body = json.loads(r.content)
    assert body == {
        "aps": {
            "alert": {"title": "New deal: Goku", "body": "£140 · ends 21:00"},
            "sound": "default",
            "thread-id": "okimono",
        },
        "open": "deals/42",
    }


def test_priority_sets_the_header_and_interruption_level(db, key):
    push.register(db, PHONE, "production")
    for priority, header, level, sound in [
        (notify.HIGH, "10", "time-sensitive", "default"),
        (notify.NORMAL, "10", None, "default"),
        (notify.QUIET, "5", "passive", None),  # quiet is silent on the phone
    ]:
        apple = Apple()
        push.send(
            db, common(key), "t", "b", priority=priority, thread="deals", transport=apple.transport
        )
        r = apple.requests[0]
        aps = json.loads(r.content)["aps"]
        assert r.headers["apns-priority"] == header
        assert aps.get("interruption-level") == level and aps.get("sound") == sound
        assert aps["thread-id"] == "deals"
        assert "open" not in json.loads(r.content)
        assert "apns-collapse-id" not in r.headers


def test_a_long_collapse_id_is_cut_to_64_bytes(db, key):
    push.register(db, PHONE, "production")
    apple = Apple()
    push.send(db, common(key), "t", "b", collapse="x" * 100, transport=apple.transport)
    assert apple.requests[0].headers["apns-collapse-id"] == "x" * 64


@pytest.mark.parametrize(
    "status,reason", [(410, "Unregistered"), (410, "ExpiredToken"), (400, "BadDeviceToken")]
)
def test_a_dead_token_is_removed(db, key, status, reason):
    push.register(db, PHONE, "production")
    push.register(db, OTHER, "production")
    got = push.send(db, common(key), "t", "b", transport=Apple({PHONE: (status, reason)}).transport)
    assert push.Result(PHONE[:8], status, reason) in got
    assert 'fieldkit_apns_attempts_total{outcome="retired"} 1' in attempts(db)
    assert [r["token"] for r in db.all("SELECT token FROM fk_devices")] == [OTHER]


def test_a_token_for_another_topic_is_kept(db, key):
    # a wrong APNS_TOPIC answers this for every device; deleting would wipe them all
    push.register(db, PHONE, "production")
    push.send(
        db,
        common(key),
        "t",
        "b",
        transport=Apple({PHONE: (400, "DeviceTokenNotForTopic")}).transport,
    )
    assert db.one("SELECT token FROM fk_devices")["token"] == PHONE


def test_other_failures_are_logged_without_token_or_jwt(db, key, caplog):
    push.register(db, PHONE, "production")
    push.register(db, OTHER, "production")

    def answer(request):
        if PHONE in str(request.url):
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(403, json={"reason": "ExpiredProviderToken"})

    s = common(key)
    jwt = push.provider_token(s, now=time.time() - 21 * 60)  # old enough to renew
    with caplog.at_level(logging.DEBUG, logger="fieldkit.push"):
        got = push.send(db, s, "t", "b", transport=httpx.MockTransport(answer))
    assert sorted(got) == sorted(
        [
            push.Result(PHONE[:8], 0, "ConnectTimeout"),
            push.Result(OTHER[:8], 403, "ExpiredProviderToken"),
        ]
    )
    text = caplog.text
    assert PHONE[:8] in text and "403 ExpiredProviderToken" in text
    for secret in (PHONE, OTHER, jwt, jwt.split(".")[2], "BEGIN"):
        assert secret not in text
    assert db.one("SELECT COUNT(*) n FROM fk_devices")["n"] == 2  # neither is dead
    assert not push._tokens  # pylint: disable=protected-access  # a stale token is dropped


def test_an_expired_answer_never_renews_a_token_under_20_minutes_old(db, key):
    push.register(db, PHONE, "production")
    s = common(key)
    jwt = push.provider_token(s)
    push.send(db, s, "t", "b", transport=Apple({PHONE: (403, "ExpiredProviderToken")}).transport)
    assert push.provider_token(s) == jwt


def test_httpx_request_lines_never_carry_the_device_token(db, key, caplog):
    push.register(db, PHONE, "production")
    with caplog.at_level(logging.INFO):
        push.send(db, common(key), "t", "b", transport=Apple().transport)
    assert PHONE not in caplog.text


def test_a_non_ascii_collapse_id_is_sent(db, key):
    push.register(db, PHONE, "production")
    apple = Apple()
    got = push.send(db, common(key), "t", "b", collapse="café", transport=apple.transport)
    assert got == [push.Result(PHONE[:8], 200, "")]
    assert dict(apple.requests[0].headers.raw)[b"apns-collapse-id"] == "café".encode()


def attempts(db):
    text = metrics.shared("okimono", "1", db=db)
    assert "# TYPE fieldkit_apns_attempts_total counter" in text
    return [line for line in text.splitlines() if line.startswith("fieldkit_apns_attempts_total{")]


def test_real_attempts_survive_a_restart_without_identifiers_or_raw_reasons(db, key):
    for token in (PHONE, OTHER, "cd" * 32, "ff" * 32):
        push.register(db, token, "production")

    def answer(request):
        token = request.url.path.rsplit("/", 1)[-1]
        if token == PHONE:
            raise httpx.ConnectTimeout("private detail")
        if token == OTHER:
            return httpx.Response(410)
        if token == "cd" * 32:
            return httpx.Response(429, json={"reason": "private detail"})
        return httpx.Response(200)

    push.test(db, common(key), transport=Apple().transport)
    assert len(attempts(db)) == 4 and all(line.endswith(" 0") for line in attempts(db))
    assert not db.one("SELECT 1 FROM sqlite_master WHERE name = 'fk_apns_attempts'")
    push.send(db, common(key), "t", "b", transport=httpx.MockTransport(answer))
    reopened = DB(db.path)
    push.send(reopened, common(key), "t", "b", transport=Apple().transport)
    assert attempts(db) == [
        'fieldkit_apns_attempts_total{outcome="accepted"} 4',
        'fieldkit_apns_attempts_total{outcome="retired"} 1',
        'fieldkit_apns_attempts_total{outcome="refused"} 1',
        'fieldkit_apns_attempts_total{outcome="transport_error"} 1',
    ]
    db.run("INSERT INTO fk_apns_attempts VALUES ('unexpected', 1)")
    assert len(attempts(reopened)) == 4


def test_refusal_without_a_reason_still_has_an_http_answer(db, key):
    push.register(db, PHONE, "production")
    transport = httpx.MockTransport(lambda _: httpx.Response(503, json=["unavailable"]))
    assert push.send(db, common(key), "t", "b", transport=transport)[0].status == 503
    assert 'fieldkit_apns_attempts_total{outcome="refused"} 1' in attempts(db)


def test_invalid_topic_is_not_a_transport_attempt(db, key):
    push.register(db, PHONE, "production")
    apple = Apple()
    settings = common(key, APNS_TOPIC="com.example.café")
    got = push.send(db, settings, "t", "b", transport=apple.transport)
    assert got == [push.Result(PHONE[:8], 0, "UnicodeEncodeError")]
    assert not apple.requests and all(row.endswith(" 0") for row in attempts(db))


def test_busy_counter_write_gives_up_promptly_after_a_refusal(db, key):
    push.register(db, PHONE, "production")
    with db.tx() as writer:

        def refuse(_request):
            writer.execute("BEGIN IMMEDIATE")
            return httpx.Response(429)

        started = time.monotonic()
        got = push.send(db, common(key), "t", "b", transport=httpx.MockTransport(refuse))
        assert time.monotonic() - started < 10
        assert got[0].status == 429
    assert all(row.endswith(" 0") for row in attempts(db))


def test_metrics_write_failure_cannot_fail_a_send(db, key, caplog):
    push.register(db, PHONE, "production")
    db.run("CREATE TABLE fk_apns_attempts (other TEXT)")
    got = push.send(db, common(key), "t", "b", transport=Apple().transport)
    assert got == [push.Result(PHONE[:8], 200, "")]
    assert push.phones(db)[0]["last_accepted"]
    assert "Push attempts not recorded: OperationalError" in caplog.text
    assert "fieldkit_phones_registered 1" in metrics.shared("okimono", "1", db=db)


def test_a_slow_host_stops_after_the_budget(db, key, monkeypatch):
    for n in range(3):
        push.register(db, f"{n:02x}" * 32, "production", now=time.time() - n)
    clock = [0.0]
    monkeypatch.setattr(push.time, "monotonic", lambda: clock[0])

    def slow(_request):
        clock[0] += 20  # each answer takes 20 s
        return httpx.Response(200)

    got = push.send(db, common(key), "t", "b", transport=httpx.MockTransport(slow))
    assert [r.reason for r in got] == ["", "", "OutOfTime"]
    assert sum(int(row.split()[-1]) for row in attempts(db)) == 2


def test_a_long_body_is_shortened_never_the_title():
    title = "Price drop: " + "é" * 50
    data = push.payload(title, "word " * 2000, thread="okimono")
    assert len(data) <= push.LIMIT
    alert = json.loads(data)["aps"]["alert"]
    assert alert["title"] == title and alert["body"].endswith("…")
    assert len(push.payload(title, "short", thread="okimono")) < push.LIMIT
    quotes = push.payload("t", '"' * 5000, thread="okimono")  # escaping doubles each byte
    assert len(quotes) <= push.LIMIT and json.loads(quotes)["aps"]["alert"]["body"].endswith("…")


def test_a_payload_that_cannot_fit_is_not_sent(db, key):
    push.register(db, PHONE, "production")
    apple = Apple()
    got = push.send(db, common(key), "t" * 5000, "b", transport=apple.transport)
    assert got == [push.Result(PHONE[:8], 0, "PayloadTooLarge")] and not apple.requests
    assert all(row.endswith(" 0") for row in attempts(db))


def test_the_payload_fixture_is_what_send_builds():
    built = push.payload(
        "New deal: Charizard, Base Set, PSA 9",
        "£140 · 38% under market · ends 21:00",
        thread="sleeper",
        open="deals/42",
        priority=notify.HIGH,
    )
    assert json.loads(built) == json.loads((FIXTURES / "push_payload.json").read_text())


def test_not_configured_or_no_devices_touches_no_network(db, key):
    apple = Apple()
    push.register(db, PHONE, "production")
    assert push.send(db, common(), "t", "b", transport=apple.transport) == []
    push.forget(db, PHONE)
    assert push.send(db, common(key), "t", "b", transport=apple.transport) == []
    assert not apple.requests


def test_a_missing_extra_warns_and_sends_nothing(db, key, caplog, monkeypatch):
    push.register(db, PHONE, "production")
    monkeypatch.setitem(sys.modules, "h2", None)
    apple = Apple()
    with caplog.at_level(logging.WARNING, logger="fieldkit.push"):
        assert push.send(db, common(key), "t", "b", transport=apple.transport) == []
    assert "fieldkit[push]" in caplog.text and not apple.requests


def test_test_and_report(db, key):
    push.register(db, PHONE, "production")
    apple = Apple()
    got = push.test(db, common(key), transport=apple.transport)
    alert = json.loads(apple.requests[0].content)["aps"]["alert"]
    assert alert == {"title": "Test alert", "body": "Okimono can reach this phone."}
    assert push.report(got) == f"{PHONE[:8]} 200"
    assert (
        push.report([push.Result("abcdef01", 0, "ConnectTimeout")])
        == "abcdef01 no answer ConnectTimeout"
    )
    assert push.report([]).startswith("No alert sent")


def test_the_cap_drops_the_least_recently_seen(db):
    for n in range(push.CAP):
        push.register(db, f"{n:064x}", "production", now=100 + n)
    push.register(db, f"{0:064x}", "production", now=500)  # seen again: now the newest
    push.register(db, "f" * 64, "sandbox", now=600)
    kept = {r["token"] for r in db.all("SELECT token FROM fk_devices")}
    assert len(kept) == push.CAP
    assert f"{1:064x}" not in kept and f"{0:064x}" in kept and "f" * 64 in kept


def tokens(db) -> set[str]:
    return {r["token"] for r in db.all("SELECT token FROM fk_devices")}


def days_ago(days: float) -> float:
    return time.time() - days * 86400


def test_a_phone_not_seen_for_the_period_is_dropped_and_gets_no_alert(db, key, caplog):
    push.register(db, PHONE, "production", now=days_ago(90.1))
    push.register(db, OTHER, "production", now=days_ago(89.9))
    apple = Apple()
    with caplog.at_level(logging.INFO, logger="fieldkit.push"):
        got = push.send(db, common(key), "t", "b", transport=apple.transport)
    assert got == [push.Result(OTHER[:8], 200, "")] and len(apple.requests) == 1
    assert tokens(db) == {OTHER}
    assert f"Phone {PHONE[:8]} not seen for 90 days" in caplog.text and PHONE not in caplog.text


def test_expiry_logs_only_the_phones_it_removed(db, key, caplog, monkeypatch):
    for token in (PHONE, OTHER):
        push.register(db, token, "production", now=days_ago(91))
    read = db.all

    def refresh_after_read(sql, *args):
        rows = read(sql, *args)
        push.register(db, PHONE, "production")
        return rows

    with monkeypatch.context() as patch, caplog.at_level(logging.INFO, logger="fieldkit.push"):
        patch.setattr(db, "all", refresh_after_read)
        assert push.send(db, common(key), "t", "b", transport=Apple().transport) == []
    assert tokens(db) == {PHONE}
    assert PHONE[:8] not in caplog.text
    assert OTHER[:8] in caplog.text and OTHER not in caplog.text


def test_registering_again_starts_the_period_afresh(db, key):
    push.register(db, PHONE, "production", now=days_ago(200))
    assert routes(db).put(f"/api/v1/devices/{PHONE}", json={"environment": "sandbox"}).is_success
    got = push.send(db, common(key), "t", "b", transport=Apple().transport)
    assert got == [push.Result(PHONE[:8], 200, "")] and tokens(db) == {PHONE}


def test_the_last_phone_dropped_leaves_nothing_to_send_to(db, key):
    push.register(db, PHONE, "production", now=days_ago(91))
    apple = Apple()
    assert push.send(db, common(key), "t", "b", transport=apple.transport) == []
    assert not apple.requests and not tokens(db)
    assert notify.send("", "t", "b", db=db, common=common(key)) == "off"


def test_the_period_is_a_setting(db, key):
    assert common(key).apns_keep_days == 90
    push.register(db, PHONE, "production", now=days_ago(400))
    push.register(db, OTHER, "production", now=days_ago(8))
    for days, kept in [("0", {PHONE, OTHER}), ("-1", {PHONE, OTHER}), ("7", set())]:
        s = common(key, APNS_KEEP_DAYS=days)
        got = push.send(db, s, "t", "b", transport=Apple().transport)
        assert {r.device for r in got} == {t[:8] for t in kept} and tokens(db) == kept


def test_push_off_drops_no_phone(db):
    push.register(db, PHONE, "production", now=days_ago(400))
    assert push.send(db, common(), "t", "b") == []
    assert tokens(db) == {PHONE}


@pytest.mark.parametrize("seen", [None, "", "yesterday", b"\x00"])
def test_a_last_seen_that_is_not_a_number_never_drops_a_phone(db, key, seen):
    # push has always made the column REAL NOT NULL; only a table made another way holds these
    db.run(
        "CREATE TABLE fk_devices (token TEXT PRIMARY KEY, environment TEXT NOT NULL,"
        " first_seen REAL, last_seen REAL)"
    )
    db.run("INSERT INTO fk_devices VALUES (?, 'production', 1, ?)", PHONE, seen)
    push.register(db, OTHER, "production", now=days_ago(91))
    got = push.send(db, common(key), "t", "b", transport=Apple().transport)
    assert got == [push.Result(PHONE[:8], 200, "")] and tokens(db) == {PHONE}


def test_a_drop_that_cannot_be_written_stops_no_alert(db, key, caplog):
    push.register(db, PHONE, "production", now=days_ago(91))
    push.register(db, OTHER, "production")
    db.run("CREATE TRIGGER held BEFORE DELETE ON fk_devices BEGIN SELECT RAISE(ABORT, 'no'); END")
    got = push.send(db, common(key), "t", "b", transport=Apple().transport)
    assert got == [push.Result(OTHER[:8], 200, "")] and tokens(db) == {PHONE, OTHER}
    assert "not removed: IntegrityError" in caplog.text


def test_prefix_lookup_holds_the_write_lock_until_removal(db, monkeypatch):
    push.register(db, PHONE, "production")
    transaction = db.tx
    attempts = []
    with transaction() as other:
        other.execute("PRAGMA busy_timeout=0")

        def compete(sql):
            if sql.startswith("SELECT token FROM fk_devices WHERE substr"):
                try:
                    other.execute("DELETE FROM fk_devices WHERE token = ?", (PHONE,))
                    other.commit()
                    attempts.append("removed")
                except sqlite3.OperationalError as error:
                    other.rollback()
                    attempts.append(error.sqlite_errorcode)

        @contextmanager
        def traced():
            with transaction() as c:
                c.set_trace_callback(compete)
                try:
                    yield c
                finally:
                    c.set_trace_callback(None)

        monkeypatch.setattr(db, "tx", traced)
        assert push.forget_device(db, PHONE[:8]) == "removed"
    assert attempts == [sqlite3.SQLITE_BUSY]
    assert not tokens(db)


def test_prefix_removal_reports_a_skipped_delete(db):
    push.register(db, PHONE, "production")
    db.run("CREATE TRIGGER held BEFORE DELETE ON fk_devices BEGIN SELECT RAISE(IGNORE); END")
    assert push.forget_device(db, PHONE[:8]).startswith("failed: ")
    assert tokens(db) == {PHONE}


def test_a_phone_is_removed_by_the_characters_the_list_shows(db):
    push.register(db, PHONE, "production", now=1)
    push.register(db, OTHER, "production", now=2)
    shown = push.phones(db)[1]["device"]
    assert shown == PHONE[:8]
    assert push.forget_device(db, f" {shown.upper()} ") == "removed"
    assert tokens(db) == {OTHER}
    assert push.forget_device(db, shown) == "failed: no phone starts with that"
    assert tokens(db) == {OTHER}


def test_the_listing_names_each_phone_newest_first_in_the_time_zone(db):
    assert push.listing(db, "UTC") == "No phone is registered."
    push.register(db, PHONE, "production", now=1767323045)
    push.register(db, OTHER, "sandbox", now=1783134245)
    said = push.listing(db, "Europe/London")
    assert said.splitlines() == [
        "b2b2b2b2  sandbox  last seen 2026-07-04 04:04 BST",
        "a1a1a1a1  production  last seen 2026-01-02 03:04 GMT",
    ]
    assert PHONE[: push.SHOWN + 1] not in said and OTHER[: push.SHOWN + 1] not in said
    assert "last seen 2026-01-02 12:04 JST" in push.listing(db, "Asia/Tokyo")
    assert push.forget_device(db, said.split()[0]) == "removed" and tokens(db) == {PHONE}


@pytest.mark.parametrize(
    "seen, words",
    [
        (0, "never seen"),
        ("", "never seen"),
        ("soon", "last seen at an unknown time"),
        (1e300, "last seen at an unknown time"),
        (float("inf"), "last seen at an unknown time"),
    ],
)
def test_the_listing_words_a_phone_with_no_time_or_environment(db, seen, words):
    push.register(db, PHONE, "production")
    db.run("UPDATE fk_devices SET last_seen = ?, environment = ''", seen)
    assert push.listing(db, "UTC") == f"a1a1a1a1  unknown environment  {words}"


@pytest.mark.parametrize("device", ["", "  ", "%", "_", "a1a1a1a1", "a1%", OTHER + "b2"])
def test_a_prefix_that_is_not_one_phones_removes_nothing(db, device):
    twin = PHONE[:8] + "c3" * 28  # the list shows the same characters for both
    for token in (PHONE, twin, OTHER):
        push.register(db, token, "production")
    said = push.forget_device(db, device)
    assert said.startswith("failed: ") and tokens(db) == {PHONE, twin, OTHER}
    assert ("2 phones start with that" in said) == (device == PHONE[:8])
    assert push.forget_device(db, PHONE[:9]) == "removed" and tokens(db) == {twin, OTHER}


def routes(db):
    app = FastAPI()
    api.errors(app, db=db)
    api.errors(app, db=db)  # a second call adds nothing
    return TestClient(app)


def test_device_routes_register_refresh_and_forget(db):
    c = routes(db)
    r = c.put(f"/api/v1/devices/{PHONE.upper()}", json={"environment": "sandbox"})
    assert r.status_code == 204 and r.content == b""
    first = dict(db.one("SELECT * FROM fk_devices"))
    assert first["token"] == PHONE and first["environment"] == "sandbox"
    assert c.put(f"/api/v1/devices/{PHONE}", json={"environment": "production"}).status_code == 204
    again = dict(db.one("SELECT * FROM fk_devices"))
    assert again["environment"] == "production" and again["first_seen"] == first["first_seen"]
    assert again["last_seen"] >= first["last_seen"]
    assert c.delete(f"/api/v1/devices/{PHONE}").status_code == 204
    assert c.delete(f"/api/v1/devices/{PHONE}").status_code == 204  # gone already
    assert db.one("SELECT COUNT(*) n FROM fk_devices")["n"] == 0


@pytest.mark.parametrize("token", ["a" * 63, "a" * 201, "g" * 64, "a" * 63 + "-"])
def test_a_bad_token_is_refused(db, token):
    c = routes(db)
    expected = json.loads((FIXTURES / "device_refused.json").read_text())
    for r in (
        c.put(f"/api/v1/devices/{token}", json={"environment": "production"}),
        c.delete(f"/api/v1/devices/{token}"),
    ):
        assert r.status_code == 400 and r.json() == expected


BAD: list[object] = [
    {"environment": "staging"},
    {},
    None,
    ["production"],
    {"environment": []},
    {"environment": {}},
]


def test_another_sites_page_cannot_register_or_forget_a_phone(db):
    c, cross = routes(db), {"sec-fetch-site": "cross-site", "origin": "https://elsewhere.example"}
    put = c.put(f"/api/v1/devices/{PHONE}", json={"environment": "sandbox"}, headers=cross)
    assert put.status_code == 403
    assert c.put(f"/api/v1/devices/{PHONE}", json={"environment": "sandbox"}).status_code == 204
    assert c.delete(f"/api/v1/devices/{PHONE}", headers=cross).status_code == 403
    assert db.one("SELECT COUNT(*) n FROM fk_devices")["n"] == 1


@pytest.mark.parametrize("body", BAD)
def test_a_bad_environment_is_refused(db, body):
    r = routes(db).put(f"/api/v1/devices/{PHONE}", json=body)
    assert r.status_code == 400
    assert r.json() == {"error": "Environment must be production or sandbox."}


def test_mount_adds_the_device_routes_and_errors_without_db_does_not(db):
    app = FastAPI()
    api.mount(app, name="okimono", version="1", db=lambda: db, ledger=False)
    assert (
        TestClient(app).put(f"/api/v1/devices/{PHONE}", json={"environment": "sandbox"}).status_code
        == 204
    )
    bare = FastAPI()
    api.errors(bare)
    assert (
        TestClient(bare)
        .put(f"/api/v1/devices/{PHONE}", json={"environment": "sandbox"})
        .status_code
        == 404
    )


def test_notify_reports_the_channels_when_push_fails(db, key, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("apns down")

    monkeypatch.setattr(push, "send", broken)
    assert notify.send("", "t", "b", db=db, common=common(key)) == "off"
    res = notify.send("nonsense://secret-token", "t", "b", db=db, common=common(key))
    assert res.startswith("failed")


def test_notify_also_pushes_given_db_and_common(db, key, monkeypatch):
    seen = []
    monkeypatch.setattr(push, "send", lambda *a, **k: seen.append((a[2:], k)) or [])
    assert (
        notify.send(
            "",
            "New deal: X",
            "facts",
            priority=notify.HIGH,
            db=db,
            common=common(key),
            open="deals/1",
        )
        == "off"
    )
    assert seen == [
        (("New deal: X", "facts"), {"open": "deals/1", "priority": notify.HIGH, "collapse": None})
    ]
    notify.send("", "t", "b")  # without db and common: no push
    notify.send("", "t", "b", db=db, common=common())  # push off
    assert len(seen) == 1


def test_with_no_channel_the_phone_decides_the_answer(db, key, monkeypatch):
    push.register(db, PHONE, "production")
    took = [push.Result(PHONE[:8], 200, "")]
    monkeypatch.setattr(push, "send", lambda *a, **k: took)
    assert notify.send("", "t", "b", db=db, common=common(key)) == "sent"
    monkeypatch.setattr(push, "send", lambda *a, **k: [push.Result(PHONE[:8], 0, "ConnectTimeout")])
    assert notify.send("", "t", "b", db=db, common=common(key)) == "failed: push"
    res = notify.send("nonsense://x", "t", "b", db=db, common=common(key))
    assert res.startswith("failed") and res != "failed: push"  # a channel's answer stands


def test_apple_accepting_a_real_alert_is_kept_per_phone_and_never_with_the_token(db, key):
    push.register(db, PHONE, "production")
    refused = "b" * 64
    push.register(db, refused, "production")
    assert [p["last_accepted"] for p in push.phones(db)] == [None, None]
    apple = Apple({refused: (400, "TopicDisallowed")})
    push.test(db, common(key), transport=apple.transport)  # a test alert is not a real one
    assert all(p["last_accepted"] is None for p in push.phones(db))
    before = time.time()
    push.send(db, common(key), "t", "b", transport=apple.transport)
    by = {p["device"]: p for p in push.phones(db)}
    assert by[PHONE[:8]]["last_accepted"] >= before and by[refused[:8]]["last_accepted"] is None
    assert all(len(p["device"]) == 8 and "token" not in p for p in by.values())
    said = notify.phones(db)
    assert said["count"] == 2 and said["accepted"] and PHONE not in str(said)
    text = metrics.shared("okimono", "1", db=db)
    assert "fieldkit_phone_last_accepted_timestamp_seconds " in text and PHONE[:8] not in text
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(db.path.parent))
    pages.register(tpl.env, "okimono", [("n", "Notifications", "/notifications")])
    pages.notifications_page(app, tpl, db=db)
    page = TestClient(app).get("/notifications").text
    assert "2 phones registered." in page and "Apple last accepted an alert" in page
    assert PHONE[:8] not in page


def test_a_device_table_made_before_the_column_gains_it(tmp_path):
    old = DB(tmp_path / "old.db")
    old.run(
        "CREATE TABLE fk_devices (token TEXT PRIMARY KEY, environment TEXT NOT NULL,"
        " first_seen REAL NOT NULL, last_seen REAL NOT NULL)"
    )
    old.run("INSERT INTO fk_devices VALUES (?, 'production', 1, 1)", PHONE)
    assert push.phones(old)[0]["last_accepted"] is None
    assert notify.phones(DB(tmp_path / "none.db")) == {"count": 0, "accepted": None}


def test_a_runs_alerts_share_one_connection(db, key, monkeypatch):
    opened, asked = [], []

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # one connection may carry several requests

        def setup(self):
            opened.append(1)
            super().setup()

        def do_POST(self):  # pylint: disable=invalid-name
            asked.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setitem(push.HOSTS, "production", f"http://127.0.0.1:{srv.server_port}")
    push.register(db, PHONE, "production")
    try:
        for n in range(3):
            assert [r.status for r in push.send(db, common(key), f"Alert {n}", "b")] == [200]
        assert len(asked) == 3 and len(opened) == 1
        push.reset()
        push.send(db, common(key), "t", "b")
        assert len(opened) == 2, "the control: a new client is a new connection"
    finally:
        srv.shutdown()


def test_overlapping_sends_never_share_a_connection():
    client = push._client  # pylint: disable=protected-access
    with client(None) as first, client(None) as second:
        assert first is not second
    with client(None) as later:
        assert later is first and not later.is_closed
    assert second.is_closed


def test_a_scrape_tells_an_old_device_table_from_a_database_that_fails(
    monkeypatch, tmp_path, caplog
):
    old = DB(tmp_path / "old.db")
    old.run("CREATE TABLE fk_devices (token TEXT PRIMARY KEY)")
    phones = metrics._phones  # pylint: disable=protected-access
    assert list(phones(old)) == ["phones_registered"] and not caplog.text
    one = old.one

    def locked(sql, *args):
        if "last_accepted" in sql:
            raise sqlite3.OperationalError("database is locked")
        return one(sql, *args)

    monkeypatch.setattr(old, "one", locked)
    assert list(phones(old)) == ["phones_registered"] and "OperationalError" in caplog.text


def test_older_phones_wait_for_a_verified_registration(db):
    db.run(
        "CREATE TABLE fk_devices (token TEXT PRIMARY KEY, environment TEXT NOT NULL,"
        " first_seen REAL, last_seen REAL, last_accepted REAL)"
    )
    db.run("INSERT INTO fk_devices VALUES (?, 'sandbox', 1, 2, 3)", PHONE)
    push.register(db, PHONE, "production", 4)
    row = db.one("SELECT account, first_seen, last_accepted FROM fk_devices")
    assert tuple(row) == (None, 1, 3)
    push.register(db, PHONE, "production", account="group")
    push.register(db, PHONE, "sandbox")
    push.register(db, OTHER, "sandbox", account="Group")
    push.register(db, "c" * 64, "sandbox", account="group")
    push.register(db, "d" * 64, "sandbox", account="group2")
    push.register(db, "e" * 64, "sandbox")
    assert push.forget_account(db, "group") == 2
    assert push.forget_account(db, "group") == 0
    assert tokens(db) == {OTHER, "d" * 64, "e" * 64}


def test_the_app_supplies_the_account_at_registration(db, caplog):
    path = f"/api/v1/devices/{PHONE}"
    body = {"environment": "sandbox", "account": "ignored"}
    assert routes(db).put(path, json=body).status_code == 204
    assert db.one("SELECT account FROM fk_devices")["account"] is None

    app = FastAPI()
    subjects = iter(["first-subject", None, " ", "next-subject"])
    api.mount(
        app, name="shop", version="1", db=db, ledger=False, device_account=lambda _r: next(subjects)
    )
    client = TestClient(app)
    assert client.put(path, json=body).status_code == 204
    for _ in range(2):
        assert client.put(path, json=body).status_code == 403
        assert db.one("SELECT account FROM fk_devices")["account"] == "first-subject"
    assert client.put(path, json=body).status_code == 204
    assert client.put(path, json=body).status_code == 503  # the resolver raised
    assert "account" not in push.phones(db)[0]
    assert push.forget_account(db, "first-subject") == 0
    assert push.forget_account(db, "next-subject") == 1
    assert "first-subject" not in caplog.text and "next-subject" not in caplog.text


def test_phone_list_reads_a_table_without_accounts_in_read_only_mode(db):
    db.run(
        "CREATE TABLE fk_devices (token TEXT PRIMARY KEY, environment TEXT NOT NULL,"
        " first_seen REAL, last_seen REAL, last_accepted REAL)"
    )
    db.run("INSERT INTO fk_devices VALUES (?, 'sandbox', 1, 2, 3)", PHONE)
    view = DB(db.path, read_only=True)
    assert push.phones(view)[0]["last_accepted"] == 3
    assert notify.phones(view)["count"] == 1
    assert "account" not in {row["name"] for row in db.all("PRAGMA table_info(fk_devices)")}
