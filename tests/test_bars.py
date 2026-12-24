"""White bars some shops bake into a photo: cut or painted black, never on a plain studio shot."""

import random

from fieldkit import images
from PIL import Image, ImageDraw


def figure(w, h, seed=1):
    """A busy picture with no white in it, so its own edge is a hard one."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h))
    img.putdata([(rnd.randrange(30, 200),) * 3 for _ in range(w * h)])
    return img


def product(w, h, at):
    """A round figure on a white square: its edge is no straight line."""
    img = Image.new("RGB", (640, 640), "white")
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, w - 1, h - 1), fill=255)
    img.paste(figure(w, h), at, mask)
    return img


def oval(w, h, top=0, bottom=640):
    """An oval figure centred on a white square, only its rows from ``top`` to ``bottom``."""
    mask = Image.new("L", (640, 640), 0)
    box = ((640 - w) // 2, (640 - h) // 2, (640 + w) // 2, (640 + h) // 2)
    ImageDraw.Draw(mask).ellipse(box, fill=255)
    mask.paste(0, (0, 0, 640, top))
    mask.paste(0, (0, bottom, 640, 640))
    img = Image.new("RGB", (640, 640), "white")
    img.paste(figure(640, 640), (0, 0), mask)
    return img


def padded(inner, side=640):
    """The picture centred on a white square."""
    img = Image.new("RGB", (side, side), "white")
    img.paste(inner, ((side - inner.width) // 2, (side - inner.height) // 2))
    return img


def put(tmp_path, img, name="a" * 24 + ".jpg"):
    img.save(tmp_path / name, "JPEG", quality=85)
    return name


def size(tmp_path, name):
    with Image.open(tmp_path / name) as img:
        return img.size


def test_side_bars_are_cut(tmp_path):
    name = put(tmp_path, padded(figure(457, 640)))
    new = images.unbar(name, tmp_path)
    assert new != name and (tmp_path / name).is_file()  # the old file is never rewritten
    w, h = size(tmp_path, new)
    assert h == 640 and 450 <= w <= 459


def test_a_landscape_keeps_its_size_with_black_bars(tmp_path):
    new = images.unbar(put(tmp_path, padded(figure(640, 457))), tmp_path)
    assert size(tmp_path, new) == (640, 640)
    with Image.open(tmp_path / new) as img:
        assert max(img.getpixel((320, 10))) < 30 and max(img.getpixel((320, 630))) < 30
        assert 20 < img.getpixel((320, 320))[0] < 210


def test_top_and_bottom_bars_are_cut_when_what_is_left_is_still_tall(tmp_path):
    img = Image.new("RGB", (300, 640), "white")
    img.paste(figure(300, 500), (0, 70))
    w, h = size(tmp_path, images.unbar(put(tmp_path, img), tmp_path))
    assert w == 300 and 494 <= h <= 502


def test_a_product_on_a_white_background_is_left_alone(tmp_path):
    ball = put(tmp_path, product(300, 600, (170, 20)))
    assert images.unbar(ball, tmp_path) == ball
    near = put(tmp_path, product(630, 600, (5, 20)), "b" * 24 + ".jpg")  # all but touching
    assert images.unbar(near, tmp_path) == near


def test_a_photo_without_bars_or_unreadable_keeps_its_name(tmp_path):
    name = put(tmp_path, figure(640, 640))
    assert images.unbar(name, tmp_path) == name
    bad, missing = "c" * 24 + ".jpg", "f" * 24 + ".jpg"
    (tmp_path / bad).write_bytes(b"not an image")
    assert images.unbar(bad, tmp_path) == bad
    assert images.unbar(missing, tmp_path) == missing


def test_a_large_copy_stays_large_and_a_second_run_changes_nothing(tmp_path):
    # "-full" is keep_original's name: no size in it, so the copy keeps the longer side
    for tag in ("-1600", "-full"):
        name = put(tmp_path, padded(figure(900, 1600), 1600), "d" * 24 + tag + ".jpg")
        new = images.unbar(name, tmp_path)
        assert new != name and size(tmp_path, new)[1] == 1600 and new.endswith("-1600.jpg")
        assert images.unbar(new, tmp_path) == new
        assert images.unbar(name, tmp_path) == new  # the same input, the same name
    small = images.unbar(put(tmp_path, padded(figure(457, 640)), name="e" * 24 + ".jpg"), tmp_path)
    assert images.MAX_SIDE == 640 and small.count("-") == 0


def test_a_white_edge_on_every_side_or_a_wide_detail_is_not_padding(tmp_path):
    box = Image.new("RGB", (640, 640), "white")  # white all round a plain rectangle
    box.paste(figure(320, 576), (160, 32))
    name = put(tmp_path, box)
    assert images.unbar(name, tmp_path) == name
    arm = product(300, 600, (170, 20))  # a thin part reaching out sideways from the figure
    arm.paste(figure(170, 36), (0, 300))
    name = put(tmp_path, arm, "0" * 24 + ".jpg")
    assert images.unbar(name, tmp_path) == name


def test_a_near_square_portrait_is_cut_and_a_blur_is_not_a_bar(tmp_path):
    img = Image.new("RGB", (400, 640), "white")
    img.paste(figure(400, 401), (0, 120))
    w, h = size(tmp_path, images.unbar(put(tmp_path, img), tmp_path))
    assert w == 400 and h < 640  # cut, not painted black
    thin = put(tmp_path, padded(figure(620, 640)), "1" * 24 + ".jpg")  # 10 pixels a side
    assert images.unbar(thin, tmp_path) == thin


def test_unequal_bars_and_a_figure_that_fades_in_are_not_padding(tmp_path):
    off = Image.new("RGB", (640, 640), "white")
    off.paste(figure(457, 640), (40, 0))  # 40 pixels of white one side, 143 the other
    name = put(tmp_path, off)
    assert images.unbar(name, tmp_path) == name
    # an oval taller than the square: white at both sides, no white row, no straight edge
    name = put(tmp_path, oval(440, 800), "2" * 24 + ".jpg")
    assert images.unbar(name, tmp_path) == name
    # flat top and bottom, white all the way down both sides: a background, not bars
    name = put(tmp_path, oval(630, 1200, 120, 520), "3" * 24 + ".jpg")
    assert images.unbar(name, tmp_path) == name


def test_a_sideways_original_is_turned_before_its_bars_are_judged(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # stored on its side: shown turned a quarter clockwise
    name = "4" * 24 + "-full.jpg"
    lying = padded(figure(640, 457)).rotate(90)
    lying.save(tmp_path / name, "JPEG", quality=85, exif=exif)
    new = images.unbar(name, tmp_path)
    assert size(tmp_path, new) == (640, 640)  # as shown the bars are top and bottom: painted
    with Image.open(tmp_path / new) as img:
        assert max(img.getpixel((320, 10))) < 30 and max(img.getpixel((320, 630))) < 30
        assert 20 < img.getpixel((10, 320))[0] < 210 and 0x0112 not in img.getexif()


def test_a_name_store_did_not_make_keeps_its_name(tmp_path):
    name = put(tmp_path, padded(figure(457, 640)), "item-12.jpg")  # 12 is no size
    assert images.unbar(name, tmp_path) == name
    padded(figure(457, 640)).save(tmp_path / "anim.gif")
    assert images.unbar("anim.gif", tmp_path) == "anim.gif"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["anim.gif", "item-12.jpg"]
