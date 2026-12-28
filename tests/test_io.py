"""collect, llm, mail and images, with the network stubbed."""

# Stubs keep the signatures of what they replace; the parsers return plain lists.
# pylint: disable=unused-argument,unbalanced-tuple-unpacking,protected-access

import email
import io
import json
import smtplib
import struct
import urllib.error
from unittest.mock import MagicMock

import pytest
from fieldkit import collect, images, llm, llm_cache, mail, net
from fieldkit.db import DB
from PIL import Image


def jpeg(colour="red", size=(800, 400), fmt="JPEG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, fmt)
    return out.getvalue()


# --- collect ---
WOO = [
    {
        "id": 501,
        "name": "Goku &amp; Broly 1/4",
        "permalink": "https://shop.test/product/goku",
        "prices": {"price": "45000", "currency_minor_unit": 2, "currency_symbol": "£"},
        "images": [{"src": "https://shop.test/goku.jpg"}],
        "categories": [{"name": "Dragon Ball"}],
        "tags": [{"name": "Pre-order"}],
    },
    {"id": 502, "name": "No price", "permalink": "https://shop.test/product/x", "prices": {}},
]


def test_woo_items_reads_price_photo_and_tags():
    a, b = collect.woo_items(WOO)
    assert (a.key, a.name, a.price) == ("501", "Goku & Broly 1/4", "£450.00")
    assert a.image == "https://shop.test/goku.jpg" and a.tags == ["Dragon Ball", "Pre-order"]
    assert (b.price, b.image, b.tags) == ("", "", [])


def woo_priced(price, minor):
    prices = {"price": price, "currency_minor_unit": minor, "currency_symbol": "£"}
    return [{**WOO[0], "prices": prices}]


@pytest.mark.parametrize(
    "minor, price",
    [(None, "£4,200,000.00"), (0, "£4,200,000.00"), ("2", "£42,000.00"), (6, "£4.20")],
)
def test_woo_items_takes_zero_to_six_decimal_places(minor, price):
    assert collect.woo_items(woo_priced("4200000", minor))[0].price == price


@pytest.mark.parametrize("minor", [-0.5, 1.5, 6.5])
def test_a_woo_price_requires_a_whole_number_of_decimal_places(minor):
    with pytest.raises(collect.CollectError, match="not a whole number"):
        collect.woo_items(woo_priced("45000", minor))


@pytest.mark.parametrize("minor", [-1, 7, "7", 1000])
def test_a_woo_shop_with_another_number_of_decimal_places_failed_and_the_next_is_read(minor):
    got = collect.run(
        [
            ("Odd", lambda: collect.woo_items(woo_priced("45000", minor))),
            ("Fine", lambda: collect.woo_items(WOO)),
        ]
    )
    assert got[0].items is None
    assert got[0].error == "currency_minor_unit is not between 0 and 6"
    assert got[1].error is None and len(got[1].items) == 2


def test_woo_reads_the_newest_pages(monkeypatch):
    asked = []

    def fake(url, timeout=40):
        asked.append(url)
        return json.dumps(WOO if "page=1" in url else [])

    monkeypatch.setattr(collect, "http_get", fake)
    assert len(collect.woo("https://shop.test/")) == 2
    assert (
        asked[0].startswith("https://shop.test/wp-json/wc/store/v1/products?") and len(asked) == 2
    )
    assert f"per_page={collect.PER_PAGE}&" in asked[0]


def test_woo_keeps_from_a_page_what_it_asked_for(monkeypatch):
    more = [dict(WOO[0], id=n) for n in range(collect.PER_PAGE + 30)]
    pages = {"page=1": more, "page=2": WOO}
    monkeypatch.setattr(
        collect, "http_get", lambda url, timeout=40: json.dumps(pages[url.rsplit("&", 1)[1]])
    )
    keys = [i.key for i in collect.woo("https://shop.test/")]
    assert keys == [str(n) for n in range(collect.PER_PAGE)] + ["501", "502"]


@pytest.mark.parametrize("last", ["{}", '""'])
def test_woo_requires_a_list_even_after_a_good_page(monkeypatch, last):
    pages = iter([json.dumps(WOO), last])
    monkeypatch.setattr(collect, "http_get", lambda url: next(pages))
    (got,) = collect.run([("Shop", lambda: collect.woo("https://shop.test/"))])
    assert got.items is None and got.error == "the feed is not a list of products"


def test_a_woo_feed_that_is_not_a_list_failed_and_the_next_is_read(monkeypatch):
    monkeypatch.setattr(collect, "http_get", lambda url, timeout=40: '{"code": "no_route"}')
    got = collect.run(
        [
            ("Odd", lambda: collect.woo("https://shop.test/")),
            ("Fine", lambda: collect.woo_items(WOO)),
        ]
    )
    assert got[0].items is None and got[0].error == "the feed is not a list of products"
    assert got[1].error is None and len(got[1].items) == 2


def test_woo_limits_each_page_before_decoding(monkeypatch):
    body = json.dumps(WOO, ensure_ascii=False).encode()
    sizes = []
    pages = iter([body, body + b" "])

    class Page(io.BytesIO):
        def read1(self, size=-1):
            sizes.append(size)
            return super().read1(size)

    monkeypatch.setattr(collect.shutil, "which", lambda _name: None)
    monkeypatch.setattr(net, "open_public", lambda *_a, **_kw: Page(next(pages)))
    with pytest.raises(collect.CollectError, match="size limit"):
        collect.woo(WOO[0]["permalink"], pages=2, limit=len(body))
    assert sizes == [len(body) + 1, 1, len(body) + 1]


@pytest.mark.parametrize("first, last, accepted", [(2, 2, True), (2, 3, False), (3, 2, False)])
def test_curl_limits_the_body_at_each_redirect(monkeypatch, first, last, accepted):
    url = WOO[0]["permalink"]
    answers = [b"x" * first + b"\n" + url.encode(), b"y" * last + b"\n"]
    processes = []

    def start(*_args, **_kw):
        process = MagicMock()
        process.__enter__.return_value = process
        process.wait.return_value = 0
        process.stdout.read.return_value = answers.pop(0)
        processes.append(process)
        return process

    monkeypatch.setattr(collect.shutil, "which", lambda _name: "curl")
    monkeypatch.setattr(net, "public_addresses", lambda *_args: [])
    monkeypatch.setattr(collect.subprocess, "Popen", start)
    if accepted:
        assert collect.http_get(url, limit=2) == "yy"
    else:
        with pytest.raises(collect.CollectError, match="size limit"):
            collect.http_get(url, limit=2)
        processes[-1].kill.assert_called_once()
    assert len(processes) == (1 if first > 2 else 2)
    for process in processes:
        process.stdout.read.assert_called_once_with(2 + 10_000)


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "2"])
def test_a_feed_limit_is_a_positive_byte_count(limit):
    with pytest.raises(ValueError, match="positive"):
        collect.woo(WOO[0]["permalink"], limit=limit)


def test_shopify_items_builds_the_product_url_and_takes_either_tag_form():
    data = {
        "products": [
            {
                "id": 9,
                "title": "GMK Set",
                "handle": "gmk-set",
                "product_type": "Keycaps",
                "tags": "group-buy, abs",
                "variants": [{"price": "120.00"}],
                "images": [{"src": "https://cdn.test/a.jpg"}],
            },
            {"id": 10, "title": "Bare", "handle": "bare", "tags": ["in-stock"]},
        ]
    }
    a, b = collect.shopify_items(data, "https://keys.test/")
    assert a.url == "https://keys.test/products/gmk-set" and a.price == "120.00"
    assert a.tags == ["Keycaps", "group-buy", "abs"] and a.key == "9"
    assert (b.price, b.image, b.tags) == ("", "", ["in-stock"])


def test_page_items_filters_rewrites_and_dedupes():
    rows = [
        ["https://s.test/p/one?ref=a", "One", "https://s.test/img/thumb/1.jpg", "£10"],
        ["https://s.test/p/one/", "One again", "https://s.test/img/thumb/1b.jpg", "£10"],
        ["https://s.test/about", "Logo", "https://s.test/img/thumb/logo.jpg", ""],
        ["https://s.test/p/two", "Two", "https://s.test/banner.jpg", ""],
    ]
    got = collect.page_items(rows, href_match=r"/p/", img_match=r"/img/", img_sub=("thumb", "full"))
    assert [(i.key, i.image) for i in got] == [
        ("https://s.test/p/one", "https://s.test/img/full/1.jpg")
    ]


def test_page_items_can_key_on_the_query_string():
    rows = [
        ["https://s.test/item?itemCode=1", "One", "https://s.test/1.jpg", ""],
        ["https://s.test/item?itemCode=2", "Two", "https://s.test/2.jpg", ""],
    ]
    assert len(collect.page_items(rows)) == 1
    assert [i.name for i in collect.page_items(rows, keep_query=True)] == ["One", "Two"]


def test_http_get_refuses_other_schemes():
    with pytest.raises(ValueError):
        collect.http_get("file:///etc/passwd")


def test_run_records_a_failure_and_an_empty_read_as_failures():
    def boom():
        raise TimeoutError("slow shop")

    got = collect.run(
        [
            ("Good", lambda: [collect.Item("1", "A", "https://s.test/1")]),
            ("Dead", boom),
            ("Empty", lambda: []),
        ]
    )
    good, dead, empty = got
    assert good.error is None and good.items[0].source == "Good"
    assert dead.items is None and dead.error == "TimeoutError"  # the type, never the text
    assert empty.items is None and "0 items" in empty.error


def test_run_drops_a_listing_whose_link_is_not_a_web_address():
    items = [
        collect.Item("1", "Good", "https://s.test/1", image="data:image/png;base64,AAAA"),
        collect.Item("2", "Bad", "javascript:alert(1)"),
        collect.Item("3", "Also bad", " JavaScript:alert(1)"),
    ]
    (got,) = collect.run([("Shop", lambda: items)])
    assert [(i.key, i.image) for i in got.items] == [("1", "")]
    (none,) = collect.run([("Shop", lambda: items[1:])])
    assert none.items is None and "0 items" in none.error


# --- llm ---
class FakeResponse:
    def __init__(self, body, headers=None):
        self.body, self.headers = json.dumps(body).encode(), headers or {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def answer(text):
    return {"choices": [{"message": {"content": text}}]}


def test_ask_sends_the_photo_and_counts_cost(monkeypatch):
    sent = {}

    def fake(req, timeout):
        sent["url"], sent["auth"] = req.full_url, req.get_header("Authorization")
        sent["body"] = json.loads(req.data)
        return FakeResponse(answer('Sure: {"ok": true}'), {"x-litellm-response-cost": "0.0125"})

    monkeypatch.setattr(llm._OPENER, "open", fake)
    model = llm.LLM("http://litellm.test/v1/", "k", "claude")
    assert model.ask("Is it?", [jpeg()]) == {"ok": True}
    assert sent["url"] == "http://litellm.test/v1/chat/completions" and sent["auth"] == "Bearer k"
    parts = sent["body"]["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "Is it?"}
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert (model.usage.calls, model.usage.cost) == (1, 0.0125)


def test_a_failed_call_is_none_not_an_answer(monkeypatch, caplog):
    def fake(req, timeout):
        raise OSError("connection refused with key k-secret")

    monkeypatch.setattr(llm._OPENER, "open", fake)
    model = llm.LLM("http://litellm.test/v1", "k-secret", "claude")
    assert model.complete("x") is None and model.ask("x") is None
    assert model.usage.calls == 0 and "k-secret" not in caplog.text


def test_a_redirect_is_refused_and_an_answer_that_is_not_text_is_none(monkeypatch):
    handler = llm._NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "http://elsewhere.test/") is None
    parts = [{"type": "text", "text": "{}"}]
    monkeypatch.setattr(llm._OPENER, "open", lambda req, timeout: FakeResponse(answer(parts)))
    assert llm.LLM("http://litellm.test/v1", "k", "claude").ask("x") is None


def test_a_photo_gone_from_the_volume_is_none_not_a_crash(tmp_path):
    model = llm.LLM("http://litellm.test/v1", "k", "claude")
    assert model.ask("x", [tmp_path / "gone.jpg"]) is None and model.usage.calls == 0


def test_an_answer_without_json_is_none_and_off_without_a_url(monkeypatch):
    monkeypatch.setattr(llm._OPENER, "open", lambda req, timeout: FakeResponse(answer("no")))
    assert llm.LLM("http://litellm.test/v1", "k", "claude").ask("x") is None
    assert llm.parse_json("[1, 2]") is None
    assert llm.LLM("http://[broken/v1", "k", "claude").complete("x") is None
    off = llm.LLM("", "", "claude")
    assert off.on is False and off.complete("x") is None


# --- llm_cache ---
def test_the_same_question_is_asked_once_and_a_failure_is_not_stored(tmp_path, monkeypatch):
    db = DB(tmp_path / "c.db", llm_cache.SCHEMA)
    replies = [OSError("down"), answer('{"ok": true}')]

    def fake(req, timeout):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return FakeResponse(r)

    monkeypatch.setattr(llm._OPENER, "open", fake)
    model = llm.LLM("http://litellm.test/v1", "k", "claude")
    photo = tmp_path / "p.jpg"
    photo.write_bytes(jpeg())
    assert llm_cache.ask(db, model, "Is it?", [photo]) is None  # the failure
    assert llm_cache.ask(db, model, "Is it?", [photo]) == {"ok": True}  # asked again
    assert llm_cache.ask(db, model, "Is it?", [photo]) == {"ok": True}  # from the cache
    assert model.usage.calls == 1 and not replies
    assert llm_cache.ask(db, model, "Is it?", [tmp_path / "gone.jpg"]) is None


def test_a_refused_model_call_logs_its_status_and_not_its_text(monkeypatch, caplog):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "bad key sk-secret", {}, None)

    monkeypatch.setattr(llm._OPENER, "open", refuse)
    assert llm.LLM("http://litellm.test/v1", "sk-secret", "claude").complete("Hi") is None
    assert "llm call failed: HTTPError 401" in caplog.text
    assert "secret" not in caplog.text and "litellm.test" not in caplog.text


def test_the_key_changes_with_the_model_the_prompt_and_the_photo():
    base = llm_cache.key("claude", "Is it?", [b"a"])
    others = [
        llm_cache.key("other", "Is it?", [b"a"]),
        llm_cache.key("claude", "Is it not?", [b"a"]),
        llm_cache.key("claude", "Is it?", [b"b"]),
        llm_cache.key("claude", "Is it?", [b"a", b"a"]),
        llm_cache.key("claudeIs", " it?", [b"a"]),
    ]
    assert base == llm_cache.key("claude", "Is it?", [b"a"]) and base not in others
    assert len(set(others)) == len(others)


# --- mail ---
class FakeSMTP:
    sent: list = []
    refuse: dict = {}

    def __init__(self, host, port, timeout):
        self.where = (host, port)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def has_extn(self, name):
        return False

    def send_message(self, msg):
        FakeSMTP.sent.append((self.where, msg))
        return FakeSMTP.refuse


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.refuse = [], {}
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def test_send_carries_the_photo_inline(smtp):
    photos = mail.Photos(domain="okimono")
    assert photos.add("a.jpg", mail.thumb(jpeg())) is True
    assert photos.add("gone.jpg", None) is False and photos.src("gone.jpg") == ""
    html = f'<img src="{photos.src("a.jpg")}">'
    res = mail.send(
        "smtp.test",
        25,
        "noreply@example.test",
        "me@example.test",
        "3 new",
        html,
        "3 new",
        photos,
        "Okimono",
    )
    assert res == "sent"
    where, msg = smtp.sent[0]
    assert where == ("smtp.test", 25) and msg["From"] == "Okimono <noreply@example.test>"
    parsed = email.message_from_bytes(msg.as_bytes())
    inline = [p for p in parsed.walk() if p.get_content_type() == "image/jpeg"]
    assert len(inline) == 1 and inline[0]["Content-ID"].strip("<>") == photos.src("a.jpg")[4:]


def noisy(side=1100) -> bytes:
    """A photo that does not compress away: about 250 KB."""
    out = io.BytesIO()
    Image.effect_noise((side, side), 60).convert("RGB").save(out, "JPEG", quality=60)
    return out.getvalue()


def post(photos, html="<p>h</p>"):
    return mail.send("smtp.test", 25, "a@x.test", "b@x.test", "3 new", html, "t", photos)


def test_a_mail_too_big_for_the_relay_is_sent_with_its_last_photos_smaller(smtp):
    photos, raw = mail.Photos(limit=99), noisy()
    for n in range(12):
        photos.add(str(n), raw)
    assert len(raw) * 12 * 4 / 3 > mail.MAX_BYTES
    assert post(photos) == "sent"
    wire = smtp.sent[0][1].as_bytes()
    assert mail.MAX_BYTES * 0.8 < mail._wire(smtp.sent[0][1]) <= mail.MAX_BYTES
    parts = [
        p for p in email.message_from_bytes(wire).walk() if p.get_content_type() == "image/jpeg"
    ]
    sides = [Image.open(io.BytesIO(p.get_payload(decode=True))).width for p in parts]
    assert sides == sorted(sides, reverse=True) and sides[0] > sides[-1]
    assert [p["Content-ID"][1:-1] for p in parts] == [c for c, _ in photos.parts.values()]
    assert all(data == raw for _, data in photos.parts.values())  # the app's own are untouched


def test_photos_that_fit_are_sent_as_they_are(smtp):
    photos, raw = mail.Photos(), noisy()
    photos.add("a", raw)
    assert post(photos) == "sent"
    part = [p for p in smtp.sent[0][1].walk() if p.get_content_type() == "image/jpeg"][0]
    assert part.get_content() == raw


def test_a_mail_that_cannot_fit_fails_aloud(smtp):
    photos = mail.Photos()
    photos.add("rubbish", b"x" * mail.MAX_BYTES)  # not an image, so it cannot be shrunk
    assert post(photos) == "failed: the mail is too big (4.0 MB)" and not smtp.sent


def test_a_photo_just_over_the_room_is_shrunk_not_refused(smtp, monkeypatch):
    raw = noisy()
    for over in range(0, 2000, 100):
        photos = mail.Photos()
        photos.add("a", raw)
        monkeypatch.setattr(mail, "MAX_BYTES", len(raw) * 78 // 57 + over)
        assert post(photos) == "sent"


def test_the_size_is_what_smtplib_sends():
    msg = mail.EmailMessage()
    msg["Subject"] = "3 new"
    msg.set_content("From here\n" * 50)
    sent = []
    relay = smtplib.SMTP(local_hostname="localhost")
    relay.ehlo_or_helo_if_needed = lambda: None  # type: ignore[method-assign]
    relay.sendmail = lambda a, b, data, *_: sent.append(data)  # type: ignore[method-assign]
    relay.send_message(msg, "a@x.test", ["b@x.test"])
    assert mail._wire(msg) == len(sent[0])


def test_a_sender_outside_ascii_is_still_sent(smtp):
    assert mail.send("smtp.test", 25, "a@ö.test", "b@x.test", "é", "<p>é</p>", "t") == "sent"


@pytest.mark.parametrize("tiff", [b"rubbish!", b"II*\x00\x08"])
def test_a_photo_whose_exif_is_broken_is_still_a_photo(tiff):
    out = io.BytesIO()
    Image.new("RGB", (40, 20)).save(out, "JPEG", dpi=(72, 72), exif=b"Exif\x00\x00" + tiff)
    with pytest.raises((SyntaxError, struct.error)):
        images.ImageOps.exif_transpose(Image.open(out))
    assert Image.open(io.BytesIO(images.as_jpeg(out.getvalue()))).size == (40, 20)


def test_html_gmail_would_cut_short_is_sent_with_a_warning(smtp, caplog):
    assert post(None, "x" * mail.CLIPPED) == "sent" and not caplog.records
    assert post(None, "é" * (mail.CLIPPED // 2 + 1)) == "sent" and "Gmail" in caplog.text


def test_half_a_character_in_a_name_or_the_subject_is_sent_as_a_question_mark(smtp):
    name = "Vase \ud83d"
    args = ("smtp.test", 25, "a@x.test", "b@x.test")
    assert mail.send(*args, "1 new", f"<p>{name}</p>", name) == "sent"
    assert mail.send(*args, name, "<p>h</p>", "t") == "sent"
    msg = smtp.sent[0][1]
    assert msg.get_body(("html",)).get_content().strip() == "<p>Vase ?</p>"
    assert msg.get_body(("plain",)).get_content().strip() == "Vase ?"
    assert smtp.sent[1][1]["Subject"] == "Vase ?"


def test_an_address_that_cannot_be_encoded_stops_the_send(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("opened a connection")

    monkeypatch.setattr(mail.smtplib, "SMTP", unexpected)
    bad = f"a{chr(0xD800)}@x.test"
    for sender, to in ((bad, "b@x.test"), ("a@x.test", bad)):
        result = mail.send("smtp.test", 25, sender, to, "subject", "<p>h</p>", "t")
        assert mail.outcome(result) == mail.Outcome.INVALID


def test_photos_stop_at_the_limit():
    photos = mail.Photos(limit=1)
    assert photos.add("a", b"x") and not photos.add("b", b"y") and photos.add("a", b"x")


def test_a_refused_recipient_or_a_dead_relay_is_a_failure(smtp, monkeypatch):
    smtp.refuse = {"me@example.test": (550, b"no")}
    args = ("smtp.test", 25, "noreply@example.test", "me@example.test", "s", "<p>h</p>", "t")
    assert mail.send(*args) == "failed: 1 recipient(s) refused"

    def dead(host, port, timeout):
        raise smtplib.SMTPConnectError(421, "down")

    monkeypatch.setattr(mail.smtplib, "SMTP", dead)
    assert mail.send(*args) == "failed: SMTPConnectError"


def test_a_one_off_send_distinguishes_total_and_partial_refusal(smtp, monkeypatch, caplog):
    args = (
        "relay.example",
        25,
        "from@example",
        "a@example, b@example",
        "Update",
        "<p>Hi</p>",
        "Hi",
    )
    accepted = mail.send(*args)
    assert [msg["To"] for _, msg in smtp.sent] == ["a@example", "b@example"]

    def one_refused(_smtp, msg):
        if msg["To"] == "b@example":
            raise smtplib.SMTPRecipientsRefused({"b@example": (550, b"private reason")})

    monkeypatch.setattr(smtp, "send_message", one_refused)
    partial = mail.send(*args)

    def all_refused(*_a):
        raise smtplib.SMTPRecipientsRefused({"b@example": (550, b"private reason")})

    monkeypatch.setattr(smtp, "send_message", all_refused)
    denied = mail.send(*args)
    assert accepted == "sent" and mail.outcome(accepted) is mail.Outcome.ACCEPTED
    assert partial == "failed: 1 recipient(s) refused"
    assert mail.outcome(partial) is mail.Outcome.PARTIAL
    assert denied == "failed: SMTPRecipientsRefused"
    assert mail.outcome(denied) is mail.Outcome.REJECTED
    assert "private reason" not in caplog.text and "b@example" not in caplog.text


@pytest.mark.parametrize(
    "reason",
    [
        "SMTPConnectError",
        "SMTPHeloError",
        "SMTPSenderRefused",
        "SMTPDataError",
        "ConnectionRefusedError",
        "gaierror",
    ],
)
def test_saved_refusals_are_distinct_from_unknown_failures(reason):
    assert mail.outcome(f"failed: {reason}") is mail.Outcome.REJECTED
    assert mail.outcome(f"failed: {reason} detail") is mail.Outcome.UNCONFIRMED


@pytest.mark.parametrize(
    "exc, expected",
    [
        (TimeoutError("private timeout"), mail.Outcome.UNCONFIRMED),
        (smtplib.SMTPServerDisconnected("private disconnect"), mail.Outcome.UNCONFIRMED),
        (OSError("private detail"), mail.Outcome.UNCONFIRMED),
        (smtplib.SMTPDataError(-1, b"private malformed reply"), mail.Outcome.UNCONFIRMED),
        (smtplib.SMTPDataError(451, b"private error"), mail.Outcome.REJECTED),
        (smtplib.SMTPDataError(554, b"private error"), mail.Outcome.REJECTED),
    ],
)
def test_a_lost_reply_is_distinct_from_rejected_data(smtp, monkeypatch, caplog, exc, expected):
    def broken(*_a):
        raise exc

    monkeypatch.setattr(smtp, "send_message", broken)
    result = post(None)
    assert mail.outcome(result) is expected
    assert "private" not in result + caplog.text


def test_a_malformed_or_disabled_message_is_not_a_relay_rejection():
    assert mail.outcome("off") is mail.Outcome.OFF
    assert mail.outcome("failed: ValueError") is mail.Outcome.INVALID
    assert mail.outcome("failed: the mail is too big (8.5 MB)") is mail.Outcome.INVALID
    for result in (None, "", "failed: delivery unconfirmed", "failed: SMTPException", "unexpected"):
        assert mail.outcome(result) is mail.Outcome.UNCONFIRMED


def test_a_subject_with_a_line_break_is_a_failure_not_a_crash(smtp):
    res = mail.send(
        "smtp.test", 25, "a@example.test", "b@example.test", "one\ntwo", "<p>h</p>", "t"
    )
    assert res.startswith("failed: ") and not smtp.sent


def test_thumb_shrinks_and_survives_rubbish(tmp_path):
    small = Image.open(io.BytesIO(mail.thumb(jpeg(), side=100)))
    assert max(small.size) == 100
    f = tmp_path / "p.png"
    f.write_bytes(jpeg(fmt="PNG"))
    assert mail.thumb(f)[:3] == b"\xff\xd8\xff"
    assert mail.thumb(b"not an image") is None


# --- images ---
def test_as_jpeg_converts_a_png_served_under_any_name():
    out = images.as_jpeg(jpeg(fmt="PNG"), max_side=200)
    assert out[:3] == b"\xff\xd8\xff" and max(Image.open(io.BytesIO(out)).size) == 200
    assert images.as_jpeg(b"<html>blocked</html>") is None


def test_store_names_by_content_and_download_survives_a_dead_url(tmp_path, monkeypatch, caplog):
    raw = jpeg()
    name = images.store(raw, tmp_path)
    assert name.endswith(".jpg") and images.store(raw, tmp_path) == name
    assert max(Image.open(tmp_path / name).size) == images.MAX_SIDE
    with pytest.raises(ValueError):
        images.store(b"nope", tmp_path)
    with pytest.raises(ValueError):
        images.fetch("file:///etc/passwd")

    monkeypatch.setattr(images, "fetch", lambda url, referer="": raw)
    assert images.download("https://s.test/a.jpg", tmp_path) == name

    def dead(url, referer=""):
        raise OSError("gone")

    monkeypatch.setattr(images, "fetch", dead)
    assert images.download("https://s.test/a.jpg?sig=secret-token", tmp_path) == ""
    assert "s.test" in caplog.text and "secret-token" not in caplog.text
    assert images.download("", tmp_path) == ""
    assert images.download("https://[broken/a.jpg", tmp_path) == ""


def test_a_sideways_photo_is_turned_upright():
    out = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation: rotate 90 degrees to display
    Image.new("RGB", (80, 40), "red").save(out, "JPEG", exif=exif)
    assert Image.open(io.BytesIO(images.as_jpeg(out.getvalue()))).size == (40, 80)
    assert Image.open(io.BytesIO(mail.thumb(out.getvalue()))).size == (40, 80)


def test_an_image_that_claims_to_be_enormous_is_not_an_image(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # the 800x400 test photo is 320 times that
    assert images.as_jpeg(jpeg()) is None and mail.thumb(jpeg()) is None


# --- found by the audit of v0.4.0 ---
def public(monkeypatch, address="93.184.216.34"):
    monkeypatch.setattr(
        net.socket, "getaddrinfo", lambda host, port, **k: [(2, 1, 6, "", (address, port))]
    )


def test_a_photo_link_in_the_shops_own_language_is_fetched(monkeypatch):
    public(monkeypatch)
    asked = []

    def fake(req, timeout):
        asked.append((req.full_url, req.get_header("Referer"), req.get_header("User-agent")))
        return io.BytesIO(b"bytes")

    monkeypatch.setattr(net._OPENER, "open", fake)
    monkeypatch.setattr(net, "_AGENT", ["fieldkit"])
    net.set_agent("okimono/1 (+https://example.test/okimono)")
    got = images.fetch("https://s.test/图 1.jpg?v=é&k=a%20b", referer="https://s.test/商品")
    assert got == b"bytes"
    url, referer, agent = asked[0]
    assert url == "https://s.test/%E5%9B%BE%201.jpg?v=%C3%A9&k=a%20b"  # encoded once, not twice
    assert referer == "https://s.test/%E5%95%86%E5%93%81" and agent.startswith("okimono/1")


@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "169.254.169.254", "100.64.0.1"])
def test_a_photo_link_into_the_cluster_is_refused(monkeypatch, address):
    public(monkeypatch, address)
    monkeypatch.setattr(net.socket, "create_connection", lambda *a, **k: pytest.fail("connected"))
    for link in ("http://litellm.ai.svc/key", "https://looks-public.test/a.jpg"):
        with pytest.raises(ValueError, match="public"):
            images.fetch(link)


def test_only_web_links_are_opened_whatever_a_redirect_names():
    for link in ("ftp://127.0.0.1/private.jpg", "file:///etc/passwd"):
        with pytest.raises(urllib.error.URLError):
            net._OPENER.open(link, timeout=1)


def test_the_address_checked_is_the_address_connected_to(monkeypatch):
    answers = iter(["93.184.216.34", "127.0.0.1"])  # a host that changes its answer

    def resolve(host, port, **k):
        return [(2, 1, 6, "", (next(answers), port))]

    went = []

    def connect(address, *a, **k):
        went.append(address)
        raise OSError("stop here")

    monkeypatch.setattr(net.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(net.socket, "create_connection", connect)
    with pytest.raises(OSError):
        images.fetch("http://rebind.test/a.jpg")
    assert went == [("93.184.216.34", 80)]


def test_the_first_object_in_an_answer_is_the_answer():
    assert llm.parse_json('Looking at {the photo}: {"keep": true}') == {"keep": True}
    two = '{"drop": true, "extra": {}}\n\nCorrection:\n\n{"drop": false}'
    assert llm.parse_json(two) == {"drop": True, "extra": {}}
    assert llm.parse_json("{ not json") is None and llm.parse_json("[1, 2]") is None
    cut_off = '{"results": [{"keep": true}, {"keep": false}'
    assert llm.parse_json(cut_off) is None  # a fragment is not the answer
    assert llm.parse_json('{"results": [{"keep": true}], "reason": "unfinished') is None
    assert llm.parse_json('[{"keep": true}, {"keep": false}') is None
    assert llm.parse_json('See note [1]: {"keep": true}') == {"keep": True}
    assert llm.parse_json('The label contains "[". {"keep": true}') == {"keep": True}
    assert llm.parse_json(json.dumps(['"]', {"keep": True}, {"keep": False}])) is None
    assert llm.parse_json('{"say": "a \\"quoted\\" } brace"}') == {"say": 'a "quoted" } brace'}
    assert llm.parse_json('{broken {"keep": true}} then {"keep": false}') == {"keep": False}


def test_a_complete_answer_that_ends_in_a_stray_comma_and_quote_is_read():
    # Seen live in sakuga on 2026-12-16 with finish reason "stop": 4 to 12 answers in 40.
    assert llm.parse_json('{"kind": "cel", "notes": "A sheet.","}') == {
        "kind": "cel",
        "notes": "A sheet.",
    }
    assert llm.parse_json('```json\n{"keep": true, "why": "No. 4/100" , " }\n```') == {
        "keep": True,
        "why": "No. 4/100",
    }
    assert llm.parse_json('{"notes": "ends in a comma,"}') == {"notes": "ends in a comma,"}
    # Cut off: no closing brace, so nothing is repaired.
    assert llm.parse_json('{"kind": "cel", "notes": "cut o') is None
    assert llm.parse_json('{"kind": "cel", "notes": "A sheet.","') is None
    assert llm.parse_json('{"kind": "cel", "sub": {"a": 1,"}, "notes": "cut o') is None
    assert llm.parse_json('[{"keep": true,"}, {"keep": false}]') is None  # still one of several


def test_an_answer_that_is_not_what_was_asked_is_not_kept(tmp_path, monkeypatch):
    db = DB(tmp_path / "c.db", llm_cache.SCHEMA)
    replies = ['{"note": "I cannot see the image"}', '{"keep": true}']
    calls = []

    def fake(req, timeout):
        calls.append(1)
        return FakeResponse(answer(replies[len(calls) - 1]))

    monkeypatch.setattr(llm._OPENER, "open", fake)
    model = llm.LLM("https://llm.test/v1", "k", "m")

    def has_keep(a):
        return "keep" in a

    assert llm_cache.ask(db, model, "q", ok=has_keep) is None
    assert llm_cache.ask(db, model, "q", ok=has_keep) == {"keep": True}
    assert llm_cache.ask(db, model, "q", ok=has_keep) == {"keep": True} and len(calls) == 2
    # a stored answer that no longer passes is asked again
    replies.append('{"keep": false, "why": "x"}')
    assert llm_cache.ask(db, model, "q", ok=lambda a: "why" in a) == {"keep": False, "why": "x"}


def test_one_photo_is_kept_at_more_than_one_size(tmp_path):
    raw = jpeg(size=(2000, 1000))
    small, large = images.store(raw, tmp_path / "img"), images.store(raw, tmp_path / "img", 1600)
    assert small != large and large.endswith("-1600.jpg")
    assert max(Image.open(tmp_path / "img" / large).size) == 1600
    assert max(Image.open(tmp_path / "img" / small).size) == images.MAX_SIDE


def test_a_rendered_page_is_read_and_a_failed_render_says_so(tmp_path, monkeypatch):
    rows = [["https://s.test/p/1?ref=x", "One", "https://s.test/1.jpg", "£1"]]
    out = json.dumps({"results": [{"eval": json.dumps(rows)}]})
    fake = tmp_path / "obscura"
    fake.write_text(f"#!/bin/sh\ncat <<'EOF'\n{out}\nEOF\n")
    fake.chmod(0o755)
    monkeypatch.setenv("OBSCURA", str(fake))
    assert [i.key for i in collect.page("https://s.test/new", href_match="/p/")] == [
        "https://s.test/p/1"
    ]
    fake.write_text("#!/bin/sh\nexit 3\n")
    got = collect.run([("Page", lambda: collect.page("https://s.test/new"))])[0]
    assert got.items is None and got.error == "obscura exit 3"


def test_a_feed_is_read_through_curl_and_stopped_at_the_size_limit(tmp_path, monkeypatch):
    fake = tmp_path / "curl"
    fake.write_text("#!/bin/sh\nprintf '%s\\n' '[{\"id\": 1}]'\n")  # then -w's line, empty
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setattr(net, "public_addresses", lambda host, port: ["93.184.216.34"])
    assert json.loads(collect.http_get("https://s.test/feed")) == [{"id": 1}]
    monkeypatch.setattr(collect, "MAX_BODY", 5)
    with pytest.raises(collect.CollectError, match="size limit"):
        collect.http_get("https://s.test/feed")
    fake.write_text("#!/bin/sh\nexit 22\n")
    got = collect.run([("Shop", lambda: collect.woo("https://s.test"))])[0]
    assert got.error == "CalledProcessError: exit 22"
    monkeypatch.setattr(collect.shutil, "which", lambda name: None)  # an image without curl
    monkeypatch.setattr(net, "open_public", lambda url, **kwargs: io.BytesIO(b"123456"))
    with pytest.raises(collect.CollectError, match="size limit"):
        collect.http_get("https://s.test/feed")
