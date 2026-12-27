"""Day 7 acceptance tests use only synthetic SQLite and test-local fault injection."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration import local, sampling
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import AgentInput, LocalSession

MSG = "上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。"
WIDE = MSG.replace("80元", "120元")
WEIGHT = "甲把安静权重改为4"


@pytest.fixture
def paths(restaurant_sample, tmp_path):
    path, _, _ = restaurant_sample
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE metadata SET snapshot_id=?,source_type='dianping_snapshot'", (local.SNAPSHOT_ID,))
    return dict(snapshot_path=path, session_path=tmp_path / "session.sqlite3")


def roles(view):
    return [e["sender"] for e in view["events"] if e["result_ref"] and e["sender"] != "scheduler"]


def post(client, msg=MSG, strategy="dynamic"):
    response = client.post("/api/sessions", json=dict(mode="local", strategy=strategy, message=msg))
    assert response.status_code == 201
    return response.json()


def reply(client, old, message):
    response = client.post("/api/sessions/" + old["session_id"] + "/messages",
                           json=dict(message=message, request_version=old["request_version"]))
    assert response.status_code == 200
    return response.json()


def compare_cold(view, path):
    # Keep the exact parsed request, bypass every reuse path.
    from backend.app.schemas.contracts import GroupRequest, TaskContext
    req = GroupRequest.model_validate(view["request"]).model_copy(update={"pending_questions": []})
    ctx = TaskContext(session_id="fresh", task_id="1", request_version=1,
                      run_id="fresh", snapshot_id=local.SNAPSHOT_ID)
    data = local.dispatch("restaurant", AgentInput(context=ctx, request=req), path).data
    rec = local.dispatch("recommendation", AgentInput(context=ctx, request=req, insights=data), path).data
    report = local.dispatch("verification", AgentInput(context=ctx, request=req, insights=data,
                                                        recommendation=rec), path).data
    assert data.model_dump() == view["insights"]
    assert rec.model_dump() == view["recommendation"]
    assert report.verdict == "PASS" and report.model_dump() == view["verification"]


CYCLE = ["requirement", "restaurant", "recommendation", "verification"]


@pytest.mark.parametrize("strategy", ["dynamic", "fixed"])
def test_budget_then_weights_and_restart(paths, strategy, monkeypatch):
    with TestClient(create_app(**paths)) as client:
        first = post(client, strategy=strategy)
        assert first["status"] == "completed" and roles(first) == CYCLE
        assert first["reuse"] is None
        changed = []
        original = sampling.analyze_reviews

        def spy(req, batch, **kwargs):
            changed.extend(c.business_id for c in batch.candidates)
            return original(req, batch, **kwargs)

        monkeypatch.setattr(sampling, "analyze_reviews", spy)
        wide = reply(client, first, "人均上限调整到120元")
        assert wide["strategy"] == strategy and roles(wide) == CYCLE
        assert wide["request"]["max_avg_cost_cny"] == 120
        assert wide["reuse"]["scope"] == "resample"
        assert wide["reuse"]["reused_ids"] == ["s80"]
        assert wide["reuse"]["analyzed_ids"] == changed == ["s100"]
        assert first["completed_tasks"] == wide["invalidated_tasks"]
        assert wide["reuse"]["source_run_id"] == first["run_id"]
        changed.clear()
    with TestClient(create_app(**paths)) as client:
        weights = reply(client, wide, WEIGHT)
        assert weights["strategy"] == strategy and not changed
        assert weights["request"]["members"][0]["preferences"]["安静"] == 4
        assert weights["insights"] == wide["insights"]
        assert weights["recommendation"] != wide["recommendation"]
        if strategy == "dynamic":
            assert roles(weights) == ["requirement", "recommendation", "verification"]
            assert weights["reuse"]["scope"] == "insights"
            kept = wide["completed_tasks"][1]
            assert weights["reuse"]["retained_task_ids"] == [kept]
            assert kept not in weights["invalidated_tasks"]
            detail = client.get(f"/api/runs/{weights['run_id']}/evidence/s80").json()
            assert kept in detail["task_ids"]
        else:
            assert roles(weights) == CYCLE and weights["reuse"]["scope"] == "resample"
        assert sorted(weights["reuse"]["reused_ids"]) == ["s100", "s80"]
        narrow = reply(client, weights, "人均最多80元")
        if strategy == "dynamic":
            assert kept in narrow["invalidated_tasks"]
        assert narrow["reuse"]["reused_ids"] == ["s80"]
        assert [c["business_id"] for c in narrow["insights"]["candidates"]] == ["s80"]
        assert not changed
        assert reply(client, narrow, "甲改吃粤菜")["reuse"] is None
    monkeypatch.setattr(sampling, "analyze_reviews", original)
    for view in (wide, weights, narrow):
        compare_cold(view, paths["snapshot_path"])


def test_snapshot_update_invalidates_old_analysis(paths):
    with TestClient(create_app(**paths)) as client:
        first = post(client)
        with closing(sqlite3.connect(paths["snapshot_path"])) as db, db:
            db.execute("UPDATE review SET content='包间里很安静' WHERE review_id=2")
        new = reply(client, first, WEIGHT)
        assert new["snapshot_revision"] != first["snapshot_revision"]
        assert roles(new) == CYCLE and new["reuse"] is None
        assert new["insights"] != first["insights"]
        compare_cold(new, paths["snapshot_path"])


def inject(monkeypatch, fault, *, permanent=False):
    original = local.dispatch
    injected = []

    def dispatch(role, body, path):
        if role == "verification" and (not injected or permanent):
            injected.append(body.context.task_id)
            if fault == "cross_store":
                ref = next(e for e in body.insights.evidence if e.review_id == 2)
                ref.review_id = 4
                ref.evidence_id = f"{ref.snapshot_id}:s80:content:4"
            else:
                body.recommendation.ranking[0].group_score = 7
        return original(role, body, path)

    monkeypatch.setattr(local, "dispatch", dispatch)
    return injected


@pytest.mark.parametrize("strategy", ["dynamic", "fixed"])
@pytest.mark.parametrize("fault,target", [("cross_store", "restaurant"), ("score", "recommendation")])
def test_repair_is_bounded_and_audited(paths, strategy, fault, target, monkeypatch):
    injected = inject(monkeypatch, fault)
    analyzed_after_fault = []
    original = sampling.analyze_reviews

    def track(req, batch, **kwargs):
        if injected:
            analyzed_after_fault.extend(c.business_id for c in batch.candidates)
        return original(req, batch, **kwargs)

    monkeypatch.setattr(sampling, "analyze_reviews", track)
    with TestClient(create_app(**paths)) as client:
        view = post(client, WIDE, strategy)
        assert len(injected) == 1
        assert analyzed_after_fault == (["s80"] if fault == "cross_store" else [])
        assert view["status"] == "completed" and view["verification"]["verdict"] == "PASS"
        extra = CYCLE if strategy == "fixed" else CYCLE[CYCLE.index(target):]
        assert roles(view) == CYCLE + extra
        assert view["request_version"] == 1
        report, = view["repair_history"]
        assert report["verdict"] == "FAIL" and all(i["repair_role"] == target for i in report["issues"])
        if fault == "cross_store":
            assert any(i["field"] == "review.business_id" for i in report["issues"])
        rejected, = [e for e in view["events"] if e["disposition"] == "rejected"]
        assert rejected["sender"] == "verification" and rejected["action"] == extra[0]
        assert rejected["result_ref"] == "repair_history/0"
        events = client.get("/api/runs/" + view["run_id"] + "/events").json()["events"]
        assert events == view["events"]
        assert [e["seq"] for e in events] == list(range(1, len(events)+1))
        assert view["completed_tasks"][2] in view["invalidated_tasks"]
        assert client.get("/api/sessions/" + view["session_id"]).json() == view
    compare_cold(view, paths["snapshot_path"])


@pytest.mark.parametrize("strategy", ["dynamic", "fixed"])
def test_persistent_damage_never_published(paths, strategy, monkeypatch):
    injected = inject(monkeypatch, "cross_store", permanent=True)
    with TestClient(create_app(**paths)) as client:
        view = post(client, WIDE, strategy)
        assert view["status"] == "failed" and view["stop_reason"] == "repair_limit"
        assert len(injected) == len(view["repair_history"]) == 2
        assert view["verification"]["verdict"] == "FAIL"
        assert view["recommendation"] is None and view["insights"] is None
        assert client.get("/api/runs/" + view["run_id"] + "/evidence/s80").status_code == 404


def test_repair_respects_total_task_budget(paths, monkeypatch):
    inject(monkeypatch, "score")
    v = local.run_session(SessionStore(paths["session_path"]), LocalSession(mode="local", message=WIDE),
                          path=paths["snapshot_path"], max_tasks=5)
    assert v.stop_reason == "task_limit" and v.recommendation is None
    assert len(v.completed_tasks) == 5 and len(v.repair_history) == 1


def test_fixed_input_is_validated_and_immutable(paths):
    with TestClient(create_app(**paths)) as client:
        response = client.post("/api/sessions", json=dict(mode="local", strategy="unknown", message=MSG))
        assert response.status_code == 422
        view = post(client, strategy="fixed")
        url = "/api/sessions/" + view["session_id"] + "/messages"
        assert client.post(url, json=dict(message=WEIGHT, strategy="dynamic", request_version=1)).status_code == 422
        updated = reply(client, view, WEIGHT)
        assert updated["strategy"] == "fixed"
        assert client.post(url, json=dict(message=WEIGHT, request_version=1)).status_code == 409


@pytest.mark.parametrize("strategy", ["dynamic", "fixed"])
def test_dislike_and_cuisine_exclusion(paths, strategy):
    with closing(sqlite3.connect(paths["snapshot_path"])) as db, db:
        db.execute("UPDATE business SET cuisine='重庆火锅' WHERE business_id='s100'")
    with TestClient(create_app(**paths)) as api:
        view = post(api, "上海两人聚餐，甲喜欢火锅，乙不喜欢火锅，人均最多120元。", strategy)
        assert view["verification"]["verdict"] == "PASS"
        assert view["request"]["preference_conflicts"]
        rows = {r["business_id"]: r for r in view["recommendation"]["ranking"]}
        assert {k: [s["lower"] for s in d["scores"]] for k, d in rows.items()} == {
            "s80": [0, 100], "s100": [100, 0]}
        assert all(d["group_score"] == 25 for d in rows.values())
        for extra in ("甲喜欢本帮菜", "甲花生过敏"):
            view = post(api, f"上海两人聚餐，{extra}，乙不吃火锅，人均最多120元。", strategy)
            assert view["verification"]["verdict"] == "PASS"
            rec = view["recommendation"]
            assert [d["business_id"] for d in rec["rejected"]] == ["s100"]
            assert "不吃火锅" in rec["rejected"][0]["reason"]
            assert any("人均消费" in d["reason"] for d in rec["pending"])
            if "过敏" in extra:
                assert not rec["ranking"] and all(d["allergy"] for d in rec["pending"])
            else:
                assert [d["business_id"] for d in rec["ranking"]] == ["s80"]
