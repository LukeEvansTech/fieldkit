"""The shared page: base layout, page macros, the time words and the pager."""

import datetime as dt
import re

import pytest
from fieldkit import design, pages
from markupsafe import Markup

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
    "error": "{{ p.error(x, x) }}",
    "day": "{{ p.day(x) }}",
    "page_head": "{{ p.page_head(x, 3, x) }}",
    "panel_head": "{{ p.panel_head(x, 3, x) }}",
    "crumbs": '{{ p.crumbs([(x, "/"), (x, "")]) }}',
    "group_row": "{{ p.group_row(x, 3, x, 4) }}",
    "count": "{{ p.count(3, x) }}",
    "chips": "{{ p.chips([x, (x, x)], 2) }}",
    "fold": "{% call p.fold(x, 3) %}{{ x }}{% endcall %}",
    "file": '{{ p.file("f", x, note=x) }}',
    "radios": '{{ p.radios("r", x, [(x, x)], x) }}',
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
    # macros named with a leading underscore are the file's own helpers, not exported
    assert set(re.findall(r"macro ([a-z]\w*)\(", SOURCE)) == set(SAMPLES)


@pytest.mark.parametrize("name", SAMPLES)
def test_each_macro_escapes_what_it_is_given(name):
    html = render(SAMPLES[name], x=EVIL, pg=pages.pager(2, 10, total=30))
    assert "<script>" not in html
    if name not in ("run_badge", "run_status", "buttons", "check", "when", "day"):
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


# What the apps asked for when they adopted the macros (0.15.0).


def test_a_select_draws_groups_and_keeps_an_unknown_value_selected():
    groups = [("Shops", [("a", "Alpha")]), ("Boards", ["b"])]
    html = render('{{ p.select("s", "Source", [], "b", "All", groups=g) }}', g=groups)
    assert '<optgroup label="Shops">\n    <option value="a">Alpha</option>\n    </optgroup>' in html
    assert '<option value="b" selected>b</option>' in html and html.count("selected") == 1
    lost = render('{{ p.select("s", "Source", [], "z", groups=g) }}', g=groups)
    assert '<option value="z" selected>z</option>' in lost


def test_a_field_with_help_or_an_error_is_described_by_them():
    html = render('{{ p.select("s", "Kind", ["a"], help="Pick one", error=e) }}', e=EVIL)
    assert html.startswith('<div class="field">\n  <label for="fk-s">Kind</label>')
    assert 'id="fk-s" aria-describedby="fk-s-help fk-s-error" aria-invalid="true"' in html
    assert '<small class="help" id="fk-s-help">Pick one</small>' in html
    assert '<small class="help bad" id="fk-s-error" role="alert">&lt;script&gt;' in html
    text = render('{{ p.text("q", "Q", error="Too long") }}')
    assert 'aria-describedby="fk-q-error" aria-invalid="true"' in text
    assert "fk-q-help" not in text


def test_a_field_label_can_be_hidden_and_the_control_named_or_tied_to_a_form():
    html = render('{{ p.select("s", "Kind", ["a"], label_hidden=true, form="f", aria_label="K") }}')
    assert html.startswith('<label class="field"><span class="visually-hidden">Kind</span>')
    assert '<select class="input" name="s" form="f" aria-label="K">' in html
    check = render('{{ p.check("c", "Tick", form="f", aria_label="Tick row 3") }}')
    assert 'value="1" form="f" aria-label="Tick row 3"> Tick</label>' in check


def test_a_text_field_writes_only_the_attributes_given():
    call = (
        '{{ p.text("n", "N", 5, "number", placeholder=x, autocomplete="off", inputmode="numeric",'
        ' min=0, max=10, maxlength=3, required=true, form="f", label_hidden=true) }}'
    )
    html = render(call, x=EVIL)
    assert (
        'value="5" placeholder="&lt;script&gt;&#34;x&#34;&lt;/script&gt;" autocomplete="off"'
        ' inputmode="numeric" min="0" max="10" maxlength="3" required form="f">'
    ) in html
    assert '<span class="visually-hidden">N</span>' in html
    assert render('{{ p.text("n", "N", min=none, required=false) }}').endswith(
        'value="">\n</label>'
    )


def test_a_textarea_takes_a_note_an_error_its_own_id_and_classes():
    call = (
        '{{ p.textarea("b", "Body", note="Markdown", id="body", placeholder="Say", maxlength=9,'
        ' required=true, error="Empty", cls="mono") }}'
    )
    html = render(call)
    assert '<label for="body">Body</label>' in html
    assert (
        '<textarea class="input mono" id="body" name="b" rows="4"'
        ' aria-describedby="body-help body-error" aria-invalid="true"'
        ' placeholder="Say" maxlength="9" required>'
    ) in html
    assert '<small class="help" id="body-help">Markdown</small>' in html
    assert 'id="body-error" role="alert">Empty</small>' in html
    hidden = render('{{ p.textarea("b", "Body", label_hidden=true) }}')
    assert '<label for="fk-b"><span class="visually-hidden">Body</span></label>' in hidden
    assert ".mono {" in (design.PATH / "app.css").read_text()


def test_a_file_field():
    html = render('{{ p.file("csv", "Searches", ".csv,text/csv", true) }}')
    assert html == (
        '<label class="field">Searches\n'
        '  <input class="input" type="file" name="csv" accept=".csv,text/csv" required>\n'
        "</label>"
    )
    noted = render('{{ p.file("csv", "Searches", note="One a line") }}')
    assert 'id="fk-csv" aria-describedby="fk-csv-help" type="file"' in noted


def test_radios_are_a_fieldset_with_the_current_one_checked():
    html = render('{{ p.radios("mode", "Mode", [("a", "Auto"), "manual"], "manual") }}')
    assert html.startswith('<fieldset class="field">\n  <legend>Mode</legend>')
    assert '<input type="radio" name="mode" value="a"> Auto</label>' in html
    assert 'value="manual" checked> manual</label>' in html
    assert html.count("checked") == 1


def test_a_page_head_and_a_count():
    assert render('{{ p.page_head("Deals", 57, "deal") }}') == (
        '<div class="page-head"><h2>Deals</h2><span class="muted num">57 deals</span></div>'
    )
    assert render('{{ p.page_head("Sweeps", 1) }}').endswith(
        '<span class="muted num">1</span></div>'
    )
    assert render('{{ p.page_head("Notes") }}') == '<div class="page-head"><h2>Notes</h2></div>'
    assert render('{{ p.count(1, "cel") }}') == "1 cel"
    assert render('{{ p.count(468, "cel") }}') == "468 cels"
    assert pages.count(2, "search", "searches") == "2 searches"


def test_empty_without_a_title_has_no_heading():
    html = render('{{ p.empty(text="Nothing matched.") }}')
    assert html == '<div class="state">\n  <p class="muted">Nothing matched.</p>\n</div>'


def test_failed_takes_its_own_sentence_and_one_action_and_error_is_the_same_panel():
    html = render('{{ p.failed("the runs", "Reddit refused.", "Try again", "/runs") }}')
    assert "<h3>Could not read the runs</h3>" in html and "Reddit refused." in html
    assert '<a class="btn" href="/runs">Try again</a>' in html and "database" not in html
    assert "database did not answer" in render('{{ p.failed("x", action="Go") }}')
    err = render('{{ p.error("Not found", "No such search.") }}')
    assert err == (
        '<div class="state error" role="alert">\n  <h3>Not found</h3>\n'
        '  <p class="muted">No such search.</p>\n</div>'
    )


def test_a_badge_can_carry_a_small_note():
    html = render('{{ p.badge("Steal", "ok", note=n) }}', n=EVIL)
    assert html.startswith('<span class="badge ok">Steal <small class="muted">&lt;script&gt;')


def test_an_app_can_word_its_own_run_states_and_override_the_tone():
    states = {"skipped": ("Skipped", "warn")}
    html = render('{{ p.run_badge("skipped", s) }}', s=states)
    assert html == '<span class="badge warn">Skipped</span>'
    assert render('{{ p.run_badge("failed", s) }}', s=states) == (
        '<span class="badge bad">Failed</span>'
    )
    last = {"status": "skipped", "started": "2026-12-04 09:00:00", "finished": None}
    assert pages.run_item(last, now=NOW, states=states) == ("warn", "Last sweep 3 h ago: Skipped")
    ok = {**last, "status": "success"}
    assert pages.run_item(ok, now=NOW, tone="warn") == ("warn", "Last sweep 3 h ago")


def test_markup_passes_through_notices_and_the_status_line_and_text_is_escaped():
    link = Markup('Saved. <a href="/x">Open it</a>')
    html = render("{{ p.notices([('ok', m), ('bad', s)]) }}", m=link, s="<a>no</a>")
    assert '<a href="/x">Open it</a>' in html and "&lt;a&gt;no&lt;/a&gt;" in html
    line = render("{{ p.status_line([('ok', m), ('', s)]) }}", m=link, s="<a>no</a>")
    assert '<a href="/x">Open it</a>' in line and "&lt;a&gt;no&lt;/a&gt;" in line


def test_filter_links_can_be_named():
    html = render('{{ p.filter_links("/", {}, "s", ["a"], label="State") }}')
    assert html.startswith('<p class="filter-links" role="group" aria-label="State">')


def test_day_writes_a_date_with_no_time_in_the_app_zone():
    env = environment(tz="Europe/London")
    tpl = env.from_string('{% import "fieldkit_page.html" as p %}{{ p.day(t) }}')
    assert tpl.render(t="2026-07-04 23:30:00") == (
        '<time class="when" datetime="2026-07-05">Sun 5 Jul 2026</time>'
    )
    assert tpl.render(t=dt.date(2026, 12, 4)) == (
        '<time class="when" datetime="2026-12-04">Fri 4 Dec 2026</time>'
    )
    assert tpl.render(t="2026-12-04").endswith(">Fri 4 Dec 2026</time>")
    assert tpl.render(t=None) == "unknown" and tpl.render(t="nope") == "unknown"
    assert pages.day(dt.datetime(2026, 12, 4, 23, 30), "America/New_York") == "Fri 4 Dec 2026"
    assert pages.day("2026-12-04", "Pacific/Kiritimati") == "Fri 4 Dec 2026"


def test_when_can_read_relative_with_the_full_time_on_hover():
    stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).replace(microsecond=0)
    html = render("{{ p.when(t, relative=true) }}", t=stamp)
    assert html == (
        f'<time class="when" datetime="{stamp.isoformat()}"'
        f' title="{pages.local(stamp)}">2 h ago</time>'
    )
    assert render("{{ p.when(none, true) }}") == "unknown"


def test_a_page_can_carry_its_own_tabs():
    tpl = environment(BASE).get_template("bare.html")
    html = tpl.render(tabs=[("exam", "Exam", "/exam/3")], nav="exam")
    assert '<a href="/exam/3" aria-current="page">Exam</a>' in html and "Shelf" not in html
    assert '<a href="/">Shelf</a>' in tpl.render()
    with pytest.raises(ValueError):
        tpl.render(tabs=[("x", "X", "javascript:alert(1)")])


def test_buttons_keep_their_words_on_one_line():
    css = (design.PATH / "app.css").read_text()
    rule = css.split("\n.btn {\n", 1)[1].split("}", 1)[0]
    assert "white-space: nowrap;" in rule


# What the apps still wrote by hand after 0.15.0.


def test_error_takes_one_action():
    html = render('{{ p.error("Not saved", "Try again.", "Back", "/searches") }}')
    assert html == (
        '<div class="state error" role="alert">\n  <h3>Not saved</h3>\n'
        '  <p class="muted">Try again.</p>\n  <a class="btn" href="/searches">Back</a>\n</div>'
    )


def test_a_panel_head_carries_its_count():
    assert render('{{ p.panel_head("Photos", 2, "photo") }}') == (
        '<header><h2>Photos</h2><span class="muted num">2 photos</span></header>'
    )
    assert render('{{ p.panel_head("Photos", 0) }}').endswith(
        '<span class="muted num">0</span></header>'
    )
    assert render('{{ p.panel_head("Notes") }}') == "<header><h2>Notes</h2></header>"


def test_a_page_head_reads_some_of_a_total_and_takes_actions():
    assert render('{{ p.page_head("Deals", 3, "deal", 16) }}') == (
        '<div class="page-head"><h2>Deals</h2><span class="muted num">3 of 16 deals</span></div>'
    )
    assert render('{{ p.page_head("Runs", 3, total=16) }}').endswith(
        '<span class="muted num">3 of 16</span></div>'
    )
    html = render(
        '{% call p.page_head("Deals", 57, "deal") %}<a class="btn" href="/add">Add</a>{% endcall %}'
    )
    assert html == (
        '<div class="page-head"><h2>Deals</h2><div class="acts">'
        '<span class="muted num">57 deals</span><a class="btn" href="/add">Add</a></div></div>'
    )


def test_a_run_badge_takes_a_tone():
    assert render('{{ p.run_badge("success", tone="warn") }}') == (
        '<span class="badge warn">Succeeded</span>'
    )
    states = {"skipped": ("Skipped", "warn")}
    assert render('{{ p.run_badge("skipped", s, "bad") }}', s=states) == (
        '<span class="badge bad">Skipped</span>'
    )


def test_a_text_field_takes_help_a_datalist_and_a_name():
    html = render(
        '{{ p.text("q", "Q", help="Words", error="Too long", list="seen", aria_label="Q") }}'
    )
    assert 'id="fk-q" aria-describedby="fk-q-help fk-q-error" aria-invalid="true"' in html
    assert 'value="" list="seen" aria-label="Q">' in html
    assert '<small class="help" id="fk-q-help">Words</small>' in html


def test_a_check_takes_a_help_line():
    html = render('{{ p.check("c", "Tick", help=h) }}', h=EVIL)
    assert html == (
        '<div class="field"><label class="check"><input type="checkbox" name="c"\n'
        '  value="1" aria-describedby="fk-c-help"> Tick</label>\n'
        '  <small class="help" id="fk-c-help">&lt;script&gt;&#34;x&#34;&lt;/script&gt;</small>\n</div>'
    )


def test_a_textarea_can_be_read_only_and_set_spelling_and_autocomplete():
    html = render('{{ p.textarea("b", "B", readonly=true, spellcheck=false, autocomplete="off") }}')
    assert 'rows="4" readonly autocomplete="off" spellcheck="false">' in html
    assert 'spellcheck="true"' in render('{{ p.textarea("b", "B", spellcheck=true) }}')
    assert "spellcheck" not in render('{{ p.textarea("b", "B") }}')


def test_radios_take_classes_and_the_sheet_draws_boxed_rows():
    html = render('{{ p.radios("m", "Mode", ["a"], cls="radios boxed") }}')
    assert html.startswith('<fieldset class="field radios boxed">')
    assert ".radios.boxed .check {" in (design.PATH / "app.css").read_text()


def test_empty_takes_a_body_under_its_text():
    html = render(
        '{% call p.empty("None", "Add one.") %}<button class="btn">Add</button>{% endcall %}'
    )
    assert html == (
        '<div class="state">\n  <h3>None</h3>\n  <p class="muted">Add one.</p>\n'
        '  <button class="btn">Add</button>\n</div>'
    )


def test_buttons_take_their_word():
    assert render('{{ p.buttons(label="Save") }}') == (
        '<button class="btn primary" type="submit">Save</button>'
    )


def test_a_count_can_separate_thousands():
    assert render('{{ p.count(1234, "title", sep=true) }}') == "1,234 titles"
    assert pages.count(1, "title", sep=True) == "1 title"
    assert pages.count(1234567, "search", "searches", True) == "1,234,567 searches"
    assert pages.count(1234, "title") == "1234 titles"


def test_day_can_print_text_that_is_not_a_date_as_written():
    assert render('{{ p.day(" Jan 2026 ", true) }}') == "Jan 2026"
    assert render("{{ p.day(t, true) }}", t=EVIL) == "&lt;script&gt;&#34;x&#34;&lt;/script&gt;"
    assert render('{{ p.day("Jan 2026") }}') == "unknown"
    assert render("{{ p.day(none, true) }}") == "unknown"
    assert pages.day("Jan 2026", as_written=True) == "Jan 2026"
    assert pages.day("  ", as_written=True) == "unknown"
    assert pages.day("2026-12-04", as_written=True) == "Fri 4 Dec 2026"


@pytest.mark.parametrize(
    "stamp, words",
    [
        (None, "never"),
        ("not a time", "never"),
        ("2026-12-04 11:00:00", "now"),
        ("2026-12-04 12:00:30", "now"),
        ("2026-12-04 12:12:00", "in 12 min"),
        ("2026-12-04T17:00:00Z", "in 5 h"),
        ("2026-12-05T23:59:59+00:00", "in 35 h"),
        ("2026-12-06 00:00:00", "in 1 day"),
        (dt.datetime(2026, 12, 7, 12, 0), "in 3 days"),
    ],
)
def test_until(stamp, words):
    assert pages.until(stamp, NOW) == words


def test_until_is_a_filter():
    soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3, minutes=1)
    assert ENV.from_string("{{ t | until }}").render(t=soon) == "in 3 h"


def test_the_top_bar_takes_several_controls():
    page = (
        '{% extends "fieldkit_base.html" %}{% block action %}<div class="acts">'
        '<a class="btn" href="/a">A</a><a class="btn" href="/b">B</a></div>{% endblock %}'
    )
    html = environment({"two.html": page}).get_template("two.html").render()
    assert (
        '<div class="acts"><a class="btn" href="/a">A</a><a class="btn" href="/b">B</a></div>\n  </header>'
        in html
    )


def test_a_form_table_gives_every_cell_the_row_on_a_phone():
    css = (design.PATH / "app.css").read_text()
    phone = css.split("@media (width <= 40rem) {\n  thead {", 1)[1].split("\n}\n", 1)[0]
    assert ".form-table td {\n    grid-column: 1 / -1;" in phone


# What the apps still wrote by hand after 0.16.0.


def test_a_page_head_can_be_the_pages_h1_with_a_sub_line_and_crumbs():
    assert render('{{ p.page_head("Role", level=1) }}') == (
        '<div class="page-head"><h1>Role</h1></div>'
    )
    html = render(
        '{{ p.page_head("Role", level=1, sub=s, crumbs=[("Roles", "/roles"), (s, "")]) }}', s=EVIL
    )
    bad = "&lt;script&gt;&#34;x&#34;&lt;/script&gt;"
    assert html == (
        '<div class="page-head"><div class="page-title">'
        '<nav class="crumbs" aria-label="Breadcrumb"><ol><li><a href="/roles">Roles</a></li>'
        f'<li><span aria-current="page">{bad}</span></li></ol></nav>'
        f'<h1>Role</h1><p class="sub muted">{bad}</p></div></div>'
    )
    assert render('{{ p.page_head("Role", sub="£600 a day · London") }}') == (
        '<div class="page-head"><div class="page-title"><h2>Role</h2>'
        '<p class="sub muted">£600 a day · London</p></div></div>'
    )


def test_a_page_head_takes_a_plural_and_separators():
    assert render(
        '{{ p.page_head("Searches", 1234, "search", 5678, plural="searches", sep=true) }}'
    ) == (
        '<div class="page-head"><h2>Searches</h2>'
        '<span class="muted num">1,234 of 5,678 searches</span></div>'
    )
    assert render('{{ p.page_head("Rows", 1234, sep=true) }}').endswith(
        '<span class="muted num">1,234</span></div>'
    )
    assert render('{{ p.page_head("Rows", 1234, total=5678, sep=true) }}').endswith(
        '<span class="muted num">1,234 of 5,678</span></div>'
    )


def test_a_panel_head_takes_an_id_a_lead_and_actions():
    html = render(
        '{% call p.panel_head("Matches", 1234, "match", "matches", true, "m", "Newest first.") %}'
        '<a class="btn" href="/all">All</a>{% endcall %}'
    )
    assert html == (
        '<header><h2 id="m">Matches</h2><div class="acts">'
        '<span class="muted num">1,234 matches</span><a class="btn" href="/all">All</a></div>'
        '<p class="lead muted">Newest first.</p></header>'
    )
    assert render('{{ p.panel_head("Notes", lead="Kept.") }}') == (
        '<header><h2>Notes</h2><p class="lead muted">Kept.</p></header>'
    )
    css = (design.PATH / "app.css").read_text()
    assert ".panel > header > .lead {\n  flex-basis: 100%;" in css


def test_crumbs_link_every_step_but_the_page_itself():
    html = render('{{ p.crumbs([("Home", "/"), ("Roles", "/roles?b=1"), ("Role", "")]) }}')
    assert html == (
        '<nav class="crumbs" aria-label="Breadcrumb"><ol><li><a href="/">Home</a></li>'
        '<li><a href="/roles?b=1">Roles</a></li><li><span aria-current="page">Role</span></li>'
        "</ol></nav>"
    )
    with pytest.raises(ValueError):
        render('{{ p.crumbs([("Away", "//elsewhere")]) }}')


def test_a_group_row_heads_its_rows_and_spans_the_row_on_a_phone():
    assert render('{{ p.group_row("Ending soon", 3, "deal", 5) }}') == (
        '<tr><th colspan="5" scope="rowgroup">Ending soon <span class="muted num">3 deals</span>'
        "</th></tr>"
    )
    assert render('{{ p.group_row("No set") }}') == (
        '<tr><th colspan="1" scope="rowgroup">No set</th></tr>'
    )
    html = render(
        '{% call p.group_row("Base", 2, "card", 6) %}<button class="btn">Move</button>{% endcall %}'
    )
    assert html == (
        '<tr><th colspan="6" scope="rowgroup"><span class="row">Base '
        '<span class="muted num">2 cards</span><button class="btn">Move</button></span></th></tr>'
    )
    css = (design.PATH / "app.css").read_text()
    phone = css.split("@media (width <= 40rem) {\n  thead {", 1)[1].split("\n}\n", 1)[0]
    assert 'th[scope="rowgroup"] {\n    grid-column: 1 / -1;' in phone


def test_a_text_field_sets_spelling_only_when_asked():
    assert 'name="q"\n    value="" spellcheck="false">' in render(
        '{{ p.text("q", "Q", spellcheck=false) }}'
    )
    assert 'spellcheck="true"' in render('{{ p.text("q", "Q", spellcheck=true) }}')
    assert "spellcheck" not in render('{{ p.text("q", "Q") }}')


def test_a_count_with_no_noun_is_the_number():
    assert render("{{ p.count(1234, sep=true) }}") == "1,234"
    assert render("{{ p.count(1234) }}") == "1234"
    assert pages.count(1234567, sep=True) == "1,234,567"
    assert pages.count(0) == "0"


@pytest.mark.parametrize(
    "seconds, words, clock",
    [
        (None, "unknown", "unknown"),
        (-1, "unknown", "unknown"),
        ("12", "unknown", "unknown"),
        (True, "unknown", "unknown"),
        (float("nan"), "unknown", "unknown"),
        (0, "0 s", "0:00"),
        (45.9, "45 s", "0:45"),
        (60, "1 min", "1:00"),
        (187, "3 min", "3:07"),
        (960, "16 min", "16:00"),
        (3600, "1 h", "1:00:00"),
        (3723, "1 h 2 min", "1:02:03"),
        (7500, "2 h 5 min", "2:05:00"),
        (40 * 3600, "40 h", "40:00:00"),
    ],
)
def test_duration(seconds, words, clock):
    assert pages.duration(seconds) == words
    assert pages.duration(seconds, clock=True) == clock


def test_duration_is_a_filter():
    assert ENV.from_string("{{ s | duration }} {{ s | duration(clock=true) }}").render(s=7500) == (
        "2 h 5 min 2:05:00"
    )


def test_the_fk_day_global_takes_as_written():
    page = '{% extends "fieldkit_base.html" %}{% block title %}{{ fk.day(d, true) }}{% endblock %}'
    html = environment({"d.html": page}).get_template("d.html").render(d="Jan 2026")
    assert "<title>Jan 2026 · Toys</title>" in html
    assert ENV.from_string("{{ fk.day(d) }}").render(d="Jan 2026") == "unknown"
    assert ENV.from_string("{{ fk.day(d, as_written=true) }}").render(d="2026-12-04") == (
        "Fri 4 Dec 2026"
    )


def test_when_can_read_a_future_time_as_until():
    soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3, minutes=1)
    html = render("{{ p.when(t, true, true) }}", t=soon)
    assert html.startswith('<time class="when" datetime="') and html.endswith(">in 3 h</time>")
    assert render("{{ p.when(t, true) }}", t=soon).endswith(">just now</time>")
    assert render("{{ p.when(none, true, true) }}") == "unknown"


# What the apps still wrote by hand after 0.17.0.

PHONE = (design.PATH / "app.css").read_text().split("@media (width <= 40rem) {\n  thead {", 1)[1]


def test_a_group_row_takes_an_id():
    assert render('{{ p.group_row("Base", 2, "card", 3, id="base") }}') == (
        '<tr id="base"><th colspan="3" scope="rowgroup">Base <span class="muted num">2 cards</span>'
        "</th></tr>"
    )


def test_a_panel_head_takes_a_level_from_two_to_four():
    assert render('{{ p.panel_head("Notes", level=3, id="n") }}') == (
        '<header><h3 id="n">Notes</h3></header>'
    )
    assert render('{{ p.panel_head("Notes", level=9) }}') == "<header><h4>Notes</h4></header>"
    assert render('{{ p.panel_head("Notes", level=1) }}') == "<header><h2>Notes</h2></header>"
    assert render('{{ p.panel_head("Notes", level="x") }}') == "<header><h2>Notes</h2></header>"


def test_a_page_head_can_wrap_carry_a_note_and_a_sub_line_in_another_language():
    html = render(
        '{% call p.page_head("Long title", 3, wrap=true, note=n, sub="Kaze no Tani", sub_lang="ja") %}'
        '<a class="btn" href="/a">A</a>{% endcall %}',
        n=EVIL,
    )
    assert html == (
        '<div class="page-head wrap"><div class="page-title"><h2>Long title</h2>'
        '<p class="sub muted" lang="ja">Kaze no Tani</p></div><div class="acts">'
        '<span class="muted num">3</span><a class="btn" href="/a">A</a></div>'
        '<p class="note muted">&lt;script&gt;&#34;x&#34;&lt;/script&gt;</p></div>'
    )
    css = (design.PATH / "app.css").read_text()
    assert ".page-head.wrap > :first-child {" in css and ".page-head > .note {" in css


def test_a_count_can_say_what_is_missing():
    assert render('{{ p.count(none, "cel", missing="not counted") }}') == "not counted"
    assert render('{{ p.count(0, "cel", missing="not counted") }}') == "0 cels"
    assert render('{{ p.count(n, "cel") }}', n=None) == pages.count(None, "cel")


def test_chips_take_titles_and_say_how_many_more():
    html = render('{{ p.chips(["Kirby", ("Mario", "Super Mario Bros."), 3], 4) }}')
    assert html == (
        '<ul class="chips">\n  <li><span class="chip">Kirby</span></li>\n'
        '  <li><span class="chip" title="Super Mario Bros.">Mario</span></li>\n'
        '  <li><span class="chip">3</span></li>\n'
        '  <li class="more muted">+4 more</li>\n</ul>'
    )
    assert "more" not in render('{{ p.chips(["a"]) }}')
    assert "more" not in render('{{ p.chips(["a"], "x") }}')


def test_a_fold_opens_its_body_under_a_summary():
    html = render('{% call p.fold("Rejected", 12) %}<p>rows</p>{% endcall %}')
    assert html == (
        '<details class="fold">\n  <summary>Rejected<span class="muted num">12</span></summary>\n'
        '  <div class="body"><p>rows</p></div>\n</details>'
    )
    assert "<summary>More</summary>" in render('{{ p.fold("More") }}')


def test_a_cell_of_buttons_takes_the_whole_row_on_a_phone_only():
    phone = PHONE.split("\n}\n", 1)[0]
    assert "td:has(> .acts) {\n    grid-column: 1 / -1;" in phone
    css = (design.PATH / "app.css").read_text()
    assert css.count("td:has(> .acts)") == 1


@pytest.mark.parametrize(
    "length, words",
    [
        (45, "45 s"),
        (60, "1 min"),
        (965, "16 min 5 s"),
        (3600, "1 h"),
        (3605, "1 h 5 s"),
        (3723, "1 h 2 min 3 s"),
        (None, "unknown"),
    ],
)
def test_duration_can_keep_the_seconds(length, words):
    assert pages.duration(length, seconds=True) == words
    assert ENV.from_string("{{ s | duration(seconds=true) }}").render(s=length) == words


# What the apps still wrote by hand after 0.18.0.


def test_a_count_can_print_nothing_for_a_missing_number():
    assert render('{{ p.count(none, "cel", missing="") }}') == ""
    assert render('{{ p.count(0, "cel", missing="") }}') == "0 cels"


def test_chips_take_mappings_with_a_link_and_a_count():
    html = render(
        "{{ p.chips(items) }}",
        items=[
            {"text": "Art", "href": "/saved?c=art", "count": 1234},
            {"text": EVIL},
            {"text": "Games", "count": 0},
            "Plain",
        ],
    )
    assert html == (
        '<ul class="chips">\n  <li><a class="chip" href="/saved?c=art">Art '
        '<span class="muted num">1,234</span></a></li>\n'
        '  <li><span class="chip">&lt;script&gt;&#34;x&#34;&lt;/script&gt;</span></li>\n'
        '  <li><span class="chip">Games <span class="muted num">0</span></span></li>\n'
        '  <li><span class="chip">Plain</span></li>\n</ul>'
    )
    with pytest.raises(ValueError):
        render("{{ p.chips([{'text': 'x', 'href': '//elsewhere'}]) }}")
    assert "a.chip:hover {" in (design.PATH / "app.css").read_text()


def test_a_fold_can_start_open_and_carry_a_badge():
    html = render('{% call p.fold("Answer", 2, open=true, badge="Sent", tone="ok") %}x{% endcall %}')
    assert html == (
        '<details class="fold" open>\n  <summary>Answer<span class="badge ok">Sent</span>'
        '<span class="muted num">2</span></summary>\n  <div class="body">x</div>\n</details>'
    )
    assert render('{{ p.fold("A", badge=b) }}', b=EVIL).count("&lt;script&gt;") == 1


@pytest.mark.parametrize("length", [None, -1, "x"])
def test_duration_can_say_what_is_missing(length):
    assert pages.duration(length) == "unknown"
    assert pages.duration(length, missing="") == ""
    assert ENV.from_string('{{ s | duration(missing="–") }}').render(s=length) == "–"
