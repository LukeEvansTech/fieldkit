"""The verdict on an item: one set of values, words and colours for every app and surface.

A verdict is Good or Bad, with Maybe between them only where an app has three. The page's
rating buttons, the links pressed in a mail and what the phone is sent all read ``WORDS``, so
no app has words of its own (no "Want it", no "Not for me"). An action that is not a verdict
keeps its own word: Skip, Block, Keep.
"""

from __future__ import annotations

from typing import Any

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
