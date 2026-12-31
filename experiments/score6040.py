"""Offline paired reranking study. No changes to the production scorer or verifier."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
import hashlib
import io
import json
from math import fsum
from pathlib import Path
from statistics import mean

from backend.app.orchestration.criteria import directed_votes
from backend.app.orchestration.followup import question
from backend.app.orchestration.hybrid import city_quality
from backend.app.orchestration.local import dispatch, SNAPSHOT_ID
from backend.app.orchestration.criteria import LEGACY as SCORING, legacy_replay
from backend.app.orchestration.sampling import SessionSearch
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.app.services.dianping import DB
from backend.app.services.reviews import review_aspect, preference_weights
from backend.tests.replay_hybrid import CASES, REVIEW_EXPECTED

BASE = Path(__file__).parent / "results/review-dishes-v1/hybrid.json"
SNAPSHOT_HASH = "ad3de41d6f2372846f98e0759fe60b282973ab0bb2b00997bc82a3cf58cd7b3e"
WEIGHTS = dict(flavor=20, service=10, environment=10)
OVERLAP = {"口味":"flavor", "服务":"service", "环境":"environment", "安静":"environment"}
EXAMPLE = ("网页示例", "上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。")


def check(condition, why):
    if not condition:
        raise ValueError(why)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode()


@legacy_replay()
def collect(job):
    index, seed, archived = job
    case, text = CASES[index] if archived else EXAMPLE
    ctx = TaskContext(session_id="replay", run_id="hybrid", task_id="1",
                      snapshot_id=SNAPSHOT_ID, request_version=1)
    req = dispatch("requirement", AgentInput(context=ctx, message=text)).data
    search = SessionSearch(req, SNAPSHOT_ID, DB, seed)
    data = search.finish(search.first())
    rec = dispatch("recommendation", AgentInput(context=ctx, request=req, insights=data)).data
    report = dispatch("verification", AgentInput(context=ctx, request=req, insights=data, recommendation=rec))
    check(report.success and report.data.verdict == "PASS" and rec.scoring_config_version == SCORING, job)
    ask = question(req, data, rec)
    bucket = "ranking" if rec.ranking else "pending"
    slate = getattr(rec, bucket)
    audit = dict(case=case, seed=seed, sample_sha256=sha(data.model_dump_json().encode()),
                 ranking_sha256=sha(rec.model_dump_json().encode()), first=slate[0].business_id,
                 size=len(data.candidates), question=ask, reviews=sum(e.field=="content" for e in data.evidence),
                 full=index<6 and all(s.lower==100 for s in slate[0].scores),
                 min_member=min(s.lower for s in slate[0].scores))
    if archived:
        check(archived==audit, (case, seed, "baseline mismatch"))
    check((bucket=="pending")== (index==7) and bool(ask)==(index==6), "unexpected decision")
    check(req.target_avg_cost_cny is None, "study covers price caps only")
    active = {(m.member_id,p) for m in req.members for p,w in preference_weights(m).items() if w}
    fail = Counter(m.business_id for m,pair,v in directed_votes(req,data.matches)
                   if pair in active and v=="FAIL")
    candidates = {s.business_id:s for s in data.candidates}
    quality = city_quality(DB, SNAPSHOT_ID, req.city, candidates)
    rows = []
    for decision in slate:
        if decision.group_score is None:
            continue
        key = decision.business_id
        lower = [x.lower for x in decision.scores]
        check(key in candidates and lower and
              abs((min(lower)+mean(lower))/2-decision.group_score)<1e-8, "invalid primary")
        check(bucket!="pending" or decision.allergy is not None, "unmarked allergy")
        rows.append(dict(id=key, p=decision.group_score, worst=min(lower), fail=fail[key],
                         quality=quality[key], cuisine=candidates[key].cuisine))
    check([r["id"] for r in rows]==[d.business_id for d in slate[:len(rows)]], "noncontiguous shortlist")
    return dict(case=case, seed=seed, bucket=bucket, ask=bool(ask), aspects=sorted({review_aspect(p) or p for _,p in active}),
                sample_sha256=audit["sample_sha256"], ranking_sha256=audit["ranking_sha256"],
                rows=rows, unscored=len(slate)-len(rows))


def residual(aspects):
    exclude = {OVERLAP.get(review_aspect(a) or a) for a in aspects}
    return {k:w for k,w in WEIGHTS.items() if k not in exclude}


def score(p, values, weights):
    if not weights:
        return None, p
    # A missing source cannot inflate the remaining dimensions.
    q = fsum(w*(values[k] or 0) for k,w in weights.items())/sum(weights.values())
    return q, (3*p+2*q)/5


def order_key(row, guarded):
    # Keep the same eligibility partition. None of the fixed prompts specifies a tie preference.
    guard = (row["bad"],)
    p, s = round(row["p"],10), round(row["s"],10)
    return guard + ((-p,row["fail"],-s) if guarded else (-s,row["fail"])) + (row["id"],)


def pairs(hist):
    return sum(n*(n-1)//2 for n in hist.values())


def score_case(case):
    weights = residual(case["aspects"])
    rows = []
    for r in case["rows"]:
        q, s = score(r["p"], r["quality"], weights)
        bad = case["bucket"]=="ranking" and bool(r["fail"] or r["worst"]<=0)
        rows.append(dict(r, q=q, s=s, bad=bad))
    check(bool(rows), "no comparable candidates")
    plans = dict(base=rows, blend=sorted(rows,key=lambda r:order_key(r,False)),
                 guarded=sorted(rows,key=lambda r:order_key(r,True)))
    result = {k:case[k] for k in ("case","seed","bucket","ask","sample_sha256","ranking_sha256","unscored")}
    result.update(quality_fields="|".join(weights), n=len(rows),
                  missing=sum(any(r["quality"][k] is None for k in weights) for r in rows),
                  possible_pairs=len(rows)*(len(rows)-1)//2)
    # UI rounds to two decimal places. Match JS toFixed on these nonnegative values.
    for field in ("p","s"):
        hist = Counter(display(r[field]) for r in rows)
        result[field+"_distinct"]=len(hist)
        result[field+"_pairs"]=pairs(hist)
        result[field+"_largest"]=max(hist.values())
    for method, slate in plans.items():
        top=slate[0]
        check({r["id"] for r in slate}=={r["id"] for r in rows}, "changed candidate set")
        check(top["bad"]==rows[0]["bad"], "changed eligibility")
        check(bool(top["bad"] and case["bucket"]=="ranking")==case["ask"], "unexpected follow-up")
        if case["ask"]:
            check({"本帮菜","川菜"}<={r["cuisine"] for r in slate}, "missing conflict alternative")
        if method=="guarded":
            check(all(a["p"]==b["p"] and a["fail"]==b["fail"] for a,b in zip(rows,slate)), "guard regression")
        for k in ("id","p","q","s","worst","fail"):
            value=top[k]
            result[method+"_"+k]=round(value,6) if isinstance(value,float) else value
        result[method+"_top5_p"]=round(mean(r["p"] for r in slate[:5]),6)
        result[method+"_top5_worst"]=round(mean(r["worst"] for r in slate[:5]),6)
        result[method+"_order"]=sha(encoded([r["id"] for r in slate]))
    return result


def display(value):
    a,b=value.as_integer_ratio()
    return (200*a+b)//(2*b)


def run(out, workers):
    with DB.open("rb") as f:
        check(hashlib.file_digest(f,"sha256").hexdigest()==SNAPSHOT_HASH, "wrong snapshot")
    archive=json.loads(BASE.read_text(encoding="utf8"))
    check(sha(encoded(archive))==REVIEW_EXPECTED and len(archive)==80, "wrong archive")
    jobs=[(i,s,archive[i*10+s]) for i in range(8) for s in range(10)]+[(8,0,None)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        cases=list(pool.map(collect,jobs))
    out.mkdir(parents=True,exist_ok=True)
    (out/"inputs.json").write_bytes(encoded(cases))
    export(cases,out)


def export(cases,out):
    results=[score_case(c) for c in cases]
    b=io.StringIO()
    writer=csv.DictWriter(b,fieldnames=list(results[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(results[:-1])
    (out/"paired.csv").write_bytes(b.getvalue().encode("utf-8-sig"))
    (out/"example.json").write_bytes(encoded(results[-1]))
    print("paired",sha((out/"paired.csv").read_bytes()), flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=3)
    options=parser.parse_args()
    run(options.output,options.workers)
