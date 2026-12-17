"""Positions survive a fresh import only when they still refer to the same content."""

import hashlib

import pytest
from fieldkit.db import DB, fingerprint, matches_fingerprint


@pytest.mark.parametrize("short", [False, True])
def test_the_wire_format_is_unchanged_and_the_match_is_exact(tmp_path, short):
    text = "Café\n[Details](https://example.org/one)"
    token = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if short:
        token = token[:16]
    assert fingerprint(text, short=short) == token
    with DB(tmp_path / "test.db").tx() as c:
        c.execute("BEGIN IMMEDIATE")
        assert matches_fingerprint(c, token, fingerprint(text, short=short))
        changed = fingerprint(text.replace("/one", "/two"), short=short)
        assert not matches_fingerprint(c, token, changed)
        assert not matches_fingerprint(c, token, fingerprint(text, short=not short))
        assert not matches_fingerprint(c, token.upper(), token)
        assert not matches_fingerprint(c, None, token)
        assert not matches_fingerprint(c, "", "")


def test_reordered_options_and_checks_outside_the_transaction_are_refused(tmp_path):
    token = fingerprint('["yes","no"]')
    moved = fingerprint('["no","yes"]')
    with DB(tmp_path / "test.db").tx() as c:
        with pytest.raises(ValueError, match="transaction"):
            matches_fingerprint(c, token, token)
        c.execute("BEGIN IMMEDIATE")
        assert not matches_fingerprint(c, token, None)
        assert not matches_fingerprint(c, None, None)
        assert not matches_fingerprint(c, token, moved)
        c.commit()
        with pytest.raises(ValueError, match="transaction"):
            matches_fingerprint(c, token, token)
