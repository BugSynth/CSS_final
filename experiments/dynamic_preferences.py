"""Offline preference experiment using the verified 41200fe candidate lists."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from math import fsum
from pathlib import Path
from statistics import mean

from backend.app.services.reviews import review_aspect

DIGEST = "fb81ce3d83d3b799434ae77e41fbf27aa38ed66c919ad3e0efea9993c15c8e7e"
MODES = ("preference", "blend", "protected", "guarded")


def signal(positive, negative, mixed, prior=4):
    """Signed share among direct aspect reviews, shrunk toward zero."""
    return (positive - negative) / (positive + negative + mixed + prior)


def member_score(member, features, matches, target, cost, prior):
    weights = member["preferences"] | dict.fromkeys(member["dislikes"], 1.0)
    parts = []
    for pref, weight in sorted(weights.items()):
        if weight <= 0:
            continue
        aspect = review_aspect(pref)
        if aspect:
            f = features.get(aspect)
            value = signal(f["positive"], f["negative"], f["mixed"], prior) if f else 0
        else:
            vote = matches.get((member["member_id"], pref), "UNKNOWN")
            value = {"PASS": 1, "FAIL": -1, "UNKNOWN": 0}[vote]
        parts.append((weight, -value if pref in member["dislikes"] else value))
    if target:
        # Map back to V3's 100 * min(1, target / cost) after centering.
        parts.append((1.0, 2 * min(1, target / cost) - 1 if cost else 0))
    if not parts:
        return None
    return 50 + 50 * fsum(w * v for w, v in parts) / fsum(w for w, _ in parts)


def candidates(view, prior, *, separate_price=False):
    request, data = view["request"], view["insights"]
    shops = {s["business_id"]: s for s in data["candidates"]}
    features = {k: {} for k in shops}
    matches = {k: {} for k in shops}
    for feature in data["review_features"]:
        features[feature["business_id"]][feature["aspect"]] = feature
    for m in data["matches"]:
        if m["evidence_refs"]:
            matches[m["business_id"]][m["member_id"], m["preference"]] = m["verdict"]
    for i, row in enumerate(view["recommendation"]["ranking"]):
        scores = row["scores"]
        # Preserve V3's exclusion of explicit conflicts and zero member support.
        if not scores or any(s["lower"] == 0 or s["upper"] < 100 for s in scores):
            continue
        k = row["business_id"]
        shop = shops[k]
        cost = shop["avg_cost_cny"]
        target = request["target_avg_cost_cny"]
        personal = [member_score(m, features[k], matches[k], None if separate_price else target,
                                 cost, prior) for m in request["members"]]
        active = [v for v in personal if v is not None]
        p = (mean(active) + min(active)) / 2 if active else None
        q = row["quality_score"]
        yield dict(id=k, name=shop["name"], cost=cost, target=target, old_p=row["group_score"], p=p, q=q,
                   composite=p if q is None or p is None else (3*p + 2*q)/5, position=i+1,
                   full=all(s["lower"] == 100 for s in scores))


def choose(pool, mode):
    if pool[0]["q"] is None or pool[0]["p"] is None:
        return pool[0]
    if mode == "guarded":
        pool = [row for row in pool if row["full"]] or pool
        target = pool[0]["target"]
        if target:
            within = [row for row in pool if row["cost"] and row["cost"] <= target]
            if not within:
                return pool[0]  # Preserve verified order if the target is unattainable.
            pool = within
    # max retains verified input order on ties.
    def key(row):
        return (mode == "protected" and row["full"],
                round(row["p"], 10) if mode == "preference" else 0,
                round(row["composite"], 10))
    return max(pool, key=key)


def load_views(folder):
    files = [(folder / f"{i:03}.json").read_bytes() for i in range(149)]
    if hashlib.sha256(b"".join(files)).hexdigest() != DIGEST:
        raise ValueError("Expected unmodified 41200fe replay_choices records")
    return [json.loads(data) for data in files]


def compare(views, prior):
    for i, view in enumerate(views):
        if view["ask"] or not view["recommendation"]["ranking"]:
            continue
        pool = list(candidates(view, prior))
        if not pool or pool[0]["position"] != 1:
            raise ValueError(f"Unexpected baseline in {i}")
        for mode in MODES:
            options = list(candidates(view, prior, separate_price=True)) if mode == "guarded" else pool
            old = options[0]
            new = choose(options, mode)
            yield dict(index=i, group=view["group"], case=view["case"], seed=view["seed"],
                       prior=prior, mode=mode, changed=old["id"] != new["id"],
                       **{side+"_"+k: v for side, s in (("before", old), ("after", new))
                          for k, v in s.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    views = load_views(args.folder)
    print("prior mode comparable changed full_to_partial partial_to_full target_lost mean_cost_delta mean_q_delta")
    for prior in (2, 4, 8):
        rows = list(compare(views, prior))
        if Counter(r["mode"] for r in rows) != Counter(dict.fromkeys(MODES, 128)):
            raise ValueError("Unexpected case count")
        for mode in MODES:
            part = [r for r in rows if r["mode"] == mode and r["before_q"] is not None]
            print(prior, mode, len(part), sum(r["changed"] for r in part),
                  sum(r["before_full"] and not r["after_full"] for r in part),
                  sum(r["after_full"] and not r["before_full"] for r in part),
                  sum(1 for r in part if r["before_target"] and
                      r["before_cost"] <= r["before_target"] < r["after_cost"]),
                  *(round(mean(r["after_"+k]-r["before_"+k] for r in part), 3)
                    for k in ("cost", "q")))
        if args.output and prior == 4:
            with args.output.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)


if __name__ == "__main__":
    main()
