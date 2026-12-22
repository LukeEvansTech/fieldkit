"""The shared map: its libraries are served as scripts, under the versions they are."""

import gzip
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import design
from fieldkit.config import Common

SCRIPT = (design.PATH / "map.js").read_text()
VENDOR = design.PATH / "vendor"


def test_every_library_the_map_asks_for_is_served_and_kept():
    app = FastAPI()
    design.mount(app)
    client = TestClient(app)
    asked = re.findall(r'"\./(vendor/[\w.-]+\?v=[\d.]+)"', SCRIPT)
    assert len(asked) == 5
    for address in asked:
        got = client.get(f"/design/{address}")
        assert got.status_code == 200, address
        kind = "text/css" if ".css" in address else "text/javascript"
        assert got.headers["content-type"].startswith(kind), "a module needs a script type"
        assert got.headers["content-encoding"] == "gzip" and "{" in got.text
        assert "max-age=31536000" in got.headers["cache-control"]


def test_the_versions_asked_for_are_the_versions_kept_here():
    listed = dict(re.findall(r"\| `(@?[\w/-]+)` ([\d.]+)", (VENDOR / "README.md").read_text()))
    asked = dict(re.findall(r'vendor/([\w-]+)\.\w+\?v=([\d.]+)"', SCRIPT))
    assert asked == {
        "maplibre-gl": listed["maplibre-gl"],
        "maplibre-gl-worker": listed["maplibre-gl"],
        "pmtiles": listed["pmtiles"],
        "basemaps": listed["@protomaps/basemaps"],
    }
    banner = gzip.decompress((VENDOR / "maplibre-gl.mjs.gz").read_bytes())[:400].decode()
    assert f"/v{listed['maplibre-gl']}/" in banner


def test_the_maps_address_comes_from_the_environment(tmp_path):
    env = {"MAPS_URL": "https://maps.example/"}
    assert Common.load("x", env=env, data_dir=tmp_path).maps_url == "https://maps.example"
