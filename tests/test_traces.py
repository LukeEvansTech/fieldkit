# pylint: disable=protected-access
"""Trace transport boundaries, including the exact phone wire format."""

import asyncio
import contextvars
import datetime as dt
import http.client as transport
import json
import logging
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import (
    api,
    clients,
    collect,
    llm,
    logs,
    mail,
    net,
    notify,
    push,
    runs,
    scheduler,
    traces,
    traffic,
)
from fieldkit.db import DB

TRACE = "ab" * 16
PARENT = "cd" * 8


@pytest.fixture
def sent(monkeypatch):
    result = []
    monkeypatch.setattr(traces, "_SLOW_NS", 10**15)
    monkeypatch.setattr(traces, "_ENDPOINT", "http://collector.example/v1/traces")
    monkeypatch.setattr(traces, "_enqueue", lambda service, spans: result.extend(spans))
    return result


def client():
    app = FastAPI()
    api.errors(app)
    traffic.watch(app)
    return app, TestClient(app)


def test_request_context_and_safe_fields(sent, tmp_path):
    app, http = client()
    db = DB(tmp_path / "test.db", "")
    lines = []

    @app.get("/items/{item}")
    def item():
        db.one("SELECT 'sensitive'")
        record = logging.LogRecord("test", logging.INFO, "", 0, "read", (), None)
        lines.append(json.loads(logs._Json().format(record)))
        return {"ok": True}

    header = {"traceparent": f"00-{TRACE}-{PARENT}-01"}
    reply = http.get("/items/sensitive?private=sensitive", headers=header)
    assert reply.headers["fieldkit-traces"] == "1"
    assert reply.headers["fieldkit-trace-phases"] == "1"
    child, root = sent
    assert root["parentSpanId"] == PARENT and root["name"] == "/items/{item}"
    assert child["parentSpanId"] == root["spanId"] == lines[0]["span_id"]
    assert root["traceId"] == lines[0]["trace_id"] == child["traceId"] == TRACE
    assert "sensitive" not in json.dumps(sent)
    assert not traces.log_fields()
    skipped = http.get("/items/1", headers={"traceparent": f"00-{TRACE}-{PARENT}-00"})
    assert "fieldkit-traces" not in skipped.headers
    assert "fieldkit-trace-phases" not in skipped.headers
    http.get("/health")
    assert len(sent) == 2


def test_errors_and_invalid_parent(sent):
    with pytest.raises(ValueError):
        with traces.span(
            "scheduled.run", root=True, header="00-" + "0" * 32 + "-" + PARENT + "-01"
        ):
            with traces.span("source.read"):
                raise ValueError("private detail")
    child, root = sent
    assert "parentSpanId" not in root
    assert child["parentSpanId"] == root["spanId"]
    assert root["status"]["code"] == child["status"]["code"] == 2
    assert "private detail" not in json.dumps(sent)
    assert not traces.log_fields()


def test_phone_handoff(sent):
    _, http = client()
    row = {
        "id": PARENT,
        "name": "ios.read",
        "start_us": time.time_ns() // 1000,
        "duration_us": 1000,
    }
    child = dict(row, id="bc" * 8, name="ios.request", parent=PARENT, extra="discard")
    body = {"trace_id": TRACE, "spans": [row, child]}
    url = "/api/v1/traces"
    assert http.post(url, json=body).status_code == 204
    assert len(sent) == 2 and sent[1]["parentSpanId"] == PARENT and sent[1]["kind"] == 3
    assert "discard" not in json.dumps(sent)
    assert http.post(url, headers={"Origin": "https://other.example"}, json=body).status_code == 403
    large = http.post(url, content=b"x" * 16385)
    assert large.status_code == 413 and large.json()["error"]
    bad = http.post(url, json={})
    assert bad.status_code == 400 and bad.json()["error"]
    for change in [
        {"name": "private"},
        {"duration_us": True},
        {"start_us": 1},
        {"parent": "ff" * 8},
        {"id": PARENT},
        {"id": ""},
        {"name": []},
        {"parent": None},
    ]:
        assert (
            http.post(url, json=dict(body, spans=[row, dict(child, **change)])).status_code == 400
        )
    assert len(sent) == 2


def test_disabled(monkeypatch):
    monkeypatch.setattr(traces, "_ENDPOINT", "")
    _, http = client()
    assert http.post("/api/v1/traces", json={}).status_code == 404
    with traces.span("scheduled.run", root=True) as span:
        assert span is None


def test_notification_failure_is_private(sent):
    @traces.measured("notification.send", traces.delivery)
    def notify():
        return "failed: private detail"

    with traces.span("scheduled.run", root=True):
        assert notify() == "failed: private detail"
    assert sent[0]["status"] == {"code": 2}
    assert "private detail" not in json.dumps(sent)


def test_export_failure_never_changes_the_response(monkeypatch):
    def refuse(*_):
        raise RuntimeError("private detail")

    monkeypatch.setattr(traces, "_ENDPOINT", "http://collector.example")
    monkeypatch.setattr(traces, "_enqueue", refuse)
    app, http = client()

    @app.get("/read")
    def read():
        return {"result": 1}

    assert http.get("/read").json() == {"result": 1}
    row = {"id": PARENT, "name": "ios.read", "start_us": time.time_ns() // 1000, "duration_us": 1}
    assert http.post("/api/v1/traces", json={"trace_id": TRACE, "spans": [row]}).status_code == 204


def test_run_now_preserves_request_context(sent, tmp_path):
    db = DB(tmp_path / "runs.db", runs.SCHEMA)
    seen = []

    def run(_trigger):
        seen.append(traces.log_fields())
        raise RuntimeError("private detail")

    with traces.span("http.request", root=True) as request:
        assert runs.begin(db, run) == "failed"
        assert traces.log_fields()["span_id"] == request.id
    # begin() returns as soon as the job answers, just before the worker closes its span.
    deadline = time.monotonic() + 2
    while len(sent) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    child = next(item for item in sent if item["name"] == "manual.run")
    assert child["status"]["code"] == 2 and child["parentSpanId"] == request.id
    assert seen == [{"trace_id": request.trace, "span_id": child["spanId"]}]


def test_reports_do_not_inflate_usage(sent, monkeypatch):
    _, http = client()
    calls = []
    monkeypatch.setattr(traffic, "_observe", lambda *_: calls.append("request"))
    monkeypatch.setattr(clients, "record", lambda *_, **__: calls.append("client"))
    headers = {"User-Agent": "Example/1.2.3 (4; iOS 26.0)"}
    http.get("/api/v1/missing", headers=headers)
    assert sorted(calls) == ["client", "request"]
    calls.clear()
    assert http.post("/api/v1/traces", headers=headers, json={}).status_code == 400
    assert not calls
    assert len(sent) == 1


def test_manual_run_respects_unsampled_requests(sent, tmp_path):
    db = DB(tmp_path / "test.db", runs.SCHEMA)
    with traces.span("http.request", root=True, header=f"00-{TRACE}-{PARENT}-00"):
        assert runs.begin(db, lambda _: not traces.log_fields()) is True
    assert not sent
    with traces.span("scheduled.run", root=True):
        assert llm.LLM("", "", "").complete("private") is None
    assert sent[0]["attributes"] == [{"key": "outcome", "value": {"stringValue": "off"}}]


def test_exclusion_only_applies_to_enabled_uploads(monkeypatch):
    monkeypatch.setattr(traces, "_ENDPOINT", "")
    app, _ = client()
    scope = {"method": "POST", "path": "/app/api/v1/traces", "root_path": "/app", "app": app}
    assert not clients.is_trace_report(scope)
    app.fk_phone_traces = True
    assert clients.is_trace_report(scope)
    assert not clients.is_trace_report(dict(scope, method="GET"))


def test_otlp_transport_and_backpressure(monkeypatch):
    requests = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):  # pylint: disable=invalid-name
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, self.headers["Content-Type"], json.loads(data)))
            self.send_response(503 if len(requests) == 1 else 200)
            self.end_headers()

        def log_message(self, *args):
            pass

    pending = queue.Queue(maxsize=1)
    monkeypatch.setattr(traces, "_worker", threading.current_thread())
    monkeypatch.setattr(traces, "_pending", pending)
    monkeypatch.setattr(traces, "_lost", 0)
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        endpoint = f"http://127.0.0.1:{server.server_port}/v1/traces"
        monkeypatch.setattr(traces, "_ENDPOINT", endpoint)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            with traces.span("scheduled.run", root=True) as active:
                active.status = 503
            with traces.span("scheduled.run", root=True):
                pass
            assert traces._lost == 1
            batch = [pending.get_nowait()]
            with pytest.raises(ValueError, match="trace refused"):
                traces._send(batch)
            traces._send(batch)
            path, content, body = requests[1]
            assert (path, content) == ("/v1/traces", "application/json")
            exported = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
            assert exported["attributes"][0]["value"] == {"intValue": "503"}
            assert exported["traceId"] == active.trace
        finally:
            server.shutdown()
            thread.join(timeout=2)
    monkeypatch.setattr(traces, "_ENDPOINT", "file:///invalid")
    with pytest.raises(ValueError, match="invalid collector"):
        traces._send(batch)


def test_http_attempts_and_wait_are_linked(sent):
    attempts = []

    class Source(BaseHTTPRequestHandler):
        def do_GET(self):  # pylint: disable=invalid-name
            attempts.append(self.path)
            self.send_response(503 if len(attempts) == 1 else 200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Source) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            with traces.span("scheduled.run", root=True):
                net.request(
                    "GET",
                    f"http://127.0.0.1:{server.server_port}/private",
                    retry=net.Retry(attempts=2, sleep=lambda _: None),
                )
        finally:
            server.shutdown()
            thread.join(timeout=2)
    assert [item["name"] for item in sent[:3]] == [
        "http.attempt",
        "http.retry_wait",
        "http.attempt",
    ]
    assert all(item["parentSpanId"] == sent[3]["spanId"] for item in sent[:3])
    assert "private" not in json.dumps(sent)


def test_outer_exception_log_finds_the_request(sent):
    app, http = client()

    @app.get("/failure")
    def fail():
        raise RuntimeError("private detail")

    with pytest.raises(RuntimeError) as caught:
        http.get("/failure")
    exc = caught.value
    record = logging.LogRecord(
        "uvicorn.error", logging.ERROR, "", 0, "failed", (), (type(exc), exc, exc.__traceback__)
    )
    message = json.loads(logs._Json().format(record))
    assert message["trace_id"] == sent[0]["traceId"] and message["span_id"] == sent[0]["spanId"]
    assert sent[0]["attributes"][0]["value"] == {"intValue": "500"}
    assert "private detail" not in json.dumps(sent)
    assert not traces.log_fields()


def test_database_phases(sent, tmp_path, monkeypatch):
    db = DB(tmp_path / "test.db")
    monkeypatch.setattr(traces, "_SLOW_NS", 0)
    with traces.span("http.request", root=True):
        db.put("private", 1)
    tx, *phases, root = sent
    assert tx["parentSpanId"] == root["spanId"]
    assert [p["name"] for p in phases] == [
        "sqlite.acquire",
        "sqlite.work",
        "sqlite.commit",
        "sqlite.close",
    ]
    for p in phases:
        assert p["parentSpanId"] == tx["spanId"] and p["traceId"] == tx["traceId"]
        assert (
            int(tx["startTimeUnixNano"])
            <= int(p["startTimeUnixNano"])
            <= int(p["endTimeUnixNano"])
            <= int(tx["endTimeUnixNano"])
        )
    assert "private" not in json.dumps(sent)
    sent.clear()
    monkeypatch.setattr(traces, "_SLOW_NS", 10**15)
    with traces.span("http.request", root=True):
        assert db.get("private", 0) == 1
        with pytest.raises(ValueError), db.tx() as c:
            c.execute("DELETE FROM kv")
            raise ValueError("private")
    assert [s["name"] for s in sent[0:-1]] == [
        "sqlite.transaction",
        "sqlite.transaction",
        "sqlite.acquire",
        "sqlite.work",
        "sqlite.rollback",
        "sqlite.close",
    ]
    assert sent[1]["status"]["code"] == 2
    assert db.get("private", 0) == 1 and "private" not in json.dumps(sent)


@pytest.mark.parametrize(
    "phase", ["prepare", "auth", "refresh", "refresh_wait", "dispatch", "cache_store"]
)
def test_phone_phases(sent, phase):
    row = {"id": PARENT, "name": "ios.read", "start_us": time.time_ns() // 1000, "duration_us": 1}
    child = dict(row, id="bc" * 8, parent=PARENT, name="ios." + phase)
    assert traces.phone(json.dumps({"trace_id": TRACE, "spans": [row, child]}).encode())
    assert sent[1]["name"] == child["name"] and sent[1]["parentSpanId"] == PARENT


def test_worker_context_change_after_commit(sent, tmp_path):
    db = DB(tmp_path / "db", "")
    with traces.span("http.request", root=True):
        tx = db.tx()
        conn = contextvars.copy_context().run(tx.__enter__)
        conn.execute("CREATE TABLE saved (id INTEGER)")
        conn.execute("INSERT INTO saved VALUES (1)")
        contextvars.copy_context().run(tx.__exit__, None, None, None)
    assert db.one("SELECT id FROM saved")[0] == 1
    assert sent[0]["name"] == "sqlite.transaction"
    assert sent[0]["parentSpanId"] == sent[1]["spanId"]
    skipped = traces.span("request", root=True, header=f"00-{TRACE}-{PARENT}-00")
    assert contextvars.copy_context().run(skipped.__enter__) is None
    contextvars.copy_context().run(skipped.__exit__, None, None, None)
    assert not traces.log_fields()


def test_invalid_endpoints_are_disabled(monkeypatch):
    for endpoint in [
        "file:///temp",
        "https://example.invalid:bad",
        "https://a:b@example.invalid",
        "https://[",
        "http://host/a b",
    ]:
        monkeypatch.setattr(traces, "_ENDPOINT", endpoint)
        assert not traces.enabled()
    _, http = client()
    assert "fieldkit-traces" not in http.get("/missing").headers


@pytest.mark.parametrize(
    "endpoint,connection,port",
    [
        ("http://[::1]/v1/traces", transport.HTTPConnection, 80),
        ("https://[::1]/v1/traces", transport.HTTPSConnection, 443),
        ("https://[::1]:4318/v1/traces", transport.HTTPSConnection, 4318),
    ],
)
def test_ipv6_collector_port(monkeypatch, endpoint, connection, port):
    requests = []

    def capture(conn, method, path, *_):
        requests.append((type(conn), conn.host, conn.port, method, path))

    monkeypatch.setattr(transport.HTTPConnection, "request", capture)
    monkeypatch.setattr(
        transport.HTTPConnection, "getresponse", lambda _: SimpleNamespace(status=200)
    )
    monkeypatch.setattr(traces, "_ENDPOINT", endpoint)
    assert traces.enabled()
    traces._send([])
    assert requests == [(connection, "::1", port, "POST", "/v1/traces")]


def test_child_burst_reserves_room_for_parent(monkeypatch):
    pending = queue.Queue(maxsize=40)
    monkeypatch.setattr(traces, "_pending", pending)
    monkeypatch.setattr(traces, "_worker", threading.current_thread())
    monkeypatch.setattr(traces, "_lost", 0)
    monkeypatch.setattr(traces, "_ENDPOINT", "https://collector.example")
    with traces.span("scheduled.run", root=True):
        for _ in range(50):
            with traces.span("sqlite.transaction"):
                pass
    assert pending.qsize() == 9
    assert traces._lost == 42
    while pending.qsize() > 1:
        pending.get_nowait()
    assert pending.get_nowait()["scopeSpans"][0]["spans"][0]["name"] == "scheduled.run"


def test_worker_recovers_after_a_batch_fails(monkeypatch, caplog):
    class Finished(Exception):
        pass

    class TestQueue(queue.Queue):
        def get(self, block=True, timeout=None):
            if block and self.empty():
                raise Finished
            return super().get(block, timeout)

    class Clock:
        @staticmethod
        def monotonic():
            return 1

        @staticmethod
        def sleep(seconds):
            assert seconds == 5

    groups = TestQueue()
    for i in range(65):
        groups.put({"number": i})
    sent = []

    def send(batch):
        sent.append(len(batch))
        if len(sent) < 3:
            raise ConnectionRefusedError("private failure")

    monkeypatch.setattr(traces, "_pending", groups)
    monkeypatch.setattr(traces, "time", Clock)
    monkeypatch.setattr(traces, "_send", send)
    with pytest.raises(Finished):
        traces._drain()
    assert sent == [32, 32, 1]
    assert "private failure" not in caplog.text
    assert caplog.text.count("Trace batch dropped") == 1


def test_mid_upload_disconnect_discards_partial_report(sent):
    app, _ = client()
    events = iter(
        [{"type": "http.request", "body": b"{", "more_body": True}, {"type": "http.disconnect"}]
    )
    results = []

    async def receive():
        return next(events)

    async def send(event):
        results.append(event)

    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "https",
        "path": "/api/v1/traces",
        "headers": [],
        "query_string": b"",
    }
    asyncio.run(app(scope, receive, send))
    assert results[0]["status"] == 204 and not sent


def test_mounted_metrics_are_not_traced(sent):
    app, _ = client()

    @app.get("/metrics")
    def scrape():
        with traces.span("sqlite.transaction"):
            return {}

    http = TestClient(app, root_path="/app")
    assert http.get("/app/metrics").status_code == 200
    assert not sent


def test_phone_bursts_leave_room_for_requests(monkeypatch):
    pending = queue.Queue(maxsize=96)
    monkeypatch.setattr(traces, "_pending", pending)
    monkeypatch.setattr(traces, "_worker", threading.current_thread())
    monkeypatch.setattr(traces, "_lost", 0)
    monkeypatch.setattr(traces, "_ENDPOINT", "https://collector.example")
    row = {"id": PARENT, "name": "ios.read", "start_us": time.time_ns() // 1000, "duration_us": 10}
    for _ in range(100):
        assert traces.phone(json.dumps({"trace_id": TRACE, "spans": [row]}).encode())
    with traces.span("http.request", root=True, header=""):
        pass
    assert pending.qsize() == 3 and traces._lost == 98


def test_a_failed_job_is_followed_by_a_new_trace(sent, monkeypatch):
    starts = []

    def job():
        starts.append(traces.log_fields())
        if len(starts) == 1:
            raise ValueError("private failure")
        worker.stop()

    monkeypatch.setattr(
        scheduler, "next_time", lambda *_: dt.datetime.fromtimestamp(0, dt.timezone.utc)
    )
    worker = scheduler.Handle("* * * * *", "UTC", job, "private job")
    worker.run()
    assert sent[0]["status"]["code"] == 2 and "status" not in sent[1]
    assert starts[0]["trace_id"] != starts[1]["trace_id"]
    assert "private" not in json.dumps(sent)


def test_telemetry_keeps_source_and_delivery_details_private(sent, tmp_path):
    db = DB(tmp_path / "notify.db", "")
    with traces.span("scheduled.run", root=True):
        assert collect.run([("private source", list)])[0].items is None
        assert notify.send("", "private title", "private body") == "off"
        assert push.send(db, SimpleNamespace(push_on=False), "private title", "private body") == []
        assert mail.send("", -1, "private", "private", "private", "", "").startswith("failed:")
    assert {span["name"] for span in sent} >= {
        "source.read",
        "source.filter",
        "mail.send",
        "notification.send",
        "apns.send",
    }
    assert "private" not in json.dumps(sent)


def test_standalone_timings_leave_custom_errors_alone(sent):
    app = FastAPI()

    @app.exception_handler(404)
    async def missing(_request, _error):
        return api.problem(404, "Custom response.")

    traffic.watch(app)
    handlers = app.exception_handlers.copy()
    api.timings(app)
    api.timings(app)
    assert app.exception_handlers == handlers
    assert sum(route.path == "/api/v1/traces" for route in app.routes) == 1
    http = TestClient(app)
    reply = http.get("/api/v1/missing")
    assert reply.status_code == 404 and reply.json()["error"] == "Custom response."
    assert reply.headers["fieldkit-traces"] == "1"
    assert http.post("/api/v1/traces", json={}).status_code == 400
    assert len(sent) == 1
