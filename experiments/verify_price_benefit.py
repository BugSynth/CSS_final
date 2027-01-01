"""Verify saved decisions against the local read-only snapshot and pinned replay."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.services.dianping import DB
from backend.app.services.reviews import review_aspect, review_signals
from experiments.price_benefit import PLAN, check, run


def verify(folder, output):
    plan = json.loads(PLAN.read_bytes())
    manifest = json.loads((output/"manifest.json").read_bytes())
    with TemporaryDirectory() as tmp:
        run(folder, Path(tmp))
        for name in ["manifest.json", *manifest["outputs"]]:
            check((Path(tmp)/name).read_bytes() == (output/name).read_bytes(), name)
    with DB.open("rb") as f:
        check(hashlib.file_digest(f, "sha256").hexdigest() == plan["snapshot_sha256"], "database")
    logs = [json.loads(line) for line in (output/"decisions.jsonl").read_bytes().splitlines()]
    counts = dict(records=len(logs), restaurant_checks=0, review_refs=0, changed=0)
    with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        snapshot, = db.execute("SELECT snapshot_id FROM metadata").fetchone()
        for log in logs:
            if "baseline" not in log:
                continue
            base = log["baseline"]
            for item in [base] + [t["candidate"] for t in log["trials"]]:
                key = item["id"]
                name, city, cuisine, cost = db.execute(
                    "SELECT name,city,cuisine,avg_cost_cny FROM business WHERE business_id=?", (key,)
                ).fetchone()
                check((name, city, cuisine, cost) ==
                      (item["name"], log["request"]["city"], log["cuisine"], item["cost"]), key)
                counts["restaurant_checks"] += 1
                reviews = {}
                for ref in item["evidence_refs"]:
                    version, owner, field, line = ref.split(":")
                    check((version, owner) == (snapshot, key), ref)
                    if field == "content":
                        text, = db.execute("SELECT content FROM review WHERE business_id=? AND review_id=?",
                                           (key, line)).fetchone()
                        reviews[ref] = text
                        counts["review_refs"] += 1
                for pref in item["preferences"]:
                    aspect = review_aspect(pref["preference"])
                    if not aspect or not pref["evidence_refs"]:
                        continue
                    votes = [review_signals(reviews[ref], {aspect}, direct=True).get(aspect)
                             for ref in pref["evidence_refs"]]
                    for label in ("positive", "negative", "mixed", "limited"):
                        check(votes.count(label) == pref[label], (log["index"], key, aspect, label))
            rate = plan["main_rate"]
            pick = log["decisions"][str(rate)]
            if pick == base["id"]:
                continue
            counts["changed"] += 1
            t, = [t for t in log["trials"] if t["candidate"]["id"] == pick]
            alt = t["candidate"]
            check(base["full"] and alt["full"] and alt["cost"] < base["cost"], pick)
            loss = base["composite"]-alt["composite"]
            check(0 <= loss <= plan["max_composite_loss"] and
                  loss < rate*(1-alt["cost"]/base["cost"]), pick)
            check(all(p-alt["personal"][m] <= plan["max_individual_loss"]
                      for m, p in base["personal"].items()), pick)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.folder, args.output), sort_keys=True))
