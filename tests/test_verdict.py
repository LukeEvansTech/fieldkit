"""One set of verdict words for the page, the mail and the phone."""

import sqlite3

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


def test_put_writes_what_goes_with_the_verdict_in_the_same_transaction(tmp_path):
    import pytest

    db = rated(tmp_path)
    db.run("CREATE TABLE why (cel INTEGER, reason TEXT)")

    def reasons(*words):
        def also(c, *_):
            had = [r[0] for r in c.execute("SELECT reason FROM why WHERE cel = 7 ORDER BY 1")]
            c.execute("DELETE FROM why WHERE cel = 7")
            c.executemany("INSERT INTO why VALUES (7, ?)", [(w,) for w in words])
            return had != sorted(words)

        return also

    assert verdict.put(db, "cels", 7, "bad", also=reasons("price")) == ("", 101)
    seen = []
    verdict.put(
        db,
        "cels",
        8,
        "bad",
        also=lambda c, *_: seen.append(
            c.execute("SELECT vote FROM cels WHERE id = 8").fetchone()[0]
        ),
    )
    assert seen == ["bad"]  # the hook reads the verdict just written
    # the same rating with another reason is still a change: the version moves
    assert verdict.put(db, "cels", 7, "bad", also=reasons("price", "size")) == ("bad", 102)
    assert verdict.put(db, "cels", 7, "bad", also=reasons("price", "size")) == ("bad", 102)

    def broken(c, *_):
        c.execute("DELETE FROM why")
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        verdict.put(db, "cels", 7, "good", also=broken)
    assert db.one("SELECT vote FROM cels WHERE id = 7")["vote"] == "bad"  # nothing was kept
    assert len(db.all("SELECT 1 FROM why")) == 2
    with pytest.raises(verdict.Stale):  # a stale write never reaches the hook
        verdict.put(db, "cels", 7, "good", seen=1, also=broken)


def test_put_keeps_a_time_it_is_given(tmp_path):
    db = rated(tmp_path)

    def voted():
        return db.one("SELECT voted FROM cels WHERE id = 7")["voted"]

    verdict.put(db, "cels", 7, "good", at="2026-01-02 03:04:05")
    assert voted() == "2026-01-02 03:04:05"
    verdict.put(db, "cels", 7, "bad", at="2026-02-03T04:05:06Z")  # as a phone writes it
    assert voted() == "2026-02-03 04:05:06"
    verdict.put(db, "cels", 7, "good", at="2026-02-03T05:05:06+0100")
    assert voted() == "2026-02-03 04:05:06"
    try:
        verdict.put(db, "cels", 7, "bad", at="yesterday")
    except ValueError:
        pass
    assert db.one("SELECT vote FROM cels WHERE id = 7")["vote"] == "good"
    verdict.put(db, "cels", 7, "bad")
    before = db.one("SELECT datetime('now') AS t")["t"]
    verdict.put(db, "cels", 7, "good")
    assert before <= voted() <= db.one("SELECT datetime('now') AS t")["t"]


def test_put_writes_inside_the_apps_own_transaction(tmp_path):
    db = DB(
        tmp_path / "a.db",
        "CREATE TABLE t (id TEXT PRIMARY KEY, vote TEXT, vote_rev INTEGER"
        " DEFAULT 1, voted TEXT); INSERT INTO t (id) VALUES ('a');",
    )
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        assert verdict.put(c, "t", "a", "good", 1) == ("", 2)
        c.rollback()  # the app's rollback takes the verdict with it
    assert db.one("SELECT vote FROM t")["vote"] is None
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        verdict.put(c, "t", "a", "bad")
    assert db.one("SELECT vote FROM t")["vote"] == "bad"
    import pytest  # pylint: disable=import-outside-toplevel

    def fails(*_):
        raise RuntimeError("no")

    with db.tx() as c:  # an app that catches a failed put and commits keeps none of it
        c.execute("BEGIN IMMEDIATE")
        with pytest.raises(RuntimeError):
            verdict.put(c, "t", "a", "good", also=fails)
    assert db.one("SELECT vote FROM t")["vote"] == "bad"
    named = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    named.row_factory = lambda cur, row: dict(sorted(zip((d[0] for d in cur.description), row)))
    named.execute("BEGIN")
    assert verdict.put(named, "t", "a", "good", 2) == ("bad", 3)  # n sorts before v
    named.execute("COMMIT")
    named.close()
    raw = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    raw.text_factory = memoryview
    raw.execute("BEGIN")
    assert verdict.put(raw, "t", "a", "good") == ("good", 3)  # unchanged: no new version
    raw.execute("COMMIT")
    raw.close()
    db.run("UPDATE t SET vote = 'skip'")  # a word from before the shared verdicts
    assert verdict.put(db, "t", "a", "") == ("skip", 4)

    plain = sqlite3.connect(tmp_path / "a.db")
    with pytest.raises(ValueError):
        verdict.put(plain, "t", "a", "good")
    plain.close()
