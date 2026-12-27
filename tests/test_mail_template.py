"""The shared mail template: every inline colour has a light-mode rule, and the two-link item."""

import re
from html.parser import HTMLParser

import pytest
from fieldkit import design, mail

jinja2 = pytest.importorskip("jinja2")

SOURCE = (design.PATH / "fieldkit_mail.html").read_text()
ENV = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
D = design.mail("okimono")

# One sample call for every macro. A macro added without a line here fails the first test.
SAMPLES = {
    "frame": '{% call m.frame(d, "S", "H", "Sum", "Mon", "cid:i", "https://x.test/open?to=/") %}'
    "{% endcall %}",
    "note": '{{ m.note(d, "n") }}{{ m.note(d, "n", "ok") }}{{ m.note(d, "n", "warn") }}'
    '{{ m.note(d, "n", "bad") }}',
    "grid": '{{ m.grid(d, [{"name": "N", "url": "http://u", "photo": "cid:p", "facts": ["a", "b"]}, {"name": "M", "url": "http://v", "facts": "one"}, {"name": "O", "url": "http://w"}]) }}',
    "item": '{{ m.item(d, "N", "http://u", "cid:p", text="t", button="", other="http://o", big=true, photo_width=200) }}'
    '{{ m.item(d, "N", "http://u", "cid:p", "£1", "f", "Open", "st", "ok") }}'
    '{{ m.item(d, "N", "http://u", "cid:p", "£1", "f", "Open", "st", "warn", true) }}'
    '{{ m.item(d, "N", "http://u", "", "£1", "f", "Open", "st", "bad") }}',
    "item_links": '{{ m.item_links(d, "N", "http://u", "£1", "f", "Open role", "http://o", "Advert", "st", "warn") }}'
    '{{ m.item_links(d, "N") }}',
    "compact": '{{ m.compact(d, "N", "http://u", "£1", "facts", "status", "http://o", "Advert", [("Shop", "£1", "http://sh")], [("Paper", "http://paper")], "More", "cid:p") }}',
    "section": '{{ m.section(d, "T") }}',
    "row": '{{ m.row(d, "N", "http://u", "f") }}',
    "end": '{{ m.end(d, ["c"], "http://w") }}',
}


def render(snippet):
    return ENV.from_string('{% import "fieldkit_mail.html" as m %}' + snippet).render(d=D)


def light_rules(html):
    """{class: {property, ...}} for each light-mode declaration that carries !important."""
    block = re.search(r"prefers-color-scheme: light\) \{(.*?)\n      \}\n", html, re.S).group(1)
    rules: dict[str, set[str]] = {}
    for cls, body in re.findall(r"\.(fk-[\w-]+) \{(.*?)\}", block):
        for prop, value in re.findall(r"([\w-]+):([^;]*);?", body):
            if "!important" in value:
                rules.setdefault(cls, set()).add(prop.strip())
    return rules


class Inline(HTMLParser):
    """Every (element, property) that carries a colour inline, with the element's classes."""

    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for decl in (a.get("style") or "").split(";"):
            prop, _, value = decl.partition(":")
            if re.search(r"#[0-9a-f]{3,8}\b|rgb|hsl|oklch", value, re.I):
                self.found.append((tag, prop.strip(), (a.get("class") or "").split()))


def repaint_property(prop):
    return (
        "border-color"
        if prop.startswith("border")
        else prop.replace("background-color", "background")
    )


def test_with_no_style_block_the_mail_is_dark():
    """Gmail drops the whole block, so what is inline is what it shows."""
    html = re.sub(r"<style>.*?</style>", "", render("".join(SAMPLES.values())), flags=re.S)
    inline = set(re.findall(r"#[0-9a-f]{6}", html))
    assert D["dark"]["paper"] in inline and inline <= set(D["dark"].values())


def test_every_macro_has_a_sample():
    assert set(re.findall(r"macro ([a-z]\w*)\(", SOURCE)) == set(SAMPLES)


@pytest.mark.parametrize("name", SAMPLES)
def test_each_inline_colour_has_a_light_rule_for_that_property_with_important(name):
    html = render(SAMPLES[name]) if name != "frame" else render(SAMPLES[name] + SAMPLES["item"])
    rules = light_rules(render(SAMPLES["frame"]))
    parsed = Inline()
    parsed.feed(html)
    assert parsed.found, "the sample renders no inline colour: it tests nothing"
    for tag, prop, classes in parsed.found:
        wanted = repaint_property(prop)
        assert any(wanted in rules.get(c, ()) for c in classes), (tag, prop, classes)


def test_the_check_notices_a_colour_with_no_light_rule():
    parsed = Inline()
    parsed.feed('<td class="fk-ink" style="background:#ffffff;color:#000000">x</td>')
    rules = {"fk-ink": {"color"}}
    missing = [p for _, p, c in parsed.found if repaint_property(p) not in rules[c[0]]]
    assert missing == ["background"]


def test_a_light_declaration_without_important_does_not_count():
    html = render(SAMPLES["frame"]).replace(
        f".fk-link {{ color: {D['light']['accent']} !important; }}",
        f".fk-link {{ color: {D['light']['accent']}; }}",
    )
    assert "fk-link" not in light_rules(html)


def test_the_two_link_item_has_both_links_and_leaves_out_what_is_missing():
    both = render(
        '{{ m.item_links(d, "Role", "https://x.test/role", "£500", "Remote", "Open role", '
        '"https://x.test/ad", "Advert") }}'
    )
    assert both.count('href="https://x.test/role"') == 2 and "Open role" in both
    assert 'href="https://x.test/ad"' in both and ">Advert<" in both and 'class="fk-link"' in both
    bare = render('{{ m.item_links(d, "Role") }}')
    assert "href" not in bare and "Role" in bare
    only_other = render('{{ m.item_links(d, "Role", "https://x.test/r") }}')
    assert only_other.count('class="fk-link"') == 1 and ">Open</a>" in only_other


def test_an_item_may_have_a_second_plain_link_and_the_button_can_go():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    html = env.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{{ m.item(d, "N", "http://u", button="", text="One line", other="http://g?a=1&b=2", other_label="Notes") }}'
    ).render(d=D)
    assert 'href="http://g?a=1&amp;b=2" class="fk-link"' in html and ">Notes</a>" in html
    assert html.count("fk-link") == 1 and "One line" in html
    small = env.from_string(
        '{% import "fieldkit_mail.html" as m %}{{ m.item(d, "N", "http://u", "cid:p", big=true, photo_width=200) }}'
    ).render(d=D)
    # Width must be fluid even if a blocked image reserves the attribute's full width.
    assert 'width="200"' in small and "width:100%;max-width:200px" in small
    also = env.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{{ m.item(d, "N", "http://u", also=[("The Register", "http://r"), ("Ars", "http://a")]) }}{{ m.section(d, "Lead") }}'
    ).render(d=D)
    assert 'Also reported by <a href="http://r"' in also and "</a>, <a" in also
    assert '<h2 class="fk-section fk-ink"' in also and ">Lead</h2>" in also
    assert "fk-btn" not in also and f"border-left:3px solid {D['dark']['accent']}" in also
    two = env.from_string(
        '{% import "fieldkit_mail.html" as m %}{{ m.item_links(d, "N", "http://u", text="Two lines.") }}'
    ).render(d=D)
    assert two.index("Two lines.") < two.index("fk-link")


def test_the_grid_is_two_across():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    html = env.from_string('{% import "fieldkit_mail.html" as m %}' + SAMPLES["grid"]).render(d=D)
    assert html.count('width="50%"') == 3 and html.count("<tr>") == 3  # the cell and two rows
    assert ">a</div>" in html and ">b</div>" in html and ">one</div>" in html


PLACES = '{{ m.item(d, "N", "http://u", places=[("Shop A", "£10", "https://a.example/1"), ("Shop B", "", "https://b.example/2")]) }}'


def test_an_item_in_several_places_has_a_line_and_a_link_for_each():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    html = env.from_string('{% import "fieldkit_mail.html" as m %}' + PLACES).render(d=D)
    assert 'href="https://a.example/1"' in html and ">Shop A</a>" in html
    assert 'href="https://b.example/2"' in html and ">Shop B</a>" in html
    assert html.count("padding:11px 0;line-height:22px") == 2
    assert html.count('align="right"') == 2 and '<b style="font-size:16px">£10</b>' in html
    assert ">Open</a>" not in html
    noted = PLACES.replace(
        '"£10", "https://a.example/1")', '"£10", "https://a.example/1", "fixed price")'
    )
    shown = env.from_string('{% import "fieldkit_mail.html" as m %}' + noted).render(d=D)
    assert '£10</b><div class="fk-muted"' in shown and ">fixed price</div>" in shown
    priced = PLACES.replace("places=", 'price="£100", places=')
    assert "£100" not in env.from_string('{% import "fieldkit_mail.html" as m %}' + priced).render(
        d=D
    )
    none = '{% import "fieldkit_mail.html" as m %}{{ m.item(d, "N", "http://u", price="£9", places=[] | select) }}'
    assert "£9" in env.from_string(none).render(d=D)  # an empty generator is no places
    quiet = PLACES.replace("places=", 'button="", places=')
    plain = env.from_string('{% import "fieldkit_mail.html" as m %}' + quiet).render(d=D)
    assert plain == html


def test_the_open_button_is_above_the_heading_and_only_when_given():
    html = render(SAMPLES["frame"])
    button = '<a href="https://x.test/open?to=/" class="fk-btn"'
    assert html.count(">Open in Okimono</a>") == 1
    assert html.index(">Okimono</td>") < html.index(button) < html.index("<h1")
    assert "Open in" not in render('{% call m.frame(d, "S", "H") %}{% endcall %}')


class Links(HTMLParser):
    """The address of every filled link. Plain text shop names have a taller touch area."""

    def __init__(self):
        super().__init__()
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        look = (a.get("class") or "") + (a.get("style") or "")
        if tag == "a" and re.search("fk-btn|background", look):
            self.buttons.append(a["href"])


def test_open_in_the_app_is_the_only_button_in_a_mail():
    found = Links()
    found.feed(render("".join(SAMPLES.values()) + PLACES))
    assert found.buttons == ["https://x.test/open?to=/"]


def test_the_foot_says_nothing_of_the_sources_and_keeps_its_link():
    html = render('{{ m.end(d, ["Shop: FAILED"], "https://x.test/", "Open the day") }}')
    assert "FAILED" not in html and 'href="https://x.test/"' in html and ">Open the day<" in html


def test_no_macro_takes_a_link_that_records_something():
    taken = " ".join(re.findall(r"macro \w+\(([^\n]*)\) -%}", SOURCE))
    assert "open=" in taken and "choices" not in taken and "rate" not in taken


def test_external_names_wrap_without_the_style_block_and_photos_have_a_name():
    token = "abcd0123" * 5
    item = '{{ m.item(d, name, "http://u", "cid:p", big=big) }}'
    for big in (True, False):
        html = ENV.from_string(
            '{% import "fieldkit_mail.html" as m %}'
            + SAMPLES["frame"].replace("{% endcall %}", item + "{% endcall %}")
        ).render(d=D, name="One & " + token, big=big)
        stripped = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
        assert "overflow-wrap:anywhere" in stripped and "word-break:break-word" in stripped
        assert f'aria-label="One &amp; {token}"><img' in stripped
        assert f">One &amp; {token}</a>" in stripped


DIGEST = ENV.from_string(
    '{% import "fieldkit_mail.html" as m %}'
    '{% call m.frame(d, "S", "H", open="https://x.test/open") %}'
    '{% for i in range(n) %}{{ m.item_links(d, "Rôle " ~ i, "http://job/" ~ i, "£1", "Remote", "Open", "http://ad/" ~ i, "Advert", text=summary) }}{% endfor %}'
    '{{ m.end(d, web="https://x.test/latest") }}{% endcall %}'
)


def test_only_over_budget_switches_to_compact_counting_utf8_bytes_and_keeping_every_destination():
    room = mail.CLIPPED - len(DIGEST.render(n=1, summary="x", d=D).encode()) + 1
    exact = "é" * (room // 2) + "x" * (room % 2)
    normal = mail.render(DIGEST, count=1, n=1, d=D, summary=exact)
    assert len(normal.encode()) == mail.CLIPPED and "Compact view" not in normal
    assert "Compact view" not in mail.render(DIGEST, count=1, n=1, d=D, summary=exact[:-1])
    compact = mail.render(DIGEST, count=1, n=1, d=D, summary=exact + "x")
    assert "Compact view · 1 item in this email" in compact and len(compact.encode()) < mail.CLIPPED
    large = mail.render(DIGEST, count=100, summary="€" * 500, n=100, d=D)
    assert "100 items in this email" in large and len(large.encode()) < mail.CLIPPED
    assert large.count('class="fk-btn"') == 1 and "€" not in large and "compact" not in D
    for i in range(100):
        assert f"Rôle {i}</a>" in large
        assert f'href="http://job/{i}"' in large and f'href="http://ad/{i}"' in large


def test_a_compact_message_still_over_budget_keeps_all_items_and_has_help_at_the_top():
    tpl = ENV.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{% call m.frame(d, "S", "H", open="https://x.test/open") %}'
        '{{ m.item(d, "Original", "http://u", photo="cid:p", places=places, also=[("Other", "http://o")]) }}'
        '{{ m.grid(d, [{"name":"Last", "url":"http://last", "facts":["red", "large"]}]) }}'
        "{% endcall %}"
    )
    places = [(f"Shop {i}", "£120", f"http://shop/{i}", "fixed") for i in range(1000)]
    args = {"d": D, "count": 2, "places": places}
    html = mail.render(tpl, **args)
    assert len(html.encode()) > mail.CLIPPED
    assert html.index("View entire message") < html.index("Original") < html.index("Shop 999")
    assert 'href="http://last"' in html and "red · large" in html and 'href="http://o"' in html
    assert 'src="cid:p"' in html and 'href="http://shop/999"' in html and "£120 · fixed" in html
    linked = mail.render(tpl, edition="https://x.test/digest/27", **args)
    assert linked.index("https://x.test/digest/27") < linked.index("Original")
    assert "View entire message" not in linked and "Shop 999" in linked and "Last" in linked
    refused = mail.render(tpl, edition="/digest/27", **args)
    assert "Read the full edition" not in refused
    assert refused.index("View entire message") < refused.index("Original")


def test_compact_cards_preserve_thumbnails_without_a_primary_link_and_name_untitled_links():
    tpl = ENV.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{{ m.item(d, "  ", "http://u", button="Open listing") }}'
        '{{ m.item_links(d, "", "http://r", button="Open role") }}'
        '{{ m.item(d, "Photos", "", photo="cid:p", places=[("Shop", "£1", "http://shop")]) }}'
    )
    html = tpl.render(d={**D, "compact": True})
    assert ">Open listing</a>" in html and ">Open role</a>" in html
    assert 'src="cid:p" alt="" width="96"' in html and 'href="http://shop"' in html
    assert "width:100%;max-width:96px" in html
    assert 'href=""' not in html


def test_templated_lists_keep_their_context_named_shops_and_rich_text_in_both_layouts():
    tpl = ENV.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{% if count and edition %}{{ m.item(d, "N", "http://u", places=[(" ", "£1", "http://shop")], text=details|safe) }}'
        '{{ m.item_links(d, "Story", "http://s", text=details|safe) }}'
        "{{ m.end(d, web=edition) }}{% endif %}"
    )
    details = '<a href="https://example.test/story">Read</a><code>loop status</code>'
    for long in (False, True):
        page = mail.render(
            tpl,
            count=2,
            d=D,
            edition="https://example.test/day/1",
            details=details + ("a" * mail.CLIPPED if long else ""),
        )
        assert page.count(details) == 2 and 'href="https://example.test/day/1"' in page
        assert 'href="http://shop"' in page and ">Open shop</a>" in page


def test_captured_titles_become_plain_labels_and_escaped_prose_can_still_shrink():
    tpl = ENV.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{% set title %}15" <b>Laptop</b>{% endset %}'
        '{{ m.item(d, title, "http://u", "cid:p") }}'
        '{{ m.item_links(d, "Role", "http://r", text=prose|e) }}'
        '{{ m.item_links(d, "", text="Notice") }}'
    )
    normal = tpl.render(d=D, prose="short")
    assert 'aria-label="15&#34; Laptop"' in normal and ">Open</div>" not in normal
    compact = mail.render(tpl, d=D, count=3, prose="x" * mail.CLIPPED)
    assert "Notice" in compact and "Open" not in compact and len(compact.encode()) < 1000


def test_compact_cards_can_reach_shops_or_related_sources_without_a_primary_url():
    tpl = ENV.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{{ m.item(d, "Shops", "", text=prose, places=[("Shop", "£2", "http://shop")]) }}'
        '{{ m.item(d, "Sources", "", text=prose|safe, also=[("Paper", "http://paper")]) }}'
        '{{ m.item(d, "Details", "", text="Only copy") }}'
    )
    page = mail.render(tpl, count=3, d=D, prose="<abbr>EU</abbr>" + "x" * mail.CLIPPED)
    assert len(page.encode()) < mail.CLIPPED and "Only copy" in page
    assert 'href="http://shop"' in page and 'href="http://paper"' in page


def test_half_a_character_in_a_name_is_drawn_as_a_question_mark():
    tpl = ENV.from_string('{% import "fieldkit_mail.html" as m %}{{ m.item(d, name, "http://u") }}')
    page = mail.render(tpl, count=1, d=D, name="Vase \ud83d")
    assert ">Vase ?</a>" in page and page == mail.render(tpl, count=1, d=D, name="Vase ?")
