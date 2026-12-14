"""One set of verdict words for the page, the mail and the phone."""

from fieldkit import config, pages, verdict
from fieldkit.db import DB


def test_the_words_and_tones_are_good_maybe_bad_and_maybe_only_when_asked():
    assert verdict.choices() == [
        {"value": "good", "label": "Good", "tone": "ok"},
        {"value": "bad", "label": "Bad", "tone": "bad"},
    ]
    assert [c["label"] for c in verdict.choices(maybe=True)] == ["Good", "Maybe", "Bad"]


def test_the_mails_choices_are_signed_links_the_route_accepts(tmp_path, monkeypatch):
    monkeypatch.setenv("LURCHER_PUBLIC_URL", "http://testserver")
    db = DB(tmp_path / "a.db", "")
    common = config.Common.load("LURCHER")
    links = verdict.mail(db, common, "/mail/rate", maybe=True, role=7)
    assert [(word, tone) for word, _, tone in links] == [
        ("Good", "ok"),
        ("Maybe", "warn"),
        ("Bad", "bad"),
    ]
    assert links[0][1] == pages.mail_link(db, common, "/mail/rate", role=7, rating="good")
    assert "vote=bad" in verdict.mail(db, common, "/mail/rate", field="vote", role=7)[1][1]


def test_with_no_reasons_bad_is_one_plain_button(tmp_path):
    from fastapi.templating import Jinja2Templates

    env = Jinja2Templates(directory=str(tmp_path)).env
    pages.register(env, "sakuga", [("cels", "Cels", "/")])
    src = '{% import "fieldkit_page.html" as p %}{{ p.rating("/cels/7/vote", "bad"EXTRA) }}'
    thumbs = env.from_string(src.replace("EXTRA", "")).render()
    assert 'name="rating" value="bad" aria-pressed="true" aria-label="Bad"><svg' in thumbs
    assert "<details" not in thumbs
    words = env.from_string(src.replace("EXTRA", ", thumbs=false")).render()
    assert 'value="bad" aria-pressed="true">Bad</button>' in words and ">Good</button>" in words


def rated(tmp_path):
    db = DB(tmp_path / "v.db", "")
    db.run(
        "CREATE TABLE cels (id INTEGER PRIMARY KEY, vote TEXT, vote_rev INTEGER, voted TEXT, gone INTEGER)"
    )
    db.run("INSERT INTO cels VALUES (7, NULL, 100, NULL, 0), (8, 'good', 5, NULL, 1)")
    return db


def test_put_sets_once_says_what_it_replaced_and_refuses_a_stale_write(tmp_path):
    import pytest

    db = rated(tmp_path)
    assert verdict.put(db, "cels", 7, "good") == ("", 101)
    assert verdict.put(db, "cels", 7, "good") == ("good", 101)  # again: nothing changes
    assert verdict.put(db, "cels", 7, "bad", seen=101) == ("good", 102)
    with pytest.raises(verdict.Stale) as stale:  # an Undo holding the version before
        verdict.put(db, "cels", 7, "", seen=101)
    assert stale.value.current == 102
    assert db.one("SELECT vote, voted FROM cels WHERE id = 7")["vote"] == "bad"
    assert verdict.put(db, "cels", 7, "", seen=102) == ("bad", 103)
    assert db.one("SELECT vote FROM cels WHERE id = 7")["vote"] is None


def test_put_knows_no_such_row_no_such_word_and_no_name_from_outside(tmp_path):
    import pytest

    db = rated(tmp_path)
    assert verdict.put(db, "cels", 99, "good") is None
    assert verdict.put(db, "cels", 8, "bad", where="gone = 0") is None  # not one to rate
    assert verdict.put(db, "cels", 8, "maybe", maybe=True) == ("good", 6)
    for bad in ("maybe", "want", "GOOD"):
        with pytest.raises(ValueError):
            verdict.put(db, "cels", 7, bad)
    with pytest.raises(ValueError):
        verdict.put(db, "cels; DROP TABLE cels", 7, "good")


def test_told_fills_both_lists_and_is_empty_with_nothing_rated():
    template = "Liked:\n{good}\nNot liked:\n{bad}"
    assert verdict.told(template, [], []) == ""
    said = verdict.told(template, ["- a {bad} cel"], [])
    assert said == "Liked:\n- a {bad} cel\nNot liked:\n- none yet"
