import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration import local
from backend.app.orchestration.store import SessionStore, StaleRun
from backend.app.schemas.api import LocalSession

MESSAGE = "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。"
ORIGIN = {"latitude": 31.23, "longitude": 121.47, "coordinate_system": local.SNAPSHOT_ID}


@pytest.fixture
def paths(restaurant_sample, tmp_path):
    path, _, _ = restaurant_sample
    with sqlite3.connect(path) as db:
        db.execute("UPDATE metadata SET snapshot_id=?,source_type='dianping_snapshot'", (local.SNAPSHOT_ID,))
    db.close()
    return {"snapshot_path": path, "session_path": tmp_path / "sessions.db"}


def test_wait_resume_restart_and_probe(paths):
    with TestClient(create_app(**paths)) as client:
        waiting = client.post("/api/sessions", json={"mode": "local", "message": MESSAGE + "距离2公里以内。"})
        assert waiting.status_code == 201 and waiting.headers["X-Snapshot-Id"] == local.SNAPSHOT_ID
        v = waiting.json()
        assert v["status"] == "waiting" and v["insights"] is None
        base = "/api/sessions/" + v["session_id"]
    with TestClient(create_app(**paths)) as client:
        assert client.get(base).json() == v
        reply = {"request_version": 1, "message": "从这里出发", "origin": ORIGIN}
        r = client.post(base + "/messages", json=reply)
        new = r.json()
        assert new["parent_run_id"] == v["run_id"] and new["request_version"] == 2
        assert new["status"] == "completed" and new["verification"]["verdict"] == "PASS"
        assert new["recommendation"]["ranking"][0]["business_id"] == "s80"
        assert new["invalidated_tasks"] == v["completed_tasks"]
        assert client.post(base + "/messages", json=reply).status_code == 409
        assert client.get("/api/runs/" + v["run_id"] + "/events").json()["events"] == v["events"]
        context = {k: new[k] for k in ("session_id", "run_id", "request_version", "snapshot_id")}
        payload = {"context": dict(context, task_id="probe")}
        url = "/api/agents/verification/runs?mode=local&from_session=true"
        assert client.post(url, json=payload).json()["data"]["verdict"] == "PASS"
        payload["recommendation"] = new["recommendation"]
        payload["recommendation"]["ranking"][0]["group_score"] = 1
        assert client.post(url, json=payload).json()["data"]["verdict"] == "FAIL"
        assert client.get(base).json()["recommendation"]["ranking"][0]["group_score"] == 100
        events = client.get("/api/runs/" + new["run_id"] + "/events?after_seq=7").json()
        assert [e["seq"] for e in events["events"]] == [8, 9]
    with TestClient(create_app(**paths)) as client:
        assert len(client.get(base).json()["events"]) == 9


def test_superseded_inflight_search_cannot_publish(paths, monkeypatch):
    store = SessionStore(paths["session_path"])
    entered, release = Event(), Event()
    dispatch = local.dispatch

    def slow(role, body, path):
        if role == "restaurant" and body.context.request_version == 2:
            entered.set()
            assert release.wait(10)
        return dispatch(role, body, path)

    monkeypatch.setattr(local, "dispatch", slow)
    with TestClient(create_app(**paths)) as client, ThreadPoolExecutor(1) as pool:
        v = client.post("/api/sessions", json={"mode": "local", "message": MESSAGE}).json()
        url = "/api/sessions/" + v["session_id"]
        future = pool.submit(client.post, url + "/messages",
                             json={"message": "人均最多100元", "request_version": 1})
        try:
            assert entered.wait(5)
            old = client.get(url).json()
            assert old["status"] == "running" and old["request_version"] == 2
            current = client.post(url + "/messages", json={"message": "人均最多120元", "request_version": 2})
            assert current.status_code == 200
        finally:
            release.set()
        late = future.result()
        assert late.status_code == 409 and late.json()["request_version"] == 3
        assert client.get(url).json() == current.json()
        assert current.json()["request"]["max_avg_cost_cny"] == 120
        cancelled = store.run(old["run_id"])
        assert cancelled.status == "cancelled" and cancelled.events[-1].status == "stale"
        assert cancelled.events[-1].task_id in current.json()["invalidated_tasks"]
        tail = client.get(f"/api/runs/{old['run_id']}/events?after_seq={len(old['events'])}").json()
        assert [event["status"] for event in tail["events"]] == ["stale"]


def test_task_budget_and_bounded_retry(paths):
    store = SessionStore(paths["session_path"])
    body = LocalSession(mode="local", message=MESSAGE)
    limited = local.run_session(store, body, path=paths["snapshot_path"], max_tasks=2)
    assert limited.stop_reason == "task_limit" and limited.recommendation is None
    failed = local.run_session(store, body, path=paths["session_path"].with_name("missing.db"))
    assert failed.status == "failed" and failed.stop_reason == "tool_failure"
    assert [e.attempt for e in failed.events if e.status == "failed"] == [1, 2]
    assert [e.trigger for e in failed.events if e.status == "failed"] == ["snapshot_unreadable"] * 2
    assert store.current(failed.session_id) == failed
    local.run_session(store, body, limited, path=paths["snapshot_path"])
    with pytest.raises(StaleRun):
        local.run_session(store, body, limited, path=paths["snapshot_path"])


def test_all_pending_is_audited_not_recommended(paths):
    with TestClient(create_app(**paths)) as client:
        v = client.post("/api/sessions", json={"mode": "local",
            "message": "上海两人聚餐，甲喜欢本帮菜，乙花生过敏，人均最多80元。"}).json()
        assert v["verification"]["verdict"] == "PASS"
        assert not v["recommendation"]["ranking"] and v["recommendation"]["pending"]
