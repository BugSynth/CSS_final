"""Price trade-offs on the exact guarded replay. No live calls or production changes."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from backend.app.services.reviews import review_aspect
from experiments.dynamic_preferences import DIGEST, candidates, choose, load_views, member_score
from experiments.replay_options import SNAPSHOT_HASH

ROOT = Path(__file__).parent
PLAN = ROOT / "results/price-benefit/plan.json"
BASE = ROOT / "results/dynamic-preferences.csv"
FIELDS = ("id", "name", "cost", "p", "q", "composite", "full")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def details(view, row, prior):
    key = row["id"]
    data = view["insights"]
    source = view["recommendation"]["ranking"][row["position"]-1]
    refs = set(source["evidence_refs"])
    check(source["business_id"] == key and f"dianping-cn-v1:{key}:avg_cost_cny:0" in refs,
          "missing price evidence")
    features = {f["aspect"]: f for f in data["review_features"] if f["business_id"] == key}
    matches = {}
    used = []
    for m in data["matches"]:
        if m["business_id"] != key:
            continue
        if m["evidence_refs"]:
            matches[m["member_id"], m["preference"]] = m["verdict"]
        fact = {k: m[k] for k in ("member_id", "preference", "verdict", "evidence_refs")}
        f = features.get(review_aspect(m["preference"]))
        if f:
            check(set(f["evidence_refs"]) == set(m["evidence_refs"]), "mismatched evidence")
            fact.update({k: f[k] for k in ("positive", "negative", "mixed", "limited")})
        check(set(m["evidence_refs"]) <= refs, "uncited preference evidence")
        used.append(fact)
    people = {}
    for member in view["request"]["members"]:
        p = member_score(member, features, matches, None, row["cost"], prior)
        if p is not None:
            people[member["member_id"]] = p
    if people:
        check(abs((mean(people.values()) + min(people.values()))/2 - row["p"]) < 1e-8,
              "member score mismatch")
    return dict(row, personal=people, quality_fields=source["quality_fields"],
                evidence_refs=sorted(refs), preferences=used)


def protect(request, top, cuisine):
    if top["q"] is None or top["p"] is None:
        return "no_score"
    if not top["full"]:
        return "partial"
    if not top["cost"] or (top["target"] and top["cost"] > top["target"]):
        return "price_unresolved"
    if not cuisine or cuisine in ("未知", "其他", "其它"):
        return "unknown_category"
    for m in request["members"]:
        prefs = [p for p, w in m["preferences"].items() if w > 0] + m["dislikes"]
        if any(review_aspect(p) == "性价比" for p in prefs):
            return "value_already_requested"
    return None


def evaluate(base, alt, plan):
    # Compare only to the original winner. Never chain several small losses.
    loss = base["composite"] - alt["composite"]
    check(loss >= -1e-9, "candidate outranks guarded baseline")
    worst = max(base["personal"][k] - v for k, v in alt["personal"].items())
    ratio = (base["cost"] - alt["cost"]) / base["cost"]
    reason = None
    if loss > plan["max_composite_loss"] + 1e-9:
        reason = "composite_loss"
    elif worst > plan["max_individual_loss"] + 1e-9:
        reason = "individual_loss"
    return dict(candidate=alt, loss=loss, max_drop=max(0, worst), savings_ratio=ratio,
                rejected=reason, margins={str(rate): round(rate*ratio-loss, 10) for rate in plan["rates"]})


def winner(trials, rate):
    viable = [t for t in trials if not t["rejected"] and t["margins"][str(rate)] > 0]
    return max(viable, key=lambda t: (t["margins"][str(rate)], -round(t["loss"], 10)),
               default=None)


def analyze(i, view, plan, expected):
    req = view["request"]
    check(view["verification"]["verdict"] == "PASS", "unverified input")
    log = dict(index=i, group=view["group"], case=view["case"], seed=view["seed"],
               request=req, pending=view["pending"], ask=view["ask"], trials=[], decisions={})
    if view["ask"] or not view["recommendation"]["ranking"]:
        check(i not in expected and (view["ask"] or view["pending"]), "unexpected missing pair")
        return dict(log, status="ask" if view["ask"] else "pending")
    prior = plan["prior"]
    pool = list(candidates(view, prior, separate_price=True))
    top = choose(pool, "guarded")
    old = expected[i]
    check(old["after_id"] == top["id"] and old["case"] == view["case"]
          and int(old["seed"]) == view["seed"], "baseline drift")
    for k in ("p", "q", "composite", "cost"):
        check(old["after_"+k] == ("" if top[k] is None else str(top[k])), "score drift")
    shops = {s["business_id"]: s for s in view["insights"]["candidates"]}
    cuisine = shops[top["id"]]["cuisine"]
    base = details(view, top, prior)
    log.update(baseline=base, cuisine=cuisine, pool_size=len(pool))
    reason = protect(req, top, cuisine)
    if not reason:
        for row in pool:
            if (row["full"] and row["cost"] and 0 < row["cost"] < top["cost"]
                    and shops[row["id"]]["cuisine"] == cuisine):
                trial = evaluate(base, details(view, row, prior), plan)
                log["trials"].append(trial)
    log["status"] = reason or ("compared" if log["trials"] else "no_cheaper_peer")
    for rate in plan["rates"]:
        trial = winner(log["trials"], rate)
        picked = trial["candidate"] if trial else top
        if trial:
            check(picked["full"] and picked["cost"] < top["cost"]
                  and (not top["target"] or picked["cost"] <= top["target"])
                  and (not req["max_avg_cost_cny"] or picked["cost"] <= req["max_avg_cost_cny"]),
                  "invalid switch")
        log["decisions"][str(rate)] = picked["id"]
    return log


def pair(log, rate):
    row = {k: log[k] for k in ("index", "group", "case", "seed", "status", "pending", "ask")}
    row.update(people=len(log["request"]["members"]), cuisine=log.get("cuisine"),
               peers=len(log["trials"]), rate=rate, changed=None)
    old = log.get("baseline")
    t = winner(log["trials"], rate)
    new = t["candidate"] if t else old
    for side, item in (("base", old), ("new", new)):
        for k in FIELDS:
            row[side+"_"+k] = item[k] if item else None
    if old:
        row["changed"] = bool(t)
    saved = old["cost"]-new["cost"] if old else None
    row.update(saved=saved, group_saved=saved*row["people"] if old else None,
               loss=t["loss"] if t else (0 if old else None),
               max_drop=t["max_drop"] if t else (0 if old else None))
    return row


def summarize(rows):
    ranked = [r for r in rows if r["base_cost"] is not None]
    scored = [r for r in ranked if r["base_q"] is not None]
    changed = [r for r in scored if r["changed"]]
    result = dict(records=len(rows), ranked=len(ranked), scored=len(scored), changed=len(changed),
                  status=Counter(r["status"] for r in rows))
    for label, part in (("scored", scored), ("changed", changed)):
        if part:
            result[label+"_means"] = {k: round(mean(r[k] for r in part), 6)
                for k in ("base_cost", "new_cost", "saved", "group_saved", "base_p", "new_p",
                          "base_q", "new_q", "base_composite", "new_composite", "loss")}
    if changed:
        result.update(max_drop=max(r["max_drop"] for r in changed), max_loss=max(r["loss"] for r in changed))
    return result


def encode(data, pretty=False):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      indent=2 if pretty else None, separators=None if pretty else (",", ":")) + "\n"


def run(folder, output):
    views = load_views(folder)
    plan = json.loads(PLAN.read_bytes())
    check(plan["snapshot_sha256"] == SNAPSHOT_HASH and sha(BASE) == plan["guarded_table_sha256"],
          "different source data")
    check(Counter(v["group"] for v in views) == plan["groups"], "case set changed")
    with BASE.open(encoding="utf-8-sig", newline="") as stream:
        expected = {int(r["index"]): r for r in csv.DictReader(stream)
                    if r["mode"] == plan["base_mode"] and int(r["prior"]) == plan["prior"]}
    logs = [analyze(i, v, plan, expected) for i, v in enumerate(views)]
    output.mkdir(parents=True, exist_ok=True)
    stats = {}
    for rate in plan["rates"]:
        rows = [pair(log, rate) for log in logs]
        stats[str(rate)] = {g: summarize([r for r in rows if g == "all" or r["group"] == g])
                            for g in ("all", *plan["groups"])}
        all_rows = stats[str(rate)]["all"]
        check((all_rows["ranked"], all_rows["scored"], all_rows["status"]["ask"],
               all_rows["status"]["pending"]) == (128, 103, 10, 11), "unexpected sample")
        with (output / f"paired-{rate}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(rate, all_rows["changed"], all_rows["scored_means"])
    (output/"summary.json").write_bytes(encode(stats, True).encode())
    (output/"decisions.jsonl").write_bytes("".join(encode(log) for log in logs).encode())
    files = ["summary.json", "decisions.jsonl"] + [f"paired-{n}.csv" for n in plan["rates"]]
    manifest = dict(inputs_sha256=DIGEST, records=[sha(folder/f"{i:03}.json") for i in range(149)],
                    code={p.name: sha(p) for p in (PLAN, BASE, Path(__file__), ROOT/"dynamic_preferences.py")},
                    outputs={name: sha(output/name) for name in files}, live_calls=0)
    (output/"manifest.json").write_bytes(encode(manifest, True).encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.folder, args.output)
