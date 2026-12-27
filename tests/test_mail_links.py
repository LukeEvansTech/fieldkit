"""The mail macros draw a link only for an http(s) address, and its name as text for any other.

``fixtures/mail_links.txt`` is ``EVERY`` as it was drawn before the macros looked at the address,
with http(s) links only. A deliberate change to a macro's markup changes that file with it."""

from pathlib import Path

import pytest
from fieldkit import design

jinja2 = pytest.importorskip("jinja2")

ENV = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
FIXTURE = Path(__file__).parent / "fixtures" / "mail_links.txt"
COLOURS = "paper surface rule ink muted well accent accent_ink ok warn bad".split()
D = {
    "name": "Okimono",
    "light": {c: f"light-{c}" for c in COLOURS},
    "dark": {c: f"dark-{c}" for c in COLOURS},
}
COMPACT = {**D, "compact": True, "count": 2, "edition": "https://x.test/day/1"}
WEB = "https://x.test/a?b=1&c=2"

# One call for each link argument of each macro, with the names that stay when "url" is refused.
# The first one also stays with no address at all; with no "other" there is no second link to name.
CALLS = {
    "item": ('{{ m.item(d, "Vase", url, "cid:p", "£1", "f") }}', ["Vase"]),
    "item big": ('{{ m.item(d, "Vase", url, "cid:p", big=true) }}', ["Vase"]),
    "item other": (
        '{{ m.item(d, "Vase", "", other=url, other_label="Notes") }}',
        ["Vase", "Notes"],
    ),
    "item places": (
        '{{ m.item(d, "Vase", "", places=[("Shop A", "£1", url), ("", "£2", url)]) }}',
        ["Vase", "Shop A", "Shop"],
    ),
    "item also": ('{{ m.item(d, "Vase", "", also=[("Paper", url)]) }}', ["Vase", "Paper"]),
    "item_links": ('{{ m.item_links(d, "Role", url, "£1", "f") }}', ["Role"]),
    "item_links other": (
        '{{ m.item_links(d, "Role", "", other=url, other_label="Advert") }}',
        ["Role", "Advert"],
    ),
    "row": ('{{ m.row(d, "Lamp", url, "f") }}', ["Lamp"]),
    "grid": ('{{ m.grid(d, [{"name": "Print", "url": url, "photo": "cid:g"}]) }}', ["Print"]),
    "compact": (
        '{{ m.compact(d, "Desk", url, other=url, other_label="Notes", places=[("Shop A", "£1", url)], also=[("Paper", url)]) }}',
        ["Desk", "Notes", "Shop A", "Paper"],
    ),
    "frame": ('{% call m.frame(d, "S", "Heading", open=url) %}{% endcall %}', ["Heading"]),
    "end": ('{{ m.end(d, web=url) }}{{ m.note(d, "Foot") }}', ["Foot"]),
}
EVERY = "".join(f"[{name}]\n{call}\n" for name, (call, _) in CALLS.items())


def draw(snippet, d, **context):
    page = ENV.from_string('{% import "fieldkit_mail.html" as m %}' + snippet)
    return page.render(d=d, **context)


def test_a_mail_of_web_links_is_drawn_as_it_was_byte_for_byte():
    drawn = "\n".join(draw(EVERY, d, url=WEB) for d in (D, COMPACT))
    assert drawn == FIXTURE.read_bytes().decode("utf-8")


@pytest.mark.parametrize("d", [D, COMPACT], ids=["full", "compact"])
@pytest.mark.parametrize("name", CALLS)
def test_each_link_argument_is_drawn_as_its_name_when_it_is_not_a_web_address(name, d):
    call, names = CALLS[name]
    d = {**d, "edition": ""}
    assert 'href="https://x.test/a?b=1&amp;c=2"' in draw(call, d, url=WEB)
    for url in ("javascript:void(0)", "//x.test", "/page", 7):
        html = draw(call, d, url=url)
        assert "href" not in html and "<a" not in html and "void" not in html, url
        assert all(f"{n}<" in html for n in names), url
    for html in (draw(call, d, url=""), draw(call, d, url=None), draw(call, d)):
        assert "href" not in html and "<a" not in html and f"{names[0]}<" in html


def test_the_edition_is_linked_only_when_it_is_a_web_address():
    frame = CALLS["frame"][0]
    assert 'href="https://x.test/day/1"' in draw(frame, COMPACT)
    html = draw(frame, {**COMPACT, "edition": "javascript:void(0)"})
    assert "href" not in html and "2 items in this email" in html


def test_a_refused_address_leaves_the_other_links_and_the_photo():
    call = '{{ m.item(d, "Vase", url, "cid:p", places=[("A", "", url), ("B", "", web)]) }}'
    for d in (D, COMPACT):
        html = draw(call, d, url="javascript:void(0)", web=WEB)
        assert html.count("href=") == 1 and ">B</a>" in html and ">A</span>" in html
        assert 'src="cid:p"' in html


def test_compact_text_stays_unless_a_related_link_is_usable():
    call = '{{ m.item(d, "Vase", "", text="Details", places=places, also=also) }}'
    places = [("Shop", "£1", "/shop")]
    also = [("Paper", "/paper")]
    page = draw(call, COMPACT, places=places, also=also)
    assert "Details" in page and "href=" not in page
    assert ">Shop</span>" in page and ">Paper</span>" in page
    linked = draw(call, COMPACT, places=places, also=also + [("News", WEB)])
    assert "Details" not in linked and ">News</a>" in linked and ">Paper</span>" in linked
    linked = draw(call, COMPACT, places=places + [("Store", "£2", WEB)], also=also)
    assert "Details" not in linked and ">Store</a>" in linked and ">Shop</span>" in linked


def test_an_address_in_capitals_or_with_a_space_before_it_is_still_a_link():
    for url in ("HTTPS://X.TEST/1", " http://x.test/1"):
        assert f'href="{url}"' in draw(CALLS["row"][0], D, url=url)
