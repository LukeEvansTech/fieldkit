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


ROWS = [
    "Pokémon barn, Reading",
    "Tim’s “Big” 'old’ barn",
    "an ox in a pen",
    "A1 slab",
    None,
]


def _notes(c):
    find.index(c, "notes", "body")
    find.index(c, "notes", "id")  # a second one, and a column whose name the index uses itself


def _indexed(path):
    return DB(path, "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, body TEXT)", _notes)


def _search(db, q):
    where, args = find.narrow(q, "notes", "body")
    rows = db.all(f"SELECT body FROM notes WHERE found(?, body) AND {where}", q, *args)
    assert [r["body"] for r in rows] == [
        r["body"] for r in db.all("SELECT body FROM notes") if find.matches(q, r["body"])
    ]
    return [r["body"] for r in rows]


def _in_index(db, phrase):
    return [
        r["rowid"]
        for r in db.all("SELECT rowid FROM notes_body_fts WHERE notes_body_fts MATCH ?", phrase)
    ]


@pytest.mark.parametrize(
    "q, hits",
    [
        ("", 5),
        ("a", 4),  # one and two letters: the index cannot help, found decides alone
        ("ox", 1),
        ("a1", 1),
        ("barn", 2),
        ("POKÉMON read", 1),
        ("in ox pen", 1),  # short words beside a long one
        ("tim’s “big”", 1),
        ('tim\'s "big"', 1),
        ("‘old’ barn", 1),
        ("barn slab", 0),
        ('" OR barn', 0),  # the index's own syntax is only text
        ("bar*", 0),
    ],
)
def test_the_index_finds_what_matches_alone_finds(tmp_path, q, hits):
    db = _indexed(tmp_path / "x.db")
    for body in ROWS:
        db.run("INSERT INTO notes (body) VALUES (?)", body)
    assert len(_search(db, q)) == hits


def test_a_short_word_narrows_nothing():
    assert find.narrow("ox a", "notes", "body") == ("1", [])
    assert find.narrow(None, "notes", "body") == ("1", [])
    where, args = find.narrow("an Ox pén", "notes", "body")
    assert "notes_body_fts MATCH ?" in where and args == ['"pen"']


def test_the_index_follows_a_row_changed_and_deleted(tmp_path):
    db = _indexed(tmp_path / "x.db")
    one = db.run("INSERT INTO notes (body) VALUES ('Pokémon barn')")
    two = db.run("INSERT INTO notes (body) VALUES ('a slab')")
    assert _in_index(db, "pokemon") == [one]
    db.run("UPDATE notes SET body = 'Oxford “flat”' WHERE id = ?", one)
    assert _in_index(db, "pokemon") == [] and _in_index(db, '"""flat"""') == [one]
    assert _search(db, "oxford") == ["Oxford “flat”"] and _search(db, "pokemon") == []
    db.run("DELETE FROM notes WHERE id = ?", one)
    assert _in_index(db, "oxford") == [] and _in_index(db, "slab") == [two]
    assert _search(db, "oxford") == []


@pytest.mark.parametrize(
    "broken",
    [
        "INSERT INTO notes_body_fts (notes_body_fts) VALUES ('delete-all')",  # emptied
        "UPDATE notes_body_fts_data SET block = x'00ff00ff' WHERE id > 1",  # its pages overwritten
    ],
)
def test_a_broken_index_is_filled_again_and_a_sound_one_left_alone(tmp_path, broken):
    path = tmp_path / "x.db"
    db = _indexed(path)
    for body in ROWS:
        db.run("INSERT INTO notes (body) VALUES (?)", body)
    _indexed(path)
    with db.tx() as c:  # a start that finds it sound writes nothing
        before = c.execute("PRAGMA data_version").fetchone()[0]
        _indexed(path)
        assert c.execute("PRAGMA data_version").fetchone()[0] == before
    db.run(broken)
    _indexed(path)
    assert len(_in_index(db, "barn")) == 2 and len(_search(db, "barn")) == 2


def test_each_text_is_read_up_to_the_limit(tmp_path):
    edge = "x" * (find.MAX_FOLD - 5)
    assert find.fold(f"{edge} barn slab") == f"{edge} barn"
    assert find.matches("barn", f"{edge} barn") and not find.matches("slab", f"{edge} barn slab")
    assert find.matches("slab", f"{edge} barn", "slab")  # a long text does not hide the next one
    db = _indexed(tmp_path / "x.db")
    db.run("INSERT INTO notes (body) VALUES (?)", f"{edge} barn slab")
    assert len(_search(db, "barn")) == 1 and _search(db, "slab") == []


def test_an_index_made_with_another_limit_is_filled_again(tmp_path, monkeypatch):
    path = tmp_path / "x.db"
    with monkeypatch.context() as earlier:
        earlier.setattr(find, "MAX_FOLD", 100)
        db = _indexed(path)
        row = db.run("INSERT INTO notes (body) VALUES (?)", "a barn and a slab")
        assert _in_index(db, "slab") == [row]
    monkeypatch.setattr(find, "MAX_FOLD", 6)
    db = _indexed(path)
    assert _in_index(db, "slab") == [] and _in_index(db, "barn") == [row]
    db.run("UPDATE notes SET body = 'an ox' WHERE id = ?", row)
    assert _in_index(db, "barn") == []


def test_an_index_made_over_old_rows_starts_full(tmp_path):
    path = tmp_path / "x.db"
    db = DB(path, "CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    db.run("INSERT INTO notes (body) VALUES ('Pokémon barn')")
    assert len(_search(_indexed(path), "pokemon")) == 1


def test_making_the_index_keeps_what_the_caller_has_begun(tmp_path):
    db = _indexed(tmp_path / "x.db")
    with pytest.raises(RuntimeError), db.tx() as c:
        c.execute("INSERT INTO notes (body) VALUES ('barn')")
        find.index(c, "notes", "body")
        raise RuntimeError
    assert db.all("SELECT 1 FROM notes") == []


def test_a_row_written_again_by_an_upsert_leaves_the_index_sound(tmp_path):
    path = tmp_path / "x.db"
    db = _indexed(path)
    db.run("INSERT INTO notes (id, body) VALUES (1, 'Pokémon barn')")
    db.run(
        "INSERT INTO notes (id, body) VALUES (1, 'Oxford flat')"
        " ON CONFLICT (id) DO UPDATE SET body = excluded.body"
    )
    assert _in_index(db, "pokemon") == [] and _search(db, "oxford") == ["Oxford flat"]
    with db.tx() as c:  # so the next start has nothing to fill again
        before = c.execute("PRAGMA data_version").fetchone()[0]
        _indexed(path)
        assert c.execute("PRAGMA data_version").fetchone()[0] == before


def test_two_tables_cannot_share_one_index_name(tmp_path):
    db = DB(
        tmp_path / "x.db",
        "CREATE TABLE items (tag_name TEXT); CREATE TABLE items_tag (name TEXT)",
    )
    with db.tx() as c:
        find.index(c, "items", "tag_name")
        find.index(c, "items", "tag_name")  # the same pair again is no clash
        with pytest.raises(ValueError, match="items_tag_name_fts"):
            find.index(c, "items_tag", "name")


@pytest.mark.parametrize("table, column", [("notes; DROP", "body"), ("notes", "body)"), ("", "b")])
def test_only_a_name_reaches_sql(table, column):
    with pytest.raises(ValueError):
        find.narrow("barn", table, column)
    with pytest.raises(ValueError):
        find.index(None, table, column)


def test_plain_text_folds_as_it_would_with_an_accent_beside_it():
    """ASCII skips the accent work; it must read the same as text that does not skip it."""
    plain = "".join(map(chr, range(128))) + ' MiXed "Case" it\'s'
    assert find.fold(plain) + "e" == find.fold(plain + "É")
    assert find.fold("A" * (find.MAX_FOLD + 5)) == "a" * find.MAX_FOLD
