"""save_public and keep_original: a feed's file reaches the disk whole or not at all."""

import errno
import http.server
import io
import os
import socket
import threading
import time
import urllib.error

import pytest
from fieldkit import images, net
from PIL import Image

GIF = b"GIF89a" + b"g" * 200_000


def _picture(fmt):
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "blue").save(out, fmt)
    return out.getvalue()


JPEG, PNG = _picture("JPEG"), _picture("PNG")
# path: (status, kind, the length it claims or None for chunked, what it really sends)
ANSWERS = {
    "/a.gif": (200, "image/gif", len(GIF), GIF),
    "/page": (200, "text/html; charset=utf-8", 4, b"<p/>"),
    "/short.gif": (200, "image/gif", len(GIF), GIF[:1000]),
    "/chunked.gif": (200, "image/gif", None, b"3e8\r\n" + GIF[:10]),
    "/unsized.gif": (200, "image/gif", None, b"a\r\n0123456789\r\n0\r\n\r\n"),
    "/doubled.gif": (200, "image/gif", "5, 5", b"01234"),
    "/garbled.gif": (200, "image/gif", "abc", b"01234"),
    "/empty.gif": (200, "image/gif", 0, b""),
    "/gone.gif": (404, "text/plain", 2, b"no"),
    "/a.jpg": (200, "image/jpeg", len(JPEG), JPEG),
    "/png-named.jpg": (200, "application/octet-stream", len(PNG), PNG),
    "/short.jpg": (200, "image/jpeg", len(JPEG), JPEG[:-50]),
}


@pytest.fixture(name="site")
def _site(monkeypatch):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # pylint: disable=invalid-name
            status, kind, length, body = ANSWERS[self.path.partition("?")[0]]
            self.send_response(status)
            self.send_header("Content-Type", kind)
            if length is None:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(length))
            self.end_headers()
            self.wfile.write(body)  # HTTP/1.0: the connection shuts after it

        def log_message(self, *args):
            pass

    def as_if_public(address, timeout=None, source_address=None):  # the local server stands in
        return socket.create_connection(address, timeout, source_address)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(net, "_connect_public", as_if_public)
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_a_file_is_fetched_whole_and_named_for_what_the_server_says_it_is(site, tmp_path):
    path = tmp_path / "media" / "abc"
    assert net.save_public(f"{site}/a.gif", path, {"image/gif", "video/mp4"}) == "image/gif"
    assert path.read_bytes() == GIF
    assert net.save_public(f"{site}/page", path) == "text/html"  # no list: any kind
    assert net.save_public(f"{site}/unsized.gif", path, limit=10) == "image/gif"
    assert path.read_bytes() == b"0123456789"
    for name in ("doubled.gif", "garbled.gif"):  # a length that is no number: read to the end
        assert net.save_public(f"{site}/{name}", path) == "image/gif"
        assert path.read_bytes() == b"01234"
    assert [p.name for p in path.parent.iterdir()] == ["abc"]


def test_a_part_file_a_killed_fetch_left_is_removed_by_a_later_one(site, tmp_path):
    dead, live = tmp_path / ".abc.1.2.part", tmp_path / ".def.3.4.part"
    dead.write_bytes(b"half")
    live.write_bytes(b"half")
    os.utime(dead, (time.time() - 7200,) * 2)
    assert net.save_public(f"{site}/a.gif", tmp_path / "other") == "image/gif"
    assert sorted(p.name for p in tmp_path.iterdir()) == [".def.3.4.part", "other"]


@pytest.mark.parametrize(
    "name, error, keywords",
    [
        ("page", ValueError, {}),  # not a kind asked for
        ("a.gif", ValueError, {"limit": len(GIF) - 1}),  # too large, by what the server says
        ("unsized.gif", ValueError, {"limit": 5}),  # too large, found while reading
        ("short.gif", OSError, {}),  # ended before its length
        ("chunked.gif", OSError, {}),  # ended inside a piece
        ("empty.gif", OSError, {}),
        ("gone.gif", urllib.error.HTTPError, {}),
    ],
)
def test_a_refused_or_broken_answer_leaves_no_file(site, tmp_path, name, error, keywords):
    path = tmp_path / "abc"
    with pytest.raises(error):
        net.save_public(f"{site}/{name}", path, {"image/gif"}, **keywords)
    assert not list(tmp_path.iterdir())


def test_a_failed_fetch_keeps_the_file_already_there(site, tmp_path):
    path = tmp_path / "abc"
    path.write_bytes(b"whole")
    with pytest.raises(OSError):
        net.save_public(f"{site}/short.gif", path)
    assert path.read_bytes() == b"whole" and len(list(tmp_path.iterdir())) == 1


def test_nothing_is_fetched_while_the_disk_is_nearly_full(site, tmp_path):
    with pytest.raises(OSError) as e:
        net.save_public(f"{site}/a.gif", tmp_path / "abc", room=1 << 62)
    assert e.value.errno == errno.ENOSPC and not list(tmp_path.iterdir())
    assert net.save_public(f"{site}/a.gif", tmp_path / "abc", room=1) == "image/gif"


def test_a_private_address_is_not_saved(tmp_path):
    with pytest.raises(ValueError):
        net.save_public("http://127.0.0.1:9/a.gif", tmp_path / "abc")
    assert not list(tmp_path.iterdir())


def test_a_jpeg_is_kept_byte_for_byte_and_another_image_as_a_jpeg(site, tmp_path, caplog):
    folder = tmp_path / "img"
    name = images.keep_original(f"{site}/a.jpg", folder)
    assert name.endswith("-full.jpg") and (folder / name).read_bytes() == JPEG
    assert images.keep_original(f"{site}/a.jpg", folder) == name  # kept once
    assert images.cached_url(folder, name) == f"/img/{name}"
    other = images.keep_original(f"{site}/png-named.jpg", folder)
    assert other.endswith("-full.jpg") and other != name
    with Image.open(folder / other) as img:
        assert img.format == "JPEG" and img.size == (40, 30)
    assert sorted(p.name for p in folder.iterdir()) == sorted([name, other])
    for bad in ["a.gif", "short.jpg", "gone.gif?sig=secret-token", "page"]:
        assert images.keep_original(f"{site}/{bad}", folder) == ""
    assert images.keep_original(f"{site}/a.jpg", folder, limit=100) == ""
    assert images.keep_original("", folder) == ""
    assert len(list(folder.iterdir())) == 2  # no half file, no leftover
    assert "127.0.0.1" in caplog.text and "secret-token" not in caplog.text
