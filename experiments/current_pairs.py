"""Offline v3 acceptance matrix. Preserve the frozen day8 plan and replay separately."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from backend.app.orchestration.criteria import VERSION
from backend.app.orchestration.local import run_session
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import LocalSession, UserMessage
from experiments import runner

BASE = "上海两人，甲喜欢本帮菜，乙喜欢安静，"
# Each tuple fixes the user turns and expected best shop (None means wait, '-' means pending only).
CASES = {
    "normal": [(BASE + "人均最多80元", "s80")],
    "cap": [(BASE + "人均最多80元", "s80"), ("人均上限调整到120元", "s100")],
    "weight": [(BASE + "人均最多120元", "s100"), ("乙把安静权重改为4", "s100")],
    "clarify": [(BASE + "总预算240元", None), ("按人数均摊", "s100")],
    "allergy": [("上海两人，甲花生过敏，乙喜欢安静，人均上限120元", "-")],
    "cross_store": [(BASE + "人均最多120元", "s100")],
    "score": [(BASE + "人均最多120元", "s100")],
    "explanation": [(BASE + "人均最多120元", "s100")],
}
FAULTS = {"cross_store": ("review.business_id", "restaurant"),
          "score": ("group_score", "recommendation"), "explanation": ("reason", "recommendation")}


def intervention(case, plan):
    def change(inputs):
        if case == "cross_store":
            mutation = next(c["replace"] for c in plan["cases"] if c["id"] == case)
            if not runner.inject(inputs, mutation):
                raise ValueError("missing test review")
        elif case == "score":
            inputs.recommendation.ranking[0].group_score = 1
        elif case == "explanation":
            inputs.recommendation.ranking[0].reason = "无依据的推荐理由"
    return change if case in FAULTS else None


def inspect(view, path, case, expected):
    checks = {"v3": view.scoring_config_version == VERSION,
              "repair_count": len(view.repair_history) == int(case in FAULTS)}
    rec = view.recommendation
    roles = [a.role for a in view.usage.attempts]
    if expected is None:
        checks["clarified"] = (view.status == "waiting" and roles == ["requirement"] and not rec
                               and any("均摊" in q for q in view.request.pending_questions))
        return checks
    checks["verified"] = bool(view.status == "completed" and rec and view.verification
                              and view.verification.verdict == "PASS")
    if not checks["verified"]:
        return checks
    checks["budget"] = view.request.max_avg_cost_cny == (80 if expected == "s80" else 120)
    checks["cold"] = runner.cold_match(view, path)
    checks["inputs"] = view.request.city == "上海" and [m.member_id for m in view.request.members] == ["甲", "乙"]
    if case in FAULTS:
        checks["withdrawn"] = bool(view.invalidated_tasks) and any(
            e.disposition == "rejected" and e.sender == "verification" for e in view.events)
    checks["usage"] = all(getattr(view.usage, k) == 0 for k in
                          ("input_tokens", "output_tokens", "model_calls", "tool_calls"))
    if expected == "-":
        checks["uncertainty"] = (not rec.ranking and {d.business_id for d in rec.pending} == {"s80", "s100"}
                                 and all(d.allergy for d in rec.pending))
    else:
        checks["top"] = bool(rec.ranking and rec.ranking[0].business_id == expected)
        owners = {e.evidence_id: e.business_id for e in view.insights.evidence}
        checks["citations"] = bool(rec.ranking) and all(
            d.evidence_refs and all(owners.get(ref) == d.business_id for ref in d.evidence_refs)
            and all(m in d.reason for m in ("甲", "乙")) for d in rec.ranking)
    if case in FAULTS:
        field, role = FAULTS[case]
        checks["detection"] = any(i.field == field and i.repair_role == role
                                  for report in view.repair_history for i in report.issues)
        expected_role = role if view.strategy == "dynamic" else "requirement"
        checks["repair_route"] = len(roles) > 4 and roles[4] == expected_role
    if case == "weight" and view.request_version == 2:
        checks["weight"] = view.request.members[1].preferences == {"安静": 4}
        checks["schedule"] = ("restaurant" in roles) == (view.strategy == "fixed")
    return checks


def run():
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    rows, usage = [], []
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "snapshot.db"
        runner.snapshot(path, plan)
        for name, turns in CASES.items():
            pair = []
            for strategy in plan["strategies"]:
                store = SessionStore(Path(tmp) / f"{name}-{strategy}.db")
                view = None
                results = []
                for text, expected in turns:
                    body = (UserMessage(message=text, request_version=view.request_version) if view else
                            LocalSession(mode="local", strategy=strategy, message=text))
                    start = perf_counter_ns()
                    view = run_session(store, body, view, path=path, snapshot_id=plan["snapshot_id"],
                                       before_first_verification=intervention(name, plan))
                    usage.append(dict(case=name, strategy=strategy,
                                      **runner.measure(view.usage, view.request_version, start)))
                    data = [v.model_dump(mode="json") if v else None for v in
                            (view.request, view.insights, view.recommendation, view.verification)]
                    results.append(dict(checks=inspect(view, path, name, expected), status=view.status,
                                        digest=runner.digest(data), roles=[a.role for a in view.usage.attempts],
                                        reused=len(view.reuse.reused_ids) if view.reuse else 0,
                                        repairs=[[i.field for i in r.issues] for r in view.repair_history],
                                        top=view.recommendation.ranking[0].business_id
                                        if view.recommendation and view.recommendation.ranking else None,
                                        events=[e.model_dump(include={"seq", "sender", "recipient", "trigger", "action",
                                                                      "disposition", "evidence_refs"}) for e in view.events]))
                pair.append(dict(case=name, strategy=strategy, turns=results))
            same = [t["digest"] for t in pair[0]["turns"]] == [t["digest"] for t in pair[1]["turns"]]
            for row in pair:
                row.update(same=same, passed=same and all(all(t["checks"].values()) for t in row["turns"]))
            rows.extend(pair)
    report = dict(snapshot_plan=runner.digest(plan), cases=runner.digest(CASES), scoring=VERSION, rows=rows)
    return dict(report=report, sha256=runner.digest(report), usage=usage)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    result = run()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("xb") as output:
        output.write((json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n").encode())
    for row in result["report"]["rows"]:
        print(row["case"], row["strategy"], row["passed"], [len(t["roles"]) for t in row["turns"]],
              [k for t in row["turns"] for k, ok in t["checks"].items() if not ok])
    raise SystemExit(int(not all(row["passed"] for row in result["report"]["rows"])))
