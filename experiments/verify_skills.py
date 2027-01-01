"""Audit the saved Day 21/24 model receipts and Day 25 v3 replay without network access."""
import json
from pathlib import Path

from backend.app.orchestration.criteria import VERSION, legacy_replay
from experiments import current_pairs, runner

ROOT = Path(__file__).parent / "results"
FIELDS = ("model_calls", "tool_calls", "input_tokens", "output_tokens")


def total(rows, field):
    values = [r[field] for r in rows]
    if any(value is None for value in values):
        return None
    if not values or any(type(v) is not int or v < 0 for v in values):
        raise ValueError("invalid measurement: " + field)
    return sum(values)


def require(condition, label):
    if not condition:
        raise ValueError(label)


def receipts(smoke, updates):
    local, online = smoke
    require((local["mode"], online["mode"]) == ("local", "dsh"), "missing group comparison")
    require(local["plan"] == online["plan"] == runner.digest(json.loads(runner.PLAN.read_bytes())), "plan drift")
    require(local["checks"] and all(local["checks"].values()), "local group failed")
    group = online["usage"]
    turn, = group["turns"]
    attempts = turn["attempts"]
    for field in (*FIELDS, "elapsed_ms"):
        require(total(attempts, field) == turn[field] == group[field], "mismatched " + field)
    require(group["wall_ms"] >= group["elapsed_ms"] >= 0, "duration")
    require([item["role"] for item in attempts] == ["requirement", "restaurant", "recommendation", "verification"],
            "unexpected role order")
    require([item["skills"] for item in attempts] == [
        ["intent-understanding", "member-management"], ["snapshot-search", "review-counterexamples"],
        ["grounded-decision", "group-tradeoff"], ["independent-audit"]], "skill mismatch")
    require([(r["mode"], r["case"]) for r in updates] == [
        (mode, case) for mode in ("local", "dsh") for case in ("exit_split", "withdraw_keep")], "update coverage")
    for row in updates:
        if row["interruption"]:
            require(row["business_pass"] is None, "interruption classified as business outcome")
        else:
            require(bool(row["checks"]) and row["business_pass"] == all(row["checks"].values()), "inconsistent checks")
        if row["mode"] == "local":
            require(row["business_pass"] and all(row[k] == 0 for k in FIELDS), "local baseline")
    same = online["business_sha256"] == local["business_sha256"]
    require(online["same_business"] == same, "digest mismatch")
    paid = updates[2:]
    interruptions = len(online["interruptions"]) + sum(bool(r["interruption"]) for r in paid)
    failures = sum(r["business_pass"] is False for r in paid)
    if online["checks"] is not None:
        failures += int(not all(online["checks"].values()) or not same or bool(online["failures"]))
    return dict(requests=1+len(paid), interruptions=interruptions, business_failures=failures,
                measured_ms=group["wall_ms"] + total(paid, "elapsed_ms"),
                **{field: total([group, *paid], field) for field in FIELDS})


def verify():
    def lines(name):
        return [json.loads(line) for line in (ROOT / name).read_text(encoding="utf8").splitlines()]
    summary = receipts(lines("day21/smoke.jsonl"), lines("day24/updates.jsonl"))
    archived = json.loads((ROOT / "day25/current.json").read_bytes())
    # Day 25 digests include the full pre-count review contracts. Check both
    # the frozen bytes and the same assertions against today's live parser.
    with legacy_replay(VERSION):
        replay = current_pairs.run()
    live = current_pairs.run()["report"]["rows"]
    require(len(live) == 16 and all(r["passed"] for r in live), "current evidence replay failed")
    require(replay["sha256"] == archived["sha256"] == runner.digest(archived["report"]), "v3 replay drift")
    rows = replay["report"]["rows"]
    require(len(rows) == 16 and all(r["passed"] for r in rows), "v3 case failure")
    baseline = json.loads((ROOT / "day22/desktop.json").read_bytes())
    desktop = json.loads((ROOT / "day28/desktop.json").read_bytes())
    require(len(desktop["before"]) == 3 and all(not row["checks"]["verified"] for row in desktop["before"]),
            "missing initial import failure")
    require(len(baseline) == len(desktop["after"]) == 5, "missing desktop turn")
    for old, new in zip(baseline, desktop["after"], strict=True):
        require(all(new["checks"].values()) and not new["failures"], "desktop run failed")
        require(all(old[k] == new[k] for k in ("city", "version", "ranking_sha256", "roles", "reused")),
                "desktop baseline drift")
    return dict(archived_usage=summary, v3_passed=len(rows), archived_desktop_passed=5, live_calls=0)


if __name__ == "__main__":
    report = verify()
    print(json.dumps(report, indent=2))
    usage = report["archived_usage"]
    raise SystemExit(int(bool(usage["interruptions"] or usage["business_failures"])))
