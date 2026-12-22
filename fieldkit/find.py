"""What a search box matches, on the server: the rule the pages' ``finder`` and the phone's
``matching`` follow, for a list in pages, which only the server can search whole.

``DB`` offers it to SQL as well: ``WHERE found(?, name, place)``, ahead of any LIMIT.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache

# a phone types the curly ones, most sources write the straight
_QUOTES = {"‘": "'", "’": "'", "“": '"', "”": '"'}


def fold(text: str) -> str:
    """ "Pokémon" -> "pokemon": what both sides of a match are compared as."""
    text = unicodedata.normalize("NFKD", text)
    for char in set(text):  # each character once: a search folds whole articles
        if char in _QUOTES or unicodedata.category(char).startswith("M"):
            text = text.replace(char, _QUOTES.get(char, ""))
    return text.lower()


@lru_cache(maxsize=16)  # SQL asks once per row, with the same query
def _words(q: str) -> list[str]:
    return fold(q).split()


def matches(q: str | None, *texts: object) -> bool:
    """Every word of ``q`` is somewhere in the texts, ignoring case, accents and curly quotes.

    A blank ``q`` matches everything; a text that is None is skipped."""
    words = _words(q or "")
    if not words:
        return True
    text = fold(" ".join(str(t) for t in texts if t is not None))
    return all(word in text for word in words)
