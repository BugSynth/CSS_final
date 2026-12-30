"""No provider calls. Check the audit against the exact integrated runner."""
import json

import pytest

from experiments import day9, runner, verify_release


@pytest.fixture
def inputs():
    return json.loads(runner.PLAN.read_bytes()), json.loads(day9.INPUTS.read_bytes())


def test_roles_are_standalone_and_inputs_unchanged(inputs):
    before = runner.digest(inputs)
    result = day9.independent(*inputs)
    assert result["roles"] == 4 and result["passed"] == 8
    assert len({row["input_sha256"] for row in result["tests"]}) == 8
    assert result["tests"][-1]["actual"]["verdict"] == "FAIL"
    assert runner.digest(inputs) == before
    assert b"original_text" not in runner.encode(result)


def test_joint_acceptance_uses_two_inputs_per_owner(inputs):
    roles = day9.independent(*inputs)
    report = verify_release.joint_acceptance(roles)
    assert report["roles_exercised"] == report["roles_passing"] == 4
    assert report["cases_passed"] == 8
    for role, row in report["by_role"].items():
        assert len(row["cases"]) == 2
        assert row["source"] == ("a-independent.json" if role in ("restaurant", "recommendation")
                                 else "day9/roles.json")
    roles["tests"][1]["input_sha256"] = roles["tests"][0]["input_sha256"]
    with pytest.raises(ValueError, match="changed B input"):
        verify_release.joint_acceptance(roles)


def test_joint_acceptance_detects_a_archive_drift(inputs, monkeypatch):
    read = verify_release.read

    def edited(path):
        data = read(path)
        if path.name == "a-independent.json":
            data["cases"][0]["actual"]["review_refs"] = []
        return data

    monkeypatch.setattr(verify_release, "read", edited)
    with pytest.raises(ValueError, match="A independent archive drift"):
        verify_release.joint_acceptance(day9.independent(*inputs))


def test_integrated_audit_and_deduplication(inputs):
    report, usage = runner.replay()
    result = day9.audit(*inputs, report, usage)
    assert all(row["passed"] for row in result["runs"])
    assert [row["judgments"] for row in result["runs"]] == [13, 13, 30, 30, 19, 20]
    assert result["totals"]["dynamic"]["complete"] == 62
    assert result["totals"]["fixed"]["complete"] == 63
    assert result["evidence"]["budget/fixed"]["v2/constraint/s130/max_avg_cost_cny"]["complete"]
    assert b"original_text" not in runner.encode(result)


def test_untraceable_review_and_missing_artifact(inputs):
    plan, fixtures = inputs
    report, usage = runner.replay()
    turn = report["runs"][0]["turns"][0]
    plan["reviews"][0][1] = "s100"
    records = day9.evidence(plan, fixtures["80"], turn)
    assert not records["match/s80/乙/安静"]["complete"]
    assert not records["reason/s80"]["complete"]
    with pytest.raises(ValueError, match="matching frozen"):
        day9.evidence(plan, fixtures["120"], turn)
    with pytest.raises(ValueError, match="mismatch"):
        day9.audit(plan, fixtures, report, usage)


def test_wrong_cost_missing_run_and_tool_permissions(inputs):
    report, usage = runner.replay()
    cost = usage["runs"][0]
    cost["tool_calls"] += 1
    with pytest.raises(ValueError, match="Unreconciled"):
        day9.audit(*inputs, report, usage)
    cost["tool_calls"] -= 1
    assert not day9.check_cost(report["runs"][0]["turns"][0], cost["turns"][0], "dsh", inputs[0]["tools"])
    usage["runs"].pop()
    with pytest.raises(ValueError, match="Missing"):
        day9.audit(*inputs, report, usage)


def test_retest_is_identified_and_pair_only(inputs):
    report, usage = runner.replay(cross_store_only=True)
    result = day9.audit(*inputs, report, usage)
    assert result["scope"] == "cross_store_retest"
    assert [(r["case"], r["strategy"]) for r in result["runs"]] == [
        ("cross_store", "dynamic"), ("cross_store", "fixed")]
    assert all(r["passed"] and r["detected"] and r["propagated"] is False for r in result["runs"])


def test_unavailable_usage_stays_unknown(inputs, monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(runner.dsh, "run_agent", timeout)
    monkeypatch.setenv("ENABLE_DSH", "1")
    report, costs = runner.replay("dsh", allow_paid=True, cross_store_only=True)
    result = day9.audit(*inputs, report, costs)
    assert all(not r["passed"] and not r["verified"] and not r["evidence_assessed"] for r in result["runs"])
    assert result["totals"]["fixed"]["input_tokens"] is None
    assert result["totals"]["fixed"]["unassessed_runs"] == 1
