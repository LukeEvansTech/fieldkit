"""Who may reach the pages: known hostnames only, and a change of state only from our own pages.

Both checks assume the app sits behind a gateway that signs the person in. They stop a hostile
name that resolves here (DNS rebinding) and a page on another site that makes the browser send
a write; they are not a sign-in. Needs the ``web`` extra.

    app.add_middleware(HostGuard, hosts=guard.allowed_hosts(s.allowed_hosts, s.common.public_url))
    router = APIRouter(dependencies=[Depends(guard.same_origin)])
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

# Always answered: this machine's own names. No test-only names: tests send their own Host.
LOCAL = frozenset({"localhost", "127.0.0.1", "::1"})
# Probes and the scrape call by pod IP or service name, with no sign-in in front of them.
OPEN_PATHS = ("/health", "/metrics")


def hostname(text: str) -> str:
    """The name in a Host header or a configured entry: lower case, no port, no IPv6 brackets."""
    text = text.strip().lower()
    if text.startswith("["):
        return text[1:].split("]", 1)[0]
    return text.rsplit(":", 1)[0] if text.count(":") == 1 else text


def allowed_hosts(text: str, *urls: str) -> frozenset[str] | None:
    """The names in a comma-separated setting plus the host of each URL given.

    None when nothing is configured, which ``HostGuard`` reads as any host. An international
    name must be written in the ``xn--`` form a browser sends (``xn--bcher-kva.example``): the
    conversion differs between standards, so a name with other letters is refused here."""
    names = {hostname(h) for h in text.split(",") if h.strip()}
    names.update(hostname(urlsplit(u).hostname or "") for u in urls)
    names.discard("")
    if any(not n.isascii() for n in names):
        raise ValueError("a host name with non-ASCII letters: write it in its xn-- form")
    return frozenset(names) or None


def warn_if_open(
    hosts: frozenset[str] | None, logger: logging.Logger = log, setting: str = ""
) -> None:
    """Say once at start-up when no host is configured, which lets any host through.
    ``setting`` is the app's setting that configures them, named in the warning."""
    if hosts is None:
        where = f" (set {setting})" if setting else ""
        logger.warning("No allowed hosts are configured%s: any Host is accepted", where)


class HostGuard:  # pylint: disable=too-few-public-methods
    """Answer 400 to a request whose Host is not one of ours. ``hosts`` None allows any.

    ``open_paths`` answer under any Host (probes call by pod IP). The refused Host is logged
    at DEBUG only."""

    def __init__(
        self,
        app: ASGIApp,
        hosts: frozenset[str] | None,
        open_paths: tuple[str, ...] = OPEN_PATHS,
    ):
        self.app = app
        self.hosts = None if hosts is None else hosts | LOCAL
        self.open_paths = frozenset(open_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            self.hosts is not None
            and scope["type"] in ("http", "websocket")
            and scope["path"] not in self.open_paths
        ):
            raw = dict(scope["headers"]).get(b"host", b"").decode("latin-1")
            if hostname(raw) not in self.hosts:
                scope["fieldkit.refused_host"] = True
                log.debug("Refused host %r", raw)
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                body = b"Invalid host"
                headers = [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                ]
                await send({"type": "http.response.start", "status": 400, "headers": headers})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def same_origin(request: Request) -> None:
    """Refuse a write the browser says came from elsewhere (use as a dependency).

    The gateway's cookie reaches the browser, not the app, so the browser's own headers are
    the check: ``Sec-Fetch-Site`` and ``Origin`` against the request's ``Host`` (``X-Forwarded-Host``
    is not trusted). A request with neither header (curl) passes, as does any read.

    The scheme of ``Origin`` is not compared: behind a gateway the app cannot know the
    outside scheme. ``Sec-Fetch-Site`` covers that for every browser that sends it."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site == "cross-site":
        raise HTTPException(403, "Cross-site request refused")
    if origin is not None:
        try:
            netloc = urlsplit(origin).netloc
        except ValueError:  # not a URL at all
            netloc = ""
        if not netloc or netloc != request.headers.get("host"):
            raise HTTPException(403, "Cross-origin request refused")
    elif site == "same-site":  # cannot tell which host sent it
        raise HTTPException(403, "Cross-origin request refused")


def opened_by_person(request: Request) -> bool:
    """For a GET that changes state on open: False when another site made the browser fetch it.

    A request from another site, or from a sibling name, counts only as a top-level
    navigation the person started (a click on a link: ``Sec-Fetch-User: ?1``), never an
    image, script, prefetch, frame or a page that sends the browser there by itself."""
    # A sibling name (other.example.com for app.example.com) is "same-site" and no more trusted.
    if request.headers.get("sec-fetch-site") not in ("cross-site", "same-site"):
        return True
    return (
        request.headers.get("sec-fetch-mode") == "navigate"
        and request.headers.get("sec-fetch-dest") == "document"
        and request.headers.get("sec-fetch-user") == "?1"
    )
