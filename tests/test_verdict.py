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
