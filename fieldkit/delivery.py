"""Retry an event across delivery paths, without repeating confirmed acceptances."""

from __future__ import annotations

import hashlib
import json
import logging
from functools import partial
from typing import TYPE_CHECKING, Callable, Iterable, NamedTuple

from . import notify, runs

if TYPE_CHECKING:
    from .config import Common
    from .db import DB

log = logging.getLogger(__name__)

_KEY = "fk_delivery:"
_SETTLED = ("sent", "off")  # "off" had nowhere to send: a replay treats it as no receipt at all
_BATCH = 100  # receipts removed under one lock and in one transaction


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


class Retired(NamedTuple):
    """How many receipts ``retire`` or ``abandon`` removed, and the named events whose receipt
    stays, or was not checked because a delivery sharing their lock was running."""

    removed: int
    kept: tuple[str, ...]


class _Receipts:
    """A process exit during a call leaves an explicit unknown, never a claim of success."""

    def __init__(self, db: DB, key: str):
        self.db = db
        self.key = key
        self.records = db.get(key, {})
        self.attempted: dict[str, str] = {}

    def plan(self, paths: Iterable[str]) -> None:
        """Name every path before the first is tried. The first attempt writes these with its own
        mark, so a receipt cut off between two paths does not read as a finished one."""
        for path in paths:
            self.records.setdefault(path, "pending")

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


def _lock(key: str) -> str:
    return "delivery-" + key[:2]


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
        with runs.only(db, name=_lock(key), wait=30) as mine:
            if not mine:
                return unknown
            receipts = _Receipts(db, _KEY + key)
            receipts.plan([_hash(u) for u in urls] + (["phone"] if common.push_on else []))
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


def _settled(value: str) -> bool:
    records = json.loads(value)
    return bool(records) and all(state in _SETTLED for state in records.values())


def _remove_batch(db: DB, keys: list[str], unsettled: bool) -> tuple[int, set[str]]:
    """Remove the settled receipts among ``keys``, whose lock the caller holds, and with
    ``unsettled`` the others too. Returns the number removed and the keys that stay."""
    marks = ",".join("?" * len(keys))
    with db.tx() as c:
        rows = c.execute(
            f"SELECT key, value FROM kv WHERE key IN ({marks})",  # nosec B608
            [_KEY + key for key in keys],
        ).fetchall()
        done = [(row["key"],) for row in rows if unsettled or _settled(row["value"])]
        c.executemany("DELETE FROM kv WHERE key = ?", done)
    gone = {key for (key,) in done}
    return len(done), {r["key"].removeprefix(_KEY) for r in rows if r["key"] not in gone}


def _remove(db: DB, events: Iterable[str], unsettled: bool) -> Retired:
    named = {event: _hash(event) for event in events}
    if "" in named:
        raise ValueError("A delivery needs an event key")
    locks: dict[str, list[str]] = {}
    for key in named.values():
        locks.setdefault(_lock(key), []).append(key)
    removed = 0
    stay: set[str] = set()
    for name, keys in locks.items():
        for start in range(0, len(keys), _BATCH):
            batch = keys[start : start + _BATCH]
            with runs.only(db, name=name) as mine:
                if not mine:
                    stay.update(batch)
                    continue
                count, left = _remove_batch(db, batch, unsettled)
            removed += count
            stay |= left
    return Retired(removed, tuple(event for event, key in named.items() if key in stay))


def retire(db: DB, events: Iterable[str]) -> Retired:
    """Remove the receipts of ``events`` the app has durably completed and will never replay.

    That guarantee is the app's: a retired event delivered again is a new event, and is sent
    again. Nothing calls this for an app.

    A receipt goes only when every path in it was sent or had nowhere to send. One with a failed,
    unknown or never tried path stays, even when named. That includes a path no longer configured.
    Delivering again clears a failed path that is still configured. Only ``abandon`` removes a
    receipt with an unknown one.

    Takes the lock ``deliver`` takes for the same event, so neither sees the other half done, for
    at most 100 receipts at a time and one short transaction each. Call it after the app's own
    write transaction has closed. Events share 256 locks, and it does not wait for one that is
    held: the events under it are kept without being checked.

    ``kept`` holds the named events not retired or not checked, in the order given. An event
    checked and found to have no receipt is in neither, so a call can be repeated. A database
    error is raised, and what earlier batches removed stays removed."""
    if isinstance(events, str):
        raise TypeError("retire takes several event keys, not one string")
    return _remove(db, events, unsettled=False)


def abandon(db: DB, events: Iterable[str]) -> Retired:
    """Remove the receipts of ``events`` the app has given up on, whatever state their paths are in.

    The app promises never to deliver these events again. An abandoned event delivered again is a
    new event, and is sent again on every path, including any that had already been sent: a
    duplicate alert is the cost of calling this wrongly. Nothing calls this for an app, and
    nothing is abandoned automatically.

    Locks, batches and errors are as for ``retire``, and it can be repeated in the same way.
    ``kept`` holds only the events not checked because their lock was held: name them again."""
    if isinstance(events, str):
        raise TypeError("abandon takes several event keys, not one string")
    return _remove(db, events, unsettled=True)
