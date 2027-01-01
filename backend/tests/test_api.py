import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration.synthetic import SNAPSHOT

FIXTURE = json.loads((Path(__file__).parent / "fixtures/day2.json").read_text(encoding="utf8"))


@pytest.fixture
def app():
    return create_app()


def test_health_and_normal_session_without_model_key(app):
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "snapshot_id": SNAPSHOT}
        created = client.post("/api/sessions", json=FIXTURE["create"])
        assert created.status_code == 201
        view = created.json()
        assert view["status"] == "completed"
        assert view["request"]["max_avg_cost_cny"] == 80
        assert view["recommendation"]["ranking"][0]["business_id"] == "s80"
        assert len(view["events"]) == 4
        run_id = view["run_id"]
        assert client.get(f"/api/runs/{run_id}/events?after_seq=0").json()["next_seq"] == 4
        assert client.get(f"/api/runs/{run_id}/events?after_seq=4").json() == {
            "run_id": run_id, "events": [], "next_seq": 4
        }
        assert client.get(f"/api/sessions/{view['session_id']}").json()["run_id"] == run_id


def test_missing_origin_waits_then_resumes(app):
    with TestClient(app) as client:
        response = client.post("/api/sessions", json=FIXTURE["waiting"])
        assert response.status_code == 201
        waiting = response.json()
        assert waiting["status"] == "waiting"
        assert waiting["request"]["pending_questions"] == ["从哪里出发？"]
        assert waiting["recommendation"] is None and len(waiting["events"]) == 1
        assert waiting["events"][0]["action"] == "ask_user"
        wrong = client.post(f"/api/sessions/{waiting['session_id']}/messages", json=FIXTURE["budget"])
        assert wrong.status_code == 422
        response = client.post(
            f"/api/sessions/{waiting['session_id']}/messages",
            json=FIXTURE["origin"],
        )
        assert response.status_code == 200
        resumed = response.json()
        assert resumed["session_id"] == waiting["session_id"]
        assert resumed["run_id"] != waiting["run_id"]
        assert resumed["request"]["pending_questions"] == []
        assert resumed["recommendation"]["ranking"][0]["group_score"] is None
        assert resumed["insights"]["candidates"][0]["distance_m"] == 600
        assert resumed["status"] == "completed"
        assert resumed["parent_run_id"] == waiting["run_id"]
        assert resumed["request_version"] == 2
        assert resumed["request"]["origin"]["latitude"] == 31.23


def test_stale_message_returns_latest_version_and_budget_change_adds_shop(app):
    with TestClient(app) as client:
        view = client.post("/api/sessions", json=FIXTURE["create"]).json()
        changed = client.post(f"/api/sessions/{view['session_id']}/messages",
                              json=FIXTURE["budget"])
        assert changed.status_code == 200
        body = changed.json()
        assert body["request_version"] == 2
        assert [x["business_id"] for x in body["recommendation"]["ranking"]] == ["s80", "s100"]
        assert body["recommendation"]["rejected"] == []
        assert body["recommendation"]["pending"][0]["business_id"] == "s0"
        assert body["request"]["changed_fields"] == ["max_avg_cost_cny"]
        assert body["invalidated_tasks"] == view["completed_tasks"]
        stale = client.post(f"/api/sessions/{view['session_id']}/messages", json=FIXTURE["budget"])
        assert stale.status_code == 409
        assert stale.json() == {**FIXTURE["stale"], "run_id": body["run_id"]}
        late = client.post("/api/agents/restaurant/runs", json={
            "context": {**FIXTURE["standalone"]["context"], "session_id": view["session_id"],
                        "run_id": view["run_id"]}, "request": view["request"]})
        assert late.status_code == 409 and late.json() == stale.json()
        assert client.get(f"/api/sessions/{view['session_id']}").json() == body
        assert client.get(f"/api/runs/{view['run_id']}/events").json()["events"] == view["events"]


def test_single_role_and_event_context(app):
    with TestClient(app) as client:
        view = client.post("/api/sessions", json=FIXTURE["create"]).json()
        result = client.post("/api/agents/verification/runs", json={
            "context": {
                "session_id": view["session_id"], "run_id": view["run_id"],
                "task_id": "standalone", "request_version": 1, "snapshot_id": SNAPSHOT
            },
            "request": view["request"],
            "insights": view["insights"],
            "recommendation": view["recommendation"],
        })
        assert result.status_code == 200
        assert result.json()["agent_name"] == "verification"
        events = client.get(f"/api/runs/{view['run_id']}/events").json()["events"]
        assert len(events) == 5
        assert events[-1]["sender"] == "verification"
        page = client.get(f"/api/runs/{view['run_id']}/events?after_seq=4")
        assert page.json()["events"] == events[4:]
        assert page.json()["next_seq"] == 5
        assert page.headers["X-Snapshot-Id"] == SNAPSHOT
        ctx = {**FIXTURE["standalone"]["context"], "session_id": view["session_id"],
               "run_id": view["run_id"], "task_id": "reference"}
        reused = client.post("/api/agents/recommendation/runs?from_session=true", json={"context": ctx})
        assert reused.json()["data"] == view["recommendation"]
        assert client.get(f"/api/sessions/{view['session_id']}").json()["recommendation"] == view["recommendation"]


def test_cross_store_stops_before_delivery(app):
    with TestClient(app) as client:
        view = client.post("/api/sessions", json={"message": "cross_store"}).json()
        assert view["status"] == "failed"
        assert view["verification"]["verdict"] == "FAIL"
        assert view["verification"]["issues"][0]["repair_role"] == "restaurant"
        assert view["recommendation"] is None
        assert view["events"][-1]["action"] == "restaurant"
        assert view["events"][-1]["disposition"] == "rejected"
        assert client.post("/api/sessions", json=FIXTURE["create"]).json()["verification"]["verdict"] == "PASS"


def test_standalone_chain_and_verification_of_changed_input(app):
    with TestClient(app) as client:
        payload = dict(FIXTURE["standalone"])
        for role, key in (("requirement", "request"), ("restaurant", "insights"),
                          ("recommendation", "recommendation"), ("verification", "verification")):
            payload["context"] = {**payload["context"], "task_id": role}
            result = client.post(f"/api/agents/{role}/runs", json=payload)
            assert result.status_code == 200
            assert result.json()["success"] and result.json()["snapshot_id"] == SNAPSHOT
            if key != "verification":
                payload[key] = result.json()["data"]
        assert result.json()["data"]["verdict"] == "PASS"
        payload["recommendation"]["ranking"][0]["group_score"] = 98
        assert client.post("/api/agents/verification/runs", json=payload).json()["data"]["verdict"] == "UNKNOWN"
        payload["insights"]["evidence"][-1]["review_id"] = 4
        check = client.post("/api/agents/verification/runs", json=payload).json()
        assert check["success"] and check["data"]["verdict"] == "FAIL"
        assert check["next_actions"] == ["restaurant"]
        payload["context"]["session_id"] = "foreign"
        assert client.post("/api/agents/verification/runs", json=payload).status_code == 422


@pytest.mark.parametrize("role, fields", [
    ("requirement", ["message"]), ("restaurant", ["request"]),
    ("recommendation", ["request", "insights"]),
    ("verification", ["request", "insights", "recommendation"]),
])
def test_required_input_for_each_role(app, role, fields):
    with TestClient(app) as client:
        result = client.post(f"/api/agents/{role}/runs", json=FIXTURE["missing"])
        assert result.status_code == 422
        assert result.json()["detail"]["missing_fields"] == fields


def test_invalid_requests_and_frontend_preflight(app):
    with TestClient(app) as client:
        assert client.get("/api/sessions/unknown").status_code == 404
        assert client.get("/api/runs/unknown/events").status_code == 404
        assert client.get("/api/runs/unknown/events?after_seq=-1").status_code == 422
        assert client.post("/api/sessions", json={"message": "unrecognized"}).status_code == 422
        assert client.post("/api/sessions", json={"message": "normal", "snapshot_id": "dianping-cn-v1"}).status_code == 422
        assert client.post("/api/agents/other/runs", json=FIXTURE["standalone"]).status_code == 422
        origin = "http://localhost:5173"
        preflight = client.options("/api/sessions", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type"})
        assert preflight.headers["access-control-allow-origin"] == origin
        spec = client.get("/openapi.json").json()
        assert len(spec["paths"]) == 9
        assert "get" in spec["paths"]["/api/runs/{run_id}/locations"]
        assert "/api/runs/{run_id}/evidence/{business_id}" in spec["paths"]
        exported = Path(__file__).resolve().parents[2] / "docs/openapi.json"
        assert spec == json.loads(exported.read_text(encoding="utf8"))


def test_workbench_credentials(app, monkeypatch):
    import asyncio
    import sys
    import httpx
    from backend.app.harness import dsh

    monkeypatch.setenv("ENABLE_DSH", "0")
    monkeypatch.setattr(dsh, "CLI", Path(__file__))
    monkeypatch.setenv("DSH_NODE", sys.executable)
    monkeypatch.setattr(dsh, "workbench_key", None)
    monkeypatch.setattr(dsh, "local_key", lambda: "fixture-local")
    origin = "http://127.0.0.1:5177"
    headers = {"origin": origin, "sec-fetch-site": "same-origin", "x-hexi-settings": "1"}
    url = "/api/settings/deepseek?action="

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50123))
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            with monkeypatch.context() as patch:
                patch.setenv("DSH_NODE", "missing-hexi-node-runtime")
                assert (await client.post(url+"local", headers=headers)).status_code == 503
                patch.setenv("ENABLE_DSH", "1")
                assert (await client.get("/api/health")).headers["x-hexi-model"] == "off"
            bad = dict(headers, origin="http://example.org")
            assert (await client.post(url+"local", headers=bad)).status_code == 403
            invalid = await client.post(url+"temporary", headers=headers, content="bad-key")
            assert invalid.status_code == 400 and "bad-key" not in invalid.text
            result = await client.post(url+"temporary", headers=headers, content="fixture-temporary")
            assert result.json() == {"enabled": True}
            assert dsh.api_key() == "fixture-temporary"
            from backend.app import live
            from threading import Event
            started, release = Event(), Event()
            version = live.settings_generation()

            def job():
                started.set()
                assert release.wait(10)
                return dsh.api_key()

            worker = asyncio.create_task(asyncio.to_thread(live.model_worker, version, job))
            assert await asyncio.to_thread(started.wait, 5)
            try:
                for action in ("disable", "local", "temporary"):
                    busy = await client.post(url+action, headers=headers, content="fixture-replacement")
                    assert busy.status_code == 409 and busy.json()["detail"] == "model_busy"
            finally:
                release.set()
            assert await worker == "fixture-temporary"
            assert (await client.get("/api/health")).headers["x-hexi-model"] != "off"
            assert (await client.post(url+"local", headers=headers)).json() == {"enabled": True}
            assert dsh.workbench_key is None and dsh.api_key() == "fixture-local"
            with pytest.raises(live.ModelError):
                live.model_worker(version, lambda: pytest.fail("stale job ran"))
            await client.post(url+"temporary", headers=headers, content="fixture-temporary")
            assert (await client.post(url+"disable", headers=headers)).json() == {"enabled": False}
            assert dsh.workbench_key is None
            assert (await client.get("/api/health")).headers["x-hexi-model"] == "off"

    asyncio.run(exercise())


def test_duplicate_online_turn_does_not_start_a_second_model_call(monkeypatch):
    from types import SimpleNamespace
    from backend.app import live

    monkeypatch.setenv("ENABLE_DSH", "1")
    parent = SimpleNamespace(run_id="first", session_id="test")
    store = SimpleNamespace(path="test", current=lambda _: parent)
    args = (live.settings_generation(), store, None, parent, None)
    calls = []

    def submit(*unused, **kwargs):
        calls.append(1)
        assert len(calls) == 1
        with pytest.raises(live.StaleRun):
            live.run_model_session(*args)
        return "done"

    monkeypatch.setattr(live, "run_session", submit)
    assert live.run_model_session(*args) == "done"
    store.current = lambda _: SimpleNamespace(run_id="next")
    with pytest.raises(live.StaleRun):
        live.run_model_session(*args)
    assert len(calls) == 1
