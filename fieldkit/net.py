"""What every outbound fetch shares: the name the app gives itself, links made safe to send,
and the rule that a link taken from a shop's feed must lead to a public address.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import urllib.parse
import urllib.request

from . import __version__

_AGENT = [f"fieldkit/{__version__} (+https://github.com/LukeEvansTech/fieldkit)"]


def agent() -> str:
    """The User-Agent of every request. It names the client: a shop that refuses a browser
    string from a script answers one that says what it is."""
    return _AGENT[0]


def set_agent(text: str) -> None:
    """Call once at start-up, e.g. ``"toys/1.2 (+https://github.com/me/toys)"``."""
    _AGENT[0] = text


def ascii_url(url: str) -> str:
    """The link with anything outside ASCII percent-encoded in its path and query. Shops name
    files in their own language; an encoded link is left as it is."""
    p = urllib.parse.urlsplit(url)
    keep = "/%:@!$&'()*+,;=~"
    return urllib.parse.urlunsplit(
        (
            p.scheme,
            p.netloc,
            urllib.parse.quote(p.path, safe=keep),
            urllib.parse.quote(p.query, safe=keep + "?"),
            "",
        )
    )


def _connect_public(address, timeout=socket.getdefaulttimeout(), source_address=None):
    """Open a socket to ``address`` only when every address its host resolves to is public,
    and connect to one of the addresses that was checked, not to the name again: a host that
    answers differently the second time gets no second answer."""
    host, port = address
    found = [i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    if not found or not all(ipaddress.ip_address(a).is_global for a in found):
        raise ValueError("not a public address")
    last: OSError | None = None
    for a in found:
        try:
            return socket.create_connection((a, port), timeout, source_address)
        except OSError as e:
            last = e
    raise last or OSError("no address answered")


# The connection classes take their socket from ``_create_connection``; TLS is wrapped round
# it afterwards under the host's own name, so certificate checks are unchanged.
class _PublicHTTP(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


class _PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


class _HTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PublicHTTP, req)


class _HTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPS, req)


# Built by hand, not with build_opener: that adds handlers for ftp and file links, which a
# redirect could name and which do not connect through the check above. It adds a proxy too,
# which would be the address connected to.
_OPENER = urllib.request.OpenerDirector()
for _handler in (
    _HTTP(),
    _HTTPS(),
    urllib.request.UnknownHandler(),  # any other kind of link is an error
    urllib.request.HTTPRedirectHandler(),
    urllib.request.HTTPDefaultErrorHandler(),
    urllib.request.HTTPErrorProcessor(),
):
    _OPENER.add_handler(_handler)


def get_public(url: str, referer: str = "", limit: int = 8_000_000, timeout: int = 30) -> bytes:
    """Up to ``limit`` bytes of a link taken from a feed. Raises ValueError unless the link is
    http(s) and it, and every redirect it leads through, resolves only to public addresses: a
    feed is someone else's text and must not reach a service inside the cluster."""
    url = ascii_url(url)
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("not an http(s) URL")
    req = urllib.request.Request(
        url, headers={"User-Agent": agent(), "Referer": ascii_url(referer) or url}
    )
    with _OPENER.open(req, timeout=timeout) as r:
        return r.read(limit)
