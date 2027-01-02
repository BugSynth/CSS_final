"""Current V3 acceptance on the frozen Day 8 requests. No paid calls by default."""
import argparse
import json
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.orchestration.criteria import VERSION, direct_reviews, scoring_version
from experiments import runner


def observe(view, turn):
    """Project synthetic business facts and decisions, never model messages or frames."""
    turn["scoring"] = view.scoring_config_version
    turn["changed_fields"] = view.request.changed_fields
    turn["judgments"] = [dict(seq=e.seq, role=e.sender, **e.judgment.model_dump())
                         for e in view.events if e.judgment]
    turn["corrections"] = [[i.model_dump(include={"field", "business_id", "repair_role", "evidence_refs"})
                            for i in report.issues] for report in view.repair_history]
    turn["ranking"] = [r.model_dump(include={"business_id", "group_score", "quality_score",
                                             "composite_score", "evidence_refs", "scores"})
                       for r in view.recommendation.ranking] if view.recommendation else []
    turn["reviews"] = {e.evidence_id: e.review_id for e in view.insights.evidence
                       if e.review_id is not None} if view.insights else {}
    turn["checks"]["v3"] = turn["scoring"] == VERSION


def scripted():
    from experiments.judgment_pairs import DETAILS, loopback
    return loopback(requirement_answer=lambda prompt:
                    {"operations": []} if "人均上限调整到120元" in prompt else DETAILS)


def run(provider, output, *, allow_paid=False):
    if provider not in ("local", "loopback", "official"):
        raise ValueError("provider")
    if provider == "official" and not (allow_paid and os.getenv("ENABLE_DSH") == "1"):
        raise ValueError("Explicit paid opt-in required")
    if not direct_reviews() or scoring_version() != VERSION or any(
            os.getenv(k, "skills") != "skills" for k in ("HEXI_REQUIREMENT_PROFILE", "HEXI_BUSINESS_PROFILE")):
        raise ValueError("Use current scoring and skills")
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    if provider == "official":
        runner.dsh.api_key()
    mode = "local" if provider == "local" else "dsh"
    output.parent.mkdir(exist_ok=True, parents=True)
    controls = dict(provider=provider, scoring=VERSION, snapshot_id=plan["snapshot_id"],
                    case_plan=runner.digest(plan), model=plan["dsh"] if mode=="dsh" else None,
                    tools=plan["tools"], seed=plan["seed"], max_tasks=plan["max_tasks_per_turn"])
    context = scripted() if provider == "loopback" else nullcontext()
    with output.open("xb") as stream, TemporaryDirectory() as tmp, context as server:
        root = Path(tmp)
        path = root/"synthetic.db"
        runner.snapshot(path, plan)
        for case in plan["cases"]:
            for strategy in plan["strategies"]:
                if server:
                    server.pick = 0
                store = runner.SessionStore(root/f"{case['id']}-{strategy}.db")
                result, usage = runner.run_case(store, path, plan, case, strategy, mode, observe=observe)
                row = dict(controls=controls, result=result, usage=usage)
                stream.write((json.dumps(row, sort_keys=True, ensure_ascii=False)+"\n").encode())
                stream.flush()
                print(case["id"], strategy, result["failures"], usage["model_calls"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--provider", choices=["local", "loopback", "official"], default="local")
    cli.add_argument("--allow-paid", action="store_true")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    run(args.provider, args.out, allow_paid=args.allow_paid)
