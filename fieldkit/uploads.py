"""A request body with a size limit, refused before it is all read. Needs the ``web`` extra.

FastAPI reads a whole body before a route can refuse it, so a route that takes ``body: dict``
has already held whatever was sent. A route that takes the ``Request`` and reads it here holds
no more than its limit:

    @app.post("/api/v1/act")
    async def act(request: Request):
        press = await uploads.small_body(request)  # a JSON object of at most 4 KB

A refusal is an ``api.Problem``, so the app needs ``api.errors`` (``api.mount`` calls it).
"""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request

from .api import Problem

SMALL = 4096  # a press is a few short fields
TOO_LARGE = "That request is too large."


async def read(request: Request, limit: int, too_large: str = TOO_LARGE) -> bytes:
    """The request's body, at most ``limit`` bytes, else a 413 saying ``too_large``.

    A declared ``Content-Length`` over the limit is refused with nothing read. The stream is
    counted as well and dropped as soon as it passes the limit, so a body sent in chunks with
    no length, or with a length that understates it, gets no further."""
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit() and int(declared) > limit:
        raise Problem(413, too_large)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > limit:
            raise Problem(413, too_large)
    return bytes(raw)


async def small_body(request: Request, limit: int = SMALL) -> dict[str, Any]:
    """A JSON press: the body as an object, read through ``read``. Anything that is not JSON
    is a 400, and JSON that is not an object (a list, a number) a 422."""
    raw = await read(request, limit)
    try:
        found = json.loads(raw)
    except (ValueError, RecursionError) as exc:  # brackets nested past the interpreter's limit
        raise Problem(400, "That request is not JSON.") from exc
    if not isinstance(found, dict):
        raise Problem(422, "That request must be a JSON object.")
    return found
