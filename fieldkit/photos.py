"""A photo for each item the owner holds: a link to fetch it from, or one he gave himself.

    db = DB(path, SCHEMA + photos.SCHEMA)
    photos.links(db, {"K1": "https://shop.example/k1.jpg"})  # returns at once
    threading.Thread(target=photos.fetch, args=(db, img_dir), daemon=True).start()

An id is the app's own text for an item. The app keeps its items, reads the file of links, takes
the upload (``uploads``) and stores its bytes (``images.store``); this keeps which photo each item
shows. An item keeps the photo it has until the new link's photo has been fetched, and a photo
that was given is never replaced by a fetch. Start ``fetch`` again at start-up: what a restart
cut short is still owed.
"""

from __future__ import annotations

import threading
from pathlib import Path

from . import images
from .db import DB

# The name is the one the first two apps already had, so adopting this moves no rows.
SCHEMA = """
CREATE TABLE IF NOT EXISTS piece_photos (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL DEFAULT '',
    photo TEXT NOT NULL DEFAULT '',
    -- The link the photo was fetched from; a link that differs is still owed a fetch.
    fetched TEXT NOT NULL DEFAULT ''
);
"""
_ONE = threading.Lock()  # one fetch at a time in a process


def links(db: DB, wanted: dict) -> int:
    """Record where each item's photo is to be fetched from; returns how many changed. An item
    keeps the photo it has until the new link's photo has been fetched, and a given photo (one
    with no link, see ``give``) for good. Raises ValueError for anything but ids mapped to
    https links, and then records none."""
    if not isinstance(wanted, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.startswith("https://")
        for k, v in wanted.items()
    ):
        raise ValueError("expected record ids mapped to https links")
    changed = 0
    for k, v in wanted.items():
        old = db.one("SELECT url, photo FROM piece_photos WHERE id = ?", k)
        if old and old["photo"] and not old["url"]:
            continue
        if old is None or old["url"] != v:
            db.run(
                "INSERT INTO piece_photos (id, url) VALUES (?, ?)"
                " ON CONFLICT(id) DO UPDATE SET url = excluded.url"
                " WHERE url != '' OR photo = ''",  # a photo may have been given since the read
                k,
                v,
            )
            changed += 1
    return changed


def give(db: DB, item: str, name: str) -> None:
    """A photo the owner gave: ``name`` is the stored file's. It drops the item's link, which
    marks the photo as his own: no fetch, queued or from a later load of links, replaces it."""
    db.run(
        "INSERT INTO piece_photos (id, photo) VALUES (?, ?)"
        " ON CONFLICT(id) DO UPDATE SET photo = excluded.photo, url = '', fetched = ''",
        item,
        name,
    )


def fetch(db: DB, img_dir: Path) -> None:
    """Fetch the photos still owed, one at a time. It takes as long as the links do, so run it on
    a thread. A link that cannot be fetched stays owed and is tried on the next call."""
    with _ONE:
        for r in db.all("SELECT id, url FROM piece_photos WHERE url != '' AND fetched != url"):
            name = images.download(r["url"], img_dir, referer=r["url"])
            if name:
                db.run(  # only if the link is still the one fetched, and no photo was given
                    "UPDATE piece_photos SET photo = ?, fetched = url"
                    " WHERE id = ? AND url = ? AND fetched != url",
                    name,
                    r["id"],
                    r["url"],
                )
