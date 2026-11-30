"""What every outbound fetch shares: the name the app gives itself, links made safe to send,
and the rule that a link taken from a shop's feed must lead to a public address.
"""

from __future__ import annotations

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


def check_public(url: str) -> None:
    """Raise ValueError unless the link is http(s) and its host resolves only to public
    addresses. A feed is someone else's text: a link in it must not reach a service inside
    the cluster."""
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("not an http(s) URL")
    # shortcut: checked once before the request, so a host that changes its answer between
    # this lookup and the connection is not caught.
    for info in socket.getaddrinfo(p.hostname, p.port or 443, proto=socket.IPPROTO_TCP):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("not a public address")


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_PublicRedirects)


def get_public(url: str, referer: str = "", limit: int = 8_000_000, timeout: int = 30) -> bytes:
    """Up to ``limit`` bytes of a link from a feed, followed through redirects that stay public."""
    url = ascii_url(url)
    check_public(url)
    req = urllib.request.Request(
        url, headers={"User-Agent": agent(), "Referer": ascii_url(referer) or url}
    )
    with _OPENER.open(req, timeout=timeout) as r:  # scheme and address checked above
        return r.read(limit)
