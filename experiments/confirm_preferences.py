"""Check the 100 eligible scenarios using a uniform, deterministic review cap."""
import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from statistics import mean

from backend.app.services.dianping import DB
from backend.app.services.reviews import _features, review_aspect
from backend.app.services.search import review_ids
from experiments.dynamic_preferences import member_score
from experiments.stable_preferences import (MAIN, PLAN, PRIORS, check, decide, encode,
                                            run, score, sha)


def expand(db, request, seed, row, cap, adaptive):
    key = row["id"]
    ids = review_ids(db, "dianping-cn-v1", seed, key, cap)
    refs = [f"dianping-cn-v1:{key}:content:{n}" for n in ids]
    previous = {ref for ref in row["evidence_refs"] if ":content:" in ref}
    check(previous.issubset(refs), "sample is not a prefix")
    samples = [(ref, *db.execute("SELECT content,time_ms FROM review WHERE business_id=? AND review_id=?",
                                 (key, n)).fetchone()) for ref, n in zip(refs, ids, strict=True)]
    # Rebuild counts from the larger prefix once. Do not add old and new totals.
    features = {f.aspect: f for f in _features(key, samples, direct=True)}
    facts, matches, issues = [], {}, []
    for m in row["preferences"]:
        member, pref = m["member_id"], m["preference"]
        aspect = review_aspect(pref)
        if not aspect:
            matches[member, pref] = m["verdict"]
            facts.append(m)
            continue
        f = features[aspect]
        facts.append(dict(member_id=member, preference=pref, **f.model_dump()))
        if f.verdict != "PASS":
            issues.append([member, pref, f.verdict])
    # The pinned requests with ranked decisions contain positive wishes only.
    check(not any(m["dislikes"] for m in request["members"]), "unexpected dislike")
    data = {aspect: f.model_dump() for aspect, f in features.items()}
    variants = {}
    for k in PRIORS:
        values = {m["member_id"]: member_score(m, data, matches, None, row["cost"], k)
                  for m in request["members"]}
        values = {m: s for m, s in values.items() if s is not None}
        p = (mean(values.values())+min(values.values()))/2
        variants[k] = dict(id=key, name=row["name"], cuisine=row["cuisine"], cost=row["cost"],
                           personal=values, preferences=facts, p=p, q=row["q"],
                           composite=(score(p, row["q"], row["quality_fields"])
                                      if adaptive else (3*p + 2*row["q"])/5), full=not issues)
    return variants, dict(id=key, name=row["name"], sampled=len(ids), issues=issues, facts=facts,
                          scores={k:{f:r[f] for f in ("personal","p","q","composite")}
                                  for k,r in variants.items()})


def revisit(db, log, cap, adaptive=True):
    original = log["original"]
    out = {f:log[f] for f in ("index","group","case","seed","status","original","scaled","stable")}
    out.update(final=original, action="untouched")
    if "anchor" not in log:
        return out, dict(out)
    anchor = log["anchor"]
    request = log["request"]
    cuisine = next(r["cuisine"] for r in log["candidates"] if r["id"] == anchor)
    scores = {k:{} for k in PRIORS}
    records = []
    for row in log["candidates"]:
        if row["cuisine"] != cuisine:
            continue
        variants, record = expand(db, request, int(log["seed"]), row, cap, adaptive)
        records.append(record)
        for k, value in variants.items():
            scores[k][row["id"]] = value
    rows = scores[MAIN]
    eligible = {k:{key:r for key,r in group.items() if r["full"]} for k,group in scores.items()}
    ref = rows[original]
    out.update(original_name=ref["name"], original_cost=ref["cost"], original_confirmed=ref["full"],
               original_p=ref["p"],original_q=ref["q"], original_s=ref["composite"])
    comparisons = []
    if not eligible[MAIN]:
        out.update(final="", action="unresolved")
    else:
        comparison_ref = original if ref["full"] else max(
            eligible[MAIN], key=lambda x: round(rows[x]["composite"], 10))
        out["comparison_ref"] = comparison_ref
        chosen, comparisons = decide(eligible, comparison_ref, original_anchor=anchor)
        new = rows[chosen]
        action = "retain" if chosen == original else "trade" if ref["full"] else "repair"
        out.update(action=action, final=chosen, final_name=new["name"], final_cost=new["cost"],
                   final_p=new["p"], final_q=new["q"], final_s=new["composite"],
                   final_confirmed=new["full"], saved=ref["cost"]-new["cost"],
                   max_drop=max(0,max(val-new["personal"][m] for m,val in ref["personal"].items())))
    return out, dict(out, anchor=anchor, candidates=records, comparisons=comparisons)


def verify(folder, out, cap=100, adaptive=True):
    with DB.open("rb") as f:
        check(hashlib.file_digest(f,"sha256").hexdigest()==PLAN["snapshot_sha256"], "database")
    run(folder, out)
    logs = [json.loads(line) for line in (out/"evidence.jsonl").read_bytes().splitlines()]
    with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        rows, records = zip(*(revisit(db, log, cap, adaptive) for log in logs))
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with (out/"checked.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w = csv.DictWriter(f,fieldnames=fields,lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (out/"checked.jsonl").write_bytes("".join(map(encode,records)).encode())
    summary = dict(adaptive=adaptive, actions=Counter(r["action"] for r in rows), cap=cap,
                   baseline_supported=sum(bool(r.get("original_confirmed")) for r in rows),
                   final_supported=sum(bool(r.get("final_confirmed")) for r in rows),
                   store_checks=sum(len(r.get("candidates",[])) for r in records),
                   costs_saved=sum(r.get("saved",0) for r in rows))
    summary["files"] = {n:sha(out/n) for n in ("checked.csv","checked.jsonl","manifest.json")}
    (out/"verification.json").write_bytes(encode(summary,True).encode())
    print(encode(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--cap",type=int,choices=(50,75,100),default=100)
    parser.add_argument("--fixed",action="store_true",help="Keep Q at 40% in the expanded run")
    args = parser.parse_args()
    verify(args.folder,args.out,args.cap,not args.fixed)
