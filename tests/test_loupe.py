"""The opt-in Loupe preview, including the plain HTML fallback."""

import pytest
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
