"""read_sizes: each feed read is counted by its size, and nothing else about it is kept."""

import codecs
import gzip
import http.server
import io
import json
import shutil
import subprocess
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor

import pytest
from fieldkit import collect, net, read_sizes

BODY = json.dumps([{"id": n, "name": "walnut" * 20} for n in range(2_100)]).encode()
KB_500 = 500_000  # the bucket BODY is in ends here


def counted(label=read_sizes.LABEL):
    """The buckets with a read in them, by largest size, and the reads stopped at the limit."""
    got = read_sizes.summary()[label]
    return {edge: count for edge, count in got["sizes"] if count}, got["stopped"]


@pytest.fixture(name="asked")
def _asked():
    return []


@pytest.fixture(name="site")
def _site(monkeypatch, asked):
    """A real server on this machine as shop.test. It answers in chunks at /chunked, and with
    gzip at /gzip or to a client that asks for it. /marked starts with a byte order mark,
    /moved leads to /plain, and /gone is a 404."""

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):  # pylint: disable=invalid-name
            asked.append(self.headers["Accept-Encoding"] or "")
            body = BODY
            self.send_response({"/moved": 302, "/gone": 404}.get(self.path, 200))
            if self.path == "/moved":
                self.send_header("Location", "/plain")
            if self.path == "/gzip" or "gzip" in asked[-1]:
                body = gzip.compress(BODY)
                self.send_header("Content-Encoding", "gzip")
            if self.path == "/marked":
                body = codecs.BOM_UTF8 + BODY
            self.send_header("Connection", "close")
            if self.path == "/chunked":
                self.send_header("Transfer-Encoding", "chunked")
                body = b"".join(
                    b"%x\r\n%s\r\n" % (len(part), part)
                    for part in (body[:100_000], body[100_000:], b"")
                )
            else:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass  # the reader stopped at its limit

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(net, "public_addresses", lambda _host, _port: ["127.0.0.1"])
    yield f"http://shop.test:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture(name="by", params=["curl", "urllib"])
def _by(request, monkeypatch):
    """Which of its two ways http_get reads by."""
    if request.param == "urllib":
        monkeypatch.setattr(collect.shutil, "which", lambda name: None)
    elif not shutil.which("curl"):
        pytest.skip("no curl here")


@pytest.mark.usefixtures("by")
@pytest.mark.parametrize("path", ["/plain", "/chunked"])
def test_a_whole_read_is_counted_by_the_size_of_its_body(site, asked, path):
    assert collect.http_get(site + path) == BODY.decode()
    assert counted() == ({KB_500: 1}, 0)
    assert "gzip" not in asked[0]


@pytest.mark.usefixtures("by")
def test_a_byte_order_mark_is_left_out_of_the_feed(site):
    assert json.loads(collect.http_get(site + "/marked")) == json.loads(BODY)


@pytest.mark.usefixtures("by")
def test_a_body_that_comes_compressed_is_counted_as_the_limit_counts_it(site):
    with pytest.raises(UnicodeDecodeError):  # neither way asks for gzip, or decodes it
        collect.http_get(site + "/gzip")
    assert len(gzip.compress(BODY)) < read_sizes.EDGES[0]
    assert counted() == ({read_sizes.EDGES[0]: 1}, 0)


@pytest.mark.usefixtures("by")
def test_a_read_stopped_at_the_limit_is_counted_apart(site):
    with pytest.raises(collect.CollectError, match="size limit"):
        collect.http_get(site + "/plain", limit=len(BODY) - 1)
    assert counted() == ({}, 1)
    assert collect.http_get(site + "/plain", limit=len(BODY))
    assert counted() == ({KB_500: 1}, 1)


@pytest.mark.usefixtures("by")
def test_a_read_that_failed_is_not_counted(monkeypatch):
    def refuse(_host, _port):
        raise ValueError("not a public address")

    monkeypatch.setattr(net, "public_addresses", refuse)
    with pytest.raises(ValueError):
        collect.http_get("http://shop.test/feed")
    assert not read_sizes.summary()


@pytest.mark.usefixtures("by")
def test_a_redirect_is_one_read_and_an_error_page_is_none(site, asked):
    with pytest.raises((subprocess.CalledProcessError, urllib.error.HTTPError)):
        collect.http_get(site + "/gone")
    assert not read_sizes.summary()
    assert collect.http_get(site + "/moved") == BODY.decode()
    assert len(asked) == 3
    assert counted() == ({KB_500: 1}, 0)


@pytest.mark.usefixtures("by")
def test_no_address_and_no_content_is_in_the_summary(site):
    collect.http_get(site + "/plain?token=hazel")
    collect.http_get(site + "/plain", label="shop feed")
    collect.http_get(site + "/plain", label=site + "/plain")  # an address is no label
    said = read_sizes.text()
    assert said.splitlines() == [
        "feed: 250 kB to 500 kB: 1, stopped at the limit: 0",
        "other: 250 kB to 500 kB: 1, stopped at the limit: 0",
        "shop feed: 250 kB to 500 kB: 1, stopped at the limit: 0",
    ]
    for word in ("http", "shop.test", "127.0.0.1", "plain", "hazel", "walnut"):
        assert word not in said + json.dumps(read_sizes.summary())


def test_woo_counts_each_page_under_the_label_it_is_given(monkeypatch):
    monkeypatch.setattr(collect.shutil, "which", lambda _name: None)
    monkeypatch.setattr(net, "open_public", lambda *_a, **_kw: io.BytesIO(b"[]"))
    assert not collect.woo("https://shop.test", pages=2, label="woo")
    assert not collect.woo("https://shop.test", pages=1)
    assert counted("woo") == ({read_sizes.EDGES[0]: 2}, 0)
    assert counted() == ({read_sizes.EDGES[0]: 1}, 0)


@pytest.mark.parametrize("place, edge", list(enumerate(read_sizes.EDGES)))
def test_a_bucket_ends_with_its_largest_size(place, edge):
    after = [*read_sizes.EDGES, None][place + 1]
    read_sizes.record(edge)
    read_sizes.record(edge + 1)
    assert counted() == ({edge: 1, after: 1}, 0)


def test_the_first_and_the_last_bucket_are_written_out():
    assert read_sizes.text() == "No feed read since the start."
    for size in (0, 1_000_000, 20_000_001, None):
        read_sizes.record(size)
    assert read_sizes.text() == (
        "feed: 0 kB to 250 kB: 1, 500 kB to 1 MB: 1, over 20 MB: 1, stopped at the limit: 1"
    )


def test_the_default_limit_is_the_end_of_a_bucket():
    assert collect.MAX_BODY in read_sizes.EDGES


@pytest.mark.parametrize("label", ["", "shop.test", "a:1", "a/b", "1st", "a\n", "a" * 31])
def test_a_label_of_another_form_is_counted_as_other(label):
    read_sizes.record(1, label)
    assert list(read_sizes.summary()) == [read_sizes.OTHER]


@pytest.mark.usefixtures("by")
@pytest.mark.parametrize("label", [None, 7, b"feed", ["feed"]])
def test_a_label_that_is_not_text_does_not_fail_the_read(site, label):
    assert collect.http_get(site + "/plain", label=label) == BODY.decode()
    with pytest.raises(collect.CollectError, match="size limit"):
        collect.http_get(site + "/plain", limit=5, label=label)
    assert counted(read_sizes.OTHER) == ({KB_500: 1}, 1)


def test_the_number_of_labels_is_capped():
    for n in range(read_sizes.MAX_LABELS + 5):
        read_sizes.record(1, f"feed {n}")
    got = read_sizes.summary()
    assert len(got) == read_sizes.MAX_LABELS + 1
    assert counted(read_sizes.OTHER) == ({read_sizes.EDGES[0]: 5}, 0)


def test_a_summary_is_a_copy():
    read_sizes.record(1)
    read_sizes.summary()[read_sizes.LABEL]["sizes"].clear()
    assert counted() == ({read_sizes.EDGES[0]: 1}, 0)


def test_reads_on_several_threads_are_all_counted(monkeypatch):
    monkeypatch.setattr(collect.shutil, "which", lambda _name: None)
    monkeypatch.setattr(net, "open_public", lambda *_a, **_kw: io.BytesIO(b"[1]"))

    def read(n):
        try:
            collect.http_get("https://shop.test/feed", limit=2 if n % 4 == 0 else 3)
        except collect.CollectError:
            pass
        read_sizes.summary()

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(read, range(400)))
    assert counted() == ({read_sizes.EDGES[0]: 300}, 100)
