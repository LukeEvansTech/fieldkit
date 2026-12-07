"""The duration words with seconds kept."""

import pytest
from test_pages import ENV

from fieldkit import pages


@pytest.mark.parametrize(
    "length, words",
    [
        (45, "45 s"),
        (60, "1 min"),
        (965, "16 min 5 s"),
        (3600, "1 h"),
        (3605, "1 h 5 s"),
        (3723, "1 h 2 min 3 s"),
        (None, "unknown"),
    ],
)
def test_duration_can_keep_the_seconds(length, words):
    assert pages.duration(length, seconds=True) == words
    assert ENV.from_string("{{ s | duration(seconds=true) }}").render(s=length) == words
