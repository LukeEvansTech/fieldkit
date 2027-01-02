"""The opt-in Loupe preview, including the plain HTML fallback."""

import pytest
from test_app_js import fixture_browser  # noqa: F401  # pylint: disable=unused-import
from test_pages import render

LOUPE = '{{ p.loupe(items, "Browse", "Details", tall=true) }}'


def test_loupe_follows_the_page_and_links_even_without_script():
    assert not render(LOUPE, items=[]).strip()
    items = [
        {
            "name": "First",
            "price": "£50",
            "href": "/one",
            "pic": "/a",
            "more": "Rate",
            "more_href": "/one#rate",
        },
        {"name": "Second", "price": "£30", "href": "/two", "pic": "/b"},
        {"name": "Third", "price": "Unknown", "href": "/three"},
    ]
    single = render(LOUPE, items=items[:1])
    assert 'href="/one#rate"' in single and "loupe-strip" not in single
    assert "loupe-back" not in single
    page = render(LOUPE, items=items)
    assert page.count('class="loupe-slide" hidden') == 2
    assert page.count('class="loupe-back-1"') == 1
    assert 'class="loupe-back-1" loading="lazy" src="/b"' in page
    assert 'referrerpolicy="no-referrer"' in page
    strip = page.split('class="loupe-strip"')[1]
    assert strip.index("/one") < strip.index("/two") < strip.index("/three")
    assert strip.count('aria-current="true"') == 1
    assert "Third" in strip and "Unknown" in strip


@pytest.mark.parametrize("bad", ["pic", "href", "more_href"])
def test_loupe_checks_every_link_including_the_hidden_slides(bad):
    item = {
        "name": "Card",
        "href": "/card",
        "price": "£2",
        "more": "Report",
        "more_href": "/report",
    }
    with pytest.raises(ValueError):
        render(LOUPE, items=[item, {**item, bad: "javascript:alert(1)"}])


def test_the_arrow_keys_step_a_loupe_from_anywhere_on_its_page(browser):
    items = [{"name": n, "price": "£1", "href": "/" + n} for n in ("one", "two", "three")]
    got = browser.run(
        render('{{ p.loupe_assets("test") }}{{ p.loupe(items, "Browse", "Details") }}', items=items)
        + """<input id="field"><button id="after">After</button>
        <div class="scroll" id="wide" tabindex="0"><div style="width: 9000px">wide</div></div>
        <div class="scroll" id="fits" tabindex="0">fits</div>
        <div id="pop" popover>photo</div><dialog>find</dialog>""",
        """
        await customElements.whenDefined("fk-loupe");
        const press = (el, key, more = {}) => {
          const left = el.dispatchEvent(
            new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...more })
          );
          return [$(".loupe-slide:not([hidden]) h2").textContent, left];
        };
        const body = document.body, right = "ArrowRight";
        $("#after").focus();
        const steps = [
          press(body, right), press(body, "ArrowLeft"), press(body, "ArrowLeft"),
          press($("#after"), right), press($("#fits"), right),
        ];
        const kept = document.activeElement.id;
        const not = [
          press($("#field"), right), press($("#wide"), right), press(body, right, { metaKey: true }),
        ];
        $("#pop").showPopover();
        not.push(press(body, right));
        $("#pop").hidePopover();
        $("dialog").showModal();
        not.push(press(body, right));
        $("dialog").close();
        const again = press(body, right);
        $("summary").click(); // folded away, there is nothing to step
        not.push(press(body, right));
        return [steps, kept, not, again];
        """,
    )
    # a key left alone answers true
    assert got == [
        [["two", False], ["one", False], ["three", False], ["one", False], ["two", False]],
        "after",
        [["two", True]] * 5 + [["three", True]],
        ["three", False],
    ]


def test_a_swipe_on_the_open_record_steps_a_loupe(browser):
    items = [{"name": n, "price": "£1", "href": "/" + n} for n in ("one", "two", "three")]
    got = browser.run(
        render(
            '{{ p.loupe_assets("test") }}{{ p.loupe(items, "Browse", "Details") }}'
            '<div id="lone">{{ p.loupe(items[:1], "One", "Details") }}</div>',
            items=items,
        ),
        """
        await customElements.whenDefined("fk-loupe");
        const open = () => $(".loupe-slide:not([hidden]) h2").textContent;
        const touch = (target, type, down, up = down) =>
          target.dispatchEvent(new TouchEvent(type, {
            bubbles: true, cancelable: true,
            touches: down.map(([x, y], i) =>
              new Touch({ identifier: i, target, clientX: x, clientY: y })),
            changedTouches: up.map(([x, y], i) =>
              new Touch({ identifier: i, target, clientX: x, clientY: y })) }));
        const swipe = (el, dx, dy = 0) => {
          touch(el, "touchstart", [[300, 300]]);
          // true when the tap that follows was held back
          return [!touch(el, "touchend", [], [[300 + dx, 300 + dy]]), open()];
        };
        const link = () => $(".loupe-slide:not([hidden]) h2 a");
        const steps = [
          swipe(link(), -80), swipe(link(), 80), swipe(link(), 80), swipe(link(), -80),
        ];
        const kept = document.activeElement === document.body;
        const not = [
          swipe(link(), -10), swipe(link(), -60, 90), swipe($(".loupe-strip a"), -80),
          swipe($("#lone h2 a"), -80),
        ];
        touch(link(), "touchstart", [[300, 300], [400, 300]]);
        touch(link(), "touchend", [], [[100, 300]]);
        return [steps, kept, not, open()];
        """,
    )
    assert got == [
        [[True, "two"], [True, "one"], [True, "three"], [True, "one"]],
        True,
        [[False, "one"]] * 4,
        "one",
    ]


WHOLE = '{{ p.loupe(items, "Browse", "Details", whole=true) }}'


def test_a_whole_loupe_shows_the_photo_one_line_and_the_rating():
    items = [
        {
            "name": "First",
            "price": "£50",
            "href": "/one",
            "pic": "/a",
            "kicker": "Shop",
            "more": "Rate",
            "more_href": "/one#rate",
            "rate": {"action": "/one/vote", "rated": "good", "fields": {"return": "/new"}},
        },
        {"name": "Second", "price": "£30", "href": "/two", "pic": "/b", "rate": {"action": "/2"}},
    ]
    page = render(WHOLE, items=items)
    assert 'class="loupe loupe-whole"' in page
    # the same photo behind itself, never a neighbour's
    assert page.count('class="loupe-blur"') == 2
    assert 'class="loupe-blur" loading="lazy" src="/a"' in page
    assert "Shop" not in page and "Details" not in page and "/one#rate" not in page
    first, second = page.split('class="loupe-slide"')[1:3]
    assert 'action="/one/vote"' in first and 'name="return" value="/new"' in first
    assert 'name="at" value="0"' in first and 'name="at" value="1"' in second
    assert 'value="good" data-plain aria-pressed="true"' in first
    assert "<kbd>G</kbd> Good" in page and "<kbd>↵</kbd> open" in page
    lone = render(WHOLE, items=[{"name": "Lone", "price": "£1", "href": "/lone"}])
    assert "<kbd>G</kbd>" not in lone and "<kbd>←</kbd>" not in lone and "<kbd>↵</kbd>" in lone
    assert "loupe-keys" not in render(LOUPE, items=items)


def test_the_keys_of_a_whole_loupe_rate_and_open_its_record(browser):
    items = [
        {"name": n, "price": "£1", "href": "/" + n, "rate": {"action": "/vote/" + n}}
        for n in ("one", "two", "three")
    ]
    got = browser.run(
        render(
            '{{ p.loupe_assets("test") }}' + WHOLE + '<input id="field">'
            '<div class="scroll" id="wide" tabindex="0"><div style="width: 9000px">wide</div></div>'
            '<div id="second">{{ p.loupe(items[::-1], "Other", "Details", whole=true) }}</div>'
            '<div id="plain">{{ p.loupe(items, "Plain", "Details") }}</div>',  # keys: its own
            items=items,
        ),
        """
        await customElements.whenDefined("fk-loupe");
        const done = [];
        let thrown = 0;
        addEventListener("error", () => { thrown += 1; });
        addEventListener("submit", (e) => {
          e.preventDefault();
          const form = e.target;
          done.push([new URL(form.action).pathname, e.submitter.value, form.elements.at.value]);
        });
        addEventListener("click", (e) => {
          const link = e.target.closest("h2 a");
          if (!link) return;
          e.preventDefault();
          done.push(["open", link.textContent]);
        });
        const press = (el, key, more = {}) => el.dispatchEvent(
          new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...more })
        );
        const body = document.body;
        press(body, "ArrowRight");
        const used = [press(body, "g"), press(body, "B"), press(body, "Enter")];
        const left = [
          press($("#field"), "g"), press(body, "g", { metaKey: true }),
          press($(".loupe-strip a"), "Enter"), press(body, "x"),
        ];
        left.push(press($("#wide"), "g"), press(body, "g", { repeat: true }));
        // inside a preview that shows no rating, the keys are not another's
        left.push(press($("#plain .loupe-strip a"), "g"));
        // from inside the second preview, its own record
        used.push(press($("#second .loupe-strip a"), "g"));
        $("summary").click(); // folded away, there is nothing to rate
        left.push(press(body, "g"));
        return [done, used, left, thrown];
        """,
    )
    # a key left alone answers true
    assert got == [
        [
            ["/vote/two", "good", "1"],
            ["/vote/two", "bad", "1"],
            ["open", "two"],
            ["/vote/three", "good", "0"],
        ],
        [False] * 4,
        [True] * 8,
        0,
    ]


def test_a_loupe_opens_once_at_the_place_a_rating_came_back_to(browser):
    items = [
        {"name": n, "price": "£1", "href": "/" + n, "rate": {"action": "/vote/" + n}}
        for n in ("one", "two", "three")
    ]
    page = '{{ p.loupe_assets("test") }}' + WHOLE
    open_ = """
        await customElements.whenDefined("fk-loupe");
        const open = (box) => box.querySelector(".loupe-slide:not([hidden]) h2").textContent;
    """
    # as the page loads: the preview that takes ratings opens there, and the place is gone
    got = browser.run(
        render(
            page + '<div id="plain">{{ p.loupe(items, "Plain", "Details") }}</div>', items=items
        ),
        open_ + 'return [open($("fk-loupe")), open($("#plain")), location.hash];',
        query="#at2",
    )
    assert got == ["three", "one", ""]
    # with nothing left to rate, the place does not wait for the next search
    assert browser.run(render(page, items=[]), "return location.hash;", query="#at1") == ""
    got = browser.run(
        render(page, items=items),
        open_ + """
        const markup = $("fk-loupe").outerHTML;
        const fresh = (hash, change = (text) => text) => {
          history.replaceState(null, "", hash);
          const box = document.createElement("div");
          box.innerHTML = change(markup); // a fresh result set is a new element
          document.body.append(box);
          return [open(box), location.hash];
        };
        const unrated = (text) => text.replace(/<form[^]*?<\\/form>/g, "");
        const lone = (text) => text.replace(/<div class="loupe-strip">[^]*?<\\/div>/, "");
        return [
          fresh("#at9"), fresh("#other"), fresh("#at1x"), fresh("#at1", lone),
          fresh("#at2", unrated),
        ];
        """,
    )
    assert got == [
        ["three", ""],
        ["one", "#other"],
        ["one", "#at1x"],
        ["one", ""],
        ["one", "#at2"],
    ]


def test_a_whole_loupe_measures_what_the_page_puts_above_it(browser):
    items = [
        {"name": n, "price": "£1", "href": "/" + n, "pic": "/design/icons/loupe.png"}
        for n in ("one", "two", "three")
    ]
    got = browser.run(
        # a box as tall as its contents, inside a page that may be no taller than the window
        '<div id="box"><div id="above" style="height: 300px"></div>'
        + render('{{ p.loupe_assets("test") }}' + WHOLE, items=items)
        + "</div>"
        + render('<div id="plain">' + LOUPE + "</div>", items=items),
        """
        await customElements.whenDefined("fk-loupe");
        const whole = $("fk-loupe.loupe-whole");
        await whole.querySelector(".loupe-photo").decode(); // a photo that failed has no height
        const read = () => [
          whole.style.getPropertyValue("--loupe-above"),
          `${Math.round(whole.getBoundingClientRect().top + scrollY)}px`,
          Math.round($(".loupe-slide:not([hidden])").getBoundingClientRect().height),
        ];
        const first = read();
        $("#above").style.height = "9000px"; // the page grows above it, with no resize
        const frame = () => new Promise((done) => requestAnimationFrame(done));
        const seen = async () => { await frame(); await frame(); await frame(); };
        let thrown = 0;
        addEventListener("error", () => { thrown += 1; });
        await seen();
        const later = read();
        $("#above").style.height = "0"; // and shrinks again
        await seen();
        return [
          first, later, $("#plain fk-loupe").style.getPropertyValue("--loupe-above"), read(),
          thrown,
        ];
        """,
    )
    first, later, plain, last, thrown = got
    assert thrown == 0  # the measure is written outside the observer's own delivery
    assert first[0] == first[1] and int(first[0][:-2]) >= 300
    assert later[0] == later[1] and int(later[0][:-2]) >= 9000
    assert last[0] == last[1] and int(last[0][:-2]) < 300
    # with no room left it stops at its least height, and a plain preview is not measured
    assert later[2] == 320 <= first[2] and plain == ""
