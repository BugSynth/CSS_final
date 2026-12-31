"""Day 11 regression checks use archived counters and synthetic HTTP responses only."""
import json
from pathlib import Path

import httpx
import pytest

from experiments import verify_workspace as workspace

ROOT = Path(__file__).resolve().parents[2] / "experiments/results/day11"


def test_day11_archives():
    report = json.loads((ROOT / "workspace.json").read_bytes())
    cross = json.loads((ROOT / "cross_store.json").read_bytes())
    assert report["message"] == workspace.MESSAGE
    assert report["same_ranking"] and report["passed"]
    assert report["local"]["ranking_sha256"] == report["dsh"]["ranking_sha256"]
    for mode in ["local", "dsh"]:
        assert all(report[mode]["checks"].values())
        assert report[mode]["first"] == "564544" and report[mode]["ranked"] == 300
    assert cross["controls"]["scope"] == "cross_store_retest"
    a, b = cross["runs"]
    assert [a["strategy"], b["strategy"]] == ["dynamic", "fixed"]
    assert a["business_sha256"] == b["business_sha256"]
    for run in (a, b):
        assert run["passed"] and run["detected"] and run["propagated"] is False
        assert run["repairs"] == 1 and all(run["checks"].values())
    counts = [row["usage"] for row in (a, b, report["dsh"])]
    assert [sum(row[k] for row in counts) for k in (
        "model_calls", "tool_calls", "input_tokens", "output_tokens")] == [39, 20, 8058, 3333]


@pytest.mark.parametrize("fault", ["", "owner", "citation", "receipt", "draft"])
def test_live_probe_rejects_inconsistent_facts(fault):
    snapshot = "dianping-cn-v1"
    rows = [dict(business_id="a", evidence_refs=["comment", "rating"])]
    evidence = [dict(business_id="a", field="content", evidence_id="comment", snapshot_id=snapshot),
                dict(business_id="b" if fault == "owner" else "a", field="flavor",
                     evidence_id="rating", snapshot_id=snapshot)]
    usage = dict(attempts=[dict(role=r) for r in workspace.ROLES], model_calls=8,
                 tool_calls=4, input_tokens=100, output_tokens=40, elapsed_ms=10)
    view = dict(status="completed", mode="dsh", run_id="run", verification={"verdict": "PASS"},
                recommendation=dict(scoring_config_version=workspace.VERSION, ranking=rows),
                insights=dict(evidence=evidence), usage=usage)
    frames = []
    for role in workspace.ROLES:
        frames.append(dict(phase="start", role=role))
        for tool in workspace.TOOLS[role]:
            frames.extend([dict(phase="call", tool=tool), dict(phase="receipt", ok=fault != "receipt")])
        frames.append(dict(phase="finish"))
    if fault == "draft":
        frames[0]["view"] = {}
    frames.append(dict(phase="result", view=view))

    def handle(request):
        if request.method == "POST":
            return httpx.Response(201, text="\n".join(map(json.dumps, frames)),
                                  headers={"Content-Type": workspace.MEDIA_TYPE})
        return httpx.Response(200, json=dict(run_id="run", snapshot_id=snapshot,
                              business=dict(business_id="a"),
                              reviews=[dict(evidence_id="comment", cited=fault != "citation")]))

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        assert workspace.inspect_run(client, "dsh")["passed"] == (not fault)
