"""A cutoff or an incomplete listing cannot move a source's checkpoint."""

import pytest
from fieldkit import collect, runs
from fieldkit.db import DB


def test_reject_a_cycle_before_accepting_a_page_and_keep_the_resume_point():
    cursor = collect.Cursor()
    assert cursor.current is None
    assert cursor.advance("opaque-1", count=10)
    assert cursor.advance("opaque-2", count=1)
    for token in ("opaque-2", "opaque-1"):
        with pytest.raises(collect.RepeatedCursor) as failed:
            cursor.advance(token, count=10)
        assert token not in str(failed.value)
        assert cursor.current == "opaque-2"
    assert not cursor.advance(None, count=0)
    assert cursor.current is None
    assert collect.Cursor().advance("opaque-1", count=1)


@pytest.mark.parametrize("token", ["", " ", 1, False, {}, []])
def test_only_a_real_continuation_or_an_explicit_end_is_accepted(token):
    cursor = collect.Cursor()
    with pytest.raises(ValueError, match="invalid page continuation"):
        cursor.advance(token, count=1)
    with pytest.raises(ValueError, match="invalid page continuation"):
        cursor.advance("opaque", count=0)
    assert cursor.current is None
    assert not cursor.advance(None, count=1)


def test_only_a_capped_read_that_missed_its_boundary_has_a_gap():
    assert collect.coverage_gap(None, 3, [6, 5, 4]) is None
    assert collect.coverage_gap(3, 3, []) is None
    assert collect.coverage_gap(3, 3, [6, 4]) is None
    assert collect.coverage_gap(3, 3, [6, 3, 5]) is None
    stamps = iter([6, 4, 5, 3])
    assert collect.coverage_gap(3, 3, stamps) == (3, 4)
    assert next(stamps) == 3  # no peek beyond the budget


def test_checkpoints_belong_to_each_complete_source_and_job(tmp_path):
    ledger = runs.Ledger("fk_")
    db = DB(tmp_path / "runs.db", ledger.schema)
    db.run("ALTER TABLE fk_runs ADD COLUMN job TEXT")
    job = ("job", "a 'quoted' name")
    assert ledger.checkpoint(db, "a", scope=job) is None
    first = ledger.start(db)
    db.run("UPDATE fk_runs SET job=?, started='2026-01-02 03:00:00' WHERE id=?", job[1], first)
    ledger.source(db, first, "a", count=1)
    ledger.source(db, first, "b", count=2, partial=True)
    assert ledger.finish(db, first) == "partial"
    assert db.one("SELECT listings FROM fk_runs WHERE id=?", first)["listings"] == 3
    then = runs.parse("2026-01-02 03:00:00").timestamp()
    assert ledger.checkpoint(db, "a", scope=job) == then
    assert ledger.checkpoint(db, "b", scope=job) is None

    other = ledger.start(db)
    db.run("UPDATE fk_runs SET job=?, started='2026-01-02 04:00:00' WHERE id=?", "other", other)
    ledger.source(db, other, "a", count=1)
    assert ledger.finish(db, other) == "success"
    assert ledger.checkpoint(db, "a", scope=job) == then
    assert ledger.checkpoint(db, "a") == then + 3600
    with pytest.raises(ValueError, match="invalid checkpoint column"):
        ledger.checkpoint(db, "a", scope=("job OR 1=1 --", 0))


def test_failed_empty_and_cut_reads_cannot_replace_the_last_complete_read(tmp_path):
    db = DB(tmp_path / "runs.db", runs.SCHEMA)
    first = runs.start(db)
    db.run("UPDATE runs SET started='2026-01-01 00:00:00'")
    runs.source(db, first, "a", count=2)
    runs.finish(db, first)
    then = runs.checkpoint(db, "a")
    assert then is not None
    for status in ("running", "interrupted", "failed"):
        run = runs.start(db)
        runs.source(db, run, "a", count=8)
        if status != "running":
            runs.finish(db, run, status=status)
        assert runs.checkpoint(db, "a") == then
    for count, error, cut in [(0, None, False), (2, "down", False), (3, None, True)]:
        run = runs.start(db)
        runs.source(db, run, "a", count=count, error=error, partial=cut)
        assert runs.finish(db, run, status="success") == "success"
        assert runs.checkpoint(db, "a") == then
    run = runs.start(db)
    runs.source(db, run, "a", count=3, partial=True)
    assert runs.finish(db, run, error="could not save") == "failed"
    assert runs.checkpoint(db, "a") == then
