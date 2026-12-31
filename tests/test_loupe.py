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
