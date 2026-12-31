"""Run as python -m backend.tests.replay_hybrid with the local snapshot."""
import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean

from backend.tests.legacy_allergy import menu_only
from backend.app.orchestration.local import dispatch, SNAPSHOT_ID
from backend.app.orchestration.criteria import LEGACY as SCORING, legacy_replay
from backend.app.orchestration.sampling import SessionSearch
from backend.app.orchestration.followup import question
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.app.services.dianping import DB

CASES = [
    ("上海双偏好", "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。"),
    ("成都双偏好", "成都两人聚餐，甲喜欢川菜，乙喜欢服务好，人均最多120元。"),
    ("北京双偏好", "北京两人聚餐，甲喜欢火锅，乙喜欢环境好，人均最多120元。"),
    ("上海加权", "上海两人聚餐，甲喜欢本帮菜权重3和服务好权重1，乙喜欢口味权重2和安静权重1，人均最多80元。"),
    ("成都三人", "成都三人聚餐，甲喜欢川菜权重3和环境好权重1，乙喜欢口味和服务好，丙喜欢环境好，人均最多120元。"),
    ("北京加权", "北京两人聚餐，甲喜欢火锅权重2和服务好权重1，乙喜欢环境好权重3和性价比权重1，人均最多120元。"),
    ("菜系冲突", "上海两人聚餐，甲喜欢本帮菜，乙喜欢川菜，人均最多80元。"),
    ("过敏待核实", "上海两人聚餐，甲喜欢本帮菜，乙花生过敏，人均最多80元。")
]


@legacy_replay()
def run(job):
    index, seed = job
    case, text = CASES[index]
    ctx = TaskContext(session_id="replay", run_id="hybrid", task_id="1",
                      snapshot_id=SNAPSHOT_ID, request_version=1)
    req = dispatch("requirement", AgentInput(context=ctx, message=text)).data
    search = SessionSearch(req, SNAPSHOT_ID, DB, seed)
    data = search.finish(search.first())
    rec = dispatch("recommendation", AgentInput(context=ctx, request=req, insights=data)).data
    report = dispatch("verification", AgentInput(context=ctx, request=req, insights=data, recommendation=rec))
    assert report.success and report.data.verdict == "PASS", (job, report.errors, report.data.issues[:1] if report.data else None)
    assert rec.scoring_config_version == SCORING
    ask = question(req, data, rec)
    top = (rec.ranking or rec.pending)[0]
    assert (index == 6) == bool(ask)
    if index == 7:
        assert not rec.ranking and all(d.allergy and "过敏待核实" in d.reason for d in rec.pending)
    if index < 6:
        assert min(s.lower for s in top.scores) > 0 and "（冲突）" not in top.reason
    # Save the complete new result and independently compare the Day 7 wire
    # format. The original report omitted pre-sampling exclusions and used
    # shorter messages for unresolved prices and uncovered preferences.
    prior = menu_only(rec)
    legacy = prior.model_copy(update={"rejected": [], "pending": []})
    missing = set(data.pending_ids)
    for decision in prior.pending:
        old = decision.model_copy()
        if decision.business_id in missing:
            old.constraints = {"eligibility": "UNKNOWN"}
            old.reason = "检索阶段缺少硬约束依据"
        elif old.reason.startswith("缺少偏好证据的成员为 "):
            old.reason = old.reason.split("。", 1)[0]
        legacy.pending.append(old)
    previous = dict(
        sample_sha256=hashlib.sha256(data.model_dump_json(exclude={"filtered"}).encode()).hexdigest(),
        ranking_sha256=hashlib.sha256(legacy.model_dump_json().encode()).hexdigest())
    return previous, dict(ranking_sha256=hashlib.sha256(prior.model_dump_json().encode()).hexdigest()), dict(case=case, seed=seed, size=len(data.candidates), first=top.business_id,
                full=bool(index < 6 and all(s.lower == 100 for s in top.scores)),
                question=ask, min_member=min(s.lower for s in top.scores),
                reviews=sum(e.field == "content" for e in data.evidence),
                sample_sha256=hashlib.sha256(data.model_dump_json().encode()).hexdigest(),
                ranking_sha256=hashlib.sha256(rec.model_dump_json().encode()).hexdigest())


REVIEW_EXPECTED = "1be0276a353dba015edb4d8674da83cfa8ff733c581d36d70f39304bfaf51296"
FULL_EXPECTED = "62dedef5db7925cecf14f1231fbbdcea3670ece36bd258b9c9f5da1938505172"
EXPECTED = "8970ce6ac2f2fa63eed6c1cba976e88976f905d8c82d28f52756e7a524b395da"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    jobs = [(i, seed) for i in range(len(CASES)) for seed in range(10)]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        pairs = list(pool.map(run, jobs))
    results = [current for _, _, current in pairs]
    previous = [current | old for old, _, current in pairs]
    day10 = [current | old for _, old, current in pairs]
    baseline = hashlib.sha256(json.dumps(day10, ensure_ascii=False, sort_keys=True, indent=2).encode()).hexdigest()
    print("Day 10 compatibility SHA-256", baseline)
    old_payload = json.dumps(previous, ensure_ascii=False, sort_keys=True, indent=2).encode()
    original = hashlib.sha256(old_payload).hexdigest()
    print("Day 7 compatibility SHA-256", original)
    payload = json.dumps(results, ensure_ascii=False, sort_keys=True, indent=2).encode()
    if args.output:
        args.output.write_bytes(payload)
    with DB.open("rb") as f:
        print("Snapshot SHA-256", hashlib.file_digest(f, "sha256").hexdigest())
    print(SCORING, "Full matches", sum(r["full"] for r in results), "mean shops",
          mean(r["size"] for r in results[:60]), "questions", sum(bool(r["question"]) for r in results))
    digest = hashlib.sha256(payload).hexdigest()
    print("Result SHA-256", digest)
    assert baseline == FULL_EXPECTED, "Investigate the full sample, decisions and pre-sampling exclusions"
    assert digest == REVIEW_EXPECTED, "Investigate the review extraction and evidence references"
    assert original == EXPECTED, "Investigate changes to the sampled evidence, decisions or order"


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    main()
