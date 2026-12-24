"""Page pieces the apps still wrote by hand after 0.19.0."""

import pytest
from fieldkit import design, pages

jinja2 = pytest.importorskip("jinja2")

EVIL = '<script>"x"</script>'
ENV = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=jinja2.select_autoescape())
pages.register(ENV, "okimono", [("shelf", "Shelf", "/")])


def render(snippet, **ctx):
    return ENV.from_string('{% import "fieldkit_page.html" as p %}' + snippet).render(**ctx)


@pytest.mark.parametrize(
    ("cron", "words"),
    [
        ("*/15 * * * *", "every 15 minutes"),
        ("*/1 * * * *", "every minute"),
        ("0 * * * *", "every hour"),
        ("0 */1 * * *", "every hour"),
        ("0 */6 * * *", "every 6 hours"),
        ("23 */6 * * *", "every 6 hours at 23 minutes past"),
        ("1 */2 * * *", "every 2 hours at 1 minute past"),
        ("30 */1 * * *", "every hour at 30 minutes past"),
        ("0 7 * * *", "daily at 07:00"),
        ("30 5 * * *", "daily at 05:30"),
        ("5 19,7 * * *", "daily at 07:05 and 19:05"),
        ("0 2,8,14,20 * * *", "daily at 02:00, 08:00, 14:00 and 20:00"),
        # Anything else is shown as written.
        ("23 */5 * * *", "23 */5 * * *"),  # not every 5 hours: 20:23, then 00:23
        ("0 */7 * * *", "0 */7 * * *"),
        ("*/7 * * * *", "*/7 * * * *"),  # :56, then :00
        ("5 * * * *", "5 * * * *"),
        ("0 8 * * 1-5", "0 8 * * 1-5"),
        ("0 8-18 * * *", "0 8-18 * * *"),
        ("*/0 * * * *", "*/0 * * * *"),
        ("0 */0 * * *", "0 */0 * * *"),
        ("60 7 * * *", "60 7 * * *"),
        ("0 24 * * *", "0 24 * * *"),
        ("@daily", "@daily"),
        ("", ""),
    ],
)
def test_schedule_words(cron, words):
    assert pages.schedule_words(cron) == words


def test_schedule_words_names_the_zone_after_a_daily_time_only():
    assert pages.schedule_words("0 10 * * *", "Europe/London") == "daily at 10:00 Europe/London"
    assert pages.schedule_words("*/15 * * * *", "Europe/London") == "every 15 minutes"
    assert pages.schedule_words("23 */6 * * *", "Europe/London") == (
        "every 6 hours at 23 minutes past"
    )
    assert pages.schedule_words(None) == ""
    assert pages.schedule_words(15) == "15"


def test_schedule_words_is_a_filter_and_escapes():
    assert ENV.from_string("{{ c | schedule_words('UTC') }}").render(c="0 7 * * *") == (
        "daily at 07:00 UTC"
    )
    assert ENV.from_string("{{ c | schedule_words }}").render(c=EVIL) == (
        "&lt;script&gt;&#34;x&#34;&lt;/script&gt;"
    )


def test_a_fold_can_be_a_button():
    html = render(
        '{% call p.fold("Bad", button=true, pressed=true, aria_label=a) %}x{% endcall %}', a=EVIL
    )
    assert html == (
        '<details class="fold-btn">\n  <summary class="btn on" aria-label="'
        '&lt;script&gt;&#34;x&#34;&lt;/script&gt;">Bad</summary>\n'
        '  <div class="body">x</div>\n</details>'
    )
    assert render('{{ p.fold("Bad", button=true, open=true) }}').startswith(
        '<details class="fold-btn" open>\n  <summary class="btn">Bad</summary>'
    )
    css = (design.PATH / "app.css").read_text()
    assert (
        ".fold-btn > summary.on,\n.btn[aria-pressed" in css
    )  # chosen: filled, as a pressed button


def test_a_rating_is_one_form_whose_buttons_say_what_is_on_record():
    reasons = [("far", "Too far"), ("rate", "Rate too low")]
    html = render(
        '{{ p.rating("/roles/7/verdict", "bad", r, ["far"], thumbs=false, fields={"return": x}) }}',
        r=reasons,
        x=EVIL,
    )
    assert '<form class="rating" method="post" action="/roles/7/verdict">' in html
    assert '<input type="hidden" name="return" value="&lt;script&gt;' in html
    assert 'value="good" aria-pressed="false">Good</button>' in html
    assert 'value="maybe"' not in html
    assert (
        '<summary class="btn on" aria-label="Rated bad: Too far. Change the reasons">'
        "Bad: Too far</summary>" in html
    )
    assert 'value="bad:far" aria-pressed="true">Too far</button>' in html
    assert 'value="bad:rate" aria-pressed="false">Rate too low</button>' in html
    # reasons from a filter are read once and still drawn
    lazy = render('{{ p.rating("/v", "", r | map("upper")) }}', r=["far"])
    assert 'value="bad:FAR"' in lazy
    # reasons kept from a rating that is no longer bad are not drawn as chosen
    good = render('{{ p.rating("/v", "good", ["far"], ["far"], maybe=true, thumbs=false) }}')
    assert (
        'value="good" aria-pressed="true"' in good and 'value="maybe" aria-pressed="false"' in good
    )
    assert '<summary class="btn" aria-label="Rate bad, with a reason">Bad</summary>' in good
    assert 'value="bad:far" aria-pressed="false">far</button>' in good
    # only the choices an app names post the form itself from a live list
    marked = render('{{ p.rating("/v", "good", maybe=true, plain=["good", "bad"]) }}')
    assert marked.count(" data-plain") == 2 and 'value="maybe" aria-pressed' in marked
    assert 'value="good" data-plain' in marked and 'value="bad" data-plain' in marked
    assert "data-plain" not in good


def test_a_plain_fold_is_unchanged():
    assert render('{% call p.fold("Rejected", 12) %}x{% endcall %}') == (
        '<details class="fold">\n  <summary>Rejected<span class="muted num">12</span></summary>\n'
        '  <div class="body">x</div>\n</details>'
    )


def _request(path, accept):
    return type("R", (), {"headers": {"accept": accept}, "scope": {"path": path}})()


def test_the_page_can_answer_any_client(tmp_path):
    templating = pytest.importorskip("fastapi.templating")
    from starlette.exceptions import HTTPException  # pylint: disable=import-outside-toplevel

    tpl = templating.Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("shelf", "Shelf", "/")])
    exc = HTTPException(404)
    json_client = _request("/roles/x", "application/json")
    assert pages.not_found_page(json_client, exc, tpl) is None
    got = pages.not_found_page(json_client, exc, tpl, any_client=True)
    assert got.status_code == 404
    assert "Page not found" in got.body.decode()
    for path in ("/api/v1/x", "/health", "/metrics", "/design/app.css", "/static/x"):
        assert pages.not_found_page(_request(path, "*/*"), exc, tpl, any_client=True) is None
    assert pages.not_found_page(json_client, HTTPException(403), tpl, any_client=True) is None


def test_a_rating_with_thumbs_draws_icons_and_names_them():
    html = render('{{ p.rating("/v", "bad", [("far", "Too <far>")], ["far"], thumbs=true) }}')
    assert 'value="good" aria-pressed="false" aria-label="Good"><svg class="ico"' in html
    assert ">Good<" not in html and ">Bad" not in html
    assert 'aria-label="Bad: Too &lt;far&gt;. Change the reasons">' in html
    assert 'transform="rotate(180 12 12)"' in html and "</svg> Too &lt;far&gt;</summary>" in html
    none = render('{{ p.rating("/v", "", ["far"]) }}')  # thumbs are what a rating draws unless told
    assert '<summary class="btn" aria-label="Bad, with a reason"><svg' in none
    assert "summary.on .ico" in (design.PATH / "app.css").read_text()
