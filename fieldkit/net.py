"""What every outbound fetch shares: the name the app gives itself, links made safe to send,
the rule that a link taken from a shop's feed must lead to a public address, and ``request``
for the addresses an app configures itself.
"""

from __future__ import annotations

import base64
import contextlib
import email.utils
import errno
import functools
import http.client
import ipaddress
import json
import logging
import os
import random
import re
import shutil
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Iterator, Mapping, ParamSpec

from . import __version__, traces

log = logging.getLogger(__name__)
_AGENT = [f"fieldkit/{__version__} (+https://github.com/LukeEvansTech/fieldkit)"]


def agent() -> str:
    """The User-Agent of every request. It names the client: a shop that refuses a browser
    string from a script answers one that says what it is."""
    return _AGENT[0]


def set_agent(text: str) -> None:
    """Call once at start-up, e.g. ``"okimono/1.2 (+https://github.com/me/okimono)"``."""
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


class _Watchdog:
    """A time limit on a whole exchange. http.client blocks inside its own reads (the status
    line, headers, chunk framing, a proxy's CONNECT, the TLS handshake), where no check of mine
    can run, so at the limit a timer shuts every socket held here down and the blocked call
    returns. It then raises or takes what came for a whole answer: look at ``hit`` after it.
    The timer runs only while a socket is held."""

    def __init__(self, seconds: float | None = None) -> None:
        self.hit = threading.Event()
        self._due = None if seconds is None else time.monotonic() + seconds
        self._socks: list[socket.socket] = []
        self._timer: threading.Timer | None = None
        self._lock = threading.RLock()  # a response the collector closes may drop() inside hold()

    def hold(self, sk: socket.socket) -> socket.socket:
        """Watch ``sk``; returns the handle to ``forget`` it by, which TLS does not detach."""
        handle = sk.dup()
        with self._lock:
            self._socks.append(handle)
            if self._timer is None:
                self._start()
        return handle

    def forget(self, handle: socket.socket) -> None:
        with self._lock:
            self._socks.remove(handle)
        handle.close()

    def drop(self) -> None:
        """Shut down and close every handle, so a server stops sending; the limit stays for the
        next socket held."""
        with self._lock:
            self._stop()
            self._shut()
            for sk in self._socks:
                sk.close()
            self._socks.clear()

    def wait(self, timeout: float | None) -> float | None:
        """``timeout`` cut to the time left; TimeoutError when there is none."""
        if self._due is None:
            return timeout
        left = self._due - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        return left if timeout is None else min(timeout, left)

    def over(self) -> bool:
        return self.hit.is_set() or (self._due is not None and time.monotonic() >= self._due)

    @contextlib.contextmanager
    def within(self, seconds: float) -> Iterator[None]:
        """A limit of ``seconds`` from now for the block, unless the one there is ends sooner."""
        before, due = self._due, time.monotonic() + seconds
        if before is not None and before <= due:
            yield
            return
        self._move(due)
        try:
            yield
        finally:
            self._move(before)

    def _move(self, due: float | None) -> None:
        with self._lock:
            self._stop()
            self._due = due
            if self._socks:
                self._start()

    def _start(self) -> None:
        if self._due is not None:
            self._timer = threading.Timer(max(0.0, self._due - time.monotonic()), self._expire)
            self._timer.daemon = True
            self._timer.start()

    def _stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _expire(self) -> None:
        with self._lock:
            if threading.current_thread() is self._timer:  # else stopped just as it went off
                self.hit.set()
                self._shut()

    def _shut(self) -> None:
        for sk in self._socks:
            try:
                sk.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


# The watchdog of the ``open_public`` this thread is in. urllib makes the connections, one for
# each redirect, and hands them nothing of the caller's but ``timeout``.
_WATCHDOG: ContextVar[_Watchdog | None] = ContextVar("_WATCHDOG", default=None)


def public_addresses(host: str | None, port: int) -> list[str]:
    """Every address ``host`` resolves to. Raises ValueError unless all of them are public.
    Connect to one of these, not to the name again: see ``_connect_public``."""
    found = [str(i[4][0]) for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    if not found or not all(ipaddress.ip_address(a).is_global for a in found):
        raise ValueError("not a public address")
    return found


def _connect_public(address, timeout=socket.getdefaulttimeout(), source_address=None):
    """Open a socket to ``address`` only when every address its host resolves to is public,
    and connect to one of the addresses that was checked, not to the name again: a host that
    answers differently the second time gets no second answer."""
    host, port = address
    found = public_addresses(host, port)
    last: OSError | None = None
    watch = _WATCHDOG.get()
    for a in found:
        try:
            if watch is None:
                return socket.create_connection((a, port), timeout, source_address)
            sk = socket.create_connection((a, port), watch.wait(timeout), source_address)
            watch.hold(sk)
            return sk
        except OSError as e:
            last = e
    raise last or OSError("no address answered")


def _in_time(name: str) -> Callable[..., Any]:
    """The HTTPResponse method ``name``, raising TimeoutError once the watchdog has hit: a body
    it cut short can look like one that ended."""
    method = getattr(http.client.HTTPResponse, name)

    @functools.wraps(method)
    def read(self, *args, **kwargs):
        try:
            got = method(self, *args, **kwargs)
        except Exception as e:
            if self.watch.hit.is_set():
                raise TimeoutError("deadline") from e
            raise
        if self.watch.hit.is_set():
            raise TimeoutError("deadline")
        return got

    return read


class _PublicResponse(http.client.HTTPResponse):
    """A response under a watchdog, which lets go of the socket when the response does."""

    def __init__(self, *args, watch: _Watchdog, **kwargs):
        self.watch = watch
        super().__init__(*args, **kwargs)

    read = _in_time("read")
    read1 = _in_time("read1")
    readinto = _in_time("readinto")
    readline = _in_time("readline")
    peek = _in_time("peek")

    def _close_conn(self):
        try:
            super()._close_conn()
        finally:
            self.watch.drop()


def _watched(conn: Any) -> None:
    """Connect ``conn`` to public addresses only, and put its response under the watchdog of the
    ``open_public`` that is making it."""
    conn._create_connection = _connect_public  # pylint: disable=protected-access
    if watch := _WATCHDOG.get():
        conn.response_class = functools.partial(_PublicResponse, watch=watch)


# The connection classes take their socket from ``_create_connection``; TLS is wrapped round
# it afterwards under the host's own name, so certificate checks are unchanged.
class _PublicHTTP(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _watched(self)


class _PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _watched(self)


class _HTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PublicHTTP, req)


class _HTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPS, req)


class _Redirect(urllib.request.HTTPRedirectHandler):
    """Closes the answer of a redirect before the next request, with its body unread: only the last
    answer is the caller's, and only that one is read under the caller's size limit."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        fp.close()  # the handler's own read() after this finds nothing left
        return new


# Built by hand, not with build_opener: that adds handlers for ftp and file links, which a
# redirect could name and which do not connect through the check above. It adds a proxy too,
# which would be the address connected to.
_OPENER = urllib.request.OpenerDirector()
for _handler in (
    _HTTP(),
    _HTTPS(),
    urllib.request.UnknownHandler(),  # any other kind of link is an error
    _Redirect(),
    urllib.request.HTTPDefaultErrorHandler(),
    urllib.request.HTTPErrorProcessor(),
):
    _OPENER.add_handler(_handler)


FILE_DEADLINE = 3600.0  # seconds for a file read in pieces, including redirects


def open_public(  # pylint: disable=too-many-arguments
    url: str,
    referer: str = "",
    timeout: int = 30,
    *,
    user_agent: str | None = None,
    headers: Mapping[str, str] | None = None,
    deadline: float | None = FILE_DEADLINE,
):
    """The response to a link taken from a feed, open to be read in pieces (a file too large to
    hold in memory); use it in a ``with``. Raises ValueError unless the link is http(s) and it,
    and every redirect it leads through, resolves only to public addresses: a feed is someone
    else's text and must not reach a service inside the cluster. ``user_agent`` defaults to
    ``agent()``: give another to ask again a site that answers 403 to the first. ``headers`` are
    sent as well (``If-None-Match``), in place of a default of the same name (an empty ``Referer``
    sends none); every redirect is sent them too, so never a credential. The body of a redirect is
    never read.

    ``timeout`` is the longest silence. ``deadline`` is the seconds the whole exchange may take,
    from this call to the last byte the caller reads, redirects included (a name lookup is the
    one wait it cannot interrupt); past it, this call or the read under way raises
    TimeoutError. The default is one hour, as for ``save_public``. Pass None explicitly for
    no overall limit."""
    url = ascii_url(url)
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("not an http(s) URL")
    head = {"user-agent": user_agent or agent(), "referer": ascii_url(referer) or url}
    head.update(_checked(headers or {}))
    if not head["referer"]:
        del head["referer"]
    req = urllib.request.Request(url, headers=head)
    watch = _Watchdog(deadline)
    token = _WATCHDOG.set(watch)
    try:
        answer = _OPENER.open(req, timeout=timeout)
    except Exception as e:
        late = watch.over()
        if late or not isinstance(e, urllib.error.HTTPError):  # whose body may still be read
            watch.drop()
        if late:
            raise TimeoutError("deadline") from e
        raise
    finally:
        _WATCHDOG.reset(token)
    if watch.over():  # headers cut short by the watchdog look like whole ones
        answer.close()
        raise TimeoutError("deadline")
    return answer


def read_public(r, limit: int = 8_000_000, deadline: float = 120.0) -> bytes:
    """Up to ``limit`` bytes of an open ``open_public`` response, or TimeoutError once the read
    has taken ``deadline`` seconds: its ``timeout`` starts again with every byte that comes, so
    alone it does not bound the read. A ``deadline`` given to ``open_public`` still holds."""
    # The watchdog ends a read of an open_public response on time. Any other response has none:
    # there the clock is read between pieces only, and one piece can take longer than a timeout.
    watch = r.watch if isinstance(r, _PublicResponse) else _Watchdog()
    out, end = bytearray(), time.monotonic() + deadline
    with watch.within(deadline):
        while len(out) < limit and (part := r.read1(min(65_536, limit - len(out)))):
            out += part
            if time.monotonic() > end:
                raise TimeoutError("deadline")
    return bytes(out)


def get_public(  # pylint: disable=too-many-arguments
    url: str,
    referer: str = "",
    limit: int = 8_000_000,
    timeout: int = 30,
    deadline: float = 120.0,
    *,
    user_agent: str | None = None,
) -> bytes:
    """Up to ``limit`` bytes of a link taken from a feed, by ``open_public``. ``timeout`` is the
    longest silence and ``deadline`` the seconds the whole exchange may take, from
    connecting to the last byte."""
    with open_public(url, referer, timeout, user_agent=user_agent, deadline=deadline) as r:
        return read_public(r, limit, deadline)


def save_public(  # pylint: disable=too-many-arguments
    url: str,
    path: Path,
    kinds: Collection[str] | None = None,
    *,
    referer: str = "",
    limit: int = 500_000_000,
    room: int = 0,
    timeout: int = 30,
    deadline: float = FILE_DEADLINE,
    user_agent: str | None = None,
) -> str:
    """A link taken from a feed, fetched to ``path`` in pieces by ``open_public``: an original
    or a video too large to hold in memory. Returns the kind the server names (``image/gif``).

    The file is written beside ``path`` under a hidden ``.part`` name and moved into place only
    when it is whole, so ``path`` is the whole file or is not there. Raises ValueError for an
    answer that will be no better asked again: a link that is not public, a kind outside
    ``kinds`` (None takes any), a file longer than ``limit``. Raises OSError for one that may
    be: the server's own error (``urllib.error.HTTPError``), an answer that ends early or is
    empty, one not whole ``deadline`` seconds after the call (TimeoutError; the default hour is
    500 MB at about 1.1 Mbit/s), a disk with less than ``room`` bytes free (the database often
    shares it). A part file a killed process left in the folder is removed once it has been
    untouched an hour."""
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.glob(".*.part"):  # a kill runs no ``finally``, and the name is hidden
        try:
            # shortcut: an hour untouched means dead, raise it for a ``timeout`` past an hour
            if time.time() - old.stat().st_mtime > 3600:
                old.unlink()
        except OSError:  # another fetch finished or swept it first
            pass
    if room and shutil.disk_usage(path.parent).free < room:
        raise OSError(errno.ENOSPC, "too little room left")
    # hidden, so images.mount never serves half a file; two writers never share one
    part = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        with open_public(url, referer, timeout, user_agent=user_agent, deadline=deadline) as answer:
            kind: str = answer.headers.get_content_type()
            length = answer.headers.get("Content-Length") or ""
            # a doubled or garbled length is no length: the answer is read to its end
            size = int(length) if length.isascii() and length.isdigit() else 0
            if kinds is not None and kind not in kinds:
                raise ValueError("not a kind asked for")
            if size > limit:
                raise ValueError("too large")
            done = 0
            with part.open("wb") as f:
                while piece := answer.read(1 << 16):
                    done += len(piece)
                    if done > limit:
                        raise ValueError("too large")
                    f.write(piece)
        if not done or done < size:
            raise OSError("cut short")
        part.replace(path)
    except http.client.HTTPException as e:  # a chunked answer that stops mid-piece
        raise OSError("cut short") from e
    finally:
        part.unlink(missing_ok=True)
    return kind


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


class BadRequest(RequestError, ValueError):
    """The call itself is wrong (a header that is not valid, both ``form`` and ``json_body``).
    It names the header, never its value."""


class GaveUp(RequestError):
    """Every attempt failed, or the deadline came first."""


class ResponseTooLarge(RequestError):
    """The body is longer than ``max_bytes``. Never retried."""


class RedirectRefused(RequestError):
    """A redirect that leaves the host, or that ``redirects`` or the method does not allow. The
    ``Authorization`` header has not been sent anywhere else."""


class StatusError(RequestError):
    """An HTTP error status that is not worth retrying (or retries are off)."""


# provider -> (host, port); the account's options go on the end of the password
_ROTATING = {"iproyal": ("geo.iproyal.com", 12321)}


def rotating_proxy(provider: str, username: str, password: str, country: str = "gb") -> str | None:
    """The ``proxy`` URL of a rotating residential account, for ``request``: every connection
    leaves from a new address in ``country``. None when ``provider`` is empty or ``none`` (go
    direct). A provider that is named but unknown, or has no credentials, is a ``BadRequest``
    rather than a silent direct fetch. The URL holds the credentials: never log or store it."""
    if provider in ("", "none"):
        return None
    if provider not in _ROTATING or not (username and password):
        raise BadRequest("the proxy provider is unknown or its credentials are missing")
    host, port = _ROTATING[provider]
    pair = (username, f"{password}_country-{country}")
    user, secret = (urllib.parse.quote(x, safe="!~*()'") for x in pair)
    return f"http://{user}:{secret}@{host}:{port}"


RETRY_STATUSES = frozenset({429, *range(500, 600)})
_IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE", "TRACE"})
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_MAX_INTERIM = 10
_BODILESS = ("GET", "HEAD")
_FRAMING = frozenset({"content-length", "transfer-encoding", "content-type", "content-encoding"})
_TOKEN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_BAD_VALUE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")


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
    """``headers`` have lower-case names. ``bytes_read`` is the body bytes received over every
    attempt, the failed ones too; ``elapsed`` is seconds for the whole call, waits included."""

    status: int
    headers: dict[str, str]
    body: bytes
    bytes_read: int
    attempts: int
    elapsed: float

    def json(self) -> Any:
        return json.loads(self.body)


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


def _checked(head: Mapping[str, str]) -> dict[str, str]:
    """Header names in lower case, each name and value valid to send. A bad one is named by its
    name only: its value may be a secret."""
    out: dict[str, str] = {}
    for name, value in head.items():
        key = str(name).lower()
        ok = _TOKEN.match(key) and isinstance(value, str) and not _BAD_VALUE.search(value)
        try:
            if ok:
                value.encode("latin-1")
        except UnicodeEncodeError:
            ok = False
        if not ok:
            raise BadRequest(f"header {key[:40]!r} is not valid")
        out[key] = value
    return out


class _Reader:
    """Hands an HTTPResponse an existing reader in place of a socket to make one from."""

    def __init__(self, fp):
        self.fp = fp

    def makefile(self, _mode):
        return self.fp


def _origin(url: str) -> tuple[str, str | None, int | None]:
    p = urllib.parse.urlsplit(url)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


def _connection(url, proxy_url, timeout, context, create):
    """A connection for ``url`` and the headers it needs, through an http:// proxy when given: a
    plain target is asked for by its full URL, an https one through a CONNECT tunnel verified
    against its own name. ``create`` opens every socket, so the watchdog can reach it."""
    p = urllib.parse.urlsplit(url)
    extra: dict[str, str] = {}
    if not proxy_url:
        host, port, tls = p.hostname, p.port, p.scheme == "https"
    else:
        q = urllib.parse.urlsplit(proxy_url)
        if q.scheme != "http" or not q.hostname:
            raise BadRequest("the proxy must be an http:// URL")
        host, port, tls = q.hostname, q.port or 80, p.scheme == "https"
        if q.username is not None:
            pair = f"{urllib.parse.unquote(q.username)}:{urllib.parse.unquote(q.password or '')}"
            extra["Proxy-Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    if tls:
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=context
        )
        if proxy_url:
            conn.set_tunnel(p.hostname, p.port or 443, extra)
            extra = {}  # for the proxy's CONNECT only, not for the target
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn._create_connection = create  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return conn, extra


P = ParamSpec("P")


def _guarded(fn: Callable[P, Response]) -> Callable[P, Response]:
    """Nothing leaves ``request`` but a ``RequestError``: an exception from a lower layer can
    quote a header value, a URL or a proxy address, so only its type name is kept."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> Response:
        try:
            return fn(*args, **kwargs)
        except RequestError:
            raise
        except Exception as e:  # pylint: disable=broad-exception-caught
            kind = type(e).__name__
        method = str(kwargs.get("method", args[0] if args else "")).upper()
        raise RequestError(f"{method} request failed ({kind})")  # outside the handler: no context

    return wrapper


@_guarded
@traces.span("http.request")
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
    context: ssl.SSLContext | None = None,
) -> Response:
    """One HTTP call to an address the app itself configures (an API base, a job board), with
    bounded retries. For a link taken from a feed use ``get_public``, which pins every
    connection to a public address; this function connects wherever the URL says, and through
    ``proxy`` if given.

    The body is ``form`` (urlencoded) or ``json_body``, not both. ``bearer`` or ``basic``
    ``(user, password)`` set Authorization; they are never logged or put in an exception, and
    header names are case-insensitive. A redirect is refused unless it stays on the same scheme,
    host and port and ``redirects`` allows it, so credentials never follow a redirect elsewhere.
    A 303 turns any method but HEAD into a GET, and a 301 or 302 does so for a POST; the body is
    dropped with its headers. Any other redirect repeats the method and body, so it is refused
    unless a retry would be allowed (see below). The body must fit in ``max_bytes`` or ``ResponseTooLarge``
    is raised; nothing is truncated, and a body shorter than its Content-Length is a failed
    attempt. ``Retry.deadline`` bounds the whole call: a watchdog closes the sockets at the deadline, so
    even a server that trickles its headers cannot hold it (a name lookup is the one wait it
    cannot interrupt).

    Retries (see ``Retry``): a connection error, a timeout or a status in ``retry.statuses``.
    Only GET, HEAD, OPTIONS, PUT, DELETE and TRACE are retried by default; any other method (POST,
    PATCH) is sent once unless ``idempotent=True`` says repeating it is safe, and
    ``idempotent=False`` turns every automatic retry off, whatever the method. ``proxy`` is an
    ``http://user:pass@host:port``    URL, or a function of the attempt number returning one (a new session per attempt). It carries
    https targets through a CONNECT tunnel; ``context`` is the SSL context (default: verify
    against the system roots). ``user_agent`` defaults to ``agent()``.

    An error status raises ``StatusError`` (or ``GaveUp`` once retries run out) unless
    ``raise_for_status=False``, which returns the response, retried or not; a connection
    failure always raises ``GaveUp``. A wrongly made call raises ``BadRequest`` (a ``ValueError``).
    """
    method = method.upper()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BadRequest("not an http(s) URL")
    if form is not None and json_body is not None:
        raise BadRequest("form and json_body are exclusive")
    if bearer is not None and basic is not None:
        raise BadRequest("bearer and basic are exclusive")
    if retry.attempts < 1:
        raise BadRequest("attempts must be at least 1")
    if params:
        query = urllib.parse.urlencode(params, doseq=True)
        parts = parts._replace(query=f"{parts.query}&{query}" if parts.query else query)
    host = parts.hostname
    target = urllib.parse.urlunsplit(parts._replace(fragment=""))

    head = {"user-agent": user_agent or agent(), "connection": "close"}
    head.update({str(k).lower(): v for k, v in (headers or {}).items()})
    if bearer is not None:
        head["authorization"] = f"Bearer {bearer}"
    if basic is not None:
        head["authorization"] = "Basic " + base64.b64encode(":".join(basic).encode()).decode()
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form, doseq=True).encode()
        head.setdefault("content-type", "application/x-www-form-urlencoded")
    elif json_body is not None:
        data = json.dumps(json_body).encode()
        head.setdefault("content-type", "application/json")
    head = _checked(head)

    may_retry = method in _IDEMPOTENT if idempotent is None else idempotent
    attempts = retry.attempts if may_retry else 1
    start = retry.clock()
    deadline = start + retry.deadline
    total = 0  # body bytes as they arrive, over every attempt

    def fail(cls: type[RequestError], text: str, n: int, status: int | None = None, resp=None):
        err = cls(f"{method} {host}: {text}")
        err.status, err.attempts, err.bytes_read, err.response = status, n, total, resp
        return err

    def left_for(n: int) -> float:
        left = deadline - retry.clock()
        if left <= 0:
            raise fail(GaveUp, f"deadline of {retry.deadline:g}s passed", n)
        return left

    # What a redirect does, by status and method (the body is dropped with its framing headers
    # whenever the method becomes GET):
    #   303      any method but HEAD -> GET; GET and HEAD stay
    #   301/302  POST -> GET; GET and HEAD stay; PUT, DELETE, PATCH and the rest keep their
    #            method and body, but only if repeating is allowed (``may_retry``), else refused
    #   307/308  every method kept with its body, only if repeating is allowed, else refused
    def redirected(status: int, cur_method: str, n: int) -> str:
        if status == 303 or (status in (301, 302) and cur_method == "POST"):
            return cur_method if cur_method in _BODILESS else "GET"
        if cur_method in _BODILESS and status in (301, 302):
            return cur_method
        if not may_retry:
            raise fail(RedirectRefused, "redirect would repeat the request", n)
        return cur_method

    def hops(n: int, create, drop) -> Response:
        nonlocal total
        proxy_url = proxy(n) if callable(proxy) else proxy
        cur_url, cur_method, cur_data, cur_head, left_hops = target, method, data, head, redirects
        while True:
            conn, extra = _connection(
                cur_url, proxy_url, min(timeout, left_for(n)), context, create
            )
            resp = None
            try:
                p = urllib.parse.urlsplit(cur_url)
                where = cur_url
                if not (proxy_url and p.scheme == "http"):
                    where = (p.path or "/") + (f"?{p.query}" if p.query else "")
                conn.request(cur_method, where, body=cur_data, headers={**cur_head, **extra})
                resp = conn.getresponse()
                interim = 0
                while 100 <= resp.status < 200:  # http.client skips only 100: read past the rest
                    interim += 1
                    if interim > _MAX_INTERIM:
                        raise fail(StatusError, "too many informational responses", n)
                    if resp.status == 101:
                        raise fail(StatusError, "HTTP 101: a protocol switch is refused", n, 101)
                    fp, resp.fp = resp.fp, None  # its reader may hold bytes read ahead: keep it
                    resp = conn.response_class(_Reader(fp), method=cur_method)
                    resp.begin()
                status = resp.status
                moved = resp.getheader("Location")
                if status in _REDIRECTS and moved:
                    nxt = urllib.parse.urldefrag(urllib.parse.urljoin(cur_url, moved))[0]
                    if left_hops <= 0 or _origin(nxt) != _origin(cur_url):
                        raise fail(RedirectRefused, "redirect refused", n)
                    new_method = redirected(status, cur_method, n)
                    if new_method != cur_method or (
                        cur_data is not None and new_method in _BODILESS
                    ):
                        cur_data = None  # dropped with everything that describes it
                        cur_head = {k: v for k, v in cur_head.items() if k not in _FRAMING}
                    cur_method, cur_url, left_hops = new_method, nxt, left_hops - 1
                    continue  # the redirect's body is never read: the connection closes
                got = {k.lower(): v for k, v in resp.getheaders()}
                expected = resp.length  # what http.client parsed: None when chunked or unknown
                if expected is not None and expected > max_bytes:
                    raise fail(ResponseTooLarge, f"body over {max_bytes} bytes", n, status)
                chunks: list[bytes] = []
                size = 0
                while expected != 0:  # a HEAD, 204 or 304 has nothing to read
                    left = left_for(n)
                    if conn.sock:
                        conn.sock.settimeout(min(timeout, left))
                    try:
                        chunk = resp.read1(65536)
                    except http.client.IncompleteRead as e:
                        total += len(e.partial)
                        raise
                    if not chunk:
                        break
                    total += len(chunk)
                    size += len(chunk)
                    if size > max_bytes:
                        raise fail(ResponseTooLarge, f"body over {max_bytes} bytes", n, status)
                    chunks.append(chunk)
                if expected is not None and size < expected:
                    raise http.client.IncompleteRead(b"".join(chunks), expected - size)
                return Response(status, got, b"".join(chunks), total, n, retry.clock() - start)
            finally:
                if resp is not None:
                    resp.close()
                conn.close()
                drop()  # this hop's sockets are done: shut down, so a server stops sending

    def attempt(n: int) -> Response:
        """One try, under a watchdog that ends it at the deadline whatever it is blocked in."""
        watch = _Watchdog(left_for(n))

        def create(address, timeout=None, source_address=None):
            """Connect as socket.create_connection does, but each socket is registered before
            it connects and given only the time left, so no address outlasts the deadline."""
            host, port = address
            err: OSError | None = None
            for family, kind, proto, _, addr in socket.getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            ):
                left = deadline - retry.clock()
                if left <= 0 or watch.hit.is_set():
                    break
                sk = socket.socket(family, kind, proto)
                handle = watch.hold(sk)
                try:
                    sk.settimeout(min(timeout, left) if timeout else left)
                    if source_address:
                        sk.bind(source_address)
                    sk.connect(addr)
                    if watch.hit.is_set():
                        raise TimeoutError("deadline")
                    return sk
                except OSError as e:
                    err = e
                    watch.forget(handle)
                    sk.close()
            raise err or TimeoutError("deadline")

        resp, err = None, None
        try:
            resp = hops(n, create, watch.drop)
        except RequestError:
            raise
        except Exception as e:  # pylint: disable=broad-exception-caught
            err = e
        finally:
            watch.drop()
        # never a response, or a failure to retry
        if watch.hit.is_set() or retry.clock() >= deadline:
            raise fail(GaveUp, f"deadline of {retry.deadline:g}s passed", n)
        if err is not None:
            raise err
        assert resp is not None
        return resp

    for n in range(1, attempts + 1):
        left_for(n - 1)
        resp, why, wait = None, "", 0.0
        try:
            with traces.span("http.attempt") as call:
                resp = attempt(n)
                if call:
                    call.status = resp.status
        except (OSError, http.client.HTTPException) as e:  # refused, reset, timeout, cut short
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
            wait = _wait_from(resp.headers.get("retry-after"), retry.retry_after_max)
        if n == attempts:
            raise fail(GaveUp, f"gave up after {n} attempts ({why})", n)
        pause = min(retry.backoff_max, retry.backoff * 2 ** (n - 1)) * (0.5 + retry.jitter() / 2)
        pause = max(pause, wait)
        if retry.clock() + pause >= deadline:
            raise fail(GaveUp, f"deadline of {retry.deadline:g}s would pass ({why})", n)
        log.info("%s %s: attempt %d failed (%s), retrying in %.1fs", method, host, n, why, pause)
        with traces.span("http.retry_wait"):
            retry.sleep(pause)
    raise AssertionError("unreachable")  # the loop returns or raises
