"""open_public: a feed's link is read in pieces, and never reaches a private address."""

import http.server
import socket
import threading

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
