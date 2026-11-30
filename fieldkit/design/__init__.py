"""The shared design language: stylesheets, fonts, icons and each app's identity.

`DESIGN.md` at the repository root is the specification. `identities.json` is the one table of
names, accents and glyphs; `build()` writes `identities.css` and `icons/` from it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

PATH = Path(__file__).parent
IDENTITIES: dict[str, dict[str, str]] = json.loads((PATH / "identities.json").read_text())
GLYPH_INK = "#0c0c0c"


def mount(app, path: str = "/design") -> None:
    """Serve the stylesheets, fonts and icons to an app's pages."""
    from fastapi.staticfiles import StaticFiles  # pylint: disable=import-outside-toplevel

    app.mount(path, StaticFiles(directory=PATH), name="design")


def identities_css() -> str:
    rules = [
        f'[data-app="{key}"] {{\n  --accent: light-dark({i["light"]}, {i["dark"]});\n  --tile: {i["dark"]};\n}}\n'
        for key, i in IDENTITIES.items()
    ]
    return "/* Written by fieldkit.design.build() from identities.json. */\n" + "\n".join(rules)


def icon_svg(key: str) -> str:
    """The app's icon: a rounded square in its bright accent carrying one black glyph."""
    identity = IDENTITIES[key]
    glyph = (PATH / "glyphs" / f"{identity['glyph']}.svg").read_text()
    inner = re.search(r"<svg[^>]*>(.*)</svg>", glyph, re.S).group(1).strip()  # type: ignore[union-attr]
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" '
        f'aria-label="{identity["name"]}">\n'
        f'  <rect width="64" height="64" rx="14" fill="{identity["dark"]}" />\n'
        f'  <g transform="translate(14 14) scale(1.5)" fill="none" stroke="{GLYPH_INK}" '
        'stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round">\n'
        f"    {inner}\n  </g>\n</svg>\n"
    )


def generated() -> dict[Path, str]:
    files = {PATH / "identities.css": identities_css()}
    files.update({PATH / "icons" / f"{key}.svg": icon_svg(key) for key in IDENTITIES})
    return files


def build() -> None:
    (PATH / "icons").mkdir(exist_ok=True)
    for path, text in generated().items():
        path.write_text(text)
