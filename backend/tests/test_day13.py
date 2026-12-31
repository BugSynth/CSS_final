"""Verify individual role selection and independently replay the submitted trace."""
import json
from pathlib import Path

import pytest

from experiments import day9, defense, runner

ROOT = Path(__file__).resolve().parents[2] / "experiments/results/day13"


@pytest.mark.parametrize("role", day9.ROLES)
@pytest.mark.parametrize("changed", [False, True])
def test_independent_role(role, changed, monkeypatch):
    calls = []
    dispatch = day9.dispatch

    def record(name, *args):
        calls.append(name)
        return dispatch(name, *args)

    monkeypatch.setattr(day9, "dispatch", record)
    row = defense.run(role, changed)
    archived = json.loads((ROOT / "roles.json").read_bytes())
    assert calls == [role]
    assert row["passed"] and row == archived[day9.ROLES.index(role)*2 + int(changed)]


def test_group_uses_the_same_artifact_and_repairs_the_fault():
    result = defense.run()
    assert result["passed"] and result == json.loads((ROOT / "trace.json").read_bytes())
    assert runner.digest(result["independent"]) == result["calls"][1]["received"]["insights"]
    assert [(e["seq"], e["action"]) for e in result["events"] if e["disposition"] == "rejected"] == [(7, "restaurant")]
    assert result["events"][-1]["action"] == "complete"
    assert result["intervention"]["foreign_review"] == 4
    assert not any(ref.endswith(":content:4") for row in result["final"]["ranking"]
                   if row["business_id"] == "s80" for ref in row["evidence_refs"])
