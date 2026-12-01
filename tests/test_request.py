"""``net.request`` against real servers on 127.0.0.1, started in the test: no mocks of urllib."""

import base64
import json
import logging
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fieldkit import net

SECRETS = ("s3cr3t-token", "hunter2", "proxy-pass", "apikey=abc123")


class Server:
    """Answers from ``queue`` (the last answer repeats) and records every request."""

    def __init__(self, respond=None):
        self.queue = []
        self.seen = []
        self.release = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                outer.seen.append((self.command, self.path, dict(self.headers), body))
                status, headers, payload = (respond or outer.next)(self)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PUT = handle_any

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def next(self, _handler):
        return self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def make():
    made = []

    def factory(*answers, respond=None):
        s = Server(respond)
        s.queue = list(answers)
        made.append(s)
        return s

    yield factory
    for s in made:
        s.close()


@pytest.fixture
def slept():
    return []


@pytest.fixture
def fast(slept):
    """No waiting, no randomness."""
    return net.Retry(sleep=slept.append, jitter=lambda: 1.0)


def ok(body=b"{}", **headers):
    return 200, headers, body


def test_a_200_with_json(make, fast):
    s = make(ok(b'{"a": [1, 2]}', **{"Content-Type": "application/json"}))
    r = net.request("GET", s.url + "/x", params={"q": "a b"}, retry=fast)
    assert (r.status, r.json(), r.attempts, r.bytes_read) == (200, {"a": [1, 2]}, 1, 13)
    assert r.headers["content-type"] == "application/json" and r.elapsed >= 0
    method, path, headers, _ = s.seen[0]
    assert (method, path) == ("GET", "/x?q=a+b")
    assert headers["User-Agent"] == net.agent()


def test_a_429_with_retry_after_waits_that_long_then_succeeds(make, fast, slept):
    s = make((429, {"Retry-After": "2"}, b"slow down"), ok())
    r = net.request("GET", s.url, retry=fast)
    assert (r.status, r.attempts, slept) == (200, 2, [2.0])
    assert r.bytes_read == len(b"slow down") + 2  # the failed attempt is counted too


def test_retry_after_is_cut_to_the_ceiling(make, fast, slept):
    s = make((429, {"Retry-After": "3600"}, b""), ok())
    net.request("GET", s.url, retry=fast)
    assert slept == [60.0]


def test_429_for_ever_gives_up_after_exactly_the_attempt_count(make, slept):
    s = make((429, {}, b"no"))
    with pytest.raises(net.GaveUp) as e:
        net.request("GET", s.url, retry=net.Retry(attempts=4, sleep=slept.append, jitter=lambda: 1))
    assert len(s.seen) == 4 and e.value.attempts == 4 and e.value.status == 429
    assert slept == [0.5, 1.0, 2.0]  # exponential, one wait fewer than attempts


def test_a_500_then_a_200(make, fast, slept):
    s = make((500, {}, b""), ok())
    assert net.request("GET", s.url, retry=fast).attempts == 2 and len(slept) == 1


def test_a_post_is_not_retried_unless_the_caller_says_so(make, fast):
    s = make((503, {}, b""), ok())
    with pytest.raises(net.StatusError) as e:
        net.request("POST", s.url, form={"a": "1"}, retry=fast)
    assert len(s.seen) == 1 and e.value.status == 503
    assert net.request("POST", s.url, form={"a": "1"}, retry=fast, idempotent=True).status == 200


def test_a_404_is_not_retried_and_can_be_returned(make, fast):
    s = make((404, {}, b"gone"))
    with pytest.raises(net.StatusError) as e:
        net.request("GET", s.url, retry=fast)
    assert e.value.response.body == b"gone" and len(s.seen) == 1
    assert net.request("GET", s.url, retry=fast, raise_for_status=False).status == 404


def test_form_and_json_bodies(make, fast):
    s = make(ok())
    net.request("POST", s.url, form={"grant_type": "refresh_token", "t": "a&b"}, retry=fast)
    net.request("POST", s.url, json_body={"k": [1]}, retry=fast)
    assert s.seen[0][3] == b"grant_type=refresh_token&t=a%26b"
    assert s.seen[0][2]["Content-Type"] == "application/x-www-form-urlencoded"
    assert json.loads(s.seen[1][3]) == {"k": [1]}
    assert s.seen[1][2]["Content-Type"] == "application/json"
    with pytest.raises(ValueError):
        net.request("POST", s.url, form={}, json_body={})


def test_the_size_cap_raises_and_never_truncates(make, fast):
    s = make(ok(b"x" * 100))
    assert len(net.request("GET", s.url, max_bytes=100, retry=fast).body) == 100
    with pytest.raises(net.ResponseTooLarge):
        net.request("GET", s.url, max_bytes=99, retry=fast)
    # no Content-Length to go by: the read itself stops it
    t = make(respond=lambda h: (200, {}, b"y" * 50))
    t.httpd.RequestHandlerClass.protocol_version = "HTTP/1.0"
    with pytest.raises(net.ResponseTooLarge):
        net.request("GET", t.url, max_bytes=10, retry=fast)


def test_a_cross_host_redirect_is_refused_and_no_credential_reaches_the_second_host(make, fast):
    second = make(ok())
    first = make((302, {"Location": f"http://localhost:{second.port}/steal"}, b""))
    with pytest.raises(net.RedirectRefused):
        net.request("GET", first.url, bearer="s3cr3t-token", redirects=5, retry=fast)
    assert first.seen[0][2]["Authorization"] == "Bearer s3cr3t-token"
    assert second.seen == []  # not contacted at all, so it never saw the header


def test_a_same_host_redirect_is_followed_only_when_allowed(make, fast):
    s = make(respond=lambda h: ok(b"here") if h.path == "/b" else (302, {"Location": "/b"}, b""))
    with pytest.raises(net.RedirectRefused):
        net.request("GET", s.url + "/a", retry=fast)
    r = net.request("GET", s.url + "/a", redirects=1, bearer="s3cr3t-token", retry=fast)
    assert r.body == b"here" and s.seen[-1][2]["Authorization"] == "Bearer s3cr3t-token"


def test_a_timeout_is_a_failed_attempt(make, slept):
    s = make(respond=lambda h: (s.release.wait(3), (200, {}, b""))[1])
    retry = net.Retry(attempts=2, sleep=slept.append)
    with pytest.raises(net.GaveUp) as e:
        net.request("GET", s.url, timeout=0.2, retry=retry)
    assert e.value.attempts == 2 and "TimeoutError" in str(e.value) and len(slept) == 1


def test_the_deadline_ends_the_call_before_a_long_wait(make):
    now = [0.0]
    retry = net.Retry(
        deadline=10, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
    )
    s = make((429, {"Retry-After": "30"}, b""))
    with pytest.raises(net.GaveUp, match="deadline"):
        net.request("GET", s.url, retry=retry)
    assert len(s.seen) == 1


def test_basic_and_bearer_reach_the_server(make, fast):
    s = make(ok())
    net.request("GET", s.url, bearer="s3cr3t-token", retry=fast)
    net.request("POST", s.url, basic=("id", "hunter2"), retry=fast)
    assert s.seen[0][2]["Authorization"] == "Bearer s3cr3t-token"
    want = "Basic " + base64.b64encode(b"id:hunter2").decode()
    assert s.seen[1][2]["Authorization"] == want
    with pytest.raises(ValueError):
        net.request("GET", s.url, bearer="a", basic=("b", "c"))


def test_the_user_agent_is_per_call_or_the_default(make, fast):
    s = make(ok())
    net.request("GET", s.url, user_agent="Mozilla/5.0 test", retry=fast)
    net.request("GET", s.url, retry=fast)
    assert [x[2]["User-Agent"] for x in s.seen] == ["Mozilla/5.0 test", net.agent()]


def test_no_credential_reaches_a_log_or_an_exception(make, fast, caplog):
    caplog.set_level(logging.DEBUG)
    dead = make(ok())
    dead_url = dead.url
    dead.close()
    flaky = make((500, {}, b""), (404, {}, b"x" * 20))
    big = make(ok(b"z" * 50))
    secret_url = "/p?apikey=abc123"
    calls = [
        lambda: net.request("GET", flaky.url + secret_url, bearer="s3cr3t-token", retry=fast),
        lambda: net.request("GET", big.url + secret_url, basic=("u", "hunter2"), max_bytes=5),
        lambda: net.request(
            "GET",
            dead_url + secret_url,
            bearer="s3cr3t-token",
            proxy="http://user:proxy-pass@127.0.0.1:1",
            retry=fast,
        ),
        lambda: net.request("GET", dead_url + secret_url, bearer="s3cr3t-token", retry=fast),
    ]
    for call in calls:
        with pytest.raises(net.RequestError) as e:
            call()
        for text in (str(e.value), repr(e.value), repr(e.value.__dict__)):
            assert not [x for x in SECRETS if x in text], text
    assert not [x for x in SECRETS if x in caplog.text]
    assert "attempt 1 failed" in caplog.text  # the retry log exists, so the search means something
    with pytest.raises(ValueError) as e:
        net.request("GET", dead_url, bearer="s3cr3t-token\r\nX: y")
    assert "s3cr3t-token" not in str(e.value)


def test_a_request_through_a_proxy_with_credentials(make, fast):
    origin = make(ok(b"via proxy"))
    got = []

    def forward(h):
        got.append((h.path, h.headers.get("Proxy-Authorization")))
        with urllib.request.urlopen(f"{origin.url}/real", timeout=5) as r:  # nosec B310
            return 200, {}, r.read()

    proxy = make(respond=forward)
    r = net.request(
        "GET",
        "http://upstream.invalid:8080/real",  # cannot resolve: only the proxy can answer
        proxy=f"http://user:proxy-pass@127.0.0.1:{proxy.port}",
        retry=fast,
    )
    assert r.body == b"via proxy"
    assert got[0][0] == "http://upstream.invalid:8080/real"
    assert got[0][1] == "Basic " + base64.b64encode(b"user:proxy-pass").decode()


def test_the_proxy_can_change_with_each_attempt(make, fast):
    seen = []
    proxy = make((502, {}, b""), ok())

    def pick(n):
        seen.append(n)
        return f"http://127.0.0.1:{proxy.port}"

    r = net.request("GET", "http://upstream.invalid/", proxy=pick, retry=fast)
    assert r.attempts == 2 and seen == [1, 2]
    with pytest.raises(ValueError):
        net.request("GET", "http://x.invalid/", proxy="socks5://127.0.0.1:1")
