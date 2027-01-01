"""How each Table / Cards page opens: the kept choices, the Settings page and the switch."""

import re

import pytest
from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import pages, views
from fieldkit.db import DB

PAGES = [("wants", "Wants", "cards"), ("ended", "Ended", "table")]
SAME = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
FORM = {"content-type": "application/x-www-form-urlencoded"}
LIST = """{% import "fieldkit_views.html" as views with context %}
<form>{{ views.keep(page) }}</form>{{ views.switch("/" ~ page, page) }}
<p>drawn as {{ "cards" if views.now(page) == "cards" else "table" }}</p>"""


@pytest.fixture(name="made")
def _made(tmp_path):
    (tmp_path / "list.html").write_text(LIST)
    db = DB(tmp_path / "a.db", "")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [("today", "Today", "/")])
    views.mount(app, tpl, db=lambda: db, pages=PAGES)

    @app.get("/{page}")
    def listed(request: Request, page: str):
        return tpl.TemplateResponse(request, "list.html", {"page": page})

    return TestClient(app, follow_redirects=False), db


def current(c, path):
    text = c.get(path).text
    shown = re.search(r'aria-label="View".*?aria-current="true">(\w+)<', text, re.S)[1]
    assert f"drawn as {shown.lower()}" in text  # the switch and the page agree
    return shown


def save(c, body, **headers):
    return c.post("/settings", content=body, headers={**FORM, **(headers or SAME)})


def test_a_page_opens_in_its_own_view_until_one_is_chosen(made):
    c, db = made
    assert views.opens(db, PAGES) == {"wants": "cards", "ended": "table"}
    assert current(c, "/wants") == "Cards" and current(c, "/ended") == "Table"
    db.put(views.KEY, {"wants": "list", "ended": "cards", "gone": "cards"})  # an old row
    assert views.opens(db, PAGES) == {"wants": "cards", "ended": "cards"}
    db.put(views.KEY, {"wants": ["table"], "ended": {"a": 1}})  # nor is a list a view
    assert views.opens(db, PAGES) == {"wants": "cards", "ended": "table"}
    db.put(views.KEY, "cards")  # not a row of choices at all
    assert views.opens(db, PAGES) == {"wants": "cards", "ended": "table"}


def test_the_settings_page_keeps_each_choice_and_refuses_another_site(made):
    c, db = made
    page = c.get("/settings").text
    assert "<h1" in page and "Wants" in page and "Ended" in page and "Saved." not in page
    assert re.search(r'name="wants".*?<option value="cards" selected>', page, re.S)
    cross = {"origin": "https://elsewhere.example", "sec-fetch-site": "cross-site"}
    assert save(c, "wants=table", **cross).status_code == 403
    assert db.get(views.KEY, None) is None
    saved = save(c, "wants=table&ended=nonsense&other=cards")
    assert saved.status_code == 303 and saved.headers["location"] == "/settings?saved=1"
    assert db.get(views.KEY, None) == {"wants": "table"}  # nonsense not kept, Ended not chosen
    save(c, "ended=cards")  # and a page left out keeps its choice
    assert views.opens(db, PAGES) == {"wants": "table", "ended": "cards"}
    page = c.get(saved.headers["location"]).text
    assert "Saved." in page
    assert re.search(r'name="ended".*?<option value="cards" selected>', page, re.S)
    assert save(c, "wants=" + "x" * 5000).status_code == 413


def test_the_switch_changes_one_visit_and_its_blank_link_is_how_the_page_opens(made):
    c, _ = made
    save(c, "wants=table&ended=cards")
    assert current(c, "/wants") == "Table" and current(c, "/ended") == "Cards"
    for path in ("/wants", "/ended"):
        for view in ("table", "cards"):
            assert current(c, f"{path}?view={view}") == view.capitalize()
        assert current(c, f"{path}?view=nonsense") == current(c, path)
    opened = c.get("/wants?view=cards").text
    assert 'href="/wants"' in opened  # back to the table, the view it opens in, with no parameter
    assert 'href="/wants?view=cards"' in c.get("/wants").text
    # a view picked with the switch stays when the filters are sent; the page's own adds nothing
    assert '<form><input type="hidden" name="view" value="cards"></form>' in opened
    assert "<form></form>" in c.get("/wants").text
    assert "<form></form>" in c.get("/wants?view=table").text


def test_a_page_that_opens_as_neither_is_refused_when_mounted(tmp_path):
    tpl = Jinja2Templates(directory=str(tmp_path))
    with pytest.raises(ValueError):
        views.mount(FastAPI(), tpl, db=None, pages=[("wants", "Wants", "list")])


def test_a_page_of_pictures_has_its_own_views_and_the_owner_picks_the_home_page(tmp_path):
    # views handed over as an iterator are still there after the first read
    browse = [("today", "Today", "viewer", iter(views.BROWSE)), ("ended", "Ended", "table")]
    homes = [("/today", "Today"), ("/ended", "Ended")]
    (tmp_path / "list.html").write_text(
        '{% import "fieldkit_views.html" as views with context %}'
        '{{ views.now(page) }}|{{ views.switch("/" ~ page, page) }}'
    )
    db = DB(tmp_path / "a.db", "")
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "briefing", [("today", "Today", "/")])
    (tmp_path / "own.html").write_text("{% for key, name, first in pages %}{{ key }} {% endfor %}")
    views.mount(app, tpl, db=db, pages=PAGES, path="/own", template="own.html")
    views.mount(app, tpl, db=db, pages=browse, homes=homes, context=lambda _: {"title": "Mine"})

    @app.get("/{page}")
    def listed(request: Request, page: str):
        return tpl.TemplateResponse(request, "list.html", {"page": page})

    c = TestClient(app, follow_redirects=False)
    browse = [("today", "Today", "viewer", views.BROWSE), ("ended", "Ended", "table")]
    assert views.opens(db, browse) == {"today": "viewer", "ended": "table"}
    assert views.home(db, homes) == "/today"
    page = c.get("/settings").text
    assert "Home page" in page and ">Viewer</option>" in page and ">Photos</option>" in page
    assert ">Mine<" in page  # the app's own context reaches the page
    assert c.get("/own").text == "wants ended "  # an app's own page still reads three parts
    # a view of another page, and a page not offered as home, are not kept
    assert save(c, "today=photos&ended=photos&_home=%2Fended").status_code == 303
    assert views.opens(db, browse) == {"today": "photos", "ended": "table"}
    assert views.home(db, homes) == "/ended"
    save(c, "_home=%2Felsewhere")
    assert views.home(db, homes) == "/ended" and views.home(db, homes[:1]) == "/today"
    assert c.get("/today?view=list").text.startswith("list|")
    assert c.get("/today?view=table").text.startswith("photos|")
    assert c.get("/ended?view=list").text.startswith("table|")
    switch = c.get("/today").text
    assert 'aria-current="true">Photos<' in switch and ">Viewer<" in switch and ">List<" in switch
    for bad in ("today", "/", "/?view=photos"):  # not a path, and pages that open themselves
        with pytest.raises(ValueError):
            views.mount(FastAPI(), tpl, db=db, pages=browse, homes=[(bad, "Today")])
