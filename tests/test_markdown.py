"""The renderer is a security boundary: whatever the text, the page gets only the tags
the renderer writes itself, and never an image, the text's own HTML or a link whose words
differ from its address."""

import html
import re

import pytest
from fieldkit import markdown

# Every tag the renderer may write. Anything else in the output is a hole.
ALLOWED = re.compile(
    r"</?(?:h3|h4|p|ul|ol|li|strong|em|code|pre|table|thead|tbody|tr|th)>|<ol start=\"[0-9]+\">"
    r'|<td(?: data-label="[^"<>]*")?>|</td>'
    r'|<a href="(https://[^"<>\s]+)" dir="ltr" target="_blank" rel="noopener noreferrer">|</a>'
    r'|<div class="scroll" tabindex="0" role="region" aria-label="Table">|</div>'
)

HOSTILE = [
    "<script>alert(1)</script>",
    '2. <b>x</b>\n\n3) <ol start="9">',
    "<img src=x onerror=alert(1)>",
    "[click me](javascript:alert(1))",
    "![cat](https://example.test/cat.png)",
    "<a href='https://example.test'>here</a>",
    "<https://example.test/auto>",
    "https://example.test/bare",
    "**<b onmouseover=alert(1)>bold</b>**",
    "*<i>x</i>* and `<code>`",
    "# <h1 onclick=x>Heading</h1>",
    "- <li>item</li>\n- [x](javascript:void 0)",
    "| a | <script>b</script> |\n|---|---|\n| <img src=x> | [l](javascript:1) |",
    '| "><script>x</script> | b |\n|---|---|\n| 1 | 2 |',
    "```\n<script>never closed",
    "~~~html\n<iframe src=//example.test></iframe>\n~~~",
    "&lt;script&gt; &amp; &#x3c;script&#x3e;",
    "<!-- comment --><style>body{display:none}</style>",
    "<svg/onload=alert(1)>\"'",
    "text\x00with\x1bcontrol <b>chars</b>",
    "*" * 5000,
    "`" * 5001,
    "|" * 3000 + "\n" + "|-" * 3000,
    "#" * 10 + " not a heading <u>x</u>",
]


def tags(out: str) -> list[str]:
    return re.findall(r"<[^>]*>?", out)


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_gets_only_the_renderers_own_tags(text):
    out = str(markdown.render(text))
    assert all(ALLOWED.fullmatch(t) for t in tags(out)), out
    low = out.lower()
    assert "<img" not in low and "<script" not in low
    # Every link's words are its own address.
    for href, words in re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', out):
        assert href == words and href.startswith("https://")


def test_nothing_in_any_position_passes_through_unescaped():
    # The same hostile string in every place the renderer puts text.
    x = "<x-evil a='1' b=\"2\">&"
    text = (
        f"# {x}\n\n{x} **{x}** *{x}* `{x}`\n\n- {x}\n\n1. {x}\n\n"
        f"| {x} | h |\n|---|---|\n| {x} | {x} |\n\n```\n{x}\n```\n"
    )
    out = str(markdown.render(text))
    assert "<x-evil" not in out
    assert out.count("&lt;x-evil") == 11  # nine as text, two as a cell's data-label
    assert all(ALLOWED.fullmatch(t) for t in tags(out))


def test_links_and_images_stay_plain_text():
    out = str(
        markdown.render(
            "See [the page](https://example.test/a) and ![pic](https://example.test/p.png)."
        )
    )
    a = '<a href="{0}" dir="ltr" target="_blank" rel="noopener noreferrer">{0}</a>'
    assert out == (
        f"<p>See [the page]({a.format('https://example.test/a')})"
        f" and ![pic]({a.format('https://example.test/p.png')}).</p>"
    )


@pytest.mark.parametrize(
    ("text", "href"),
    [
        (
            "Game £26.69 Good https://shop.example.test/itm/168915840548",
            "https://shop.example.test/itm/168915840548",
        ),
        ("see https://example.test/a?b=1&c=2.", "https://example.test/a?b=1&c=2"),
        ("(https://example.test/x) - check", "https://example.test/x"),
        ("at https://example.test/O'Reilly's now", "https://example.test/O'Reilly's"),
        ("'https://example.test/q'", "https://example.test/q"),
        ("https://example.test/search?q=[python]", "https://example.test/search?q=[python]"),
        ("[https://example.test/x]", "https://example.test/x"),
        ("https://example.test./path", "https://example.test./path"),
        ("Go to https://example.test.", "https://example.test"),
        ("Open \u201chttps://example.test/report\u201d", "https://example.test/report"),
        ("(https://example.test).", "https://example.test"),
        (
            "https://example.test/wiki/Function_(maths)",
            "https://example.test/wiki/Function_(maths)",
        ),
        ("(see https://example.test/wiki/F_(m)).", "https://example.test/wiki/F_(m)"),
    ],
)
def test_a_bare_https_address_is_a_link_to_exactly_what_it_shows(text, href):
    out = str(markdown.linked(text))
    found = re.findall(
        r'<a href="([^"]*)" dir="ltr" target="_blank" rel="noopener noreferrer">(.*?)</a>', out
    )
    assert [(html.unescape(h), html.unescape(w)) for h, w in found] == [(href, href)]


@pytest.mark.parametrize(
    "text",
    [
        "http://example.test/plain",
        "javascript:alert(1)",
        "xhttps://example.test",
        "https://",
        "https://-bad",
        "https://good.example.test@evil.example.test/x",
        "https://www.b\u00fccher.example.test/page",
        "https://example.test:99999999/x",
        "https://shop.\u4f8b\u3048.test/item",
        "\u202ehttps://evil.example.test/tset.elpmaxe.detsurt//:sptth\u202c",
        "see \u2067 and https://example.test/a",
        "https://exam\u200bple.test/a",
        "https://user:password@evil.example.test/path",
        '<a href="https:">x</a>',
        "`https://example.test/in-code`",
        None,
    ],
)
def test_nothing_else_becomes_a_link(text):
    out = str(markdown.render(text) if text and text.startswith("`") else markdown.linked(text))
    assert "<a " not in out


def test_the_subset_is_rendered():
    text = (
        "# Title\n\nSome **bold**, *italic* and `code`.\nSame paragraph.\n\n"
        "## Steps\n\n- one\n- two\n  wrapped\n\n1. first\n2) second\n\n"
        "| Disk | Used |\n|------|-----:|\n| sda | 81% |\n| sdb |\n\n"
        "```sh\ndf -h\n```\n\n---\n\n#### Small\n"
    )
    assert str(markdown.render(text)) == (
        "<h3>Title</h3>"
        "<p>Some <strong>bold</strong>, <em>italic</em> and <code>code</code>. Same paragraph.</p>"
        "<h3>Steps</h3>"
        "<ul><li>one</li><li>two wrapped</li></ul>"
        "<ol><li>first</li><li>second</li></ol>"
        '<div class="scroll" tabindex="0" role="region" aria-label="Table">'
        "<table><thead><tr><th>Disk</th><th>Used</th></tr></thead><tbody>"
        '<tr><td>sda</td><td data-label="Used">81%</td></tr>'
        '<tr><td>sdb</td><td data-label="Used"></td></tr>'
        "</tbody></table></div>"
        "<pre><code>df -h</code></pre>"
        "<h4>Small</h4>"
    )


def test_an_unclosed_fence_keeps_the_rest_as_code():
    out = str(markdown.render("before\n```\n# not a heading\n<b>x</b>"))
    assert out == "<p>before</p><pre><code># not a heading\n&lt;b&gt;x&lt;/b&gt;</code></pre>"


def test_names_with_underscores_are_not_emphasis():
    assert str(markdown.render("max_age_s and every_s")) == "<p>max_age_s and every_s</p>"


def test_the_phone_gets_plain_text_blocks():
    text = "# T\n\nA **b** `c`\n\n- x *y*\n\n| H |\n|---|\n| `v` |\n\n```\nraw <b>\n```"
    assert markdown.plain(markdown.blocks(text)) == [
        {"type": "heading", "level": 1, "text": "T"},
        {"type": "paragraph", "text": "A b c"},
        {"type": "list", "ordered": False, "items": ["x y"]},
        {"type": "table", "header": ["H"], "rows": [["v"]]},
        {"type": "code", "text": "raw <b>"},
    ]


def test_empty_and_odd_input_never_raises():
    for text in ("", "\n\n", "|", "|\n|-", "- ", "1.", "```", "#", "\r\n\r", "\t- x\n\ty"):
        markdown.plain(markdown.blocks(text))
        markdown.render(text)
    assert len(markdown.blocks("a\n\n" * 5000)) == markdown.MAX_BLOCKS


def test_a_long_run_of_closing_brackets_is_trimmed_quickly():
    import time

    start = time.monotonic()
    out = str(markdown.linked("https://example.test/a" + ")" * 99_000))
    assert time.monotonic() - start < 0.5
    assert 'href="https://example.test/a"' in out
    start = time.monotonic()
    markdown.render("[a](https://x.example.test/a)" * 3000 + "**done**")
    assert time.monotonic() - start < 0.5


@pytest.mark.parametrize(
    "text",
    [
        "https://attacker.example.test**.trusted.example.test**/login",
        "https://attacker.example.test.**trusted.example.test**/login",
        "https://trusted.example.test/**docs**?next=https://other.example.test/file",
        "**https://trusted.example.test/**https://other.example.test/file",
        "https://attacker.example.test)*.trusted.example.test*",
        "https://example.test/search?q=foo*bar*baz",
        "https://example.test/a`b`",
    ],
)
def test_an_address_that_runs_into_styled_text_is_not_a_link(text):
    assert "<a " not in str(markdown.render(text))


def test_an_address_before_later_styled_text_is_still_a_link():
    out = str(markdown.render("see https://example.test/a then **done**"))
    assert 'href="https://example.test/a"' in out and "<strong>done</strong>" in out


def test_adjacent_markdown_links_are_two_links():
    out = str(markdown.linked("[one](https://a.example.test/one)[two](https://b.example.test/two)"))
    assert re.findall(r'href="([^"]*)"', out) == [
        "https://a.example.test/one",
        "https://b.example.test/two",
    ]


def test_a_plain_notes_file_is_the_same_shape_for_the_phone():
    text = "## What went wrong\n- one\n- two\n\nA closing line."
    assert markdown.plain(markdown.blocks(text)) == [
        {"type": "heading", "level": 2, "text": "What went wrong"},
        {"type": "list", "ordered": False, "items": ["one", "two"]},
        {"type": "paragraph", "text": "A closing line."},
    ]


def test_a_heading_keeps_its_own_hashes_and_a_long_run_of_spaces_is_quick():
    import time

    assert markdown.plain(markdown.blocks("# C#"))[0]["text"] == "C#"
    assert markdown.plain(markdown.blocks("## Title ##"))[0]["text"] == "Title"
    started = time.monotonic()
    markdown.blocks("# a" + " " * 20000 + "b")
    markdown.blocks("head | b\n-" + " " * 20000 + "x")  # the table divider's pattern
    markdown.render("https://a.test/x " * 20000)  # many links on one line
    markdown.render("x " + "`" * 20000 + "a")  # a long run of backticks in a paragraph
    assert time.monotonic() - started < 0.5


def test_a_fence_closes_only_on_one_as_long_as_its_opener():
    text = "````\n```python\nx = 1\n```\n````\nafter"
    found = markdown.blocks(text)
    assert found[0] == {"type": "code", "text": "```python\nx = 1\n```"}
    assert markdown.plain(found)[1] == {"type": "paragraph", "text": "after"}


def test_reading_needs_no_markupsafe(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "markupsafe", None)  # an import of it now fails
    assert markdown.plain(markdown.blocks("- a"))[0]["items"] == ["a"]


def test_a_hostile_table_is_bounded_in_width_and_in_cells():
    wide = "|".join("h" * 1 for _ in range(1000)) + "\n" + "|".join("-" for _ in range(1000))
    found = markdown.blocks(wide + "\n" + "|\n" * 5000)
    table = found[0]
    assert len(table["header"]) == markdown.MAX_COLUMNS
    assert sum(len(r) for r in table["rows"]) <= markdown.MAX_CELLS
    assert len(table["rows"]) == markdown.MAX_CELLS // markdown.MAX_COLUMNS - 1  # less the header


def test_a_long_heading_is_cut_in_its_repeated_label_and_a_long_item_is_quick():
    import time

    text = "a|" + "h" * 10000 + "\n-|-\n" + "|\n" * 3000
    assert len(markdown.render(text)) < 1_000_000
    started = time.monotonic()
    found = markdown.blocks("- a\n" + " a\n" * 200000)
    assert time.monotonic() - started < 2 and len(found) == 1


def test_text_marked_safe_is_escaped_all_the_same():
    from markupsafe import Markup

    assert "<i>" not in markdown.render(Markup("<i>x</i> | <b>y</b>\n-|-\n<u>z</u> | w"))
    assert "<i>" not in markdown.linked(Markup("<i>x</i>"))


def test_a_hidden_character_beside_styled_text_still_stops_every_link():
    assert "<a " not in markdown.render("\u202e **note** https://example.test")


def test_small_shapes_keep_their_meaning():
    def plain(text):
        return markdown.plain(markdown.blocks(text))

    table = plain("Service | State\n-|-\nA \\| B | Down")[0]
    assert table["rows"] == [["A | B", "Down"]]
    assert plain("```print(1)```\n# Next")[1]["type"] == "heading"
    assert [b["ordered"] for b in plain("- one\n1. two\n2. three")] == [False, True]
    assert plain("Ready | Pending\n---\n# Details")[0]["type"] == "paragraph"
    assert len(markdown.blocks("# h\n" * 1999 + "text\n# last")) == markdown.MAX_BLOCKS
    assert "<a " not in markdown.render("see https://example.test:\uff11\uff12/a")
    assert "<a " not in markdown.render("see https://example.test:99999/x")
    both = markdown.render("[one](https://a.test/x)![photo](https://b.test/img)")
    assert 'href="https://a.test/x"' in both and 'photo"' not in both
    after = plain("a | b\n-|-\n1 | 2\n- Run `a | b | c`")
    assert after[1] == {"type": "list", "ordered": False, "items": ["Run a | b | c"]}
    many = markdown.blocks(("|".join("h" * 50) + "\n" + "|".join("-" * 50) + "\n\n") * 500)
    cells = sum(len(b["header"]) for b in many if b["type"] == "table")
    assert cells <= markdown.MAX_CELLS
    tilde = plain("~~~Example `py`\nhttps://example.test\n~~~\n# Next")
    assert [b["type"] for b in tilde] == ["code", "heading"]
    for odd in ("192.0.2.010", "0x7f.1", "1.2.3", "999.1.1.1", "example.0x10"):
        assert "<a " not in markdown.render(f"see https://{odd}/a"), odd
    assert "<a " in markdown.render("see https://192.0.2.8/a and https://example.test/a")
    assert plain("a | b\n-|-\n1 | 2\n## A | B | C")[1]["text"] == "A | B | C"
    assert plain("Name | Symbol\n--- | ---\nPipe | \\|")[0]["rows"] == [["Pipe", "|"]]
    assert plain("```print(1)```")[0]["text"] == "print(1)"
    safe = __import__("markupsafe").Markup("<i>x</i>")
    odd = [{"type": "paragraph", "spans": [("bold", safe)]}, {"type": "code", "text": safe}]
    assert "<i>" not in markdown.html(odd)
    started = __import__("time").monotonic()
    markdown.render("a|b\n-|-\n" + "# h\n" * 1999)
    assert __import__("time").monotonic() - started < 1


def test_a_struck_out_link_ends_before_the_tildes():
    def href(text):
        found = re.findall(r'href="([^"]*)"', str(markdown.render(text)))
        return found[0] if found else None

    assert href("~~[Board](https://imgur.com/a/abc)~~ sold") == "https://imgur.com/a/abc"
    assert href("~~[Board](https://imgur.com/a/abc)~~.") == "https://imgur.com/a/abc"
    assert href("~~**Board** [x](https://a.example/x)~~") == "https://a.example/x"
    assert href("~~[a](https://a.example)~~") == "https://a.example"
    # Tildes that are the address's own stay.
    assert href("https://example.com/~luke/") == "https://example.com/~luke/"
    assert href("https://example.com/file~") == "https://example.com/file~"
    assert href("[d](https://a.example/f~~)") == "https://a.example/f~~"
    assert href("~~[d](https://a.example/f~~) sold~~") == "https://a.example/f~~"
    assert href("~~x~~ [d](https://a.example/f~~)") == "https://a.example/f~~"
    assert href("https://a.example/(x)~~") == "https://a.example/(x)~~"
    assert href("[a](https://a.example~~)") is None
    for glue in ("[b]", "![b]"):
        out = str(markdown.render(f"~~[a](https://a.test/x)~~{glue}(https://b.test/y)"))
        assert re.findall(r'href="([^"]*)"', out) == ["https://a.test/x", "https://b.test/y"]


def test_a_numbered_list_split_by_blank_lines_keeps_its_numbers():
    out = str(markdown.render("1. Board\n\n2. Keys\n\n3. Case"))
    assert out == (
        "<ol><li>Board</li></ol>"
        '<ol start="2"><li>Keys</li></ol>'
        '<ol start="3"><li>Case</li></ol>'
    )
    assert [b.get("start") for b in markdown.plain(markdown.blocks("1. a\n\n2. b\n\n- c"))] == [
        None,
        2,
        None,
    ]
    assert markdown.plain(markdown.blocks("7) seven"))[0]["start"] == 7


@pytest.mark.parametrize("width, rows, cut", [(50, 1, False), (53, 1, True), (50, 400, True)])
def test_table_omissions_are_visible_in_html_and_on_the_phone(width, rows, cut):
    header = "|".join("Name" for _ in range(width))
    rule = "|".join("---" for _ in range(width))
    text = header + "\n" + rule + ("\n" + header) * rows
    found = markdown.blocks(text)
    assert ("display limit" in markdown.render(text)) == cut
    assert ("display limit" in markdown.plain(found)[-1].get("text", "")) == cut
    assert len(found[0]["header"]) == 50


@pytest.mark.parametrize(
    "text, shown",
    [
        (
            "Mine:\n\n\\- **OpenCode** for coding\n\n\\- OpenTodo\n* `x`",
            "Mine: \u2022 OpenCode for coding \u2022 OpenTodo \u2022 x",
        ),
        ("## A *b*\n\n---\n\n1. ***c*** **d *e* f** ~~g~~", "A b 1. c d e f g"),
        ("> > said\n\n> a\n> ---\n> b", "said a b"),
        (
            "[a](https://x.example/y_(z)) [](https://x.example) ![b](https://x.example 't')",
            "a b",
        ),
        ("[E]: \\[c\\] zero\u200bwidth", "[E]: [c] zerowidth"),
        ("```yaml\nkey: 1\n```\n|a|b|\n|:-|-:|\n|1|2|", "key: 1 |a|b| |1|2|"),
        ("max_age_s 5 * 3 * 2 \\*x\\* _it_ a > b", "max_age_s 5 * 3 * 2 *x* it a > b"),
        ("[" + "w" * 199 + "](https://x.example/long) no", "w" * 199 + " \u2026"),
        (
            "`*.a.example` and `*.b` `__init__.py` `C:\\_d`",
            "*.a.example and *.b __init__.py C:\\_d",
        ),
        ("\\[Guide\\](https://x.example/g)", "[Guide](https://x.example/g)"),
        ("[\\[EU\\] thing](https://x.example/g)", "[EU] thing"),
        ("[a](https://x.example/" + "b" * 1970 + ")\n\nmore words", "a more\u2026"),
        ("<b>R&D</b>", "<b>R&D</b>"),  # plain text, not HTML: the page escapes it
        ("---", ""),
        (None, ""),
        (  # code in a fence keeps its characters, as code in backticks does
            "```python\n# install it\ndef __init__(self, *args, **kwargs):\n    return a * b\n```",
            "# install it def __init__(self, *args, **kwargs): return a * b",
        ),
        ("```sh\n- name: x\n> out.txt\n```\nafter *it*", "- name: x > out.txt after it"),
        ("> ~~~\n> # a > b\n> ~~~\n> *said*", "# a > b said"),
        ("```\n```\n~~~\n# never closed", "# never closed"),
        ("*a **b** c*", "a b c"),
        ("see ``b ` c`` ok \\`d\\`", "see b ` c ok `d`"),
        (  # a bare address is the address typed, whatever marks it holds
            "https://x.example/a_b_c/_d_ *https://x.example/*a*/b*",
            "https://x.example/a_b_c/_d_ https://x.example/*a*/b",
        ),
        ("---\n" * 600, ""),  # nothing readable was cut, so nothing says so
        ("word" + " " * 3000, "word"),
        ("word " * 30 + "\n" * 3000 + "more", "word " * 29 + "word\u2026"),
    ],
)
def test_an_excerpt_is_one_line_of_plain_words(text, shown):
    assert markdown.excerpt(text) == shown


def test_an_excerpt_is_cut_to_the_limit_asked_for():
    assert markdown.excerpt("**one** two three", limit=7) == "one two\u2026"
    assert markdown.excerpt("**one** two", limit=7) == "one two"


@pytest.mark.parametrize(
    "start",
    [
        "[a](",
        "[",
        "![a](b ",
        "`",
        "``a ",
        "```\n",
        "*a ",
        "**a ",
        "_a ",
        "\\",
        "> ",
        "- -",
        "https://*",
    ],
)
@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("limit", [200, 4000])  # a longer preview reads little more
def test_a_hostile_text_is_excerpted_quickly(start, again, limit):
    import time

    text = start * (40_000 // len(start)) if again else start + "a" * 40_000
    began = time.monotonic()
    markdown.excerpt(text, limit=limit)
    assert time.monotonic() - began < 2


def test_marked_is_plain_text_with_its_addresses_linked_or_nothing():
    link = '<a href="{0}" dir="ltr" target="_blank" rel="noopener noreferrer">{0}</a>'
    for text in (None, "", "No address here.\nNor here.", "<b>http://example.test</b>"):
        assert markdown.marked(text) is None
    assert markdown.marked("see https://example.test/a.") == (
        "see " + link.format("https://example.test/a") + "."
    )
    out = markdown.marked("<b>One</b>\nhttps://example.test/a\r\n\nThree & four\n")
    there = link.format("https://example.test/a")
    assert out == f"&lt;b&gt;One&lt;/b&gt;<br>{there}<br><br>Three &amp; four"
    assert markdown.marked("<a href='x'>\u202ehttps://example.test/a") is None
    assert markdown.marked("https://exam\u200bple.test/a\nhttps://example.test/b") is None


def _drawn(text):
    return str(markdown.render(markdown.foreign(text)))


def test_another_sites_link_is_its_words_then_its_address_and_an_escape_its_mark():
    text = "See [the words](https://example.test/a) and 5 \\- 3"
    link = '<a href="{0}" dir="ltr" target="_blank" rel="noopener noreferrer">{0}</a>'
    there = link.format("https://example.test/a")
    assert _drawn(text) == f"<p>See the words ({there}) and 5 - 3</p>"
    # The phone gets the same words.
    assert markdown.plain(markdown.blocks(markdown.foreign(text))) == [
        {"type": "paragraph", "text": "See the words (https://example.test/a) and 5 - 3"}
    ]
    # Without the call both stay as typed: the default is unchanged.
    assert "[the words](" in markdown.render(text) and "\\- 3" in markdown.render(text)
    assert markdown.foreign(None) == ""


@pytest.mark.parametrize(
    ("text", "drawn"),
    [
        ("\\- not a list", "<p>- not a list</p>"),
        ("1\\. not a list", "<p>1. not a list</p>"),
        ("\\# not a heading", "<p># not a heading</p>"),
        ("\\*not emphasis\\* \\`nor code\\`", "<p>*not emphasis* `nor code`</p>"),
        ("*a \\*b*", "<p><em>a *b</em></p>"),
        ("\\[E\\]: c\\_d \\\\ e", "<p>[E]: c_d \\ e</p>"),
        ("x \\| y | z\n--|--\n1|2", None),  # checked below: the pipe stays in its cell
        ("[\\*EU\\* **now**](/r/eu)", "<p>*EU* <strong>now</strong> (/r/eu)</p>"),
        ("[a](https://e.test/w_(z) 'title')", None),
        ("`\\- [a](b)` \\-", "<p><code>\\- [a](b)</code> -</p>"),
        ("```\n\\- [a](b)\n```\n\\-", "<pre><code>\\- [a](b)</code></pre><p>-</p>"),
        ("~~~\n\\- [a](b)", "<pre><code>\\- [a](b)</code></pre>"),  # a fence never closed
    ],
)
def test_an_escape_is_a_character_and_code_is_left_as_typed(text, drawn):
    if drawn is not None:
        assert _drawn(text) == drawn
    found = markdown.plain(markdown.blocks(markdown.foreign(text)))
    assert not re.search("[\ue000-\ue0ff]", repr(found) + _drawn(text))
    if text.startswith("x "):
        assert found == [{"type": "table", "header": ["x | y", "z"], "rows": [["1", "2"]]}]
    if text.startswith("[a]"):
        assert found == [{"type": "paragraph", "text": "a (https://e.test/w_(z))"}]
        assert 'href="https://e.test/w_(z)"' in _drawn(text)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("[1](https://e.test/c)[2](https://e.test/d)", "1 (C) 2 (D)"),
        ("[a](https://e.test/c)/[b](https://e.test/d)", "a (C) /b (D)"),
        ("[a](https://e.test/c)\\_x", "a (C) _x"),
        ("the [mod](https://e.test/c)s said", "the mod (C) s said"),
        ("[https://e.test/c](https://e.test/c)[2](https://e.test/d)", "C 2 (D)"),
        # Closing punctuation already ends an address: no space is put in.
        ("([a](https://e.test/c)), [b](https://e.test/d).", "(a (C)), b (D)."),
        ("**[a](https://e.test/c)** b", "<strong>a (https://e.test/c)</strong> b"),
    ],
)
def test_text_straight_after_a_link_is_not_part_of_its_address(text, said):
    link = '<a href="{0}" dir="ltr" target="_blank" rel="noopener noreferrer">{0}</a>'
    for letter in "CD":
        said = said.replace(letter, link.format(f"https://e.test/{letter.lower()}"))
    assert _drawn(text) == f"<p>{said}</p>"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("[# of users](https://e.test/a)", "# of users (https://e.test/a)"),
        ("  [- 5 points](https://e.test/a)", "- 5 points (https://e.test/a)"),
        ("[+ 3 more](https://e.test/a)", "+ 3 more (https://e.test/a)"),
        ("[1. Introduction](https://e.test/a)", "1. Introduction (https://e.test/a)"),
        ("[~~~ x](https://e.test/a)\nnext", "~~~ x (https://e.test/a) next"),
        # Code in a link's words keeps its backslash, as code outside one does.
        ("[`a\\_b` c\\_d](https://e.test/a) and `a\\_b`", None),
        # An escaped "!" is a character, not an image's mark; a real image is left as typed.
        ("Wow\\![a](https://e.test/b)", "Wow!a (https://e.test/b)"),
        ("Wow![a](https://e.test/b)", "Wow![a](https://e.test/b)"),
        # A quoted title may hold a closing bracket.
        ('[a](https://e.test/a "x) y") z', "a (https://e.test/a) z"),
        ("[a](https://e.test/a 'x) y') z", "a (https://e.test/a) z"),
    ],
)
def test_a_links_words_stay_words_wherever_the_link_is(text, said):
    found = markdown.plain(markdown.blocks(markdown.foreign(text)))
    if said is None:
        assert "<code>a\\_b</code> c_d (" in _drawn(text)
        said = "a\\_b c_d (https://e.test/a) and a\\_b"
    assert found == [{"type": "paragraph", "text": said}]
    assert not re.search("[\ue000-\ue0ff]", _drawn(text))


@pytest.mark.parametrize(
    "text",
    [
        *HOSTILE,
        "[x](javascript:alert(1))",
        "[x](JaVaScRiPt:alert\\(1\\))",
        "[<b>x</b>](data:text/html,<script>alert(1)</script>)",
        "[a [b](javascript:c) d](javascript:e)",
        "[[[x]]](((javascript:alert(1))))",
        "[https://good.example.test](https://evil.example.test/x)",
        "[x](https://user@evil.example.test/)",
        '[x](https://e.test/\\"onmouseover=alert\\(1\\))',
        "\\<script\\>alert(1)\\</script\\>",
        "h\\ttps\\:\\/\\/e.test \\[x\\]\\(javascript:alert\\(1\\)\\)",
        "[\ue03cscript\ue03e](\ue03cb\ue03e)",  # the private-use marks, typed by the writer
    ],
)
def test_a_hostile_link_from_another_site_gets_only_the_renderers_own_tags(text):
    out = _drawn(text)
    for href in re.findall(r'<a href="([^"]*)"', out):
        # Every link's words are its own address, and it is an https one.
        assert href.startswith("https://") and f">{href}</a>" in out
    assert "<" not in ALLOWED.sub("", out)
    assert "evil.example.test/x" not in out or 'href="https://evil.example.test/x"' in out


def test_a_long_run_from_another_site_is_rewritten_quickly():
    import time

    started = time.monotonic()
    starts = [
        "[",
        "[a](",
        "[a](b ",
        "\\",
        "\\*",
        "`",
        "[a](b(",
        "[\\",
        "![a](",
        "[a](b)",
        '[a](b "',
    ]
    for start in starts:
        markdown.foreign(start * (40_000 // len(start)))
        markdown.foreign(start + "a" * 40_000)
        markdown.render(markdown.foreign(start * 2000))
    assert time.monotonic() - started < 2
