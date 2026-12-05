"""Which versions of the phone app are calling: counts and last-seen times per version, build
and iOS version, read off the ``User-Agent`` the phone sends.

    clients.watch(app)  # api.mount and api.errors already do this
    metrics.mount(...)  # adds clients.gauges() to /metrics by itself

The phone sends ``User-Agent: <Name>/<version> (<build>; iOS <os>)``, as in
``PRwatch/0.1.3 (4; iOS 27.2)``. Nothing identifies a device or a person. Any other agent (a
browser, curl, a probe) is not recorded: the header is untrusted, so nothing of it reaches a
label unless the whole of it matched.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from .metrics import Family

log = logging.getLogger(__name__)

PREFIX = "/api/v1"
CAP = 32
_AGENT = re.compile(
    r"(?P<name>[A-Za-z][A-Za-z0-9]{0,31})/(?P<version>\d{1,4}(?:\.\d{1,4}){0,3})"
    r" \((?P<build>\d{1,6}); iOS (?P<os>\d{1,3}(?:\.\d{1,3}){0,2})\)"
)


class Client(NamedTuple):
    version: str
    build: str
    os: str


# shortcut: in memory, so counts and last-seen restart with the process; move to the database if history across restarts is wanted
_seen: OrderedDict[Client, list[float]] = OrderedDict()
_lock = threading.Lock()


def parse(agent: str) -> Client | None:
    """The version, build and iOS version in a phone app's agent; None for anything else."""
    found = _AGENT.fullmatch(agent)
    return Client(found["version"], found["build"], found["os"]) if found else None


def record(client: Client, now: float | None = None) -> None:
    """Count one request. The least recently seen client is dropped past ``CAP``."""
    with _lock:
        entry = _seen.pop(client, [0, 0.0])
        entry[0] += 1
        entry[1] = time.time() if now is None else now
        _seen[client] = entry
        while len(_seen) > CAP:
            _seen.popitem(last=False)


def reset() -> None:
    with _lock:
        _seen.clear()


def under(scope: Any, prefix: str = PREFIX) -> bool:
    """Whether a request's path, below wherever the app itself is mounted, is ``prefix`` or in it."""
    path: str = scope["path"]
    root: str = scope.get("root_path", "").rstrip("/")
    # only a whole leading component is the mount point: a proxy may have stripped it already
    if root and (path == root or path.startswith(root + "/")):
        path = path[len(root) :]
    return path == prefix or path.startswith(prefix + "/")


class _Watch:  # pylint: disable=too-few-public-methods
    def __init__(self, app: Any, prefix: str) -> None:
        self.app, self.prefix = app, prefix

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            try:
                if under(scope, self.prefix):
                    agent = dict(scope["headers"]).get(b"user-agent", b"").decode("latin-1")
                    client = parse(agent)
                    if client:
                        record(client)
            except Exception:  # a count must never cost the request
                log.debug("Phone client not recorded", exc_info=True)
        await self.app(scope, receive, send)


def watch(app: Any, prefix: str = PREFIX) -> None:
    """Record every phone request under ``prefix``. A second call on one app does nothing."""
    if getattr(app, "fk_clients", False):
        return
    app.add_middleware(_Watch, prefix=prefix)
    app.fk_clients = True


def gauges() -> dict[str, Family]:
    """The two families for ``/metrics``; empty when no phone has called."""
    from .metrics import Family  # pylint: disable=redefined-outer-name  # metrics imports us

    with _lock:
        rows = list(_seen.items())
    if not rows:
        return {}
    return {
        "phone_requests_total": Family(
            [(c._asdict(), n) for c, (n, _at) in rows],
            kind="counter",
            help="Requests from the phone app since the server started, by app version, build and iOS version.",
        ),
        "phone_last_seen_timestamp_seconds": Family(
            [(c._asdict(), at) for c, (_n, at) in rows],
            help="When the phone app last called, by app version, build and iOS version.",
        ),
    }
