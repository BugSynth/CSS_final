"""Offline test of residual quality weights and stable preference/price comparisons."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from backend.app.orchestration.criteria import QUALITY_WEIGHTS
from backend.app.services.reviews import review_aspect
from experiments.dynamic_preferences import DIGEST, candidates, load_views, signal
from experiments.price_benefit import check, details, encode, evaluate, protect, winner, sha

ROOT = Path(__file__).parent
PREVIOUS = ROOT / "results/price-benefit"
PLAN = json.loads((PREVIOUS / "plan.json").read_bytes())
PRIORS = (2, 4, 8)
RATE = PLAN["main_rate"]
MAIN = PLAN["prior"]


def score(p, q, fields):
    """Keep the original 60 points for P. Only weight unused Q dimensions."""
    if q is None or p is None:
        return p
    w = sum(QUALITY_WEIGHTS[f] for f in fields)
    check(bool(w), "Q without fields")
    return (60*p + w*q)/(60 + w)


def value_votes(row):
    return tuple(sorted((m["member_id"], m["positive"], m["negative"], m["mixed"])
                        for m in row["preferences"] if review_aspect(m["preference"]) == "性价比"))


def pool_for(view, prior):
    shops = {s["business_id"]: s["cuisine"] for s in view["insights"]["candidates"]}
    rows = {}
    for r in candidates(view, prior, separate_price=True):
        if not r["full"] or not r["cost"] or (r["target"] and r["cost"] > r["target"]):
            continue
        t = details(view, r, prior)
        t["cuisine"] = shops[t["id"]]
        t["fixed"] = t["composite"]
        t["composite"] = score(t["p"], t["q"], t["quality_fields"])
        rows[t["id"]] = t
    return rows


def scaled_pick(req, rows):
    # Diagnostic ablation: change only Q weight, leaving the earlier price rule intact.
    best = max(rows.values(), key=lambda x: round(x["composite"], 10))
    if protect(req, best, best["cuisine"]):
        return best
    cheaper = [evaluate(best, r, PLAN) for r in rows.values()
               if r["cuisine"] == best["cuisine"] and r["cost"] < best["cost"]]
    choice = winner(cheaper, RATE)
    return choice["candidate"] if choice else best


def comparison(old, new, prior):
    gain = new["composite"] - old["composite"]
    drop = max(0, max(v-new["personal"][m] for m, v in old["personal"].items()))
    price_delta = new["cost"]-old["cost"]
    old_votes, new_votes = value_votes(old), value_votes(new)
    # A value request never gets a price term. A cheaper tiebreak is allowed
    # only on identical direct value counts. Compare to the incumbent once.
    if old_votes:
        old_support = [signal(*v[1:], prior) for v in old_votes]
        new_support = [signal(*v[1:], prior) for v in new_votes]
        check([v[0] for v in old_votes] == [v[0] for v in new_votes], "value evidence")
        margin = None if price_delta < 0 else gain
    else:
        margin = gain - RATE*price_delta/max(new["cost"], old["cost"])
    reason = "ok"
    if drop > PLAN["max_individual_loss"]+1e-9:
        reason = "individual"
    elif gain < -PLAN["max_composite_loss"]-1e-9:
        reason = "loss"
    elif old_votes and price_delta < 0:
        if old_votes != new_votes:
            reason = "different_value_evidence"
    elif old_votes and price_delta > 0 and not all(
            x > y for x, y in zip(new_support, old_support, strict=True)):
        reason = "value_not_stronger"
    elif margin <= 1e-9:
        reason = "insufficient_gain"
    return dict(gain=gain, max_drop=drop, margin=margin, reason=reason)


def decide(pools, incumbent, *, original_anchor=None):
    primary = pools[MAIN]
    ref = primary[incumbent]
    ranked, audit = [], []
    for key, row in primary.items():
        if key == incumbent or row["cuisine"] != ref["cuisine"]:
            continue
        tests = [comparison(pools[k][incumbent], pools[k][key], k) for k in PRIORS]
        # A quote already discounted by the last pilot may not be discounted
        # again past the original caps. The anchor supplies vetoes, never points.
        if original_anchor and original_anchor != incumbent:
            for k, test in zip(PRIORS, tests, strict=True):
                if original_anchor not in pools[k]:
                    continue
                base = pools[k][original_anchor]
                option = pools[k][key]
                loss = base["composite"] - option["composite"]
                drop = max(p-option["personal"][m] for m,p in base["personal"].items())
                test.update(anchor_loss=loss, anchor_drop=max(0,drop))
                if drop > PLAN["max_individual_loss"]+1e-9 or loss > PLAN["max_composite_loss"]+1e-9:
                    test["reason"] = "cumulative_loss"
        reasons = [t["reason"] for t in tests]
        audit.append(dict(id=key, name=row["name"], cost=row["cost"], checks=tests))
        if set(reasons) != {"ok"}:
            continue
        # For equal value evidence and bounded losses, take the cheaper peer.
        # With no value request, compare net benefit once on the raw scores.
        if value_votes(ref):
            rank = (row["cost"] < ref["cost"], -row["cost"], row["composite"])
        else:
            rank = (round(min(t["margin"] for t in tests), 10), row["composite"])
        ranked.append((rank, key))
    return (max(ranked, key=lambda t: t[0])[1] if ranked else incumbent), audit


def analyze(view, prior_row):
    key = prior_row["new_id"]
    record = {k: prior_row[k] for k in ("index", "group", "case", "seed", "status")}
    check(view["case"] == record["case"] and view["seed"] == int(record["seed"])
          and view["verification"]["verdict"] == "PASS", "input pairing")
    record["original"] = record["scaled"] = record["stable"] = key
    evidence = dict(record, request=view["request"])
    if not prior_row["base_q"] or record["status"] in ("partial", "price_unresolved", "unknown_category"):
        return record, evidence
    pools = {k: pool_for(view, k) for k in PRIORS}
    rows = pools[MAIN]
    old = rows[key]
    check(abs(old["fixed"]-float(prior_row["new_composite"])) < 1e-8, "baseline drift")
    scaled = {k: scaled_pick(view["request"], p)["id"] for k, p in pools.items()}
    # Cap the total loss relative to the original pre-price choice.
    # Otherwise a chain of individually small downgrades can exceed both caps.
    anchor = prior_row["base_id"]
    check(abs(rows[anchor]["fixed"]-float(prior_row["base_composite"])) < 1e-8, "anchor drift")
    picked, comparisons = decide(pools, key, original_anchor=anchor)
    record["anchor"] = anchor
    record.update(scaled=scaled[MAIN], stable=picked, weight=sum(
        QUALITY_WEIGHTS[f] for f in old["quality_fields"]), sensitive=len(set(scaled.values())) > 1)
    for mode in ("original", "scaled", "stable"):
        row = rows[record[mode]]
        for field in ("name", "cost", "p", "q", "fixed", "composite"):
            record[mode+"_"+field] = row[field]
        record[mode+"_worst"] = min(row["personal"].values())
        record[mode+"_max_drop"] = max(0, max(p-row["personal"][m]
                                               for m,p in old["personal"].items()))
    evidence.update(record, probes=scaled, comparisons=comparisons, candidates=list(rows.values()))
    return record, evidence


def report(rows, mode):
    active = [r for r in rows if "weight" in r]
    changed = [r for r in active if r[mode] != r["original"]]
    def diff(r, field):
        return r[mode+"_"+field]-r["original_"+field]
    info = dict(changed=len(changed), dearer=sum(diff(r,"cost")>0 for r in changed),
                cheaper=sum(diff(r,"cost")<0 for r in changed),
                sensitive=sum(r["sensitive"] for r in changed),
                max_drop=max((r[mode+"_max_drop"] for r in changed), default=0))
    for label, sample in (("eligible", active), ("switched", changed)):
        if sample:
            info[label] = {f:round(mean(diff(r,f) for r in sample), 6)
                           for f in ("cost","p","q","fixed","composite","worst")}
    return info


def run(folder, out):
    check(QUALITY_WEIGHTS == {"flavor":20, "environment":10, "service":10}, "quality weights")
    views = load_views(folder)
    prior_path = PREVIOUS / "paired-10.csv"
    check(sha(prior_path) == json.loads((PREVIOUS/"manifest.json").read_bytes())["outputs"][prior_path.name],
          "price results changed")
    with prior_path.open(encoding="utf-8-sig", newline="") as f:
        baseline = list(csv.DictReader(f))
    rows, logs = [], []
    for i,(view, old) in enumerate(zip(views, baseline, strict=True)):
        check(i == int(old["index"]), "order")
        row, evidence = analyze(view, old)
        rows.append(row)
        logs.append(evidence)
    summary = dict(status=Counter(r["status"] for r in rows), eligible=sum("weight" in r for r in rows),
                   total=len(rows), priors=PRIORS, price_rate=RATE, calls=0)
    for mode in ("scaled", "stable"):
        summary[mode] = report(rows, mode)
    out.mkdir(parents=True, exist_ok=True)
    with (out/"paired.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (out/"evidence.jsonl").write_bytes("".join(map(encode,logs)).encode())
    (out/"summary.json").write_bytes(encode(summary,True).encode())
    files = ("paired.csv", "evidence.jsonl", "summary.json")
    manifest = dict(input_sha256=DIGEST, base=sha(prior_path), plan=sha(PREVIOUS/"plan.json"),
                    results={name:sha(out/name) for name in files})
    (out/"manifest.json").write_bytes(encode(manifest,True).encode())
    print(encode(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.folder, args.out)
