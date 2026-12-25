"""A body with a size limit, through a real ASGI app: refused by its declared length before any
of it is read, and by count as soon as a stream passes the limit."""

import asyncio
import base64
import io
import struct

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from fieldkit import api, images, uploads
from PIL import Image

PATH = "/api/v1/press"


def make_app():
    app = FastAPI()
    api.errors(app)

    @app.post(PATH)
    async def press(request: Request):
        return await uploads.small_body(request)

    @app.post("/api/v1/file")
    async def file(request: Request):
        return {"bytes": len(await uploads.read(request, 10, "That file is too large"))}

    @app.put("/api/v1/piece/{piece}/photo")
    async def give_photo(piece: str, request: Request):
        raw = await uploads.photo(request, "image", PHOTO_LIMIT)
        return {"piece": piece, "bytes": len(raw), "jpeg": len(images.as_jpeg(raw) or b"")}

    @app.put(LARGE)
    async def give_large(request: Request):
        return {"bytes": len(await uploads.photo(request, "image", LARGE_LIMIT))}

    return app


PHOTO = "/api/v1/piece/a1/photo"
PHOTO_LIMIT = 3000
LARGE = "/api/v1/large"
LARGE_LIMIT = 48_000  # its escaped slashes are longer than the room left for the object
NOT_A_PHOTO = (422, {"error": "That is not a photo."})
PHOTO_TOO_LARGE = (413, {"error": "That photo is too large."})


def picture(kind, size=(8, 6), pad=0):
    """A real picture's bytes, ``pad`` more of them than it needs (a reader stops at its end)."""
    out = io.BytesIO()
    Image.new("RGB", size, "teal").save(out, kind)
    return out.getvalue() + b"\0" * pad


def broken_png():
    """A PNG that opens, and whose data stops after five bytes with no chunk behind it."""
    raw = picture("PNG")
    at = raw.index(b"IDAT")
    return raw[: at - 4] + struct.pack(">I", 5) + raw[at : at + 9] + b"\0" * 4 + b"\0\0\0\x02!!!!"


def sent(raw):
    return {"image": base64.b64encode(raw).decode()}


def padded(size):
    """A JSON object of exactly ``size`` bytes."""
    return b'{"a": "' + b"x" * (size - 9) + b'"}'


def streamed(chunks, headers=None):
    """POST ``chunks`` one at a time, as a server hands them on; the answer, and how many of
    them the app took."""
    taken = []

    async def body():
        for chunk in chunks:
            taken.append(len(chunk))
            yield chunk

    async def go():
        transport = httpx.ASGITransport(app=make_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(PATH, content=body(), headers=headers)

    return asyncio.run(go()), len(taken)


def test_a_press_is_read_as_an_object():
    got = TestClient(make_app()).post(PATH, json={"id": 7, "action": "keep"})
    assert (got.status_code, got.json()) == (200, {"id": 7, "action": "keep"})


def test_exactly_at_the_limit_is_read_and_one_byte_more_is_not():
    client = TestClient(make_app())
    assert len(padded(uploads.SMALL)) == uploads.SMALL
    assert client.post(PATH, content=padded(uploads.SMALL)).status_code == 200
    got = client.post(PATH, content=padded(uploads.SMALL + 1))
    assert (got.status_code, got.json()) == (413, {"error": "That request is too large."})


def test_a_declared_length_over_the_limit_is_refused_with_nothing_read():
    got, taken = streamed([b"x" * 1024] * 8, {"Content-Length": str(8 * 1024)})
    assert (got.status_code, got.json()) == (413, {"error": "That request is too large."})
    assert taken == 0


def test_a_stream_with_no_length_stops_as_soon_as_it_passes_the_limit():
    got, taken = streamed([b"x" * 1024] * 100)
    assert "content-length" not in got.request.headers
    assert got.status_code == 413
    assert taken == 5  # 4 KB is the limit; the fifth kilobyte passes it and the rest is left


def test_a_length_that_understates_the_body_does_not_get_past():
    got, taken = streamed([b"x" * 1024] * 100, {"Content-Length": "10"})
    assert got.status_code == 413 and taken == 5


def test_a_length_that_is_not_a_number_is_counted_instead():
    # a superscript two is a digit to str.isdigit and not to int
    got, _ = streamed([b"x" * 1024] * 100, {"Content-Length": b"\xb2"})
    assert got.status_code == 413
    got, _ = streamed([b'{"a": 1}'], {"Content-Length": "many"})
    assert (got.status_code, got.json()) == (200, {"a": 1})


@pytest.mark.parametrize(
    "body,status,error",
    [
        (b"", 400, "That request is not JSON."),
        (b"action=keep", 400, "That request is not JSON."),
        (b"\xff\xfe", 400, "That request is not JSON."),
        (b"[" * 4000, 400, "That request is not JSON."),
        (b"[1, 2]", 422, "That request must be a JSON object."),
        (b"7", 422, "That request must be a JSON object."),
        (b"null", 422, "That request must be a JSON object."),
    ],
)
def test_a_body_that_is_not_a_json_object_is_refused_in_words(body, status, error):
    got = TestClient(make_app()).post(PATH, content=body)
    assert (got.status_code, got.json()) == (status, {"error": error})


def test_read_takes_its_own_limit_and_words():
    client = TestClient(make_app())
    assert client.post("/api/v1/file", content=b"x" * 10).json() == {"bytes": 10}
    got = client.post("/api/v1/file", content=b"x" * 11)
    assert (got.status_code, got.json()) == (413, {"error": "That file is too large."})


@pytest.mark.parametrize("kind", ["JPEG", "PNG"])
def test_a_photo_comes_back_as_the_bytes_that_were_sent(kind):
    raw = picture(kind)
    got = TestClient(make_app()).put(PHOTO, json=sent(raw))
    assert got.status_code == 200
    assert got.json()["bytes"] == len(raw) and got.json()["jpeg"] > 0


def test_a_photo_declared_longer_than_its_limit_allows_is_refused_with_nothing_read():
    async def body():
        taken.append(1)
        yield b"x"

    async def go():
        transport = httpx.ASGITransport(app=make_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.put(PHOTO, content=body(), headers={"Content-Length": "5300"})

    taken = []
    got = asyncio.run(go())
    assert (got.status_code, got.json()) == PHOTO_TOO_LARGE
    assert not taken


def test_a_photo_at_its_limit_is_taken_with_every_slash_the_phone_escapes():
    raw = picture("PNG")
    raw += b"\0" * (-len(raw) % 3)
    raw += (b"\0" * 11 + b"\x3f") * 4000  # in base64, one character in sixteen is a "/"
    raw = raw[:LARGE_LIMIT]
    text = base64.b64encode(raw).decode()
    assert text.count("/") > 3900  # more than the 1024 bytes of room for the object
    body = '{"image": "' + text.replace("/", "\\/") + '"}'  # as Swift's JSONEncoder writes it
    got = TestClient(make_app()).put(LARGE, content=body)
    assert got.status_code == 200 and got.json()["bytes"] == LARGE_LIMIT


def test_a_photo_over_its_limit_once_decoded_is_refused():
    # one byte over: its body is still within what the declared length allows
    raw = picture("PNG")
    raw += b"\0" * (PHOTO_LIMIT + 1 - len(raw))
    got = TestClient(make_app()).put(PHOTO, json=sent(raw))
    assert int(got.request.headers["content-length"]) < 5300
    assert (got.status_code, got.json()) == PHOTO_TOO_LARGE


@pytest.mark.parametrize(
    "body",
    [
        {"image": "not base64!"},
        {"image": "abc"},  # not padded
        {"image": "\u00e9" * 4},
        {"image": 7},
        {"photo": base64.b64encode(b"under another key").decode()},
        {},
    ],
)
def test_text_that_is_not_base64_is_refused_in_words(body):
    got = TestClient(make_app()).put(PHOTO, json=body)
    assert (got.status_code, got.json()) == NOT_A_PHOTO


def test_base64_with_anything_else_in_it_is_refused_not_cleaned_up():
    text = base64.encodebytes(picture("JPEG")).decode()  # broken into lines, as mail does
    assert "\n" in text
    got = TestClient(make_app()).put(PHOTO, json={"image": text})
    assert (got.status_code, got.json()) == NOT_A_PHOTO


@pytest.mark.parametrize(
    "raw", [b"", b"just some text", b"\xff\xd8\xff\xe0 a JPEG by name only", broken_png()]
)
def test_bytes_that_are_not_a_picture_are_refused_whatever_they_are_called(raw):
    got = TestClient(make_app()).put(PHOTO, json=sent(raw), headers={"Content-Type": "image/jpeg"})
    assert (got.status_code, got.json()) == NOT_A_PHOTO


def test_a_photo_body_that_is_not_json_is_refused_as_any_press_is():
    got = TestClient(make_app()).put(PHOTO, content=picture("JPEG"))
    assert (got.status_code, got.json()) == (400, {"error": "That request is not JSON."})
