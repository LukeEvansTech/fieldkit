"""collect.http_get follows a redirect only to a public address, with curl and without it."""

import http.server
import ipaddress
import shutil
import socket
import threading
import urllib.error

import pytest
from fieldkit import collect, net

FEED = b'[{"id": 1}]\n[2]'  # a line break in the body is not where it ends
# path: where it redirects to; {port} is the server's own
MOVES = {
    "/relative": "feed?page=1",
    "/other-host": "http://www.shop.test:{port}/relative",
    "/to-loopback": "http://127.0.0.2:{port}/feed",
    "/to-private": "http://inside.test:{port}/feed",
    "/to-mixed": "http://mixed.test:{port}/feed",
    "/to-file": "file:///etc/hosts",
    "/round": "/round",
}
HOSTS = {
    "shop.test": ["127.0.0.1"],
    "www.shop.test": ["127.0.0.1"],
    "inside.test": ["10.0.0.5"],
    "mixed.test": ["127.0.0.1", "10.0.0.5"],
}


def resolve_with(monkeypatch, hosts):
    """Look names up in ``hosts``; anything else goes to the real lookup and its network guard."""
    lookup = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host in hosts:
            return [(2, 1, 6, "", (a, port)) for a in hosts[host]]
        return lookup(host, port, *args, **kwargs)

    monkeypatch.setattr(net.socket, "getaddrinfo", resolve)


@pytest.fixture(name="asked")
def _asked():
    return []


@pytest.fixture(name="site")
def _site(monkeypatch, asked):
    """A real server on this machine as shop.test. Its address alone counts as public."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # pylint: disable=invalid-name
            asked.append((self.headers["Host"].partition(":")[0], self.path, self.headers))
            moved = MOVES.get(self.path)
            body = b"moved\n" if moved else FEED
            self.send_response(302 if moved else 200)
            if moved:
                self.send_header("Location", moved.format(port=self.server.server_address[1]))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    resolve_with(monkeypatch, HOSTS)
    monkeypatch.setattr(
        ipaddress.IPv4Address, "is_global", property(lambda a: str(a) == "127.0.0.1")
    )
    yield f"http://shop.test:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture(name="by", params=["curl", "urllib"])
def _by(request, monkeypatch):
    """Which of its two ways http_get reads by. curl is the real one; it is told to connect to
    the server above, so it looks up no name and leaves this machine for nothing."""
    if request.param == "urllib":
        monkeypatch.setattr(collect.shutil, "which", lambda name: None)
    elif not shutil.which("curl"):
        pytest.skip("no curl here")
    return request.param


def test_redirects_to_public_addresses_are_followed(site, asked, by):
    assert by and collect.http_get(f"{site}/other-host") == FEED.decode()
    assert [(host, path) for host, path, _ in asked] == [
        ("shop.test", "/other-host"),
        ("www.shop.test", "/relative"),
        ("www.shop.test", "/feed?page=1"),
    ]
    for _, _, headers in asked:
        assert headers["User-Agent"] == net.agent() and headers["Referer"] is None
        assert headers["Accept"] == ("*/*" if by == "curl" else "application/json")


@pytest.mark.parametrize("path", ["/to-loopback", "/to-private", "/to-mixed"])
def test_a_redirect_to_an_address_that_is_not_public_is_refused(site, asked, by, path):
    with pytest.raises(ValueError, match="not a public address"):
        collect.http_get(site + path)
    assert by and [went for _, went, _ in asked] == [path]


def test_a_feed_that_is_not_at_a_public_address_is_refused(asked, by):
    for host in ("127.0.0.1", "[::1]", "localhost"):
        with pytest.raises(ValueError, match="not a public address"):
            collect.http_get(f"http://{host}/feed")
    assert by and not asked


def test_a_redirect_to_another_scheme_is_refused(site, by):
    with pytest.raises(ValueError if by == "curl" else urllib.error.HTTPError) as e:
        collect.http_get(f"{site}/to-file")
    if isinstance(e.value, urllib.error.HTTPError):
        e.value.close()  # ends its timer


def test_redirects_in_a_circle_are_given_up_on(site, asked, by):
    wanted = collect.CollectError if by == "curl" else urllib.error.HTTPError
    with pytest.raises(wanted) as e:
        collect.http_get(f"{site}/round")
    if isinstance(e.value, urllib.error.HTTPError):
        e.value.close()
    assert len(asked) <= collect.MAX_REDIRECTS + 1


@pytest.fixture(name="calls")
def _calls(tmp_path, monkeypatch):
    """A stand-in for curl, which redirects twice; returns the arguments of each call so far."""
    log = tmp_path / "log"
    fake = tmp_path / "curl"
    fake.write_text(f"""#!/bin/sh
printf '%s\\n' "$@" END >>"{log}"
for url; do :; done
case "$url" in
https://shop.test/feed) printf '\\nhttp://www.shop.test:8080/feed' ;;
http://www.shop.test:8080/feed) printf 'moved\\nhttps://[2606:4700::1]/feed' ;;
*) printf '[]\\n' ;;
esac
""")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    return lambda: [call.splitlines() for call in log.read_text().split("END\n")[:-1]]


def test_curl_is_told_where_to_connect_for_each_redirect(calls, monkeypatch):
    resolve_with(
        monkeypatch,
        {
            "shop.test": ["93.184.216.34", "2606:4700::2"],
            "www.shop.test": ["93.184.216.35"],
            "2606:4700::1": ["2606:4700::1"],
        },
    )
    assert collect.http_get("https://shop.test/feed", timeout=9) == "[]"
    made = calls()
    assert [call[-1] for call in made] == [
        "https://shop.test/feed",
        "http://www.shop.test:8080/feed",
        "https://[2606:4700::1]/feed",
    ]
    assert [call[call.index("--resolve") + 1] for call in made] == [
        "*:443:93.184.216.34,[2606:4700::2]",
        "*:8080:93.184.216.35",
        "*:443:[2606:4700::1]",
    ]
    for call in made:
        assert call[0] == "-q"
        assert call[call.index("--proto") + 1] == "=http,https"
        assert 0 < float(call[call.index("--max-time") + 1]) <= 9
        assert not {"-L", "-sSfL", "--location"} & set(call)


def test_every_redirect_of_a_curl_read_shares_the_time(calls, monkeypatch):
    resolve_with(monkeypatch, {"shop.test": ["93.184.216.34"], "www.shop.test": ["93.184.216.35"]})
    clock = iter([100.0, 100.0, 141.0])  # the start, then before each call
    monkeypatch.setattr(collect.time, "monotonic", lambda: next(clock, 141.0))
    with pytest.raises(TimeoutError):
        collect.http_get("https://shop.test/feed", timeout=40)
    assert len(calls()) == 1


def test_public_addresses_gives_every_address_or_none(monkeypatch):
    both = ["93.184.216.34", "2606:4700::1"]
    hosts = {"shop.test": both, "mixed.test": [*both, "10.0.0.5"], "none.test": []}
    resolve_with(monkeypatch, hosts)
    assert net.public_addresses("shop.test", 443) == both
    for host in ("mixed.test", "none.test", "127.0.0.1"):
        with pytest.raises(ValueError, match="not a public address"):
            net.public_addresses(host, 443)
