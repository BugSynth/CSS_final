"""Validate the Day 30/31 evidence without starting DSH or contacting a provider."""
import json
from pathlib import Path

from experiments.current_pairs import CASES

ROOT = Path(__file__).parent / "results"


def require(ok, context):
    if not ok:
        raise ValueError(context)


def verify():
    roles = json.loads((ROOT/"day30/roles.json").read_bytes())
    pairs = json.loads((ROOT/"day31/pairs.json").read_bytes())
    for report in (roles, pairs):
        require(report["provider"] == "scripted-loopback" and report["paid_calls"] == 0, "provider")
    require([r["role"] for r in roles["probes"]] ==
            ["requirement", "restaurant", "recommendation", "verification"], "independent roles")
    require(all(p["passed"] and all(p["checks"].values()) for p in roles["probes"])
            and roles["group"]["verdict"] == "PASS", "independent outputs")
    rows = pairs["rows"]
    require(len(rows) == 12 and all(r["passed"] and all(r["checks"].values()) for r in rows), "coverage")
    totals = {}
    for row in rows:
        scenario = row["case"]
        strategy = row["strategy"]
        costs = row["usage"]
        calls = sum(dict(requirement=1, restaurant=3, recommendation=2, verification=2)[role]
                    for role in row["roles"])
        require(costs["model_calls"] == calls and costs["tool_calls"] == calls-len(row["roles"])
                and costs["input_tokens"] == 7*calls and costs["output_tokens"] == 4*calls, "scripted usage")
        require(row["citations"][0] == row["citations"][1], "unlinked ranked decision")
        if scenario == "gap":
            continue
        if scenario == "cross_store":
            rejected, = [e for e in row["decisions"] if e["disposition"] == "rejected"]
            issue = rejected["judgment"]
            require(rejected["sender"] == "verification" and issue["action"] == "challenge"
                    and "review.business_id" in issue["basis"] and issue["refs"]
                    and issue["repair_role"] == "restaurant"
                    and rejected["action"] == ("restaurant" if strategy == "dynamic" else "requirement")
                    and row["decisions"][-1]["action"] == "complete", "repair")
        require(row["citations"][1] > 0 and row["status"] == "completed", "missing ranking")
    for case in ("normal", "weight", "cross_store"):
        for strategy in ("dynamic", "fixed"):
            turns = [r for r in rows if (r["case"], r["strategy"]) == (case, strategy)]
            require([(r["message"], r["top"]) for r in turns] == CASES[case], case)
            require(all(r["profile"] == "skills" and r["pick"] == 0 for r in turns), "unequal profiles")
            if case == "weight":
                require(("restaurant" in turns[-1]["roles"]) == (strategy == "fixed"), "reuse")
            totals[case+"-"+strategy] = {
                k: sum(r["usage"][k] for r in turns) for k in turns[0]["usage"]}
    gaps = [r for r in rows if r["case"] == "gap"]
    require({(r["strategy"], r["profile"], r["pick"]) for r in gaps} == {
        ("dynamic", "skills", 0), ("dynamic", "skills", 1),
        ("fixed", "skills", 1), ("dynamic", "legacy", 1)}, "ablation")
    for r in gaps:
        expand = r["profile"] == "skills" and r["pick"] == 1
        require(r["message"] == CASES["normal"][0][0] and r["roles"].count("restaurant") == 1+expand
                and r["top"] == ("s80" if expand else None)
                and r["status"] == ("completed" if expand else "waiting")
                and sum(d["judgment"]["action"] == "expand" for d in r["decisions"]) == int(expand), "gap")
    return totals


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
