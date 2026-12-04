"""The shared page: base layout, page macros, the time words and the pager."""

import datetime as dt
import re

import pytest
from fieldkit import design, pages

jinja2 = pytest.importorskip("jinja2")

SOURCE = (design.PATH / "fieldkit_page.html").read_text()
REFERENCE = (design.PATH / "reference.html").read_text()
DOC = (design.PATH.parent.parent / "DESIGN.md").read_text()
EVIL = '<script>"x"</script>'
NOW = dt.datetime(2026, 12, 4, 12, 0, tzinfo=dt.timezone.utc)
TABS = [("shelf", "Shelf", "/"), ("log", "Log", "/log")]


def environment(templates=None, **kw):
    env = jinja2.Environment(
        loader=jinja2.DictLoader(templates or {}),
        autoescape=jinja2.select_autoescape(),
    )
    pages.register(env, "toys", TABS, **kw)
    return env


ENV = environment()


def render(snippet, **ctx):
    source = '{% import "fieldkit_page.html" as p %}' + snippet
    return ENV.from_string(source).render(**ctx)


# One sample call for every macro. A macro added without a line here fails
# the first test.
SAMPLES = {
    "badge": '{{ p.badge(x, "ok") }}',
    "run_badge": '{{ p.run_badge("failed") }}',
    "status_line": '{{ p.status_line([("warn", x)]) }}',
    "run_status": "{{ p.run_status(none) }}",
    "when": "{{ p.when(x) }}",
    "empty": '{{ p.empty(x, x, x, "/add") }}',
    "failed": "{{ p.failed(x) }}",
    "stat": '{{ p.stat(x, x, "/rows", x) }}',
    "pager": '{{ p.pager(pg, "/runs", {"q": x}, x) }}',
    "filter_links": '{{ p.filter_links("/", {"q": x}, "s", [(x, x)], x, x) }}',
    "select": '{{ p.select("s", x, [(x, x)], x, x) }}',
    "text": '{{ p.text("q", x, x) }}',
    "check": '{{ p.check("c", x) }}',
    "textarea": '{{ p.textarea("n", x, x, help=x) }}',
    "buttons": '{{ p.buttons("/runs") }}',
    "notices": '{{ p.notices([("bad", x)]) }}',
}


def test_every_macro_has_a_sample():
    assert set(re.findall(r"macro (\w+)\(", SOURCE)) == set(SAMPLES)


@pytest.mark.parametrize("name", SAMPLES)
def test_each_macro_escapes_what_it_is_given(name):
    html = render(SAMPLES[name], x=EVIL, pg=pages.pager(2, 10, total=30))
    assert "<script>" not in html
    if name not in ("run_badge", "run_status", "buttons", "check", "when"):
        assert "&lt;script&gt;" in html or "%3Cscript%3E" in html


@pytest.mark.parametrize("name", SAMPLES)
def test_each_macro_is_shown_in_the_reference_and_documented(name):
    assert f"p.{name}(" in REFERENCE
    assert f"`{name}(" in DOC


def test_a_badge_takes_only_the_three_status_tones():
    ok = render('{{ p.badge("Great", "ok") }}')
    assert ok == '<span class="badge ok">Great</span>'
    odd = render('{{ p.badge("Odd", "x onclick") }}')
    assert odd == '<span class="badge">Odd</span>'


def test_a_badge_takes_an_escaped_hover_title_only_when_given():
    html = render('{{ p.badge("Failing", "bad", t) }}', t=EVIL)
    title = "&lt;script&gt;&#34;x&#34;&lt;/script&gt;"
    assert html == f'<span class="badge bad" title="{title}">Failing</span>'
    assert render('{{ p.badge("Plain", title="") }}') == '<span class="badge">Plain</span>'


def test_filter_links_keep_other_filters_and_mark_the_current_one():
    query = {"q": "a b", "state": "open", "page": "3", "empty": ""}
    choices = [("open", "Open"), ("closed", "Closed")]
    html = render('{{ p.filter_links("/prs", q, "state", c, "open") }}', q=query, c=choices)
    assert html == (
        '<p class="filter-links">\n'
        '  <a href="/prs?q=a+b">All</a>\n'
        '  <a href="/prs?q=a+b&amp;state=open" aria-current="true">Open</a>\n'
        '  <a href="/prs?q=a+b&amp;state=closed">Closed</a>\n'
        "</p>"
    )
    blank = render('{{ p.filter_links("/", {}, "n", [1, 2], blank="") }}')
    assert "All" not in blank and '<a href="/?n=1">1</a>' in blank
    plain = render('{{ p.filter_links("/", {"rp": "2"}, "n", [1], 1, "Any", "rp") }}')
    assert '<a href="/">Any</a>' in plain
    assert '<a href="/?n=1" aria-current="true">1</a>' in plain


def test_run_item_is_the_words_run_status_shows():
    last = {"status": "failed", "started": "2026-12-04 09:00:00", "finished": None}
    assert pages.run_item(last, now=NOW) == ("bad", "Last sweep 3 h ago: Failed")
    ok = {**last, "status": "success", "finished": "2026-12-04 11:00:00"}
    assert pages.run_item(ok, done="Read", now=NOW) == ("ok", "Read 1 h ago")
    assert pages.run_item(ok, True, doing="Reading") == ("", "Reading")
    assert pages.run_item(None) == ("warn", "No sweep yet")

    class Row:
        status, started, finished = "success", "2026-12-04 10:00:00", None

    assert pages.run_item(Row(), now=NOW) == ("ok", "Last sweep 2 h ago")


def test_run_status_takes_more_items_on_the_same_line():
    html = render('{{ p.run_status(none, extra=[("ok", "Mail sent")]) }}')
    assert html == (
        '<p class="status">\n'
        '  <span><i class="dot warn"></i>No sweep yet</span>\n'
        '  <span><i class="dot ok"></i>Mail sent</span>\n'
        "</p>"
    )


def test_the_pager_can_use_another_parameter_name():
    pg = pages.pager(2, 10, total=30)
    html = render('{{ p.pager(pg, "/r", {"page": "9"}, param="rp") }}', pg=pg)
    assert 'href="/r?page=9&amp;rp=3">Next</a>' in html and "rp=1" in html
    more = render('{{ p.pager(pg, "/r", param="rp") }}', pg=pages.pager(2, 10, more=True))
    assert 'href="/r?rp=1">Newer</a>' in more


def test_macros_start_with_no_blank_line():
    assert render('{{ p.notices([("ok", "a")]) }}').startswith("<p")
    more = render('{{ p.pager(pg, "/r") }}', pg=pages.pager(2, 10, more=True))
    assert more.startswith("<div")


def test_a_run_badge_uses_the_ledger_words():
    partial = render('{{ p.run_badge("partial") }}')
    assert partial == '<span class="badge warn">Partial</span>'
    own = render('{{ p.run_badge("skipped") }}')
    assert own == '<span class="badge">Skipped</span>'


def test_the_run_status_line_says_running_last_or_never():
    last = {"status": "partial", "started": "2026-12-04 09:00:00", "finished": None}
    running = render("{{ p.run_status(last, true) }}", last=last)
    assert '<i class="dot"></i>Sweeping now' in running
    done = render('{{ p.run_status(last, done="Checked") }}', last=last)
    assert re.search(r'dot warn"></i>Checked \d+ h ago: Partial', done)
    ok = render("{{ p.run_status(last) }}", last={**last, "status": "success"})
    assert re.search(r'dot ok"></i>Last sweep \d+ h ago</span>', ok)
    assert 'dot warn"></i>No sweep yet' in render("{{ p.run_status(none) }}")


def test_when_writes_a_local_time_that_does_not_break():
    env = environment(tz="Europe/London")
    tpl = env.from_string('{% import "fieldkit_page.html" as p %}{{ p.when(t) }}')
    assert tpl.render(t="2026-07-04 14:05:00") == (
        '<time class="when" datetime="2026-07-04T14:05:00+00:00">Sat 4 Jul 2026, 15:05</time>'
    )
    assert tpl.render(t=None) == "unknown"
    assert ".when {\n  white-space: nowrap;" in (design.PATH / "app.css").read_text()


def test_a_stat_links_only_when_given_a_path():
    assert render("{{ p.stat('Open', 3) }}").startswith('<div class="panel stat">')
    assert render("{{ p.stat('Open', 3, '/open') }}").startswith(
        '<a class="panel stat" href="/open">'
    )


def test_empty_draws_its_action_only_with_a_path():
    assert "btn" not in render('{{ p.empty("None", "Nothing here", "Add") }}')
    html = render('{{ p.empty("N", "", "Add", "/add") }}')
    assert '<a class="btn" href="/add">Add</a>' in html


BAD_LINKS = ["javascript:alert(1)", "//evil.test/x", "/\\evil.test", "x"]


@pytest.mark.parametrize("bad", BAD_LINKS)
def test_a_macro_refuses_a_link_that_is_not_a_page_or_web_address(bad):
    with pytest.raises(ValueError):
        render("{{ p.empty('N', '', 'Go', u) }}", u=bad)
    with pytest.raises(ValueError):
        render("{{ p.buttons(u) }}", u=bad)


def test_the_select_keeps_an_unknown_current_value_selected():
    html = render('{{ p.select("s", "Search", [(1, "One"), (2, "Two")], 7, "All") }}')
    assert '<option value="">All</option>' in html
    assert '<option value="7" selected>7</option>' in html
    known = render('{{ p.select("s", "Search", [(1, "One")], "1", "All") }}')
    assert '<option value="1" selected>One</option>' in known
    assert known.count("selected") == 1
    plain = render('{{ p.select("s", "Kind", ["a", "b"], "", "Any") }}')
    assert (
        '<option value="" selected>Any</option>' in plain
        and '<option value="b">b</option>' in plain
    )


def test_the_textarea_keeps_a_leading_newline_and_links_its_help():
    call = '{{ p.textarea("note", "Note", v, 6, "Shown on the card") }}'
    html = render(call, v="\nhi")
    assert 'rows="6"' in html and 'aria-describedby="fk-note-help"' in html
    assert ">\n\nhi</textarea>" in html and 'id="fk-note-help"' in html
    assert "aria-describedby" not in render('{{ p.textarea("n", "N") }}')


def test_buttons_say_apply_and_clear():
    apply = '<button class="btn primary" type="submit">Apply</button>'
    assert render("{{ p.buttons() }}") == apply
    both = render('{{ p.buttons("/runs") }}')
    assert both == apply + '<a class="btn" href="/runs">Clear</a>'


def test_a_check_and_a_text_field():
    assert " checked" in render('{{ p.check("c", "Tick", true) }}')
    assert " checked" not in render('{{ p.check("c", "Tick") }}')
    assert 'class="field grow"' in render('{{ p.text("q", "Search", grow=true) }}')


def test_notices_take_a_tone_and_a_bad_one_is_an_alert():
    items = [("ok", "Saved"), ("bad", "Failed"), ("odd", "?")]
    html = render("{{ p.notices(items) }}", items=items)
    assert '<p class="notice ok" role="status">Saved</p>' in html
    assert '<p class="notice bad" role="alert">Failed</p>' in html
    assert '<p class="notice" role="status">?</p>' in html


def test_the_numbered_pager_keeps_other_parameters_and_marks_the_ends():
    pg = pages.pager(1, 10, total=95)
    html = render(
        '{{ p.pager(pg, "/runs", q, "runs") }}',
        pg=pg,
        q={"search": "a b", "page": "1"},
    )
    assert "Showing 1 to 10 of 95 runs" in html
    assert '<span class="btn" aria-disabled="true">Previous</span>' in html
    assert 'href="/runs?search=a+b&amp;page=2">Next</a>' in html
    assert '<span class="btn num" aria-current="page">1</span>' in html
    assert '<span aria-hidden="true">…</span>' in html
    assert render('{{ p.pager(pg, "/r") }}', pg=pages.pager(1, 10, total=0)) == ""
    one = render('{{ p.pager(pg, "/r") }}', pg=pages.pager(1, 10, total=4))
    assert "Showing 1 to 4 of 4" in one and "<nav" not in one


def test_a_pager_with_no_total_reads_newer_and_older():
    html = render('{{ p.pager(pg, "/runs") }}', pg=pages.pager(2, 20, more=True))
    assert 'href="/runs?page=1">Newer</a>' in html
    assert 'href="/runs?page=3">Older</a>' in html
    last = render('{{ p.pager(pg, "/runs") }}', pg=pages.pager(2, 20))
    assert '<span class="btn" aria-disabled="true">Older</span>' in last
    assert render('{{ p.pager(pg, "/runs") }}', pg=pages.pager(1, 20)) == ""


@pytest.mark.parametrize(
    "page, pages_, window",
    [
        (1, 1, [1]),
        (1, 3, [1, 2, 3]),
        (5, 10, [1, None, 4, 5, 6, None, 10]),
        (10, 10, [1, None, 9, 10]),
        (2, 4, [1, 2, 3, 4]),
    ],
)
def test_the_page_window(page, pages_, window):
    assert pages.pager(page, 1, total=pages_).window == window


def test_the_pager_keeps_the_page_in_range_and_gives_the_offset():
    pg = pages.pager(9, 25, total=60)
    assert (pg.page, pg.pages, pg.offset, pg.first, pg.last) == (3, 3, 50, 51, 60)
    assert pages.pager(0, 25).page == 1 and pages.pager(-3, 25, total=0).page == 1
    assert not pages.pager(1, 25, total=25).has_next
    with pytest.raises(ValueError):
        pages.pager(1, 0)


def test_href_keeps_other_parameters_and_drops_empty_ones():
    query = {"a": "1", "b": "", "page": "4"}
    assert pages.href("/x", query, page=5) == "/x?a=1&page=5"
    assert pages.href("/x", {"a": "&"}) == "/x?a=%26"
    assert pages.href("/x") == "/x" and pages.href("/") == "/"
    assert pages.href("https://id.test/out") == "https://id.test/out"
    for bad in (
        "",
        "x",
        "//x",
        "/\\x",
        "javascript:x",
        "https:///x",
        "/a b",
        "data:,x",
    ):
        with pytest.raises(ValueError):
            pages.href(bad)


@pytest.mark.parametrize(
    "stamp, words",
    [
        (None, "never"),
        ("", "never"),
        ("not a time", "never"),
        ("2026-12-04 11:59:30", "just now"),
        ("2026-12-04 13:00:00", "just now"),
        ("2026-12-04 11:48:00", "12 min ago"),
        ("2026-12-04T07:00:00Z", "5 h ago"),
        ("2026-12-03T00:00:01+00:00", "35 h ago"),
        ("2026-12-03 00:00:00", "1 day ago"),
        (dt.datetime(2026, 12, 1, 12, 0), "3 days ago"),
        ("2026-12-04T13:00:00+02:00", "1 h ago"),
    ],
)
def test_ago(stamp, words):
    assert pages.ago(stamp, NOW) == words


def test_local_writes_one_wording_in_the_app_zone():
    assert pages.local("2026-12-04 14:05:00") == "Fri 4 Dec 2026, 14:05"
    summer = pages.local("2026-07-04T14:05:00Z", "Europe/London")
    assert summer == "Sat 4 Jul 2026, 15:05"
    assert pages.local(None) == "unknown"
    env = environment(tz="Europe/London")
    html = env.from_string("{{ t | local }}").render(t="2026-07-04 14:05:00")
    assert html.endswith("15:05")


BASE = {
    "page.html": '{% extends "fieldkit_base.html" %}{% block title %}Log{% endblock %}'
    '{% block action %}<form method="post" action="/sweep"></form>{% endblock %}'
    "{% block main %}<p>body</p>{% endblock %}",
    "bare.html": '{% extends "fieldkit_base.html" %}',
}


def test_the_base_page_carries_every_head_link_and_the_shell():
    html = (
        environment(BASE)
        .get_template("page.html")
        .render(nav="log", version="1.2", counts={"shelf": 0}, notices=[("ok", EVIL)])
    )
    for part in (
        '<html lang="en" data-app="toys">',
        "<title>Log · Toys</title>",
        '<meta name="darkreader-lock">',
        '<link rel="manifest" href="/design/icons/toys.webmanifest">',
        '<link rel="icon" href="/design/icons/toys-favicon.svg" type="image/svg+xml">',
        '<link rel="apple-touch-icon" href="/design/icons/toys.png">',
        'href="/design/app.css?v=1.2">',
        f'<meta name="theme-color" content="{design.token_hex("color-paper", True)}"',
        '<a href="/">Shelf <b class="num">0</b></a>',
        '<a href="/log" aria-current="page">Log</a>',
        '<form method="post" action="/sweep"></form>',
        '<p class="notice ok" role="status">&lt;script&gt;',
        "<p>body</p>",
        '<p class="foot">Toys <span class="num">1.2</span>',
    ):
        assert part in html, part
    assert "Sign out" not in html


def test_the_base_page_without_a_title_or_context():
    html = environment(BASE).get_template("bare.html").render()
    assert "<title>Toys</title>" in html and "aria-current" not in html
    assert '<main class="container">' in html


def test_the_base_page_signs_out_only_to_a_web_address():
    tpl = environment(BASE).get_template("bare.html")
    assert '<a href="https://id.test/out">Sign out</a>' in tpl.render(
        sign_out_url="https://id.test/out"
    )
    with pytest.raises(ValueError):
        tpl.render(sign_out_url="javascript:alert(1)")


def test_register_keeps_the_apps_own_templates_and_needs_escaping():
    env = environment({"mine.html": "mine"})
    assert env.get_template("mine.html").render() == "mine"
    assert env.get_template("fieldkit_page.html")
    with pytest.raises(ValueError):
        pages.register(jinja2.Environment(), "toys", TABS)
    escaping = jinja2.Environment(autoescape=True)
    with pytest.raises(KeyError):
        pages.register(escaping, "nosuchapp", TABS)
    with pytest.raises(ValueError):
        pages.register(escaping, "toys", [("x", "X", "//evil")])
    assert escaping.loader is None and "fk" not in escaping.globals


def test_every_identity_has_a_manifest_named_as_the_app():
    for key, identity in design.IDENTITIES.items():
        text = (design.PATH / "icons" / f"{key}.webmanifest").read_text()
        assert f'"name": "{identity["name"]}"' in text
        assert f"/design/icons/{key}.png" in text
