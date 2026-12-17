"""One page rating every item a mail listed: signed list, in place, without script, Stale."""

import html
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import clients, config, mail, pages, verdict
from fieldkit.db import DB

SAME = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
JSON = {**SAME, "accept": "application/json"}


@pytest.fixture(name="made")
def _made(tmp_path, monkeypatch):
    monkeypatch.setenv("OKIMONO_PUBLIC_URL", "http://testserver")
    db = DB(
        tmp_path / "a.db",
        "CREATE TABLE toys (id TEXT PRIMARY KEY, name TEXT, url TEXT, vote TEXT,"
        " vote_rev INTEGER DEFAULT 1, voted TEXT);",
    )
    for key, name in (("a,1", "Robot"), ("b", "Tin car"), ("c", "Kite")):
        db.run("INSERT INTO toys (id, name) VALUES (?, ?)", key, name)
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("toys", "Toys", "/")])
    seen = {"version": "1.4.2", "sign_out_url": "/out"}

    def items(keys):
        marks = ",".join("?" * len(keys))
        rows = db.all(f"SELECT * FROM toys WHERE id IN ({marks})", *keys)  # nosec B608
        return [
            {
                "key": r["id"],
                "name": r["name"],
                "url": r["url"] or f"/toys/{r['id']}",
                "photo": "",
                "facts": "¥1,000",
                "rating": r["vote"] or "",
                "version": r["vote_rev"],
            }
            for r in rows
        ]

    def rate(key, rating, seen):
        return verdict.put(db, "toys", key, rating, seen)

    verdict.rate_page(app, tpl, db=db, path="/rate", items=items, rate=rate, context=lambda r: seen)
    mail.open_page(app, tpl, db=db, since="0.5.0")
    common = config.Common.load("OKIMONO")
    link = verdict.rate_link(db, common, "/rate", ["c", "a,1", "gone"])
    return TestClient(app), db, link.removeprefix("http://testserver")


def vote(db, key):
    return db.one("SELECT vote FROM toys WHERE id = ?", key)["vote"]


def form(link, key, rating, seen):
    said = parse_qs(urlsplit(link).query)
    keys = [unquote(k) for k in said["k"][0].split(",")]
    item = keys.index(key) if key in keys else 99
    return {"k": said["k"][0], "sig": said["sig"][0], "item": item, "rating": rating, "seen": seen}


def test_the_page_lists_the_mails_items_in_its_order_and_says_one_is_gone(made):
    c, _, link = made
    page = html.unescape(c.get(link).text)
    assert page.index("Kite") < page.index("Robot") and "Tin car" not in page
    assert "1 item from this mail is no longer here" in page
    assert 'id="rate-0"' in page and 'id="rate-1"' in page and "data-live" in page
    assert "app.css?v=1.4.2" in page and ">Sign out<" in page


def test_a_press_in_place_records_and_a_second_takes_it_off(made):
    c, db, link = made
    r = c.post("/rate", data=form(link, "a,1", "good", 1), headers=JSON)
    assert r.status_code == 200 and r.json() == {"rating": "good", "version": "2", "said": ""}
    assert vote(db, "a,1") == "good"
    r = c.post("/rate", data=form(link, "a,1", "good", 2), headers=JSON)
    assert r.json()["rating"] == "" and vote(db, "a,1") is None
    r = c.post("/rate", data=form(link, "a,1", "bad", 3), headers=JSON)
    assert r.json()["rating"] == "bad" and vote(db, "a,1") == "bad"
    assert 'value="bad" aria-pressed="true"' in c.get(link).text


def test_without_script_the_form_comes_back_to_the_same_item(made):
    c, db, link = made
    r = c.post("/rate", data=form(link, "a,1", "bad", 1), headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#rate-1")
    assert vote(db, "a,1") == "bad" and c.get(r.headers["location"]).status_code == 200


def test_an_old_page_records_nothing_and_shows_what_is_there(made):
    c, db, link = made
    verdict.put(db, "toys", "c", "bad")  # rated elsewhere: version 2
    r = c.post("/rate", data=form(link, "c", "good", 1), headers=JSON)
    assert r.status_code == 409 and r.json()["rating"] == "bad" and vote(db, "c") == "bad"
    r = c.post("/rate", data=form(link, "c", "good", 1), headers=SAME, follow_redirects=False)
    assert "said=changed" in r.headers["location"]
    assert "said=changed&at=0" in r.headers["location"]
    page = c.get(r.headers["location"]).text
    assert page.index('id="rate-0"') < page.index("changed elsewhere") < page.index('id="rate-1"')


def test_only_the_mails_own_items_and_only_from_this_site(made):
    c, db, link = made
    assert c.post("/rate", data=form(link, "b", "good", 1), headers=JSON).status_code == 400
    bad = {**form(link, "c", "good", 1), "k": "b"}
    assert c.post("/rate", data=bad, headers=JSON).status_code == 400
    assert c.get(link.replace("sig=", "sig=0")).status_code == 400
    elsewhere = {"origin": "https://evil.example", "sec-fetch-site": "cross-site"}
    assert c.post("/rate", data=form(link, "c", "good", 1), headers=elsewhere).status_code == 403
    assert c.post("/rate", data=form(link, "c", "meh", 1), headers=JSON).status_code == 400
    for item in ("", "-1", "²", "1" * 40):
        bad = {**form(link, "c", "good", 1), "item": item}
        assert c.post("/rate", data=bad, headers=JSON).status_code == 400
    for seen in ("", "²", "9" * 40):  # a version is required: without one nothing is guarded
        assert c.post("/rate", data=form(link, "c", "good", seen), headers=JSON).status_code == 400
    assert vote(db, "b") is None and vote(db, "c") is None


def test_a_gone_item_and_the_bare_address_say_so(made):
    c, db, link = made
    db.run("DELETE FROM toys WHERE id = 'c'")
    r = c.post("/rate", data=form(link, "c", "good", 1), headers=JSON)
    assert r.status_code == 404 and r.json()["said"] == verdict.SAID["gone"]
    db.run("DELETE FROM toys")
    assert "Nothing this mail listed is here any more" in c.get(link).text
    assert "from the button at the top of a mail" in c.get("/rate").text


def test_no_keys_draw_no_link(made):
    _, db, _ = made
    assert verdict.rate_link(db, None, "/rate", []) == ""


def test_an_item_address_that_is_not_a_page_is_no_link(made):
    c, db, link = made
    db.run("UPDATE toys SET url = 'javascript:alert(1)' WHERE id = 'c'")
    page = c.get(link).text
    assert "javascript:" not in page and ">Kite</b>" in page and 'href="/toys/a,1"' in page


def test_an_items_further_links_are_drawn_and_sent_and_an_item_without_is_unchanged(
    tmp_path, monkeypatch
):
    further = [
        {"label": "UK store", "url": "https://shop.example/x?a=1&b=2"},
        {"label": " Group ", "url": "/groups/7"},
        {"label": "Script", "url": "javascript:alert(1)"},
        {"label": "Elsewhere", "url": "//evil.test"},
        {"label": "", "url": "https://no-label.example"},
        {"label": "Nowhere", "url": None},
        {"label": "Nowhere"},
        {"url": "https://no-label.example"},
    ]
    item = {"name": "N", "url": "/n", "photo": "", "facts": "f", "rating": "", "version": 1}
    rows = {"c": item | {"links": further}, "d": item}

    def items(_db, keys):
        return [rows[k] | {"key": k} for k in keys]

    c, db, link = own(tmp_path, monkeypatch, items, None)
    page = c.get(link).text
    assert (
        '<a href="https://shop.example/x?a=1&amp;b=2">UK store</a> · <a href="/groups/7">' in page
    )
    assert page.count("<small>") == 3  # two lines of facts, one of links
    assert not [x for x in ("Script", "Elsewhere", "no-label", "Nowhere") if x in page]
    k, sig = phone(link)

    def read():
        return c.get("/api/v1/rate", params={"k": k, "sig": sig}).json()["items"]

    sent = read()
    assert sent[0].pop("links") == [
        {"label": "UK store", "url": "https://shop.example/x?a=1&b=2"},
        {"label": "Group", "url": "/groups/7"},
    ]
    assert "links" not in sent[1] and set(sent[0]) == set(sent[1])
    rows["d"] = item | {"links": further[2:]}  # none that may be drawn
    assert read()[1] == sent[1] and c.get(link).text == page
    rows["d"] = item | {"links": "[]"}  # a text column an app already had
    assert read()[1] == sent[1]
    row = db.one("SELECT 'UK store' AS label, '/uk' AS url")
    rows["d"] = item | {"links": [row]}
    assert read()[1]["links"] == [{"label": "UK store", "url": "/uk"}]


def test_a_key_listed_twice_is_one_item(made):
    c, db, _ = made
    twice = verdict.rate_link(db, config.Common.load("OKIMONO"), "/rate", ["c", "c"])
    page = c.get(twice.removeprefix("http://testserver")).text
    assert page.count('class="cell item"') == 1 and "no longer here" not in page
    assert parse_qs(urlsplit(twice).query)["k"] == ["c"]  # once in the link as well


def own(tmp_path, monkeypatch, items, rate):
    """An app of the test's own: its items and its rate, a link to keys "c" and "d"."""
    monkeypatch.setenv("OKIMONO_PUBLIC_URL", "http://testserver")
    db = DB(
        tmp_path / "b.db",
        "CREATE TABLE t (key TEXT, name TEXT, photo TEXT, rating TEXT, version INT);",
    )
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("toys", "Toys", "/")])
    verdict.rate_page(app, tpl, db=db, path="/rate", items=lambda keys: items(db, keys), rate=rate)
    link = verdict.rate_link(db, config.Common.load("OKIMONO"), "/rate", ["c", "d"])
    return TestClient(app), db, link.removeprefix("http://testserver")


def test_rows_straight_from_the_database_and_a_bad_picture_still_draw(tmp_path, monkeypatch):
    c, db, link = own(tmp_path, monkeypatch, lambda db, keys: db.all("SELECT * FROM t"), None)
    db.run("INSERT INTO t VALUES ('c', 'Kite', 'https://x.test/a b', '', 1)")
    db.run("INSERT INTO t VALUES ('d', 'Top', 'javascript:x', 'good', 1)")
    r = c.get(link)
    assert r.status_code == 200 and "Kite" in r.text and 'class="ph' not in r.text


def test_a_gone_item_is_not_rated(tmp_path, monkeypatch):
    calls = []
    c, _, link = own(tmp_path, monkeypatch, lambda db, keys: [], lambda *a: calls.append(a))
    r = c.post("/rate", data=form(link, "c", "good", 1), headers=JSON)
    assert r.status_code == 404 and not calls


def test_a_long_list_keeps_the_keys_that_fit(tmp_path, monkeypatch):
    _, db, _ = own(tmp_path, monkeypatch, lambda db, keys: [], None)
    keys = [f"https://shop.example/item/{n:04d}" for n in range(400)]
    link = verdict.rate_link(db, config.Common.load("OKIMONO"), "/rate", keys)
    k = parse_qs(urlsplit(link).query)["k"][0]
    assert len(urlsplit(link).query) < verdict.RATE_LIST + 60 and k.startswith(
        "https%3A%2F%2Fshop.example%2Fitem%2F0000,"
    )
    assert len(link) > verdict.RATE_LIST - 60  # as many as fit, not a few


def test_an_empty_key_is_left_out(made):
    c, db, _ = made
    common = config.Common.load("OKIMONO")
    assert verdict.rate_link(db, common, "/rate", [""]) == ""
    link = verdict.rate_link(db, common, "/rate", ["", "c", ""]).removeprefix("http://testserver")
    assert c.post("/rate", data=form(link, "", "good", 1), headers=JSON).status_code == 400
    assert c.get(link).text.count('class="cell item"') == 1


def phone(link):
    said = parse_qs(urlsplit(link).query)
    return said["k"][0], said["sig"][0]


def test_the_phone_reads_the_signed_list_with_the_servers_words(made):
    c, _, link = made
    k, sig = phone(link)
    got = c.get("/api/v1/rate", params={"k": k, "sig": sig}).json()
    assert [t["name"] for t in got["items"]] == ["Kite", "Robot"] and got["listed"] == 3
    assert got["items"][1] == {
        "item": 1,
        "key": "a,1",
        "name": "Robot",
        "url": "/toys/a,1",
        "photo": "",
        "facts": "¥1,000",
        "rating": "",
        "reasons": [],
        "version": "1",
    }
    assert [x["label"] for x in got["choices"]] == ["Good", "Bad"]
    assert c.get("/api/v1/rate", params={"k": k, "sig": "0" * 32}).status_code == 400
    assert c.get("/api/v1/rate").status_code == 400
    assert got["page"] == 1 and got["pages"] == 1 and got["total"] == 2 and got["per_page"] == 2
    later = c.get("/api/v1/rate", params={"k": k, "sig": sig, "page": "2"}).json()
    assert later["items"] == [] and later["listed"] == 3
    assert c.get("/api/v1/rate", params={"k": k, "sig": sig, "page": "x"}).status_code == 400


def test_a_phone_press_records_clears_and_is_stale_and_signed(made):
    c, db, link = made
    k, sig = phone(link)

    def press(item, rating, seen, s=sig):
        return c.post(
            f"/api/v1/rate/{item}", json={"k": k, "sig": s, "rating": rating, "seen": seen}
        )

    r = press(1, "good", "1")
    assert r.status_code == 200 and r.json() == {"rating": "good", "reasons": [], "version": "2"}
    assert vote(db, "a,1") == "good"
    r = press(1, "bad", "1")
    assert r.status_code == 409 and r.json()["current"] == "2" and r.json()["rating"] == "good"
    assert press(1, "good", "2").json()["rating"] == "" and vote(db, "a,1") is None
    assert press(2, "good", "1").json() == {"error": "That item is no longer here."}
    assert press(0, "good", "1", s="0" * 32).status_code == 400
    lone = b'{"k": "c", "sig": "\\ud800", "rating": "good", "seen": "1"}'  # a lone surrogate
    r = c.post("/api/v1/rate/0", content=lone, headers={"content-type": "application/json"})
    assert r.status_code == 400
    big = c.post("/api/v1/rate/0", content=b" " * (pages.MAIL_FORM + 1))
    assert big.status_code == 413
    deep = c.post("/api/v1/rate/0", content=b"[" * 30000 + b"]" * 30000)
    assert deep.status_code == 400
    assert press(5, "good", "1").status_code == 400 and press(0, "meh", "1").status_code == 400


def test_signed_page_always_works_and_offers_the_same_selection_on_the_phone(made):
    c, db, link = made
    app = verdict.rate_app_link(db, config.Common.load("OKIMONO"), "/rate", ["c", "a,1", "gone"])
    assert app == f"http://testserver{link}&app=1"
    k, sig = phone(link)
    phone_ua = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"}
    page = c.get(app, headers=phone_ua, follow_redirects=False)
    assert page.status_code == 200 and "Kite" in page.text  # no phone on record
    for version in ("0.4.9", "0.5.0", "0.4.9"):
        db.put(clients.LAST, version)
        r = c.get(app, headers=phone_ua, follow_redirects=False)
        assert r.status_code == 200 and "Kite" in r.text
        target = "okimono://rate?" + urlencode({"k": k, "sig": sig})
        assert target.replace("&", "&amp;") in r.text
        assert vote(db, "a,1") is None
    assert "okimono://rate?" not in c.get(app).text
    assert "okimono://rate?" not in c.get(link, headers=phone_ua).text
    forged = app.replace("sig=", "sig=0")
    assert c.get(forged, headers=phone_ua, follow_redirects=False).status_code == 400
    assert verdict.rate_app_link(db, config.Common.load("OKIMONO"), "/rate", []) == ""


def test_a_second_rate_page_is_refused(made):
    c, db, _ = made
    with pytest.raises(ValueError):
        verdict.rate_page(c.app, None, db=db, path="/again", items=list, rate=print)


def test_a_bad_carries_a_reason_the_app_keeps(tmp_path, monkeypatch):
    monkeypatch.setenv("OKIMONO_PUBLIC_URL", "http://testserver")
    db = DB(
        tmp_path / "a.db",
        "CREATE TABLE toys (id TEXT PRIMARY KEY, name TEXT, vote TEXT, vote_rev INTEGER"
        " DEFAULT 1, voted TEXT, why TEXT DEFAULT '');"
        "INSERT INTO toys (id, name) VALUES ('a', 'Robot');",
    )
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("toys", "Toys", "/")])

    def items(_keys):
        return [
            {
                "key": r["id"],
                "name": r["name"],
                "rating": r["vote"] or "",
                "reasons": [w for w in r["why"].split(",") if w],
                "version": r["vote_rev"],
            }
            for r in db.all("SELECT * FROM toys")
        ]

    def rate(key, rating, seen):  # Lurcher's rule: a reason toggles; the last one off clears
        word, _, reason = rating.partition(":")
        kept = [w for w in db.one("SELECT why FROM toys WHERE id = ?", key)["why"].split(",") if w]
        kept = [w for w in kept if w != reason] if reason in kept else [*kept, reason]
        kept = [w for w in kept if w] if reason else []
        word = word if kept or not reason else ""

        def also(c, _was, _now):
            c.execute("UPDATE toys SET why = ? WHERE id = ?", (",".join(kept), key))
            return True if reason else None

        return verdict.put(db, "toys", key, word, seen, also=also)

    verdict.rate_page(
        app,
        tpl,
        db=db,
        path="/rate",
        items=items,
        rate=rate,
        reasons=[("dup", "Have it"), "ugly"],
        context=lambda r: {
            "reasons": ["other"],
            "rate_reasons": [("other", "Other")],
        },  # an app's own context cannot change them
    )
    c = TestClient(app)
    link = verdict.rate_link(db, config.Common.load("OKIMONO"), "/rate", ["a"])
    k, sig = phone(link)
    page = html.unescape(c.get(link.removeprefix("http://testserver")).text)
    assert 'value="bad:dup"' in page and "Have it" in page and 'value="bad"' not in page
    assert "bad:other" not in page

    def press(rating, seen):
        return c.post("/api/v1/rate/0", json={"k": k, "sig": sig, "rating": rating, "seen": seen})

    assert press("bad", "1").status_code == 400
    r = press("bad:dup", "1").json()
    assert r == {"rating": "bad", "reasons": ["dup"], "version": "2"}
    assert press("bad:ugly", "2").json()["reasons"] == ["dup", "ugly"]
    got = c.get("/api/v1/rate", params={"k": k, "sig": sig}).json()
    assert got["reasons"] == [
        {"value": "dup", "label": "Have it"},
        {"value": "ugly", "label": "ugly"},
    ]
    assert got["items"][0]["reasons"] == ["dup", "ugly"]
    assert press("bad:dup", "1").status_code == 409
    assert press("bad:dup", "3").json()["reasons"] == ["ugly"]
    r = press("bad:ugly", "4").json()
    assert r["rating"] == "" and r["reasons"] == []
    press("bad:dup", r["version"])
    form = {"k": k, "sig": sig, "item": 0, "rating": "good", "seen": "6"}
    assert c.post("/rate", data=form, headers=SAME, follow_redirects=False).status_code == 303
    assert db.one("SELECT vote, why FROM toys")["why"] == ""
    db.run("UPDATE toys SET why = 'dup'")  # a Good with a Bad's old reasons left behind
    assert c.get("/api/v1/rate", params={"k": k, "sig": sig}).json()["items"][0]["reasons"] == []


def test_bare_numeric_reasons_are_text(tmp_path):
    db = DB(tmp_path / "a.db", "")
    tpl = Jinja2Templates(directory=str(tmp_path))
    app = FastAPI()
    verdict.rate_page(
        app, tpl, db=db, path="/rate", items=list, rate=print, reasons=[1, (2, "Two")]
    )
    assert getattr(app, "fk_rate")


def test_a_hundred_hashes_fit_in_one_link(tmp_path, monkeypatch):
    _, db, _ = own(tmp_path, monkeypatch, lambda db, keys: [], None)
    keys = [f"{n:064x}" for n in range(100)]  # Lurcher's role keys
    link = verdict.rate_link(db, config.Common.load("OKIMONO"), "/rate", keys)
    assert parse_qs(urlsplit(link).query)["k"][0].split(",") == keys
