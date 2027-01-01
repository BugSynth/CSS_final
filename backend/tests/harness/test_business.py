"""Real DSH and real SQL, with a deterministic local provider of model frames."""
import json
import sqlite3
from contextlib import closing
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from backend.app.harness import dsh
from backend.app.main import create_app
from backend.app.orchestration.local import SNAPSHOT_ID
from backend.tests.harness.test_dsh import LocalModel

MESSAGE = "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。"


@pytest.fixture
def sample(restaurant_sample, tmp_path):
    path, _, _ = restaurant_sample
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE metadata SET snapshot_id=?,source_type='dianping_snapshot'", (SNAPSHOT_ID,))
    with TestClient(create_app(session_path=tmp_path / "session.db", snapshot_path=path)) as client:
        yield client, path


def test_offline_evidence_and_gate(sample, monkeypatch):
    client, path = sample
    page = client.get("/inspect")
    assert page.status_code == 200 and "证据回查" in page.text
    monkeypatch.delenv("ENABLE_DSH", raising=False)
    assert client.post("/api/sessions", json={"message": MESSAGE, "mode": "dsh"}).status_code == 503
    v = client.post("/api/sessions", json={"message": MESSAGE, "mode": "local"}).json()
    url = "/api/runs/" + v["run_id"] + "/evidence/"
    assert client.get(url+"s100").status_code == 404
    detail = client.get(url+"s80").json()
    assert [r["signals"] for r in detail["reviews"] if r["cited"]] == [{"安静": "positive"}] * 2
    assert (detail["longitude"], detail["latitude"]) == (121.47, 31.23)
    assert detail["task_ids"] == v["completed_tasks"]
    assert [e["review_id"] for e in detail["reviews"] if e["cited"]] == [2, 3]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE review SET business_id='s100' WHERE review_id=2")
    assert client.get(url+"s80").status_code == 409


@pytest.mark.skipif(not dsh.CLI.is_file(), reason="DSH runtime required")
@pytest.mark.parametrize("stream", [False, True])
def test_business_dsh(sample, monkeypatch, stream):
    monkeypatch.setenv("HEXI_REQUIREMENT_PROFILE", "skills")
    client, path = sample
    monkeypatch.setenv("ENABLE_DSH", "1")
    monkeypatch.setattr(dsh, "api_key", lambda: "fixture-local")
    patch = dsh.profile_patch
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as server:
        config = {"baseURL": f"http://127.0.0.1:{server.server_port}", "apiKeyEnv": "DEEPSEEK_API_KEY"}
        monkeypatch.setattr(dsh, "profile_patch", lambda plugin: patch(plugin) + [
            {"id": "llm-deepseek", "config": config}])
        server.requests = []
        details = dict(city="上海", members=[dict(member_id="甲", preferences={"本帮菜": 1}),
                                            dict(member_id="乙", preferences={"安静": 1})])
        server.steps = [(None, json.dumps(details)), ("search_restaurants", ""), ("analyze_reviews", ""),
                        (None, "ok"), ("score_restaurants", ""), (None, "ok"),
                        ("verify_recommendation", ""), (None, "ok")]
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            headers = {"Accept": "application/x-ndjson"} if stream else {}
            response = client.post("/api/sessions", json={"mode": "dsh", "message": MESSAGE}, headers=headers)
        finally:
            server.shutdown()
    assert response.status_code == 201, response.text[:100]
    if stream:
        lines = [json.loads(s) for s in response.iter_lines()]
        assert lines[-1]["phase"] == "result"
        progress = lines[:-1]
        assert [e["role"] for e in progress if e["phase"] == "start"] == [
            "requirement", "restaurant", "recommendation", "verification"]
        assert [e["tool"] for e in progress if e["phase"] == "call"] == [t for t, _ in server.steps if t]
        assert sum(e["phase"] == "receipt" and e["ok"] for e in progress) == 4
        assert progress[-1]["phase"] == "finish" and progress[-1]["verdict"] == "PASS"
        assert not any(k in json.dumps(progress) for k in ("recommendation\":", "prompt", "message", "content", "ranking"))
        view = lines[-1]["view"]
    else:
        view = response.json()
    assert view["status"] == "completed", view["events"][-1]
    assert len(view["completed_tasks"]) == 4 and view["verification"]["verdict"] == "PASS"
    assert view["recommendation"]["ranking"][0]["group_score"] == 100
    usage = view["usage"]
    assert [a["model_calls"] for a in usage["attempts"]] == [1, 3, 2, 2]
    assert usage["attempts"][0]["skills"] == ["intent-understanding", "member-management"]
    assert [a["skills"] for a in usage["attempts"][1:]] == [
        ["snapshot-search", "review-counterexamples"], ["grounded-decision", "group-tradeoff"], ["independent-audit"]]
    for attempt in usage["attempts"][1:]:
        for name in attempt["skills"]:
            assert "[" + name + "]" in json.dumps(server.requests)
    assert usage["model_calls"] == len(server.requests) == 8
    assert (usage["tool_calls"], usage["input_tokens"], usage["output_tokens"]) == (4, 56, 32)
    assert client.get("/api/sessions/" + view["session_id"]).json()["usage"] == usage
    assert "包间很安静" not in json.dumps(server.requests, ensure_ascii=False)
    assert "fixture-local" not in response.text
    calls = [e["action"] for e in view["events"] if e["trigger"] == "dsh/tool/call"]
    assert calls == [name for name, _ in server.steps if name]
    page = client.get("/api/runs/" + view["run_id"] + "/events").json()
    assert page["events"] == view["events"]
    assert [e["seq"] for e in page["events"]] == list(range(1, page["next_seq"] + 1))
    assert client.get("/api/runs/" + view["run_id"] + "/evidence/s80").json()["reviews"][0]["cited"]


def test_bridge_rejects_bad_permissions_and_duplicate_calls(sample):
    import httpx
    from backend.app.harness.business import BusinessTurn, bridge
    from backend.app.schemas.api import AgentInput

    client, path = sample
    v = client.post("/api/sessions", json={"message": MESSAGE, "mode": "local"}).json()
    ctx = {k: v[k] for k in ("session_id", "run_id", "request_version", "snapshot_id")}
    body = AgentInput(context=dict(ctx, task_id="probe"), request=v["request"])
    turn = BusinessTurn("restaurant", body, path, None)
    with bridge(turn) as env, httpx.Client(trust_env=False, base_url=env["DINING_URL"]) as http:
        assert http.post("/search_restaurants").status_code == 403
        http.headers["Authorization"] = "Bearer " + env["DINING_TOKEN"]
        assert http.post("/verify_recommendation").status_code == 409
        assert http.post("/analyze_reviews").status_code == 409
        assert http.post("/search_restaurants").json() == {"sample_size": 1, "pending": 1}
        assert http.post("/search_restaurants").status_code == 409
        result = http.post("/analyze_reviews").json()
        assert set(result) == {"shops", "matches", "evidence", "uncertain_aspects", "options"}
        assert result["options"]
        for item in result["options"]:
            assert item["business_id"] == "s80"
            assert all(":s80:" in ref for ref in item["refs"])
            assert set(item) == {"action", "basis", "business_id", "refs"}
    assert turn.called == ["search_restaurants", "analyze_reviews"]
