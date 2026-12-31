"""Offline coverage for missing structured dish data. No text, IDs or per-shop details printed."""
from collections import Counter
from contextlib import closing
import hashlib
import json
import sqlite3

from backend.app.orchestration.allergy import notice
from backend.app.orchestration.review_dishes import RULES, VERSION, extract
from backend.app.services.dianping import DB, SPEC
from backend.app.services.search import review_ids


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def evaluate(seed=0, limit=10):
    totals, found, repeated = Counter(), Counter(), Counter()
    snapshot = SPEC["snapshot_id"]
    results = []
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != (snapshot,):
            raise ValueError("Snapshot mismatch")
        for key, city, raw in db.execute("SELECT business_id,city,dishes FROM business ORDER BY business_id"):
            if notice([], {"dishes": raw}, snapshot, key).dish_count:
                continue
            ids = review_ids(db, snapshot, seed, key, limit)
            reviews = [(rid, db.execute("SELECT content FROM review WHERE business_id=? AND review_id=?",
                                        (key, rid)).fetchone()[0]) for rid in ids]
            count, names, _ = extract(reviews, ())
            totals[city] += 1
            found[city] += int(bool(names))
            repeated[city] += int(any(len(refs) >= 2 for refs in names.values()))
            results.append((key, ids, count, names))
    return dict(snapshot=snapshot, seed=seed, review_limit=limit, rules=VERSION, vocabulary=len(RULES["names"]),
                rules_sha256=digest(RULES), result_sha256=digest(results), missing=totals,
                at_least_one=found, at_least_one_repeated=repeated)


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, sort_keys=True, indent=2))
