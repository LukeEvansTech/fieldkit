"""What /metrics says of an app beyond its runs: requests, errors, model use, sources, crashes."""

import datetime as dt
import io
import json
import logging
import subprocess
from pathlib import Path

import fieldkit
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import api, config, diagnostics, llm, logs, metrics, notify, runs, traffic
from fieldkit.db import DB

PHONE = {"User-Agent": "PRwatch/0.1.3 (4; iOS 27.2)"}
BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh)"}


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "app.db", runs.SCHEMA)


@pytest.fixture
def client(db):
    app = FastAPI()

    @app.get("/items/{item_id}")
    def item(item_id: str):
        if item_id == "bad":
            raise RuntimeError("token=hunter2")
        return {"id": item_id}

    @app.get("/api/v1/boom")
    def boom():
        raise RuntimeError("token=hunter2")

    metrics.mount(app, "prwatch", "1.0.0", None, db=db)
    api.mount(app, name="prwatch", version="1.0.0", db=db)
    return TestClient(app, raise_server_exceptions=False)


def series(client, name):
    text = client.get("/metrics").text
    return {line for line in text.splitlines() if line.startswith(name)}


def test_requests_are_counted_by_template_client_and_answer(client):
    client.get("/items/1", headers=BROWSER)
    client.get("/items/2", headers=BROWSER)
    client.get("/items/3", headers=PHONE)
    client.get("/items/4", headers={"User-Agent": "curl/8"})
    client.get("/health")
    assert series(client, "fieldkit_http_requests_total") == {
        'fieldkit_http_requests_total{route="/items/{item_id}",client="browser",status="2xx"} 2',
        'fieldkit_http_requests_total{route="/items/{item_id}",client="phone",status="2xx"} 1',
        'fieldkit_http_requests_total{route="/items/{item_id}",client="agent",status="2xx"} 1',
    }


def test_nothing_a_caller_writes_becomes_a_label(client):
    evil = 'x"} 1\nfieldkit_evil{a="b'
    for path in ("/wp-admin/hunter2.php", "/items/hunter2", "/api/v1/hunter2", "/%22%7D%0Ahunter2"):
        client.get(path, headers={"User-Agent": "hunter2/1.0 (evil; iOS x)"})
        client.request("HUNTER2", path, headers={"User-Agent": "Mozilla/hunter2"})
    client.get("/items/1", headers={"User-Agent": evil.replace("\n", " ")})
    text = client.get("/metrics").text
    assert "hunter2" not in text.lower() and "evil" not in text
    routes = {s.split('route="')[1].split('"')[0] for s in series(client, "fieldkit_http_requests")}
    assert routes == {"/items/{item_id}", "other"}


def test_an_exception_counts_as_a_5xx_and_by_its_type_alone(client):
    assert client.get("/items/bad", headers=BROWSER).status_code == 500
    text = client.get("/metrics").text
    assert (
        'fieldkit_http_requests_total{route="/items/{item_id}",client="browser",status="5xx"} 1'
        in text
    )
    assert 'fieldkit_http_exceptions_total{route="/items/{item_id}",type="RuntimeError"} 1' in text
    assert "hunter2" not in text


def test_the_number_of_series_is_capped(monkeypatch):
    # pylint: disable=protected-access
    monkeypatch.setattr(traffic, "CAP", 2)
    for name in ("a", "b", "c", "d", "a"):
        traffic._add(traffic._errors, (name, "X"))
    assert traffic._errors == {
        ("a", "X"): 2,
        ("b", "X"): 1,
        ("other", "other"): 2,
    }


def test_a_phone_version_shows_how_it_is_answered(client):
    client.get("/api/v1/status", headers=PHONE)
    client.get("/api/v1/nowhere", headers=PHONE)
    name = 'fieldkit_phone_requests_total{version="0.1.3",build="4",os="27.2",status='
    assert series(client, "fieldkit_phone_requests_total") == {
        f'{name}"2xx"}} 1',
        f'{name}"4xx"}} 1',
    }
    client.get("/api/v1/boom", headers=PHONE)
    assert f'{name}"5xx"}} 1' in series(client, "fieldkit_phone_requests_total")
    assert 'prwatch_phone_requests_total{version="0.1.3",build="4",os="27.2"} 3' in series(
        client, "prwatch_phone_requests_total"
    )


def test_model_use_outlives_a_restart(client, db):
    llm.record("gpt-x", "ok", 0.25)
    llm.record("gpt-x", "failed")
    client.get("/metrics")
    assert not llm._unkept  # pylint: disable=protected-access  # as after a restart
    llm.record("gpt-x", "ok", 0.5)
    llm.record("gpt-x", "ok", float("nan"))
    assert series(client, "fieldkit_model_") == {
        'fieldkit_model_calls_total{model="gpt-x",outcome="ok"} 3',
        'fieldkit_model_calls_total{model="gpt-x",outcome="empty"} 0',
        'fieldkit_model_calls_total{model="gpt-x",outcome="failed"} 1',
        'fieldkit_model_spend_usd_total{model="gpt-x"} 0.75',
    }
    assert db.get(llm.KEPT, {})["gpt-x"]["cost"] == 0.75


def test_model_use_is_shown_and_kept_for_later_when_the_database_is_busy(client, db):
    llm.record("m", "ok", 1)
    with db.tx() as held:
        held.execute("BEGIN IMMEDIATE")
        assert 'fieldkit_model_spend_usd_total{model="m"} 1' in series(
            client, "fieldkit_model_spend"
        )
    assert 'fieldkit_model_spend_usd_total{model="m"} 1' in series(client, "fieldkit_model_spend")
    assert not llm._unkept  # pylint: disable=protected-access


def test_models_past_the_cap_are_other():
    for n in range(llm.MODELS + 5):
        llm.record(f"m{n}", "ok", 1)
    used = llm.totals(None)
    assert len(used) == llm.MODELS + 1 and used["other"]["ok"] == 5


class _Reply(io.BytesIO):
    def __init__(self, body, cost):
        super().__init__(json.dumps(body).encode())
        self.headers = {"x-litellm-response-cost": cost}


def test_the_client_counts_its_own_calls(monkeypatch):
    model = llm.LLM("https://llm.example", "k", "m")
    replies = [
        _Reply({"choices": [{"message": {"content": "hi"}}]}, "0.5"),
        _Reply({"choices": [{"message": {"content": None}}]}, "0.25"),
        _Reply({}, "x"),
    ]

    def answer(*_a, **_k):
        if replies:
            return replies.pop(0)
        raise TimeoutError

    monkeypatch.setattr(llm._OPENER, "open", answer)  # pylint: disable=protected-access
    said = [model.complete("q") for _ in range(4)]
    assert said == ["hi", "", None, None]
    assert llm.totals(None) == {"m": {"ok": 1, "cost": 0.75, "empty": 2, "failed": 1}}
    assert (model.usage.calls, model.usage.cost) == (3, 0.75)


def test_each_source_says_when_it_last_read_and_how_long_it_took(client, db, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    def run(days, **sources):
        at = now - dt.timedelta(days=days)
        monkeypatch.setattr(runs, "now", lambda: at.strftime(runs.FORMAT))
        run_id = runs.start(db)
        for name, (count, seconds) in sources.items():
            runs.source(db, run_id, name, count, None if count else "TimeoutError", seconds)
        runs.finish(db, run_id)
        return round(at.timestamp())

    run(30, Retired=(5, 1.0))
    good = run(2, Den=(5, 1.5), Yard=(3, 1.0))
    last = run(1, Den=(None, 30.0), Yard=(4, 2.0), Never=(None, 1.0))
    assert series(client, "fieldkit_source_last_read") == {
        f'fieldkit_source_last_read_timestamp_seconds{{source="Den"}} {good}',
        f'fieldkit_source_last_read_timestamp_seconds{{source="Yard"}} {last}',
        'fieldkit_source_last_read_timestamp_seconds{source="Never"} 0',
    }
    assert 'fieldkit_source_last_duration_seconds{source="Den"} 30' in series(
        client, "fieldkit_source_last_duration"
    )
    monkeypatch.setattr(metrics, "SOURCES", 2)
    assert len(series(client, "fieldkit_source_last_read")) == 2


def test_alerts_of_the_last_day_are_counted_by_outcome(client, db, monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: "2020-01-01 00:00:00")
    notify.keep(db, "Old", "", "sent")
    monkeypatch.undo()
    notify.keep(db, "New", "", "sent")
    assert series(client, "fieldkit_notifications_last_day") == {
        'fieldkit_notifications_last_day{status="sent"} 1',
        'fieldkit_notifications_last_day{status="failed"} 0',
    }


REPORT = {
    "id": "0B1D-1234",
    "kind": "crash",
    "version": "0.3.1",
    "build": "12",
    "os": "27.2",
    "reason": "Segmentation\nfault",
}


def test_a_crash_is_kept_counted_and_told_once(tmp_path, monkeypatch):
    base, told = DB(tmp_path / "a.db", runs.SCHEMA), []
    monkeypatch.setattr(notify, "send", lambda *a, **k: told.append(a[1:]) or "sent")
    app = FastAPI()
    metrics.mount(app, "okimono", "1", None, db=base)
    api.mount(app, name="okimono", version="1", db=base, common=config.Common.load("OKIMONO"))
    client = TestClient(app)
    hang = REPORT | {"id": "0B1D-5678", "kind": "hang", "reason": None}
    for _ in range(2):  # the phone did not hear the first answer
        sent = client.post("/api/v1/diagnostics", json={"reports": [REPORT, hang]})
        assert sent.status_code == 204
    facts = "Version 0.3.1 (12) · iOS 27.2 · Segmentation fault · and 1 more"
    assert told == [("Problem: the phone app crashed", facts)]
    labels = 'version="0.3.1",build="12",os="27.2"} 1'
    assert series(client, "fieldkit_phone_diagnostics_total") == {
        f'fieldkit_phone_diagnostics_total{{kind="{kind}",{labels}' for kind in ("crash", "hang")
    }


def test_a_report_whose_alert_failed_is_told_when_the_phone_sends_it_again(tmp_path, monkeypatch):
    base, answers = DB(tmp_path / "a.db", runs.SCHEMA), ["failed: push", "sent"]
    monkeypatch.setattr(notify, "send", lambda *a, **k: answers.pop(0))
    app = FastAPI()
    api.mount(app, name="okimono", version="1", db=base, common=config.Common.load("OKIMONO"))
    client = TestClient(app)
    body = {"reports": [REPORT]}
    said = [client.post("/api/v1/diagnostics", json=body).status_code for _ in range(3)]
    assert (said, answers) == ([503, 204, 204], [])


def test_half_a_character_in_a_reason_does_not_lose_the_report(client):
    body = json.dumps({"reports": [REPORT | {"reason": "\ud800 fault"}]})
    sent = client.post(
        "/api/v1/diagnostics", content=body, headers={"Content-Type": "application/json"}
    )
    assert sent.status_code == 204


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"reports": []},
        {"reports": [REPORT] * (diagnostics.MOST + 1)},
        {"reports": ["x"]},
        {"reports": [REPORT | {"kind": ["crash"]}]},
        {"reports": [REPORT | {"kind": "leak"}]},
        {"reports": [REPORT | {"version": '1"'}]},
        {"reports": [REPORT | {"build": 12}]},
        {"reports": [REPORT | {"os": "iPhone OS 27.2"}]},
        {"reports": [REPORT | {"id": ""}]},
    ],
)
def test_a_report_of_another_shape_is_refused(client, body):
    assert client.post("/api/v1/diagnostics", json=body).status_code == 400


@pytest.fixture
def lines(monkeypatch):
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", list(root.handlers))
    level, out = root.level, io.StringIO()
    monkeypatch.setattr("sys.stderr", out)
    logs.setup()
    logs.setup()
    yield lambda: [json.loads(line) for line in out.getvalue().splitlines()]
    root.setLevel(level)
    logging.getLogger("uvicorn.access").filters.clear()


def test_a_line_is_json_with_its_level_and_a_traceback_is_one_record(lines):
    logging.getLogger("app").info("read %s", 3)
    try:
        raise ValueError("no")
    except ValueError:
        logging.getLogger("app").exception("crashed")
    first, second = lines()
    assert (first["level"], first["logger"], first["message"]) == ("INFO", "app", "read 3")
    assert dt.datetime.fromisoformat(first["time"]).tzinfo
    assert second["level"] == "ERROR" and second["traceback"].endswith("ValueError: no")


def test_the_access_log_drops_answered_probes_every_query_and_a_phones_token(lines):
    access = logging.getLogger("uvicorn.access")
    form = '%s - "%s %s HTTP/%s" %d'
    for path, status in [
        ("/health", 200),
        ("/api/health", 200),
        ("/metrics", 200),
        ("/health", 503),
        ("/vote?proof=hunter2", 200),
        ("/api/v1/devices/hunter2", 204),
        ("/api/v1%2F%64evices%2Fhunter2/", 204),
        ("/api/v1//devices//hunter2", 404),
    ]:
        access.info(form, "10.0.0.1:1", "GET", path, "1.1", status)
    said = [line["message"] for line in lines()]
    assert said == [
        '10.0.0.1:1 - "GET /health HTTP/1.1" 503',
        '10.0.0.1:1 - "GET /vote HTTP/1.1" 200',
        '10.0.0.1:1 - "GET /api/v1/devices/... HTTP/1.1" 204',
        '10.0.0.1:1 - "GET /api/v1/devices/... HTTP/1.1" 204',
        '10.0.0.1:1 - "GET /api/v1//devices/... HTTP/1.1" 404',
    ]


def test_the_version_is_not_behind_the_newest_tag():
    """``fieldkit_build_info`` says which tag an app runs, so the release commit sets it."""
    found = subprocess.run(
        ["git", "tag", "--merged", "HEAD", "--sort=-v:refname", "v*"],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    if not found:
        pytest.skip("no tags in this checkout")

    def parts(version):
        return [int(n) for n in version.split(".")]

    assert parts(fieldkit.__version__) >= parts(found[0].removeprefix("v"))
