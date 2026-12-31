"""Check 80 frozen cases and the actual nine UI samples on one read-only snapshot."""
import argparse
import json
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from backend.app.orchestration.criteria import V2, VERSION, legacy_replay
from backend.app.orchestration.followup import question
from backend.app.orchestration.sampling import SessionSearch
from backend.app.orchestration.local import dispatch, SNAPSHOT_ID
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.app.services.dianping import DB
from experiments.snapshot_replay import compare_results, snapshot_digest
from experiments.score6040 import CASES, SNAPSHOT_HASH, check, encoded, sha

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "results/score6040/options.json"


def run(job):
    name, msg, seed, version = job
    ctx = TaskContext(session_id="options", run_id="test", task_id="1", snapshot_id=SNAPSHOT_ID, request_version=1)
    with legacy_replay(version):
        req = dispatch("requirement", AgentInput(context=ctx, message=msg)).data
        search = SessionSearch(req, SNAPSHOT_ID, DB, seed)
        data = search.finish(search.first())
        rec = dispatch("recommendation", AgentInput(context=ctx, request=req, insights=data)).data
        audit = dispatch("verification", AgentInput(context=ctx, request=req, insights=data, recommendation=rec))
    check(audit.success and audit.data.verdict == "PASS" and rec.scoring_config_version == version, job)
    rows = rec.ranking
    full = sum(bool(d.scores) and all(s.lower == 100 for s in d.scores) for d in rows)
    return dict(case=name, seed=seed, sampled=len(data.candidates), ranking=len(rows), pending=len(rec.pending),
                first=rows[0].business_id if rows else None, full=full, ask=bool(question(req, data, rec)),
                sample_sha256=sha(data.model_dump_json().encode()), result_sha256=sha(rec.model_dump_json().encode()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare-local", action="store_true",
                        help="Check all archived results on a separately imported snapshot")
    args = parser.parse_args()
    if args.compare_local and args.output:
        parser.error("--compare-local only compares, omit --output")
    actual = snapshot_digest(DB, SNAPSHOT_HASH, args.compare_local)
    src = (ROOT.parent/"frontend/src/Workspace.tsx").read_text("utf-8")
    examples = re.findall(r'^  \["(.+?)", "(.+?)", \w+\],$', src, re.M)
    check(len(examples) == 9, "check example list")
    jobs = [(n, m, i, VERSION) for n, m in CASES for i in range(10)]
    jobs += [(n, m, 0, v) for v in (V2, VERSION) for n, m in examples]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(run, jobs))
    normal, old, new = rows[:60], rows[80:89], rows[89:]
    check(all(r["ask"] for r in rows[60:70]), "conflict")
    check(all(not r["ranking"] and r["pending"] for r in rows[70:80]), "allergy")
    for a, b in zip(old, new):
        check(b["full"] >= a["full"], b)
        if b["case"] == "过敏与忌口":
            check(not b["ranking"] and b["pending"], b)
        else:
            check(b["full"] > 0, b)
    report = encoded(dict(version=VERSION, snapshot=actual, examples=examples, before=old, after=new,
                          pairs=rows[:80]))
    if args.compare_local:
        compare_results(report, OUTPUT, "snapshot", SNAPSHOT_HASH)
    elif args.output:
        args.output.write_bytes(report)
    else:
        check(report == OUTPUT.read_bytes(), "archive mismatch")
    print(sha(report), sum(bool(r["full"]) for r in normal), sum(r["full"] >= 3 for r in normal))


if __name__ == "__main__":
    main()
