"""A picture that opens larger in a native popover."""

import pytest
from fieldkit import design, pages

jinja2 = pytest.importorskip("jinja2")

EVIL = '<script>"x"</script>'
ENV = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=jinja2.select_autoescape())
pages.register(ENV, "toys", [("shelf", "Shelf", "/")])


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
        '  <img loading="lazy" src="/refs/a-big.jpg" alt="Charizard">\n</div>'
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
    assert "<script>" not in html and html.count("&lt;script&gt;") == 6
    with pytest.raises(ValueError):
        render('{{ p.picture("/a.jpg", full="javascript:alert(1)", id=1) }}')
    with pytest.raises(ValueError):
        render('{{ p.picture("//elsewhere/a.jpg") }}')


def test_the_popover_is_styled_to_fit_the_screen():
    sheet = (design.PATH / "app.css").read_text()
    pop = sheet.split(".zoom-pop img {")[1].split("}")[0]
    assert "max-width: 94vw" in pop and "max-height: 90dvh" in pop and "object-fit: contain" in pop
    assert ".zoom-pop::backdrop {" in sheet and "cursor: zoom-in" in sheet
