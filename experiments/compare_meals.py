"""Compare the 149 local replay_choices records against the verified 9ebc854 run."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from statistics import mean

BASE = "f86b3e675dbbbedcb5d00da4f16b07391fd58d8bb9d0dda13d6c20f77046f9d8"


def load(folder):
    files = [(folder / f"{i:03}.json").read_bytes() for i in range(149)]
    return hashlib.sha256(b"".join(files)).hexdigest(), [json.loads(data) for data in files]


def first(view):
    rows = view["recommendation"]["ranking"]
    if view["ask"] or not rows:
        return None
    row = rows[0]
    key = row["business_id"]
    shop = next(s for s in view["insights"]["candidates"] if s["business_id"] == key)
    return dict(id=key, name=shop["name"], cuisine=shop["cuisine"], cost=shop["avg_cost_cny"],
                preference=row["group_score"], quality=row["quality_score"])


def compare(old, new):
    for before, after in zip(old, new, strict=True):
        keys = ("group", "case", "seed", "request", "ask")
        if any(before[k] != after[k] for k in keys):
            raise ValueError("unpaired request or changed clarification")
        x, y = first(before), first(after)
        if not x or not y:
            if before != after:
                raise ValueError("protected scenario changed")
            continue
        if y["preference"] < x["preference"] or (x["quality"] is None) != (y["quality"] is None):
            raise ValueError("lost preference or incompatible quality metrics")
        yield dict(group=before["group"], case=before["case"], seed=before["seed"],
                   people=len(before["request"]["members"]), changed=x["id"] != y["id"],
                   **{f"{side}_{k}": v for side, shop in (("before", x), ("after", y)) for k,v in shop.items()})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("current", type=Path)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    original, old = load(args.baseline)
    digest, new = load(args.current)
    if original != BASE:
        raise ValueError("Use the unmodified 9ebc854 baseline")
    rows = list(compare(old, new))
    if len(rows) != 128:
        raise ValueError("Expected 128 ranked pairs and 21 protected cases")
    print("current", digest)
    for group in ("web", "history", "validation", "all"):
        part = [r for r in rows if group == "all" or r["group"] == group]
        print(group, len(part), "changed", sum(r["changed"] for r in part))
        for field in ("preference", "quality", "cost"):
            a, b = "before_"+field, "after_"+field
            paired = [r for r in part if r[a] is not None and r[b] is not None]
            print(field, len(paired), *(round(mean(r[key] for r in paired), 4) for key in (a,b)),
                  "up", sum(r[b]>r[a] for r in paired), "down", sum(r[b]<r[a] for r in paired))
    if args.output:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        args.output.write_bytes(buf.getvalue().encode("utf-8-sig"))


if __name__ == "__main__":
    main()
