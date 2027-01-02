"""Offline audit for current V3 pairs. Never executes a model."""
import argparse
import csv
import json
from pathlib import Path

from backend.app.orchestration.criteria import VERSION
from experiments import day9, runner

RESULTS = Path(__file__).parent/"results/day32"
ROLES = ["requirement", "restaurant", "recommendation", "verification"]
CHECKS = {"verified", "requirements", "budget", "candidates", "top", "explanations", "cold_match", "v3"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def citations(turn, plan):
    # One judgment per published shop per turn. Check each cited review against
    # the frozen source, not against the restaurant named by the agent.
    owner = {n: key for n, key, *_ in plan["reviews"]}
    good = 0
    for r in turn["ranking"]:
        key = r["business_id"]
        prefix = f"{plan['snapshot_id']}:{key}:"
        reviews = {prefix+"content:"+str(n): n for n,k in owner.items() if k == key}
        required = {prefix+field+":0" for field in ("city", "cuisine", "avg_cost_cny", "flavor", "service", "environment")}
        ids = set(r["evidence_refs"])
        if (reviews and ids == required | set(reviews) and
                all(turn["reviews"].get(ref) == n for ref,n in reviews.items())):
            good += 1
    return good, len(turn["ranking"])


def grounded(turn):
    events = {e["seq"]:e for e in turn["events"]}
    refs = {r["business_id"]:set(r["evidence_refs"]) for r in turn["ranking"]}
    seen = set()
    for j in turn["judgments"]:
        e = events.get(j["seq"])
        if not e or e["sender"] != j["role"] or j["seq"] in seen:
            return False
        seen.add(j["seq"])
        if j["action"] == "challenge":
            if e["disposition"] != "rejected" or not any(
                j["business_id"] == issue["business_id"] and j["repair_role"] == issue["repair_role"]
                and j["basis"].startswith(issue["field"] + " · ")
                and j["refs"] == issue["evidence_refs"][:2]
                for report in turn["corrections"] for issue in report):
                return False
        elif (j["action"] != "focus" or e["disposition"] != "accepted"
              or not j["refs"] or not set(j["refs"]) <= refs.get(j["business_id"],set())):
            return False
    return True


def audit_row(row, case, strategy, provider, plan):
    result, usage = row["result"], row["usage"]
    name = case["id"]
    require(all((v["case"],v["strategy"]) == (name,strategy) for v in (result,usage)), "pair identity")
    require(row["controls"] == dict(provider=provider, scoring=VERSION, snapshot_id=plan["snapshot_id"],
            case_plan=runner.digest(plan), model=None if provider=="local" else plan["dsh"],
            tools=plan["tools"], seed=plan["seed"], max_tasks=plan["max_tasks_per_turn"]), "controls")
    turns, costs = result["turns"], usage["turns"]
    require(len(turns) == len(costs) and 0 < len(turns) <= len(case["expected"]["caps"]), "turn count")
    require(all(day9.total(costs,f)==usage[f] for f in day9.FIELDS), "cost totals")
    require(sum(t["tasks"] for t in turns)==result["tasks"], "task totals")
    failures = list(result["failures"])
    if len(turns) != len(case["expected"]["caps"]):
        failures.append("missing_turn")
    good = total = reused = intents = invalid = retries = 0
    for idx,(turn,cost) in enumerate(zip(turns,costs,strict=True)):
        require(turn["version"] == idx+1, "version")
        require(day9.check_cost(turn,cost,"local" if provider=="local" else "dsh",plan["tools"]), "cost trace")
        attempts = cost["attempts"]
        retries += sum(t["attempt"]>1 for t in attempts)
        judgments = turn.get("judgments",[])
        intents += len(judgments)
        invalid += sum(j["action"]=="invalid" for j in judgments)
        if turn["status"] != "completed":
            failures.append("not_completed")
            continue
        checks = turn["checks"]
        require(set(checks)==CHECKS, "missing check")
        if not all(checks.values()):
            failures.append("turn_checks")
        cap = case["expected"]["caps"][idx]
        keys = [s[0] for s in plan["shops"] if s[4] <= cap]
        ranked = turn["ranking"]
        expected_roles = ROLES.copy()
        if name=="cross_store":
            expected_roles.extend(ROLES[1:] if strategy=="dynamic" else ROLES)
        roles = [a["role"] for a in attempts]
        if roles != expected_roles or turn["stop"] != "complete":
            failures.append("schedule")
        if provider != "local":
            if not grounded(turn):
                failures.append("unconfirmed_handoff")
            if [j["role"] for j in judgments] != [r for r in roles if r!="requirement"]:
                failures.append("handoff_missing")
        if turn["cap"] != cap or sorted(turn["selected"]) != sorted(keys) or (
                [r["business_id"] for r in ranked] != keys[::-1] or turn["top"] != keys[-1]):
            failures.append("ranking")
        for r in ranked:
            # Independent oracle: three ordered synthetic shops, full preferences,
            # environment excluded because it overlaps quiet.
            q = {"s80":16.6667, "s100":50.0}.get(r["business_id"])
            if (not q or r["group_score"] != 100 or r["quality_score"] != q or
                    abs(r["composite_score"] - (60+.4*q))>1e-8 or
                    {s["member_id"]:s["lower"] for s in r["scores"]} != {"甲":100,"乙":100}):
                failures.append("score")
        n,den = citations(turn,plan)
        good += n
        total += den
        if n != den or not den:
            failures.append("citations")
        reused += len(turn["reused"])
        if idx and (turn["changed_fields"] != ["max_avg_cost_cny"] or turn["reused"] != ["s80"]):
            failures.append("reuse")
        if name=="cross_store":
            rejects = [e for e in turn["events"] if e["sender"]=="verification" and e["disposition"]=="rejected"]
            repair = "restaurant" if strategy=="dynamic" else "requirement"
            if not (len(rejects)==1 and rejects[0]["action"]==repair and turn["repairs"]==1 and
                    result["detected"] is True and result["propagated"] is False and
                    any(i["field"]=="review.business_id" and i["business_id"]=="s80" and
                        i["evidence_refs"]==["synthetic-cn-v1:s80:content:4"] and
                        i["repair_role"]=="restaurant" for report in turn["corrections"] for i in report)):
                failures.append("repair")
        if provider=="loopback" and (cost["input_tokens"]!=7*cost["model_calls"] or
                                     cost["output_tokens"]!=4*cost["model_calls"]):
            failures.append("scripted_usage")
    business = not any(f not in ("handoff_missing", "unconfirmed_handoff") for f in failures)
    return dict(provider=provider,case=name,strategy=strategy,business_pass=business,passed=not failures,
                failures="|".join(dict.fromkeys(failures)),tasks=result["tasks"],retries=retries,reused=reused,
                cited=good if total else None, judgments=total or None, handoffs=intents, invalid=invalid,
                detected=result["detected"], propagated=result["propagated"],
                metered=all(usage[k] is not None for k in day9.FIELDS),
                **{k:usage[k] for k in day9.FIELDS})


def audit(rows, provider):
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    require(runner.digest(plan)==day9.PLAN_SHA, "fixture changed")
    expected = [(case,s) for case in plan["cases"] for s in plan["strategies"]]
    require(len(rows)==len(expected), "expected exactly six runs")
    summaries = [audit_row(row,case,s,provider,plan) for row,(case,s) in zip(rows,expected,strict=True)]
    for i in range(0,len(rows),2):
        first,second = [[t["business_sha256"] for t in r["result"]["turns"]] for r in rows[i:i+2]]
        for summary in summaries[i:i+2]:
            summary["business_pair"] = first==second and all(t["business_pass"] for t in summaries[i:i+2])
            summary["pair_pass"] = first==second and all(t["passed"] for t in summaries[i:i+2])
    return summaries


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("providers", nargs="+", choices=("local","loopback","official"))
    cli.add_argument("--folder",type=Path,default=RESULTS)
    cli.add_argument("--csv",type=Path)
    args = cli.parse_args()
    summaries=[]
    for provider in args.providers:
        data = read(args.folder/(provider+".jsonl"))
        rows = audit(data,provider)
        summaries.extend(rows)
        for r in rows:
            print(provider,r["case"],r["strategy"],r["passed"],r["pair_pass"],r["failures"],r["model_calls"])
    if args.csv:
        with args.csv.open("x",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=list(summaries[0]),lineterminator="\n")
            writer.writeheader()
            writer.writerows(summaries)
    return int(not all(r["pair_pass"] for r in summaries))


if __name__=="__main__":
    raise SystemExit(main())
