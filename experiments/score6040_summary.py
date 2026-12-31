"""Summarize two verified replays without combining follow-ups and confirmed recommendations."""
import argparse
import json
from pathlib import Path
from statistics import mean
from experiments.score6040 import (BASE, CASES, REVIEW_EXPECTED, SCORING, SNAPSHOT_HASH,
                                   WEIGHTS, check, encoded, score_case, sha, display, residual, score)


def summary(rows):
    def avg(values):
        items = [x for x in values if x is not None]
        return round(mean(items), 4) if items else None

    stats = dict(groups=len(rows), scored=sum(r["n"] for r in rows),
                 unscored=sum(r["unscored"] for r in rows),
                 missing=sum(r["missing"] for r in rows),
                 no_quality=sum(not r["quality_fields"] for r in rows),
                 questions=sum(r["ask"] for r in rows), pending=sum(r["bucket"]=="pending" for r in rows))
    for f in ("p","s"):
        stats[f+"_distinct"]=avg(r[f+"_distinct"] for r in rows)
        stats[f+"_tie_pct"]=avg(100*r[f+"_pairs"]/r["possible_pairs"] for r in rows if r["possible_pairs"])
        stats[f+"_largest_pct"]=avg(100*r[f+"_largest"]/r["n"] for r in rows)
    for method in ("base","blend","guarded"):
        stats[method]=dict(changed=sum(r[method+"_id"]!=r["base_id"] for r in rows),
            changed_fallback=sum(not r["quality_fields"] and r[method+"_id"]!=r["base_id"] for r in rows),
            complete=sum(r[method+"_worst"]==100 for r in rows),
            conflict=sum(r[method+"_fail"]>0 for r in rows),
            lower_worst=sum(r[method+"_worst"]<r["base_worst"] for r in rows),
            lower_p=sum(r[method+"_p"]<r["base_p"] for r in rows),
            **{k:avg(r[method+"_"+k] for r in rows) for k in ("p","worst","q","top5_p","top5_worst")})
    return stats


def compare(first,second):
    hashes={}
    for name in ("inputs.json","paired.csv","example.json"):
        raw=(first/name).read_bytes()
        check(raw==(second/name).read_bytes(), f"replays differ: {name}")
        hashes[name]=sha(raw)
    cases=json.loads((first/"inputs.json").read_bytes())
    ref=json.loads(BASE.read_bytes())
    check(len(cases)==81 and len(ref)==80 and sha(encoded(ref))==REVIEW_EXPECTED,"archive")
    for c,a in zip(cases,ref):
        check(all(c[k]==a[k] for k in ("case","seed","ranking_sha256","sample_sha256")),"unmatched pair")
    rows=[score_case(c) for c in cases[:-1]]
    # Count the distribution in the extra UI example independently of the 80 cases.
    ex=cases[-1]
    weights=residual(ex["aspects"])
    cohort=[r for r in ex["rows"] if display(r["p"])==7500]
    scores=[display(score(r["p"],r["quality"],weights)[1]) for r in cohort]
    return dict(baseline=SCORING, snapshot_sha256=SNAPSHOT_HASH, baseline_sha256=REVIEW_EXPECTED,
                weights=WEIGHTS, replay_sha256=hashes, normal=summary(rows[:60]),
                normal_with_quality=summary([r for r in rows[:60] if r["quality_fields"]]),
                cases={k:summary([r for r in rows if r["case"]==k]) for k,_ in CASES},
                ui_example=dict(total=len(ex["rows"]),at_75=len(scores),new_distinct=len(set(scores)),
                                low=min(scores)/100,high=max(scores)/100))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("first",type=Path)
    parser.add_argument("second",type=Path)
    args=parser.parse_args()
    stats=compare(args.first,args.second)
    (args.first/"summary.json").write_bytes(encoded(stats))
    print(json.dumps(stats["normal"],ensure_ascii=False,indent=2))
    print(stats["ui_example"])
