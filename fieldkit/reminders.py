"""Server settings for the owner's saved items. Each app supplies its deadline windows."""

from typing import NamedTuple

from .db import DB

KEY = "fk_deadline_reminders"


class Window(NamedTuple):
    """A stable delivery key, its phone label and its initial selection."""

    id: str
    label: str
    default: bool = True


def enabled(db: DB) -> bool:
    """An explicit opt-out survives upgrades and changes to individual times."""
    return bool(db.get(KEY, True))


def selected(db: DB, windows: dict[int, Window]) -> dict[int, str]:
    """Read all timing preferences once for the batch of saved items."""
    rows = db.all("SELECT key, value FROM kv WHERE key GLOB ?", KEY + ":*")
    settings = {r["key"]: r["value"] == "true" for r in rows}
    return {n: w.id for n, w in windows.items() if settings.get(f"{KEY}:{w.id}", w.default)}


def stage(remaining: float, windows: dict[int, str]) -> str | None:
    """Closest selected threshold reached, in the caller's units. Zero includes closing day."""
    if remaining < 0:
        return None
    return next((windows[n] for n in sorted(windows) if remaining <= n), None)
