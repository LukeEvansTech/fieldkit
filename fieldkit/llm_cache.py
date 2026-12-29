"""Ask a model once per question.

The same prompt about the same photos gets the stored answer, so a re-run or a backfill does
not pay twice. Only an answer is stored: a failed call, a cut-off answer, or one with no JSON in it, is asked
again next time. ``ask`` stores a JSON object and ``ask_text`` plain text. Two callers asking the same new question at the same moment both pay; a
collector's sweeps never overlap, so that does not arise. Include ``SCHEMA`` in the app's
schema.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from . import traces
from .db import DB
from .llm import LLM, parse_json
from .runs import now

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_cache (
    key TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    answer TEXT NOT NULL,
    asked TEXT NOT NULL
);
"""


# Why a model stopped, when it simply finished: LiteLLM says "stop", Anthropic's own API says
# "end_turn", and a provider that says nothing (None) is judged by its text. Anything else
# ("length", "content_filter", "tool_calls", "error") means the text is not the whole answer.
NORMAL_STOPS = (None, "stop", "end_turn", "stop_sequence")


def key(
    model: str,
    prompt: str,
    photos: list[Path | bytes] | None = None,
    *,
    system: str = "",
    kind: str = "json",
    extra: dict | None = None,
    max_tokens: int = 1500,
) -> str:
    """A hash of the model, the prompt and the photos' bytes. A changed prompt is a new
    question. ``system`` and ``kind`` ("json" or "text") are part of it too, so a text answer
    and a JSON answer to one prompt never share a row. With no system message and the default
    kind the key is the one earlier versions made, so stored answers are still found. ``extra``
    (stop sequences, a response format, temperature) changes the answer, so when it is given it
    is part of the key as canonical JSON, with ``max_tokens`` (the same default as ``ask``,
    so a key made here finds the row ``ask`` or ``ask_text`` stored). ``timeout`` is not. Half a
    surrogate pair in the prompt or the system message is hashed as it stands. Raises OSError when
    a photo cannot be read."""
    h = hashlib.sha256()
    if system or kind != "json" or extra:
        # No model name is 2**64-1 bytes long, so this prefix cannot begin an older key's input.
        h.update(b"\xff" * 8)
        shape = json.dumps([extra or {}, max_tokens], sort_keys=True, default=str)
        for part in (kind.encode(), system.encode(errors="surrogatepass"), shape.encode()):
            h.update(len(part).to_bytes(8, "big") + part)
    for part in (model.encode(), prompt.encode(errors="surrogatepass")):
        h.update(len(part).to_bytes(8, "big") + part)
    for p in photos or []:
        raw = p if isinstance(p, bytes) else p.read_bytes()
        h.update(len(raw).to_bytes(8, "big") + hashlib.sha256(raw).digest())
    return h.hexdigest()


@traces.span("model.cache")
def ask(
    db: DB,
    model: LLM,
    prompt: str,
    photos: list[Path | bytes] | None = None,
    max_tokens: int = 1500,
    ok: Callable[[dict], bool] | None = None,
    *,
    system: str = "",
    timeout: float | None = None,
    extra: dict | None = None,
) -> dict | None:
    """``model.ask``, answered from the cache when this question has been asked before.

    ``ok`` says whether an object is the answer that was asked for (it has the fields). One
    that is not is returned as None and never stored, so the question is asked again. An answer
    the model cut off (finish reason "length") is returned but never stored. ``system``,
    ``timeout`` and ``extra`` go to the model as ``LLM.complete_full`` takes them; the system
    message is part of the key."""
    try:
        k = key(
            model.model,
            prompt,
            photos,
            system=system,
            extra=extra,
            max_tokens=max_tokens,
        )
    except OSError:
        return None  # a photo gone from the volume: no answer, as model.ask would give
    row = db.one("SELECT answer FROM llm_cache WHERE key = ?", k)
    if row:
        cached = json.loads(row["answer"])
        if ok is None or ok(cached):
            return cached
    options: dict[str, Any] = {"system": system, "timeout": timeout, "extra": extra}
    if hasattr(model, "complete_full"):
        done = model.complete_full(prompt, photos, max_tokens, **options)
        answer = parse_json(done.text) if done else None
        finish = done.finish if done else None
    else:  # a stand-in with only ``ask``, as the apps' tests use
        answer = model.ask(prompt, photos, max_tokens, **{n: v for n, v in options.items() if v})
        finish = None
    if answer is not None and ok is not None and not ok(answer):
        return None
    if answer and finish in NORMAL_STOPS:  # an empty object is no answer worth keeping
        _store(db, k, model.model, json.dumps(answer))
    return answer


@traces.span("model.cache")
def ask_text(
    db: DB,
    model: LLM,
    prompt: str,
    photos: list[Path | bytes] | None = None,
    max_tokens: int = 1500,
    ok: Callable[[str], bool] | None = None,
    *,
    system: str = "",
    timeout: float | None = None,
    extra: dict | None = None,
) -> str | None:
    """``ask`` for an answer that is text. None for a failed call, for text ``ok`` rejects and
    for an empty or blank answer, and for one that stopped for any reason but a normal stop (cut
    off at ``max_tokens``, filtered, a tool call): none of those is stored, so each is asked
    again. A JSON answer that stopped abnormally, or is an empty object, is returned by ``ask``
    but not stored.
    A caller that must tell a cut-off answer from a failed call uses ``model.complete_full``.
    """
    try:
        k = key(
            model.model,
            prompt,
            photos,
            system=system,
            kind="text",
            extra=extra,
            max_tokens=max_tokens,
        )
    except OSError:
        return None
    row = db.one("SELECT answer FROM llm_cache WHERE key = ?", k)
    if row and row["answer"].strip() and (ok is None or ok(row["answer"])):
        return row["answer"]
    done = model.complete_full(
        prompt, photos, max_tokens, system=system, timeout=timeout, extra=extra
    )
    if done is None or done.finish not in NORMAL_STOPS or not done.text.strip():
        return None
    if ok is not None and not ok(done.text):
        return None
    _store(db, k, model.model, done.text)
    return done.text


def _store(db: DB, k: str, model: str, answer: str) -> None:
    db.run(
        "INSERT OR REPLACE INTO llm_cache (key, model, answer, asked) VALUES (?, ?, ?, ?)",
        k,
        model,
        answer,
        now(),
    )
