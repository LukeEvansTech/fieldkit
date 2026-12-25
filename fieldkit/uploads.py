"""A request body with a size limit, refused before it is all read. Needs the ``web`` extra.

FastAPI reads a whole body before a route can refuse it, so a route that takes ``body: dict``
has already held whatever was sent. A route that takes the ``Request`` and reads it here holds
no more than its limit:

    @app.post("/api/v1/act")
    async def act(request: Request):
        press = await uploads.small_body(request)  # a JSON object of at most 4 KB

A photo from the phone arrives as base64 in a JSON object; ``photo`` reads it under the same
limit and answers with the picture's bytes, or refuses in words:

    @app.put("/api/v1/collection/{piece_id}/photo")
    async def give_photo(piece_id: str, request: Request):
        raw = await uploads.photo(request, "image", 25_000_000)
        name = await run_in_threadpool(images.store, raw, img_dir, 1600)

A refusal is an ``api.Problem``, so the app needs ``api.errors`` (``api.mount`` calls it).
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from . import images
from .api import Problem

SMALL = 4096  # a press is a few short fields
TOO_LARGE = "That request is too large."
PHOTO_TOO_LARGE = "That photo is too large."
NOT_A_PHOTO = "That is not a photo."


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


async def small_body(
    request: Request, limit: int = SMALL, too_large: str = TOO_LARGE
) -> dict[str, Any]:
    """A JSON press: the body as an object, read through ``read``. Anything that is not JSON
    is a 400, and JSON that is not an object (a list, a number) a 422."""
    raw = await read(request, limit, too_large)
    try:
        found = json.loads(raw)
    except (ValueError, RecursionError) as exc:  # brackets nested past the interpreter's limit
        raise Problem(400, "That request is not JSON.") from exc
    if not isinstance(found, dict):
        raise Problem(422, "That request must be a JSON object.")
    return found


def _room(limit: int) -> int:
    """The longest body a photo of ``limit`` bytes makes: base64 is four characters for every
    three bytes, and the phone's JSON writes each ``/`` in it as two."""
    encoded = 4 * -(-limit // 3)
    # shortcut: room for 1 character in 16 being a "/" (1 in 64 is usual); a picture that is
    # mostly 0xFF bytes and near the limit is refused as too large. Double it if one ever is.
    return encoded + encoded // 16 + 1024  # and the object around it


async def photo(request: Request, key: str, limit: int) -> bytes:
    """The picture sent as base64 under ``key`` of a JSON body, as its own bytes, at most
    ``limit`` of them: what ``images.store`` takes.

    A body longer than a photo of ``limit`` bytes could make is a 413 by its declared length,
    with nothing read; so is a photo over the limit once decoded. No text under ``key``, text
    that is not base64, and bytes Pillow cannot read as a picture are each a 422: the picture
    is opened here, never taken at its word."""
    body = await small_body(request, _room(limit), PHOTO_TOO_LARGE)
    text = body.get(key)
    if not isinstance(text, str):
        raise Problem(422, NOT_A_PHOTO)
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:  # ValueError: a character outside ASCII
        raise Problem(422, NOT_A_PHOTO) from exc
    if len(raw) > limit:
        raise Problem(413, PHOTO_TOO_LARGE)
    # one pixel wide: the whole picture is still read, and nothing large is written out
    if await run_in_threadpool(images.as_jpeg, raw, 1) is None:
        raise Problem(422, NOT_A_PHOTO)
    return raw
