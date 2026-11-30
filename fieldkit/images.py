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
import urllib.parse
from pathlib import Path

from PIL import Image, ImageOps

from . import net

log = logging.getLogger(__name__)
MAX_SIDE = 640


def _host(url: str) -> str:
    """For a log line: the host only, because a photo URL can be signed."""
    try:
        return urllib.parse.urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def fetch(url: str, referer: str = "", limit: int = 8_000_000) -> bytes:
    """The bytes of a photo link from a feed. Raises ValueError for a link that is not http(s)
    or does not lead to a public address."""
    return net.get_public(url, referer, limit)


def as_jpeg(raw: bytes, max_side: int = 0, quality: int = 85) -> bytes | None:
    """The image as JPEG bytes, shrunk to ``max_side`` when given; None when it is not an image."""
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
        # a phone photo is stored sideways with a tag saying so; turn the pixels before the tag goes
        rgb = ImageOps.exif_transpose(img).convert("RGB")
        if max_side:
            rgb.thumbnail((max_side, max_side))
        out = io.BytesIO()
        rgb.save(out, "JPEG", quality=quality)
        return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def store(raw: bytes, img_dir: Path, max_side: int = MAX_SIDE) -> str:
    """Save a JPEG copy named by the hash of the original bytes; returns the file name.
    A copy at another ``max_side`` has that size in its name, so one photo can be kept small
    for a list and large for its own page. Raises ValueError when the bytes are not an image."""
    jpeg = as_jpeg(raw, max_side)
    if jpeg is None:
        raise ValueError("not an image")
    size = "" if max_side == MAX_SIDE else f"-{max_side}"
    name = f"{hashlib.sha256(raw).hexdigest()[:24]}{size}.jpg"
    path = img_dir / name
    if not path.exists():
        img_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{id(jpeg)}.tmp")  # two writers never share one
        tmp.write_bytes(jpeg)
        tmp.replace(path)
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
