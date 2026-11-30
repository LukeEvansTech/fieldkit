"""A client for an OpenAI-compatible chat endpoint (a LiteLLM proxy), with photos.

Standard library only. ``complete`` returns the model's text and ``ask`` the JSON object in it;
both return ``None`` when the call failed, so a caller can tell "no answer" from an answer.
Calls and cost (LiteLLM's ``x-litellm-response-cost`` header) add up on ``usage``. The key never
reaches the log.
"""

from __future__ import annotations

import base64
import json
import logging
import urllib.request
from dataclasses import dataclass
from pathlib import Path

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


def parse_json(text: str) -> dict | None:
    """The first JSON object in a model's answer, or None. A model sometimes writes braces
    in its prose, or follows its answer with a second, "corrected" object. An answer cut off
    part-way, or a list of objects, is None: an object inside it is a fragment, not the answer."""
    decoder = json.JSONDecoder()
    at = text.find("{")
    while at != -1:
        if _in_list(text, at):  # one of several: no single object is the answer
            return None
        try:
            v, _ = decoder.raw_decode(text, at)
            return v if isinstance(v, dict) else None
        except json.JSONDecodeError:
            end = _closes(text, at)
            if end == -1:  # never closed: cut off, so nothing inside it counts
                return None
            at = text.find("{", end)  # closed but not JSON: prose, look after it
    return None


class LLM:
    def __init__(self, url: str, key: str, model: str, timeout: int = 120):
        self.url, self.key, self.model, self.timeout = url.rstrip("/"), key, model, timeout
        self.usage = Usage()

    @property
    def on(self) -> bool:
        return bool(self.url)

    def complete(
        self, prompt: str, photos: list[Path | bytes] | None = None, max_tokens: int = 1500
    ) -> str | None:
        if not self.url.startswith(("https://", "http://")):
            return None
        try:
            parts = [image_part(p) for p in photos or []]
        except OSError as e:  # a photo that has gone from the volume
            log.warning("llm photo unreadable: %s", type(e).__name__)
            return None
        content = [{"type": "text", "text": prompt}] + parts
        body = json.dumps(
            {
                "model": self.model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": content}],
            }
        ).encode()
        try:
            req = urllib.request.Request(
                f"{self.url}/chat/completions",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
            )
            with _OPENER.open(req, timeout=self.timeout) as r:  # scheme checked above
                cost = r.headers.get("x-litellm-response-cost", "")
                out = json.loads(r.read())
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("llm call failed: %s", type(e).__name__)
            return None
        self.usage.calls += 1
        try:
            self.usage.cost += float(cost or 0)
        except ValueError:
            pass
        try:
            text = out["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            return None
        if text is None:
            return ""
        return text if isinstance(text, str) else None

    def ask(
        self, prompt: str, photos: list[Path | bytes] | None = None, max_tokens: int = 1500
    ) -> dict | None:
        text = self.complete(prompt, photos, max_tokens)
        return parse_json(text) if text is not None else None
