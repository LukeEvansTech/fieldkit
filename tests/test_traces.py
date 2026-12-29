# pylint: disable=protected-access
"""Trace transport boundaries, including the exact phone wire format."""

import json
import logging
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import api, clients, llm, logs, net, runs, traces, traffic
from fieldkit.db import DB

TRACE = "ab" * 16
PARENT = "cd" * 8


@pytest.fixture
def sent(monkeypatch):
    result = []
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
    child, root = sent
    assert root["parentSpanId"] == PARENT and root["name"] == "/items/{item}"
    assert child["parentSpanId"] == root["spanId"] == lines[0]["span_id"]
    assert root["traceId"] == lines[0]["trace_id"] == child["traceId"] == TRACE
    assert "sensitive" not in json.dumps(sent)
    assert not traces.log_fields()
    http.get("/items/1", headers={"traceparent": f"00-{TRACE}-{PARENT}-00"})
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
