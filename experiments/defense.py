"""Offline teacher spot checks and a trace from isolated search to verified group output."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.app.orchestration import local
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import AgentInput, LocalSession
from backend.app.orchestration.criteria import VERSION, legacy_replay
from backend.app.schemas.contracts import TaskContext
from experiments import day9, runner


def spot_check(role, changed, plan, inputs, path):
    key = "120" if role == "verification" or (changed and role != "requirement") else "80"
    variant = changed and role in ("requirement", "verification")
    return day9.single(role, key, inputs[key], plan, path, variant)


@legacy_replay(VERSION)  # Pin evidence handling to the archived V3 fixtures.
def trace(plan, inputs, path, store):
    case = next(c for c in plan["cases"] if c["id"] == "cross_store")
    ctx = TaskContext(session_id="solo", run_id="solo", task_id="solo:1",
                      request_version=1, snapshot_id=plan["snapshot_id"])
    body = AgentInput(context=ctx, request=inputs["120"]["request"])
    single = local.dispatch("restaurant", body, path)
    if not single.success or body.request.original_text != case["initial"]:
        raise ValueError("Independent search or input mismatch")
    solo = single.data.model_dump(mode="json")
    solo_hash = runner.digest(solo)
    calls = []
    dispatch = local.dispatch

    def capture(role, payload, source):
        received = {name: runner.digest(obj.model_dump(mode="json"))
                    for name in ("request", "insights", "recommendation")
                    if (obj := getattr(payload, name)) is not None}
        result = dispatch(role, payload, source)
        if not result.success:
            raise ValueError("Role failed: " + role)
        calls.append(dict(task=runner.task_number(payload.context.task_id), role=role, received=received,
                          produced=runner.digest(result.data.model_dump(mode="json"))))
        return result

    def wrong_owner(payload):
        if not runner.inject(payload, case["replace"]):
            raise ValueError("Intervention failed")

    # Observe actual arguments and return values. The scheduler creates its own fresh artifacts.
    with patch.object(local, "dispatch", capture):
        view = local.run_session(store, LocalSession(mode="local", strategy="dynamic", message=case["initial"]),
                                 path=path, snapshot_id=plan["snapshot_id"], before_first_verification=wrong_owner)
    if view.status != "completed":
        raise ValueError("Group failed to complete")
    first, draft, reject, repaired, final, audit = calls
    report, = view.repair_history
    order = [r.business_id for r in view.recommendation.ranking]
    refs = {r.business_id: r.evidence_refs for r in view.recommendation.ranking}
    reviews = {r[0]: r[1] for r in plan["reviews"]}
    evidence = {e.evidence_id: e for e in view.insights.evidence}
    checks = dict(
        role_order=[x["role"] for x in calls] == ["restaurant", "recommendation", "verification"] * 2,
        same_request=first["received"]["request"] == runner.digest(body.request.model_dump(mode="json")),
        same_search=first["produced"] == solo_hash == draft["received"]["insights"],
        intervention=reject["received"]["insights"] != solo_hash
                     and reject["received"]["recommendation"] == draft["produced"],
        rejected=report.verdict == "FAIL" and reject["produced"] == runner.digest(report.model_dump(mode="json"))
                 and any(i.field == "review.business_id" and i.business_id == "s80"
                         and i.actual == "s100" and i.repair_role == "restaurant" for i in report.issues),
        repaired=repaired["produced"] == solo_hash == final["received"]["insights"] == audit["received"]["insights"],
        delivered=final["produced"] == audit["received"]["recommendation"]
                  == runner.digest(view.recommendation.model_dump(mode="json")),
        verified=view.verification.verdict == "PASS" and view.stop_reason == "complete"
                 and audit["produced"] == runner.digest(view.verification.model_dump(mode="json")),
        order=order == ["s100", "s80"],
        ownership=all(ids and all(evidence[k].business_id == shop and
                      (evidence[k].review_id is None or reviews[evidence[k].review_id] == shop)
                      for k in ids) for shop, ids in refs.items()),
    )
    events = [e.model_dump(mode="json", include={"seq", "sender", "recipient", "trigger", "action",
                                                "status", "disposition", "result_ref"}) for e in view.events]
    return dict(mode=view.mode, scoring=view.scoring_config_version, request=case["initial"],
                snapshot=view.snapshot_id, independent_sha256=solo_hash, independent=solo, calls=calls,
                intervention=case["replace"], rejected=report.model_dump(mode="json"), events=events,
                final=view.recommendation.model_dump(mode="json"), verdict=view.verification.verdict,
                stop=view.stop_reason, checks=checks, passed=all(checks.values()))


def run(role=None, changed=False):
    plan = json.loads(runner.PLAN.read_bytes())
    inputs = json.loads(day9.INPUTS.read_bytes())
    runner.validate(plan)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "sample.db"
        runner.snapshot(path, plan)
        if role:
            return spot_check(role, changed, plan, inputs, path)
        return trace(plan, inputs, path, SessionStore(Path(folder) / "group.db"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=day9.ROLES)
    parser.add_argument("--changed", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.changed and not args.role:
        parser.error("--changed requires --role")
    result = run(args.role, args.changed)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as stream:
            stream.write(runner.encode(result))
        print("PASS" if result["passed"] else "FAIL", args.output)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
