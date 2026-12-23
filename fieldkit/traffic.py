"""What an app is asked for and how it answers: requests by route, kind of client and status
class, and the exceptions nothing handled. ``metrics.mount`` starts it and shows it.

    traffic.watch(app)  # only for an app that writes its own /metrics with metrics.shared

A route is its template (``/items/{id}``), never the path as asked for; anything no route
answers is ``other``. Nothing here comes from the request's text.
"""

from __future__ import annotations

import threading
from collections import Counter
from typing import TYPE_CHECKING, Any

from . import clients, logs

if TYPE_CHECKING:
    from .metrics import Family

CAP = 1000  # series; the routes of an app come nowhere near it
# shortcut: in memory, so a restart starts the counts again, which rate() and increase() expect
_requests: Counter[tuple[str, str, str]] = Counter()
_errors: Counter[tuple[str, str]] = Counter()
_lock = threading.Lock()


def _add(counts: Counter[Any], key: tuple[str, ...]) -> None:
    with _lock:
        counts[key if key in counts or len(counts) < CAP else ("other",) * len(key)] += 1


def _route(scope: Any) -> str:
    return getattr(scope.get("route"), "path", "") or "other"


def _kind(scope: Any) -> str:
    agent = dict(scope["headers"]).get(b"user-agent", b"").decode("latin-1")
    if clients.parse(agent):
        return "phone"
    return "browser" if agent.startswith("Mozilla/") else "agent"


class _Count:  # pylint: disable=too-few-public-methods
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        def answered(status: int) -> None:
            route = _route(scope)
            if not logs.probe(route, status):
                _add(_requests, (route, _kind(scope), f"{status // 100}xx"))

        async def answer(message: Any) -> None:
            nonlocal started
            if message["type"] == "http.response.start" and not started:
                started = True
                answered(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, answer)
        except Exception as e:
            _add(_errors, (_route(scope), type(e).__name__))
            if not started:  # the framework answers 500 outside this middleware
                answered(500)
            raise


def watch(app: Any) -> None:
    """Count every request to ``app``. A second call on one app does nothing."""
    if getattr(app, "fk_traffic", False):
        return
    app.add_middleware(_Count)
    app.fk_traffic = True


def reset() -> None:
    with _lock:
        _requests.clear()
        _errors.clear()


def gauges() -> dict[str, Family]:
    """The families ``metrics.shared`` shows; each empty one is left out."""
    from .metrics import Family  # pylint: disable=import-outside-toplevel,redefined-outer-name

    with _lock:
        asked, broke = list(_requests.items()), list(_errors.items())
    out = {}
    if asked:
        out["http_requests_total"] = Family(
            [({"route": r, "client": c, "status": s}, n) for (r, c, s), n in asked],
            kind="counter",
            help="Requests since the start, by route, kind of client and status class.",
        )
    if broke:
        out["http_exceptions_total"] = Family(
            [({"route": r, "type": t}, n) for (r, t), n in broke],
            kind="counter",
            help="Exceptions no handler took since the start, by route and type.",
        )
    return out
