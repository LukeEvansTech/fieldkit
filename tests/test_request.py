"""``net.request`` against real servers on 127.0.0.1, started in the test: no mocks of urllib."""

import base64
import http.client
import json
import logging
import os
import pathlib
import selectors
import shutil
import socket
import ssl
import subprocess  # nosec B404: openssl, fixed arguments
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest
from fieldkit import net

SECRETS = ("s3cr3t-token", "hunter2", "proxy-pass", "apikey=abc123")


class Server:
    """Answers from ``queue`` (the last answer repeats) and records every request."""

    def __init__(self, respond=None, certfile=None, single=False):
        self.queue = []
        self.seen = []
        self.raw = []  # every header as sent, repeats and case included
        self.release = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                outer.raw.append(list(self.headers.items()))
                outer.seen.append(
                    (self.command, self.path, {k.title(): v for k, v in self.headers.items()}, body)
                )
                status, headers, payload = (respond or outer.next)(self)
                headers = dict(headers)
                hold, trickle = headers.pop("X-Hold", None), headers.pop("X-Trickle", None)
                slow_head, delay = headers.pop("X-SlowHead", None), headers.pop("X-Delay", None)
                for _ in range(int(headers.pop("X-Early", 0))):  # informational responses first
                    self.send_response(103)
                    self.send_header("Link", "</style.css>; rel=preload")
                    self.end_headers()
                if delay:
                    outer.release.wait(float(delay))
                if slow_head:  # the status line and headers, a byte at a time
                    raw = (
                        b"HTTP/1.0 200 OK\r\nX-Pad: "
                        + b"a" * 200
                        + b"\r\nContent-Length: 0\r\n\r\n"
                    )
                    for i in range(len(raw)):
                        if outer.release.wait(0.05):
                            return
                        self.wfile.write(raw[i : i + 1])
                    return
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                names = {k.lower() for k in headers}
                if "content-length" not in names and "transfer-encoding" not in names:
                    self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if self.command == "HEAD":
                    return
                try:
                    if trickle:  # a byte at a time until the test ends
                        for i in range(len(payload)):
                            if outer.release.wait(0.1):
                                return
                            self.wfile.write(payload[i : i + 1])
                    else:
                        self.wfile.write(payload)
                    if hold:  # then say nothing more
                        outer.release.wait(3)
                except OSError:
                    pass

            do_GET = do_POST = do_PUT = do_HEAD = handle_any

            def log_message(self, *args):
                pass

        self.httpd = (HTTPServer if single else ThreadingHTTPServer)(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        if certfile:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(certfile)
            self.httpd.socket = tls.wrap_socket(self.httpd.socket, server_side=True)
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

    def factory(*answers, respond=None, certfile=None, single=False):
        s = Server(respond, certfile, single)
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


# --- what the review of the first version found ----------------------------------------------


def test_the_deadline_holds_while_a_server_trickles_a_body_even_across_a_redirect(make):
    s = make(
        respond=lambda h: (
            (302, {"Location": "/slow"}, b"")
            if h.path == "/"
            else (200, {"X-Trickle": "1"}, b"x" * 100)
        )
    )
    began = time.monotonic()
    with pytest.raises(net.GaveUp, match="deadline"):
        net.request("GET", s.url, redirects=1, timeout=30, retry=net.Retry(deadline=0.6))
    assert time.monotonic() - began < 3  # 100 bytes at 10 a second would take 10 s


def test_a_body_shorter_than_its_content_length_is_a_failed_attempt(make, fast, slept):
    s = make((200, {"Content-Length": "100"}, b"x" * 10), ok(b"y" * 100))
    r = net.request("GET", s.url, retry=fast)
    assert (r.attempts, len(r.body), len(slept)) == (2, 100, 1)
    cut = make((200, {"Content-Length": "100"}, b"x" * 10))
    with pytest.raises(net.GaveUp) as e:
        net.request("GET", cut.url, retry=fast)
    assert e.value.attempts == 3 and "IncompleteRead" in str(e.value)


def test_an_incomplete_chunked_body_is_a_failed_attempt(make, fast):
    s = make((200, {"Transfer-Encoding": "chunked"}, b"a\r\n12345"))
    with pytest.raises(net.GaveUp, match="IncompleteRead"):
        net.request("GET", s.url, retry=fast)


def test_a_bad_header_value_is_named_never_quoted(make, fast):
    s = make(ok())
    for bad in ({"X-Key": "s3cr3t-token\r\nInjected: 1"}, {"X-Key": "price \u20ac s3cr3t-token"}):
        with pytest.raises(net.BadRequest) as e:
            net.request("GET", s.url, headers=bad, retry=fast)
        assert "x-key" in str(e.value) and "s3cr3t" not in repr(e.value)
    with pytest.raises(net.BadRequest):
        net.request("GET", s.url, bearer="s3cr3t-token\n", retry=fast)
    assert s.seen == []  # nothing was sent


def test_no_exception_from_a_lower_layer_escapes_with_its_text(make, fast, monkeypatch):
    s = make(ok())

    def boom(*args, **kwargs):
        raise ValueError("Invalid header value 'Bearer s3cr3t-token' for http://x/?apikey=abc123")

    monkeypatch.setattr(http.client.HTTPConnection, "request", boom)
    with pytest.raises(net.RequestError) as e:
        net.request("GET", s.url, bearer="s3cr3t-token", retry=fast)
    assert not [x for x in SECRETS if x in str(e.value)]
    assert e.value.__cause__ is None and e.value.__context__ is None


def test_a_redirects_body_is_never_read(make, fast):
    s = make(
        respond=lambda h: (
            ok(b"done") if h.path == "/b" else (302, {"Location": "/b"}, b"R" * 5_000_000)
        )
    )
    r = net.request("GET", s.url, redirects=1, max_bytes=1000, retry=fast)
    assert r.body == b"done" and r.bytes_read == 4


def test_a_307_repeats_a_post_only_when_that_is_safe(make, fast):
    s = make(respond=lambda h: ok() if h.path == "/b" else (307, {"Location": "/b"}, b""))
    with pytest.raises(net.RedirectRefused):
        net.request("POST", s.url, form={"a": "1"}, redirects=1, retry=fast)
    assert len(s.seen) == 1  # the destination was not asked
    r = net.request("POST", s.url, form={"a": "1"}, redirects=1, idempotent=True, retry=fast)
    assert r.status == 200 and [x[0] for x in s.seen[1:]] == ["POST", "POST"]
    assert s.seen[-1][3] == b"a=1" and s.seen[-1][1] == "/b"


def test_a_302_turns_a_post_into_a_get_without_the_body(make, fast):
    s = make(respond=lambda h: ok() if h.path == "/b" else (302, {"Location": "/b"}, b""))
    net.request("POST", s.url, form={"a": "1"}, redirects=1, retry=fast)
    assert (s.seen[-1][0], s.seen[-1][3]) == ("GET", b"")
    assert "Content-Type" not in s.seen[-1][2]


def test_header_names_are_case_insensitive(make, fast):
    s = make(ok())
    net.request(
        "POST",
        s.url,
        json_body={"a": 1},
        headers={"Content-TYPE": "application/vnd.x+json", "USER-agent": "mine/1"},
        retry=fast,
    )
    names = [k.lower() for k, _ in s.raw[0]]
    assert names.count("content-type") == 1 and names.count("user-agent") == 1
    assert s.seen[0][2]["Content-Type"] == "application/vnd.x+json"
    assert s.seen[0][2]["User-Agent"] == "mine/1"


def test_a_head_response_is_not_held_to_the_size_cap(make, fast):
    s = make((200, {"Content-Length": "1000000"}, b""))
    r = net.request("HEAD", s.url, max_bytes=10, retry=fast)
    assert (r.status, r.body, r.headers["content-length"]) == (200, b"", "1000000")


def test_bytes_that_arrived_before_a_timeout_are_counted_and_on_the_error(make, slept):
    s = make((200, {"Content-Length": "100", "X-Hold": "1"}, b"hello"))
    with pytest.raises(net.GaveUp) as e:
        net.request("GET", s.url, timeout=0.3, retry=net.Retry(attempts=2, sleep=slept.append))
    assert e.value.bytes_read == 10 and e.value.attempts == 2  # 5 bytes on each of two attempts


def _self_signed(tmp_path):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl is not installed")
    pem = tmp_path / "both.pem"
    subprocess.run(  # nosec B603: fixed arguments
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost",
            "-keyout",
            str(pem),
            "-out",
            str(tmp_path / "c.pem"),
        ],
        check=True,
        capture_output=True,
    )
    pem.write_bytes(pem.read_bytes() + (tmp_path / "c.pem").read_bytes())
    return pem, tmp_path / "c.pem"


def test_an_https_target_goes_through_the_connect_tunnel_and_is_verified(make, fast, tmp_path):
    pem, cert = _self_signed(tmp_path)
    origin = make(ok(b"secure"), certfile=str(pem))
    tunnels = []

    def relay(h):  # the proxy: answers CONNECT, then copies bytes both ways
        tunnels.append((h.path, h.headers.get("Proxy-Authorization")))
        up = socket.create_connection(("127.0.0.1", origin.port))
        h.send_response(200)
        h.end_headers()
        sel = selectors.DefaultSelector()
        sel.register(h.connection, selectors.EVENT_READ, up)
        sel.register(up, selectors.EVENT_READ, h.connection)
        try:
            while True:
                for key, _ in sel.select(5):
                    data = key.fileobj.recv(65536)
                    if not data:
                        return
                    key.data.sendall(data)
        except OSError:  # the client hung up
            pass

    proxy = make(respond=relay)
    proxy.httpd.RequestHandlerClass.do_CONNECT = relay
    url = f"https://localhost:{origin.port}/x"
    via = f"http://user:proxy-pass@127.0.0.1:{proxy.port}"
    trust = ssl.create_default_context(cafile=str(cert))
    r = net.request("GET", url, proxy=via, context=trust, retry=fast)
    assert r.body == b"secure"
    assert tunnels[0][0] == f"localhost:{origin.port}"
    assert tunnels[0][1] == "Basic " + base64.b64encode(b"user:proxy-pass").decode()
    # verification stays on by default: the same call without the context does not trust it
    with pytest.raises(net.GaveUp, match="SSLCertVerificationError"):
        net.request("GET", url, proxy=via, retry=net.Retry(attempts=1))


# --- the second review ------------------------------------------------------------------------


def _took(call):
    began = time.monotonic()
    with pytest.raises(net.GaveUp, match="deadline") as e:
        call()
    return time.monotonic() - began, e.value


def test_the_deadline_holds_against_trickled_headers(make):
    s = make((200, {"X-SlowHead": "1"}, b""))
    took, err = _took(lambda: net.request("GET", s.url, retry=net.Retry(deadline=0.4)))
    assert took < 2 and err.attempts == 1  # the headers alone would take 13 s; not retried


def test_the_deadline_holds_against_trickled_chunk_framing(make):
    framing = b"0" * 100 + b"1\r\nx\r\n0\r\n\r\n"  # one chunk-size line, 100 digits long
    s = make((200, {"Transfer-Encoding": "chunked", "X-Trickle": "1"}, framing))
    took, _ = _took(lambda: net.request("GET", s.url, retry=net.Retry(deadline=0.4)))
    assert took < 2


def test_a_slow_204_is_not_a_success_after_the_deadline(make):
    s = make((204, {"X-Delay": "1.5"}, b""))
    took, _ = _took(lambda: net.request("GET", s.url, retry=net.Retry(deadline=0.3)))
    assert took < 1


def test_a_response_is_never_returned_once_the_clock_says_the_deadline_passed(make):
    done = []
    s = make(respond=lambda h: (done.append(1), (204, {}, b""))[1])
    retry = net.Retry(clock=lambda: 1e9 if done else 0.0, sleep=lambda _: None)
    with pytest.raises(net.GaveUp, match="deadline"):
        net.request("GET", s.url, retry=retry)


def test_a_content_length_with_padding_or_odd_case_still_means_something(make, fast):
    for header in ("cOnTeNt-LeNgTh", "CONTENT-length"):
        short = make((200, {header: "  100 "}, b"abc"))
        with pytest.raises(net.GaveUp, match="IncompleteRead"):
            net.request("GET", short.url, retry=fast)
        whole = make((200, {header: "\t3  "}, b"abc"))
        assert net.request("GET", whole.url, retry=fast).body == b"abc"
    big = make((200, {"content-length": " 99 "}, b"x" * 99))
    with pytest.raises(net.ResponseTooLarge):
        net.request("GET", big.url, max_bytes=10, retry=fast)


# method, status, idempotent -> the method and body of the second request, or None if refused
REDIRECT_TABLE = [
    ("POST", 301, None, ("GET", b"")),
    ("POST", 302, None, ("GET", b"")),
    ("POST", 303, None, ("GET", b"")),
    ("PUT", 303, None, ("GET", b"")),
    ("DELETE", 303, None, ("GET", b"")),
    ("HEAD", 303, None, ("HEAD", b"")),
    ("GET", 301, None, ("GET", b"")),
    ("PUT", 301, None, ("PUT", b"a=1")),
    ("DELETE", 302, None, ("DELETE", b"a=1")),
    ("PUT", 302, False, None),
    ("PATCH", 301, None, None),
    ("PATCH", 302, True, ("PATCH", b"a=1")),
    ("POST", 307, None, None),
    ("POST", 308, True, ("POST", b"a=1")),
    ("PUT", 307, None, ("PUT", b"a=1")),
]


@pytest.mark.parametrize("method,status,idem,want", REDIRECT_TABLE)
def test_what_a_redirect_does_to_the_method_and_body(make, fast, method, status, idem, want):
    s = make(respond=lambda h: ok() if h.path == "/b" else (status, {"Location": "/b"}, b""))
    s.httpd.RequestHandlerClass.do_DELETE = s.httpd.RequestHandlerClass.do_PUT
    s.httpd.RequestHandlerClass.do_PATCH = s.httpd.RequestHandlerClass.do_PUT
    form = {"a": "1"} if method not in ("GET", "HEAD") else None

    def call():
        return net.request(
            method,
            s.url,
            form=form,
            redirects=1,
            idempotent=idem,
            retry=fast,
            raise_for_status=False,
        )

    if want is None:
        with pytest.raises(net.RedirectRefused):
            call()
        assert len(s.seen) == 1  # the destination was never asked
    else:
        assert call().status == 200
        assert (s.seen[-1][0], s.seen[-1][3]) == want


def test_a_dropped_body_takes_its_framing_headers_with_it(make):
    s = make(respond=lambda h: ok() if h.path == "/b" else (302, {"Location": "/b"}, b""))
    net.request(
        "POST",
        s.url,
        form={"a": "1"},
        headers={"Content-Length": "3", "Transfer-Encoding": "identity", "Content-Type": "x/y"},
        redirects=1,
        timeout=2,
        retry=net.Retry(deadline=4),
    )
    names = {k.lower() for k, _ in s.raw[-1]}
    assert not names & {"content-length", "transfer-encoding", "content-type"}


def test_the_documented_retry_methods_are_the_ones_in_the_code():
    readme = (pathlib.Path(__file__).parent.parent / "README.md").read_text()
    para = next(p for p in readme.split("\n\n") if "`idempotent=True`" in p)
    methods = net._IDEMPOTENT  # pylint: disable=protected-access
    assert all(m in para for m in methods) and "`idempotent=False`" in para
    assert "PATCH" not in para.split("`idempotent=True`")[0]


# --- the third review ---------------------------------------------------------------------------


def test_every_address_gets_only_the_time_that_is_left(make, monkeypatch):
    s = make(ok())
    addresses = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (f"10.255.255.{n}", 80)) for n in (1, 2, 3)
    ]
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **k: addresses)

    def blocked(self, _address):  # a connect that waits out its whole timeout
        time.sleep(self.gettimeout())
        raise TimeoutError("timed out")

    monkeypatch.setattr(net.socket.socket, "connect", blocked)
    began = time.monotonic()
    with pytest.raises(net.GaveUp, match="deadline"):
        net.request("GET", s.url, timeout=30, retry=net.Retry(deadline=0.15))
    assert time.monotonic() - began < 0.3  # three whole timeouts would be 0.45 s


def test_a_redirect_is_followed_promptly_though_its_body_is_unread(make):
    big = b"R" * 8_000_000
    s = make(
        respond=lambda h: ok(b"there") if h.path == "/b" else (302, {"Location": "/b"}, big),
        single=True,  # one worker: it is stuck sending the body until the client lets go
    )
    began = time.monotonic()
    r = net.request("GET", s.url, redirects=1, timeout=10, retry=net.Retry(deadline=10))
    assert r.body == b"there" and time.monotonic() - began < 3


def test_an_informational_response_is_read_past(make, fast):
    s = make((200, {"X-Early": "2", "Content-Type": "text/plain"}, b"the page"))
    r = net.request("GET", s.url, retry=fast)
    assert (r.status, r.body, r.headers["content-type"]) == (200, b"the page", "text/plain")
    endless = make((200, {"X-Early": "30"}, b"x"))
    with pytest.raises(net.StatusError, match="informational"):
        net.request("GET", endless.url, retry=fast)
    switch = make((101, {}, b""))
    with pytest.raises(net.StatusError, match="101"):
        net.request("GET", switch.url, retry=fast)


def _open_files():
    return len(os.listdir("/dev/fd"))


def test_no_file_descriptor_outlives_a_mixed_batch(make, slept):
    fast = net.Retry(sleep=slept.append, jitter=lambda: 1.0)
    plain = make(ok(b"fine"))
    gone = make((404, {}, b"no"))
    flaky = make((500, {}, b""))
    moved = make(
        respond=lambda h: ok() if h.path == "/b" else (302, {"Location": "/b"}, b"M" * 300_000)
    )
    held = make((200, {"Content-Length": "100", "X-Hold": "1"}, b"part"))
    slow = make((200, {"X-SlowHead": "1"}, b""))
    big = make(ok(b"z" * 500))
    cut = make((200, {"Content-Length": "50"}, b"short"))
    early = make((200, {"X-Early": "1"}, b"x"))
    dead = make(ok())
    dead_url = dead.url
    dead.close()
    before = _open_files()
    calls = [
        lambda: net.request("GET", plain.url, retry=fast),
        lambda: net.request("GET", gone.url, retry=fast),
        lambda: net.request("GET", flaky.url, retry=fast),
        lambda: net.request("GET", moved.url, redirects=1, retry=fast),
        lambda: net.request("GET", moved.url, retry=fast),  # refused
        lambda: net.request("GET", held.url, timeout=0.2, retry=net.Retry(attempts=1)),
        lambda: net.request("GET", slow.url, retry=net.Retry(deadline=0.3)),
        lambda: net.request("GET", big.url, max_bytes=10, retry=fast),
        lambda: net.request("GET", cut.url, retry=fast),
        lambda: net.request("GET", early.url, retry=fast),
        lambda: net.request("GET", dead_url, retry=fast),
    ]
    for call in calls:
        try:
            call()
        except net.RequestError:
            pass
    for server in (held, slow):
        server.release.set()
    for _ in range(50):  # the servers' own connections close on their threads
        if _open_files() <= before:
            break
        time.sleep(0.1)
    assert _open_files() <= before


def test_a_rotating_proxy_address_per_provider():
    assert net.rotating_proxy("", "u", "p") is None
    assert net.rotating_proxy("none", "u", "p") is None
    assert (
        net.rotating_proxy("iproyal", "u", "p@ss")
        == "http://u:p%40ss_country-gb@geo.iproyal.com:12321"
    )
    assert net.rotating_proxy("iproyal", "u", "p", "us").startswith("http://u:p_country-us@")
    for bad in (("other", "u", "p"), ("iproyal", "", "p"), ("iproyal", "u", "")):
        with pytest.raises(net.BadRequest):
            net.rotating_proxy(*bad)
