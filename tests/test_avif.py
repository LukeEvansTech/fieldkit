"""An AVIF photo is converted in a process of its own: what comes back, each limit, and that the
app's own process never opens one. The real conversion runs on Linux, where its limits hold."""

import base64
import io
import json
import os
import sys
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.testclient import TestClient
from fieldkit import apart, api, images, mail, uploads
from PIL import AvifImagePlugin, Image

LINUX = pytest.mark.skipif(sys.platform != "linux", reason="only Linux enforces the limits")
HEADER = b"\0\0\0\x1cftypavif\0\0\0\0avifmif1miaf"  # an AVIF by its first bytes, and no more
JPEG = b"\xff\xd8\xff"
WORKER = Path(images.__file__).with_name("_avif.py")
CORNERS = {"red": (0, 0), "lime": (1, 0), "blue": (0, 1), "white": (1, 1)}


@pytest.fixture(autouse=True)
def _never_opened_here(monkeypatch):
    """No test may open an AVIF in this process, which stands for the app's."""
    opened = []
    monkeypatch.setattr(AvifImagePlugin.AvifImageFile, "_open", lambda *_: opened.append(1))
    yield
    assert not opened


@pytest.fixture(name="started", autouse=True)
def _nothing_left(monkeypatch):
    """Every process a test started. After the test each is dead and waited for."""
    children = []

    class Recorded(apart.subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            children.append(self)

    monkeypatch.setattr(apart.subprocess, "Popen", Recorded)
    yield children
    for child in children:
        assert child.returncode is not None and child.stdout.closed
        with pytest.raises(ProcessLookupError):
            os.kill(child.pid, 0)
    assert not images._avif_turn.locked()  # pylint: disable=protected-access


@pytest.fixture(name="worker")
def _worker(monkeypatch, tmp_path_factory):
    """Puts a script in the worker's place."""

    def use(code):
        script = tmp_path_factory.mktemp("worker") / "worker.py"
        script.write_text(f"import sys\n{code}\n", encoding="utf-8")
        monkeypatch.setattr(images, "_AVIF_WORKER", script)

    return use


def corners(size):
    img = Image.new("RGB", size)
    w, h = size[0] // 2, size[1] // 2
    for colour, (x, y) in CORNERS.items():
        img.paste(colour, (x * w, y * h, size[0] if x else w, size[1] if y else h))
    return img


def avif(size=(80, 60), turned=1):
    """A real AVIF with a colour in each corner once it is upright."""
    Image.init()
    if "AVIF" not in Image.SAVE:
        pytest.skip("This Pillow has no AVIF encoder")
    img = corners(size)
    if turned == 6:
        img = img.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = turned
    out = io.BytesIO()
    img.save(out, "AVIF", exif=exif, quality=90, speed=10, max_threads=1)
    return out.getvalue()


def upright(jpeg, size):
    with Image.open(io.BytesIO(jpeg)) as img:
        assert (img.format, img.mode, img.size) == ("JPEG", "RGB", size)
        for colour, (x, y) in CORNERS.items():
            got = img.getpixel((img.width * (1 + 2 * x) // 4, img.height * (1 + 2 * y) // 4))
            want = Image.new("RGB", (1, 1), colour).getpixel((0, 0))
            assert all(abs(a - b) < 20 for a, b in zip(got, want)), (colour, got)
    return True


# The real conversion.


@LINUX
@pytest.mark.parametrize("turned", [1, 6])
def test_an_avif_comes_back_upright_at_the_size_asked_for(turned):
    raw = avif((400, 300), turned)
    assert upright(images.as_jpeg(raw), (400, 300))
    assert upright(images.as_jpeg(raw, 200), (200, 150))
    assert upright(images.as_jpeg(raw, 900), (400, 300))  # never made larger
    assert upright(mail.thumb(raw, 100), (100, 75))


@LINUX
@pytest.mark.parametrize("turned", [1, 6])
def test_phone_photo_with_the_default_budget(turned):
    raw = avif((4000, 3000), turned)
    assert upright(images.as_jpeg(raw, 1600), (1600, 1200))


@LINUX
def test_the_quality_reaches_the_jpeg():
    raw = avif((400, 300))
    assert len(images.as_jpeg(raw, quality=20)) < len(images.as_jpeg(raw, quality=95))


@LINUX
def test_an_avif_is_stored_downloaded_and_kept_whole(tmp_path, monkeypatch):
    raw = avif((800, 600))
    name = images.store(raw, tmp_path)
    assert upright((tmp_path / name).read_bytes(), (640, 480))
    monkeypatch.setattr(images, "fetch", lambda _url, _referer="": raw)
    assert images.download("https://shop.example/a.avif", tmp_path) == name
    monkeypatch.setattr(images.net, "save_public", lambda _url, path, **_: path.write_bytes(raw))
    whole = images.keep_original("https://shop.example/a.jpg", tmp_path)
    assert whole.endswith("-full.jpg") and upright((tmp_path / whole).read_bytes(), (800, 600))
    assert images.unbar(whole, tmp_path) == whole
    assert {p.name for p in tmp_path.iterdir()} == {name, whole}


@LINUX
def test_an_avif_is_accepted_up_to_the_pixel_limit(monkeypatch):
    exact, over = avif((80, 60)), avif((81, 60))
    monkeypatch.setattr(images, "MAX_PIXELS", 80 * 60)
    assert images.as_jpeg(exact)
    assert images.as_jpeg(over) is None


def photo_app(folder=None):
    app = FastAPI()
    api.errors(app)

    @app.put("/photo")
    async def give(request: Request):
        raw = await uploads.photo(request, "image", 100_000)
        if folder is not None:
            await run_in_threadpool(images.store, raw, folder, 1600)
        return {"bytes": len(raw)}

    return TestClient(app)


@LINUX
def test_an_avif_can_be_uploaded():
    raw = avif()
    got = photo_app().put("/photo", json={"image": base64.b64encode(raw).decode()})
    assert (got.status_code, got.json()) == (200, {"bytes": len(raw)})


@pytest.mark.parametrize("fail_at", [1, 2])
@pytest.mark.parametrize("timed_out", [True, False])
def test_upload_and_storage_fail_in_words(monkeypatch, tmp_path, fail_at, timed_out):
    calls = []

    def convert(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == fail_at:
            raise apart.Stopped("conversion stopped", timed_out=timed_out)
        return JPEG

    monkeypatch.setattr(apart, "run", convert)
    got = photo_app(tmp_path).put("/photo", json={"image": base64.b64encode(HEADER).decode()})
    assert got.status_code == (503 if timed_out else 422)
    assert ("Try again" in got.json()["error"]) is timed_out
    assert len(calls) == fail_at and not list(tmp_path.iterdir())


def test_an_upload_that_only_starts_like_an_avif_is_refused_in_words():
    got = photo_app().put("/photo", json={"image": base64.b64encode(HEADER).decode()})
    assert (got.status_code, got.json()) == (422, {"error": "That is not a photo."})


@LINUX
def test_a_broken_avif_fails_alone():
    raw = avif()
    assert images.as_jpeg(raw[: len(raw) // 2]) is None
    assert images.as_jpeg(raw)


# The limits of the process.


@LINUX
def test_the_memory_limit_is_the_systems(worker):
    """It holds before the photo is read, and what it refuses is never allocated."""
    worker(
        "import json, resource, runpy\n"
        f"real = runpy.run_path({str(WORKER)!r})\n"
        "memory, seconds = map(int, sys.argv[4:])\n"
        "real['confine'](memory, seconds)\n"
        "try: bytearray(memory)\n"
        "except MemoryError: refused = True\n"
        "else: refused = False\n"
        "names = 'RLIMIT_AS', 'RLIMIT_CPU', 'RLIMIT_FSIZE'\n"
        "held = [resource.getrlimit(getattr(resource, n)) for n in names]\n"
        "sys.stdout.buffer.write(b'\\xff\\xd8\\xff' + json.dumps([refused, held]).encode())\n"
    )
    refused, held = json.loads(images.as_jpeg(HEADER)[3:])
    assert refused
    assert held[0] == [images.AVIF_MEMORY] * 2
    assert held[1] == [int(images.AVIF_SECONDS) + 1] * 2 and held[2] == [0, 0]


@LINUX
def test_an_avif_that_needs_more_memory_than_there_is_fails_alone(monkeypatch):
    small, large = avif(), avif((4000, 3000))
    with monkeypatch.context() as less:
        less.setattr(images, "AVIF_MEMORY", 96 * 1024**2)
        assert images.as_jpeg(small)
        assert images.as_jpeg(large) is None
        assert images.as_jpeg(small)
    assert images.as_jpeg(large)


@LINUX
@pytest.mark.parametrize("missing", [False, True])
def test_a_pillow_with_no_avif_decoder_refuses_it(worker, missing):
    block = "sys.modules['PIL._avif'] = None\n" if missing else ""
    worker(f"import runpy\n{block}runpy.run_path({str(WORKER)!r}, run_name='__main__')")
    assert (images.as_jpeg(avif()) is None) is missing


@pytest.mark.skipif(sys.platform == "linux", reason="Linux holds the memory limit")
def test_no_avif_is_converted_where_the_memory_limit_would_not_hold(started, caplog):
    assert images.as_jpeg(HEADER) is None and len(started) == 1
    assert "not converted: the process ended with an error" in caplog.text


# What the app does with the process, whatever the process does.


def test_the_worker_is_given_the_photo_its_limits_and_nothing_of_the_app(worker, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "hunter2")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/python/lib")
    monkeypatch.setattr(images, "MAX_PIXELS", 48)
    worker(
        "import json, os\n"
        "said = [sys.argv[1:], sys.flags.isolated, dict(os.environ), sys.stdin.read()]\n"
        "sys.stdout.buffer.write(b'\\xff\\xd8\\xff' + json.dumps(said).encode())"
    )
    args, isolated, env, read = json.loads(images.as_jpeg(HEADER, 640, 80)[3:])
    assert args == ["48", "640", "80", str(images.AVIF_MEMORY), str(int(images.AVIF_SECONDS) + 1)]
    assert isolated == 1 and read.encode() == HEADER
    # Python sets the first of these itself, and macOS the second
    assert set(env) - {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"} == {"LD_LIBRARY_PATH"}


@pytest.mark.parametrize(
    "code",
    ["sys.exit(3)", "import os; os.kill(os.getpid(), 9)", "print('no picture')", "pass"],
    ids=["error", "killed", "not a JPEG", "nothing"],
)
def test_a_conversion_that_fails_is_a_photo_that_cannot_be_read(worker, started, tmp_path, code):
    worker(code)
    assert images.as_jpeg(HEADER) is None and len(started) == 1  # and it is not tried again
    with pytest.raises(ValueError):
        images.store(HEADER, tmp_path)
    assert not list(tmp_path.iterdir())
    worker("sys.stdout.buffer.write(b'\\xff\\xd8\\xff')")
    assert images.as_jpeg(HEADER) == JPEG  # the next one has its turn


def test_a_conversion_that_stalls_is_killed(worker, started, monkeypatch, caplog):
    monkeypatch.setattr(images, "AVIF_SECONDS", 0.5)
    worker("import time; time.sleep(60)")
    assert images.as_jpeg(HEADER) is None
    assert started[0].returncode == -9 and "time limit" in caplog.text


def test_too_many_bytes_in_or_out_are_refused(worker, started, monkeypatch, caplog):
    monkeypatch.setattr(images, "AVIF_BYTES", len(HEADER))
    assert images.as_jpeg(HEADER + b"\0") is None and not started
    worker("sys.stdout.buffer.write(b'\\xff\\xd8\\xff' + b'x' * 1000)")
    assert images.as_jpeg(HEADER) is None and "output limit" in caplog.text


def test_a_python_that_cannot_start_refuses_the_photo(monkeypatch, caplog):
    monkeypatch.setattr(images.sys, "executable", "/missing/hunter2")
    assert images.as_jpeg(HEADER) is None
    assert "FileNotFoundError" in caplog.text and "hunter2" not in caplog.text


def test_one_is_converted_at_a_time(worker, tmp_path):
    worker(
        "import os, time\n"
        f"busy = {str(tmp_path / 'busy')!r}\n"
        "os.mkdir(busy)\n"  # fails while another is there
        "time.sleep(0.2)\n"
        "os.rmdir(busy)\n"
        "sys.stdout.buffer.write(b'\\xff\\xd8\\xff')"
    )
    got = []
    threads = [
        threading.Thread(target=lambda: got.append(images.as_jpeg(HEADER))) for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert got == [JPEG] * 3


def test_the_wait_for_a_turn_ends(started, monkeypatch, caplog):
    monkeypatch.setattr(images, "AVIF_SECONDS", 0.05)
    with images._avif_turn:  # pylint: disable=protected-access
        assert images.as_jpeg(HEADER) is None
    assert not started and "worker is busy" in caplog.text


def test_a_full_queue_does_not_tie_up_another_thread(monkeypatch, started):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(images, "_avif_slots", slots)
    with slots, pytest.raises(images.PhotoError) as raised:
        images.checked_jpeg(HEADER, 1)
    assert raised.value.temporary and not started


# Which photos go there.


def test_an_avif_the_app_does_not_take_starts_nothing(started, monkeypatch):
    with monkeypatch.context() as fewer:
        fewer.setattr(images, "PHOTOS", images.DRAWN)
        assert images.as_jpeg(HEADER) is None
    Image.init()
    monkeypatch.delitem(Image.OPEN, "AVIF")
    assert images.as_jpeg(HEADER) is None
    assert not started


@pytest.mark.parametrize("brand", [b"avif", b"avis", b"mif1", b"msf1"])
def test_every_file_pillow_takes_for_an_avif_goes_to_the_worker(worker, brand):
    worker("sys.stdout.buffer.write(b'\\xff\\xd8\\xff')")
    raw = HEADER.replace(b"avif", brand, 1)
    assert AvifImagePlugin._accept(raw[:16])  # pylint: disable=protected-access
    assert images.as_jpeg(raw) == JPEG


def test_other_photos_and_the_other_readers_start_nothing(started, tmp_path):
    for kind in images.DRAWN:
        out = io.BytesIO()
        Image.new("RGB", (8, 6), "teal").save(out, kind)
        assert images.as_jpeg(out.getvalue()) and images.mime(out.getvalue())
    name = "a" * 24 + "-full.jpg"
    (tmp_path / name).write_bytes(HEADER)  # an AVIF under a stored photo's name
    assert images.mime(HEADER) is None and images.unbar(name, tmp_path) == name
    assert not started
