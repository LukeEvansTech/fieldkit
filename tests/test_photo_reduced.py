"""A large JPEG that is wanted small is read small: ``images.as_jpeg`` with ``max_side``."""

import io

import pytest
from fieldkit import images
from PIL import Image, ImageFile

CORNERS = {"red": (0, 0), "lime": (1, 0), "blue": (0, 1), "white": (1, 1)}  # as it is seen


@pytest.fixture(name="decoded")
def _decoded(monkeypatch):
    """The size of every picture as its pixels were read."""
    sizes = []
    load = ImageFile.ImageFile.load

    def spy(img):
        if img.tile:  # emptied once the pixels are there
            sizes.append(img.size)
        return load(img)

    monkeypatch.setattr(ImageFile.ImageFile, "load", spy)
    return sizes


def photo(size, kind="JPEG", mode="RGB", turned=1, **options):
    """A photo with a colour in each corner, stored the way a camera held that way stores it."""
    img = Image.new("RGB", size)
    w, h = size[0] // 2, size[1] // 2
    for colour, (x, y) in CORNERS.items():
        img.paste(colour, (x * w, y * h, size[0] if x else w, size[1] if y else h))
    undo = {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_90,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_270,
    }
    if turned in undo:
        img = img.transpose(undo[turned])
    exif = Image.Exif()
    exif[0x0112] = turned
    out = io.BytesIO()
    img.convert(mode).save(out, kind, exif=exif, **options)
    return out.getvalue()


def kept(raw, max_side=0):
    jpeg = images.as_jpeg(raw, max_side)
    assert jpeg
    img = Image.open(io.BytesIO(jpeg))
    assert (img.format, img.mode) == ("JPEG", "RGB")
    return img


def assert_upright(img):
    for colour, (x, y) in CORNERS.items():
        got = img.getpixel((img.width * (1 + 2 * x) // 4, img.height * (1 + 2 * y) // 4))
        want = Image.new("RGB", (1, 1), colour).getpixel((0, 0))
        assert all(abs(a - b) < 12 for a, b in zip(got, want)), (colour, got)


@pytest.mark.parametrize(
    "size, max_side, read, out",
    [
        ((2000, 1500), 800, (1000, 750), (800, 600)),
        ((2000, 1500), 500, (500, 375), (500, 375)),  # a quarter is exactly enough
        ((2000, 1500), 501, (1000, 750), (501, 376)),  # and now it is too small
        ((2000, 1500), 1001, (2000, 1500), (1001, 751)),  # so is a half
        ((2001, 1501), 100, (251, 188), (100, 75)),  # an eighth is the least there is
        ((2000, 200), 900, (1000, 100), (900, 90)),  # the long side counts, not the short one
        ((2000, 1500), 3000, (2000, 1500), (2000, 1500)),  # never made larger
        ((2000, 1500), 0, (2000, 1500), (2000, 1500)),  # no size asked for: whole, as before
    ],
)
def test_a_jpeg_is_read_at_the_least_size_that_is_enough(size, max_side, read, out, decoded):
    raw = photo(size)
    decoded.clear()
    img = kept(raw, max_side)
    assert decoded == [read] and img.size == out
    assert_upright(img)


@pytest.mark.parametrize("turned", range(1, 9))
def test_a_reduced_photo_is_still_turned_upright(turned, decoded):
    raw = photo((1200, 1600), turned=turned)
    decoded.clear()
    img = kept(raw, 400)
    assert img.size == (300, 400)
    assert decoded == [(300, 400) if turned < 5 else (400, 300)]
    assert_upright(img)


@pytest.mark.parametrize("mode", ["L", "CMYK"])
def test_a_reduced_photo_that_is_not_rgb_keeps_its_colours(mode, decoded):
    raw = photo((1600, 1200), mode=mode)
    decoded.clear()
    img, whole = kept(raw, 400), kept(raw)
    assert decoded == [(400, 300), (1600, 1200)] and img.size == (400, 300)
    for x, y in CORNERS.values():
        small = img.getpixel((100 + 200 * x, 75 + 150 * y))
        large = whole.getpixel((400 + 800 * x, 300 + 600 * y))
        assert all(abs(a - b) < 12 for a, b in zip(small, large))


def test_a_phone_photo_with_more_pictures_after_it_is_read_reduced(decoded):
    raw = photo((1600, 1200), "MPO", save_all=True, append_images=[Image.new("RGB", (80, 60))])
    with Image.open(io.BytesIO(raw)) as img:
        assert img.format == "MPO"
    decoded.clear()
    img = kept(raw, 400)
    assert decoded == [(400, 300)] and img.size == (400, 300)
    assert_upright(img)


@pytest.mark.parametrize("kind", ["PNG", "WEBP"])
def test_a_photo_of_another_kind_is_read_whole_as_before(kind, decoded):
    raw = photo((1600, 1200), kind)
    decoded.clear()
    img = kept(raw, 400)
    assert decoded == [(1600, 1200)] and img.size == (400, 300)
    assert_upright(img)


def test_the_pixel_limit_counts_the_photo_not_what_is_read_of_it(monkeypatch, decoded):
    exact, over = photo((1600, 1200)), photo((1601, 1200))
    monkeypatch.setattr(images, "MAX_PIXELS", 1600 * 1200)
    decoded.clear()
    assert images.as_jpeg(over, 400) is None and not decoded
    assert kept(exact, 400).size == (400, 300)


def test_a_jpeg_cut_off_part_way_is_still_not_an_image():
    raw = photo((1600, 1200))
    assert images.as_jpeg(raw[: len(raw) // 2], 400) is None
