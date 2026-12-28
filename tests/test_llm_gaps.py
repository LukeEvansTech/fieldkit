"""llm: a system message, a per-call timeout, extra fields and the finish reason; llm_cache for text."""

import json
import time
import unicodedata

import pytest
from fieldkit import llm, llm_cache
from fieldkit.db import DB

URL = "http://litellm.test/v1"


class Reply:
    headers: dict = {}

    def __init__(self, text, finish=None):
        choice = {"message": {"content": text}}
        if finish:
            choice["finish_reason"] = finish
        self.body = json.dumps({"choices": [choice]}).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(name="wire")
def _wire(monkeypatch):
    """The HTTP layer: replies to give, and what was sent."""
    wire = type("Wire", (), {"replies": [], "sent": []})()

    def fake(req, timeout):
        wire.sent.append({"body": json.loads(req.data), "timeout": timeout})
        r = wire.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(llm._OPENER, "open", fake)  # pylint: disable=protected-access
    return wire


def test_a_system_message_goes_first_and_is_absent_when_not_given(wire):
    wire.replies = [Reply("a"), Reply("b")]
    model = llm.LLM(URL, "k", "m", timeout=30)
    assert model.complete("q", system="be brief") == "a"
    assert model.complete("q") == "b"
    first, second = (s["body"]["messages"] for s in wire.sent)
    assert first[0] == {"role": "system", "content": "be brief"} and first[1]["role"] == "user"
    assert [m["role"] for m in second] == ["user"]


def test_a_per_call_timeout_replaces_the_default_for_that_call_only(wire):
    wire.replies = [Reply("a"), Reply("b")]
    model = llm.LLM(URL, "k", "m", timeout=30)
    model.complete("q", timeout=400)
    model.complete("q")
    assert [s["timeout"] for s in wire.sent] == [400, 30]


def test_extra_fields_pass_through_but_cannot_replace_the_request(wire):
    wire.replies = [Reply("a")]
    llm.LLM(URL, "k", "m").complete(
        "q",
        extra={
            "temperature": 0,
            "reasoning_effort": "none",
            "model": "other",
            "messages": [],
        },
    )
    body = wire.sent[0]["body"]
    assert body["temperature"] == 0 and body["reasoning_effort"] == "none"
    assert body["model"] == "m" and body["messages"][0]["role"] == "user"


def test_the_finish_reason_comes_with_the_text(wire):
    wire.replies = [Reply("cut", "length"), Reply("done"), OSError("down")]
    model = llm.LLM(URL, "k", "m")
    assert model.complete_full("q") == llm.Completion("cut", "length")
    assert model.complete_full("q") == llm.Completion("done", None)
    assert model.complete_full("q") is None


def test_ask_takes_the_same_options(wire):
    wire.replies = [Reply('{"a": 1}')]
    assert llm.LLM(URL, "k", "m").ask("q", system="s", timeout=9, extra={"temperature": 0}) == {
        "a": 1
    }
    assert wire.sent[0]["timeout"] == 9 and wire.sent[0]["body"]["temperature"] == 0


@pytest.fixture(name="db")
def _db(tmp_path):
    return DB(tmp_path / "c.db", llm_cache.SCHEMA)


def test_a_text_answer_is_stored_and_not_asked_twice(db, wire):
    wire.replies = [Reply("Hello")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q", system="s") == "Hello"
    assert llm_cache.ask_text(db, model, "q", system="s") == "Hello" and len(wire.sent) == 1


def test_a_text_and_a_json_answer_to_one_prompt_do_not_collide(db, wire):
    wire.replies = [Reply('{"a": 1}'), Reply("plain words")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask(db, model, "q") == {"a": 1}
    assert llm_cache.ask_text(db, model, "q") == "plain words"
    assert llm_cache.ask(db, model, "q") == {"a": 1} and len(wire.sent) == 2
    assert llm_cache.key("m", "q", kind="text") != llm_cache.key("m", "q")


def test_the_system_message_and_model_are_part_of_the_key(db, wire):
    base = llm_cache.key("m", "q", system="s", kind="text")
    assert base not in {
        llm_cache.key("m", "q", system="t", kind="text"),
        llm_cache.key("n", "q", system="s", kind="text"),
        llm_cache.key("m", "q", kind="text"),
        llm_cache.key("m", "s" + "q", kind="text"),
    }
    wire.replies = [Reply("one"), Reply("two")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q", system="s") == "one"
    assert llm_cache.ask_text(db, model, "q", system="t") == "two"


def test_the_key_without_a_system_message_is_the_one_earlier_versions_made():
    # Fixed here so stored answers stay found; computed the way 0.7 did.
    import hashlib  # pylint: disable=import-outside-toplevel

    h = hashlib.sha256()
    for part in (b"m", b"q"):
        h.update(len(part).to_bytes(8, "big") + part)
    assert llm_cache.key("m", "q") == h.hexdigest()


def test_text_that_ok_rejects_or_that_was_cut_off_is_not_stored(db, wire):
    model = llm.LLM(URL, "k", "m")
    wire.replies = [Reply("bad"), Reply("good")]
    assert llm_cache.ask_text(db, model, "q", ok=lambda t: t == "good") is None
    assert llm_cache.ask_text(db, model, "q", ok=lambda t: t == "good") == "good"
    wire.replies = [Reply("part", "length"), Reply("whole", "stop")]
    assert llm_cache.ask_text(db, model, "r") is None
    assert llm_cache.ask_text(db, model, "r") == "whole"
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 2


def test_a_stored_text_answer_that_ok_now_rejects_is_asked_again(db, wire):
    model = llm.LLM(URL, "k", "m")
    wire.replies = [Reply("old"), Reply("new")]
    assert llm_cache.ask_text(db, model, "q") == "old"
    assert llm_cache.ask_text(db, model, "q", ok=lambda t: t == "new") == "new"


def test_a_cut_off_json_answer_is_returned_but_not_stored(db, wire):
    wire.replies = [Reply('{"a": 1} and then', "length"), Reply('{"a": 1}', "stop")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask(db, model, "q") == {"a": 1}
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 0
    assert llm_cache.ask(db, model, "q") == {"a": 1}
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 1


def test_a_stand_in_model_with_only_ask_still_works(db):
    class Stub:
        model = "m"

        def ask(self, prompt, photos=None, max_tokens=1500):  # pylint: disable=unused-argument
            return {"x": 1}

    assert llm_cache.ask(db, Stub(), "q") == {"x": 1}  # type: ignore[arg-type]


def test_nothing_the_model_was_asked_or_answered_reaches_the_log(db, wire, caplog):
    wire.replies = [OSError("down secret-prompt"), Reply("secret-answer")]
    model = llm.LLM(URL, "secret-key", "m")
    with caplog.at_level("DEBUG"):
        llm_cache.ask_text(db, model, "secret-prompt", system="secret-system")
        llm_cache.ask_text(db, model, "secret-prompt", system="secret-system")
    for word in ("secret-prompt", "secret-system", "secret-answer", "secret-key"):
        assert word not in caplog.text


def test_a_different_extra_or_max_tokens_is_a_different_question(db, wire):
    wire.replies = [
        Reply("a"),
        Reply("b"),
        Reply('{"n": 1}'),
        Reply('{"n": 2}'),
        Reply("c"),
    ]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q", extra={"temperature": 0}) == "a"
    assert llm_cache.ask_text(db, model, "q", extra={"temperature": 1}) == "b"
    assert llm_cache.ask_text(db, model, "q", extra={"temperature": 0}) == "a"  # stored
    assert llm_cache.ask(db, model, "j", extra={"stop": ["x"]}) == {"n": 1}
    assert llm_cache.ask(db, model, "j", extra={"stop": ["y"]}) == {"n": 2}
    assert len(wire.sent) == 4
    assert llm_cache.ask_text(db, model, "q", extra={"temperature": 0}, max_tokens=9) == "c"
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 5


def test_key_order_in_extra_and_the_timeout_do_not_change_the_key(db, wire):
    wire.replies = [Reply("a")]
    model = llm.LLM(URL, "k", "m")
    one = {"temperature": 0, "stop": ["x"]}
    assert llm_cache.ask_text(db, model, "q", extra=one, timeout=5) == "a"
    two = {"stop": ["x"], "temperature": 0}
    assert llm_cache.ask_text(db, model, "q", extra=two, timeout=500) == "a" and len(wire.sent) == 1
    assert llm_cache.key("m", "q", extra={}) == llm_cache.key("m", "q")


def raw_reply(content, finish):
    """A reply whose content is exactly as given, null included."""
    r = Reply("")
    choice = {"message": {"content": content}}
    if finish:
        choice["finish_reason"] = finish
    r.body = json.dumps({"choices": [choice]}).encode()
    return r


@pytest.mark.parametrize("finish", [None, "stop", "end_turn", "length", "content_filter"])
@pytest.mark.parametrize("content", [None, "", "  \n\t"])
def test_a_missing_empty_or_blank_text_answer_is_none_and_never_stored(db, wire, finish, content):
    wire.replies = [raw_reply(content, finish), raw_reply("real", "stop")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q") is None
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 0
    assert llm_cache.ask_text(db, model, "q") == "real" and len(wire.sent) == 2


@pytest.mark.parametrize("finish", ["content_filter", "tool_calls", "function_call", "error"])
def test_text_that_stopped_for_another_reason_is_none_and_never_stored(db, wire, finish):
    wire.replies = [raw_reply("some words", finish), raw_reply("some words", "stop")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q") is None
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 0
    assert llm_cache.ask_text(db, model, "q") == "some words"


@pytest.mark.parametrize("finish", [None, "stop", "end_turn"])
def test_a_normal_stop_is_stored(db, wire, finish):
    wire.replies = [raw_reply("fine", finish)]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q") == "fine"
    assert llm_cache.ask_text(db, model, "q") == "fine" and len(wire.sent) == 1


def test_an_empty_text_row_stored_by_an_earlier_version_is_asked_again(db, wire):
    model = llm.LLM(URL, "k", "m")
    k = llm_cache.key("m", "q", kind="text")
    db.run("INSERT INTO llm_cache (key, model, answer, asked) VALUES (?, 'm', '', 'x')", k)
    wire.replies = [raw_reply("now", "stop")]
    assert llm_cache.ask_text(db, model, "q") == "now"


@pytest.mark.parametrize("content", [None, "", "no json here", "{}"])
def test_json_that_is_null_empty_or_an_empty_object_is_never_stored(db, wire, content):
    wire.replies = [raw_reply(content, "stop")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask(db, model, "q") == ({} if content == "{}" else None)  # as before
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 0


@pytest.mark.parametrize("finish", ["content_filter", "tool_calls"])
def test_json_that_stopped_for_another_reason_is_returned_but_not_stored(db, wire, finish):
    wire.replies = [raw_reply('{"a": 1}', finish)]
    assert llm_cache.ask(db, llm.LLM(URL, "k", "m"), "q") == {"a": 1}
    assert db.one("SELECT COUNT(*) n FROM llm_cache")["n"] == 0


def test_a_key_made_with_the_defaults_finds_the_row_ask_text_stored(db, wire):
    """``key`` and the asking functions share one default for ``max_tokens``."""
    wire.replies = [Reply("Hello")]
    model = llm.LLM(URL, "k", "m")
    assert llm_cache.ask_text(db, model, "q") == "Hello"
    stored = [row["key"] for row in db.all("SELECT key FROM llm_cache")]
    assert stored == [llm_cache.key("m", "q", kind="text")]


@pytest.mark.parametrize(
    "one, other",
    [
        ("Fixed FAN Speed", "fixed fan speed"),
        ("the main STRASSE is closed", "the main straße is closed"),
        ("don\u2019t use \u2018both\u2019", "don't use 'both'"),
        ("don\u02bct use both", "don't use both"),
        ("\u201cone\u201d licence", '"one" licence'),
        ("2019\u20132024 \u2014 closed", "2019-2024 - closed"),
        ("fan  speed\tafter\r\n a\u00a0reboot", "fan speed after a reboot"),
        ("the café closed", "the cafe\u0301 closed"),
        ("tiếng Việt", unicodedata.normalize("NFD", "tiếng Việt")),  # two marks on one letter
        ("VIỆT", "vie\u0302\u0323t"),  # and in the other order
        ("\u03aa\u0301", "\u0390"),  # a Greek capital with two accents, and its small letter
        ("half \ud83d a character", "HALF \ud83d a character"),
    ],
)
def test_a_quote_is_found_whichever_side_has_the_other_form(one, other):
    assert llm.quoted(one, f"Before. {other}. After.")
    assert llm.quoted(other, f"Before. {one}. After.")


@pytest.mark.parametrize(
    "quote",
    [
        "The pub closed in May 2023 after a long fight",  # one changed word
        "The pub closed in May 2025 after a fight",  # one left out
        "closed in May 2025, after",
        "a cafe opened",  # an accent is part of the word
        "102 homes",  # not the 10² of the text
        "user name",
    ],
)
def test_a_quote_with_other_words_marks_or_accents_is_not_in_the_text(quote):
    text = (
        "The pub closed in May 2025 after a long fight. Then a café opened by 10² homes: user_name."
    )
    assert llm.quoted("The pub closed in May 2025 after a long fight", text)
    assert not llm.quoted(quote, text)
    assert not llm.quoted("a cafe", "a cafe\u0301")  # nor when the accent is its own character


def test_a_short_or_empty_quote_is_not_accepted():
    text = "Fixed  a reboot on link loss. Straße."
    for empty in ("", "  \n\u00a0"):
        assert not llm.quoted(empty, text) and not llm.quoted(empty, text, least=0)
        assert not llm.quoted(empty, "")
    assert llm.quoted("reboot", text, least=6) and not llm.quoted("reboot", text, least=7)
    # counted as compared: spaces that fold away do not make a quote longer, and ß is two letters
    assert not llm.quoted("  a    reboot  ", text, least=9)
    assert llm.quoted("straße", text, least=7)


def test_each_document_is_checked_on_its_own():
    texts = ["Fixed the fan", "speed is unchanged"]
    assert llm.quoted("the fan speed", " ".join(texts))  # why they are never joined
    assert not any(llm.quoted("the fan speed", text) for text in texts)


def test_the_end_of_a_very_long_text_is_read_in_bounded_time():
    # Nearly a match at every place, and letters that grow when folded.
    text = "a" * 1_000_000 + "ß" * 1_000_000 + "\u0301\u0316" * 100_000 + " The last word."
    began = time.process_time()
    assert llm.quoted("the LAST word.", text)
    assert not llm.quoted("the first word.", text)
    assert not llm.quoted("a" * 50_000 + "b" + "a" * 50_000, text)
    assert time.process_time() - began < 10  # about 0.1 s; a quadratic search takes minutes


def _cpu(text):
    """The least CPU time of three checks with ``text`` on both sides."""
    took = []
    for _ in range(3):
        began = time.process_time()
        assert llm.quoted(text, text)
        took.append(time.process_time() - began)
    return min(took)


# Marks in the wrong order, and one that comes apart into two: normalising sorts the whole run,
# which is quadratic on Python 3.12.13 and not on 3.15, so the last line looks at the run itself.
@pytest.mark.parametrize("marks", ["\u0301\u0316", "\u0f73"])
def test_twice_as_many_marks_in_a_row_take_about_twice_the_time(marks):
    assert _cpu("a" + marks * 40_000) < 3 * _cpu("a" + marks * 20_000) + 0.02
    longest = run = 0
    for char in llm._plain("a" + marks * 1_000):  # pylint: disable=protected-access
        run = run + 1 if unicodedata.combining(char) else 0
        longest = max(longest, run)
    assert longest <= 60  # 30 marks, each of them two at most


@pytest.mark.parametrize("n", [29, 30, 31, 60, 61, 5_000])
def test_a_long_run_of_marks_matches_itself_and_nothing_else(n):
    run = ("\u0301\u0316" * n)[:n]
    text = f"Before. The x{run} fan. After."
    assert llm.quoted(f"the X{run} fan", text)
    assert not llm.quoted(f"the x{run}\u0316 fan", text)  # one more
    assert not llm.quoted(f"the x{run[1:]} fan", text)  # one fewer
    assert not llm.quoted("the x fan", text)
    assert not llm.quoted(f"the x{run} fan", "Before. The x fan. After.")


@pytest.mark.parametrize("other", [None, 12, True, b"the fan", ["the fan"], {"the fan": 1}])
def test_a_quote_or_text_that_is_not_a_string_is_not_accepted(other):
    assert llm.quoted(other, "the fan") is False
    assert llm.quoted("the fan", other) is False


def test_a_json_answer_in_a_code_fence_is_read():
    assert llm.parse_json('  ```json\n{"keep": true, "why": "a } brace"}\n```\n') == {
        "keep": True,
        "why": "a } brace",
    }
