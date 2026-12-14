"""The shared mail template: every inline colour has a dark-mode rule, and the two-link item."""

import re
from html.parser import HTMLParser

import pytest
from fieldkit import design

jinja2 = pytest.importorskip("jinja2")

SOURCE = (design.PATH / "fieldkit_mail.html").read_text()
ENV = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
D = design.mail("okimono")

# One sample call for every macro. A macro added without a line here fails the first test.
SAMPLES = {
    "frame": '{% call m.frame(d, "S", "H", "Sum", "Mon", "cid:i", "https://x.test/rate?k=1") %}'
    "{% endcall %}",
    "note": '{{ m.note(d, "n") }}{{ m.note(d, "n", "ok") }}{{ m.note(d, "n", "warn") }}'
    '{{ m.note(d, "n", "bad") }}',
    "grid": '{{ m.grid(d, [{"name": "N", "url": "u", "photo": "cid:p", "facts": ["a", "b"], "choices": [("Good", "g", "ok")]}, {"name": "M", "url": "v", "facts": "one"}, {"name": "O", "url": "w"}]) }}',
    "choice_links": '{{ m.choice_links(d, [("Good", "u", "ok"), ("Maybe", "u", "warn"), ("Bad", "u", "bad"), ("Open", "u")]) }}',
    "item": '{{ m.item(d, "N", "u", "cid:p", text="t", button="", choices=[("Good", "u", "ok")], big=true, photo_width=200) }}'
    '{{ m.item(d, "N", "u", "cid:p", "£1", "f", "Open", "st", "ok") }}'
    '{{ m.item(d, "N", "u", "cid:p", "£1", "f", "Open", "st", "warn", true) }}'
    '{{ m.item(d, "N", "u", "", "£1", "f", "Open", "st", "bad") }}',
    "item_links": '{{ m.item_links(d, "N", "u", "£1", "f", "Open role", "o", "Advert", "st", "warn") }}'
    '{{ m.item_links(d, "N") }}',
    "section": '{{ m.section(d, "T") }}',
    "row": '{{ m.row(d, "N", "u", "f") }}',
    "end": '{{ m.end(d, ["c"], "w") }}',
}


def render(snippet):
    return ENV.from_string('{% import "fieldkit_mail.html" as m %}' + snippet).render(d=D)


def dark_rules(html):
    """{class: {property, ...}} for each dark-mode declaration that carries !important."""
    block = re.search(r"prefers-color-scheme: dark\) \{(.*?)\n      \}\n", html, re.S).group(1)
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


def dark_property(prop):
    return (
        "border-color"
        if prop.startswith("border")
        else prop.replace("background-color", "background")
    )


def test_every_macro_has_a_sample():
    assert set(re.findall(r"macro (\w+)\(", SOURCE)) == set(SAMPLES)


@pytest.mark.parametrize("name", SAMPLES)
def test_each_inline_colour_has_a_dark_rule_for_that_property_with_important(name):
    html = render(SAMPLES[name]) if name != "frame" else render(SAMPLES[name] + SAMPLES["item"])
    rules = dark_rules(render(SAMPLES["frame"]))
    parsed = Inline()
    parsed.feed(html)
    assert parsed.found, "the sample renders no inline colour: it tests nothing"
    for tag, prop, classes in parsed.found:
        wanted = dark_property(prop)
        assert any(wanted in rules.get(c, ()) for c in classes), (tag, prop, classes)


def test_the_check_notices_a_colour_with_no_dark_rule():
    parsed = Inline()
    parsed.feed('<td class="fk-ink" style="background:#ffffff;color:#000000">x</td>')
    rules = {"fk-ink": {"color"}}
    missing = [p for _, p, c in parsed.found if dark_property(p) not in rules[c[0]]]
    assert missing == ["background"]


def test_a_dark_declaration_without_important_does_not_count():
    html = render(SAMPLES["frame"]).replace(
        f".fk-link {{ color: {D['dark']['accent']} !important; }}",
        f".fk-link {{ color: {D['dark']['accent']}; }}",
    )
    assert "fk-link" not in dark_rules(html)


def test_the_two_link_item_has_both_links_and_leaves_out_what_is_missing():
    both = render(
        '{{ m.item_links(d, "Role", "https://x.test/role", "£500", "Remote", "Open role", '
        '"https://x.test/ad", "Advert") }}'
    )
    assert both.count('href="https://x.test/role"') == 2 and "Open role" in both
    assert 'href="https://x.test/ad"' in both and ">Advert<" in both and 'class="fk-link"' in both
    bare = render('{{ m.item_links(d, "Role") }}')
    assert "href" not in bare and "fk-btn" not in bare and "Role" in bare
    only_other = render('{{ m.item_links(d, "Role", "https://x.test/r") }}')
    assert "fk-link" not in only_other and "fk-btn" in only_other


def test_choices_are_links_in_the_colour_of_what_they_mean_and_the_button_can_go():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    html = env.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{{ m.item(d, "N", "u", button="", text="One line", choices=[("Good", "g?a=1&b=2", "ok"), ("Bad", "b", "bad")]) }}'
    ).render(d=D)
    assert 'href="g?a=1&amp;b=2" class="fk-ok"' in html and 'href="b" class="fk-bad"' in html
    assert "fk-btn" not in html and "One line" in html
    small = env.from_string(
        '{% import "fieldkit_mail.html" as m %}{{ m.item(d, "N", "u", "cid:p", big=true, photo_width=200) }}'
    ).render(d=D)
    assert 'width="200"' in small and "max-width:100%" in small
    also = env.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{{ m.item(d, "N", "u", also=[("The Register", "r"), ("Ars", "a")]) }}{{ m.section(d, "Lead") }}'
    ).render(d=D)
    assert 'Also reported by <a href="r"' in also and "</a>, <a" in also
    head = also[also.index("Lead") - 260 : also.index("Lead")]  # a filled bar in the accent
    assert "fk-paper" not in also and 'class="fk-btn"' in head and D["light"]["accent"] in head
    two = env.from_string(
        '{% import "fieldkit_mail.html" as m %}{{ m.item_links(d, "N", "u", text="Two lines.") }}'
    ).render(d=D)
    assert two.index("Two lines.") < two.index("fk-btn")


def test_the_grid_is_two_across_and_a_row_takes_choices():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    html = env.from_string('{% import "fieldkit_mail.html" as m %}' + SAMPLES["grid"]).render(d=D)
    assert html.count('width="50%"') == 3 and html.count("<tr>") == 3  # the cell and two rows
    assert ">a</div>" in html and ">b</div>" in html and ">one</div>" in html
    assert 'href="g" class="fk-ok"' in html
    row = env.from_string(
        '{% import "fieldkit_mail.html" as m %}{{ m.row(d, "N", "u", "f", choices=[("Skip 1.2", "s")]) }}'
    ).render(d=D)
    assert ">Skip 1.2</a>" in row


PLACES = '{{ m.item(d, "N", "u", places=[("Shop A", "£10", "https://a.example/1"), ("Shop B", "", "https://b.example/2")], choices=[("Good", "g", "ok")]) }}'


def test_an_item_in_several_places_has_a_line_and_a_button_for_each():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    html = env.from_string('{% import "fieldkit_mail.html" as m %}' + PLACES).render(d=D)
    assert 'aria-label="Open at Shop A"' in html and 'aria-label="Open at Shop B"' in html
    assert html.count(">Open</a>") == 2
    assert 'Shop A · <b style="font-size:16px">£10</b>' in html and ">Shop B</td>" in html
    assert (
        'href="https://b.example/2"' in html and html.count(">Open</a>") == 2
    )  # no single button beside them
    assert 'href="g" class="fk-ok"' in html
    noted = PLACES.replace(
        '"£10", "https://a.example/1")', '"£10", "https://a.example/1", "fixed price")'
    )
    shown = env.from_string('{% import "fieldkit_mail.html" as m %}' + noted).render(d=D)
    assert (
        '<b style="font-size:16px">£10</b> <span class="fk-muted"' in shown
        and "·&nbsp;fixed price</span>" in shown
    )
    priced = PLACES.replace("places=", 'price="£100", places=')
    assert "£100" not in env.from_string('{% import "fieldkit_mail.html" as m %}' + priced).render(
        d=D
    )
    none = '{% import "fieldkit_mail.html" as m %}{{ m.item(d, "N", "u", price="£9", places=[] | select) }}'
    assert "£9" in env.from_string(none).render(d=D)  # an empty generator is no places
    quiet = PLACES.replace("places=", 'button="", places=')
    plain = env.from_string('{% import "fieldkit_mail.html" as m %}' + quiet).render(d=D)
    assert "Open at" not in plain and '>Shop A</a> · <b style="font-size:16px">£10</b>' in plain


def test_the_rate_link_is_drawn_only_when_given():
    assert ">Rate these</a>" in render(SAMPLES["frame"])
    assert "Rate these" not in render('{% call m.frame(d, "S", "H") %}{% endcall %}')
    assert "Rate in the app" not in render(SAMPLES["frame"])
    both = '{% call m.frame(d, "S", "H", rate="https://x.test/r", rate_app="okimono://rate?k=1") %}{% endcall %}'
    assert 'href="okimono://rate?k=1"' in render(both) and ">Rate in the app</a>" in render(both)
