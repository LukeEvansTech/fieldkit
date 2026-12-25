"""A body with a size limit, through a real ASGI app: refused by its declared length before any
of it is read, and by count as soon as a stream passes the limit."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from fieldkit import api, uploads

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

    return app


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
