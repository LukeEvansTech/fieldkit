"""What a browser or the phone may keep: pictures and the design files."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from fieldkit import design, images
from PIL import Image


@pytest.fixture(name="c")
def _c(tmp_path):
    Image.new("RGB", (4, 4), "red").save(tmp_path / "raw.png")
    name = images.store((tmp_path / "raw.png").read_bytes(), tmp_path / "img")
    (tmp_path / "byitem").mkdir()
    (tmp_path / "byitem" / "7.jpg").write_bytes((tmp_path / "img" / name).read_bytes())
    (tmp_path / "secret.txt").write_text("no")
    (tmp_path / "byitem" / "_own-name.jpg").write_bytes(b"x")
    (tmp_path / "img" / "sub").mkdir()
    app = FastAPI()
    design.mount(app)
    images.mount(app, tmp_path / "img")
    design.static(app, tmp_path)
    images.mount(app, str(tmp_path / "byitem"), path="/photo", immutable=False)

    @app.get("/blob")
    def blob(request: Request, age: int = 0):
        return images.response(request, b"picture", max_age=age)

    return TestClient(app), name


def test_a_stored_picture_is_kept_for_good_and_privately(c):
    client, name = c
    r = client.get(f"/img/{name}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert "set-cookie" not in r.headers and "vary" not in r.headers and r.headers["etag"]


def test_a_kept_gif_or_video_is_served_as_what_it_is_and_in_parts(c, tmp_path):
    client, _ = c
    for name, kind in [("a.gif", "image/gif"), ("a.mp4", "video/mp4"), ("a.webp", "image/webp")]:
        (tmp_path / "img" / name).write_bytes(b"0123456789")
        assert images.cached_url(tmp_path / "img", name) == f"/img/{name}"
        assert client.get(f"/img/{name}").headers["content-type"] == kind
    r = client.get("/img/a.mp4", headers={"Range": "bytes=2-5"})  # what a video player asks
    assert r.status_code == 206 and r.content == b"2345"
    assert r.headers["content-range"] == "bytes 2-5/10"


def test_a_cached_url_requires_a_local_copy_and_recovers_after_loss(c, tmp_path):
    client, name = c
    folder = tmp_path / "img"
    raw = (tmp_path / "raw.png").read_bytes()
    url = images.cached_url(folder, name)
    assert url == f"/img/{name}"
    assert images.cached_url(tmp_path / "byitem", "7.jpg", "/photo") == "/photo/7.jpg"
    first = client.get(url)
    assert client.get(url, headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    (folder / name).unlink()
    for missing in [name, None, "", "sub", "../secret.txt", "https://photos.example/a.jpg"]:
        assert images.cached_url(folder, missing) is None
    (folder / name).symlink_to(tmp_path / "secret.txt")
    assert images.cached_url(folder, name) is None
    assert client.get(url).status_code == 404
    (folder / name).unlink()
    (folder / name).touch()
    assert images.cached_url(folder, name) is None
    assert client.get(url).status_code == 404
    assert images.store(raw, folder) == name
    assert images.cached_url(folder, name) == url
    assert client.get(url).content == first.content
    sized = images.store(raw, folder, max_side=2000)
    assert images.cached_url(folder, sized) == f"/img/{sized}"
    (folder / sized).unlink()
    (folder / sized).mkdir()
    with pytest.raises(OSError):
        images.store(raw, folder, max_side=2000)
    assert not list(folder.glob("*.tmp"))


def test_a_picture_whose_name_is_reused_is_checked_and_a_good_copy_costs_no_bytes(c):
    client, _ = c
    r = client.get("/photo/7.jpg")
    assert r.headers["cache-control"] == "private, no-cache"
    again = client.get("/photo/7.jpg", headers={"if-none-match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["cache-control"] == "private, no-cache"
    assert client.get("/photo/7.jpg", headers={"if-none-match": '"other"'}).status_code == 200


def test_bytes_from_the_database_have_a_tag_of_their_content(c):
    client, _ = c
    r = client.get("/blob?age=600")
    assert r.content == b"picture"
    assert r.headers["cache-control"] == "private, max-age=600, must-revalidate"
    assert client.get("/blob", headers={"if-none-match": r.headers["etag"]}).status_code == 304


def test_a_missing_picture_and_a_name_that_is_a_path_are_not_found(c):
    client, _ = c
    assert client.get("/img/nothing.jpg").status_code == 404
    assert client.get("/img/..%2Fsecret.txt").status_code == 404
    assert client.get("/img/.hidden").status_code == 404
    assert client.get("/img/sub").status_code == 404  # a folder
    assert client.get("/photo/_own-name.jpg").status_code == 200  # an app's own plain name


def test_the_design_files_are_kept_by_version_by_kind_or_checked(c):
    client, _ = c
    keep = "cache-control"
    sheet = client.get("/design/app.css?v=1.4 b")
    assert sheet.headers[keep] == images.FOREVER and sheet.headers["content-type"].startswith(
        "text/css"
    )
    assert '@import url("tokens.css?v=1.4%20b");' in sheet.text  # so a page asks for nothing
    assert '@import url("identities.css?v=1.4%20b");' in sheet.text
    assert client.get("/design/tokens.css?v=1.4").headers[keep] == images.FOREVER
    same = client.get("/design/app.css?v=1.4 b", headers={"if-none-match": sheet.headers["etag"]})
    assert same.status_code == 304
    assert '@import url("tokens.css");' in client.get("/design/app.css?v=0.0.0-dev").text
    assert client.get("/design/app.css?v=").headers[keep] == images.CHECK
    for rolling in ("0.0.0-dev", "main", "pr-12", "latest"):
        assert client.get(f"/design/app.css?v={rolling}").headers[keep] == images.CHECK
    assert client.get("/design/app.js?v=v1.17.0").headers[keep] == images.FOREVER
    plain = client.get("/design/app.css")
    assert plain.headers[keep] == images.CHECK
    same = client.get("/design/app.css", headers={"if-none-match": plain.headers["etag"]})
    assert same.status_code == 304 and same.headers[keep] == images.CHECK
    assert client.get("/design/icons/okimono.svg").headers[keep] == "private, max-age=86400"
    assert keep not in client.get("/design/nothing.css").headers


def test_an_apps_own_static_folder_follows_the_same_rule(c):
    client, _ = c
    assert client.get("/static/secret.txt?v=1.4").headers["cache-control"] == images.FOREVER
    plain = client.get("/static/secret.txt")
    assert plain.headers["cache-control"] == images.CHECK and plain.headers["etag"]
    assert client.get("/static/secret.txt?v=0.0.0-dev").headers["cache-control"] == images.CHECK
    assert client.post("/design/app.css?v=1.4").status_code == 405
