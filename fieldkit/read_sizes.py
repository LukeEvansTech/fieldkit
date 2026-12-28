"""How large the feeds are that an app reads: reads counted by size, for choosing a byte limit.

``collect.http_get``, and so ``collect.woo``, counts each read here. An app with a reader of its
own counts them too: ``record(len(body), "shop feed")``, or ``record(None, "shop feed")`` for a
read stopped at its limit. ``summary`` gives the counts as plain data and ``text`` as lines to
log or to show on a page.

A size is that of the body the limit is checked against, after any decoding by the transport.
Only counts are kept, under a short label from the app's code: no address, host or content.
"""

from __future__ import annotations

import re
import threading
from bisect import bisect_left
from typing import TypedDict

# The largest size in bytes of each bucket but the last, which has no upper end. In decimal
# bytes, as the limits are: a feed that fits in 4 MB is counted at or below 4,000,000.
EDGES = (250_000, 500_000, 1_000_000, 2_000_000, 4_000_000, 8_000_000, 20_000_000)
_ENDS: tuple[int | None, ...] = (*EDGES, None)
LABEL = "feed"  # a read whose caller gave no label
OTHER = "other"  # a read whose label is not of the form below, or came after MAX_LABELS
MAX_LABELS = 20
_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9 _-]{0,29}")  # no dot, colon or slash, so no address


class Sizes(TypedDict):
    """The reads under one label. ``sizes`` has a pair for every bucket, smallest first: its
    largest size in bytes (None for the last bucket) and the whole reads in it. ``stopped``
    counts the reads that ended at their limit, whose whole size is not known."""

    sizes: list[tuple[int | None, int]]
    stopped: int


# shortcut: in memory, so a restart starts the counts again
_counts: dict[str, list[int]] = {}  # for each label, a count per bucket and then the stopped
_lock = threading.Lock()


def record(size: int | None, label: str = LABEL) -> None:
    """Count one read of ``size`` bytes, or one stopped at its limit when ``size`` is None. A
    label is up to 30 letters, digits, spaces, ``_`` or ``-``, starting with a letter; any other
    is counted as ``other``. Safe from any thread."""
    place = len(EDGES) + 1 if size is None else bisect_left(EDGES, size)
    # Any label at all is accepted: a wrong one must not fail a read that went well.
    if not isinstance(label, str) or not _LABEL.fullmatch(label):
        label = OTHER
    with _lock:
        if label not in _counts and len(_counts) >= MAX_LABELS:
            label = OTHER
        _counts.setdefault(label, [0] * (len(EDGES) + 2))[place] += 1


def summary() -> dict[str, Sizes]:
    """The counts since the process started, by label."""
    with _lock:
        kept = {label: list(counts) for label, counts in sorted(_counts.items())}
    return {
        label: {"sizes": list(zip(_ENDS, counts)), "stopped": counts[-1]}
        for label, counts in kept.items()
    }


def _size(edge: int) -> str:
    return f"{edge // 1_000_000} MB" if edge >= 1_000_000 else f"{edge // 1_000} kB"


def text() -> str:
    """The counts as text, one line for each label; empty buckets are left out."""
    starts = ["0 kB", *(_size(edge) for edge in EDGES)]
    lines = []
    for label, got in summary().items():
        parts = [
            f"{start} to {_size(edge)}: {count}" if edge else f"over {start}: {count}"
            for start, (edge, count) in zip(starts, got["sizes"])
            if count
        ]
        parts.append(f"stopped at the limit: {got['stopped']}")
        lines.append(f"{label}: " + ", ".join(parts))
    return "\n".join(lines) or "No feed read since the start."


def reset() -> None:
    """Forget every count, for a test."""
    with _lock:
        _counts.clear()
