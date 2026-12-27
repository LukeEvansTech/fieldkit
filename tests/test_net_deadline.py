"""The time limit of a fetch covers the whole exchange: connecting, the status line, headers,
redirects, chunk framing and the body, whichever of them the server is slow at."""

import ipaddress
import socket
import socketserver
import threading
import time
import urllib.error
import urllib.request

import pytest
from fieldkit import collect, net

LIMIT = 0.3  # the deadline a slow answer is given
OUTER = 5.0  # a call still running then has failed, so a test never hangs
OK = b"HTTP/1.1 200 OK\r\n"
CHUNKED = OK + b"Content-Type: image/gif\r\nTransfer-Encoding: chunked\r\n\r\n"
SIZED = OK + b"Content-Type: image/gif\r\nContent-Length: 100000\r\n\r\n"
# path: what is sent at once; then the server sends a byte every 20 ms and never ends
SLOW = {
    "/status": b"HTTP/1.1 200 ",
    "/header": OK + b"X-Long: ",
    "/hop": b"HTTP/1.1 302 Found\r\nLocation: /header\r\nContent-Length: 0\r\n\r\n",
    "/hop-body": b"HTTP/1.1 302 Found\r\nLocation: /header\r\n\r\n",
    "/chunk-size": CHUNKED + b"3\r\nGIF\r\n5;note=",
    "/body": SIZED,
    "/unsized": OK + b"Content-Type: image/gif\r\n\r\n",
}
WHOLE = {
    "/whole": OK + b"Content-Type: image/gif\r\nContent-Length: 6\r\n\r\nGIF89a",
    "/chunks": CHUNKED + b"3\r\nGIF\r\n3\r\n89a\r\n0\r\n\r\n",
    "/moved": b"HTTP/1.1 302 Found\r\nLocation: /whole\r\nContent-Length: 0\r\n\r\n",
    "/gone": b"HTTP/1.1 404 Not Found\r\nContent-Length: 4\r\n\r\nnone",
    "/private": b"HTTP/1.1 302 Found\r\nLocation: http://inside.test/\r\nContent-Length: 0\r\n\r\n",
}
# a redirect whose own body never ends, whatever framing it is given
ENDLESS = {
    "/long": b"HTTP/1.1 302 Found\r\nLocation: /whole\r\n\r\n",
    "/long-sized": b"HTTP/1.1 301 Moved\r\nLocation: /long\r\nContent-Length: 100000\r\n\r\n",
    "/long-chunked": b"HTTP/1.1 307 Moved\r\nLocation: /long-sized\r\n"
    b"Transfer-Encoding: chunked\r\n\r\n5;note=",
    "/round": b"HTTP/1.1 302 Found\r\nLocation: /round\r\n\r\n",
    "/late-round": b"HTTP/1.1 302 Found\r\nLocation: /late-round\r\n\r\n",
}
BEFORE_THE_BODY = ["/status", "/header", "/hop", "/hop-body"]


@pytest.fixture(name="asked")
def _asked():
    return []


@pytest.fixture(name="site")
def _site(monkeypatch, asked):
    """A real server on this machine, whose address alone counts as public."""

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            first = self.rfile.readline()
            if not first.startswith(b"GET "):  # the start of a TLS handshake
                self.drip(b"\x16\x03\x03\x40\x00")
                return
            path, lines = first.split()[1].decode(), {}
            while (line := self.rfile.readline()) not in (b"\r\n", b""):
                name, _, value = line.decode().partition(":")
                lines[name.lower()] = value.strip()
            asked.append((path, lines))
            if path in WHOLE:
                self.wfile.write(WHOLE[path])
            else:
                if path == "/late-round":
                    done.wait(LIMIT / 2)  # each hop is in time, all of them together are not
                self.drip({**SLOW, **ENDLESS}[path])

        def drip(self, start):
            try:
                self.wfile.write(start)
                while not done.wait(0.02):
                    self.wfile.write(b"x")
            except OSError:
                pass  # the reader gave up, as it should

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True

    done = threading.Event()
    srv = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(
        ipaddress.IPv4Address, "is_global", property(lambda a: str(a) == "127.0.0.1")
    )
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    done.set()
    srv.shutdown()
    srv.server_close()


def ended(fn, *args, **kwargs):
    """What ``fn`` returned or raised, from a thread that is given up on after ``OUTER``."""
    got = []

    def run():
        try:
            got.append(fn(*args, **kwargs))
        except Exception as e:  # pylint: disable=broad-exception-caught
            got.append(e)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(OUTER)
    assert got, "still running long after its deadline"
    return got[0]


def timers_end():
    """Whether every timer thread has ended, given a moment: a cancelled one still has to wake."""
    end = time.monotonic() + OUTER
    while any(isinstance(t, threading.Timer) for t in threading.enumerate()):
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


@pytest.mark.parametrize("path", SLOW)
def test_a_fetch_ends_at_its_deadline_whatever_is_slow(site, path):
    start = time.monotonic()
    got = ended(net.get_public, site + path, timeout=30, deadline=LIMIT)
    assert isinstance(got, TimeoutError)
    assert LIMIT <= time.monotonic() - start < LIMIT + 2


def test_a_slow_tls_handshake_ends_at_the_deadline(site):
    link = site.replace("http:", "https:")
    assert isinstance(ended(net.open_public, link, deadline=LIMIT), TimeoutError)


@pytest.mark.parametrize("path", BEFORE_THE_BODY)
def test_open_public_ends_at_its_deadline_before_there_is_a_response(site, path):
    assert isinstance(ended(net.open_public, site + path, deadline=LIMIT), TimeoutError)


@pytest.mark.parametrize("path", ["/chunk-size", "/body", "/unsized"])
def test_a_body_cut_off_at_the_deadline_never_looks_whole(site, path):
    def read(name):
        with net.open_public(site + path, deadline=LIMIT) as r:
            while getattr(r, name)(1 << 16):
                pass

    for name in ("read", "read1", "readline"):
        assert isinstance(ended(read, name), TimeoutError)


def test_open_public_gives_a_file_an_hour_unless_the_caller_chooses(site):
    link = f"{site}/whole"
    with net.open_public(link) as r:
        left = r.watch.wait(None)
        assert left is not None and 3600 - OUTER < left <= 3600
    with net.open_public(link, deadline=None) as r:
        assert r.watch.wait(None) is None
    assert timers_end()


def test_read_public_ends_inside_a_chunk_size_line(site):
    def read():
        with net.open_public(f"{site}/chunk-size") as r:  # the read has the shorter limit
            return net.read_public(r, deadline=LIMIT)

    assert isinstance(ended(read), TimeoutError)


@pytest.mark.parametrize("path", ["/header", "/chunk-size", "/body"])
def test_a_file_not_whole_at_the_deadline_is_not_kept(site, tmp_path, path):
    got = ended(net.save_public, site + path, tmp_path / "abc", deadline=LIMIT)
    assert isinstance(got, TimeoutError)
    assert not list(tmp_path.iterdir())


def test_the_body_of_a_redirect_is_never_read(site, asked, tmp_path):
    link = f"{site}/long-chunked"  # three redirects, none of whose bodies ends
    assert ended(net.get_public, link, deadline=60) == b"GIF89a"
    assert [path for path, _ in asked] == ["/long-chunked", "/long-sized", "/long", "/whole"]
    assert ended(net.save_public, link, tmp_path / "abc", deadline=60) == "image/gif"

    def read():
        with net.open_public(link, deadline=None) as r:  # no deadline to end it
            return r.read()

    assert ended(read) == b"GIF89a"
    assert timers_end()


def test_redirects_in_a_circle_are_still_given_up_on(site, asked):
    got = ended(net.open_public, f"{site}/round", deadline=60)
    assert isinstance(got, urllib.error.HTTPError) and got.code == 302
    got.close()
    assert len(asked) == urllib.request.HTTPRedirectHandler.max_repeats + 1
    assert timers_end()


def test_every_redirect_shares_the_deadline(site, asked):
    got = ended(net.open_public, f"{site}/late-round", deadline=LIMIT)
    assert isinstance(got, TimeoutError)
    assert 1 <= len(asked) <= 3


def test_every_address_of_a_host_shares_the_deadline(monkeypatch):
    went = []

    def silent(_address, timeout, _source):
        went.append(timeout)
        time.sleep(0.1)
        raise TimeoutError("timed out")

    found = [(2, 1, 6, "", ("93.184.216.34", 80))] * 50
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **k: found)
    monkeypatch.setattr(net.socket, "create_connection", silent)
    got = ended(net.open_public, "http://many.test/", timeout=30, deadline=LIMIT)
    assert isinstance(got, TimeoutError)
    assert len(went) <= 4 and max(went) <= LIMIT


def test_a_fetch_in_time_is_whole_and_leaves_no_timer(site, tmp_path):
    for path in ("/whole", "/chunks", "/moved"):
        assert ended(net.get_public, site + path) == b"GIF89a"
        assert ended(net.save_public, site + path, tmp_path / "abc") == "image/gif"
        assert (tmp_path / "abc").read_bytes() == b"GIF89a"
    with net.open_public(f"{site}/whole", deadline=LIMIT) as r:
        assert r.read() == b"GIF89a"
        time.sleep(LIMIT + 0.05)
        assert r.read() == b""  # read whole in time, so nothing is late
    assert timers_end()


def test_a_read_in_time_leaves_the_rest_to_be_read(site):
    with net.open_public(f"{site}/whole", deadline=OUTER) as r:
        assert net.read_public(r, 3, deadline=LIMIT) == b"GIF"
        time.sleep(LIMIT + 0.05)
        assert r.read() == b"89a"


def test_the_body_of_an_error_can_still_be_read(site):
    with pytest.raises(urllib.error.HTTPError) as e:
        net.open_public(f"{site}/gone", deadline=OUTER)
    assert e.value.code == 404 and e.value.read() == b"none"
    e.value.close()
    assert timers_end()


def test_a_redirect_to_a_private_address_is_refused(site, asked, monkeypatch):
    went, connect, lookup = [], socket.create_connection, socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        if host == "inside.test":
            return [(2, 1, 6, "", ("10.0.0.5", 80))]
        return lookup(host, *args, **kwargs)

    def noted(address, *args):
        went.append(address[0])
        return connect(address, *args)

    monkeypatch.setattr(net.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(net.socket, "create_connection", noted)
    for more in ({}, {"deadline": OUTER}, {"headers": {"Host": "example.test"}}):
        with pytest.raises(ValueError, match="not a public address"):
            net.open_public(f"{site}/private", **more)
    assert set(went) == {"127.0.0.1"} and len(asked) == 3


def test_extra_headers_are_sent_and_replace_a_default(site, asked):
    more = {"If-None-Match": '"abc"', "referer": "https://example.test/", "User-Agent": "bare/1"}
    with net.open_public(f"{site}/moved", headers=more) as r:
        assert r.read() == b"GIF89a"
    assert [path for path, _ in asked] == ["/moved", "/whole"]
    for _, lines in asked:
        assert lines["if-none-match"] == '"abc"'
        assert lines["referer"] == "https://example.test/" and lines["user-agent"] == "bare/1"
    with pytest.raises(ValueError) as e:
        net.open_public(f"{site}/whole", headers={"X-Note": "two\nlines"})
    assert "x-note" in str(e.value) and "lines" not in str(e.value)


def test_a_feed_read_without_curl_has_a_deadline_for_its_body(site, monkeypatch):
    monkeypatch.setattr(collect.shutil, "which", lambda name: None)
    assert ended(collect.http_get, f"{site}/whole") == "GIF89a"
    assert isinstance(ended(collect.http_get, f"{site}/body", timeout=1), TimeoutError)
