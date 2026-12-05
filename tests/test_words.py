"""Words the apps wrote around the library after 0.22: a zone on a schedule shown as written,
and a refusal as a sentence."""

import pytest
from fieldkit import pages, runs


def test_a_schedule_shown_as_written_keeps_its_zone_in_brackets():
    assert pages.schedule_words("0 10 * * 1-5", "Europe/London") == ("0 10 * * 1-5 (Europe/London)")
    assert pages.schedule_words("@daily", "UTC") == "@daily (UTC)"
    assert pages.schedule_words("0 10 * * 1-5") == "0 10 * * 1-5"
    # Nothing to show, nothing to name.
    assert pages.schedule_words("", "UTC") == ""
    assert pages.schedule_words("   ", "UTC") == "   "
    assert pages.schedule_words(None, "UTC") == ""
    # Worded lines are unchanged: the zone follows a daily time only.
    assert pages.schedule_words("0 10 * * *", "Europe/London") == "daily at 10:00 Europe/London"
    assert pages.schedule_words("0 */6 * * *", "UTC") == "every 6 hours"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("no such role", "No such role."),
        ("No such role.", "No such role."),
        ("  padded  ", "Padded."),
        ("Really?", "Really?"),
        ("Stop!", "Stop!"),
        ("ends with:", "Ends with:"),
        ("(in brackets)", "(in brackets)"),
        ("eBay token expired", "eBay token expired."),
        ("wait for it…", "Wait for it…"),
        ("named 'x'", "Named 'x'"),
        ('said "no"', 'Said "no"'),
        ("list [a]", "List [a]"),
        ("map {a}", "Map {a}"),
        ('"quoted" is missing', '"quoted" is missing.'),
        ("/api/v1/roles/x is gone", "/api/v1/roles/x is gone."),
        ("role_key missing", "role_key missing."),
        (
            "ai_policy must be one of ban, disclose, none",
            "ai_policy must be one of ban, disclose, none.",
        ),
        ("v2 is gone", "v2 is gone."),
        ("x-key unset", "x-key unset."),
        ("don't do that", "Don't do that."),
        ("", ""),
        ("   ", ""),
    ],
)
def test_sentence(text, said):
    assert pages.sentence(text) == said
    assert pages.sentence(said) == said  # a sentence stays as it is


def test_the_private_name_is_the_same_function():
    assert pages._sentence is pages.sentence  # pylint: disable=protected-access


def test_a_count_groups_thousands():
    assert runs.count(6907, ("title", "titles")) == "6,907 titles"
    assert runs.count(1, ("title", "titles")) == "1 title"
