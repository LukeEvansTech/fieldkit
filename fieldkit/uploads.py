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

Files a person picks on a page arrive as a multipart form. ``form`` refuses the post by its
declared length before any of it is read, and ``files`` reads each file under its own limit,
hands it to the app's ``save`` and says which were saved and which were not, for the same page
to show (``python-multipart`` comes with the ``web`` extra):

    @app.post("/pictures", dependencies=[Depends(guard.same_origin)])
    async def give(request: Request):
        async with uploads.form(request, 64_000_000) as posted:
            taken = await uploads.files(posted, "pictures", 8_000_000, keep, image=True)
        return page(request, taken)  # taken.saved, and taken.refused as (name, sentence)

These two answer a browser, so their refusals are ``HTTPException``, as the pages' are.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.exceptions import HTTPException
from starlette.requests import Request

from . import images
from .api import Problem

SMALL = 4096  # a press is a few short fields
TOO_LARGE = "That request is too large."
PHOTO_TOO_LARGE = "That photo is too large."
NOT_A_PHOTO = "That is not a photo."
NO_LENGTH = "That upload does not say how large it is."
NOT_FILES = "A file upload is expected."
FILE_TOO_LARGE = "That file is too large."
NOT_A_PICTURE = "That is not a picture."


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
    that is not base64, and bytes ``images.as_jpeg`` does not take are each a 422: the picture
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
    try:
        await run_in_threadpool(images.checked_jpeg, raw, 1)
    except images.PhotoError as exc:
        if exc.temporary:
            raise Problem(503, "Could not convert the photo. Try again.") from None
        raise Problem(422, NOT_A_PHOTO) from None
    except ValueError:
        raise Problem(422, NOT_A_PHOTO) from None
    return raw


@dataclass
class Taken:
    """What became of the files in one post: the names saved, and each one refused with a
    sentence saying why."""

    saved: list[str] = field(default_factory=list)
    refused: list[tuple[str, str]] = field(default_factory=list)


@asynccontextmanager
async def form(request: Request, limit: int, too_large: str = TOO_LARGE) -> AsyncIterator[FormData]:
    """The posted multipart form, for a post of at most ``limit`` bytes, every file in it.

    The form parser writes a file part of any size to disk, so the post is refused here on
    its declared ``Content-Length``, with nothing read: 413 over the limit, and 411 with no
    length, or with a ``Transfer-Encoding``, which some servers follow in place of the length
    beside it. Anything but a multipart form is a 415."""
    declared = request.headers.get("content-length", "")
    if not (declared.isascii() and declared.isdigit()) or "transfer-encoding" in request.headers:
        raise HTTPException(411, NO_LENGTH)
    if int(declared) > limit:
        raise HTTPException(413, too_large)
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(415, NOT_FILES)
    async with request.form() as posted:
        yield posted


async def files(
    posted: FormData,
    name: str,
    limit: int,
    save: Callable[[str, bytes, str], str | None],
    image: bool = False,
) -> Taken:
    """Read each file picked in the field ``name``, one at a time, and hand it to ``save``.

    ``save(name, raw, kind)`` runs off the event loop and returns nothing once the file is
    kept, or a sentence refusing it. ``name`` is the file's own name with any folder cut off,
    still the sender's text (``file`` when no name is left). A file over ``limit`` bytes is refused without being read past
    it. With ``image``, ``kind`` is the picture's type as ``images.mime`` reads it from the
    bytes, and a file that is not a picture is refused, whatever its name and the browser
    say; otherwise ``kind`` is empty. No file picked is a ``Taken`` with nothing in it."""
    taken = Taken()
    for part in posted.getlist(name):
        # a browser posts an empty nameless part for a field nothing was picked in
        if not isinstance(part, UploadFile) or not part.filename:
            continue
        shown = part.filename.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if shown in ("", ".", ".."):  # a folder, not a name
            shown = "file"
        raw = await part.read(limit + 1)
        kind, why = "", None
        if len(raw) > limit:
            why = FILE_TOO_LARGE
        elif image:
            found = await run_in_threadpool(images.mime, raw)
            kind, why = found or "", None if found else NOT_A_PICTURE
        if why is None:
            why = await run_in_threadpool(save, shown, raw, kind)
        if why:
            taken.refused.append((shown, why))
        else:
            taken.saved.append(shown)
    return taken
