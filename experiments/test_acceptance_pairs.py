"""No live provider or DSH invocation in these tests."""
from copy import deepcopy

import pytest

from experiments.acceptance_pairs import run
from experiments.audit_acceptance import RESULTS, audit, read


def test_new_local_run_reproduces_business_and_resume(tmp_path):
    target = tmp_path / "replay.jsonl"
    run("local", target)
    fresh = read(target)
    assert all(r["pair_pass"] for r in audit(fresh,"local"))
    assert [r["result"] for r in fresh] == [r["result"] for r in read(RESULTS/"local.jsonl")]
    with pytest.raises(FileExistsError):
        run("local", target)


def test_no_implicit_paid_run(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_DSH","1")
    with pytest.raises(ValueError,match="opt-in"):
        run("official",tmp_path/"unused.jsonl")
    monkeypatch.delenv("ENABLE_DSH")
    with pytest.raises(ValueError,match="opt-in"):
        run("official",tmp_path/"unused.jsonl",allow_paid=True)


def test_missing_or_duplicated_strategy_rejected():
    rows = read(RESULTS/"local.jsonl")
    with pytest.raises(ValueError,match="six"):
        audit(rows[:-1],"local")
    rows[1] = rows[0]
    with pytest.raises(ValueError,match="identity"):
        audit(rows,"local")


def test_wrong_owner_wrong_score_and_false_reuse():
    rows = read(RESULTS/"local.jsonl")
    turn = rows[2]["result"]["turns"][1]
    turn["reviews"]["synthetic-cn-v1:s100:content:4"] = 2
    turn["ranking"][0]["quality_score"] = 49
    turn["reused"] = ["s100"]
    summary = audit(rows,"local")
    assert set(summary[2]["failures"].split("|")) == {"citations","score","reuse"}
    assert summary[3]["passed"] and not summary[3]["pair_pass"]


def test_ungrounded_judgment_and_missing_cost_detected():
    rows = read(RESULTS/"loopback.jsonl")
    assert all(r["pair_pass"] for r in audit(rows,"loopback"))
    edited = deepcopy(rows)
    turn = edited[4]["result"]["turns"][0]
    challenge, = [j for j in turn["judgments"] if j["action"]=="challenge"]
    challenge["refs"] = ["synthetic-cn-v1:s80:content:2"]
    assert "unconfirmed_handoff" in audit(edited,"loopback")[4]["failures"]
    rows[1]["usage"]["input_tokens"] = 0
    with pytest.raises(ValueError,match="cost totals"):
        audit(rows,"loopback")


def test_archived_official_result_distinguishes_repair_from_handoff():
    data = read(RESULTS/"official.jsonl")
    rows = audit(data, "official")
    assert all(r["business_pair"] and r["metered"] for r in rows)
    assert [r["pair_pass"] for r in rows] == [True,True,True,True,False,False]
    assert rows[4]["invalid"] == 1 and rows[4]["failures"] == "unconfirmed_handoff"
    assert rows[4]["detected"] and not rows[4]["propagated"]
    assert sum(r["model_calls"] for r in rows) == 79
