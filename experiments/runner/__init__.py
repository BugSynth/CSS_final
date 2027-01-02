"""Paired strategy replay against an isolated, synthetic snapshot."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from backend.app.harness import dsh
from backend.app.harness.llm import MODEL_CODES, ModelError
from backend.app.orchestration import local
from backend.app.orchestration.criteria import LEGACY, legacy_replay
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import AgentInput, LocalSession, UserMessage
from backend.app.schemas.contracts import TaskContext

PLAN = Path(__file__).resolve().parents[1] / "cases" / "day8.json"


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def snapshot(path, plan):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE metadata(snapshot_id, source_type);
            CREATE TABLE business(business_id TEXT PRIMARY KEY, name, city, cuisine, avg_cost_cny,
                                  flavor, service, environment, latitude, longitude);
            CREATE TABLE review(review_id INTEGER PRIMARY KEY, business_id, time_ms, content);
        """)
        db.execute("INSERT INTO metadata VALUES (?, 'synthetic')", (plan["snapshot_id"],))
        db.executemany("INSERT INTO business VALUES(?,?,?,?,?,?,?,?,31.23,121.47)", plan["shops"])
        db.executemany("INSERT INTO review VALUES(?,?,?,?)", plan["reviews"])


def inject(inputs, change):
    ref = next((r for r in inputs.insights.evidence if r.business_id == change["shop"]
                and r.review_id == change["original_review"]), None)
    if ref is None:
        return False
    ref.review_id = change["foreign_review"]
    ref.evidence_id = f"{ref.snapshot_id}:{ref.business_id}:content:{ref.review_id}"
    return True


def cold_match(view, path):
    """Rebuild all business artifacts without reuse or model calls, outside the measured run."""
    ctx = TaskContext(session_id="control", run_id="cold", task_id="1",
                      request_version=view.request_version, snapshot_id=view.snapshot_id)
    args = dict(context=ctx, request=view.request.model_copy(deep=True))
    for role in ("restaurant", "recommendation", "verification"):
        key = local.OUTPUTS[role]
        result = local.dispatch(role, AgentInput(**args), path)
        if not result.success or result.data != getattr(view, key):
            return False
        args[key] = result.data
    return True


def validate(plan):
    controls = dict(protocol="day8-v1", snapshot_id="synthetic-cn-v1", seed=0,
                    scoring=LEGACY, strategies=["dynamic", "fixed"],
                    cache="empty_per_case_and_strategy", dsh=dsh.MODEL_SETTINGS, tools=dsh.TOOLS)
    if any(plan.get(k) != v for k, v in controls.items()):
        raise ValueError("Incompatible experiment controls")
    if type(plan["max_tasks_per_turn"]) is not int or not 1 <= plan["max_tasks_per_turn"] <= 20:
        raise ValueError("Invalid task budget")
    if [(c["id"], c["intervention"]) for c in plan["cases"]] != [
        ("normal", "none"), ("budget", "after_first_verified_recommendation"),
        ("cross_store", "before_first_verification"),
    ]:
        raise ValueError("Incomplete cases or mismatched intervention points")


def task_number(task_id):
    return int(task_id.rsplit(":", 1)[1])


def summarize(view, path, plan, expected, index):
    events = []
    for event in view.events:
        row = event.model_dump(include={"seq", "attempt", "sender", "recipient", "trigger", "action",
                                        "status", "disposition", "result_ref", "evidence_refs"})
        row["task"] = task_number(event.task_id)
        # Error details may originate outside the scheduler.
        if event.status == "failed" and event.trigger not in (
                "dsh/tool/result", "dsh/summary/missing", "dsh/turn/failed"):
            row["trigger"] = event.trigger if event.trigger in MODEL_CODES else "role_failed"
        events.append(row)
    ranking = view.recommendation.ranking if view.recommendation else []
    manifest = view.insights.sampling_manifest if view.insights else None
    cap = view.request.max_avg_cost_cny
    selected = manifest.selected_ids if manifest else []
    top = ranking[0].business_id if ranking else None
    verified = (view.status == "completed" and view.verification is not None
                and view.verification.verdict == "PASS")
    evidence = {e.evidence_id: e.business_id for e in view.insights.evidence} if view.insights else {}
    members = {"甲": {"本帮菜": 1}, "乙": {"安静": 1}}
    checks = {
        "verified": verified,
        "requirements": (view.request.city == "上海" and
                         {m.member_id: m.preferences for m in view.request.members} == members),
        "budget": cap == expected["caps"][index],
        "candidates": (manifest is not None and manifest.seed == plan["seed"] and
                       sorted(selected) == sorted(s[0] for s in plan["shops"] if s[4] <= expected["caps"][index])),
        "top": top == expected["top"][index],
        "explanations": bool(ranking) and all(
            {s.member_id for s in r.scores} == members.keys()
            and all(m in r.reason for m in members) and r.evidence_refs
            and all(evidence.get(ref) == r.business_id for ref in r.evidence_refs) for r in ranking),
        "cold_match": verified and cold_match(view, path),
    }
    artifacts = [obj.model_dump(mode="json") if obj else None
                 for obj in (view.insights, view.recommendation, view.verification)]
    return dict(version=view.request_version, status=view.status, stop=view.stop_reason,
                cap=cap, selected=selected, top=top, checks=checks, events=events,
                tasks=len(view.usage.attempts), repairs=len(view.repair_history),
                reused=view.reuse.reused_ids if view.reuse else [],
                business_sha256=digest(artifacts))


def measure(usage, version, start):
    wall_ms = (perf_counter_ns() - start) // 1_000_000
    data = usage.model_dump()
    for entry in data["attempts"]:
        entry["task"] = task_number(entry.pop("task_id"))
    return dict(version=version, wall_ms=wall_ms, **data)


def run_case(store, path, plan, case, strategy, mode, *, observe=None):
    change = case.get("replace")
    expected = case["expected"]
    injected = []

    def before_verify(inputs):
        injected.append(inject(inputs, change))

    turns, costs, failures = [], [], []
    view = None
    for index in range(2 if case["id"] == "budget" else 1):
        body = (UserMessage(message=case["reply"], request_version=view.request_version) if view else
                LocalSession(mode=mode, strategy=strategy, message=case["initial"]))
        start = perf_counter_ns()
        try:
            view = local.run_session(store, body, view, path=path, max_tasks=plan["max_tasks_per_turn"],
                                     snapshot_id=plan["snapshot_id"],
                                     before_first_verification=before_verify if change else None)
        except ModelError as exc:
            costs.append(measure(exc.usage, index+1, start))
            reason = "timeout" if str(exc) == "model_timeout" else str(exc)
            failures.append(f"v{index+1}.requirement.{reason}")
            turns.append(dict(version=index+1, status="failed", stop=reason, repairs=0,
                              tasks=len(exc.usage.attempts), events=[], business_sha256=None))
            break
        costs.append(measure(view.usage, view.request_version, start))
        turn = summarize(view, path, plan, expected, index)
        if observe is not None:
            observe(view, turn)
        turns.append(turn)
        failures.extend(f"v{index+1}.{k}" for k, ok in turn["checks"].items() if not ok)
        if not turn["checks"]["verified"]:
            for event in turn["events"]:
                if event["status"] == "failed" and event["trigger"] in MODEL_CODES:
                    failures.append(f"v{index+1}.{event['sender']}.{event['trigger']}")
            break

    if len(turns) != len(expected["caps"]):
        failures.append("missing_turn")
    if sum(t["repairs"] for t in turns) != expected["repairs"]:
        failures.append("repair_count")
    detected = propagated = None
    if change and view:
        detected = any(i.field == expected["issue"] and i.business_id == change["shop"]
                       and i.actual == change["foreign_owner"] and i.repair_role == expected["repair_role"]
                       for report in view.repair_history for i in report.issues)
        if injected != [True] or not detected:
            failures.append("intervention_or_detection")
        if injected == [True] and view.recommendation:
            bad = f"{view.snapshot_id}:{change['shop']}:content:{change['foreign_review']}"
            propagated = (any(e.evidence_id == bad for e in view.insights.evidence)
                          or any(bad in r.evidence_refs for r in view.recommendation.ranking))
            if propagated:
                failures.append("propagated")
    key = dict(case=case["id"], strategy=strategy)
    result = dict(**key, turns=turns, detected=detected, propagated=propagated,
                  tasks=sum(t["tasks"] for t in turns), failures=failures)
    totals = {}
    for field in ("wall_ms", "elapsed_ms", "input_tokens", "output_tokens", "model_calls", "tool_calls"):
        values = [c[field] for c in costs]
        totals[field] = None if None in values else sum(values)
    return result, dict(**key, turns=costs, **totals)


@legacy_replay()
def replay(mode="local", *, allow_paid=False, cross_store_only=False):
    plan = json.loads(PLAN.read_text(encoding="utf8"))
    validate(plan)
    if mode not in ("local", "dsh"):
        raise ValueError("Unknown mode")
    if mode == "dsh" and not (allow_paid and os.getenv("ENABLE_DSH") == "1"):
        raise ValueError("DSH requires ENABLE_DSH=1 and --allow-paid")
    controls = {k: v for k, v in plan.items() if k not in ("shops", "reviews", "cases")}
    controls.update(mode=mode, plan_sha256=digest(plan))
    cases = plan["cases"]
    if cross_store_only:
        controls["scope"] = "cross_store_retest"
        cases = [case for case in cases if case["id"] == "cross_store"]
    report = dict(controls=controls, runs=[])
    costs = []
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "snapshot.db"
        snapshot(path, plan)
        for case in cases:
            pair = []
            for strategy in plan["strategies"]:
                store = SessionStore(Path(tmp) / f"{case['id']}-{strategy}.db")
                row, cost = run_case(store, path, plan, case, strategy, mode)
                pair.append(row)
                costs.append(cost)
            a, b = [[t["business_sha256"] for t in row["turns"]] for row in pair]
            for row in pair:
                if a != b:
                    row["failures"].append("strategy_mismatch")
                row["passed"] = not row["failures"]
            report["runs"].extend(pair)
    return report, dict(report_sha256=digest(report), runs=costs)
