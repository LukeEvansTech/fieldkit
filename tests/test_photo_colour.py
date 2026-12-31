"""A photo's colour profile is applied before it is dropped: the kept JPEG is sRGB. Every picture
and every profile here is made in memory."""

import io
import itertools
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from fieldkit import images
from PIL import Image, ImageCms

P3 = ((0.5151, 0.2412, -0.0011), (0.2920, 0.6922, 0.0419), (0.1571, 0.0666, 0.7841))
D50 = (0.9642, 1.0, 0.8249)
SEEN = (220, 60, 40)  # as Display P3 has it
SRGB = (239, 35, 17)  # the same colour in sRGB
WORKER = Path(images.__file__).with_name("_avif.py")


def profile(space, tags, kind=b"mntr", pcs=b"XYZ "):
    """An ICC v2 profile with these tags."""
    table, body, at = b"", b"", 132 + 12 * len(tags)
    for name, data in tags.items():
        table += struct.pack(">4sII", name, at + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    head = struct.pack(">I4sI4s4s4s", at + len(body), b"", 0x02400000, kind, space, pcs)
    head += struct.pack(">6H4s", 2026, 1, 1, 0, 0, 0, b"acsp") + b"\0" * 28 + xyz(*D50)[8:]
    return head.ljust(128, b"\0") + struct.pack(">I", len(tags)) + table + body


def xyz(*values):
    return b"XYZ \0\0\0\0" + struct.pack(">3i", *(round(v * 65536) for v in values))


def curve(value):
    """The tone curve of sRGB and Display P3 for None, else a plain gamma."""
    if value:
        return b"curv\0\0\0\0" + struct.pack(">IH", 1, round(value * 256))
    points = [i / 1023 for i in range(1024)]
    light = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in points]
    return b"curv\0\0\0\0" + struct.pack(">I1024H", 1024, *(round(v * 65535) for v in light))


def display_p3():
    r, g, b = (xyz(*column) for column in P3)
    tone = curve(None)
    tags = {b"wtpt": xyz(*D50), b"rXYZ": r, b"gXYZ": g, b"bXYZ": b}
    return profile(b"RGB ", tags | {b"rTRC": tone, b"gTRC": tone, b"bTRC": tone})


def grey(gamma):
    return profile(b"GRAY", {b"wtpt": xyz(*D50), b"kTRC": curve(gamma)})


def press():
    """A CMYK profile of two points an ink, whose cyan is a mid grey: no plain CMYK reading of
    the same pixels gives that."""
    straight = bytes(range(256))
    cube = b""
    for c, m, y, k in itertools.product((0, 1), repeat=4):
        light = 0 if m or y or k else 128 if c else 255
        cube += bytes((light, 128, 128))
    lut = b"mft1\0\0\0\0" + bytes((4, 3, 2, 0))
    lut += struct.pack(">9i", *(65536 * (i % 4 == 0) for i in range(9)))
    lut += straight * 4 + cube + straight * 3
    return profile(b"CMYK", {b"wtpt": xyz(*D50), b"A2B0": lut}, b"prtr", b"Lab ")


def photo(kind="JPEG", mode="RGB", colour=SEEN, size=(80, 60), **options):
    out = io.BytesIO()
    if kind == "JPEG":
        options = {"quality": 95, "subsampling": 0} | options
    elif kind == "WEBP":
        options = {"lossless": True} | options
    Image.new(mode, size, colour).save(out, kind, **options)
    return out.getvalue()


def middle(jpeg):
    """The colour in the middle of a JPEG that is plain RGB with no profile of its own."""
    with Image.open(io.BytesIO(jpeg or b"")) as img:
        assert (img.format, img.mode) == ("JPEG", "RGB") and "icc_profile" not in img.info
        return img.getpixel((img.width // 2, img.height // 2))


def near(got, want, off=4):
    return all(abs(a - b) <= off for a, b in zip(got, want, strict=True))


@pytest.mark.parametrize("max_side", [0, 40])
@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_a_display_p3_photo_is_kept_in_srgb(kind, max_side):
    got = middle(images.as_jpeg(photo(kind, icc_profile=display_p3()), max_side))
    assert near(got, SRGB), got


def test_a_photo_with_transparency_or_a_palette_is_converted_too():
    icc = display_p3()
    assert near(middle(images.as_jpeg(photo("PNG", "RGBA", (*SEEN, 255), icc_profile=icc))), SRGB)
    out = io.BytesIO()
    Image.new("RGB", (80, 60), SEEN).quantize(4).save(out, "PNG", icc_profile=icc)
    assert near(middle(images.as_jpeg(out.getvalue())), SRGB)


def test_a_grey_photo_is_converted():
    raw = photo("JPEG", "L", 128, icc_profile=grey(1.0))
    assert near(middle(images.as_jpeg(raw)), (188, 188, 188))  # half the light


def test_a_cmyk_photo_is_converted_from_its_own_inks():
    raw = photo("JPEG", "CMYK", (255, 0, 0, 0), icc_profile=press())
    assert near(middle(images.as_jpeg(raw)), (119, 119, 119))  # L* 50


def test_a_turned_photo_is_converted_upright_and_at_the_size_asked_for():
    img = Image.new("RGB", (80, 60), SEEN)
    img.paste("black", (0, 0, 80, 30))  # stored on top, so on the right once it is turned
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    img.save(out, "JPEG", quality=95, subsampling=0, exif=exif, icc_profile=display_p3())
    with Image.open(io.BytesIO(images.as_jpeg(out.getvalue(), 40) or b"")) as got:
        assert got.size == (30, 40) and not got.getexif()
        assert near(got.getpixel((5, 20)), SRGB) and near(got.getpixel((25, 20)), (0, 0, 0))


@pytest.mark.parametrize(
    "bad",
    [
        b"not a profile",
        display_p3()[:200],
        profile(b"RGB ", {b"wtpt": xyz(*D50)}),  # no colours in it
        profile(b"Lab ", {b"wtpt": xyz(*D50)}),
        grey(1.0),  # another kind of picture's
        press(),
    ],
    ids=["noise", "cut short", "empty", "lab", "grey", "cmyk"],
)
def test_a_profile_that_cannot_be_used_leaves_the_photo_as_it_was(bad):
    assert images.as_jpeg(photo(icc_profile=bad)) == images.as_jpeg(photo())


def test_a_photo_without_a_profile_never_reaches_the_converter(monkeypatch):
    want = images.as_jpeg(photo())
    monkeypatch.setattr(ImageCms, "ImageCmsProfile", lambda *_: pytest.fail("converted"))
    assert images.as_jpeg(photo()) == want


def test_a_pillow_without_the_converter_keeps_the_photo(monkeypatch):
    raw, want = photo(icc_profile=display_p3()), images.as_jpeg(photo())
    monkeypatch.setitem(sys.modules, "PIL.ImageCms", None)  # its import fails
    monkeypatch.delattr("PIL.ImageCms")
    assert images.as_jpeg(raw) == want


def test_cutting_white_bars_off_an_original_keeps_its_colours(tmp_path):
    img = Image.new("RGB", (200, 200), "white")
    img.paste(SEEN, (50, 0, 150, 200))
    name = f"{'a' * 24}-full.jpg"  # as keep_original leaves it, profile and all
    img.save(tmp_path / name, quality=95, subsampling=0, icc_profile=display_p3())
    cut = images.unbar(name, tmp_path)
    assert cut != name
    assert near(middle((tmp_path / cut).read_bytes()), SRGB)


@pytest.mark.parametrize("icc, want", [(display_p3(), SRGB), (b"not a profile", SEEN)])
def test_the_avif_worker_converts_too(icc, want):
    """Its conversion alone, without the limits only Linux has."""
    Image.init()
    if "AVIF" not in Image.SAVE:
        pytest.skip("This Pillow has no AVIF encoder")
    raw = photo("AVIF", quality=95, subsampling="4:4:4", icc_profile=icc)
    code = (
        "import runpy, sys; run = runpy.run_path(sys.argv[1])['convert'];"
        "sys.stdout.buffer.write(run(sys.stdin.buffer.read(), 10**6, 40, 95))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(WORKER)], input=raw, capture_output=True, check=True
    )
    assert near(middle(done.stdout), want)


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux enforces the limits")
def test_an_avif_is_converted_within_the_workers_limits():
    Image.init()
    if "AVIF" not in Image.SAVE:
        pytest.skip("This Pillow has no AVIF encoder")
    raw = photo("AVIF", size=(4000, 3000), speed=10, max_threads=1, icc_profile=display_p3())
    assert near(middle(images.as_jpeg(raw, 1600)), SRGB, 6)
