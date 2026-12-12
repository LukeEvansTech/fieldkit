"""Page pieces the apps still wrote by hand after 0.18.0."""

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
