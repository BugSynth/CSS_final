"""Run the live recommendation path against all three fixed offline case sets."""
import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from backend.app.orchestration.followup import question
from backend.app.orchestration.local import dispatch, SNAPSHOT_ID
from backend.app.orchestration.sampling import SessionSearch
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.app.services.dianping import DB
from experiments.replay_options import OUTPUT, CASES, SNAPSHOT_HASH, check


def run(job):
    group, name, message, seed = job
    ctx = TaskContext(session_id="choices", run_id="test", task_id="1", snapshot_id=SNAPSHOT_ID, request_version=1)
    req = dispatch("requirement", AgentInput(context=ctx, message=message)).data
    search = SessionSearch(req, SNAPSHOT_ID, DB, seed)
    data = search.finish(search.first())
    rec = dispatch("recommendation", AgentInput(context=ctx, request=req, insights=data)).data
    audit = dispatch("verification", AgentInput(context=ctx, request=req, insights=data, recommendation=rec))
    check(audit.success and audit.data.verdict == "PASS", (name, seed, audit.errors, str(audit.data)[:400]))
    keys = {d.business_id for d in rec.ranking}
    # Only the verified ranking and structured evidence needed by the UI. No raw text.
    return dict(group=group, case=name, seed=seed, ask=bool(question(req, data, rec)), pending=len(rec.pending),
                request=req.model_dump(mode="json"), status="completed", verification=dict(verdict="PASS"),
                recommendation=dict(ranking=[d.model_dump() for d in rec.ranking], pending=[], rejected=[]),
                insights={key: [v.model_dump() for v in getattr(data, key) if v.business_id in keys]
                          for key in ("candidates", "matches", "review_features")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="local directory for structured test inputs")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    with DB.open("rb") as stream:
        check(hashlib.file_digest(stream, "sha256").hexdigest() == SNAPSHOT_HASH, "snapshot changed")
    plan = json.loads((OUTPUT.parents[1] / "v4-pilot/plan.json").read_bytes())
    web = json.loads(OUTPUT.read_bytes())["examples"]
    jobs = ([("web", n, m, 0) for n, m in web] +
            [("history", n, m, i) for n, m in CASES for i in range(10)] +
            [("validation", n, m, i) for n, m in plan["cases"] for i in plan["seeds"]])
    check(len(jobs) == 149, "unexpected inputs")
    args.output.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, row in enumerate(pool.map(run, jobs)):
            payload = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            (args.output / f"{i:03}.json").write_bytes(payload)
            if i < 9 or (i+1) % 20 == 0:
                print(i+1, row["case"], len(row["recommendation"]["ranking"]), flush=True)


if __name__ == "__main__":
    main()
