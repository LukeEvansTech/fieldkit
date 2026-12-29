"""app.js in a real browser: what a click, a letter or an answer does to the page.

One headless Chrome serves the whole file. Each test gives it a page and a script; the page runs
``app.js``, then the script, posts back what the script returned and waits for the next page, so
there is no driver to install. Set ``CHROME`` to a browser that is not in a usual place."""

import http.server
import json
import os
import queue
import shutil
import subprocess
import threading
import urllib.parse
from html import escape
from pathlib import Path

import pytest
from fieldkit import design, pages

PLACES = (
    os.environ.get("CHROME"),
    "google-chrome",
    "chromium",
    "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
CHROME = next((found for p in PLACES if p and (found := shutil.which(p))), None)

# ``until`` waits for something app.js does later. ``send`` is kept: a script may replace fetch.
HARNESS = """<script type="module">
const send = window.fetch.bind(window);
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const $ = (css) => document.querySelector(css);
const all = (css) => Array.from(document.querySelectorAll(css));
const text = (css) => all(css).map((el) => el.textContent.trim());
const shown = (css) => text(css + ":not([hidden])");
const type = (el, value) => {
  el.value = value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
};
const until = async (true_, what = true_) => {
  for (const end = Date.now() + 10000; !true_(); await sleep(10)) {
    if (Date.now() > end) throw new Error("never: " + what);
  }
};
let said;
try {
  said = { value: await (async () => { SCRIPT })() };
} catch (error) {
  said = { error: String(error) };
}
const next = await send("/done", { method: "POST", body: JSON.stringify(said) });
location.replace(await next.text());
</script>"""


class Browser:
    """The browser and the server it reads. ``answers`` maps a path to ``(status, body)`` or to a
    function of the request's fields giving one; ``asked`` lists ``(path, fields)``."""

    def __init__(self, profile: Path):
        self.said: queue.Queue = queue.Queue()
        self.pages: queue.Queue = queue.Queue()
        self.page, self.count = b"", 0
        self.answers: dict = {}
        self.asked: list = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, status, body, kind="text/html; charset=utf-8"):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # pylint: disable=invalid-name
                url = urllib.parse.urlsplit(self.path)
                if url.path.startswith("/design/"):
                    file = design.PATH / url.path.removeprefix("/design/")
                    kind = {".js": "text/javascript", ".css": "text/css"}.get(file.suffix, "")
                    self.reply(200, file.read_bytes(), kind)
                elif url.path.startswith("/page/"):
                    self.reply(200, outer.page)
                elif url.path == "/favicon.ico":  # Chrome asks when it likes, not a test
                    self.reply(404, b"")
                else:
                    self.answer(url.path, url.query)

            def do_POST(self):  # pylint: disable=invalid-name
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if self.path == "/done":
                    outer.said.put(json.loads(sent))
                    self.reply(200, outer.pages.get().encode())
                else:
                    self.answer(self.path, sent)

            def answer(self, path, sent):
                fields = dict(urllib.parse.parse_qsl(sent))
                outer.asked.append((path, fields))
                found = outer.answers.get(path, (404, ""))
                status, body = found(fields) if callable(found) else found
                self.reply(status, body.encode())

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.page = HARNESS.replace("SCRIPT", "").encode()
        # --no-sandbox: a container has none to give, and the only pages are the ones below
        self.chrome = subprocess.Popen(  # pylint: disable=consider-using-with
            [
                str(CHROME),
                "--headless=new",
                "--no-sandbox",
                "--no-first-run",
                "--disable-background-networking",
                "--disable-component-update",
                "--window-size=1200,900",
                f"--user-data-dir={profile}",
                f"{self.address}/page/0",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.lost = ""  # the test after which no page of ours was left to go on from
        try:
            self.said.get(timeout=90)
        except queue.Empty:
            self.close()
            raise

    def run(self, body: str, script: str, answers: dict | None = None, query: str = ""):
        """What ``script`` returned on a page of ``body``."""
        if self.lost:
            pytest.fail(f"the browser was lost in {self.lost}")
        self.answers, self.asked = answers or {}, []
        self.page = (
            '<!doctype html><html lang="en"><meta charset="utf-8"><title>t</title>'
            '<link rel="stylesheet" href="/design/app.css">'
            f'<script defer src="/design/app.js"></script><body>{body}'
            f"{HARNESS.replace('SCRIPT', script)}</body></html>"
        ).encode()
        self.count += 1
        self.pages.put(f"/page/{self.count}{query}")
        try:
            said = self.said.get(timeout=60)
        except queue.Empty:
            self.lost = os.environ["PYTEST_CURRENT_TEST"]
            pytest.fail("the page never answered: did app.js let it navigate away?")
        assert "error" not in said, said["error"]
        return said.get("value")

    def close(self):
        self.pages.put("about:blank")
        self.chrome.terminate()
        self.chrome.wait(timeout=30)
        self.server.shutdown()


@pytest.fixture(scope="module", name="browser")
def fixture_browser(tmp_path_factory):
    if CHROME is None:
        if os.environ.get("CI"):
            pytest.fail("no Chrome on this runner, so app.js went untested")
        pytest.skip("no Chrome here: set CHROME to one")
    it = Browser(tmp_path_factory.mktemp("chrome"))
    yield it
    it.close()


# --- forms and buttons ---------------------------------------------------------------------


def test_a_choice_applies_the_filters_and_typing_waits(browser):
    got = browser.run(
        """<form class="filters"><input name="q"><select name="s"><option>a<option>b</select>
        </form><form class="filters" method="post"><input type="checkbox" name="c"></form>""",
        """
        let sent = 0;
        addEventListener("submit", (e) => { sent += 1; e.preventDefault(); });
        const change = (el) => el.dispatchEvent(new Event("change", { bubbles: true }));
        change($("[name=q]"));
        const typed = sent;
        change($("[name=c]"));
        const posted = sent;
        change($("select"));
        return [typed, posted, sent];""",
    )
    assert got == [0, 0, 1]


def test_a_toggle_that_saves_itself_sends_its_form_as_it_is_ticked(browser):
    form = """<form action="/said" data-send onsubmit="event.preventDefault();
      window.sent = (window.sent || []).concat(new FormData(this).get('on'))">
      <input type="checkbox" name="on" value="1"></form>
      <form onsubmit="event.preventDefault(); window.other = 1"><input type="checkbox"></form>"""
    said = browser.run(
        form,
        "for (const el of [...all('input'), $('input')]) el.click(); return [sent, window.other];",
    )
    assert said == [["1", None], None]


def test_a_button_that_asks_first_stops_on_no(browser):
    got = browser.run(
        '<form><button data-confirm="Delete it?">Delete</button></form>',
        """
        const asked = [], sent = [];
        addEventListener("submit", (e) => { sent.push(1); e.preventDefault(); });
        for (const answer of [false, true]) {
          window.confirm = (words) => { asked.push(words); return answer; };
          $("button").click();
        }
        return [asked, sent.length];""",
    )
    assert got == [["Delete it?", "Delete it?"], 1]


def test_copy_uses_the_clipboard_and_a_field_without_one(browser):
    got = browser.run(
        '<button data-copy="one\ntwo" data-done="Copied">Copy</button>',
        """
        const button = $("button");
        let kept;
        const clipboard = (value) =>
          Object.defineProperty(navigator, "clipboard", { value, configurable: true });
        clipboard({ writeText: async (words) => { kept = words; } });
        button.click();
        await until(() => button.textContent === "Copied");
        button.textContent = "Copy";
        clipboard(undefined);
        document.execCommand = () => false;
        button.click();
        button.click();
        const fields = all("textarea.copied");
        return [kept, fields.length, fields[0].value, fields[0].ariaLabel];""",
    )
    assert got == ["one\ntwo", 1, "one\ntwo", "Copy"]


RATING = """<main data-live><div class="item"><span data-said>Not rated</span>
<form class="rating" method="post" action="/rate"><input type="hidden" name="seen" value="1">
<button name="rating" value="good" aria-pressed="false">Good</button>
<button name="rating" value="bad" aria-pressed="false">Bad</button></form></div></main>"""


def test_a_rating_is_recorded_in_place(browser):
    said = json.dumps({"rating": "good", "version": "2", "said": "Rated good"})
    got = browser.run(
        RATING,
        """
        $("[value=good]").click();
        const during = all("button").map((b) => b.disabled);
        await until(() => text("[data-said]")[0] === "Rated good");
        return [during, all("button").map((b) => b.ariaPressed), $("[name=seen]").value,
                all("button").some((b) => b.disabled)];""",
        {"/rate": (200, said)},
    )
    assert got == [[True, True], ["true", "false"], "2", False]
    assert browser.asked == [("/rate", {"seen": "1", "rating": "good"})]


@pytest.mark.parametrize("answer", [(409, "{}"), (200, "<p>Sign in</p>"), (200, "{}")])
def test_a_rating_not_recorded_posts_the_form_itself(browser, answer):
    got = browser.run(
        RATING,
        """
        let sent;
        addEventListener("submit", (e) => {
          if (!e.defaultPrevented) { sent = e.submitter.value; e.preventDefault(); }
        });
        $("[value=bad]").click();
        await until(() => sent);
        return [sent, text("[data-said]")[0]];""",
        {"/rate": answer},
    )
    assert got == ["bad", "Not rated"]


def test_a_choice_marked_plain_posts_the_form_with_no_request_first(browser):
    got = browser.run(
        RATING.replace('value="bad"', 'value="bad" data-plain'),
        """
        let sent;
        addEventListener("submit", (e) => {
          if (!e.defaultPrevented) { sent = e.submitter.value; e.preventDefault(); }
        });
        $("[value=bad]").click();
        await until(() => sent);
        return sent;""",
        {"/rate": (409, "{}")},
    )
    assert got == "bad" and browser.asked == []


def test_the_icon_chrome_asks_for_itself_is_not_a_request_of_the_page(browser):
    got = browser.run("", 'return (await send("/favicon.ico")).status;')
    assert got == 404 and browser.asked == []


# --- search --------------------------------------------------------------------------------

FINDER = """<div data-find="list" hidden><input type="search" name="q"></div>
<p class="chips"><a href="?s=new">New</a></p>
<table id="list"><tbody>
<tr><td>Pokémon</td></tr><tr><td colspan="1">a note on it</td></tr>
<tr><td>Luke’s hat</td></tr><tr><td><img alt="Blue vase" src="data:,"></td></tr>
<tr data-q="hidden words"><td>Other</td></tr></tbody></table>"""


def test_the_finder_hides_rows_that_lack_a_word(browser):
    got = browser.run(
        FINDER,
        """
        const seen = {};
        for (const words of ["pokemon", "note", "luke's", "vase", "words", "other", "zz", ""]) {
          type($("input"), words);
          seen[words] = [all("tr:not([hidden])").length, $("[role=status]").textContent];
        }
        return seen;""",
    )
    assert got == {
        "pokemon": [2, "1 of 4 shown"],  # with the note that belongs to it
        "note": [2, "1 of 4 shown"],
        "luke's": [1, "1 of 4 shown"],
        "vase": [1, "1 of 4 shown"],
        "words": [1, "1 of 4 shown"],
        "other": [0, "Nothing matches “other”"],  # data-q replaces the row's words
        "zz": [0, "Nothing matches “zz”"],
        "": [5, ""],
    }


def test_the_finder_keeps_the_search_in_the_address_and_links(browser):
    got = browser.run(
        FINDER,
        """
        const before = [$("[data-find]").hidden, $("input").value, all("tr:not([hidden])").length];
        type($("input"), "hat");
        await until(() => location.search === "?q=hat");
        const link = $(".chips a").search;
        type($("input"), "");
        await until(() => location.search === "");
        return [...before, link, $(".chips a").search];""",
        query="?q=vase",
    )
    assert got == [False, "vase", 1, "?s=new&q=hat", "?s=new"]


def test_the_finder_opens_a_fold_for_a_match_and_shuts_it_after(browser):
    got = browser.run(
        """<div data-find="list"><input type="search" name="q"></div><div id="list">
        <details id="a"><summary>A</summary><div><p class="item">red</p></div></details>
        <details id="b" open><summary>B</summary><div><p class="item">blue</p></div></details>
        </div>""",
        """
        const open = () => all("details").map((d) => d.open);
        type($("input"), "red");
        const during = open();
        type($("input"), "");
        return [during, open()];""",
    )
    assert got == [[True, True], [False, True]]


LIVE = """<form class="filters" method="get" action="/list" data-live="rows"><input type="search" name="q">
<button type="submit">Search</button></form><div id="rows">ROWS</div>"""


def live(*names):
    rows = "".join(f"<tr><td>{n}</td></tr>" for n in names)
    table = f"<table><thead><tr><th>Name</th></tr></thead><tbody>{rows}</tbody></table>"
    return LIVE.replace("ROWS", table if names else "<p>None</p>")


def test_a_live_search_swaps_the_rows_and_keeps_the_box_and_the_sort(browser):
    got = browser.run(
        live("b", "a", "c"),
        """
        $("th .sort").click();
        $("th .sort").click();
        const before = text("td");
        const box = $("input");
        box.focus();
        type(box, "x");
        await until(() => $("[role=status]").textContent);
        return [before, text("td"), document.activeElement === box, location.pathname +
                location.search, $("[role=status]").textContent, $("th").ariaSort];""",
        {"/list": (200, live("x1", "x3", "x2"))},
    )
    assert got == [
        ["c", "b", "a"],
        ["x3", "x2", "x1"],
        True,
        "/list?q=x",
        "Results for “x”",
        "descending",
    ]


def test_a_sort_stays_with_its_table_when_the_answer_lacks_the_one_before(browser):
    def table(head, *cells):
        rows = "".join(f"<tr><td>{c}</td></tr>" for c in cells)
        return f"<table><thead><tr><th>{head}</th></tr></thead><tbody>{rows}</tbody></table>"

    got = browser.run(
        LIVE.replace("ROWS", table("Name", "b", "a") + table("Price", "£2", "£1")),
        """
        all("th .sort")[1].click();
        type($("input"), "x");
        await until(() => $("[role=status]").textContent);
        return [text("td"), all("th").map((th) => th.ariaSort)];""",
        {"/list": (200, LIVE.replace("ROWS", table("Price", "£3", "£1", "£2")))},
    )
    assert got == [["£1", "£2", "£3"], ["ascending"]]


def test_a_newer_letter_drops_the_answer_to_an_older_one(browser):
    released = threading.Event()

    def answer(fields):
        if fields["q"] == "a":
            released.wait(20)
        return 200, live("for " + fields["q"])

    def release(_fields):
        released.set()
        return 200, ""

    got = browser.run(
        live("start"),
        """
        const asked = [];
        const real = window.fetch;
        window.fetch = (url, how) => { asked.push(String(url)); return real(url, how); };
        type($("input"), "a");
        await until(() => asked.length === 1);
        type($("input"), "ab");
        await until(() => text("td")[0] === "for ab");
        await real("/release");
        await sleep(200);
        return text("td");""",
        {"/list": answer, "/release": release},
    )
    assert got == ["for ab"]


@pytest.mark.parametrize("answer", [(500, ""), (200, "<p>Sign in</p>")])
def test_a_live_search_that_fails_says_so_and_keeps_the_rows(browser, answer):
    got = browser.run(
        live("kept"),
        """
        type($("input"), "x");
        await until(() => $("[role=status]").textContent);
        return [text("td"), $("[role=status]").textContent, location.search];""",
        {"/list": answer},
    )
    assert got == [["kept"], "Could not search. Press Enter to try again.", ""]


# --- sorting -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cells, up",
    [
        (["£1,200", "£9.50", "£80"], ["£9.50", "£80", "£1,200"]),
        (["2 h", "never", "45 min", "3 days"], ["45 min", "2 h", "3 days", "never"]),
        (["1.5 GB", "900 MB", "2 KiB"], ["2 KiB", "900 MB", "1.5 GB"]),
        (["1 Feb 2026", "3 Jan 2026", "20 Dec 2025"], ["20 Dec 2025", "3 Jan 2026", "1 Feb 2026"]),
        (["8/12", "1/10", "9/10"], ["1/10", "8/12", "9/10"]),
        (["Item 10", "item 9", "—", "Apple"], ["Apple", "item 9", "Item 10", "—"]),
    ],
)
def test_a_click_sorts_by_what_the_cells_are_worth(browser, cells, up):
    rows = "".join(f"<tr><td>{c}</td></tr>" for c in cells)
    got = browser.run(
        f"<table><thead><tr><th>Head</th></tr></thead><tbody>{rows}</tbody></table>",
        """
        $("th .sort").click();
        const up = text("td"), first = $("th").ariaSort;
        $("th .sort").click();
        return [up, first, text("td"), $("th").ariaSort];""",
    )
    empty = [c for c in up if c in ("never", "—")]  # last both ways
    down = [c for c in reversed(up) if c not in empty] + empty
    assert got == [up, "ascending", down, "descending"]


def test_a_note_across_the_columns_moves_with_its_row(browser):
    got = browser.run(
        """<table><thead><tr><th>N</th><th>Do</th></tr></thead><tbody>
        <tr><td>2</td><td><button>x</button></td></tr><tr><td colspan="2">about 2</td></tr>
        <tr><td>1</td><td><button>x</button></td></tr></tbody></table>
        <table class="form-table"><thead><tr><th>F</th></tr></thead>
        <tbody><tr><td>1</td></tr></tbody></table>""",
        """
        const heads = all(".sort").map((b) => b.textContent);
        $("th .sort").click();
        return [heads, all("table:first-of-type tr").slice(1).map((r) => r.cells[0].textContent)];""",
    )
    assert got == [["N"], ["1", "2", "about 2"]]  # no button over buttons, nor on a form's table


# --- the rest of the page ------------------------------------------------------------------


def test_tabs_that_do_not_fit_show_the_current_one_and_steps(browser):
    links = "".join(
        f'<a href="/{n}"{" aria-current=page" * (n == 38)}>Tab number {n}</a>' for n in range(40)
    )
    got = browser.run(
        f'<header class="top"><nav class="tabs">{links}</nav></header>',
        """
        const tabs = $(".tabs"), [earlier, later] = all(".tab-step");
        const inside = () => {
          const link = $("[aria-current]").getBoundingClientRect();
          const box = tabs.getBoundingClientRect();
          return link.left >= box.left && link.right <= box.right;
        };
        // The font can land after app.js has centred the tab: its observer centres it again at the
        // next frame, so a read straight away can come first.
        await until(inside, "the current tab in view");
        const at = tabs.scrollLeft;
        earlier.click();
        await until(() => tabs.scrollLeft < at);
        return [earlier.hidden, later.hidden, document.activeElement === document.body];""",
    )
    assert got == [False, False, True]


def test_tabs_that_fit_have_no_steps(browser):
    got = browser.run(
        '<header class="top"><nav class="tabs"><a href="/">One</a></nav></header>',
        'return all(".tab-step").map((b) => b.hidden);',
    )
    assert got == [True, True]


def runs(state, extra="", link=""):
    return f"""<nav class="tabs"><a href="/runs">Runs{extra}</a></nav><div class="row">
    <a href="/runs" data-runs-refresh="/runs"{link}>Refresh</a><span></span></div>
    <section data-runs-panel="last">{state}</section>
    <section data-runs-panel="form"><input value="typed"></section>"""


def test_the_runs_page_refreshes_what_is_only_read(browser):
    done = runs("Succeeded", '<b class="num">1</b>').replace("data-runs-refresh", "data-was")
    got = browser.run(
        runs("Running"),
        """
        $("[data-runs-panel=form] input").value = "mine";
        $("[data-runs-refresh]").click();
        await until(() => text("[data-runs-panel=last]")[0] === "Succeeded");
        return [$("[data-runs-panel=form] input").value, text(".tabs a")[0],
                $(".row span").textContent, location.search];""",
        {"/runs": (200, done)},
        query="?run=started",
    )
    assert got == ["mine", "Runs1", "Up to date.", ""]


def test_the_runs_page_waits_for_a_reader_and_survives_an_error(browser):
    fold = "<details><summary>Why</summary>{}</details>"
    got = browser.run(
        runs(fold.format("old")),
        """
        const said = () => $(".row span").textContent;
        $("details").open = true;
        $("[data-runs-refresh]").click();
        await until(() => said().includes("paused"));
        const during = $("details").textContent;
        $("details").open = false;
        window.fetch = async () => new Response("", { status: 502 });
        $("[data-runs-refresh]").click();
        await until(() => said().includes("Could not"));
        return [during, said()];""",
        {"/runs": (200, runs(fold.format("new")))},
    )
    assert got == ["Whyold", "Could not refresh. Trying again in 5 seconds."]


def test_a_key_press_zooms_an_enlarged_picture_and_back(browser):
    got = browser.run(
        """<button popovertarget="p">Open</button><div class="zoom-pop" popover id="p">
        <button class="zoom-out" popovertarget="p" popovertargetaction="hide"
        aria-label="Close Vase">x</button></div>""",
        """
        const pop = $("#p"), button = $(".zoom-out"), state = () =>
          [button.ariaPressed, button.ariaLabel, pop.matches(":popover-open")];
        pop.showPopover();
        await until(() => button.ariaPressed);
        const opened = state();
        button.click();
        const zoomed = state();
        button.click();
        return [opened, zoomed, state()];""",
    )
    label = "Zoom in on Vase"
    assert got == [["false", label, True], ["true", label, True], ["false", label, True]]


def drawn(template, **ctx):
    """``template`` drawn as an app's page would, with the macros as ``p``."""
    jinja2 = pytest.importorskip("jinja2")
    env = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=True)
    pages.register(env, "okimono", [("shelf", "Shelf", "/")])
    return env.from_string('{% import "fieldkit_page.html" as p %}' + template).render(**ctx)


def test_index_keeps_the_current_task_and_finds_visible_records(browser):
    html = drawn(
        '{% extends "fieldkit_base.html" %}{% block main %}'
        '<a class="cell-link" href="/book/1">&lt;Atlas&gt;</a>'
        '<a class="cell-link" href="https://other.example">Atlas</a>'
        '<a class="cell-link" href="/book/2" hidden>Atlas</a>'
        '<details><summary>More</summary><a class="cell-link" href="/closed">Atlas</a></details>'
        '<a class="cell-link" style="visibility:hidden" href="/invisible">Atlas</a>'
        '<a class="cell-link" href="/map" title="Old atlas"><img alt="Old atlas"></a>'
        '<a class="cell-link" href="/sign">Sign of the Times</a>'
        '<input id="other">{% endblock %}',
        tabs=[(key, key.title(), "/" + key) for key in ("new", "saved", "likes", "runs")],
        nav="runs",
        counts={"runs": 7},
        sign_out_url="/exit",
    )
    body = html.split("<body>")[1].split("</body>")[0]
    assert (
        browser.run(
            body,
            """
        const key = (el, k, shiftKey = false) => el.dispatchEvent(new KeyboardEvent("keydown",
          {key: k, shiftKey, bubbles: true, cancelable: true}));
        const dialog = $(".finder"), input = $(".finder input");
        key($("#other"), "/");
        const typing = !dialog.open;
        $(".tabs [aria-current] b").textContent = "8";
        $(".all-pages").click();
        const pages = text(".finder a");
        const status = $(".finder [role=status]");
        type(input, "nowhere");
        if (status.textContent !== "No matches") throw Error("empty result not announced");
        type(input, "atlas");
        if (status.textContent !== "2 matches. First match is <Atlas>") throw Error("count");
        const results = text(".finder a");
        key(input, "ArrowDown");
        const href = document.activeElement.pathname;
        document.activeElement.addEventListener("click", (e) => e.preventDefault());
        document.activeElement.click();
        if (dialog.open) throw Error("result left Quick find open");
        key(document.body, "/", true);
        const opened = dialog.open && input.value === "";
        const tasks = text(".primary a");
        type(input, "sign out");
        if (key(input, "Enter") || !dialog.open) throw Error("Enter did not guard Sign out");
        type(input, "sign");
        if (status.textContent !== "2 matches. First match is Sign of the Times") throw Error("rank");
        if ($(".finder a").pathname !== "/sign") throw Error("record must precede Sign out");
        $(".finder a").addEventListener("click", (e) => e.preventDefault());
        if (key(input, "Enter") || dialog.open) throw Error("Enter did not select the record");
        dialog.close();
        $(".fold-rail").click();
        const folded = $(".fold-rail").getAttribute("aria-expanded");
        $(".fold-rail").click();
        return [typing, pages, results, href, opened, tasks, folded];
        """,
        )
        == [
            True,
            ["New", "Saved", "Likes", "Runs 8", "Sign out"],
            ["<Atlas>", "Old atlas"],
            "/book/1",
            True,
            ["New", "Saved", "Runs 8"],
            "false",
        ]
    )


def test_index_sidebar_fits_long_names_and_remembers_the_fold(browser):
    page = drawn('{% extends "fieldkit_base.html" %}').replace("Okimono", "Contracthound")
    assert browser.run(
        f'<iframe width="1240" height="700" srcdoc="{escape(page)}"></iframe>',
        """
        const frame = $("iframe");
        const ready = () => frame.contentDocument.querySelector(".rail.ready");
        await until(ready);
        const rail = ready();
        const body = frame.contentDocument.body;
        const css = (node) => frame.contentWindow.getComputedStyle(node);
        const fits = css(rail).position === "fixed" && rail.scrollWidth === rail.clientWidth &&
          parseFloat(css(body).paddingLeft) === rail.offsetWidth;
        rail.querySelector(".fold-rail").click();
        frame.srcdoc = frame.srcdoc;
        await until(() => ready() && ready() !== rail);
        const folded = ready().classList.contains("collapsed");
        ready().querySelector(".fold-rail").click();
        return fits && folded;
        """,
    )


def test_index_phone_shows_a_live_count_in_place_of_its_icon(browser):
    page = drawn(
        '{% extends "fieldkit_base.html" %}',
        counts={"shelf": 12},
        nav="shelf",
    )
    assert browser.run(
        f'<iframe width="320" srcdoc="{escape(page)}"></iframe>',
        """
        const frame = $("iframe");
        await until(() => frame.contentDocument.querySelector(".rail.ready"));
        const find = (css) => frame.contentDocument.querySelector(css);
        const count = find(".tabs b");
        const icon = find(".tabs svg");
        const visible = count.offsetWidth > 0 && !icon.getClientRects().length;
        count.remove();
        return visible && !!icon.getClientRects().length && find(".mark").offsetHeight >= 44;
        """,
    )


def gallery(count, plans=0):
    """The gallery macro's own markup for ``count`` photos and ``plans`` floor plans."""
    return drawn(
        '{{ p.gallery(photos, "Oak", "oak", [("View floor plan", plans)]) }}',
        photos=[f"/photo-{n + 1}" for n in range(count)],
        plans=[f"/plan-{n + 1}" for n in range(plans)],
    )


# What the enlarged view of the gallery shows, and the ways to move it.
VIEW = """
const pop = $(".zoom-pop"), photo = $(".zoom-out"), controls = $(".photo-controls");
const at = () => [$(".zoom-full").getAttribute("src"), $(".photo-controls span").textContent];
const press = (label) => all("button").find((b) => b.textContent === label).click();
const key = (name, more = {}) => document.body.dispatchEvent(
  new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true, ...more }));
const touch = (type, down, up = down) => photo.dispatchEvent(new TouchEvent(type, {
  bubbles: true, cancelable: true,
  touches: down.map(([x, y], i) =>
    new Touch({ identifier: i, target: photo, clientX: x, clientY: y })),
  changedTouches: up.map(([x, y], i) =>
    new Touch({ identifier: i, target: photo, clientX: x, clientY: y })) }));
const swipe = (dx, dy = 0) => {
  touch("touchstart", [[300, 300]]);
  return !touch("touchend", [], [[300 + dx, 300 + dy]]); // whether the tap was held back
};
"""


def test_a_gallery_opens_one_view_and_its_buttons_step_round_both_ends(browser):
    got = browser.run(
        gallery(3),
        VIEW + """
        const before = getComputedStyle(controls).display;
        press("View all 3 photos");
        const seen = [pop.matches(":popover-open"), at(), photo.ariaLabel, $(".zoom-full").alt];
        const steps = ["Next", "Next", "Next", "Previous"].map((b) => (press(b), at()[1]));
        pop.hidePopover();
        $(".zoom").click(); // the photo says it enlarges the first one
        return [before, seen, steps, at(), pop.matches(":popover-open")];""",
    )
    assert got == [
        "none",
        [True, ["/photo-1", "1 of 3"], "Zoom in on photo 1 of 3", "Photo 1 of 3"],
        ["2 of 3", "3 of 3", "1 of 3", "3 of 3"],
        ["/photo-1", "1 of 3"],
        True,
    ]


def test_a_gallery_opens_at_its_floor_plan_and_goes_on_from_there(browser):
    got = browser.run(
        gallery(2, plans=1),
        VIEW + """
        press("View floor plan");
        const plan = at();
        press("Next");
        return [plan, at()];""",
    )
    assert got == [["/plan-1", "3 of 3"], ["/photo-1", "1 of 3"]]


def test_the_arrow_keys_step_a_gallery_only_while_it_is_open_and_whole(browser):
    got = browser.run(
        gallery(3),
        VIEW + """
        const shut = key("ArrowRight");
        press("View all 3 photos");
        const right = [key("ArrowRight"), at()[1]];
        key("ArrowLeft"); key("ArrowLeft");
        const left = at()[1];
        const chord = [key("ArrowRight", { altKey: true }), at()[1]];
        photo.click(); // zoomed in: the arrows scroll the photo and the controls are away
        const zoomed = [key("ArrowRight"), at()[1], getComputedStyle(controls).display];
        photo.click();
        return [shut, right, left, chord, zoomed, getComputedStyle(controls).display];""",
    )
    # a key left alone answers true
    assert got == [
        True,
        [False, "2 of 3"],
        "3 of 3",
        [True, "3 of 3"],
        [True, "3 of 3", "none"],
        "flex",
    ]


def test_a_swipe_steps_a_gallery_and_a_tap_a_scroll_or_a_pinch_does_not(browser):
    got = browser.run(
        gallery(3),
        VIEW + """
        press("View all 3 photos");
        const did = [swipe(-80), at()[1], swipe(80), at()[1]];
        const not = [swipe(-10), swipe(-60, 90)];
        touch("touchstart", [[300, 300], [400, 300]]);
        touch("touchend", [], [[100, 300]]);
        photo.click();
        not.push(swipe(-80)); // zoomed in, a finger pans the photo
        return [did, not, at()[1]];""",
    )
    assert got == [[True, "2 of 3", True, "1 of 3"], [False, False, False], "1 of 3"]


def test_a_swipe_the_browser_took_as_a_scroll_steps_once_and_is_not_cancelled(browser):
    got = browser.run(
        gallery(3),
        VIEW + """
        press("View all 3 photos");
        const cancelled = [];
        const { preventDefault } = Event.prototype;
        Event.prototype.preventDefault = function () {
          cancelled.push(this.cancelable);
          preventDefault.call(this);
        };
        touch("touchstart", [[300, 300]]);
        const to = new Touch({ identifier: 0, target: photo, clientX: 220, clientY: 300 });
        photo.dispatchEvent(new TouchEvent("touchend", {
          bubbles: true, cancelable: false, touches: [], changedTouches: [to] }));
        const scrolled = [cancelled.length, at()[1]];
        return [scrolled, swipe(-80), cancelled, at()[1]];""",
    )
    assert got == [[0, "2 of 3"], True, [True], "3 of 3"]


def test_the_buttons_of_a_gallery_stay_put_as_the_count_gains_a_digit(browser):
    got = browser.run(
        gallery(12),
        VIEW + """
        await document.fonts.ready;
        press("View all 12 photos");
        const places = () => all(".photo-controls .btn").map((b) => b.getBoundingClientRect().left);
        const first = places();
        press("Previous");
        return [at()[1], first.every((x, i) => Math.abs(x - places()[i]) < 0.5)];""",
    )
    assert got == ["12 of 12", True]


def test_a_gallery_view_keeps_one_size_and_fits_with_its_controls(browser):
    got = browser.run(
        gallery(2),
        VIEW + """
        press("View all 2 photos");
        const box = pop.getBoundingClientRect(), bar = controls.getBoundingClientRect();
        const next = all("button").find((b) => b.textContent === "Next");
        next.focus();
        const size = [box.width, box.height];
        next.click();
        const after = pop.getBoundingClientRect();
        return [box.top >= 0 && box.bottom <= innerHeight && box.left >= 0,
          bar.bottom <= box.bottom && bar.top >= photo.getBoundingClientRect().bottom,
          size[0] === after.width && size[1] === after.height,
          document.activeElement === next,
          Math.abs(all(".photo-controls .btn")[0].getBoundingClientRect().left - after.left -
            (after.right - next.getBoundingClientRect().right)) < 2];""",
    )
    assert got == [True, True, True, True, True]


# Acreage's own viewer from before the macro, as it stood; Subspy's is the same but for the plans.
OLD_VIEWER = (Path(__file__).parent / "fixtures" / "app_gallery.html.txt").read_text()


def test_an_app_that_still_has_its_own_viewer_is_left_to_it(browser):
    """A pin bump comes before the app drops its copy, and both build ``.photo-controls``."""
    got = browser.run(
        drawn(
            OLD_VIEWER,
            home={"photos": ["/photo-1", "/photo-2"], "floorplans": ["/plan-1"]},
            o={"name": "Oak"},
        ),
        """
        const errors = [];
        addEventListener("error", (event) => errors.push(event.message));"""
        + VIEW
        + """
        press("View all 2 photos");
        const seen = [at()[1]];
        key("ArrowRight"); seen.push(at()[1]);
        swipe(-80); seen.push(at()[1]);
        press("Next"); seen.push(at()[1]);
        pop.hidePopover();
        press("View floor plan"); seen.push(at()[1]);
        return [seen, errors];""",
    )
    assert got == [["1 of 3", "2 of 3", "3 of 3", "1 of 3", "3 of 3"], []]


def test_controls_with_no_photos_of_their_own_are_left_alone(browser):
    page = drawn("""{% call p.picture("/a.jpg", "Oak", full="/a.jpg", id="oak") %}
        <div class="photo-controls"><span>mine</span></div>{% endcall %}""")
    got = browser.run(
        page,
        """
        const errors = [];
        addEventListener("error", (event) => errors.push(event.message));"""
        + VIEW
        + """
        $(".zoom").click();
        const left = [key("ArrowRight"), swipe(-80)];
        return [pop.matches(":popover-open"), left, at(), errors];""",
    )
    assert got == [True, [True, False], ["/a.jpg", "mine"], []]


def test_a_picture_that_fails_leaves_the_story_the_line(browser):
    got = browser.run(
        '<img class="story-photo" src="/gone.jpg"><img id="other" src="/gone.jpg">',
        """
        await until(() => $(".story-photo").hidden);
        return $("#other").hidden;""",
    )
    assert got is False


def test_loupe_picks_from_this_page_and_remembers_only_the_fold(browser):
    from test_pages import render

    def results(*names):
        cards = render(
            '{{ p.loupe(items, "Browse", "Details") }}',
            items=[
                {
                    "name": name,
                    "price": "£1",
                    "href": "/" + name,
                    "pic": "/design/icons/okimono.png",
                }
                for name in names
            ],
        )
        return LIVE.replace("ROWS", cards)

    def answer(fields):
        return 200, results("four", "five") if fields["q"] == "more" else results()

    got = browser.run(
        # The page and its filter form share a path, as they do in the apps.
        '<script>history.replaceState(null, "", "/list")</script>'
        + render('{{ p.loupe_assets("test") }}')
        + results("one", "two", "three"),
        """
        await customElements.whenDefined("fk-loupe");
        const current = () => $(".loupe-slide:not([hidden]) h2").textContent;
        const box = $(".loupe-photo").getBoundingClientRect();
        const target = document.elementFromPoint(box.right - 50, box.top + box.height / 2);
        const corner = document.elementFromPoint(box.right - 1, box.top + 1);
        const result = [target.closest("a")?.pathname, !corner.closest(".loupe-art")];
        $('[data-step="-1"]').click();
        result.push(current());
        $(".loupe-strip a").dispatchEvent(
          new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })
        );
        result.push(current(), document.activeElement.pathname);
        all(".loupe-strip a")[1].click();
        result.push(current(), $(".loupe-position").textContent);
        $(".loupe-photo").dispatchEvent(new Event("error"));
        result.push($(".loupe-art").hidden);
        $("summary").click();
        await until(() => sessionStorage.getItem("fk-loupe:" + location.pathname) === "closed");
        type($("input"), "empty");
        await until(() => !$("fk-loupe"));
        type($("input"), "more");
        await until(() => $("fk-loupe"));
        result.push($("details").open, current());
        $("summary").click();
        $('[data-step="1"]').click();
        result.push(current());
        return result;
        """,
        {"/list": answer},
    )
    assert got == ["/one", True, "three", "one", "/one", "two", "2", True, False, "four", "five"]
