"""A picture that opens larger in a native popover."""

import pytest
from fieldkit import design, pages

jinja2 = pytest.importorskip("jinja2")

EVIL = '<script>"x"</script>'
ENV = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=jinja2.select_autoescape())
pages.register(ENV, "okimono", [("shelf", "Shelf", "/")])


def render(snippet, **ctx):
    return ENV.from_string('{% import "fieldkit_page.html" as p %}' + snippet).render(**ctx)


def test_a_picture_with_a_larger_copy_opens_it_in_a_popover():
    html = render('{{ p.picture("/refs/a.jpg", "Charizard", full="/refs/a-big.jpg", id=7) }}')
    assert html == (
        '<button class="zoom" type="button" popovertarget="fk-zoom-7" aria-label="Enlarge Charizard">'
        '<img class="thumb" loading="lazy" src="/refs/a.jpg" alt="Charizard"></button>\n'
        '<div class="zoom-pop" id="fk-zoom-7" popover>\n'
        '  <button class="btn zoom-close" type="button" popovertarget="fk-zoom-7" '
        'popovertargetaction="hide" aria-label="Close">&times;</button>\n'
        '  <button class="zoom-out" type="button" popovertarget="fk-zoom-7" '
        'popovertargetaction="hide" aria-label="Close Charizard">\n'
        '    <img class="zoom-wait" loading="lazy" src="/refs/a.jpg" alt="">\n'
        '    <img class="zoom-full" loading="lazy" src="/refs/a-big.jpg" alt="Charizard">\n'
        "  </button>\n</div>"
    )


def test_a_picture_with_no_larger_copy_or_no_id_is_drawn_plain():
    plain = '<img class="thumb" loading="lazy" src="/refs/a.jpg" alt="">'
    assert render('{{ p.picture("/refs/a.jpg") }}') == plain
    assert render('{{ p.picture("/refs/a.jpg", full="/refs/a.jpg") }}') == plain
    assert render('{{ p.picture("/refs/a.jpg", full="/refs/a.jpg", id=none) }}') == plain
    assert (
        render('{{ p.picture("/a.jpg", "A", cls="") }}')
        == '<img loading="lazy" src="/a.jpg" alt="A">'
    )


def test_id_zero_still_opens_and_an_empty_alt_still_names_the_button():
    html = render('{{ p.picture("/a.jpg", full="/a.jpg", id=0) }}')
    assert 'popovertarget="fk-zoom-0"' in html and 'aria-label="Enlarge picture"' in html


def test_a_picture_escapes_its_words_and_refuses_other_sites():
    html = render('{{ p.picture("/a.jpg", x, full="/a.jpg", id=x) }}', x=EVIL)
    assert "<script>" not in html and html.count("&lt;script&gt;") == 8
    with pytest.raises(ValueError):
        render('{{ p.picture("/a.jpg", full="javascript:alert(1)", id=1) }}')
    with pytest.raises(ValueError):
        render('{{ p.picture("//elsewhere/a.jpg") }}')


def test_the_popover_is_styled_to_fit_the_screen():
    sheet = (design.PATH / "app.css").read_text()
    pop = sheet.split(".zoom-pop img {")[1].split("}")[0]
    assert "max-width: 94vw" in pop and "height: 90dvh" in pop and "object-fit: contain" in pop
    portrait = sheet.split(".zoom-pop .zoom-wait {")[1].split("}")[0]
    assert "width: 94vw" in portrait and "max-height: 90dvh" in portrait
    assert ".zoom-pop::backdrop {" in sheet and "cursor: zoom-in" in sheet


def test_a_closed_popover_stays_hidden_inside_a_panel_item():
    # `.panel > .item > div` (0,2,1) sets display: grid on the popover; the hiding rule must outrank it.
    sheet = (design.PATH / "app.css").read_text()
    closed = sheet.split(".zoom-pop[popover]:not(:popover-open) {")[1].split("}")[0]
    assert "display: none" in closed
    opened = sheet.split(".zoom-pop[popover]:popover-open {")[1].split("}")[0]
    assert "display: block" in opened


def test_the_larger_copy_paints_over_the_small_one_while_it_loads():
    sheet = (design.PATH / "app.css").read_text()
    over = sheet.split(".zoom-pop .zoom-full {")[1].split("}")[0]
    assert "position: absolute" in over and "inset: 0" in over
    assert "z-index: 1" in sheet.split(".zoom-pop .zoom-close {")[1].split("}")[0]


def test_a_medium_picture_opens_larger_and_old_calls_are_unchanged():
    html = render(
        '{{ p.picture("/photos/a.jpg", "Listing photo", full="/photos/a.jpg", id="photo", cls="medium") }}'
    )
    assert '<img class="medium" loading="lazy" src="/photos/a.jpg" alt="Listing photo">' in html
    assert (
        render('{{ p.picture("/a.jpg", "A") }}')
        == '<img class="thumb" loading="lazy" src="/a.jpg" alt="A">'
    )
    medium = (design.PATH / "app.css").read_text().split(".medium {")[1].split("}")[0]
    assert "width: 280px" in medium and "height: auto" in medium


def test_a_click_on_the_enlarged_picture_zooms_in_and_shuts_it_with_no_script():
    sheet = (design.PATH / "app.css").read_text()
    assert "cursor: zoom-out" in sheet.split(".zoom-out {")[1].split("}")[0]
    assert "zoom: 3" in sheet.split('.zoom-out[aria-pressed="true"] {')[1].split("}")[0]
    zoomed = sheet.split('.zoom-pop:has(> .zoom-out[aria-pressed="true"]) {')[1].split("}")[0]
    assert "overflow: auto" in zoomed and "max-height: 90dvh" in zoomed
    # The script sets the state the sheet reads, and holds back the button's own closing.
    script = (design.PATH / "app.js").read_text()
    click = script.split('closest(".zoom-out[aria-pressed]")')[1]
    assert click.index("event.preventDefault()") < click.index('"aria-pressed"')


def test_a_picture_well_does_not_size_the_enlarged_copies():
    sheet = (design.PATH / "app.css").read_text()
    assert ".ph img:not(.zoom-wait, .zoom-full) {" in sheet and ".ph img {" not in sheet
