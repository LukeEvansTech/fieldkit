"""The shared design language: style sheets, fonts, icons and each app's identity.

`DESIGN.md` at the repository root is the specification. `identities.json` is the one table of
names, accents and glyphs; `build()` writes `identities.css` and `icons/` from it.
"""

from __future__ import annotations

import io
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

PATH = Path(__file__).parent
IDENTITIES: dict[str, dict[str, str]] = json.loads((PATH / "identities.json").read_text())
GLYPH_INK = "#0c0c0c"
# The verdict on an item, value: (word, tone). fieldkit.verdict is how an app reads it.
VERDICT = {"good": ("Good", "ok"), "maybe": ("Maybe", "warn"), "bad": ("Bad", "bad")}
MAIL_TOKENS = ("paper", "surface", "well", "ink", "muted", "rule", "ok", "warn", "bad")


def _kept(directory: Path, design: bool = False):  # type: ignore[no-untyped-def]
    """A folder of static files, each with how long a browser may keep it."""
    # pylint: disable=import-outside-toplevel
    from urllib.parse import parse_qs, quote

    from fastapi import Request
    from fastapi.staticfiles import StaticFiles

    from .. import images

    class Kept(StaticFiles):
        """The files, each with how long a browser may keep it."""

        async def get_response(self, path: str, scope):  # type: ignore[no-untyped-def]
            v = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("v", [""])
            # Only a release's number names one build: "main", "pr-12" and 0.0.0-dev name many.
            released = bool(re.match(r"v?[0-9]", v[0])) and "dev" not in v[0]
            if design and released and path == "app.css" and scope["method"] in ("GET", "HEAD"):
                # Its imports take the same version, or each page would ask for them again.
                css = re.sub(
                    r'@import url\("([a-z]+\.css)"\)',
                    lambda m: f'@import url("{m[1]}?v={quote(v[0])}")',
                    (PATH / "app.css").read_text(),
                )
                return images.response(
                    Request(scope), css.encode(), immutable=True, media_type="text/css"
                )
            packed = design and path.startswith("vendor/")
            response = await super().get_response(path + ".gz" * packed, scope)
            if packed and response.status_code == 200:
                response.headers["Content-Encoding"] = "gzip"  # as every browser takes it
            if response.status_code in (200, 304):
                if released:
                    keep = images.FOREVER
                elif design and path.startswith(("fonts/", "icons/", "glyphs/")):
                    keep = "private, max-age=86400"
                else:
                    keep = images.CHECK
                response.headers["Cache-Control"] = keep
            return response

    return Kept(directory=directory)


def mount(app, path: str = "/design") -> None:
    """Serve the style sheets, fonts and icons to an app's pages, for a browser to keep.

    An address with a version (``app.css?v=1.4``, as the shared base page writes it) changes
    when the app is released, so its file is kept for a year and never asked for again (a
    version that is not a release's number, ``0.0.0-dev`` or ``main``, names many builds and
    is checked each time); the
    sheets ``app.css`` imports are given the same version. A font or an icon is kept for a
    day. Anything else is checked with the server each time and comes back as a 304 when it
    has not changed. All of it is ``private``: the app is behind a sign-in, so no shared
    cache may keep it."""
    app.mount(path, _kept(PATH, design=True), name="design")


def static(app, directory: Path, path: str = "/static", name: str = "static") -> None:
    """Serve an app's own static folder by the same rule: an address with the app's version
    (``/static/app.css?v={{ version }}``) is kept for a year, anything else is checked each
    time, and nothing is public. In place of ``app.mount(path, StaticFiles(...))``."""
    app.mount(path, _kept(Path(directory)), name=name)


def oklch_rgb(text: str) -> tuple[float, float, float]:
    """An `oklch(L% C H)` colour as linear sRGB."""
    lightness, chroma, hue = (float(n) for n in re.findall(r"[\d.]+", text)[:3])
    lightness /= 100
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
    )


def token(name: str, dark: bool) -> str:
    """A colour token from tokens.css, as written there for one appearance."""
    css = (PATH / "tokens.css").read_text()
    pair = re.search(rf"--{name}: light-dark\(\s*(oklch\([^)]*\)),\s*(oklch\([^)]*\))\s*\)", css)
    if not pair:
        raise KeyError(name)
    return pair.group(2 if dark else 1)


def token_hex(name: str, dark: bool) -> str:
    """A colour token as `#rrggbb`, for the surfaces that cannot read tokens.css: email."""
    return oklch_hex(token(name, dark))


def oklch_hex(text: str) -> str:
    """An `oklch(L% C H)` colour as `#rrggbb`, clipped to sRGB."""
    channels = (min(1.0, max(0.0, c)) for c in oklch_rgb(text))
    srgb = (c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in channels)
    return "#" + "".join(f"{round(c * 255):02x}" for c in srgb)


def mail(key: str) -> dict:
    """What `fieldkit_mail.html` needs to draw an email as one app: its name and both palettes."""
    ink = {"light": token_hex("color-ink", False), "dark": token_hex("color-ink", True)}
    identity = IDENTITIES.get(key) or {"name": key.capitalize(), **ink}

    def palette(dark: bool) -> dict[str, str]:
        colours = {n: token_hex(f"color-{n}", dark) for n in MAIL_TOKENS}
        colours["accent"] = identity["dark" if dark else "light"]
        colours["accent_ink"] = token_hex("accent-ink", dark)
        return colours

    return {"name": identity["name"], "light": palette(False), "dark": palette(True)}


def icon_jpeg(key: str, side: int = 96) -> bytes:
    """The app's icon as a square JPEG, for an inline email part (`mail.Photos.add`)."""
    from PIL import Image  # pylint: disable=import-outside-toplevel

    out = io.BytesIO()
    with Image.open(PATH / "icons" / f"{key}.png") as im:
        im.convert("RGB").resize((side, side)).save(out, "JPEG", quality=90)
    return out.getvalue()


def identities_css() -> str:
    rules = [
        f'[data-app="{key}"] {{\n  --accent: light-dark({i["light"]}, {i["dark"]});\n  --tile: {i["dark"]};\n}}\n'
        for key, i in IDENTITIES.items()
    ]
    return "/* Written by fieldkit.design.build() from identities.json. */\n" + "\n".join(rules)


def icon_svg(key: str, glyph: float = 1.5, radius: int = 14) -> str:
    """The app's icon: a rounded square in its bright accent carrying one black glyph.
    `glyph` scales the 24-unit glyph inside the 64-unit tile; a favicon wants it larger."""
    identity = IDENTITIES[key]
    source = (PATH / "glyphs" / f"{identity['glyph']}.svg").read_text()
    inner = re.search(r"<svg[^>]*>(.*)</svg>", source, re.S).group(1).strip()  # type: ignore[union-attr]
    offset = 32 - 12 * glyph
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" '
        f'aria-label="{identity["name"]}">\n'
        f'  <rect width="64" height="64" rx="{radius}" fill="{identity["dark"]}" />\n'
        f'  <g transform="translate({offset:g} {offset:g}) scale({glyph:g})" fill="none" '
        f'stroke="{GLYPH_INK}" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round">\n'
        f"    {inner}\n  </g>\n</svg>\n"
    )


def manifest(key: str) -> str:
    """The web app manifest the base page links, so a page added to a home
    screen opens as the app, with its name and icon."""
    paper = token_hex("color-paper", True)
    name = IDENTITIES[key]["name"]
    icons = [
        {"src": f"/design/icons/{key}.png", "sizes": "192x192", "type": "image/png"},
        {"src": f"/design/icons/{key}.svg", "sizes": "any", "type": "image/svg+xml"},
    ]
    data = {
        "name": name,
        "short_name": name,
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": paper,
        "theme_color": paper,
        "icons": icons,
    }
    return json.dumps(data, indent=2) + "\n"


def generated() -> dict[Path, str]:
    files = {PATH / "identities.css": identities_css()}
    for key in IDENTITIES:
        files[PATH / "icons" / f"{key}.svg"] = icon_svg(key)
        files[PATH / "icons" / f"{key}-favicon.svg"] = icon_svg(key, glyph=2.0)
        files[PATH / "icons" / f"{key}.webmanifest"] = manifest(key)
    return files


def build() -> None:
    """Write the generated files. The PNGs (for email and touch icons) need `rsvg-convert`."""
    (PATH / "icons").mkdir(exist_ok=True)
    for path, text in generated().items():
        path.write_text(text)
    if not shutil.which("rsvg-convert"):
        print("rsvg-convert not found: the PNG icons were not rebuilt")
        return
    for key in IDENTITIES:
        subprocess.run(
            ["rsvg-convert", "-w", "192", "-h", "192", "-o", str(PATH / "icons" / f"{key}.png")],
            input=icon_svg(key, radius=0).encode(),
            check=True,
        )


def _swift_name(token_name: str) -> str:
    head, *rest = token_name.removeprefix("color-").split("-")
    return head + "".join(part.capitalize() for part in rest)


def swift() -> str:
    """The theme as one Swift source file, for the iOS apps: every colour token, the spacing,
    radius and hit sizes, and every identity. Fonts and page-layout tokens stay on the web."""
    css = (PATH / "tokens.css").read_text()
    lines = []
    for name in re.findall(r"--([\w-]+):\s*light-dark\(", css):
        try:
            light, dark = (token_hex(name, d).replace("#", "0x") for d in (False, True))
        except KeyError:
            raise ValueError(f"tokens.css: --{name} is not a pair of oklch colours") from None
        lines.append(
            f"    public static let {_swift_name(name)} = Color(light: {light}, dark: {dark})"
        )
    lines.append("")
    for name, px in re.findall(r"--((?:space|radius)-\w+|hit|control): (\d+)px;", css):
        lines.append(f"    public static let {_swift_name(name)}: CGFloat = {px}")
    identities = [
        f'    public static let {key} = Identity(key: "{key}", name: "{i["name"]}", '
        f"accent: Color(light: {i['light'].replace('#', '0x')}, dark: {i['dark'].replace('#', '0x')}), "
        f'glyph: "{i["glyph"]}")'
        for key, i in IDENTITIES.items()
    ]
    every = ", ".join(f".{key}" for key in IDENTITIES)
    return (
        (PATH / "theme.swift.txt").read_text()
        + "\npublic enum Theme {\n"
        + "\n".join(lines)
        + "\n}\n\nextension Identity {\n"
        + "\n".join(identities)
        + f"\n\n    public static let all: [Identity] = [{every}]\n}}\n"
    )
