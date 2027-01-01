"""Verify the reviewed Day 8 archive and exercise each role with frozen synthetic inputs.

This command reads completed runs. It never invokes a model.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.orchestration.local import dispatch
from backend.app.schemas.api import AgentInput
from backend.app.orchestration.criteria import VERSION, legacy_replay
from backend.app.schemas.contracts import TaskContext
from experiments.runner import PLAN, digest, encode, inject, snapshot, validate

INPUTS = PLAN.with_name("day9_inputs.json")
PLAN_SHA = "a688156673d48abf007e161226dde12731849e71bd0373254d21e17efb91b560"
FIELDS = ("wall_ms", "elapsed_ms", "model_calls", "tool_calls", "input_tokens", "output_tokens")
ROLES = ("requirement", "restaurant", "recommendation", "verification")


@legacy_replay(VERSION)  # Pin evidence handling to the archived V3 fixtures.
def single(role, key, data, plan, path, variant=False):
    # Give the role its own input copy, never the result of a preceding test.
    ctx = TaskContext(session_id=role, run_id=role, task_id=f"{role}:1",
                      request_version=1, snapshot_id=plan["snapshot_id"])
    fields = ("request", "insights", "recommendation")[:ROLES.index(role)]
    body = AgentInput(context=ctx, **{f: data[f] for f in fields})
    if role == "requirement":
        body.message = data["request"]["original_text"] + ("距离不超过2公里。" if variant else "")
    if role == "verification" and variant and not inject(body, plan["cases"][2]["replace"]):
        raise ValueError("Missing synthetic injection target")
    input_hash = digest(body.model_dump(mode="json", exclude={"context"}))
    result = dispatch(role, body, path)
    output = result.data
    actual = None
    if role == "requirement":
        expected = dict(city="上海", cap=80, members={"甲": {"本帮菜": 1}, "乙": {"安静": 1}},
                        missing=["origin"] if variant else [], action="ask_user" if variant else "restaurant")
        if result.success:
            actual = dict(city=output.city, cap=output.max_avg_cost_cny,
                          members={m.member_id: m.preferences for m in output.members},
                          missing=result.missing_fields, action=result.next_actions[0])
    elif role == "restaurant":
        expected = dict(reviews={"s80": [2, 3]}, filtered=["s100", "s130"]) if key == "80" else dict(
            reviews={"s80": [2, 3], "s100": [4, 5]}, filtered=["s130"])
        if result.success:
            actual = dict(reviews={c.business_id: sorted(e.review_id for e in output.evidence
                          if e.review_id and e.business_id == c.business_id) for c in output.candidates},
                          filtered=sorted(c.business_id for c in output.filtered))
    elif role == "recommendation":
        order = ["s80"] if key == "80" else ["s100", "s80"]
        expected = dict(ranking=order, scores=[100]*len(order), pending=[],
                        rejected=["s100", "s130"] if key == "80" else ["s130"])
        if result.success:
            actual = dict(ranking=[r.business_id for r in output.ranking],
                          scores=[r.group_score for r in output.ranking],
                          pending=[r.business_id for r in output.pending],
                          rejected=sorted(r.business_id for r in output.rejected))
    else:
        expected = dict(verdict="FAIL", conflicts=[["s80", "s100", "restaurant"]]) if variant else dict(
            verdict="PASS", conflicts=[])
        if result.success:
            actual = dict(verdict=output.verdict, conflicts=[
                [i.business_id, i.actual, i.repair_role] for i in output.issues if i.field == "review.business_id"])
    return dict(role=role, input_key=key, input_sha256=input_hash, variant=variant,
                expected=expected, actual=actual, passed=result.success and actual == expected)


def independent(plan, fixtures):
    rows = []
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "data.db"
        snapshot(path, plan)
        for role in ROLES:
            for second in (False, True):
                key = "120" if role == "verification" or (second and role != "requirement") else "80"
                variant = second and role in ("requirement", "verification")
                rows.append(single(role, key, fixtures[key], plan, path, variant))
    return dict(mode="local", plan_sha256=digest(plan), inputs_sha256=digest(fixtures),
                roles=len({r["role"] for r in rows}), passed=sum(r["passed"] for r in rows), tests=rows)


def evidence(plan, data, turn):
    """Resolve final decisions against the exact synthetic input, including prefiltered shops."""
    insights, rec = data["insights"], data["recommendation"]
    if digest([insights, rec, {"verdict": "PASS", "issues": []}]) != turn["business_sha256"]:
        raise ValueError("No matching frozen artifacts for this turn")
    shops = {s[0]: s for s in plan["shops"]}
    reviews = {row[0]: row[1] for row in plan["reviews"]}
    fields = {"city", "cuisine", "avg_cost_cny", "flavor", "environment", "service"}
    valid = set()
    for e in insights["evidence"]:
        shop, field, number = e["business_id"], e["field"], e["review_id"]
        identifier = f"{plan['snapshot_id']}:{shop}:{field}:{number or 0}"
        if (e["evidence_id"] == identifier and shop in shops and
                ((field == "content" and reviews.get(number) == shop) or (field in fields and number is None))):
            valid.add(identifier)
    records = {}

    def add(key, refs, complete):
        if key in records:
            raise ValueError("Duplicate judgment")
        records[key] = dict(refs=refs, complete=bool(complete))

    candidates = {s["business_id"]: s for s in insights["candidates"] + insights["filtered"]}
    for r in rec["ranking"] + rec["pending"] + rec["rejected"]:
        shop = r["business_id"]
        for field, column, idx in (("city", "city", 2), ("max_avg_cost_cny", "avg_cost_cny", 4)):
            value = shops[shop][idx]
            ok = value == "上海" if field == "city" else value <= turn["cap"]
            add(f"constraint/{shop}/{field}", [f"shops/{shop}/{column}"],
                candidates.get(shop, {}).get(column) == value
                and r["constraints"].get(field) == ("PASS" if ok else "FAIL"))
    for shop in turn["selected"]:
        for member, pref, source in (("甲", "本帮菜", "cuisine"), ("乙", "安静", "content")):
            matches = [m for m in insights["matches"] if (m["business_id"], m["member_id"], m["preference"])
                       == (shop, member, pref)]
            refs = matches[0]["evidence_refs"] if matches else []
            add(f"match/{shop}/{member}/{pref}", refs, len(matches) == 1
                and matches[0]["verdict"] in ("PASS", "FAIL") and refs
                and all(ref in valid and f":{shop}:{source}:" in ref for ref in refs))
    for r in rec["ranking"]:
        shop, refs = r["business_id"], r["evidence_refs"]
        add(f"reason/{shop}", refs, refs and all(m in r["reason"] for m in ("甲", "乙"))
            and all(ref in valid and f":{shop}:" in ref for ref in refs)
            and all(item["complete"] and set(item["refs"]) <= set(refs)
                    for key, item in records.items() if key.startswith(f"match/{shop}/")))
    # Only routing decisions, excluding duplicate dispatch notifications and DSH frame events.
    events = turn["events"]
    artifacts = {"request": "requirement", "insights": "restaurant", "recommendation": "recommendation",
                 "verification": "verification", "repair_history/0": "verification", "reuse": "scheduler"}
    for i, e in enumerate(events):
        if not e["result_ref"]:
            continue
        later = next((n for n in events[i+1:] if n["action"] == "dispatch"), None)
        follows = (later and later["recipient"] == e["action"]) if e["action"] in ROLES else (
            e["action"] == turn["stop"] == "complete" and not later or
            e["action"] == "reuse_resample" and turn["version"] > 1 and turn["reused"])
        add(f"route/{e['seq']}", [f"events/{e['seq']}", e["result_ref"]],
            e["status"] == "completed" and e["sender"] == artifacts.get(e["result_ref"])
            and e["disposition"] == ("rejected" if e["result_ref"] == "repair_history/0" else "accepted")
            and e["trigger"] and follows)
    return records


def total(rows, field):
    values = [r[field] for r in rows]
    return None if None in values else sum(values)


def check_cost(turn, cost, mode, tools):
    attempts = cost["attempts"]
    if turn["version"] != cost["version"] or turn["tasks"] != len(attempts):
        return False
    if any(total(attempts, field) != cost[field] for field in FIELDS[1:]):
        return False
    events = [e for e in turn["events"] if e["trigger"] == "dsh/tool/call"]
    if mode == "local":
        return not events and all(cost[k] == 0 for k in FIELDS[2:])
    partial = {(e["task"], e["attempt"], e["sender"]) for e in turn["events"]
               if e["trigger"] == "dsh/summary/missing" and e["status"] == "failed"
               and e["disposition"] == "rejected" and e["sender"] == "verification"}
    if cost["tool_calls"] is not None and len(events) != cost["tool_calls"]:
        return False
    for a in attempts:
        calls = [e["action"] for e in events
                 if (e["task"], e["attempt"], e["sender"]) == (a["task"], a["attempt"], a["role"])]
        if a["tool_calls"] is not None and len(calls) != a["tool_calls"]:
            return False
        if turn["status"] == "completed":
            if calls != tools[a["role"]] or a["tool_calls"] is None:
                return False
            missing = (a["task"], a["attempt"], a["role"]) in partial
            if missing:
                if any(a[k] is not None for k in ("model_calls", "input_tokens", "output_tokens")):
                    return False
            elif not a["model_calls"] or a["input_tokens"] is None or a["output_tokens"] is None:
                return False
    return True


def audit(plan, fixtures, report, usage):
    controls = report["controls"]
    mode = controls["mode"]
    if (digest(plan) != PLAN_SHA or controls["plan_sha256"] != PLAN_SHA or mode not in ("local", "dsh")
            or any(controls.get(k) != v for k, v in plan.items() if k not in ("shops", "reviews", "cases"))
            or usage["report_sha256"] != digest(report)):
        raise ValueError("Report, protocol or usage mismatch")
    scope = controls.get("scope", "full")
    if scope not in ("full", "cross_store_retest"):
        raise ValueError("Unknown experiment scope")
    pairs = [(c["id"], s) for c in plan["cases"] for s in plan["strategies"]
             if scope == "full" or c["id"] == "cross_store"]
    for doc in (report, usage):
        if [(r["case"], r["strategy"]) for r in doc["runs"]] != pairs:
            raise ValueError("Missing, duplicated or reordered runs")
    rows, judgments = [], {}
    for row, cost in zip(report["runs"], usage["runs"], strict=True):
        case, strategy = row["case"], row["strategy"]
        expected = next(c["expected"] for c in plan["cases"] if c["id"] == case)
        turns = row["turns"]
        if (row["tasks"] != sum(t["tasks"] for t in turns)
                or any(total(cost["turns"], k) != cost[k] for k in FIELDS)
                or not all(check_cost(t, c, mode, plan["tools"])
                           for t, c in zip(turns, cost["turns"], strict=True))):
            raise ValueError("Unreconciled usage or unexpected tool sequence")
        failures = list(row["failures"])
        if [t.get("cap") for t in turns] != expected["caps"] or [t.get("top") for t in turns] != expected["top"]:
            failures.append("unexpected_outcome")
        if case == "cross_store" and (row["detected"] is not True or row["propagated"] is not False):
            failures.append("repair_not_confirmed")
        details = {}
        for t in turns:
            if t["status"] != "completed" or not all(t["checks"].values()):
                failures.append("unverified_turn")
                continue
            key = str(int(t["cap"]))
            try:
                records = evidence(plan, fixtures[key], t)
            except (KeyError, ValueError):
                failures.append("unmatched_artifacts")
                continue
            details.update({f"v{t['version']}/{k}": v for k, v in records.items()})
        complete = sum(item["complete"] for item in details.values())
        if complete != len(details):
            failures.append("incomplete_evidence")
        judgments[f"{case}/{strategy}"] = details
        known = {k: sum(a[k] for t in cost["turns"] for a in t["attempts"] if a[k] is not None)
                 for k in FIELDS[2:] if cost[k] is None}
        rows.append(dict(case=case, strategy=strategy, tasks=row["tasks"], failures=failures,
                         stops=[t["stop"] for t in turns], observed_subtotals=known,
                         verified=all(t["status"] == "completed" and t["checks"]["verified"] for t in turns),
                         evidence_assessed=bool(details) and all(t["status"] == "completed" for t in turns),
                         passed=row["passed"] and not failures, detected=row["detected"],
                         propagated=row["propagated"], complete=complete, judgments=len(details),
                         **{k: cost[k] for k in FIELDS}))
    totals = {}
    for strategy in plan["strategies"]:
        group = [r for r in rows if r["strategy"] == strategy]
        totals[strategy] = {k: total(group, k) for k in (*FIELDS, "tasks", "complete", "judgments")}
        totals[strategy]["unassessed_runs"] = sum(not r["evidence_assessed"] for r in group)
    return dict(mode=mode, scope=scope, report_sha256=digest(report), usage_sha256=digest(usage),
                inputs_sha256=digest(fixtures), runs=rows, totals=totals, evidence=judgments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+", help="Runner directories with report.json and usage.json")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    plan = json.loads(PLAN.read_bytes())
    validate(plan)
    fixtures = json.loads(INPUTS.read_bytes())
    results = {"roles": independent(plan, fixtures)}
    passed = results["roles"]["passed"] == 8
    for source in args.sources:
        if source.name in results:
            parser.error("Directory names must be unique")
        result = audit(plan, fixtures, json.loads((source / "report.json").read_bytes()),
                       json.loads((source / "usage.json").read_bytes()))
        results[source.name] = result
        passed &= all(row["passed"] for row in result["runs"])
        print(source.name, result["mode"], result["totals"])
    args.output.mkdir(parents=True, exist_ok=False)
    for key, result in results.items():
        (args.output / f"{key}.json").write_bytes(encode(result))
    print("Independent role tests:", results["roles"]["passed"], "/ 8")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
