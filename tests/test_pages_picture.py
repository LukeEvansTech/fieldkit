"""A picture that opens larger in a native popover."""

import json
import shutil
import subprocess
from html import unescape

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


def test_a_gallery_names_its_group_and_a_repeat_names_its_place():
    alone = render('{{ p.picture("/a.jpg", "A", full="/a.jpg", id=1) }}')
    assert "data-gallery" not in alone
    stop = render('{{ p.picture("/a.jpg", "A", full="/a.jpg", id=1, gallery=x) }}', x='a"b')
    # each photo keeps its own popover and button, so with no script it still opens
    assert stop == alone.replace(" popover>", ' popover data-gallery="a&#34;b">')
    lead = render('{{ p.picture("/a.jpg", "A", full="/a.jpg", id=1, gallery="listing", at=2) }}')
    assert ' popover data-gallery="listing" data-gallery-at="2">' in lead
    assert "data-gallery" not in render('{{ p.picture("/a.jpg", full="/a.jpg", id=1, at=2) }}')
    assert "data-gallery" not in render('{{ p.picture("/a.jpg", gallery="listing") }}')


# app.js's arrow keys over a stand-in page: a lead photo that repeats the second of three listing
# photos, then one piece of official art in a group of its own. press(key, from) answers what is open.
GALLERY_PAGE = """
const pop = (id, gallery, at) => ({ id, open: false, zoomed: false,
  dataset: { ...(gallery && { gallery }), ...(at && { galleryAt: at }) },
  showPopover() { pops.forEach((p) => (p.open = p === this)); } });
const pops = [pop("lead", "listing", "2"), pop("one", "listing"), pop("two", "listing"),
  pop("three", "listing"), pop("art", "art"), pop("alone")];
const matching = (sel) => pops.filter((p) => p.dataset.gallery &&
  (!sel.includes(":popover-open") || p.open) &&
  (!sel.includes(":not([data-gallery-at])") || !p.dataset.galleryAt) &&
  (!sel.includes(":not(:has(> .zoom-out[aria-pressed=true]))") || !p.zoomed));
let key;
globalThis.document = { addEventListener: (_, f) => (key = f),
  querySelector: (sel) => matching(sel)[0], querySelectorAll: matching };
const press = (name, from, more = {}) => {
  pops.forEach((p) => { p.open = p.id === from; p.zoomed = Boolean(more.zoomed); });
  const event = { key: name, target: { closest: () => more.typing }, ...more,
    preventDefault() { this.held = true; } };
  key(event);
  return [pops.find((p) => p.open)?.id ?? null, Boolean(event.held)];
};
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_arrows_step_through_one_gallery_and_wrap_at_both_ends():
    js = (design.PATH / "app.js").read_text()
    part = js[
        js.index("// With one picture of a gallery enlarged") : js.index("// A page that opens a")
    ]
    asked = [
        ("ArrowRight", "one"),
        ("ArrowLeft", "two"),
        ("ArrowRight", "three"),  # round the end
        ("ArrowLeft", "one"),  # and the start
        ("ArrowRight", "lead"),  # the lead repeats the second photo: on to the third
        ("ArrowLeft", "lead"),
        ("ArrowRight", "art"),  # a group of one stays on itself, apart from the listing
        ("ArrowRight", "alone"),  # no gallery: the key is left alone
        ("ArrowRight", None),  # nothing open
        ("ArrowDown", "one"),
        ("ArrowRight", "one", {"shiftKey": True}),
        ("ArrowRight", "one", {"typing": True}),
        ("ArrowRight", "one", {"zoomed": True}),  # zoomed in, the arrows scroll the picture
    ]
    ask = f"console.log(JSON.stringify({json.dumps(asked)}.map((a) => press(...a))));"
    out = subprocess.run(
        ["node", "-"], input=GALLERY_PAGE + part + ask, capture_output=True, text=True, check=True
    )
    assert json.loads(out.stdout) == [
        ["two", True],
        ["one", True],
        ["one", True],
        ["three", True],
        ["three", True],
        ["one", True],
        ["art", True],
        ["alone", False],
        [None, False],
        ["one", False],
        ["one", False],
        ["one", False],
        ["one", False],
    ]


def test_a_gallery_draws_one_enlarged_view_for_all_its_photos():
    photos = ["/a.jpg", "/b.jpg", "/c.jpg"]
    html = render('{{ p.gallery(photos, "Oak farm", "listing") }}', photos=photos)
    assert html.count(" popover>") == 1 and html.count("<img") == 3  # the lead and the view's two
    assert '<img class="lead-photo" loading="lazy" src="/a.jpg" alt="Oak farm">' in html
    assert 'aria-label="Enlarge Oak farm"' in html
    opener = 'popovertarget="fk-zoom-listing" data-photo="0">View all 3 photos</button>'
    assert opener in html and html.count("data-photo=") == 1
    # the controls sit in the view, and stay hidden until app.js opens it
    view = html.split('<div class="zoom-pop"')[1].split('<div class="acts wrap">')[0]
    controls = view.split('<div class="photo-controls acts" ')[1]
    held = controls.split('data-photos="')[1].split('"')[0]
    assert json.loads(unescape(held)) == photos and '" hidden>' in controls
    assert controls.index(">Previous<") < controls.index("aria-live") < controls.index(">Next<")


def test_a_gallery_puts_more_pictures_after_the_photos_each_lot_with_its_button():
    call = '{{ p.gallery(photos, "Oak", 1, more=[("View floor plan", plans), ("View map", [])]) }}'
    html = render(call, photos=["/a.jpg", "/b.jpg"], plans=["/plan.jpg"])
    assert 'data-photo="2">View floor plan</button>' in html and "View map" not in html
    assert "View all 2 photos" in html and "/plan.jpg" in html
    # one photo and a plan are two pictures to step through, but there are no photos to view all of
    html = render(call, photos=["/a.jpg"], plans=["/plan.jpg"])
    assert "View all" not in html and 'data-photo="1">View floor plan' in html and "Next" in html


def test_a_gallery_of_one_is_a_plain_picture_and_of_none_the_placeholder():
    one = render('{{ p.gallery(["/a.jpg"], "Oak", 1) }}')
    alone = render('{{ p.picture("/a.jpg", "Oak", full="/a.jpg", id=1, cls="lead-photo") }}')
    assert one == f'<div class="stack photos">\n{alone}\n</div>'
    none = render('{{ p.gallery([], "Oak", 1) }}')
    assert none == render('{{ p.picture_frame("", "Oak", 1, shape="wide") }}')
    assert "No photo" in none and "<button" not in none


def test_a_gallery_escapes_its_addresses_and_refuses_other_schemes():
    html = render('{{ p.gallery(["/a.jpg", x], "A", 1) }}', x="/b.jpg?\"'><script>")
    assert "<script>" not in html
    held = html.split('data-photos="')[1].split('"')[0]
    assert json.loads(unescape(held))[1] == "/b.jpg?\"'><script>"
    with pytest.raises(ValueError):
        render('{{ p.gallery(["/a.jpg", "javascript:alert(1)"], "A", 1) }}')
    quiet = render('{{ p.gallery(["/a.jpg", "/b.jpg"], "A", 1, noreferrer=true) }}')
    assert quiet.count('referrerpolicy="no-referrer"') == quiet.count("<img") == 3
