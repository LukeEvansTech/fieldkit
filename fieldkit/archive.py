"""A second copy of a page, at raindrop.io, which keeps one after the page is gone. Only the
page's address and title are sent.

    db = DB(path, SCHEMA + archive.SCHEMA)
    archive.queue(connection, key)                   # in the transaction that saves the item
    archive.run(db, token, "briefing", page)         # on a schedule

The app owns its items; this owns the queue. A key is the app's own text for an item ("42").
Saving never waits for the archive nor fails with it. ``drop`` forgets an item that is not sent
yet; the archive keeps what it has.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any, Callable

from . import net, runs
from .db import DB

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS fk_archive (
    key TEXT PRIMARY KEY,
    queued TEXT NOT NULL,
    sent TEXT,                           -- NULL while it waits
    archive_id TEXT,
    refused INTEGER NOT NULL DEFAULT 0,  -- the archive will never take it
    tries INTEGER NOT NULL DEFAULT 0
);
"""
API = "https://api.raindrop.io/rest/v1"
BATCH = 20  # pages a pass sends, unless the app says otherwise
PAUSE = 1.0  # seconds between two pages: each is two calls, and the service takes 120 a minute
REFUSED = (400, 413, 422)  # about this address; any other failure is the service's
STOP = 3  # failures in a row that end a pass: by then it is the service, not one address
GIVE_UP = 7 * 86400  # seconds after which an address that still fails is refused


class Refused(Exception):
    """The archive will not take this address, now or later."""


class Down(Exception):
    """The archive did not do its work. The text is this library's own words."""


class NotMade(Down):
    """The archive answered, then failed on this address."""


def queue(c: sqlite3.Connection, key: Any) -> None:
    """Have the item sent, once: one already waiting, sent or refused is left as it is."""
    c.execute(
        "INSERT INTO fk_archive (key, queued) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
        (str(key), runs.now()),
    )


def drop(c: sqlite3.Connection, key: Any) -> None:
    """The item is no longer saved: do not send it, if it has not been sent."""
    c.execute("DELETE FROM fk_archive WHERE key = ? AND sent IS NULL", (str(key),))


def oldest(db: DB) -> float:
    """When the item that has waited longest was queued, as a Unix time; 0 for none. One the
    archive refused is not waiting. For a gauge: alert on its age, not on a failed pass."""
    row = db.one("SELECT MIN(queued) AS at FROM fk_archive WHERE sent IS NULL AND refused = 0")
    return runs.parse(row["at"]).timestamp() if row and row["at"] else 0.0


def _ask(token: str, path: str, body: dict[str, Any]) -> Any:
    said = net.request(
        "POST",
        API + path,
        json_body=body,
        bearer=token,
        timeout=20,
        retry=net.Retry(attempts=1, deadline=30),
        raise_for_status=False,
    )
    if said.status in REFUSED:
        raise Refused(f"HTTP {said.status}")
    if said.status != 200:
        raise Down(f"HTTP {said.status}")
    try:
        return said.json()
    except ValueError:
        raise Down("an answer that is not JSON") from None


def _send(token: str, tag: str, url: str, title: str) -> str:
    """The archive's id for the address, sent only when it does not hold it already: an earlier
    try may have arrived though its answer did not."""
    there = _ask(token, "/import/url/exists", {"urls": [url]})
    if there.get("result") and there.get("ids"):
        return str(there["ids"][0])
    body = {"link": url, "title": title, "tags": [tag], "pleaseParse": {}}
    try:
        return str(_ask(token, "/raindrop", body)["item"]["_id"])
    except Refused:
        raise
    except Down as e:
        raise NotMade(str(e)) from None
    except Exception as e:
        raise NotMade(type(e).__name__) from None


def _refuse(db: DB, key: str, why: str) -> None:
    log.warning("item %s will not be sent to the archive: %s", key, why)
    db.run("UPDATE fk_archive SET refused = 1 WHERE key = ?", key)


def run(
    db: DB,
    token: str,
    tag: str,
    page: Callable[[str], tuple[str, str] | None],
    batch: int = BATCH,
) -> str | None:
    """Send what waits, the least tried first, each with ``tag``. ``page(key)`` is asked just
    before a send for the item's address and title; None leaves the item waiting.

    One that fails waits for the next pass, and ``STOP`` failures in a row end this one. An
    address the archive refuses is not tried again, nor is one it still fails on ``GIVE_UP``
    after it was queued. The answer is the last failure or refusal in a few words, else None.
    With no token nothing is sent."""
    waiting = db.all(
        "SELECT key, queued FROM fk_archive WHERE sent IS NULL AND refused = 0"
        " ORDER BY tries, queued, key"
    )
    tried = in_a_row = 0
    why = None
    for key, queued in waiting if token else []:
        if tried == batch or in_a_row == STOP:
            break
        found = page(key)
        if found is None:
            continue
        if tried:
            time.sleep(PAUSE)
        # asked now, since it may have been dropped while the others were sent
        if not db.one("SELECT 1 FROM fk_archive WHERE key = ? AND sent IS NULL", key):
            continue
        tried += 1
        try:
            made = _send(token, tag, *found)
        except Refused as e:
            in_a_row, why = in_a_row + 1, str(e)
            _refuse(db, key, why)
        except Exception as e:  # pylint: disable=broad-exception-caught
            in_a_row, why = in_a_row + 1, str(e) if isinstance(e, Down) else type(e).__name__
            if isinstance(e, NotMade) and time.time() - runs.parse(queued).timestamp() > GIVE_UP:
                _refuse(db, key, why)
                continue
            log.warning("item %s not sent to the archive: %s", key, why)
            db.run("UPDATE fk_archive SET tries = tries + 1 WHERE key = ?", key)
        else:
            in_a_row = 0
            db.run(
                "UPDATE fk_archive SET sent = ?, archive_id = ? WHERE key = ?",
                runs.now(),
                made,
                key,
            )
    return why
