"""collect.run checks each listing by itself, and llm_cache.key takes any text."""

import hashlib
import json

from fieldkit import collect, llm_cache, seen
from fieldkit.db import DB

HALF = chr(0xD800)  # half of a surrogate pair, which UTF-8 cannot hold


def good(key="1"):
    return collect.Item(key, "A pen", f"https://s.test/{key}", "£1.00", "https://s.test/a.jpg")


def run(*items):
    return collect.run([("Shop", lambda: list(items))])[0]


def changed(**fields):
    item = good("2")
    for name, value in fields.items():
        setattr(item, name, value)
    return item


def only_the_good_one_is_kept(bad):
    got = run(good(), bad)
    assert got.error is None and [i.key for i in got.items] == ["1"]
    assert got.dropped == 1


def test_a_null_title_is_dropped():
    data = {"products": [{"id": 2, "title": None, "handle": "a"}]}
    only_the_good_one_is_kept(collect.shopify_items(data, "https://s.test")[0])


def test_a_woo_page_keeps_the_products_with_text_titles():
    product = {"id": 1, "name": "Pen &amp; ink", "permalink": "https://s.test/1"}
    page = [product, {**product, "id": 2, "name": None}]
    outcomes = collect.run([("Shop", lambda: collect.woo_items(page))])
    assert len(outcomes) == 1
    got = outcomes[0]
    assert got.error is None and got.dropped == 1
    assert [(i.key, i.name) for i in got.items] == [("1", "Pen & ink")]


def test_an_object_title_is_dropped():
    data = {"products": [{"id": 2, "title": {"en": "A pen"}, "handle": "a"}]}
    only_the_good_one_is_kept(collect.shopify_items(data, "https://s.test")[0])


def test_any_other_field_that_is_not_text_is_dropped():
    only_the_good_one_is_kept(changed(key=2))
    only_the_good_one_is_kept(changed(url=None))
    only_the_good_one_is_kept(changed(price=1.5))
    only_the_good_one_is_kept(changed(image={"src": "https://s.test/a.jpg"}))
    only_the_good_one_is_kept(changed(tags=["pen", None]))
    only_the_good_one_is_kept(changed(tags=None))


def test_an_address_that_does_not_parse_or_has_no_host_is_dropped():
    only_the_good_one_is_kept(changed(url="https://[x"))
    only_the_good_one_is_kept(changed(url="https:///p/2"))


def test_half_a_character_is_replaced_in_the_title_and_a_tag():
    got = run(changed(key="2?", name=f"A {HALF} pen", tags=[f"ink{HALF}", "brass"]))
    (item,) = got.items
    assert (item.key, item.name, item.tags) == ("2?", "A ? pen", ["ink?", "brass"])
    assert got.dropped == 0


def test_an_id_that_cannot_be_encoded_is_dropped_without_changing_an_existing_id(tmp_path):
    db = DB(tmp_path / "s.db", seen.SCHEMA)
    seen.commit(db, "Shop", ["2?"])
    original = good("2?")
    other = good("3")
    got = run(original, changed(key=f"2{HALF}"), other)
    assert got.dropped == 1 and got.items == [original, other]
    assert seen.fresh(db, "Shop", [i.key for i in got.items]) == ["3"]


def test_a_long_name_and_price_are_cut_and_the_listing_kept():
    name, price = "万🖋é" * collect.MAX_NAME, "9" * (collect.MAX_PRICE + 1)
    for _ in range(2):  # the same on every sweep
        got = run(changed(name=name, price=price))
        assert got.dropped == 0
        item = got.items[0]
        assert item.name == name[: collect.MAX_NAME] and item.name.encode().decode() == item.name
        assert item.price == price[: collect.MAX_PRICE]


def test_a_long_key_is_never_shortened_to_another_listings_key():
    key = "k" * collect.MAX_LINK
    got = run(changed(key=key), changed(key=key + "k"))
    assert [i.key for i in got.items] == [key] and got.dropped == 1


def test_a_long_photo_address_costs_only_the_photo():
    image = good().image.ljust(collect.MAX_LINK, "a")
    got = run(changed(image=image), changed(key="3", image=image + "a"))
    assert [i.image for i in got.items] == [image, ""] and got.dropped == 0


def test_a_name_and_price_at_the_limit_are_whole():
    name, price = "n" * collect.MAX_NAME, "9" * collect.MAX_PRICE
    item = run(changed(name=name, price=price)).items[0]
    assert (item.name, item.price) == (name, price)


def test_a_link_over_the_limit_is_dropped_and_one_at_the_limit_kept():
    link = "https://s.test/".ljust(collect.MAX_LINK, "a")
    assert run(changed(url=link)).items[0].url == link
    only_the_good_one_is_kept(changed(url=link + "a"))


def test_a_cut_listing_seen_before_is_not_new(tmp_path):
    db = DB(tmp_path / "s.db", seen.SCHEMA)
    long = "n" * (collect.MAX_NAME + 1)
    link = f"https://s.test/{long}"  # a page's key is its link
    seen.commit(db, "Shop", ["2", link])  # as a version with no limit recorded them
    rows = collect.page_items([[link, long, "https://s.test/a.jpg", long]])
    keys = [i.key for i in run(changed(name=long, price=long), *rows).items]
    assert keys == ["2", link] and not seen.fresh(db, "Shop", keys)


def test_good_listings_are_left_as_they_were():
    item = changed(name="Füller 万年筆 🖋", tags=["brass", "インク"])
    got = run(item)
    assert got.items == [item] and got.dropped == 0
    assert (item.name, item.tags) == ("Füller 万年筆 🖋", ["brass", "インク"])


def test_the_drops_are_counted_and_logged_without_their_text(caplog):
    got = run(good(), changed(name=["private title"]), changed(url="https://[private"))
    assert got.dropped == 2
    assert "source Shop: 2 of 3 listings dropped" in caplog.text
    assert "private" not in caplog.text


def test_a_shop_with_no_usable_listing_failed_and_the_next_is_still_read():
    got = collect.run([("Bad", lambda: [changed(name=None)]), ("Fine", lambda: [good()])])
    assert len(got) == 2
    bad, fine = got[0], got[1]
    assert bad.items is None and bad.error == "0 items (all 1 dropped)" and bad.dropped == 1
    assert fine.error is None and len(fine.items) == 1


# --- llm_cache.key ---
def plain_key(model, prompt, photos, system="", kind="json", extra=None, max_tokens=1500):
    """The key as versions up to 0.102.0 made it, with a strict UTF-8 encoding."""
    h = hashlib.sha256()
    if system or kind != "json" or extra:
        h.update(b"\xff" * 8)
        shape = json.dumps([extra or {}, max_tokens], sort_keys=True, default=str)
        for part in (kind.encode(), system.encode(), shape.encode()):
            h.update(len(part).to_bytes(8, "big") + part)
    for part in (model.encode(), prompt.encode()):
        h.update(len(part).to_bytes(8, "big") + part)
    for raw in photos:
        h.update(len(raw).to_bytes(8, "big") + hashlib.sha256(raw).digest())
    return h.hexdigest()


def test_the_key_of_ordinary_text_is_the_one_earlier_versions_made():
    for text in ("", "Is it?", "Füller, £45\n", "万年筆 🖋", "\x00 \ufffd"):
        assert llm_cache.key("m", text, [b"a"]) == plain_key("m", text, [b"a"])
        for kind in ("json", "text"):
            options = {"system": text, "kind": kind, "extra": {"stop": [text]}, "max_tokens": 9}
            assert llm_cache.key("m", text, **options) == plain_key("m", text, [], **options)


def test_half_a_character_in_the_prompt_or_the_system_message_has_a_key():
    keys = [
        llm_cache.key("m", f"a pen {HALF}"),
        llm_cache.key("m", f"a pen {chr(0xD801)}"),
        llm_cache.key("m", "a pen ?"),
        llm_cache.key("m", "a pen", system=HALF),
        llm_cache.key("m", "a pen", system="?"),
    ]
    assert len(set(keys)) == len(keys)
