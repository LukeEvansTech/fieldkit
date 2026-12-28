"""A photo for each item the owner holds: a link to fetch it from, or one he gave himself.

    db = DB(path, SCHEMA + photos.SCHEMA)
    photos.links(db, {"K1": "https://shop.example/k1.jpg"})  # returns at once
    threading.Thread(target=photos.fetch, args=(db, img_dir), daemon=True).start()

An id is the app's own text for an item. The app keeps its items, reads the file of links, takes
the upload (``uploads``) and stores its bytes (``images.store``); this keeps which photo each item
shows. An item keeps the photo it has until the new link's photo has been fetched, and a photo
that was given is never replaced by a fetch. Start ``fetch`` again at start-up: what a restart
cut short is still owed. Each try is recorded before its download, so a photo that stops the
process is not fetched again at every start for ever.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from . import images
from .db import DB

log = logging.getLogger(__name__)
# The name is the one the first two apps already had, so adopting this moves no rows.
SCHEMA = """
CREATE TABLE IF NOT EXISTS piece_photos (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL DEFAULT '',
    photo TEXT NOT NULL DEFAULT '',
    -- The link the photo was fetched from; a link that differs is still owed a fetch. From before
    -- a try until its photo is stored: 'try <n>: <link>', which is never a link itself.
    fetched TEXT NOT NULL DEFAULT ''
);
"""
_OWED = "SELECT id, url, fetched FROM piece_photos WHERE url != '' AND fetched != url"
_ONE = threading.Lock()  # one fetch at a time in a process


def links(db: DB, wanted: dict) -> int:
    """Record where each item's photo is to be fetched from; returns how many changed. An item
    keeps the photo it has until the new link's photo has been fetched, and a given photo (one
    with no link, see ``give``) for good. A changed link starts with no tries used; the same link
    again changes nothing. Raises ValueError for anything but ids mapped to https links. It is
    one transaction: when it raises, for that or for a failed write, none is recorded."""
    if not isinstance(wanted, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.startswith("https://")
        for k, v in wanted.items()
    ):
        raise ValueError("expected record ids mapped to https links")
    with db.tx() as c:
        # The row is judged by the write itself, so a photo given a moment before keeps its place.
        return c.executemany(
            "INSERT INTO piece_photos (id, url) VALUES (?, ?)"
            " ON CONFLICT(id) DO UPDATE SET url = excluded.url,"
            " fetched = CASE WHEN fetched LIKE 'try %' THEN '' ELSE fetched END"
            " WHERE url != excluded.url AND (url != '' OR photo = '')",
            list(wanted.items()),
        ).rowcount


def give(db: DB, item: str, name: str) -> None:
    """A photo the owner gave: ``name`` is the stored file's. It drops the item's link, which
    marks the photo as his own: no fetch, queued or from a later load of links, replaces it."""
    db.run(
        "INSERT INTO piece_photos (id, photo) VALUES (?, ?)"
        " ON CONFLICT(id) DO UPDATE SET photo = excluded.photo, url = '', fetched = ''",
        item,
        name,
    )


def _tries(fetched: str, url: str) -> int:
    """How often ``url`` has been tried without a photo, the tries that never finished included."""
    head, _, link = fetched.partition(": ")
    return int(head.removeprefix("try ")) if link == url and head.startswith("try ") else 0


def fetch(db: DB, img_dir: Path, *, tries: int = 3) -> None:
    """Fetch the photos still owed, one at a time. It takes as long as the links do, so run it on
    a thread. A call tries each link once. A link that cannot be fetched stays owed and is tried
    on the next call, up to ``tries`` times in all. A try is recorded before its download, so one
    that never finishes counts too. Links with no try left are logged as a warning: how many,
    never which, because a link can carry a key."""
    with _ONE:
        for r in db.all(_OWED):
            number = _tries(r["fetched"], r["url"]) + 1
            if number > tries:
                continue
            with db.tx() as c:
                noted = c.execute(
                    "UPDATE piece_photos SET fetched = ? WHERE id = ? AND url = ? AND fetched = ?",
                    (f"try {number}: {r['url']}", r["id"], r["url"], r["fetched"]),
                ).rowcount
            if not noted:  # a given photo, a newer link or another process came first
                continue
            name = images.download(r["url"], img_dir, referer=r["url"])
            if name:
                db.run(  # only if the link is still the one fetched, and no photo was given
                    "UPDATE piece_photos SET photo = ?, fetched = url"
                    " WHERE id = ? AND url = ? AND fetched != url",
                    name,
                    r["id"],
                    r["url"],
                )
        # Read again: a link may have been replaced, or a photo given, during its last try.
        spent = sum(_tries(r["fetched"], r["url"]) >= tries for r in db.all(_OWED))
        if spent:
            log.warning("photo links that failed and have no more tries: %d", spent)
