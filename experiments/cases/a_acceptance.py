"""Offline A-side acceptance. No model requests, real user data or scheduler mocks."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.services.revision import plan_revision
from backend.app.agents import recommendation, restaurant
from backend.app.schemas.contracts import GroupRequest, RestaurantInsights, TaskContext

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "backend/tests/fixtures/day1.json"
CRITERIA = {
    "restaurant": "80 元上限只选 s80，s0 待核实，安静引用同店评论 2、3。",
    "recommendation": "独立读取固定洞察，s80 得 100 分，s0 待核实。",
    "normal": "仅 s80 上榜，得 100 分，s0 待核实。",
    "budget_change": "80 放宽到 120 后新增 s100，保留 s80 的引用，s0 与缺少安静证据的 s100 待核实。",
    "cross_store": "拒绝 s100 的评论 4 被 s80 使用，重查后仅使用 2、3，最终 s80 得 100 分。",
    "weights": "仅调整成员权重，复用原洞察。甲下界从 25 变为 75，群体分从 43.75 变为 81.25。",
    "wrong_aspect": "拒绝把口味证据当成安静，退回检索后恢复正确结论。",
}


def snapshot(path, data):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE metadata(snapshot_id, source_type);
            CREATE TABLE business(business_id, name, city, cuisine, avg_cost_cny, latitude, longitude);
            CREATE TABLE review(review_id, business_id, time_ms, content);
        """)
        db.execute("INSERT INTO metadata VALUES (?, 'synthetic')", (data["snapshot_id"],))
        db.executemany("""INSERT INTO business VALUES
            (:business_id,:name,:city,:cuisine,:avg_cost_cny,NULL,NULL)""", data["businesses"])
        db.executemany("INSERT INTO review VALUES (:review_id,:business_id,:time_ms,:content)",
                       data["reviews"])


def audit_matches(req, insights, data):
    """Count each positive-weight member preference once per selected shop."""
    reviews = {r["review_id"]: r for r in data["reviews"]}
    shops = {s["business_id"]: s for s in data["businesses"]}
    refs = {e.evidence_id: e for e in insights.evidence}
    matches = {(m.business_id, m.member_id, m.preference): m for m in insights.matches}
    records = []
    for shop in insights.candidates:
        for member in req.members:
            for pref, weight in member.preferences.items():
                if weight <= 0:
                    continue
                key = (shop.business_id, member.member_id, pref)
                match = matches.get(key)
                ids = match.evidence_refs if match else []
                verdict = match.verdict if match else "UNKNOWN"
                located = bool(ids)
                for rid in ids:
                    ref = refs.get(rid)
                    if not ref or ref.business_id != key[0] or ref.snapshot_id != data["snapshot_id"]:
                        located = False
                        continue
                    source = (reviews.get(ref.review_id, {}) if ref.review_id is not None
                              else shops.get(key[0], {}))
                    if source.get("business_id") != key[0] or not source.get(ref.field):
                        located = False
                status = {"PASS": "支持", "FAIL": "冲突", "UNKNOWN": "待核实"}[verdict]
                records.append(dict(key=key, refs=ids, status=status,
                                    resolved=located and verdict != "UNKNOWN"))
    return dict(total=len(records), resolved=sum(r["resolved"] for r in records), records=records)


def run_case(name, path, data, budget=None):
    cases = {case["id"]: case for case in data["cases"]}
    req = GroupRequest.model_validate(cases["normal"]["request"])
    if budget is not None:
        req = GroupRequest.model_validate(req.model_dump() | {"max_avg_cost_cny": budget})
    if name == "weights":
        req.members[0].preferences = {"本帮菜": 1, "海景": 3}
    if budget is not None:
        req.original_text = f"上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多{budget:g}元。"
    if name == "weights":
        req.original_text = "上海人均80元，甲本帮菜和海景权重1比3，乙喜欢安静。"
    ctx = TaskContext(session_id="offline", run_id=name, task_id="initial",
                      request_version=1, snapshot_id=data["snapshot_id"])
    log = []
    report = dict(case=name, criterion=CRITERIA[name] if budget is None else "自选输入，人工核对",
                  events=log, model_calls=0, input_tokens=0, output_tokens=0)
    owners = {row["review_id"]: row["business_id"] for row in data["reviews"]}

    def call(role, trigger, insights=None):
        task = ctx.model_copy(update={"task_id": f"{name}-{len(log)+1}"})
        event = dict(trigger=trigger, action=role, context=task.model_dump(), request=req.model_dump())
        if role == "restaurant":
            output = restaurant.run(task, req, path=path)
        else:
            event["insights"] = insights.model_dump()
            output = recommendation.run(task, req, insights)
        log.append(event | {"result": output.model_dump()})
        return output

    def review_set(insights):
        return {r.review_id for r in insights.evidence if r.review_id and r.business_id == "s80"}

    def valid(insights):
        return (review_set(insights) == {2, 3}
                and all(owners.get(r.review_id) == r.business_id for r in insights.evidence if r.review_id)
                and any(f.aspect == "安静" and f.business_id == "s80" and f.verdict == "PASS"
                        for f in insights.review_features))

    if name == "recommendation":
        insights = RestaurantInsights.model_validate(data["outputs"]["restaurant"])
    else:
        found = call("restaurant", "独立检索" if name == "restaurant" else "收到需求")
        if not found.success:
            return report | {"passed": False, "failure": found.errors}
        insights = found.data
        if name == "restaurant":
            ok = valid(insights) and insights.sampling_manifest.selected_ids == ["s80"]
            ok = ok and insights.pending_ids == ["s0"]
            if not ok and budget is None:
                report["failure"] = "候选、待核实项或评论归属不符合预期"
            return report | {"passed": ok if budget is None else None}

    checks = {}
    if name in ("budget_change", "weights"):
        old = insights
        before = call("recommendation", "修改前", insights)
        initial_score = 100 if name == "budget_change" else 43.75
        checks["before"] = before.success and [
            (d.business_id, d.group_score) for d in before.data.ranking] == [("s80", initial_score)]
        updated = req.model_copy(deep=True)
        if name == "budget_change":
            updated = GroupRequest.model_validate(req.model_dump() | cases[name]["reply"])
        else:
            updated.members[0].preferences = {"本帮菜": 3, "海景": 1}
        updated.original_text = ("上海两人聚餐，人均放宽至120元，其他条件不变。"
                                 if name == "budget_change" else "甲本帮菜和海景权重改为3比1。")
        plan = plan_revision(req, updated)
        report["parent_run_id"] = ctx.run_id
        ctx = ctx.model_copy(update={"run_id": name+"-v2", "request_version": 2})
        req = updated
        if plan["action"] == "restaurant":
            found = call("restaurant", plan["reason"])
            if not found.success:
                return report | {"passed": False, "failure": found.errors}
            insights = found.data
        old_ids = set(old.sampling_manifest.selected_ids)
        new_ids = set(insights.sampling_manifest.selected_ids)
        report["change"] = plan | {"added": sorted(new_ids-old_ids),
            "retained": sorted(old_ids & new_ids), "removed": sorted(old_ids-new_ids),
            "retained_reviews": sorted(review_set(old) & review_set(insights))}
        checks["change"] = (new_ids-old_ids == ({"s100"} if name == "budget_change" else set())
                            and old_ids == {"s80"} and review_set(old) == review_set(insights)
                            and (plan["action"] == "restaurant") == (name == "budget_change"))
    if name in ("cross_store", "wrong_aspect"):
        altered = insights.model_copy(deep=True)
        if name == "cross_store":
            ref = next(e for e in altered.evidence if e.review_id)
            ref.review_id = cases[name]["inject"]["review_id"]
            try:
                from backend.app.services.reviews import analyze_reviews
                analyze_reviews(req, altered, path=path)
            except ValueError as exc:
                log.append(dict(trigger="评分前按快照回查", action="reject", evidence=ref.model_dump(),
                                actual_owner=owners[ref.review_id], error=str(exc)))
                checks["blocked"] = "cross-store" in str(exc)
            else:
                checks["blocked"] = False
        else:
            altered.review_features[0].aspect = "口味"
            bad = call("recommendation", "注入同店方面错引", altered)
            checks["blocked"] = not bad.success and bad.next_actions == ["restaurant"] and bad.data is None
        if not checks["blocked"]:
            return report | {"passed": False, "failure": "未拦截错误，停止传播"}
        repaired = call("restaurant", "撤回错误产物，重新取证")
        if not repaired.success:
            return report | {"passed": False, "failure": repaired.errors}
        insights = repaired.data
        checks["repaired"] = valid(insights)

    scored = call("recommendation", "依据当前洞察评分", insights)
    if not scored.success:
        return report | {"passed": False, "failure": scored.errors}
    report["match_audit"] = audit_matches(req, insights, data)
    ranked = scored.data.ranking
    checks["ranking"] = [(d.business_id, d.group_score) for d in ranked] == [("s80", 81.25 if name == "weights" else 100)]
    checks["pending"] = {d.business_id for d in scored.data.pending} == (
        {"s0", "s100"} if name == "budget_change" else {"s0"})
    checks["source"] = valid(insights)
    evidence = {e.evidence_id: e.model_dump() for e in insights.evidence}
    report["trace"] = {d.business_id: [evidence[r] for r in d.evidence_refs] for d in ranked}
    checks["final_refs"] = all(
        {e["review_id"] for e in refs if e["review_id"]} == {2, 3}
        for refs in report["trace"].values())
    if budget is not None:
        return report | {"passed": None}
    report["failure"] = [key for key, ok in checks.items() if not ok]
    return report | {"passed": not report["failure"] if budget is None else None}


# These expectations are derived from the fixture's prices and review ownership.
# Keep the changed input for each role separate from the main strategy experiment.
INDEPENDENT_EXPECTED = (
    ("restaurant-80", "restaurant", None, {
        "selected": ["s80"], "pending": ["s0"], "review_refs": [["s80", 2], ["s80", 3]],
    }),
    ("restaurant-120", "restaurant", 120, {
        "selected": ["s80", "s100"], "pending": ["s0"],
        "review_refs": [["s100", 4], ["s80", 2], ["s80", 3]],
    }),
    ("recommendation-80", "recommendation", None, {
        "ranking": [["s80", 100, ["cuisine", "price", "r2", "r3"]]],
        "pending": ["s0"], "rejected": [],
    }),
    ("recommendation-70", "recommendation", 70, {
        "ranking": [], "pending": ["s0"], "rejected": ["s80"],
    }),
)


def independent_report(path, data):
    cases = []
    for case_id, role, budget, expected in INDEPENDENT_EXPECTED:
        result = run_case(role, path, data, budget)
        events = result["events"]
        event = events[0]
        output = event["result"]
        artifact = output["data"]
        actual = None
        if output["success"] and artifact is not None:
            if role == "restaurant":
                actual = {
                    "selected": artifact["sampling_manifest"]["selected_ids"],
                    "pending": artifact["pending_ids"],
                    "review_refs": sorted([e["business_id"], e["review_id"]]
                                          for e in artifact["evidence"] if e["review_id"] is not None),
                }
            else:
                actual = {
                    "ranking": [[r["business_id"], r["group_score"], sorted(r["evidence_refs"])]
                                for r in artifact["ranking"]],
                    "pending": [r["business_id"] for r in artifact["pending"]],
                    "rejected": [r["business_id"] for r in artifact["rejected"]],
                }
        roles_executed = [e["action"] for e in events]
        passed = roles_executed == [role] and actual == expected and result["passed"] is not False
        case = {
            "case": case_id, "role": role, "action": event["trigger"],
            "context": event["context"], "request": event["request"], "roles_executed": roles_executed,
            "expected": expected, "actual": actual, "passed": passed,
        }
        if role == "recommendation":
            case["input_artifact"] = "backend/tests/fixtures/day1.json#/outputs/restaurant"
        if not passed:
            case["failure"] = result.get("failure") or output["errors"] or "产物或执行角色与预期不符"
        cases.append(case)
    exercised = {case["role"] for case in cases}
    passing = {role for role in exercised if all(c["passed"] for c in cases if c["role"] == role)}
    return {
        "snapshot_id": data["snapshot_id"], "mode": "local",
        "roles_exercised": sorted(exercised), "roles_passing": sorted(passing),
        "system_roles": 4, "model_calls": 0, "input_tokens": 0, "output_tokens": 0,
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=["all", "independent", *CRITERIA], default="all", nargs="?")
    parser.add_argument("--budget", type=float)
    parser.add_argument("--output", type=Path, help="Write the JSON report to this path.")
    args = parser.parse_args()
    if args.budget is not None and args.case not in ("restaurant", "recommendation"):
        parser.error("--budget is for single-role checks only")
    data = json.loads(FIXTURE.read_text(encoding="utf8"))
    with TemporaryDirectory() as folder:
        path = Path(folder) / "demo.sqlite3"
        snapshot(path, data)
        if args.case == "independent":
            report = independent_report(path, data)
            results = report["cases"]
        else:
            results = [run_case(k, path, data, args.budget)
                       for k in (CRITERIA if args.case == "all" else [args.case])]
            report = results
    target = args.output or ROOT / "experiments/results/raw" / (
        args.case + (f"-{args.budget}" if args.budget is not None else "") + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(target)
    for case in results:
        print(case["case"], {True: "PASS", False: "FAIL", None: "MANUAL"}[case["passed"]])
    raise SystemExit(int(any(case["passed"] is False for case in results)))


if __name__ == "__main__":
    main()
