import math
import re

import pytest
from fieldkit import design

TOKENS = (design.PATH / "tokens.css").read_text()
APP = (design.PATH / "app.css").read_text()


def oklch(text: str) -> tuple[float, float, float]:
    """An oklch() colour as linear sRGB."""
    lightness, chroma, hue = (float(n) for n in re.findall(r"[\d.]+", text)[:3])
    lightness /= 100
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l_, m_, s_ = (
        (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3,
        (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3,
        (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3,
    )
    return (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
    )


def hex_rgb(text: str) -> tuple[float, float, float]:
    channels = (int(text[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return r, g, b


def contrast(one: tuple[float, float, float], two: tuple[float, float, float]) -> float:
    lums = sorted(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in (one, two))
    return (lums[1] + 0.05) / (lums[0] + 0.05)


def token(name: str, dark: bool) -> tuple[float, float, float]:
    pair = re.search(rf"--{name}: light-dark\(\s*(oklch\([^)]*\)),\s*(oklch\([^)]*\))\s*\)", TOKENS)
    assert pair, name
    return oklch(pair.group(2 if dark else 1))


def test_generated_files_are_current():
    for path, text in design.generated().items():
        assert path.read_text() == text, f"{path.name} is stale: run python -m fieldkit.design"


def test_every_token_used_is_defined():
    defined = set(re.findall(r"(--[\w-]+)\s*:", TOKENS + APP))
    assert set(re.findall(r"var\((--[\w-]+)", TOKENS + APP)) <= defined


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize(
    "name", ["color-ink", "color-muted", "color-ok", "color-warn", "color-bad"]
)
def test_text_and_status_colours_read_on_both_grounds(name, dark):
    for ground in ("color-paper", "color-surface"):
        assert contrast(token(name, dark), token(ground, dark)) >= 4.5, (name, ground, dark)


@pytest.mark.parametrize("key", design.IDENTITIES)
def test_each_identity_reads_in_both_appearances(key):
    identity = design.IDENTITIES[key]
    for dark in (False, True):
        accent = hex_rgb(identity["dark" if dark else "light"])
        assert contrast(accent, token("accent-ink", dark)) >= 4.5, "button label on accent"
        assert contrast(accent, token("color-surface", dark)) >= 4.5, "accent as link text"
    assert contrast(hex_rgb(identity["dark"]), hex_rgb(design.GLYPH_INK)) >= 4.5, "glyph on tile"


def test_icon_is_a_tile_with_a_black_glyph():
    svg = design.icon_svg("toys")
    assert design.IDENTITIES["toys"]["dark"] in svg and design.GLYPH_INK in svg and "<path" in svg
