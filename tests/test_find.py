import pytest
from fieldkit import find
from fieldkit.db import DB


@pytest.mark.parametrize(
    "q, hit",
    [
        ("", True),
        ("  ", True),
        (None, True),
        ("pokemon", True),
        ("POKÉMON read", True),  # any order, across texts
        ("ding 450", True),
        ("pokemon oxford", False),  # every word, not any
        ("none", False),  # a missing text is not the word None
        ("%", False),
        ("tim’s “big”", True),  # as a phone types them
        ('tim\'s "big"', True),
        ("‘old’", True),
    ],
)
def test_the_page_and_sql_agree_on_a_match(tmp_path, q, hit):
    texts = ("Pokémon barn", None, "Reading", 450000, "Tim's “Big” 'old’")
    assert find.matches(q, *texts) is hit
    row = DB(tmp_path / "x.db").one("SELECT found(?, ?, ?, ?, ?, ?) AS hit", q, *texts)
    assert bool(row["hit"]) is hit
