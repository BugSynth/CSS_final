"""Day 8 regression tests. No provider credentials or network required."""
import json
from time import perf_counter_ns

import pytest
from fastapi.testclient import TestClient

from backend.app.harness import dsh
from backend.app.main import create_app
from backend.app.orchestration import local
from backend.app.orchestration.store import SessionStore
from backend.app.orchestration.usage import record
from backend.app.schemas.api import LocalSession, RunUsage, UserMessage
from backend.app.schemas.contracts import TaskContext
from experiments import runner

PLAN = json.loads(runner.PLAN.read_text(encoding="utf8"))


def test_paired_replay():
    report, costs = runner.replay()
    assert report == runner.replay()[0]
    assert costs["report_sha256"] == runner.digest(report)
    assert [r["tasks"] for r in report["runs"]] == [4, 4, 8, 8, 7, 8]
    for row, cost in zip(report["runs"], costs["runs"], strict=True):
        assert row["passed"] and not row["failures"]
        assert row["tasks"] == sum(len(c["attempts"]) for c in cost["turns"])
        assert cost["wall_ms"] >= cost["elapsed_ms"] >= 0
        assert cost["model_calls"] == cost["tool_calls"] == cost["input_tokens"] == cost["output_tokens"] == 0
        assert not row["turns"][0]["reused"]
        for turn in row["turns"]:
            assert all(turn["checks"].values())
            assert [e["seq"] for e in turn["events"]] == list(range(1, len(turn["events"])+1))
        if row["case"] == "budget":
            assert [t["selected"] for t in row["turns"]] == [["s80"], ["s80", "s100"]]
            assert row["turns"][1]["reused"] == ["s80"]
        if row["case"] == "cross_store":
            assert row["detected"] and row["propagated"] is False
            rejected = [e for e in row["turns"][0]["events"] if e["disposition"] == "rejected"]
            assert len(rejected) == 1 and rejected[0]["sender"] == "verification"
            assert rejected[0]["action"] == ("restaurant" if row["strategy"] == "dynamic" else "requirement")
    raw = runner.encode([report, costs]).decode()
    for secret in ("session_id", "run_id", "task_id", "event_id", "elapsed_ms", "wall_ms"):
        assert secret not in runner.encode(report).decode()
    assert PLAN["cases"][0]["initial"] not in raw and PLAN["reviews"][0][-1] not in raw


def test_missing_injection_cannot_pass(monkeypatch):
    monkeypatch.setattr(runner, "inject", lambda *_: False)
    rows = runner.replay()[0]["runs"]
    assert all("intervention_or_detection" in r["failures"] for r in rows[-2:])


def test_plan_guards():
    for key, value in (("tools", {}), ("dsh", {}), ("seed", 42), ("cases", []), ("strategies", ["fixed"])):
        with pytest.raises(ValueError):
            runner.validate(dict(PLAN, **{key: value}))


def test_no_implicit_paid_calls_and_timeout_reporting(monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutError("secret")

    monkeypatch.setattr(dsh, "run_agent", timeout)
    monkeypatch.delenv("ENABLE_DSH", raising=False)
    with pytest.raises(ValueError):
        runner.replay("dsh", allow_paid=True)
    monkeypatch.setenv("ENABLE_DSH", "1")
    with pytest.raises(ValueError):
        runner.replay("dsh")
    report, costs = runner.replay("dsh", allow_paid=True)
    assert len(report["runs"]) == 6
    for row in report["runs"]:
        assert not row["passed"] and row["tasks"] == 1
        assert "v1.requirement.timeout" in row["failures"]
    assert all(c["input_tokens"] is c["model_calls"] is c["tool_calls"] is None for c in costs["runs"])
    assert b"secret" not in runner.encode([report, costs])


def test_dedup_unknown_and_projected_totals():
    def frame(key, usage):
        return {"type": "assistant/message", "data": {"message": {"id": key}, "usage": usage}}

    ctx = TaskContext(session_id="s", run_id="r", task_id="r:1", request_version=1, snapshot_id="synthetic-cn-v1")
    usage = RunUsage()
    first = frame("one", {"inputTokens": 7, "outputTokens": 4})
    record(usage, ctx, "restaurant", "dsh", [first, first, {"type": "tool/call"},
           frame("two", {"inputTokens": 3, "outputTokens": -1})], perf_counter_ns())
    assert (usage.model_calls, usage.tool_calls, usage.input_tokens, usage.output_tokens) == (2, 1, 10, None)
    record(usage, ctx, "restaurant", "dsh", [frame("one", None)], perf_counter_ns())
    assert usage.model_calls == 3 and usage.input_tokens is usage.output_tokens is None


def test_retry_persisted_and_intervention_private(tmp_path):
    path = tmp_path / "missing.db"
    store = SessionStore(tmp_path / "sessions.db")
    message = PLAN["cases"][0]["initial"]
    view = local.run_session(store, LocalSession(mode="local", message=message), path=path)
    assert view.status == "failed"
    assert [a.attempt for a in view.usage.attempts] == [1, 1, 2]
    assert view.usage.attempts[1].task_id == view.usage.attempts[2].task_id
    assert store.run(view.run_id).usage == view.usage
    with TestClient(create_app(session_path=store.path, snapshot_path=path)) as client:
        body = dict(mode="local", message=message, before_first_verification=True)
        assert client.post("/api/sessions", json=body).status_code == 422
        waiting = client.post("/api/sessions", json={"mode": "local", "message": "上海"}).json()
        assert waiting["status"] == "waiting" and len(waiting["usage"]["attempts"]) == 1
        assert client.get("/api/sessions/" + view.session_id).json()["usage"] == view.usage.model_dump()


@pytest.mark.parametrize("strategy", ["dynamic", "fixed"])
def test_a_reviewed_outcomes(tmp_path, strategy):
    """Independent expectations for Day 8's three shops, including pre-sample exclusions."""
    path = tmp_path / "snapshot.db"
    runner.snapshot(path, PLAN)
    store = SessionStore(tmp_path / "runs.db")
    cases = {case["id"]: case for case in PLAN["cases"]}
    assert cases["normal"]["initial"] == cases["budget"]["initial"]
    assert cases["cross_store"]["replace"] == {
        "shop": "s80", "original_review": 2, "foreign_review": 4, "foreign_owner": "s100"}
    previous = None
    for cap, expected, excluded in [(80, ["s80"], {"s100", "s130"}), (120, ["s100", "s80"], {"s130"})]:
        body = (LocalSession(mode="local", strategy=strategy, message=cases["normal"]["initial"])
                if previous is None else UserMessage(request_version=previous.request_version,
                                                     message=cases["budget"]["reply"]))
        view = local.run_session(store, body, previous, path=path, snapshot_id=PLAN["snapshot_id"])
        assert view.request.max_avg_cost_cny == cap and view.request.target_avg_cost_cny is None
        assert view.verification.verdict == "PASS"
        rec = view.recommendation
        assert [d.business_id for d in rec.ranking] == expected
        assert not rec.pending
        assert {d.business_id for d in rec.rejected} == excluded
        assert all(d.constraints["max_avg_cost_cny"] == "FAIL" for d in rec.rejected)
        for row in rec.ranking:
            assert row.group_score == 100
            assert {s.member_id: s.lower for s in row.scores} == {"甲": 100, "乙": 100}
            cited = {e.review_id for e in view.insights.evidence
                     if e.evidence_id in row.evidence_refs and e.review_id is not None}
            assert cited == ({"s80": {2, 3}, "s100": {4, 5}}[row.business_id])
        previous = view
