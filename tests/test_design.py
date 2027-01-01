import json
import re
import shutil
import subprocess

import pytest
from fieldkit import design, pages

TOKENS = (design.PATH / "tokens.css").read_text()
APP = (design.PATH / "app.css").read_text()


def hex_rgb(text: str) -> tuple[float, float, float]:
    channels = (int(text[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return r, g, b


def contrast(one: tuple[float, float, float], two: tuple[float, float, float]) -> float:
    lums = sorted(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in (one, two))
    return (lums[1] + 0.05) / (lums[0] + 0.05)


def token(name: str, dark: bool) -> tuple[float, float, float]:
    return design.oklch_rgb(design.token(name, dark))


def test_generated_files_are_current():
    for path, text in design.generated().items():
        assert path.read_text() == text, f"{path.name} is stale: run python -m fieldkit.design"


def test_every_token_used_is_defined():
    defined = set(re.findall(r"(--[\w-]+)\s*:", TOKENS + APP))
    assert set(re.findall(r"var\((--[\w-]+)", TOKENS + APP)) <= defined


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize(
    "name", ["color-ink", "color-muted", "color-ok", "color-warn", "color-bad"]
)
def test_text_and_status_colours_read_on_both_grounds(name, dark):
    for ground in ("color-paper", "color-surface"):
        assert contrast(token(name, dark), token(ground, dark)) >= 4.5, (name, ground, dark)


@pytest.mark.parametrize("key", design.IDENTITIES)
def test_each_identity_reads_in_both_appearances(key):
    identity = design.IDENTITIES[key]
    for dark in (False, True):
        accent = hex_rgb(identity["dark" if dark else "light"])
        assert contrast(accent, token("accent-ink", dark)) >= 4.5, "button label on accent"
        assert contrast(accent, token("color-surface", dark)) >= 4.5, "accent as link text"
    assert contrast(hex_rgb(identity["dark"]), hex_rgb(design.GLYPH_INK)) >= 4.5, "glyph on tile"


def test_icon_is_a_tile_with_a_black_glyph():
    svg = design.icon_svg("okimono")
    assert (
        design.IDENTITIES["okimono"]["dark"] in svg and design.GLYPH_INK in svg and "<path" in svg
    )


def test_every_identity_has_a_favicon_and_a_raster_icon():
    for key in design.IDENTITIES:
        assert (design.PATH / "icons" / f"{key}-favicon.svg").is_file()
        assert design.icon_jpeg(key, 48)[:2] == b"\xff\xd8", "a JPEG for an inline mail part"


def test_tokens_convert_to_hex_for_email():
    assert re.fullmatch(r"#[0-9a-f]{6}", design.token_hex("color-paper", False))
    light, dark = design.token_hex("color-surface", False), design.token_hex("color-surface", True)
    assert int(light[1:3], 16) > 240 and int(dark[1:3], 16) < 40


def test_the_shared_mail_carries_the_identity_in_both_appearances():
    jinja2 = pytest.importorskip("jinja2")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(design.PATH), autoescape=True)
    d = design.mail("okimono")
    html = env.from_string(
        '{% import "fieldkit_mail.html" as m %}'
        '{% call m.frame(d, "Okimono: 1 new", "1 new item", "One for you.", "Mon 30 Nov", "cid:x") %}'
        '{{ m.item(d, "Rei <1/7>", "https://x.test/1", "cid:p", "£140", "Shop A", "Open item") }}'
        '{{ m.end(d, ["5 of 6 sources answered"], "https://x.test/mail") }}'
        "{% endcall %}"
    ).render(d=d)
    assert "Okimono" in html and "Rei &lt;1/7&gt;" in html and "Open item" in html
    assert d["light"]["accent"] in html and d["dark"]["accent"] in html
    assert "prefers-color-scheme: light" in html and "5 of 6 sources" not in html
    assert design.mail("newapp")["name"] == "Newapp", "an app with no identity yet still renders"


REFERENCE = (design.PATH / "reference.html").read_text()
DOC = (design.PATH.parent.parent / "DESIGN.md").read_text()

# Structure only: nothing here has been looked at in a browser.
COMPONENTS = {
    "pager": {
        "shown": ('class="pager"', 'aria-current="page"', 'aria-disabled="true"', "pager-row"),
        "styled": (".pager {", ".pager [aria-current]", ".pager-row {"),
        "documented": "**Pager**",
    },
    "counts": {
        "shown": ('class="stats"', '<a class="panel stat"', 'class="value num"'),
        "styled": (".stats {", ".stat {", "a.stat:hover", ".stat .value", ".stat .label"),
        "documented": "**Counts**",
    },
    "bars": {
        "shown": ('<ul class="bars">', 'class="bars-track" aria-hidden="true"', 'class="label ok"'),
        "styled": (".bars {", ".bars > li {", ".bars-track > i {", ".stat .label.ok {"),
        "documented": "**Bars**",
    },
    "wide container": {
        "shown": ('class="container wide"',),
        "styled": (".container.wide {",),
        "documented": "`.wide`",
    },
    "list": {
        "shown": (
            '<div class="item">\n            <div>',
            'class="filter-links"',
            'class="cmd"',
            '<b class="num">',
        ),
        "styled": (
            ".panel > .item {",
            ".panel > .item + .item {",
            ".filter-links {",
            ".cmd {",
            ".tabs b {",
        ),
        "documented": "**List**",
    },
    "picture grid": {
        "shown": ('class="grid"', 'class="cell-link"', 'class="ph tall"', "no-ph", "is-closed"),
        "styled": (
            ".grid {",
            ".grid-big {",
            ".cell {",
            ".ph.tall {",
            ".ph.wide {",
            ".cell > form {",
            ".cell.is-closed .ph {",
        ),
        "documented": "**Picture grid**",
    },
    "multi-line text": {
        "shown": ("<textarea",),
        "styled": ("textarea.input {",),
        "documented": "**Multi-line text**",
    },
    "filter form": {
        "shown": ('<form class="row">',),
        "styled": (".row:has(> .field) > .btn {",),
        "documented": "**Filter form**",
    },
    "layout and form helpers": {
        "shown": (
            'class="page-head"',
            'class="cols"',
            'class="stack"',
            'class="side"',
            'class="acts wrap"',
            'class="check"',
        ),
        "styled": (
            ".page-head {",
            ".cols {",
            ".cols > .wide {",
            ".stack {",
            ".side {",
            ".nowrap {",
            ".acts {",
            ".acts.wrap {",
            "form.inline {",
            ".form-row {",
            ".check {",
            "fieldset.field {",
            ".container > * {",
            ".filters {",
            ".filters .field {",
            ".filters .grow {",
        ),
        "documented": "**Layout helpers**",
    },
    "notice": {
        "shown": ('class="notice ok"', 'class="notice warn"', 'class="notice bad"'),
        "styled": (".notice {", ".notice.ok {", ".notice.warn {", ".notice.bad,\n.notice.error {"),
        "documented": "**Notice**",
    },
    "record, log, fold": {
        "shown": ('class="record"', 'class="log"', 'class="fold"', "btn danger"),
        "styled": (
            ".record,\n.log {",
            ".log {",
            ".fold > summary {",
            ".fold > summary:hover {",
            ".fold .body {",
            ".btn.danger {",
        ),
        "documented": "**Fold**",
    },
    "chips and plain list": {
        "shown": (
            'class="chips"',
            'aria-current="page"',
            'class="plain"',
            "between",
            "tags",
            "failed",
        ),
        "styled": (
            ".chips {",
            ".chip {",
            ".chip[aria-current] {",
            ".plain {",
            ".plain > li {",
            ".between {",
            ".title {",
            ".mono {",
            ".pre {",
            ".small {",
            ".failed {",
            ".tags {",
        ),
        "documented": "**Chips**",
    },
    "sortable header, toggle, prose": {
        "shown": ("aria-sort", 'aria-pressed="true"', 'class="prose"', "<blockquote>"),
        "styled": (
            "th a {",
            "th[aria-sort] > :is(a, .sort) {",
            'button[aria-pressed="true"] {',
            "button.badge {",
            "blockquote {",
            ".prose {",
            ".prose ul,\n.prose ol {",
            ".prose pre {",
        ),
        "documented": "**Prose**",
    },
    "scrolling table": {
        "shown": ('class="scroll"',),
        "styled": (".scroll {",),
        "documented": "**Scrolling table**",
    },
    "form table": {
        "shown": ('<table class="form-table">',),
        "styled": (".form-table td {",),
        "documented": "**Form table**",
    },
    "index rows": {
        "shown": ('class="panel index"', 'class="key"'),
        "styled": (
            ".index td.key",
            "span.badge.ok::before",
            "span.badge.warn::before",
            "span.badge.bad::before",
        ),
        "documented": "`.panel.index`",
    },
    "reading": {
        "shown": ('class="panel reading"', 'class="item lead-story"', 'class="story-title"'),
        "styled": (".reading .lead-story .story-photo", ".reading .story-title"),
        "documented": "`.panel.reading`",
    },
    "boxed radios": {
        "shown": ('class="field radios boxed"',),
        "styled": (".radios.boxed .check {", ".radios.boxed .check:has(input:checked) {"),
        "documented": "**Boxed radios**",
    },
}


@pytest.mark.parametrize("name", COMPONENTS)
def test_each_new_component_is_shown_styled_and_documented(name):
    part = COMPONENTS[name]
    assert all(marker in REFERENCE for marker in part["shown"])
    assert all(selector in APP for selector in part["styled"])
    assert part["documented"] in DOC


def test_the_new_rules_use_tokens_and_no_literal_colour():
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|oklch|oklab)\(", APP)
    assert "var(--container-wide)" in APP and "--container-wide:" in TOKENS


def test_the_page_colour_fills_a_short_window():
    html = re.search(r"\nhtml \{(.*?)\}", APP, re.S).group(1)
    body = re.search(r"\nbody \{(.*?)\}", APP, re.S).group(1)
    assert "background: var(--color-paper)" in html and "min-height: 100%" in html
    assert "min-height: 100vh" in body and "min-height: 100dvh" in body


def test_the_current_page_keeps_both_colours_in_every_state():
    rule = re.search(r"\n(\.pager \[aria-current\],\n[^{]*)\{(.*?)\}", APP, re.S)
    assert rule, "the current-page rule lists its states"
    selectors, body = rule.group(1), rule.group(2)
    for state in ("", ":hover", ":active", ":focus-visible"):
        assert f".pager [aria-current]{state}" in selectors, state
    assert "background: var(--accent)" in body and "color: var(--accent-ink)" in body
    # .btn:hover and .btn:active come later with two classes' worth of weight; the states above
    # carry three, so they win whatever the order.
    assert ".btn:hover {" in APP and ".btn:active {" in APP


def test_the_minimum_table_width_is_a_class_that_stops_at_the_stacking_breakpoint():
    block = re.search(r"@media \(width > 40rem\) \{\s*\.wide-table \{(.*?)\}", APP, re.S)
    assert block and "min-width: 48rem" in block.group(1)
    assert 'class="wide-table"' in REFERENCE and "min-width" not in REFERENCE.split("</style>")[1]
    assert "wide-table" in DOC and "40rem" in DOC
    assert not re.search(r"\.wide-table \{[^}]*\}", APP.replace(block.group(0), ""))


def test_the_new_reference_samples_carry_no_inline_layout():
    section = REFERENCE.split("Counts, pager, scrolling table, wide page")[1].split(
        "The four states"
    )[0]
    assert "style=" not in section


def test_the_scrolling_table_keeps_a_visible_focus_ring():
    """A panel clips what is drawn outside it, so the wrapper's ring is drawn inside."""
    sheet = (design.PATH / "app.css").read_text()
    rule = sheet.split(".scroll:focus-visible {")[1].split("}")[0]
    assert "outline-offset: -2px" in rule


@pytest.mark.parametrize(
    "oklch, expected",
    [
        ("oklch(100% 0 0deg)", "#ffffff"),
        ("oklch(0% 0 0deg)", "#000000"),
        (
            "oklch(62.796% 0.25768 29.234deg)",
            "#ff0000",
        ),  # sRGB red, from the Oklab paper's matrices
        ("oklch(90% 0.4 150deg)", "#00ff00"),  # outside sRGB: clipped, never wrapped
    ],
)
def test_oklch_converts_to_srgb(oklch, expected):
    assert design.oklch_hex(oklch) == expected


def test_the_swift_theme_has_every_colour_size_and_identity():
    css = (design.PATH / "tokens.css").read_text()
    swift = design.swift()
    assert swift.startswith("// Generated by fieldkit; do not edit.")
    for name in re.findall(r"--([\w-]+):\s*light-dark\(", css):
        light = design.token_hex(name, False).replace("#", "0x")
        assert f"Color(light: {light}, dark: " in swift, name
    for name in (
        "paper",
        "surface",
        "well",
        "ink",
        "ink2",
        "muted",
        "rule",
        "rule2",
        "ok",
        "warn",
        "bad",
        "accentInk",
    ):
        assert f"static let {name} = Color(" in swift, name
    assert "static let spaceMd: CGFloat = 16" in swift
    assert "static let radiusCard: CGFloat = 10" in swift
    assert "static let hit: CGFloat = 44" in swift
    for word in ("font", "gutter", "container", "dur"):
        assert f"static let {word}" not in swift
    for key, identity in design.IDENTITIES.items():
        assert f'Identity(key: "{key}", name: "{identity["name"]}"' in swift
        assert f".{key}" in swift.split("static let all")[1]
    assert design.swift() == swift


def test_the_swift_theme_refuses_a_colour_it_cannot_read(tmp_path, monkeypatch):
    (tmp_path / "tokens.css").write_text("--color-odd: light-dark(red, blue);")
    (tmp_path / "theme.swift.txt").write_text("")
    monkeypatch.setattr(design, "PATH", tmp_path)
    with pytest.raises(ValueError, match="color-odd"):
        design.swift()


def test_the_swift_theme_parses(tmp_path):
    if not shutil.which("swiftc"):
        pytest.skip("swiftc not installed")
    source = tmp_path / "Theme.swift"
    source.write_text(design.swift())
    subprocess.run(["swiftc", "-parse", str(source)], check=True)


def test_phone_rows_and_buttons_stay_inside_the_screen():
    rows = re.search(r"@media \(width <= 40rem\) \{\s*thead \{.*?\n\}", APP, re.S).group(0)
    assert "grid-template-columns: 1fr 1fr;" in rows and "overflow-wrap: anywhere;" in rows
    btn = re.search(r"@media \(width <= 40rem\) \{\s*\.btn \{(.*?)\}", APP, re.S)
    assert btn and "max-width: 100%" in btn.group(1) and "white-space: normal" in btn.group(1)
    assert APP.index(btn.group(0)) > APP.index(".btn {")


def test_top_bar_buttons_keep_one_line_and_move_down_on_a_phone():
    phone = re.search(r"@media \(width <= 40rem\) \{\s*\.btn \{.*?\n\}", APP, re.S).group(0)
    top = re.search(r"\.top \{(.*?)\}", phone, re.S).group(1)
    assert "flex-wrap: wrap;" in top
    assert re.search(r"\.top \.btn \{\s*white-space: nowrap;", phone)
    assert phone.index(".top .btn {") > phone.index("white-space: normal;")


def test_phone_row_actions_wrap_and_labels_never_break_inside_a_word():
    # A table cell breaks words anywhere; a button must not inherit that, or its min-content
    # width falls to one letter and its label stacks.
    btn = re.search(r"@media \(width <= 40rem\) \{\s*\.btn \{(.*?)\}", APP, re.S).group(1)
    assert "overflow-wrap: break-word;" in btn
    acts = re.search(r"@media \(width <= 40rem\) \{\s*td \.acts \{.*?\n\}", APP, re.S).group(0)
    assert re.search(r"td \.acts \{\s*flex-wrap: wrap;\s*justify-content: flex-start;", acts)
    assert re.search(r"\.page-head \.acts \{\s*flex-wrap: wrap;", acts)
    assert re.search(r"\.acts > \.num \{\s*white-space: nowrap;", acts)


def test_the_base_layout_loads_the_one_script_and_it_only_submits_get_filter_forms():
    base = (design.PATH / "fieldkit_base.html").read_text()
    js = (design.PATH / "app.js").read_text()
    assert base.count("<script") == 1 and 'src="/design/app.js?v=' in base
    assert 'closest("form.filters")' in js and 'form.method === "get"' in js
    submits = js[: js.index("// A button with data-confirm")]
    assert "requestSubmit()" in submits and "input[type=text]" not in submits


def test_a_live_filter_form_reads_only_a_get_form_and_the_same_site():
    js = (design.PATH / "app.js").read_text()
    live = js[js.index("function followLive") : js.index("// Keep the selected page in view")]
    assert 'const LIVE = "form.filters[method=get][data-live]";' in js
    assert "document.querySelectorAll(LIVE).forEach(followLive)" in live
    assert 'mode: "same-origin"' in live and 'redirect: "error"' in live


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_a_search_opens_the_fold_that_holds_a_match_and_closes_it_again():
    js = (design.PATH / "app.js").read_text()
    finder = js[js.index("const FOUND_ROWS") : js.index('document.querySelectorAll("[data-find]")')]
    page = """
      const searchStatus = () => ({});
      globalThis.location = { href: "https://app.example/", origin: "", pathname: "" };
      globalThis.history = { replaceState() {} };
      const on = {};
      const box = { value: "", name: "q", addEventListener: (name, f) => (on[name] = f) };
      const bar = { dataset: { find: "a b c" }, querySelector: () => box };
      const list = (words, fold) => {
        const parent = { closest: (what) => (what === "details" ? fold : null),
          contains: () => false, matches: () => false };
        const row = { dataset: { q: words }, parentElement: parent, querySelector: () => null,
          closest: () => null };
        return { querySelectorAll: () => [row], contains: () => false };
      };
      const shut = { open: false }, mine = { open: true };
      const lists = { a: list("lamp", null), b: list("Élan bell Tim's “big”", shut), c: list("bell", mine) };
      globalThis.document = { getElementById: (id) => lists[id], querySelectorAll: () => [] };
      followFinder(bar);
      const type = (text) => { box.value = text; on.input(); return [shut.open, mine.open]; };
      console.log(JSON.stringify(["elan", "lamp", "bell", "lamp", "tim’s \\"big\\"", ""].map(type)));
      process.exit();
    """
    out = subprocess.run(["node", "-e", finder + page], capture_output=True, text=True, check=True)
    # the fold the reader opened is never closed
    assert json.loads(out.stdout) == [
        [True, True],
        [False, True],
        [True, True],
        [False, True],
        [True, True],
        [False, True],
    ]


# app.js over a stand-in page: type() searches, press() votes Bad, page(n) and saved(n) answer the
# nth request, and late() runs the search's time limit out. The log holds what was asked and shown.
LIVE_PAGE = """
    const on = {}, log = [], asked = [], urls = [];
    let type, late;
    const wait = setTimeout;
    globalThis.setTimeout = (f, ms, ...rest) => (ms > 1000 ? (late = f) : wait(f, 0, ...rest));
    const pause = () => new Promise((done) => wait(done, 5));
    const none = { querySelector: () => null, querySelectorAll: () => [] };
    globalThis.window = globalThis;
    globalThis.history = { replaceState() {} };
    globalThis.FormData = class extends Map { constructor() { super(); } };
    globalThis.DOMParser = class { parseFromString(text) {
      return { getElementById: () => text, querySelectorAll: () => answered }; } };
    let answered = [];
    globalThis.fetch = (url, { method = "GET" }) => {
      log.push(method);
      urls.push(String(url));
      return new Promise((done) => asked.push(done));
    };
    globalThis.document = {
      ...none, addEventListener: (name, f) => (on[name] ??= []).push(f), getElementById: () => none,
      baseURI: "http://a.test/in/here",
      createElement: () => ({ setAttribute() {}, set textContent(text) { log.push(text); } }),
    };
    const press = () => on.submit.forEach((f) => f({
      target: { ...none, matches: () => true, action: { name: "action" }, elements: { seen: {} },
        getAttribute: () => "/rate",
        closest: () => ({ querySelector: () => ({}) }) },
      submitter: { name: "rating", value: "bad", hasAttribute: () => false },
      preventDefault() {},
    }));
    const saved = (n) => asked[n]({
      status: 200, json: async () => ({ rating: "bad", version: "2", said: "Bad" }) });
    const page = (n, text) => asked[n]({ ok: true, text: async () => text });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize(
    "steps,expected",
    [
        ("type(); page(0, 'list');", ["GET", "list", "Results for “ash”"]),
        # voted while the list was read
        (
            "type(); press(); page(0, 'old'); saved(1); page(2, 'new');",
            ["GET", "POST", "GET", "new", "Results for “ash”"],
        ),
        # voted again while the list waited for the first vote
        (
            "press(); type(); press(); saved(0); page(2, 'old'); saved(1); page(3, 'new');",
            ["POST", "POST", "GET", "GET", "new", "Results for “ash”"],
        ),
        ("press(); type(); late();", ["POST", "Could not search. Press Enter to try again."]),
    ],
    ids=["no vote", "one vote", "two votes", "a vote never answered"],
)
def test_a_live_list_waits_for_votes_being_saved(steps, expected):
    ask = """
        swap = (old, fresh) => log.push(fresh);
        followLive({ dataset: { live: "results" }, getAttribute: () => "", append() {},
          addEventListener: (_, f) =>
            (type = () => f({ target: { matches: () => true, value: "ash" } })) });
        (async () => {
          STEPS
          console.log(JSON.stringify(log));
        })();""".replace("STEPS", steps.replace(";", "; await pause();"))
    js = LIVE_PAGE + (design.PATH / "app.js").read_text() + ask
    out = subprocess.run(
        ["node", "-"], input=js, capture_output=True, text=True, check=True, timeout=20
    )
    assert json.loads(out.stdout) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_a_form_with_a_field_named_action_still_sends_to_its_own_address():
    # form.action is then the field, so the address is read from the attribute
    ask = """
        followLive({ dataset: { live: "results" }, action: { name: "action" }, append() {},
          getAttribute: (name) => (name === "action" ? "list" : null),
          addEventListener: (_, f) =>
            (type = () => f({ target: { matches: () => true, value: "ash" } })) });
        (async () => {
          type(); await pause(); press(); await pause();
          console.log(JSON.stringify(urls));
        })();"""
    js = LIVE_PAGE + (design.PATH / "app.js").read_text() + ask
    out = subprocess.run(
        ["node", "-"], input=js, capture_output=True, text=True, check=True, timeout=20
    )
    assert json.loads(out.stdout) == ["http://a.test/in/list", "http://a.test/rate"]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize(
    "had,answer,expected",
    [
        ("null", "{ href: '/list' }", ["after /list"]),
        ("{ href: '/old' }", "{ href: '/list' }", ["/old becomes /list"]),
        ("{ href: '/old' }", "null", ["/old removed"]),
        ("null", "null", []),
    ],
    ids=["a search begun", "another search", "the search emptied", "no search"],
)
def test_the_clear_link_follows_the_answer_while_typing(had, answer, expected):
    # the form is never swapped, so its Clear is copied from the same form in the answer
    ask = """
        const link = (it) => it && { ...it, cloneNode: () => it,
          replaceWith: (fresh) => log.push(`${it.href} becomes ${fresh.href}`),
          remove: () => log.push(`${it.href} removed`) };
        const find = (clear) => (what) =>
          what === CLEAR ? link(clear) : { after: (fresh) => log.push(`after ${fresh.href}`) };
        const form = { dataset: { live: "results" }, getAttribute: () => "", append() {},
          querySelector: find(HAD), addEventListener: (_, f) =>
            (type = () => f({ target: { matches: () => true, value: "ash" } })) };
        document.querySelectorAll = (what) => (what === LIVE ? [{}, form] : []);
        answered = [{}, { querySelector: find(ANSWER) }];
        swap = () => {};
        followLive(form);
        (async () => {
          type(); await pause(); page(0, "list"); await pause();
          console.log(JSON.stringify(log.filter((line) => /^after|becomes|removed/.test(line))));
        })();""".replace("HAD", had).replace("ANSWER", answer)
    js = LIVE_PAGE + (design.PATH / "app.js").read_text() + ask
    out = subprocess.run(
        ["node", "-"], input=js, capture_output=True, text=True, check=True, timeout=20
    )
    assert json.loads(out.stdout) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_a_row_is_found_by_its_title_text_but_not_by_the_date_behind_a_time():
    js = (design.PATH / "app.js").read_text()
    finder = js[js.index("const FOUND_ROWS") : js.index('document.querySelectorAll("[data-find]")')]
    page = """
      const searchStatus = () => ({});
      globalThis.location = { href: "https://app.example/", origin: "", pathname: "" };
      globalThis.history = { replaceState() {} };
      const on = {}, asked = new Set();
      const box = { value: "", name: "q", addEventListener: (name, f) => (on[name] = f) };
      const bar = { dataset: { find: "a" }, querySelector: () => box };
      const parent = { closest: () => null, contains: () => false, matches: () => false };
      const row = { dataset: {}, textContent: "Lamp", parentElement: parent, closest: () => null,
        querySelector: () => null,
        querySelectorAll: (what) => (asked.add(what),
          [{ alt: "brass", title: "" }, { title: "Bedroom" }]) };
      const list = { querySelectorAll: () => [row], contains: () => false };
      globalThis.document = { getElementById: () => list, querySelectorAll: () => [] };
      followFinder(bar);
      const type = (text) => { box.value = text; on.input(); return row.hidden; };
      console.log(JSON.stringify([["lamp", "brass", "bedroom", "attic"].map(type), [...asked]]));
      process.exit();
    """
    out = subprocess.run(["node", "-e", finder + page], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [[False, False, False, True], ["img, [title]:not(time)"]]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_a_swapped_part_gives_each_table_its_own_sort_and_a_select_its_own_choice():
    # the first table is gone from the answer; the others keep their own sorts, by id or by heads
    stub = "globalThis.document = {addEventListener() {}, querySelector() {}, querySelectorAll: () => []};"
    ask = """
        const sorted = [];
        words = (th) => th.text;
        sortable = () => {};
        sortBy = (th, down) => sorted.push([th.of, th.text, down]);
        const table = (of, id, ...sorts) => {
          const cols = ["Name", "Size"].map((text, i) => ({ of, text, contains: () => false,
            querySelector: () => ({}),
            getAttribute: (name) => (name === "aria-sort" ? sorts[i] : null) }));
          return { id, cols, querySelectorAll: () => cols };
        };
        let tables = [table("first", "a", null, "ascending"), table("second", "b", "descending"),
          table("third", "", null, "descending"), table("fourth", "", "ascending")];
        const options = [{ selected: true, defaultSelected: false },
          { selected: false, defaultSelected: true }];
        const panel = { options,
          querySelectorAll: (what) => what === "table" ? tables
            : what === "th" ? tables.flatMap((t) => t.cols) : [],
          replaceChildren() { tables = tables.slice(1).map((t) => table(t.cols[0].of, t.id)); } };
        swap(panel, { childNodes: [] });
        console.log(JSON.stringify([sorted, options.map((option) => option.selected)]));"""
    js = stub + (design.PATH / "app.js").read_text() + ask
    out = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [
        [["second", "Name", True], ["third", "Size", True], ["fourth", "Name", False]],
        [False, True],
    ]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize(
    "browser,expected",
    [("{}", [[], []]), ("{ share: async (what) => sent.push(what) }", [["can-share"], ["a\nb"]])],
    ids=["no share sheet", "a share sheet"],
)
def test_a_share_button_shows_only_where_there_is_a_share_sheet(browser, expected):
    js = (design.PATH / "app.js").read_text()
    part = js[
        js.index("// A button with data-share") : js.index("// A click on an enlarged picture")
    ]
    page = f"""
        const shown = [], sent = [];
        Object.defineProperty(globalThis, "navigator", {{ value: {browser} }});
        let press;
        globalThis.document = {{ documentElement: {{ classList: {{ add: (name) => shown.push(name) }} }},
          addEventListener: (_, f) => (press = f) }};
        {part}
        if (shown.length) press({{ target: {{ closest: () => ({{ dataset: {{ share: "a\\nb" }} }}) }} }});
        console.log(JSON.stringify([shown, sent.map((what) => what.text)]));"""
    out = subprocess.run(["node", "-"], input=page, capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == expected
    assert ":root:not(.can-share) button[data-share] {" in (design.PATH / "app.css").read_text()


def test_a_refresh_begun_before_a_search_is_dropped():
    # the only place that asks: the address is read before the fetch and checked before any swap
    js = (design.PATH / "app.js").read_text()
    body = js[js.index("async function refresh()") :]
    asked, fetched = body.index("const asked = location.href;"), body.index("await fetch(")
    dropped, swapped = body.index("location.href !== asked"), body.index("swap(panel, fresh)")
    assert asked < fetched < dropped < swapped


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize(
    "ascending",
    [
        ["-£5", "$9.50", "£80", "$459.98", "US$1,234", "unknown", ""],
        ["7% of market", "80% of market", "100% of market"],
        ["45 s", "16 min 5 s", "2 h 5 min", "6d 21h left", "–"],
        ["900 KB", "1.2 MB", "900 MB", "1 GB", "1,200 MB", "3 GB"],
        ["Mon 30 Nov 2026, 14:05", "Fri 4 Dec 2026, 09:00", "Fri 4 Dec 2026, 14:05", "unknown"],
        ["Fair", "good", "Great"],
        ["3 Body Problem", "2001 A Space Odyssey", "Alien"],
        ["7 bids", "12 bids", "1,200 bids"],
        ["0:45", "59:00", "1:02:03"],
        ["1.9.0", "1.10.0", "1.10.2"],
        ["just now", "5 min ago", "50 min ago", "2 h ago", "1 day ago", "3 days ago"],
        ["now", "in 5 h", "in 3 days"],
        ["1/3 33%", "4/6 67%", "5/7 71%", "4/5 80%"],
        ["Example\nhttps://example.test", "Example Club\nhttps://a.test", "Example News"],
        ["TV · 2026-11-29T09:00:00+00:00", "TV · 2026-12-06T09:00:00+00:00"],
        [
            "Mon 30 Nov 2026, 14:05",
            "Fri 4 Dec 2026, 09:00",
            "Never",
            "never",
            "Not set\nretry",
            "No date",
        ],
    ],
)
def test_a_column_sorts_by_what_its_cells_are_worth(ascending):
    stub = "globalThis.document = {addEventListener() {}, querySelector() {}, querySelectorAll: () => []};"
    ask = f"""
        const items = {json.dumps(ascending[::-1])}.map((text) => ({{ text, at: worth(text) }}));
        const texts = (down) => inOrder(items, down).map((i) => i.text);
        console.log(JSON.stringify([texts(false), texts(true)]));"""
    js = stub + (design.PATH / "app.js").read_text() + ask
    out = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, check=True)
    up, down = json.loads(out.stdout)
    empty = ("unknown", "", "–", "Never", "never", "Not set\nretry", "No date")
    known = [t for t in ascending if t not in empty]
    assert up[: len(known)] == known
    assert down[: len(known)] == known[::-1]  # and a cell with no value is last both ways


def test_a_pressed_toggle_is_filled_in_the_accent_or_the_colour_of_its_meaning():
    css = (design.PATH / "app.css").read_text()
    rule = css[css.index('.badge[aria-pressed="true"],\nbutton[aria-pressed="true"] {') :]
    rule = rule[: rule.index("}")]
    assert (
        "background: var(--pressed, var(--accent));" in rule and "color: var(--accent-ink);" in rule
    )
    for selector, token in (
        ('.rating button[value="good"]', "--color-ok"),
        ('.rating button[value="maybe"]', "--color-warn"),
        ('.rating button[value^="bad"]', "--color-bad"),
    ):
        block = css[css.index(selector) :]
        assert f"--pressed: var({token});" in block[: block.index("}")]


def test_clipped_controls_have_an_inset_ring_and_zoom_fills_the_tile():
    rule = APP.split(".ph:not(.whole) > .zoom {")[1].split("}")[0]
    for dimension in ["width", "height"]:
        assert f"{dimension}: 100%" in rule and f"min-{dimension}: 0" in rule
    focus = APP.split(".ph > .zoom:focus-visible,")[1].split("}")[0]
    assert ".tabs a:focus-visible" in focus and ".cell-link:focus-visible" in focus
    assert "outline-offset: -4px" in focus


# These read the sheet, not a page: they catch a rule removed or its selector gone stale. Only a
# browser can show that nothing is cut and that rows which fitted have not moved.


def test_cards_and_lists_keep_the_rules_that_stop_them_growing_past_their_box():
    link = re.search(r"\.cell-link,\n\.cell-body \{(.*?)\}", APP, re.S).group(1)
    assert "grid-template-columns: minmax(0, 1fr);" in link
    assert "overflow-wrap: break-word;" in link  # not anywhere: a name or price stays whole
    assert re.search(r"\.cell-link \.badge \{[^}]*white-space: normal;", APP)
    assert re.search(r"\.panel > \.plain > li > p \{\s*overflow-wrap: anywhere;", APP)
    # A card's top line and its shop rows: the second part goes underneath when the two do not fit.
    for row in (r"\.cell-link > \.cell-head", r"\.cell \.between"):
        assert re.search(rf"\n{row} \{{[^}}]*flex-wrap: wrap;", APP), row
        assert re.search(rf"\n{row} > \* \{{[^}}]*flex: 1 1 min-content;", APP), row
        assert re.search(rf"\n{row}::after \{{[^}}]*max-width: var\(--space-", APP), row


def test_only_a_full_time_matches_the_phone_rule_for_two_dates_side_by_side():
    jinja2 = pytest.importorskip("jinja2")
    env = jinja2.Environment(autoescape=True)
    pages.register(env, "okimono", [])
    macros = env.get_template("fieldkit_page.html").module
    rows = re.search(r"@media \(width <= 40rem\) \{\s*thead \{.*?\n\}", APP, re.S).group(0)
    # Each date goes under its label, and then the date itself wraps.
    full = re.escape('.when[datetime*="T"]:not([title])')
    assert re.search(rf"\+ td:has\(> {full}\) \{{\s*white-space: normal;", rows)
    assert re.search(rf"\n    > {full} \{{[^}}]*white-space: normal;", rows)

    def wraps(html):
        tag = html[: html.index(">")]
        return "T" in re.search(r'datetime="([^"]*)"', tag).group(1) and "title=" not in tag

    assert wraps(str(macros.when("2026-12-27 07:00:00")))
    assert not wraps(str(macros.when("2026-12-27 07:00:00", relative=True)))
    assert not wraps(str(macros.day("2026-12-27")))
