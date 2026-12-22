"""Retry an event across delivery paths, without repeating confirmed acceptances."""

from __future__ import annotations

import hashlib
import logging
from functools import partial
from typing import TYPE_CHECKING, Callable, NamedTuple

from . import notify, runs

if TYPE_CHECKING:
    from .config import Common
    from .db import DB

log = logging.getLogger(__name__)


class Result(NamedTuple):
    """One result per configured channel and one for the phone group, in notification order."""

    channels: tuple[str, ...]
    phone: str

    @property
    def required(self) -> str:
        """The same policy as notify.send. Apps may instead inspect the separate results."""
        paths = self.channels or (self.phone,)
        if "unknown" in paths:
            return "unknown"
        if "failed" in paths:
            return "failed"
        return paths[0]


class _Receipts:
    """A process exit during a call leaves an explicit unknown, never a claim of success."""

    def __init__(self, db: DB, key: str):
        self.db = db
        self.key = key
        self.records = db.get(key, {})
        self.attempted: dict[str, str] = {}

    def attempt(self, path: str, send: Callable[[], str]) -> str:
        previous = self.records.get(path)
        if previous in ("sent", "unknown"):
            return previous
        self.records[path] = "unknown"
        self.db.put(self.key, self.records)
        try:
            result = send()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("One path could not confirm delivery: %s", type(exc).__name__)
            result = "unknown"
        self.records[path] = result
        self.db.put(self.key, self.records)
        if result != "off":
            self.attempted[path] = result
        return result


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def deliver(  # pylint: disable=too-many-arguments,too-many-locals
    db: DB,
    common: Common,
    event: str,
    title: str,
    body: str,
    link: str = "",
    link_title: str = "Open",
    *,
    priority: int = notify.NORMAL,
    open: str | None = None,  # pylint: disable=redefined-builtin
    collapse: str | None = None,
) -> Result:
    """Deliver a stable event. Retry definite failures with the same event key.

    Each channel has its own receipt. As for notify.send, any accepting device counts for
    the phone group. An unknown outcome requires reconciliation before another attempt.
    A distinct event needs a fresh key. Only digests and outcomes go in the receipt.
    """
    urls = list(dict.fromkeys(u.strip() for u in common.apprise_urls.split(",") if u.strip()))
    if link.startswith("/"):
        link = ""
    unknown = Result(("unknown",) * len(urls), "unknown")

    def channel(url: str) -> str:
        return notify.channel_result(url, title, body, link, link_title, priority)

    def phone() -> str:
        from . import push  # pylint: disable=import-outside-toplevel

        replies = push.send(
            db, common, title, body, open=open, priority=priority, collapse=collapse
        )
        if any(reply.status == 200 for reply in replies):
            return "sent"
        if any(
            reply.status == 0 and reply.reason not in ("PayloadTooLarge", "OutOfTime")
            for reply in replies
        ):
            return "unknown"
        return "failed" if replies or db.all("SELECT 1 FROM fk_devices LIMIT 1") else "off"

    if not event:
        raise ValueError("A delivery needs an event key")
    key = _hash(event)
    try:
        # Bound the number of lock files independently of the number of events.
        with runs.only(db, name="delivery-" + key[:2], wait=30) as mine:
            if not mine:
                return unknown
            receipts = _Receipts(db, "fk_delivery:" + key)
            channels = tuple(receipts.attempt(_hash(u), partial(channel, u)) for u in urls)
            pushed = receipts.attempt("phone", phone) if common.push_on else "off"
            if receipts.attempted:
                channels_sent = any(k != "phone" for k in receipts.attempted) and all(
                    state == "sent" for state in channels
                )
                took = channels_sent or receipts.attempted.get("phone") == "sent"
                notify.record_attempt(
                    db, title, body, took, link=link, opens=open, priority=priority
                )
            return Result(channels, pushed)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Delivery could not be confirmed: %s", type(exc).__name__)
        return unknown
