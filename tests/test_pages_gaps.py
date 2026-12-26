"""Page pieces the apps still wrote by hand after 0.18.0."""

import re

import pytest
from fieldkit import design, pages

jinja2 = pytest.importorskip("jinja2")

EVIL = '<script>"x"</script>'
ENV = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=jinja2.select_autoescape())
pages.register(ENV, "okimono", [("shelf", "Shelf", "/")])


def render(snippet, **ctx):
    return ENV.from_string('{% import "fieldkit_page.html" as p %}' + snippet).render(**ctx)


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
    html = render(
        '{% call p.fold("Answer", 2, open=true, badge="Sent", tone="ok") %}x{% endcall %}'
    )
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


def test_a_button_names_its_form_its_path_and_its_question():
    html = render(
        '{{ p.button("Delete", "danger", form="f1", formaction="/x", confirm=evil) }}', evil=EVIL
    )
    assert 'class="btn danger" type="submit" form="f1" formaction="/x"' in html
    assert "data-confirm=" in html and "<script>" not in html
    assert render('{{ p.button("Save") }}') == '<button class="btn" type="submit">Save</button>'
    named = render('{{ p.button("X", aria_label="Remove", title="Remove it", novalidate=true) }}')
    assert 'aria-label="Remove" title="Remove it" formnovalidate>' in named
    assert 'aria-pressed="true"' in render('{{ p.button("Want it", pressed=true) }}')
    assert 'aria-pressed="false"' in render('{{ p.button("Want it", pressed=false) }}')
    assert "aria-pressed" not in render('{{ p.button("Want it") }}')
    copy = render("{{ p.copy(evil) }}", evil=EVIL)
    assert 'type="button" data-copy="' in copy and "<script>" not in copy and ">Copy<" in copy
    assert 'class="btn primary"' in render('{{ p.copy("a", kind="primary") }}')
    js = (design.PATH / "app.js").read_text()
    assert "dataset.confirm" in js and "clipboard.writeText" in js and "execCommand" in js


def test_a_field_takes_its_own_id_so_one_page_can_hold_the_form_twice():
    html = render('{{ p.text("url", "Address", help="h", id="url-7") }}')
    assert 'for="url-7"' in html and 'id="url-7"' in html and 'id="url-7-help"' in html
    assert 'id="fk-url"' in render('{{ p.text("url", "Address", help="h") }}')
    assert 'id="url-7"' in render('{{ p.text("url", "Address", id="url-7") }}')  # with no help too
    assert "id=" not in render('{{ p.text("url", "Address") }}')
    assert 'id="tag-7"' in render('{{ p.select("tag", "Tag", ["a"], help="h", id="tag-7") }}')
    assert 'id="csv-7"' in render('{{ p.file("csv", "File", note="h", id="csv-7") }}')
    several = render('{{ p.file("shots", "Pictures", "image/png", true, multiple=true) }}')
    assert 'name="shots" accept="image/png" multiple required>' in several
    assert " multiple" not in render('{{ p.file("csv", "File") }}')


def test_page_number_is_a_whole_number_from_one_or_the_error_page():
    from fastapi import HTTPException
    from starlette.requests import Request

    def ask(query):
        return pages.page_number(Request({"type": "http", "query_string": query, "headers": []}))

    assert ask(b"") == 1 and ask(b"page=12") == 12
    for bad in (b"page=0", b"page=x", b"page=-1"):
        with pytest.raises(HTTPException) as e:
            ask(bad)
        assert e.value.status_code == 400


def test_confirm_has_a_safe_way_out_and_a_single_explicit_write():
    page = render(
        '{{ p.confirm("Remove item?", "History goes too.", "/delete", "Remove", '
        '"/items", {"seen": 0}, "Keep item") }}'
    )
    assert "<h1>Remove item?</h1>" in page and "History goes too." in page
    assert 'method="post" action="/delete"' in page
    assert '<input type="hidden" name="seen" value="0">' in page
    assert 'href="/items">Keep item</a>' in page
    assert 'class="btn danger" type="submit">Remove</button>' in page
    assert "data-confirm" not in page and page.count("<button") == 1


def test_a_finder_names_its_lists_and_stays_hidden_until_the_script_runs():
    html = render('{{ p.finder("open done") }}')
    assert 'role="search" data-find="open done" hidden>' in html
    assert 'type="search" name="q"' in html
    # The status line is out of the row while empty, so the bar does not grow a blank line.
    css = (design.PATH / "app.css").read_text()
    assert re.search(r'\.filters > \[role="status"\]:empty \{\s*position: absolute;', css)


def test_coverage_shows_one_action_and_only_a_known_success_time():
    check = {
        "title": "Two missing",
        "text": "Eight checked",
        "tone": "warn",
        "action": "View",
        "path": "/list",
    }
    waiting = render("{{ p.coverage(check) }}", check=check)
    assert waiting.count('href="/list"') == 1
    assert "Last success" not in waiting and "Two missing" in waiting
    checked = render(
        "{{ p.coverage(check) }}", check={**check, "last_success_at": "2026-12-04T12:00:00Z"}
    )
    assert 'class="dot warn"' in checked and "Eight checked" in checked
    assert "Last success" in checked and "Fri 4 Dec 2026, 12:00" in checked
