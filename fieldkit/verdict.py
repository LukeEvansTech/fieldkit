"""The verdict on an item: one set of values, words and colours for every app and surface.

A verdict is Good or Bad, with Maybe between them only where an app has three. The page's
rating buttons, the links pressed in a mail and what the phone is sent all read ``WORDS``, so
no app has words of its own (no "Want it", no "Not for me"). An action that is not a verdict
keeps its own word: Skip, Block, Keep.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Callable, Sequence

from . import design, pages

# value: (the word shown, its tone). The tone is a status colour: ok green, warn amber, bad red.
WORDS = design.VERDICT


def values(maybe: bool = False) -> list[str]:
    """The values in the order they are drawn: good, maybe (with ``maybe``), bad."""
    return [v for v in WORDS if maybe or v != "maybe"]


def choices(maybe: bool = False) -> list[dict[str, str]]:
    """For an app's JSON: ``[{"value": "good", "label": "Good", "tone": "ok"}, ...]``."""
    return [{"value": v, "label": WORDS[v][0], "tone": WORDS[v][1]} for v in values(maybe)]


def mail(  # pylint: disable=too-many-arguments
    db: Any, common: Any, path: str, maybe: bool = False, field: str = "rating", **fields: Any
) -> list[tuple[str, str, str]]:
    """The mail's ``choices=`` for a verdict: one signed link per value, to the route given to
    ``pages.mail_action``. ``verdict.mail(db, c, "/mail/rate", role=7)`` signs ``role=7`` and
    ``rating=good`` (then ``bad``); ``field`` names the value's field."""
    return [
        (WORDS[v][0], pages.mail_link(db, common, path, **{**fields, field: v}), WORDS[v][1])
        for v in values(maybe)
    ]


class Stale(Exception):
    """The verdict changed since the caller read it; ``current`` is its version now."""

    def __init__(self, current: int):
        super().__init__("stale")
        self.current = current


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def put(  # pylint: disable=too-many-arguments,too-many-locals
    db: Any,
    table: str,
    key: Any,
    rating: str,
    seen: int | None = None,
    *,
    maybe: bool = False,
    value: str = "vote",
    version: str = "vote_rev",
    when: str = "voted",
    id: str = "id",  # pylint: disable=redefined-builtin
    where: str = "",
    at: str | None = None,
    also: Callable[[Any, str, str], object] | None = None,
) -> tuple[str, int] | None:
    """Set the verdict on one row of the app's own table ("" for none), the one way the page,
    the mail's link and the phone write it: ``(what it replaced, the version it left)``, or
    None for no such row.

    Setting what is already there changes nothing, the version included, so a link pressed
    twice is harmless. With ``seen``, the version the caller read, ``Stale`` is raised when it
    is no longer the version: checked and written in one transaction, so an Undo or an old
    page cannot take back a verdict made since. The table needs three columns, named by
    ``value`` (text, NULL for none), ``version`` (a whole number; start a new row's from the
    clock, so a reused id cannot take an old write) and ``when`` (set to now on a change).
    ``where`` narrows which rows can be rated (``"rejected = 0"``). The names and ``where``
    are written in the app's code, never taken from a request.

    ``also(connection, was, rating)`` runs inside the same transaction, after the verdict is
    written: the place for what must change with it (reasons beside a Bad, a score summed
    from the votes). When it returns ``True`` (that and nothing else) for a rating that did not change (a reason added
    to an item already Bad), the version and the time move as for a change. What it raises
    undoes the whole write, so it uses ``execute`` and ``executemany`` only: ``executescript``
    and its own ``commit`` end the transaction. ``at`` (UTC; kept in the database's own form, whichever form it arrives in) is the time to keep in place of now (an Undo putting back
    the verdict it replaced, with its time; a time the phone was told)."""
    if rating not in ("", *values(maybe)):
        raise ValueError("not a verdict")
    for name in (table, value, version, when, id):
        if not _NAME.fullmatch(name):
            raise ValueError("not a column or table name")
    only = f" AND ({where})" if where else ""
    if at is not None:  # an unreadable time is refused, never quietly replaced by now
        read = dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
        if read.tzinfo:
            read = read.astimezone(dt.timezone.utc)
        at = read.strftime("%Y-%m-%d %H:%M:%S")
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            f"SELECT {value} AS v, {version} AS n FROM {table} WHERE {id} = ?{only}",  # nosec B608
            (key,),
        ).fetchone()
        if not row:
            return None
        was, rev = row["v"] or "", int(row["n"] or 0)
        if seen is not None and seen != rev:
            raise Stale(rev)
        sql = (
            f"UPDATE {table} SET {value} = ?, {version} = ?,"  # nosec B608
            f" {when} = coalesce(?, datetime('now')) WHERE {id} = ?"
        )
        if was != rating:
            rev += 1
            c.execute(sql, (rating or None, rev, at, key))
        # After the write, so a score it sums again reads the new verdict.
        if also is not None and also(c, was, rating) is True and was == rating:
            rev += 1
            c.execute(sql, (rating or None, rev, at, key))
        return was, rev


def told(template: str, good: Sequence[str], bad: Sequence[str], none: str = "- none yet") -> str:
    """What a model is told of the owner's taste: ``template`` with ``{good}`` and ``{bad}``
    filled by the lines given (the newest rated items of each kind, as the app words them),
    or "" when there are none of either. Braces inside a line stay text."""
    if not good and not bad:
        return ""
    said = {"good": "\n".join(good) or none, "bad": "\n".join(bad) or none}
    return re.sub(r"\{(good|bad)\}", lambda m: said[m[1]], template)
