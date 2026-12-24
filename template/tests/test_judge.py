"""The taste profile's rules: its shape, the keyword pass, and what the model is asked."""

import json
from pathlib import Path

import pytest
from fieldkit import collect
from myapp import judge
from myapp.db import open_db

PROFILE = {
    "likes": ["brass pens"],
    "never": ["ballpoint"],
    "exclude": ["refill", "18+"],
    "notes": ["no novelty shapes"],
}


class Model:
    """A stand-in with only ``ask``; it keeps what it was asked."""

    model, on = "test-model", True

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask(self, prompt, photos, _max_tokens):
        self.asked.append((prompt, photos))
        return self.answer


def item(name, tags=(), url="https://shop.example/p/1"):
    return collect.Item("1", name, url, tags=list(tags), source="Shop")


def test_a_profile_is_four_lists_of_lines_and_anything_else_is_refused():
    assert judge.clean({}) == {"likes": [], "never": [], "exclude": [], "notes": []}
    assert judge.clean({"notes": [" no dolls ", "", "no dolls"]})["notes"] == ["no dolls"]
    for bad in ([], {"notes": "no dolls"}, {"notes": [1]}, {"owned": []}):
        with pytest.raises(ValueError):
            judge.clean(bad)


def test_the_example_profile_is_one():
    file = Path(__file__).parents[1] / "profile.example.json"
    example = json.loads(file.read_text(encoding="utf-8"))
    assert judge.clean(example) == example and all(example.values())


def test_the_keyword_pass_matches_whole_words_in_the_name_tags_and_address():
    prof = judge.clean(PROFILE)
    assert judge.hidden(item("Ink REFILLS, pack of 5"), prof)  # any case, a plural
    assert judge.hidden(item("A pen", tags=["Ballpoint"]), prof)  # the never list too
    assert judge.hidden(item("A pen", url="https://shop.example/p/refill-2"), prof)
    assert judge.hidden(item("A pen (18+)"), prof)
    # the path only: a shop's host or a tracking query hides nothing
    assert not judge.hidden(item("A pen", url="https://refill.example/p/1?ref=refill"), prof)
    assert not judge.hidden(item("Refillable brass pen"), prof)  # not a word inside another
    assert not judge.hidden(item("Brass pen"), prof)
    assert not judge.hidden(item("An HB pencil"), judge.clean({"exclude": ["hb"]}))  # too short


def test_the_model_is_given_the_notes_and_the_photo_and_asked_once(tmp_path):
    db, prof = open_db(tmp_path / "t.db"), judge.clean(PROFILE)
    model = Model({"drop": True, "reason": "a novelty shape, which you do not want"})
    pen = item("Brass pen shaped like a carrot")
    assert judge.listing(db, model, prof, pen, b"jpeg") == (
        True,
        "a novelty shape, which you do not want",
    )
    prompt, photos = model.asked[0]
    assert "no novelty shapes" in prompt and "Brass pen shaped like a carrot" in prompt
    assert "their notes say they do not want" in prompt
    assert "from the photo as well as the\n  title" in prompt
    assert photos == [b"jpeg"] and "refill" not in prompt  # keywords are the code's pass
    judge.listing(db, model, prof, pen, b"jpeg")
    assert len(model.asked) == 1  # the stored answer
    judge.listing(db, model, prof | {"notes": []}, pen, b"jpeg")
    assert len(model.asked) == 2  # a changed note is a new question


@pytest.mark.parametrize("answer", [None, {}, {"drop": "no"}, {"reason": "fine"}])
def test_an_answer_that_is_not_a_verdict_is_none_and_is_asked_again(tmp_path, answer):
    db, model = open_db(tmp_path / "t.db"), Model(answer)
    assert judge.listing(db, model, judge.clean({}), item("Pen"), None) is None
    assert judge.listing(db, model, judge.clean({}), item("Pen"), None) is None
    assert len(model.asked) == 2 and model.asked[0][1] is None
