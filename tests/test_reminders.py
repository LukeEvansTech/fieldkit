from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import api, reminders
from fieldkit.db import DB


def test_only_current_window():
    windows = {7: "week", 1: "tomorrow", 0: "today"}
    assert [reminders.stage(n, windows) for n in (8, 7, 2, 1, 0, -1)] == [
        None,
        "week",
        "week",
        "tomorrow",
        "today",
        None,
    ]


def test_preference_survives_restart(tmp_path):
    db = DB(tmp_path / "app.db")
    app = FastAPI()
    api.errors(app)
    windows = {
        60: reminders.Window("hour", "One hour"),
        5: reminders.Window("five", "5 min", False),
    }
    api.deadline_reminders(app, db, windows=windows, schedule="For saved items")
    client = TestClient(app)
    path = "/api/v1/reminders"
    initial = client.get(path).json()
    assert initial["enabled"]
    assert [w["enabled"] for w in initial["windows"]] == [True, False]
    assert client.put(path, json={"enabled": "false", "seen": False}).status_code == 422
    off = {"enabled": False, "seen": True}
    on = {"enabled": True, "seen": False}
    for bad in ("unknown", None, []):
        assert client.put(path, json=off | {"window": bad}).status_code == 422
    for _ in range(2):
        assert client.put(path, json=off | {"window": "hour"}).is_success
    assert client.put(path, json=on | {"window": "five"}).is_success
    assert not client.put(path, json=off).json()["enabled"]
    assert not reminders.enabled(DB(db.path))
    assert client.put(path, json=on).json()["enabled"]
    assert reminders.selected(DB(db.path), windows) == {5: "five"}
