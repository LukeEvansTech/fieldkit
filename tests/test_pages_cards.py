"""The Table / Cards switch and a picture grid in groups."""

import pytest
from fieldkit import design, pages

jinja2 = pytest.importorskip("jinja2")

EVIL = '<script>"x"</script>'
ENV = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=jinja2.select_autoescape())
pages.register(ENV, "okimono", [("shelf", "Shelf", "/")])


def render(snippet, **ctx):
    return ENV.from_string('{% import "fieldkit_page.html" as p %}' + snippet).render(**ctx)


def test_grouped_keeps_first_appearance_and_item_order_with_last_at_the_end():
    items = ["b1", "o1", "a1", "b2", "a2"]
    got = pages.grouped(items, lambda x: {"b": "Bee", "a": "Ant", "o": "Other"}[x[0]], ["Other"])
    assert got == [("Bee", ["b1", "b2"]), ("Ant", ["a1", "a2"]), ("Other", ["o1"])]
    assert pages.grouped([], len) == []


def test_the_switch_keeps_every_other_parameter_and_marks_the_view_in_force():
    query = {"set": "DBS", "view": "cards", "page": "2"}
    html = render('{{ p.view_switch("/wants", q) }}', q=query)
    assert '<p class="filter-links" role="group" aria-label="View">' in html
    assert '<a href="/wants?set=DBS">Table</a>' in html
    assert '<a href="/wants?set=DBS&amp;view=cards" aria-current="true">Cards</a>' in html


@pytest.mark.parametrize("view", ["", "table", "nonsense"])
def test_any_other_view_reads_as_the_table(view):
    html = render('{{ p.view_switch("/x", q) }}', q={"view": view} if view else {})
    assert '<a href="/x" aria-current="true">Table</a>' in html
    assert "Cards</a>" in html and html.count("aria-current") == 1


def test_a_picture_grid_draws_each_group_under_its_count():
    groups = [
        (
            "Final Fantasy",
            [
                {"id": "want-1", "href": "/w/1?a=1&b=2", "name": "Tifa", "pic": "/refs/t.jpg"},
                {"href": "/w/2", "name": "Cloud", "closed": True, "caption": "Paused"},
            ],
        ),
        ("Other", [{"href": "/w/3", "name": "Scar", "pic": ""}]),
    ]
    html = render('{{ p.picture_grid(g, "want") }}', g=groups)
    assert '<h2>Final Fantasy</h2><span class="muted num">2 wants</span>' in html
    assert '<h2>Other</h2><span class="muted num">1 want</span>' in html
    assert (
        '<li class="cell" id="want-1"><a class="cell-link" href="/w/1?a=1&amp;b=2" title="Tifa">'
        '<span class="ph tall"><img loading="lazy" src="/refs/t.jpg" alt="Tifa"></span></a></li>'
    ) in html
    assert (
        '<li class="cell is-closed"><a class="cell-link" href="/w/2" title="Cloud">'
        '<span class="ph tall"><span class="no-ph">Cloud</span></span>'
        '<span class="t">Paused</span></a></li>'
    ) in html
    assert html.index("Tifa") < html.index("Cloud") < html.index("<h2>Other</h2>")
    assert "popover" not in html  # a button cannot sit in the cell's link
    assert '<span class="ph">' in render("{{ p.picture_grid(g, tall=false) }}", g=groups)


def test_a_picture_grid_escapes_its_words_and_refuses_other_sites():
    html = render('{{ p.picture_grid([(x, [{"href": "/a", "name": x}])]) }}', x=EVIL)
    assert "<script>" not in html and "&lt;script&gt;" in html
    with pytest.raises(ValueError):
        render('{{ p.picture_grid([("A", [{"href": "javascript:alert(1)", "name": "a"}])]) }}')


def test_preview_grid_keeps_photo_caption_and_missing_picture_separate():
    item = {"name": EVIL, "href": "/detail", "pic": "/thumb", "figure": "42", "caption": "Held"}
    groups = [("A", [dict(item, full="/large"), dict(item, pic="")]), ("B", [item])]
    html = render('{{ p.picture_grid(g, preview="cards") }}', g=groups)
    assert "<script>" not in html
    assert 'id="fk-zoom-cards-1-1" popover' in html and 'src="/large"' in html
    assert 'id="fk-zoom-cards-2-1" popover' in html and html.count('src="/thumb"') == 5
    assert "cards-1-2" not in html and "No photo" in html
    assert html.count('class="cell-link" href="/detail"') == 3
    for link in html.split('class="cell-link"')[1:]:
        text = link.split("</a>")[0]
        assert (
            "42" in text and "Held" in text and "&lt;script&gt;" in text and "<button" not in text
        )


def test_a_picture_grid_item_draws_its_badges_in_the_link_and_its_action_after_it():
    held = {"href": "/w/1", "name": "Tifa", "badges": [("Held", "ok"), (EVIL, "x onclick")]}
    want = {
        "href": "/w/2",
        "name": "Cloud",
        "caption": "Foil",
        "action": ("Own", "/w/2/own?a=1&b=2"),
    }
    for call in ("p.picture_grid(g)", 'p.picture_grid(g, preview="w")'):
        html = render("{{ " + call + " }}", g=[("A", [held, want])])
        first, second = html.split("<li")[1:]
        row = first.split('<span class="row">')[1].split("</a>")[0]
        assert row.startswith('<span class="badge ok">Held</span><span class="badge">&lt;script')
        assert row.endswith("</span></span>") and "<script>" not in html and "btn" not in first
        assert '<span class="row">' not in second
        assert second.split("</a>", 1)[1].startswith(
            '<a class="btn cell-action" href="/w/2/own?a=1&amp;b=2" aria-label="Own: Cloud">Own</a></li>'
        )
    with pytest.raises(ValueError):
        render("{{ p.picture_grid(g) }}", g=[("A", [dict(want, action=("Own", "javascript:x"))])])


def test_a_picture_grid_action_wraps_a_long_label_inside_the_tile():
    css = (design.PATH / "app.css").read_text()
    rule = css.split("\n.cell-action {\n")[1].split("}")[0]
    for line in ("height: auto;", "white-space: normal;", "overflow-wrap: anywhere;"):
        assert f"  {line}\n" in rule
    # The rule has to come after .btn's one-line default to win at equal weight.
    assert css.index("\n.cell-action {") > css.index("\n.btn {")


def test_picture_tile_accepts_rich_captions_and_validates_both_destinations():
    snippet = (
        '{% call p.picture_tile("/a", "Title", href, 1, full, "wide") %}<b>Title</b>{% endcall %}'
    )
    html = render(snippet, href="/detail", full="/large")
    assert '<div class="ph wide">' in html
    assert '<a class="cell-link" href="/detail"><b>Title</b></a>' in html
    for args in ({"href": "javascript:bad", "full": "/large"}, {"href": "/ok", "full": "//bad"}):
        with pytest.raises(ValueError):
            render(snippet, **args)


def test_external_art_can_hide_the_referrer_on_all_three_images():
    html = render(
        '{{ p.picture("https://art.example/a", "A", "https://art.example/b", 7, noreferrer=true) }}'
    )
    assert html.count('referrerpolicy="no-referrer"') == 3


def test_only_named_grids_preview_and_full_can_supply_both_sizes():
    groups = [("A", [{"name": "Card", "href": "/card", "full": "/large"}])]
    html = render(
        '{{ p.picture_grid(g) }}{{ p.picture_grid(g, preview="first") }}'
        '{{ p.picture_grid(g, preview="second") }}',
        g=groups,
    )
    assert html.count(" popover>") == 2 and html.count('src="/large"') == 6
    for name in ("first", "second"):
        assert html.count(f'id="fk-zoom-{name}-1-1"') == 1
