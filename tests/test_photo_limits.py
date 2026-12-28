"""Which photos are accepted: the formats in ``images.PHOTOS``, up to ``images.MAX_PIXELS``."""

import io

import pytest
from fieldkit import images, mail
from PIL import Image


def picture(kind, size=(8, 6)):
    out = io.BytesIO()
    Image.new("RGB", size, "teal").save(out, kind)
    return out.getvalue()


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP", "GIF"])
def test_a_photo_in_a_format_shops_serve_is_kept_as_a_jpeg(kind, tmp_path):
    raw = picture(kind)
    assert kind in images.PHOTOS
    with Image.open(io.BytesIO(images.as_jpeg(raw) or b"")) as img:
        assert (img.format, img.size) == ("JPEG", (8, 6))
    assert (tmp_path / images.store(raw, tmp_path)).is_file()


@pytest.mark.parametrize("kind", ["BMP", "TIFF", "PPM", "ICO"])
def test_a_picture_in_another_format_is_not_a_photo(kind, tmp_path):
    raw = picture(kind, (16, 16))
    with Image.open(io.BytesIO(raw)) as img:
        assert img.format == kind  # Pillow itself reads it
    assert images.as_jpeg(raw) is None and mail.thumb(raw) is None
    with pytest.raises(ValueError):
        images.store(raw, tmp_path)


def test_an_avif_picture_is_not_a_photo_and_is_not_decoded(tmp_path, monkeypatch):
    Image.init()
    if "AVIF" not in Image.SAVE:
        pytest.skip("This Pillow has no AVIF encoder")
    raw = picture("AVIF", (16, 16))

    def decoded(_img):
        raise AssertionError("decoded")

    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", decoded)
    assert images.as_jpeg(raw) is None and images.mime(raw) is None and mail.thumb(raw) is None
    monkeypatch.setattr(images, "fetch", lambda _url, _referer="": raw)
    assert images.download("https://shop.example/a.avif", tmp_path) == ""
    assert not list(tmp_path.iterdir())


def test_a_photo_is_accepted_up_to_the_pixel_limit(monkeypatch):
    monkeypatch.setattr(images, "MAX_PIXELS", 48)
    for kind in images.DRAWN:
        exact, over = picture(kind, (8, 6)), picture(kind, (7, 7))
        assert images.as_jpeg(exact) and images.mime(exact)
        assert images.as_jpeg(over) is None and images.mime(over) is None


def test_a_small_file_that_declares_a_size_over_the_limit_is_refused(tmp_path, monkeypatch, caplog):
    out = io.BytesIO()
    Image.new("1", (8000, 5001)).save(out, "PNG")  # one bit a pixel, all of them the same
    raw = out.getvalue()
    assert len(raw) < 100_000 and 8000 * 5001 > images.MAX_PIXELS

    def decoded(_img):
        raise AssertionError("decoded")

    monkeypatch.setattr(Image.Image, "convert", decoded)
    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", decoded)
    assert images.as_jpeg(raw) is None and images.mime(raw) is None and mail.thumb(raw) is None
    assert "8000 x 5001" in caplog.text
    monkeypatch.setattr(images, "fetch", lambda _url, _referer="": raw)
    assert images.download("https://shop.example/a.png?sig=1", tmp_path) == ""
    assert "image from shop.example: ValueError" in caplog.text
    assert not list(tmp_path.iterdir())


def test_a_stored_photo_over_the_limit_keeps_its_bars_and_its_name(tmp_path, monkeypatch):
    img = Image.new("RGB", (640, 640), "white")
    img.paste((0, 0, 0), (92, 0, 548, 640))
    name = "a" * 24 + ".jpg"
    img.save(tmp_path / name, "JPEG")
    assert images.unbar(name, tmp_path) != name
    monkeypatch.setattr(images, "MAX_PIXELS", 640 * 640 - 1)
    assert images.unbar(name, tmp_path) == name


def test_a_format_the_installed_pillow_cannot_read_is_left_out(monkeypatch):
    Image.init()
    raw = picture("WEBP")
    monkeypatch.delitem(Image.OPEN, "WEBP")
    assert images.as_jpeg(picture("PNG"))
    assert images.as_jpeg(raw) is None
