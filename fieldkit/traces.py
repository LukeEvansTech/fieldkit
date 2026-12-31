"""Small OTLP/HTTP JSON producer. No SDK hooks into network calls, SQL or exception text.

Server requests and background jobs start traces. Nothing waits for the collector
in either thread, and the phone can only describe timings from a fixed vocabulary.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import queue
import re
import secrets
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache, wraps
from itertools import pairwise
from typing import Any, Callable, Iterator, ParamSpec, TypeVar
from urllib.parse import urlsplit

log = logging.getLogger(__name__)
_PARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
_SERVICE = os.getenv("OTEL_SERVICE_NAME", "fieldkit")
_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "")
_pending: queue.Queue[dict] = queue.Queue(maxsize=1024)
_lock = threading.Lock()
_worker: threading.Thread | None = None


@lru_cache(maxsize=1)
def _usable(endpoint: str) -> bool:
    if not endpoint:
        return False
    try:
        url = urlsplit(endpoint)
        plain = endpoint.isascii() and not re.search(r"[\x00-\x20\x7f]", endpoint)
        host = url.hostname and url.username is None and url.port != 0
        if (
            plain
            and host
            and url.scheme in {"http", "https"}
            and not url.query
            and not url.fragment
        ):
            return True
    except ValueError:
        pass
    log.warning("Invalid trace endpoint, tracing disabled")
    return False


def enabled() -> bool:
    return _usable(_ENDPOINT)


def _send(groups: list[dict]) -> None:
    url = urlsplit(_ENDPOINT)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username:
        raise ValueError("invalid collector")
    client = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    # urlsplit removes IPv6 brackets. Without a port http.client reparses the last group as one.
    conn = client(url.hostname, url.port or client.default_port, timeout=3)
    try:
        conn.request(
            "POST",
            url.path or "/v1/traces",
            json.dumps({"resourceSpans": groups}),
            {"Content-Type": "application/json"},
        )
        if conn.getresponse().status != 200:
            raise ValueError("trace refused")
    finally:
        conn.close()


def _drain() -> None:
    warn_at = 0.0
    while True:
        groups = [_pending.get()]
        while len(groups) < 32:
            try:
                groups.append(_pending.get_nowait())
            except queue.Empty:
                break
        try:
            _send(groups)
        except Exception as exc:
            if time.monotonic() >= warn_at:
                log.warning("Trace batch dropped: %s", type(exc).__name__)
                warn_at = time.monotonic() + 300
            time.sleep(5)


def _attrs(fields: dict[str, str | int]) -> list[dict]:
    return [
        {
            "key": key,
            "value": {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value},
        }
        for key, value in fields.items()
    ]


_SLOW_NS = 25_000_000
_lost = 0


def _dropped() -> None:
    global _lost  # pylint: disable=global-statement
    with _lock:
        _lost += 1
        if _lost == 1 or _lost % 1000 == 0:
            log.warning("Trace queue full, dropped %d reports", _lost)


def _enqueue(service: str, spans: list[dict]) -> None:
    global _worker  # pylint: disable=global-statement
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, name="trace-export", daemon=True)
            _worker.start()
    # A phone report can contain 48 spans. Shed these first during an outage.
    if service != _SERVICE and _pending.qsize() >= max(1, _pending.maxsize // 48):
        _dropped()
        return
    # Leave room for the enclosing request or sweep when many short child spans finish first.
    if spans[0].get("parentSpanId") and spans[0]["kind"] != 2 and spans[0]["name"] != "manual.run":
        if _pending.qsize() >= max(1, _pending.maxsize - 32):
            _dropped()
            return
    try:
        _pending.put_nowait(
            {
                "resource": {"attributes": _attrs({"service.name": service})},
                "scopeSpans": [{"scope": {"name": "fieldkit"}, "spans": spans}],
            }
        )
    except queue.Full:
        # Backpressure is confined to the exporter, never the request or sweep.
        _dropped()


def _export(service: str, spans: list[dict]) -> None:
    try:
        _enqueue(service, spans)
    except Exception as exc:
        log.warning("Trace dropped: %s", type(exc).__name__)


@dataclass
class Span:
    trace: str
    id: str
    name: str
    parent: str = ""
    kind: int = 1
    status: int = 0
    outcome: str = ""
    phases: list[tuple[str, int]] = field(default_factory=list)

    def phase(self, name: str) -> None:
        """Start the next part of a transaction. Only slow or failed transactions export detail."""
        self.phases.append((name, time.monotonic_ns()))

    def records(self, start: int, began: int, end: int) -> list[dict]:
        rows = [self.record(start, start + (end - began))]
        if self.phases and (end - began >= _SLOW_NS or self.outcome == "error"):
            # Keep the detail in the parent's queue slot, even during a collector outage.
            for (name, at), (_, until) in pairwise([*self.phases, ("", end)]):
                child = Span(self.trace, secrets.token_hex(8), name, self.id)
                rows.append(child.record(start + (at - began), start + (until - began)))
        return rows

    def record(self, start: int, end: int) -> dict:
        fields: dict[str, str | int] = {}
        if self.status:
            fields["http.response.status_code"] = self.status
        if self.outcome:
            fields["outcome"] = self.outcome
        record = {
            "traceId": self.trace,
            "spanId": self.id,
            "name": self.name,
            "kind": self.kind,
            "startTimeUnixNano": str(start),
            "endTimeUnixNano": str(end),
            "attributes": _attrs(fields),
        }
        if self.parent:
            record["parentSpanId"] = self.parent
        if self.status >= 500 or self.outcome == "error":
            record["status"] = {"code": 2}
        return record


_current: ContextVar[Span | None] = ContextVar("fieldkit_span", default=None)


_unsampled = ContextVar("fieldkit_unsampled", default=False)


def log_fields(error: BaseException | None = None) -> dict[str, str]:
    active = _current.get()
    if active:
        return {"trace_id": active.trace, "span_id": active.id}
    # Uvicorn logs the exception after the request middleware has unwound.
    if error is not None:
        ids = vars(error).get("_fieldkit_trace")
        if (
            isinstance(ids, tuple)
            and len(ids) == 2
            and _identifier(ids[0], 32)
            and _identifier(ids[1], 16)
        ):
            return {"trace_id": ids[0], "span_id": ids[1]}
    return {}


@contextmanager
def span(name: str, *, root: bool = False, header: str | None = None) -> Iterator[Span | None]:
    """Pass a code-defined operation, never an address, argument, or exception message."""
    parent = _current.get()
    if not enabled() or (parent is None and not root):
        yield None
        return
    match = _PARENT.fullmatch(header or "")
    if match and int(match[1], 16) and int(match[2], 16):
        if not int(match[3], 16) & 1:
            decision = _unsampled.set(True)
            try:
                yield None
            finally:
                try:
                    _unsampled.reset(decision)
                except ValueError:
                    # A synchronous FastAPI dependency can resume in another copied context.
                    _unsampled.set(False)
            return
        trace, previous = match[1], match[2]
    elif parent and not root:
        trace, previous = parent.trace, parent.id
    else:
        trace, previous = secrets.token_hex(16), ""
    active = Span(trace, secrets.token_hex(8), name, previous, 2 if header is not None else 1)
    token = _current.set(active)
    start = time.time_ns()
    began = time.monotonic_ns()
    try:
        yield active
    except BaseException as exc:
        active.outcome = "error"
        if active.kind == 2:
            vars(exc)["_fieldkit_trace"] = (active.trace, active.id)
        raise
    finally:
        end = time.monotonic_ns()
        try:
            _current.reset(token)
        except ValueError:
            # A copied context cannot reset the original token, even after a successful commit.
            if _current.get() is active:
                _current.set(parent)
        _export(_SERVICE, active.records(start, began, end))


P = ParamSpec("P")
T = TypeVar("T")


def background(call: Callable[[], None]) -> Callable[[], None]:
    """Carry only the tracing context into a manual job's new thread."""
    parent = _current.get()
    unsampled = _unsampled.get()

    @wraps(call)
    def work() -> None:
        token = _current.set(parent)
        decision = _unsampled.set(unsampled)
        try:
            with span("manual.run", root=parent is None and not unsampled):
                call()
        finally:
            _unsampled.reset(decision)
            _current.reset(token)

    return work


def outcome(value: str) -> None:
    """Only use a fixed outcome, including for a handled exception."""
    active = _current.get()
    if active:
        active.outcome = value


def measured(name: str, result: Callable[[Any], str]) -> Callable[[Callable[P, T]], Callable[P, T]]:
    """Some operations signal a failure by returning normally. Keep only their outcome."""

    def decorate(call: Callable[P, T]) -> Callable[P, T]:
        @wraps(call)
        def timed(*args: P.args, **kwargs: P.kwargs) -> T:
            with span(name) as active:
                answer = call(*args, **kwargs)
                if active and not active.outcome:
                    active.outcome = result(answer)
                return answer

        return timed

    return decorate


def delivery(answer: str) -> str:
    return answer if answer in ("off", "sent") else "error"


_PHONE = frozenset(
    {
        "ios.read",
        "ios.write",
        "ios.picture",
        "ios.download",
        "ios.request",
        "ios.decode",
        "ios.cache",
        "ios.cache_store",
        "ios.prepare",
        "ios.auth",
        "ios.refresh",
        "ios.refresh_wait",
        "ios.dispatch",
        "ios.renew",
        "ios.retry_wait",
        "ios.connect",
        "ios.dns",
        "ios.tls",
        "ios.response",
        "ios.transfer",
        "ios.offline",
    }
)


def _identifier(value: Any, size: int) -> bool:
    return (
        isinstance(value, str)
        and len(value) == size
        and bool(re.fullmatch("[a-f0-9]+", value))
        and bool(int(value, 16))
    )


def _phone_row(trace: str, row: dict, now: int) -> dict:
    name, ident = row["name"], row["id"]
    parent = row.get("parent", "")
    start, duration = row["start_us"], row["duration_us"]
    if not (
        _identifier(ident, 16)
        and name in _PHONE
        and (parent == "" or _identifier(parent, 16))
        and isinstance(start, int)
        and not isinstance(start, bool)
        and isinstance(duration, int)
        and not isinstance(duration, bool)
        and 0 <= duration <= 600_000_000
        and now - 900_000_000 <= start <= start + duration <= now + 60_000_000
    ):
        raise ValueError
    item = Span(trace, ident, name, parent, 3 if name == "ios.request" else 1)
    if row.get("failed") is True:
        item.outcome = "error"
    return item.record(start * 1000, (start + duration) * 1000)


def phone(data: bytes) -> bool:
    """Rebuild a small, single-root trace. Never accept raw client OTLP."""
    if not enabled() or len(data) > 16384:
        return False
    try:
        body = json.loads(data)
        trace, rows = body["trace_id"], body["spans"]
        if not _identifier(trace, 32) or not isinstance(rows, list) or not 1 <= len(rows) <= 48:
            return False
        now = time.time_ns() // 1000
        seen: set[str] = set()
        spans = []
        for row in rows:
            item = _phone_row(trace, row, now)
            if (
                item["spanId"] in seen
                or (seen and item.get("parentSpanId") not in seen)
                or (not seen and "parentSpanId" in item)
            ):
                return False
            spans.append(item)
            seen.add(item["spanId"])
    except (KeyError, TypeError, ValueError, RecursionError):
        return False
    _export(_SERVICE + "-ios", spans)
    return True
