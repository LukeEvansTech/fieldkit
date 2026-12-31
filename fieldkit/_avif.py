"""One AVIF photo as a JPEG, in a process of its own: ``images`` runs this file, nothing imports it.

The photo comes on stdin and the JPEG goes to stdout. The arguments are the most pixels, the
longest side (0 for the photo's own), the JPEG quality, the most memory in bytes and the most
seconds of processor time. Any failure is a bad exit. Python and Pillow only: it is started with
``-I``, so it cannot count on finding the rest of this package. ``_colour.py``, beside this file, is
run from its path.
"""

from __future__ import annotations

import io
import resource
import runpy
import sys
from pathlib import Path


def confine(memory: int, seconds: int) -> None:
    """Limits the system holds this process to, never above one it already has. Ends the process
    where the memory limit would not hold: macOS takes the call and does not enforce it."""
    if sys.platform != "linux":
        raise SystemExit("AVIF is converted on Linux only")
    for what, most in (
        (resource.RLIMIT_AS, memory),
        (resource.RLIMIT_CPU, seconds),  # for when the app is gone and cannot stop this
        (resource.RLIMIT_FSIZE, 0),  # no file is written; a pipe is not one
    ):
        lower = [n for n in resource.getrlimit(what) if n != resource.RLIM_INFINITY]
        most = min([most, *lower])
        resource.setrlimit(what, (most, most))


def convert(raw: bytes, max_pixels: int, max_side: int, quality: int) -> bytes:
    """What ``images.as_jpeg`` makes of a photo in any other format."""
    # Not at the top: Pillow and its decoders load inside the limits.
    from PIL import AvifImagePlugin, Image, ImageOps

    AvifImagePlugin.DEFAULT_MAX_THREADS = 1  # each thread takes memory of its own
    img: Image.Image = Image.open(io.BytesIO(raw), formats=("AVIF",))
    if img.width * img.height > max_pixels:
        raise ValueError("too many pixels")
    img.load()
    try:
        ImageOps.exif_transpose(img, in_place=True)  # no second copy of one that lies right
    except MemoryError:  # not a broken tag: the photo would be kept sideways
        raise
    except Exception as exc:  # keep the original orientation on a broken tag
        print(type(exc).__name__, file=sys.stderr)
    # By its path: this process was started with ``-I`` and cannot import the package.
    rgb = runpy.run_path(str(Path(__file__).with_name("_colour.py")))["rgb"](img)
    if max_side:
        rgb.thumbnail((max_side, max_side))
    out = io.BytesIO()
    rgb.save(out, "JPEG", quality=quality)
    return out.getvalue()


def main() -> None:
    pixels, side, quality, memory, seconds = map(int, sys.argv[1:])
    confine(memory, seconds)  # before a byte of the photo is read
    sys.stdout.buffer.write(convert(sys.stdin.buffer.read(), pixels, side, quality))


if __name__ == "__main__":
    main()
