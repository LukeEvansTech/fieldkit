"""open_public: a feed's link is read in pieces, and never reaches a private address."""

import http.server
import socket
import threading
import time

import pytest
from fieldkit import net


@pytest.fixture
def server():
    body = b"x" * 300_000

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # pylint: disable=invalid-name
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/file.bin", body
    srv.shutdown()


def test_a_private_address_is_refused(server):
    url, _ = server
    with pytest.raises(ValueError):
        net.open_public(url)


def test_a_public_link_reads_in_pieces(server, monkeypatch):
    url, body = server

    def as_if_public(address, timeout=None, source_address=None):  # the local server stands in
        return socket.create_connection(address, timeout, source_address)

    monkeypatch.setattr(net, "_connect_public", as_if_public)
    got = b""
    with net.open_public(url) as r:
        while chunk := r.read(65536):
            got += chunk
    assert got == body
    assert net.get_public(url, limit=10) == body[:10]


def test_only_http_links():
    with pytest.raises(ValueError):
        net.open_public("file:///etc/passwd")


@pytest.fixture
def dripping(monkeypatch):
    """A real server that sends a byte every 50 ms for 5 s: no read ever times out."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # pylint: disable=invalid-name
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass  # the reader gave up, as it should

        def log_message(self, *args):
            pass

    def as_if_public(address, timeout=None, source_address=None):
        return socket.create_connection(address, timeout, source_address)

    monkeypatch.setattr(net, "_connect_public", as_if_public)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/drip"
    srv.shutdown()


def test_a_dripping_server_meets_the_deadline(dripping):
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        net.get_public(dripping, timeout=2, deadline=0.3)
    assert time.monotonic() - start < 2
    with net.open_public(dripping, timeout=2) as r, pytest.raises(TimeoutError):
        net.read_public(r, deadline=0.3)


def test_a_body_inside_the_deadline_is_read_to_the_limit(dripping):
    assert net.get_public(dripping, limit=3, timeout=2, deadline=2) == b"xxx"
    with net.open_public(dripping, timeout=2) as r:
        assert net.read_public(r, 2, deadline=2) == b"xx"


def test_one_ask_under_another_agent_leaves_the_global_alone(monkeypatch, tmp_path):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # pylint: disable=invalid-name
            seen.append(self.headers["User-Agent"])
            self.send_response(200)
            self.send_header("Content-Type", "image/gif")
            self.send_header("Content-Length", "3")
            self.end_headers()
            self.wfile.write(b"gif")

        def log_message(self, *args):
            pass

    def as_if_public(address, timeout=None, source_address=None):
        return socket.create_connection(address, timeout, source_address)

    monkeypatch.setattr(net, "_connect_public", as_if_public)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url, before = f"http://127.0.0.1:{srv.server_port}/a.gif", net.agent()
    try:
        with net.open_public(url, user_agent="bare/1") as r:
            r.read()
        net.get_public(url, user_agent="bare/2")
        net.save_public(url, tmp_path / "a.gif", user_agent="bare/3")
        net.get_public(url)
    finally:
        srv.shutdown()
    assert seen == ["bare/1", "bare/2", "bare/3", before]
    assert net.agent() == before
