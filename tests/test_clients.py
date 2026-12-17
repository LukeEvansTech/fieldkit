"""Which phone app versions are calling: the agent is parsed strictly, counted under /api/v1 only,
and shown on /metrics only once a phone has called."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import api, clients, guard, metrics, runs
from fieldkit.db import DB

PHONE = "PRwatch/0.1.3 (4; iOS 27.2)"


@pytest.fixture(autouse=True)
def fresh():
    clients.reset()
    yield
    clients.reset()


def counts():
    fams = clients.gauges()
    if not fams:
        return {}
    return {tuple(labels.values()): n for labels, n in fams["phone_requests_total"].samples}


def test_the_phone_agent_is_read():
    assert clients.parse(PHONE) == ("0.1.3", "4", "27.2")
    assert clients.parse("Sleeper/1 (123456; iOS 18)") == ("1", "123456", "18")


@pytest.mark.parametrize(
    "agent",
    [
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15",
        "curl/8.7.1",
        "",
        "A" * 33 + "/0.1.3 (4; iOS 27.2)",
        "PRwatch/0.1.3 (4; iOS 27.2) extra",
        "PRwatch/0.1.3.1.2 (4; iOS 27.2)",
        "PRwatch/0.1.3 (1234567; iOS 27.2)",
        "PRwatch/0.1.3\n (4; iOS 27.2)",
        "PRwatch/0.1.3 (4\n; iOS 27.2)",
        "PRwatch/0.1.3 (4; iOS 27.2\n)",
        'PR"watch/0.1.3 (4; iOS 27.2)',
        'PRwatch/0.1"3 (4; iOS 27.2)',
        'PRwatch/0.1.3 ("4; iOS 27.2)',
        'PRwatch/0.1.3 (4; iOS 27"2)',
        "PRwatch/0.1.3 (4; iOS 27.2)\n",
    ],
)
def test_anything_else_is_ignored(agent):
    assert clients.parse(agent) is None


def app_with_api(tmp_path):
    app = FastAPI()

    @app.get("/page")
    def page():
        return {}

    api.mount(app, name="okimono", version="1", db=DB(tmp_path / "a.db", runs.Ledger().schema))
    return app


def test_a_phone_request_under_the_api_counts_and_nothing_else_does(tmp_path):
    client = TestClient(app_with_api(tmp_path))
    client.get("/api/v1/status", headers={"User-Agent": PHONE})
    client.get("/api/v1/nowhere", headers={"User-Agent": PHONE})
    client.get("/page", headers={"User-Agent": PHONE})
    client.get("/api/v10/x", headers={"User-Agent": PHONE})
    client.get("/api/v1/status", headers={"User-Agent": "Mozilla/5.0 (iPhone)"})
    assert counts() == {("0.1.3", "4", "27.2"): 2}


def test_watching_twice_counts_once(tmp_path):
    app = app_with_api(tmp_path)
    api.errors(app)
    clients.watch(app)
    TestClient(app).get("/api/v1/status", headers={"User-Agent": PHONE})
    assert counts() == {("0.1.3", "4", "27.2"): 1}


def test_an_app_mounted_under_a_path_still_counts(tmp_path):
    outer = FastAPI()
    outer.mount("/collector", app_with_api(tmp_path))
    client = TestClient(outer)
    client.get("/collector/api/v1/status", headers={"User-Agent": PHONE})
    client.get("/collector/page", headers={"User-Agent": PHONE})
    assert counts() == {("0.1.3", "4", "27.2"): 1}


def test_past_the_cap_the_least_recently_seen_is_dropped():
    for build in range(clients.CAP):
        clients.record(clients.Client("1.0", str(build), "27.2"), now=1000 + build)
    clients.record(clients.Client("1.0", "0", "27.2"), now=2000)  # 0 is now the most recent
    clients.record(clients.Client("2.0", "1", "27.2"), now=2001)
    seen = counts()
    assert len(seen) == clients.CAP
    assert ("1.0", "1", "27.2") not in seen
    assert seen[("1.0", "0", "27.2")] == 2
    assert seen[("2.0", "1", "27.2")] == 1


def test_metrics_show_the_phone_families_only_after_a_phone_called(tmp_path):
    app = app_with_api(tmp_path)
    metrics.mount(app, "okimono", "1", lambda: 1764172800, lambda: {"pieces": 3})
    client = TestClient(app)
    before = client.get("/metrics").text
    assert "phone" not in before
    assert "okimono_pieces 3" in before
    client.get("/api/v1/status", headers={"User-Agent": PHONE})
    text = client.get("/metrics").text
    labels = '{version="0.1.3",build="4",os="27.2"}'
    assert "# TYPE okimono_phone_requests_total counter" in text
    assert f"okimono_phone_requests_total{labels} 1" in text
    assert "# TYPE okimono_phone_last_seen_timestamp_seconds gauge" in text
    assert f"okimono_phone_last_seen_timestamp_seconds{labels} " in text
    assert "okimono_pieces 3" in text


def test_the_apps_own_gauge_wins_a_clash_of_names(tmp_path):
    app = app_with_api(tmp_path)
    metrics.mount(app, "okimono", "1", None, lambda: {"phone_requests_total": 7})
    client = TestClient(app)
    client.get("/api/v1/status", headers={"User-Agent": PHONE})
    text = client.get("/metrics").text
    assert "okimono_phone_requests_total 7" in text
    assert 'okimono_phone_requests_total{version="0.1.3"' not in text


@pytest.mark.parametrize("outer_guard", [True, False])
def test_a_refused_host_cannot_count_or_change_the_last_phone(tmp_path, outer_guard):
    app = FastAPI()
    db = DB(tmp_path / "clients.db")
    hosts = frozenset({"testserver"})
    if not outer_guard:
        app.add_middleware(guard.HostGuard, hosts=hosts)
    clients.opens(app, db, "0.1.0")
    if outer_guard:
        app.add_middleware(guard.HostGuard, hosts=hosts)
    c = TestClient(app, headers={"user-agent": PHONE})
    assert c.get("/api/v1/missing", headers={"host": "other.example"}).status_code == 400
    assert not counts() and not db.get(clients.LAST, "")
    assert c.get("/api/v1/missing").status_code == 404
    assert sum(counts().values()) == 1 and db.get(clients.LAST, "") == "0.1.3"
