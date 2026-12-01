"""What every outbound fetch shares: the name the app gives itself, links made safe to send,
the rule that a link taken from a shop's feed must lead to a public address, and ``request``
for the addresses an app configures itself.
"""

from __future__ import annotations

import base64
import email.utils
import http.client
import ipaddress
import json
import logging
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from . import __version__

log = logging.getLogger(__name__)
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


# --- request: a configured address, with retries -------------------------------------------


class RequestError(Exception):
    """Base of what ``request`` raises. The text is the method, the host and a reason, nothing
    else: no URL path or query, no credential, no proxy address, so it is safe to store. The
    attributes say more: ``status`` (last HTTP status, or None), ``attempts`` made, ``bytes_read``
    over every attempt (a metered proxy bills failed ones too) and ``response`` (set on
    ``StatusError``)."""

    status: int | None = None
    attempts: int = 0
    bytes_read: int = 0
    response: Response | None = None


class GaveUp(RequestError):
    """Every attempt failed, or the deadline came first."""


class ResponseTooLarge(RequestError):
    """The body is longer than ``max_bytes``. Never retried."""


class RedirectRefused(RequestError):
    """A redirect that leaves the host (or the scheme's safety), or that ``redirects`` does not
    allow. The ``Authorization`` header has not been sent anywhere else."""


class StatusError(RequestError):
    """An HTTP error status that is not worth retrying (or retries are off)."""


RETRY_STATUSES = frozenset({429, *range(500, 600)})
_IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE", "TRACE"})


@dataclass(frozen=True)
class Retry:
    """The retry policy. By default 3 attempts, a wait of 0.5 s then 1 s (doubling, up to
    ``backoff_max``, each cut by up to half at random), a ``Retry-After`` honoured up to
    ``retry_after_max`` seconds, and 120 s for the whole call. ``Retry(attempts=1)`` means no
    retry. ``statuses`` is what is retried (429 and every 5xx; a connection error or timeout
    always is). ``sleep``, ``clock`` and ``jitter`` are injectable so a test runs instantly."""

    attempts: int = 3
    backoff: float = 0.5
    backoff_max: float = 30.0
    retry_after_max: float = 60.0
    deadline: float = 120.0
    statuses: frozenset[int] = RETRY_STATUSES
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    clock: Callable[[], float] = field(default=time.monotonic, repr=False)
    jitter: Callable[[], float] = field(default=random.random, repr=False)


@dataclass
class Response:
    """``headers`` have lower-case names. ``bytes_read`` is the body bytes of every attempt, the
    failed ones too; ``elapsed`` is seconds for the whole call, waits included."""

    status: int
    headers: dict[str, str]
    body: bytes
    bytes_read: int
    attempts: int
    elapsed: float

    def json(self) -> Any:
        return json.loads(self.body)


class _SameHost(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to the same scheme, host and port, and only ``allowed`` times:
    anything else would carry the Authorization header to someone else."""

    def __init__(self, allowed: int):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        a, b = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if self.allowed <= 0 or (a.scheme, a.hostname, a.port) != (b.scheme, b.hostname, b.port):
            raise RedirectRefused(f"{req.get_method()} {a.hostname}: redirect refused")
        self.allowed -= 1
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _wait_from(header: str | None, ceiling: float) -> float:
    """Seconds a ``Retry-After`` asks for (a number or an HTTP date), cut to ``ceiling``."""
    if not header:
        return 0.0
    try:
        seconds = float(header)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(header)
            seconds = when.timestamp() - time.time()
        except (TypeError, ValueError):
            return 0.0
    return min(max(seconds, 0.0), ceiling)


def _check_value(name: str, value: str) -> None:
    if "\r" in value or "\n" in value:
        raise ValueError(f"{name} has a line break")  # not the value: it may be a secret


def request(
    method: str,
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    form: Mapping[str, Any] | None = None,
    json_body: Any = None,
    bearer: str | None = None,
    basic: tuple[str, str] | None = None,
    timeout: float = 30,
    max_bytes: int = 10_000_000,
    retry: Retry = Retry(),
    idempotent: bool | None = None,
    redirects: int = 0,
    proxy: str | Callable[[int], str] | None = None,
    user_agent: str | None = None,
    raise_for_status: bool = True,
) -> Response:
    """One HTTP call to an address the app itself configures (an API base, a job board), with
    bounded retries. For a link taken from a feed use ``get_public``, which pins every
    connection to a public address; this function connects wherever the URL says, and through
    ``proxy`` if given.

    The body is ``form`` (urlencoded) or ``json_body``, not both. ``bearer`` or ``basic``
    ``(user, password)`` set Authorization; they are never logged or put in an exception. A
    redirect is refused unless it stays on the same scheme, host and port and ``redirects``
    allows it, so credentials never follow a redirect elsewhere. The body must fit in
    ``max_bytes`` or ``ResponseTooLarge`` is raised; nothing is truncated.

    Retries (see ``Retry``): a connection error, a timeout or a status in ``retry.statuses``.
    A POST or PATCH is sent once unless ``idempotent=True`` says repeating it is safe
    (``idempotent=False`` stops a PUT being retried). ``proxy`` is an ``http://user:pass@host:port``
    URL, or a function of the attempt number returning one (a new session per attempt). It carries
    https targets by tunnelling. ``user_agent`` defaults to ``agent()``.

    An error status raises ``StatusError`` (or ``GaveUp`` once retries run out) unless
    ``raise_for_status=False``, which returns the response, retried or not; a connection
    failure always raises ``GaveUp``. Raises ``ValueError`` for a call that is wrongly made."""
    method = method.upper()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("not an http(s) URL")
    if form is not None and json_body is not None:
        raise ValueError("form and json_body are exclusive")
    if bearer is not None and basic is not None:
        raise ValueError("bearer and basic are exclusive")
    if retry.attempts < 1:
        raise ValueError("attempts must be at least 1")
    if params:
        query = urllib.parse.urlencode(params, doseq=True)
        parts = parts._replace(query=f"{parts.query}&{query}" if parts.query else query)
    host = parts.hostname
    target = urllib.parse.urlunsplit(parts._replace(fragment=""))

    head = {"User-Agent": user_agent or agent(), **(headers or {})}
    if bearer is not None:
        _check_value("bearer", bearer)
        head["Authorization"] = f"Bearer {bearer}"
    if basic is not None:
        _check_value("basic", basic[0] + basic[1])
        head["Authorization"] = "Basic " + base64.b64encode(":".join(basic).encode()).decode()
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form, doseq=True).encode()
        head.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif json_body is not None:
        data = json.dumps(json_body).encode()
        head.setdefault("Content-Type", "application/json")

    may_retry = method in _IDEMPOTENT if idempotent is None else idempotent
    attempts = retry.attempts if may_retry else 1
    start = retry.clock()
    deadline = start + retry.deadline
    total = 0

    def fail(cls: type[RequestError], text: str, n: int, status: int | None = None, resp=None):
        err = cls(f"{method} {host}: {text}")
        err.status, err.attempts, err.bytes_read, err.response = status, n, total, resp
        return err

    for n in range(1, attempts + 1):
        left = deadline - retry.clock()
        if left <= 0:
            raise fail(GaveUp, f"deadline of {retry.deadline:g}s passed", n - 1)
        handlers: list = [urllib.request.HTTPHandler(), urllib.request.HTTPSHandler()]
        proxy_url = proxy(n) if callable(proxy) else proxy
        if proxy_url:
            if urllib.parse.urlsplit(proxy_url).scheme != "http":
                raise ValueError("the proxy must be an http:// URL")
            handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
        handlers += [
            _SameHost(redirects),
            urllib.request.HTTPDefaultErrorHandler(),
            urllib.request.HTTPErrorProcessor(),
        ]
        opener = urllib.request.OpenerDirector()
        for h in handlers:
            opener.add_handler(h)
        req = urllib.request.Request(target, data=data, headers=head, method=method)
        why, status, resp, wait = "", None, None, 0.0
        try:
            try:
                r = opener.open(req, timeout=min(timeout, left))
            except urllib.error.HTTPError as e:  # an error status is a response, read it below
                r = e
            with r:
                status = r.status
                got = {k.lower(): v for k, v in r.headers.items()}
                declared = got.get("content-length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    raise fail(ResponseTooLarge, f"body over {max_bytes} bytes", n, status)
                body = r.read(max_bytes + 1)
            total += len(body)
            if len(body) > max_bytes:
                raise fail(ResponseTooLarge, f"body over {max_bytes} bytes", n, status)
            resp = Response(status, got, body, total, n, retry.clock() - start)
        except RedirectRefused as e:
            e.attempts, e.bytes_read = n, total
            raise
        except urllib.error.URLError as e:  # refused, unreachable, a connect timeout
            why = type(e.reason).__name__
        except (OSError, http.client.HTTPException) as e:  # a reset or timeout while reading
            why = type(e).__name__
        if resp is not None:
            status = resp.status
            if status < 400:
                return resp
            retryable = status in retry.statuses
            if not retryable or n == attempts:
                if not raise_for_status:
                    return resp
                if retryable and attempts > 1:
                    raise fail(
                        GaveUp, f"gave up after {n} attempts (HTTP {status})", n, status, resp
                    )
                raise fail(StatusError, f"HTTP {status}", n, status, resp)
            why = f"HTTP {status}"
            wait = _wait_from(got.get("retry-after"), retry.retry_after_max)
        if n == attempts:
            raise fail(GaveUp, f"gave up after {n} attempts ({why})", n, status)
        pause = min(retry.backoff_max, retry.backoff * 2 ** (n - 1)) * (0.5 + retry.jitter() / 2)
        pause = max(pause, wait)
        if retry.clock() + pause >= deadline:
            raise fail(GaveUp, f"deadline of {retry.deadline:g}s would pass ({why})", n, status)
        log.info("%s %s: attempt %d failed (%s), retrying in %.1fs", method, host, n, why, pause)
        retry.sleep(pause)
    raise AssertionError("unreachable")  # the loop returns or raises
