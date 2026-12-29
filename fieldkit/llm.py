"""A client for an OpenAI-compatible chat endpoint (a LiteLLM proxy), with photos.

Standard library only. ``complete`` returns the model's text, ``complete_full`` the text with its finish reason and
``ask`` the JSON object in it; all return ``None`` when the call failed, so a caller can tell
"no answer" from an answer.
Calls and cost (LiteLLM's ``x-litellm-response-cost`` header) add up on ``usage``, and by model on
``/metrics`` (``record``). The key never reaches the log.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import re
import threading
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import traces

if TYPE_CHECKING:
    from .db import DB

log = logging.getLogger(__name__)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The endpoint is configured, so a redirect is a fault. Following one would send the
    bearer key to wherever it points."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


@dataclass
class Usage:
    calls: int = 0
    cost: float = 0.0


OUTCOMES = ("ok", "empty", "failed")
KEPT = "fk_models"  # kv: the calls and spend of every model since the database was made
MODELS = 20  # models counted by name; any more are "other"
_unkept: dict[str, dict[str, float]] = {}  # counted since /metrics last put them in the database
_lock = threading.Lock()


def record(model: str, outcome: str, cost: float = 0.0) -> None:
    """Count one call for ``/metrics``: ``ok``, ``empty`` (an answer with no text in it) or
    ``failed``. ``LLM`` does it; an app with a client of its own calls it."""
    if outcome not in OUTCOMES:
        raise ValueError(f"not an outcome: {outcome!r}")
    with _lock:
        _add(_unkept, model, {outcome: 1, "cost": cost if 0 <= cost < math.inf else 0.0})


def _add(totals: dict[str, dict[str, float]], model: str, more: dict[str, float]) -> None:
    name = model if model in totals or len(totals) < MODELS else "other"
    row = totals.setdefault(name, {})
    for key, n in more.items():
        row[key] = row.get(key, 0) + n


def totals(db: DB | None) -> dict[str, dict[str, float]]:
    """Calls by outcome and ``cost`` for each model. With ``db`` they are moved into it, so they
    outlive a restart; one that cannot be written now is tried again at the next scrape."""
    with _lock:
        if db is None:
            return {model: dict(row) for model, row in _unkept.items()}
        kept: dict[str, dict[str, float]] = db.get(KEPT, {})
        if not _unkept:
            return kept
        try:
            with db.tx() as c:
                c.execute("PRAGMA busy_timeout = 1000")  # a scrape does not wait for a long write
                c.execute("BEGIN IMMEDIATE")
                row = c.execute("SELECT value FROM kv WHERE key = ?", (KEPT,)).fetchone()
                kept = json.loads(row["value"]) if row else {}
                for model, more in _unkept.items():
                    _add(kept, model, more)
                c.execute(
                    "INSERT INTO kv (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (KEPT, json.dumps(kept)),
                )
            _unkept.clear()
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("Model use not kept: %s", type(e).__name__)
            kept = db.get(KEPT, {})
            for model, more in _unkept.items():
                _add(kept, model, more)
        return kept


@dataclass
class Completion:
    """A model's text and why it stopped: ``"stop"``, ``"length"`` (cut off at ``max_tokens``)
    or whatever the provider says; None when it said nothing."""

    text: str
    finish: str | None = None


def image_part(photo: Path | bytes) -> dict:
    """A JPEG as a message part. The bytes must be JPEG: a model refuses an image whose bytes
    do not match the declared type (see ``images.as_jpeg``)."""
    raw = photo if isinstance(photo, bytes) else photo.read_bytes()
    data = base64.b64encode(raw).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}


def _closes(text: str, at: int) -> int:
    """Where the brace opened at ``at`` is closed (the index after it), or -1 if it never is."""
    depth, quoted, escaped = 0, False, False
    for n in range(at, len(text)):
        ch = text[n]
        if escaped:
            escaped = False
        elif quoted:
            escaped, quoted = ch == "\\", ch != '"'
        elif ch == '"':
            quoted = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return n + 1
    return -1


def _in_list(text: str, at: int) -> bool:
    """Whether ``at`` sits inside a ``[`` that is still open, quoted brackets aside."""
    depth, quoted, escaped = 0, False, False
    for ch in text[:at]:
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = quoted
        elif ch == '"':
            quoted = not quoted
        elif not quoted:
            depth += (ch == "[") - (ch == "]")
    return depth > 0


_STRAY_ENDING = re.compile(r',\s*"\s*\}')


def _without_stray_ending(text: str, at: int) -> dict | None:
    """The object at ``at`` when it is complete but for a stray comma and quote before its
    closing brace (``{"notes": "...","}``), which a model writes with finish reason ``stop``."""
    for m in _STRAY_ENDING.finditer(text, at):
        try:
            v = json.loads(text[at : m.start()] + "}")
        except json.JSONDecodeError:
            continue
        return v if isinstance(v, dict) else None
    return None


def parse_json(text: str) -> dict | None:
    """The first JSON object in a model's answer, or None. A model sometimes writes braces
    in its prose, or follows its answer with a second, "corrected" object. An answer cut off
    part-way, or a list of objects, is None: an object inside it is a fragment, not the answer.
    A complete object that ends in a stray comma and quote before its brace is read without them;
    whether every field asked for is there is the caller's check."""
    decoder = json.JSONDecoder()
    at = text.find("{")
    while at != -1:
        if _in_list(text, at):  # one of several: no single object is the answer
            return None
        try:
            v, _ = decoder.raw_decode(text, at)
            return v if isinstance(v, dict) else None
        except json.JSONDecodeError:
            repaired = _without_stray_ending(text, at)
            if repaired is not None:
                return repaired
            end = _closes(text, at)
            if end == -1:  # never closed: cut off, so nothing inside it counts
                return None
            at = text.find("{", end)  # closed but not JSON: prose, look after it
    return None


_TYPED = str.maketrans("‘’ʼ“”–—", "'''\"\"--")


_RUN = 30  # combining marks in a row before a break, as in UAX #15's Stream-Safe Text Format


def _breaks(text: str) -> str:
    """``text`` with a joiner nobody sees after every ``_RUN`` combining marks in a row.

    To normalise is to sort each run, in quadratic time on some releases of Python (3.12.13 is
    one), and an outside page can hold a run of any length. The joiner ends the run there. No
    mark is dropped, so two texts that differ still do."""
    # A few marks have no combining class of their own and come apart into two that do (U+0F73).
    marks = "".join(
        c for c in set(text) if unicodedata.combining(unicodedata.normalize("NFD", c)[0])
    )
    if not marks:
        return text
    return re.sub(f"([{marks}]{{{_RUN}}})(?=[{marks}])", "\\1\u034f", text)


def _plain(text: str) -> str:
    """``text`` as ``quoted`` compares it."""
    # NFC again after casefold: a Greek capital with two accents folds to a letter that can be
    # composed further. NFC and not NFKC, which would read 10² as 102.
    text = unicodedata.normalize("NFC", unicodedata.normalize("NFC", _breaks(text)).casefold())
    return " ".join(text.translate(_TYPED).split())


def quoted(quote: object, text: object, least: int = 1) -> bool:
    """Whether a model's quote is in the text it was given, so it cannot invent its evidence.

    Capitals, runs of whitespace, curly quotes, en and em dashes, and the two ways to encode an
    accented letter do not count; every other character does, accents included. A quote shorter
    than ``least`` characters, counted after that folding, or with nothing in it is not accepted.
    More than 30 combining marks in a row, which no language writes, are compared in groups of 30,
    so such a run matches when both sides encode it the same way.
    Anything that is not a string is False. Check each document on its own: joined together they
    contain phrases that none of them says."""
    if not isinstance(quote, str) or not isinstance(text, str):
        return False
    wanted = _plain(quote)
    return len(wanted) >= max(least, 1) and wanted in _plain(text)


class LLM:
    def __init__(self, url: str, key: str, model: str, timeout: int = 120):
        self.url, self.key, self.model, self.timeout = url.rstrip("/"), key, model, timeout
        self.usage = Usage()

    @property
    def on(self) -> bool:
        return bool(self.url)

    def complete(
        self,
        prompt: str,
        photos: list[Path | bytes] | None = None,
        max_tokens: int = 1500,
        *,
        system: str = "",
        timeout: float | None = None,
        extra: dict | None = None,
    ) -> str | None:
        done = self.complete_full(
            prompt, photos, max_tokens, system=system, timeout=timeout, extra=extra
        )
        return done.text if done else None

    @traces.measured("model.complete", lambda value: "error" if value is None else "ok")
    def complete_full(
        self,
        prompt: str,
        photos: list[Path | bytes] | None = None,
        max_tokens: int = 1500,
        *,
        system: str = "",
        timeout: float | None = None,
        extra: dict | None = None,
    ) -> Completion | None:
        """``complete`` with the finish reason. ``system`` is sent as a system message,
        ``timeout`` replaces the constructor's for this call, and ``extra`` (temperature,
        reasoning effort, anything the provider reads) is added to the request as given. It
        cannot replace the model, the messages or ``max_tokens``."""
        if not self.url:
            traces.outcome("off")
            return None
        if not self.url.startswith(("https://", "http://")):
            return None
        try:
            parts = [image_part(p) for p in photos or []]
        except OSError as e:  # a photo that has gone from the volume
            log.warning("llm photo unreadable: %s", type(e).__name__)
            return None
        content = [{"type": "text", "text": prompt}] + parts
        messages: list[dict] = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": content})
        body = json.dumps(
            {**(extra or {}), "model": self.model, "max_tokens": max_tokens, "messages": messages}
        ).encode()
        try:
            req = urllib.request.Request(
                f"{self.url}/chat/completions",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
            )
            wait = self.timeout if timeout is None else timeout
            with _OPENER.open(req, timeout=wait) as r:  # scheme checked above
                cost = r.headers.get("x-litellm-response-cost", "")
                out = json.loads(r.read())
        except Exception as e:  # pylint: disable=broad-exception-caught
            # a refused key, a spent budget and a broken model are all an HTTPError
            status = f" {e.code}" if isinstance(e, urllib.error.HTTPError) else ""
            log.warning("llm call failed: %s%s", type(e).__name__, status)
            record(self.model, "failed")
            return None
        self.usage.calls += 1
        try:
            spent = float(cost or 0)
        except ValueError:
            spent = 0.0
        self.usage.cost += spent
        try:
            choice = out["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            choice, text = {}, False  # no answer in it, which is not an empty one
        record(self.model, "ok" if text and isinstance(text, str) else "empty", spent)
        if text is None:
            text = ""
        if not isinstance(text, str):
            return None
        finish = choice.get("finish_reason")
        return Completion(text, finish if isinstance(finish, str) else None)

    def ask(
        self,
        prompt: str,
        photos: list[Path | bytes] | None = None,
        max_tokens: int = 1500,
        *,
        system: str = "",
        timeout: float | None = None,
        extra: dict | None = None,
    ) -> dict | None:
        text = self.complete(
            prompt, photos, max_tokens, system=system, timeout=timeout, extra=extra
        )
        return parse_json(text) if text is not None else None
