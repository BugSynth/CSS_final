"""Check production v2 against every frozen pair, including the unchanged v1 fallback."""
import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from math import isclose
from pathlib import Path

from backend.app.orchestration.local import dispatch, SNAPSHOT_ID
from backend.app.orchestration.criteria import V2 as SCORING, legacy_replay
from backend.app.orchestration.followup import question
from backend.app.orchestration.sampling import SessionSearch
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.app.services.dianping import DB
from experiments.snapshot_replay import compare_results, snapshot_digest
from experiments.score6040 import CASES, EXAMPLE, SNAPSHOT_HASH, check, encoded, residual, score, score_case, sha

ROOT = Path(__file__).parent / "results/score6040"


@legacy_replay(SCORING)
def replay(job):
    i, frozen = job
    name, msg = CASES[i // 10] if i < 80 else EXAMPLE
    seed = frozen["seed"]
    check(name == frozen["case"] and seed == i % 10, "case mismatch")
    ctx = TaskContext(session_id="replay", run_id="hybrid", task_id="1", snapshot_id=SNAPSHOT_ID, request_version=1)
    req = dispatch("requirement", AgentInput(context=ctx, message=msg)).data
    search = SessionSearch(req, SNAPSHOT_ID, DB, seed)
    data = search.finish(search.first())
    check(sha(data.model_dump_json().encode()) == frozen["sample_sha256"], (name, seed, "sampling"))
    rec = dispatch("recommendation", AgentInput(context=ctx, request=req, insights=data)).data
    audit = dispatch("verification", AgentInput(context=ctx, request=req, insights=data, recommendation=rec))
    check(audit.success and audit.data.verdict == "PASS" and rec.scoring_config_version == SCORING,
          (name, seed, "audit", audit.data.issues[:1] if audit.data else audit.errors))
    check(bool(question(req, data, rec)) == frozen["ask"], "changed question")
    if frozen["bucket"] == "pending":
        check(not rec.ranking and all(d.allergy for d in rec.pending), "allergy guard")
    rows = getattr(rec, frozen["bucket"])
    prior = {r["id"]: r for r in frozen["rows"]}
    check(len(rows) == len(prior) and not frozen["unscored"], "shortlist size")
    trial = score_case(frozen)
    weights = residual(frozen["aspects"])
    order = sha(encoded([r.business_id for r in rows]))
    check(order == trial["guarded_order" if weights else "base_order"], (name, seed, "order"))
    for d in rows:
        ref = prior[d.business_id]
        q, combined = score(ref["p"], ref["quality"], weights)
        check(d.group_score == ref["p"] and min(s.lower for s in d.scores) == ref["worst"], "changed preference")
        check(d.quality_fields == {k:ref["quality"][k] for k in weights} and d.quality_score == q and
              isclose(d.composite_score, combined, abs_tol=1e-9, rel_tol=0), "score mismatch")
    return dict(case=name, seed=seed, n=len(rows), fallback=not weights, ask=frozen["ask"],
                bucket=frozen["bucket"], previous=trial["base_id"], first=rows[0].business_id,
                full=all(s.lower == 100 for s in rows[0].scores), order_sha256=order,
                sample_sha256=frozen["sample_sha256"], result_sha256=sha(rec.model_dump_json().encode()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--compare-local", action="store_true",
                        help="Check all archived results on a separately imported snapshot")
    args = parser.parse_args()
    if args.compare_local and args.output:
        parser.error("--compare-local only compares, omit --output")
    actual = snapshot_digest(DB, SNAPSHOT_HASH, args.compare_local)
    raw = (ROOT / "inputs.json").read_bytes()
    check(sha(raw) == "b8728ab502d37ec0fc7617633a46717222694c0f5da82213f304cade8b84dc07", "frozen inputs")
    cases = json.loads(raw)
    check(len(cases) == 81, "expected 80 cases and one example")
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        reports = list(pool.map(replay, enumerate(cases)))
    rows = reports[:80]
    doc = dict(version=SCORING, snapshot_sha256=actual, inputs_sha256=sha(raw),
               normal_full=sum(r["full"] for r in rows[:60]), changed=sum(r["previous"] != r["first"] for r in rows),
               fallback=sum(r["fallback"] for r in rows), pairs=rows, example=reports[-1])
    payload = encoded(doc)
    if args.compare_local:
        compare_results(payload, ROOT / "production.json", "snapshot_sha256", SNAPSHOT_HASH)
    elif args.output:
        args.output.write_bytes(payload)
    else:
        check(payload == (ROOT / "production.json").read_bytes(), "production archive mismatch")
    print(SCORING, sha(payload), doc["normal_full"], doc["changed"], doc["fallback"])


if __name__ == "__main__":
    main()
