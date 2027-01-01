"""Listing photos: download once and keep a JPEG copy on the volume.

Shop image URLs expire with the listing and some refuse hotlinking, so pages and emails serve
the local copy. Shops also serve PNG or WebP under a ``.jpg`` name; ``as_jpeg`` makes the bytes
match the name before a model or a mail client sees them.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import sys
import threading
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from stat import S_ISREG
from typing import Any

from PIL import Image, ImageChops, ImageOps

from . import _colour, net, traces

log = logging.getLogger(__name__)
MAX_SIDE = 640
MAX_PIXELS = 40_000_000  # width times height; a picture of more is not decoded
DRAWN = ("PNG", "JPEG", "GIF", "WEBP")  # what a browser draws; no other reader is tried
PHOTOS = (*DRAWN, "AVIF")  # what a photo may arrive as; it is kept as a JPEG
# An AVIF is never opened in the app's own process: ``_avif.py`` converts it in another, which
# may use this much. The memory is half of the 512 MiB an app has.
AVIF_MEMORY = 256 * 1024**2
AVIF_SECONDS = 15.0  # for the conversion, and as long again to wait for one under way
AVIF_BYTES = 25_000_000  # the most that goes in, and the most that comes out
_AVIF_WORKER = Path(__file__).with_name("_avif.py")
_avif_turn = threading.Lock()  # one at a time: the memory is there once
_avif_slots = threading.BoundedSemaphore(4)  # one reader and at most three waiting threads
# What a browser or the phone may do with a picture. Never ``public``: an app's pictures are
# one person's, so only their own browser or phone keeps a copy, not a cache in between.
FOREVER = "private, max-age=31536000, immutable"  # the address changes when the content does
CHECK = "private, no-cache"  # keep it, and ask each time whether it is still the same
# What mount names a kept file by its ending; any other name is a JPEG, as store makes them.
KINDS = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif", ".mp4": "video/mp4"}
_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}")  # no path, no hidden file
_STORED = re.compile(r"[0-9a-f]{24}(?:-(\d+|full))?\.jpg")  # a name store or keep_original made


def _host(url: str) -> str:
    """For a log line: the host only, because a photo URL can be signed."""
    try:
        return urllib.parse.urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


@traces.span("image.fetch")
def fetch(url: str, referer: str = "", limit: int = 8_000_000) -> bytes:
    """The bytes of a photo link from a feed. Raises ValueError for a link that is not http(s)
    or does not lead to a public address."""
    return net.get_public(url, referer, limit)


def _open(source: Path | io.BytesIO, formats: tuple[str, ...]) -> Image.Image:
    """The picture with its size read and its pixels not yet. Raises ValueError when it has more
    than ``MAX_PIXELS``, and what Pillow raises when it is none of ``formats``. AVIF is never
    one of them here: see ``_from_avif``."""
    Image.init()
    # A Pillow built without a reader refuses that format, not every photo: ``Image.open``
    # raises KeyError for a name it does not know.
    known = tuple(f for f in formats if f in Image.OPEN and f != "AVIF")
    img = Image.open(source, formats=known)
    w, h = img.size
    if w * h > MAX_PIXELS:
        img.close()
        log.warning("a picture of %d x %d pixels is over the limit of %d", w, h, MAX_PIXELS)
        raise ValueError("too many pixels")
    return img


def _is_avif(raw: bytes) -> bool:
    """Whether Pillow would hand the bytes to its AVIF reader, told without asking it."""
    return raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis", b"mif1", b"msf1")


@contextmanager
def _avif_slot() -> Iterator[bool]:
    """Wait at most one conversion for the memory budget to be free."""
    if not _avif_slots.acquire(blocking=False):
        yield False
        return
    try:
        acquired = _avif_turn.acquire(timeout=AVIF_SECONDS)
        try:
            yield acquired
        finally:
            if acquired:
                _avif_turn.release()
    finally:
        _avif_slots.release()


class PhotoError(ValueError):
    """An unreadable picture or a temporary failure while converting it."""

    def __init__(self, *, temporary: bool = False) -> None:
        self.temporary = temporary
        super().__init__("photo conversion unavailable" if temporary else "not an image")


def _from_avif(raw: bytes, max_side: int, quality: int) -> bytes | None:
    """None for a bad AVIF. Raise PhotoError if the worker is temporarily unavailable."""
    Image.init()
    if "AVIF" not in PHOTOS or "AVIF" not in Image.OPEN or os.name != "posix":
        return None
    # Only this path needs the POSIX process controls in apart.
    from . import apart

    if len(raw) > AVIF_BYTES:
        log.warning("an AVIF photo of %d bytes is over the limit of %d", len(raw), AVIF_BYTES)
        return None
    limits = (MAX_PIXELS, max_side, quality, AVIF_MEMORY, int(AVIF_SECONDS) + 1)
    # Python may need this one to start; nothing else of the app's environment goes along.
    env = {k: v for k, v in os.environ.items() if k == "LD_LIBRARY_PATH"}
    try:
        with _avif_slot() as acquired:
            if not acquired:
                log.warning("an AVIF photo was not converted: the worker is busy")
                raise PhotoError(temporary=True)
            jpeg = apart.run(
                [sys.executable, "-I", "-B", str(_AVIF_WORKER), *map(str, limits)],
                raw,
                seconds=AVIF_SECONDS,
                limit=AVIF_BYTES,
                env=env,
            )
    except apart.Stopped as e:  # its text is fixed words
        log.warning("an AVIF photo was not converted: %s", e)
        if e.timed_out:
            raise PhotoError(temporary=True) from None
        return None
    except OSError as e:
        log.warning("an AVIF photo was not converted: %s", type(e).__name__)
        raise PhotoError(temporary=True) from None
    if not jpeg.startswith(b"\xff\xd8\xff"):
        log.warning("the AVIF worker did not return a JPEG")
        raise PhotoError(temporary=True)
    return jpeg


def as_jpeg(raw: bytes, max_side: int = 0, quality: int = 85) -> bytes | None:
    """The image as JPEG bytes in sRGB, shrunk to ``max_side`` when given; None when it is not an image
    in one of the formats in ``PHOTOS``, or has more than ``MAX_PIXELS``. An AVIF is converted in
    a process of its own, and is None too when it needs more memory or time than that has."""
    if _is_avif(raw):
        try:
            return _from_avif(raw, max_side, quality)
        except PhotoError:
            return None
    try:
        img = _open(io.BytesIO(raw), PHOTOS)
        if max_side and img.format in ("JPEG", "MPO"):  # MPO: as in ``mime``
            # Before anything loads it: the decoder then makes the picture at 1/2, 1/4 or 1/8
            # (``draft``), never smaller than asked for, and never holds all of its pixels.
            # The size has the photo's own shape, rounded up: given a square, Pillow would keep
            # the short side over ``max_side`` too, and decode a 12-megapixel photo whole.
            size = [-(-side * max_side // max(img.size)) for side in img.size]
            img.thumbnail((size[0], size[1]), reducing_gap=1.0)
        img.load()
        # a phone photo is stored sideways with a tag saying so; turn the pixels before the tag goes
        try:
            img = ImageOps.exif_transpose(img)
        except Exception as e:  # pylint: disable=broad-exception-caught
            # Pillow raises many types for a broken tag; the photo stays as it lies
            log.info("photo not turned: %s", type(e).__name__)
        rgb = _colour.rgb(img)  # before the profile goes, like the tag
        if max_side:
            rgb.thumbnail((max_side, max_side))
        out = io.BytesIO()
        rgb.save(out, "JPEG", quality=quality)
        return out.getvalue()
    # SyntaxError: what Pillow raises for a PNG that opens and then breaks part way through
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def checked_jpeg(raw: bytes, max_side: int) -> bytes:
    """Like as_jpeg, raising ValueError and preserving the reason for AVIF refusals."""
    if _is_avif(raw):
        jpeg = _from_avif(raw, max_side, 85)
        if jpeg is None:
            raise PhotoError()
        return jpeg
    jpeg = as_jpeg(raw, max_side)
    if jpeg is None:
        raise ValueError("not an image")
    return jpeg


def mime(raw: bytes) -> str | None:
    """The type of picture the bytes are (``image/png``), read from the bytes themselves; None
    when they are not a PNG, JPEG, GIF or WebP that Pillow can read to its end (the first
    picture's end, in an animation), or have more than ``MAX_PIXELS``. A name or a
    ``Content-Type`` is somebody's word for it."""
    try:
        img = _open(io.BytesIO(raw), DRAWN)
        img.load()
    # SyntaxError: as in ``as_jpeg``
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    # a phone's portrait photo is a JPEG with more pictures after it, which Pillow calls MPO
    return Image.MIME.get("JPEG" if img.format == "MPO" else img.format or "")


def cached_url(img_dir: Path, name: str | None, path: str = "/img") -> str | None:
    """Return the local address of an available picture, using the same path as mount.

    A database entry can outlive the file. Leave absent pictures out of pages and API
    replies and let the collector refill them. Looking up a picture never makes a request.
    """
    if not name or not _NAME.fullmatch(name):
        return None
    try:
        info = (img_dir / name).lstat()
    except OSError:
        return None
    if not S_ISREG(info.st_mode) or not info.st_size:
        return None
    return f"{path}/{name}"


@traces.span("image.store")
def store(raw: bytes, img_dir: Path, max_side: int = MAX_SIDE) -> str:
    """Save a JPEG copy named by the hash of the original bytes; returns the file name.
    A copy at another ``max_side`` has that size in its name, so one photo can be kept small
    for a list and large for its own page. Raises ValueError when ``as_jpeg`` does not take
    the bytes."""
    jpeg = checked_jpeg(raw, max_side)
    size = "" if max_side == MAX_SIDE else f"-{max_side}"
    name = f"{hashlib.sha256(raw).hexdigest()[:24]}{size}.jpg"
    path = img_dir / name
    if not cached_url(img_dir, name):
        img_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{id(jpeg)}.tmp")  # two writers never share one
        try:
            tmp.write_bytes(jpeg)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return name


def _profile(white: Image.Image, n: int) -> list[int]:
    """How white each of the ``n`` columns is, 0 to 255."""
    return list(white.resize((n, 1), Image.Resampling.BOX).tobytes())


def _edge(col: list[int]) -> int | None:
    """Where the picture starts after a white bar at the start of ``col``: the first column
    mostly not white, reached within a few pixels of the bar's end (JPEG blur), or None. A
    studio background fades into the figure over many pixels and gives None."""
    i = next((i for i, v in enumerate(col) if v < 253), len(col))
    if i < 0.03 * len(col):  # a real white run first, not a blur
        return None
    return next((j for j in range(i, min(i + 9, len(col))) if col[j] <= 51), None)


def _bars(col: list[int], n: int) -> tuple[int, int] | None:
    """The widths of two equal white bars at the start and end of ``n`` columns, or None."""
    a, b = _edge(col), _edge(col[::-1])
    if a is None or b is None or abs(a - b) > 0.02 * n or a + b >= n:
        return None
    return a, b


def unbar(name: str, img_dir: Path) -> str:
    """The stored photo's name, or that of a new copy without the solid white bars some shops
    pad a portrait or landscape picture with. Side bars are cut; top and bottom bars are cut
    too, unless the rest is wider than tall: the phone crops to 4:5, so they are painted black.
    The copy is stored at the size in the original's name. A product on a white background,
    a name ``store`` or ``keep_original`` did not make (its size and kind are not known) and
    any file that cannot be read or is over ``MAX_PIXELS`` keep their name."""
    kept = _STORED.fullmatch(name)
    if not kept:
        return name
    try:
        # an original keeps its tag for a sideways photo and its colour profile: the copy has neither
        img = _colour.rgb(ImageOps.exif_transpose(_open(img_dir / name, PHOTOS)))
        w, h = img.size
        r, g, b = img.split()
        white = ImageChops.darker(ImageChops.darker(r, g), b).point(
            lambda v: 255 if v >= 245 else 0
        )
        across = _profile(white, w)
        down = _profile(white.transpose(Image.Transpose.TRANSPOSE), h)
        side, tall = _bars(across, w), _bars(down, h)
        # a white edge on the other axis too is a white background, not padding
        if not (side or tall) or max(down[0], down[-1]) >= 250 and side:
            return name
        if max(across[0], across[-1]) >= 250 and tall:
            return name
        wide = tall is not None and w > h - sum(tall)  # the extra pixel below is not counted
        if side:  # one more pixel: the edge's own blend is no longer white but not picture
            img = img.crop((side[0] + 1, 0, w - side[1] - 1, h))
        elif tall and wide:
            img.paste((0, 0, 0), (0, 0, w, tall[0] + 1))
            img.paste((0, 0, 0), (0, h - tall[1] - 1, w, h))
        elif tall:
            img = img.crop((0, tall[0] + 1, w, h - tall[1] - 1))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        tag = kept[1]  # None the list copy, else its max_side
        if tag and tag != "full":
            return store(out.getvalue(), img_dir, int(tag))
        # an original has no size in its name: the copy keeps the longer side
        return store(out.getvalue(), img_dir, max(w, h) if tag else MAX_SIDE)
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("white bars of a photo: %s", type(e).__name__)
        return name


def download(url: str, img_dir: Path, referer: str = "") -> str:
    """The stored file's name, or '' when the photo cannot be fetched: the listing is kept
    either way."""
    if not url:
        return ""
    try:
        return store(fetch(url, referer), img_dir)
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("image from %s: %s", _host(url), type(e).__name__)
        return ""


def keep_original(url: str, img_dir: Path, referer: str = "", limit: int = 8_000_000) -> str:
    """A photo kept at the size the source sends it, for judging an item's condition: a JPEG
    byte for byte, with no re-encode, and any other image as a JPEG of the same size. The file
    is named ``<hash of the bytes>-full.jpg``; returns that name, or '' when the photo cannot
    be fetched, is longer than ``limit`` or is not one ``as_jpeg`` takes. No half file is left
    behind."""
    if not url:
        return ""
    # a hidden name, which mount never serves
    tmp = img_dir / f".{os.getpid()}.{threading.get_ident()}.original"
    try:
        net.save_public(url, tmp, referer=referer, limit=limit)  # any kind: as_jpeg judges it
        raw = tmp.read_bytes()
        name = f"{hashlib.sha256(raw).hexdigest()[:24]}-full.jpg"
        if cached_url(img_dir, name):
            return name
        jpeg = as_jpeg(raw)
        if jpeg is None:
            raise ValueError("not an image")
        if raw[:3] != b"\xff\xd8\xff":  # shops serve PNG or WebP too: kept as what it is named
            tmp.write_bytes(jpeg)
        tmp.replace(img_dir / name)
        return name
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("original from %s: %s", _host(url), type(e).__name__)
        return ""
    finally:
        tmp.unlink(missing_ok=True)


def response(  # pylint: disable=too-many-arguments
    request: Any,
    source: Path | bytes,
    *,
    immutable: bool = False,
    max_age: int = 0,
    media_type: str = "image/jpeg",
) -> Any:
    """A picture for a browser or the phone to keep: a file on the volume, or bytes from the
    database. The one way an app answers a request for a picture.

    ``immutable=True`` where the address changes when the content does (a name from ``store``,
    which is the hash of the bytes; a version in the address): kept for a year and never asked
    for again. Otherwise the picture carries an ETag and is checked: at once, or after
    ``max_age`` seconds, and a copy that is still right is answered with a 304 and no bytes.
    Always ``private``. A file that is not there is a 404. Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from fastapi import HTTPException
    from fastapi.responses import FileResponse, Response

    if isinstance(source, bytes):
        tag = hashlib.sha256(source).hexdigest()[:32]
    else:
        try:
            stat = source.stat()
        except OSError:
            raise HTTPException(404) from None
        if not S_ISREG(stat.st_mode):  # a folder of that name is not a picture
            raise HTTPException(404)
        tag = hashlib.sha256(f"{stat.st_mtime_ns}-{stat.st_size}".encode()).hexdigest()[:32]
    if immutable:
        keep = FOREVER
    else:
        keep = f"private, max-age={max_age}, must-revalidate" if max_age > 0 else CHECK
    headers = {"Cache-Control": keep, "ETag": f'"{tag}"'}
    asked = request.headers.get("if-none-match", "")
    if f'"{tag}"' in asked or asked.strip() == "*":
        return Response(status_code=304, headers=headers)
    if isinstance(source, bytes):
        return Response(source, media_type=media_type, headers=headers)
    return FileResponse(source, media_type=media_type, headers=headers)


def mount(app: Any, img_dir: Path | str, path: str = "/img", immutable: bool = True) -> None:
    """Add ``GET {path}/{name}``: the pictures in ``img_dir`` through ``response``. The
    default suits names from ``store``; pass ``immutable=False`` where a name is reused for
    new content (a picture named by its item). A name ending ``.png``, ``.webp``, ``.gif`` or
    ``.mp4`` is served as that, and part of a file can be asked for (a video player does).
    Paths, links and empty files return 404."""
    from fastapi import HTTPException, Request  # pylint: disable=import-outside-toplevel

    folder = Path(img_dir)

    def picture(name, request):  # type: ignore[no-untyped-def]
        if not cached_url(folder, name, path):
            raise HTTPException(404)
        kind = KINDS.get(Path(name).suffix, "image/jpeg")
        return response(request, folder / name, immutable=immutable, media_type=kind)

    picture.__annotations__ = {"name": str, "request": Request}
    app.add_api_route(f"{path}/{{name}}", picture, methods=["GET"])
