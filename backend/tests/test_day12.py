"""Validate the browser acceptance criteria without starting Chrome or a model."""
import json
from pathlib import Path

import pytest

from experiments.desktop_cities import CASES, summarize

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("city", CASES)
def test_samples_are_available_in_workspace(city):
    source = (ROOT / "frontend/src/Workspace.tsx").read_text(encoding="utf8")
    assert CASES[city][0] in source


@pytest.mark.parametrize("fault", ["none", "wrong_owner", "wrong_weight", "stale_version", "old_score"])
def test_shanghai_weight_change_requires_verified_context(fault):
    view = dict(snapshot_id="dianping-cn-v1", status="completed", mode="local", strategy="dynamic",
                request_version=2 if fault == "stale_version" else 3,
                request=dict(city="上海", max_avg_cost_cny=120, members=[
                    dict(member_id="甲", preferences={"安静": 1 if fault == "wrong_weight" else 4}),
                    dict(member_id="乙", preferences={"本帮菜": 1})]),
                insights=dict(evidence=[dict(evidence_id="comment", field="content",
                                             business_id="b" if fault == "wrong_owner" else "a",
                                             snapshot_id="dianping-cn-v1")]),
                recommendation=dict(scoring_config_version="old" if fault == "old_score" else "hybrid-explicit-first-v3",
                                    ranking=[dict(business_id="a", evidence_refs=["comment"])]),
                verification=dict(verdict="PASS"),
                usage=dict(attempts=[], model_calls=0, tool_calls=0, input_tokens=0, output_tokens=0, elapsed_ms=1))
    row, comments = summarize(view, "上海", 3, "local")
    assert all(row["checks"].values()) == (fault == "none")
    assert comments == (set() if fault == "wrong_owner" else {"comment"})


def test_day12_archive():
    report = json.loads((ROOT / "experiments/results/day12/desktop.json").read_bytes())
    for mode in ("baseline", "online"):
        rows = report[mode]
        assert [(r["city"], r["version"]) for r in rows] == [
            (city, i) for city in CASES for i in range(1, len(CASES[city]) + 1)]
        assert all(r["checks"] and all(r["checks"].values()) for r in rows)
        assert [r["reused"] for r in rows] == [0, 0, 0, 197, 280]
        assert rows[-2]["ranking_sha256"] != rows[-1]["ranking_sha256"]
    for a, b in zip(report["baseline"], report["online"], strict=True):
        assert a["mode"] == "local" and b["mode"] == "dsh"
        for key in ("ranking_sha256", "first", "roles", "ranked", "citations", "comments"):
            assert a[key] == b[key]
        assert b["frames"] == 2 * (len(b["roles"]) + b["usage"]["tool_calls"]) + 1
    for key, value in report["totals"].items():
        assert sum(r["usage"][key] for r in report["online"]) == value
