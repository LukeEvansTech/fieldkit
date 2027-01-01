"""The additional series must work with an older ledger, phone or server database."""

import asyncio
import datetime as dt

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import api, diagnostics, metrics, runs, traffic
from fieldkit.db import DB


def test_the_whole_run_counts_even_when_not_every_source_fits(tmp_path):
    edition = runs.Ledger("edition_")
    db = DB(tmp_path / "app.db", runs.SCHEMA + edition.schema)
    run = edition.start(db)
    most = metrics.SOURCES
    assert most >= 100  # one app reads 74
    for index in range(most + 1):
        edition.source(db, run, f"Shop {index:03}", count=3, partial=index == most)
    edition.finish(db, run)
    text = metrics.shared("app", "1", db=db, ledgers={"edition": edition})
    assert f'fieldkit_run_last_sources{{ledger="edition"}} {most + 1}\n' in text
    assert 'fieldkit_run_last_sources_partial{ledger="edition"} 1\n' in text
    assert 'fieldkit_run_last_sources_failed{ledger="edition"} 0\n' in text
    assert text.count("fieldkit_source_last_status{") == most
    assert f'source="Shop {most:03}"' not in text
    assert 'source="Shop 000",status="complete",ledger="edition"' in text


def test_each_recent_source_reports_only_its_latest_attempt(tmp_path):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    run = runs.start(db)
    runs.source(db, run, "Stopped", count=1, partial=True)
    runs.source(db, run, "Quiet", count=0)
    runs.source(db, run, "Broken", error="private message", partial=True)
    runs.finish(db, run)
    text = metrics.shared("app", "1", db=db)
    assert "private message" not in text
    assert "fieldkit_run_last_sources_partial 1\n" in text
    assert "fieldkit_run_last_sources_failed 1\n" in text
    for name, status in [("Stopped", "partial"), ("Quiet", "empty"), ("Broken", "failed")]:
        assert f'fieldkit_source_last_status{{source="{name}",status="{status}"}} 1\n' in text
    run = runs.start(db)
    runs.source(db, run, "Broken", count=5)
    runs.finish(db, run)
    text = metrics.shared("app", "1", db=db)
    assert 'source="Broken",status="complete"' in text
    assert 'source="Broken",status="failed"' not in text
    assert "fieldkit_run_last_sources_partial 0\n" in text
    db.run(f"ALTER TABLE {runs.Ledger().sources} DROP COLUMN partial")
    old = metrics.shared("app", "1", db=db)
    assert "fieldkit_run_last_sources_partial" not in old
    assert "fieldkit_source_last_status" not in old
    assert "fieldkit_run_last_sources_failed 0\n" in old
    assert 'fieldkit_source_last_read_timestamp_seconds{source="Broken"}' in old


def test_a_ledger_view_can_leave_old_measurements_unknown(tmp_path):
    db = DB(
        tmp_path / "app.db",
        runs.SCHEMA + """
        CREATE VIEW app_runs AS SELECT * FROM runs;
        CREATE VIEW app_run_sources AS
            SELECT run_id, name, count, error,
                   CASE WHEN run_id = 1 OR name != 'Old' THEN seconds END AS seconds,
                   CASE WHEN run_id = 1 OR name != 'Old' THEN partial END AS partial
              FROM run_sources;
        """,
    )
    ledger = runs.Ledger("app_")
    run = runs.start(db)
    runs.source(db, run, "Old", count=1, seconds=5)
    runs.finish(db, run)
    run = runs.start(db)
    runs.source(db, run, "Old", count=2)
    runs.source(db, run, "New", count=1, seconds=0)
    runs.finish(db, run)
    text = metrics.shared("app", "1", db=db, ledger=ledger)
    assert 'fieldkit_source_last_read_timestamp_seconds{source="Old"}' in text
    assert 'fieldkit_source_last_duration_seconds{source="Old"}' not in text
    assert 'fieldkit_source_last_status{source="Old"' not in text
    assert 'fieldkit_source_last_duration_seconds{source="New"} 0\n' in text
    assert 'fieldkit_source_last_status{source="New",status="complete"} 1\n' in text
    assert "fieldkit_run_last_sources 2\n" in text
    assert "fieldkit_run_last_sources_partial" not in text


def test_response_start_histogram_counts_each_answer_once(monkeypatch):
    # Include an error before headers and one during streaming after headers.
    async def serve(scope, _receive, send):
        if scope["path"] == "/before":
            raise RuntimeError()
        await send({"type": "http.response.start", "status": 200})
        if scope["path"] == "/after":
            raise RuntimeError()

    async def discard(_message):
        pass

    class App:
        wrapped = None

        def add_middleware(self, cls):
            self.wrapped = cls(serve)

    app = App()
    traffic.watch(app)
    clock = iter([0, 0.25, 1, 1.5, 2, 25])
    monkeypatch.setattr(traffic, "monotonic", lambda: next(clock))
    for path in ("/before", "/after", "/ok"):
        scope = {"type": "http", "path": path, "headers": [(b"user-agent", b"Mozilla/5.0")]}
        if path == "/ok":
            asyncio.run(app.wrapped(scope, None, discard))
        else:
            with pytest.raises(RuntimeError):
                asyncio.run(app.wrapped(scope, None, discard))
    text = metrics.shared("app", "1")
    name = "fieldkit_http_response_start_seconds"
    assert f"# TYPE {name} histogram\n" in text
    for bound, n in [("0.1", 0), ("0.25", 1), ("0.5", 2), ("20", 2), ("+Inf", 3)]:
        assert f'{name}_bucket{{client="browser",le="{bound}"}} {n}\n' in text
    assert f'{name}_sum{{client="browser"}} 23.75\n' in text
    assert f'{name}_count{{client="browser"}} 3\n' in text
    traffic.reset()
    assert name not in metrics.shared("app", "1")


def test_successful_probes_add_no_timing_series():
    app = FastAPI()
    metrics.mount(app, "app", "1", None)
    client = TestClient(app)
    client.get("/health")
    client.get("/metrics")
    assert "http_response_start" not in client.get("/metrics").text

    @app.get("/bad/health", status_code=503)
    def failed_probe():
        return {}

    assert client.get("/bad/health", headers={"User-Agent": "Mozilla/5.0"}).status_code == 503
    client.get("/missing", headers={"User-Agent": "App/1 (2; iOS 27)"})
    client.get("/missing")
    text = client.get("/metrics").text
    for kind in ("phone", "agent", "browser"):
        assert f'fieldkit_http_response_start_seconds_count{{client="{kind}"}} 1\n' in text


def test_hang_measurements_are_optional_once_only_and_expire(tmp_path):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    app = FastAPI()
    api.mount(app, name="app", version="1", db=db)
    client = TestClient(app)
    hang = {"kind": "hang", "version": "1", "build": "1", "os": "27", "reason": "3,2 s"}

    def send(*reports):
        assert client.post("/api/v1/diagnostics", json={"reports": reports}).status_code == 204

    old = hang | {"id": "older-123"}
    send(old)
    text = metrics.shared("app", "1", db=db)
    assert 'fieldkit_phone_diagnostics_last_day{kind="hang"} 1\n' in text
    assert "phone_longest_hang" not in text
    bad = [
        hang | {"id": f"bad-ms-{i}", "hang_ms": ms}
        for i, ms in enumerate([None, -1, 0, True, "3", 3.2, 86400001])
    ]
    send(*bad, hang | {"id": "crash-123", "kind": "crash", "hang_ms": 9000})
    assert "phone_longest_hang" not in metrics.shared("app", "1", db=db)
    measured = hang | {"id": "measured-1", "hang_ms": 3250}
    send(measured, hang | {"id": "measured-2", "hang_ms": 500})
    send(measured | {"hang_ms": 6000}, old | {"hang_ms": 10000})
    text = metrics.shared("app", "1", db=db)
    assert "fieldkit_phone_longest_hang_last_day_seconds 3.25\n" in text
    assert 'fieldkit_phone_diagnostics_last_day{kind="hang"} 10\n' in text
    assert 'fieldkit_phone_diagnostics_last_day{kind="crash"} 1\n' in text
    assert "measured-1" not in text and "3,2 s" not in text
    db.run("UPDATE fk_diagnostics SET received = '2000-01-01 00:00:00'")
    send(measured)
    text = metrics.shared("app", "1", db=db)
    assert 'fieldkit_phone_diagnostics_last_day{kind="hang"} 0\n' in text
    assert "phone_longest_hang" not in text
    assert (
        'fieldkit_phone_diagnostics_total{kind="hang",version="1",build="1",os="27"} 10\n' in text
    )


def test_a_measured_hang_can_retry_and_an_older_server_can_still_write(tmp_path):
    db = DB(tmp_path / "app.db", runs.SCHEMA)
    report = diagnostics.Report("hang-123", "hang", "1", "1", "27", "3 s", 3000)
    assert diagnostics.keep(db, [report]) == [report]
    assert diagnostics.keep(db, [report]) == [report]
    diagnostics.told(db, [report])
    assert diagnostics.keep(db, [report]) == []
    now = dt.datetime.now(dt.timezone.utc)
    for hours in (23, 25):
        # A rollback writes the original eight columns without naming them.
        db.run(
            "INSERT OR IGNORE INTO fk_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            f"crash-{hours}",
            (now - dt.timedelta(hours=hours)).strftime(runs.FORMAT),
            "crash",
            "1",
            "1",
            "27",
            "Signal 11",
        )
    text = metrics.shared("app", "1", db=db)
    assert 'fieldkit_phone_diagnostics_last_day{kind="crash"} 1\n' in text
    assert 'fieldkit_phone_diagnostics_last_day{kind="hang"} 1\n' in text
    assert "fieldkit_phone_longest_hang_last_day_seconds 3\n" in text
