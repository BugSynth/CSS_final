"""Secondary scoring for sessions. Preserve Agent 3's primary scores and buckets."""
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from math import fsum

from backend.app.services.reviews import preference_weights
from backend.app.orchestration.criteria import directed_votes
from backend.app.orchestration.criteria import QUALITY, VERSION, dimensions, exclusive, matches_cuisine
from backend.app.orchestration.followup import PRIORITY


def city_quality(path, snapshot, city, keys):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != (snapshot,):
            raise ValueError("Snapshot mismatch")
        fields = {r[1] for r in db.execute("PRAGMA table_info(business)")}
        columns = ",".join(k if k in fields else "NULL" for k in QUALITY)
        rows = db.execute(f"SELECT business_id,{columns} FROM business WHERE city=?", (city,)).fetchall()
    lookup = {}
    for j, field in enumerate(QUALITY, 1):
        counts = Counter(row[j] for row in rows if row[j] and row[j] > 0)
        lower = 0
        for value, count in sorted(counts.items()):
            lookup[field, value] = round(100 * (lower + count / 2) / counts.total(), 4)
            lower += count
    return {row[0]: {f: lookup.get((f, row[i])) for i, f in enumerate(QUALITY, 1)}
            for row in rows if row[0] in keys}


def rank(request, data, rec, path):
    rec.scoring_config_version = VERSION
    shops = {c.business_id: c for c in data.candidates}
    if not shops:
        return
    quality = city_quality(path, data.sampling_manifest.snapshot_id, request.city, shops)
    specs = list(dimensions(request))
    votes = defaultdict(dict)
    for match, pair, value in directed_votes(request, data.matches):
        votes[match.business_id][pair] = value
    active = {(m.member_id, p) for m in request.members for p, w in preference_weights(m).items() if w}
    choice = next((c for c in exclusive(request) if PRIORITY+c in request.preference_conflicts), None)
    sources = defaultdict(list)
    for ref in data.evidence:
        if ref.field in QUALITY:
            sources[ref.business_id].append(ref.evidence_id)
    order = {}
    for group in (rec.ranking, rec.pending):
        for item in group:
            key = item.business_id
            if key not in shops or (item.group_score is None and (active or group is rec.pending)):
                order[key] = (1, 0, 0, 0, key)
                continue
            item.evidence_refs = sorted(set(item.evidence_refs + sources[key]))
            if key not in quality:
                raise ValueError("Candidate outside the snapshot city")
            values = quality[key]
            cost = shops[key].avg_cost_cny
            if request.target_avg_cost_cny and cost:
                values["price"] = 100 * min(1, request.target_avg_cost_cny / cost)
            personal = []
            for member, weights in specs:
                parts = []
                for field, weight in weights.items():
                    if isinstance(field, tuple):
                        verdict = votes[key].get((member, field[1]))
                        score = {"PASS": 100, "FAIL": 0}.get(verdict)
                    else:
                        score = values.get(field)
                    if score is not None:
                        parts.append(score * weight)
                if not parts:
                    break
                personal.append(fsum(parts) / fsum(weights.values()))
            secondary = None
            if len(personal) == len(specs):
                secondary = (min(personal) + fsum(personal) / len(personal)) / 2
            failures = sum(votes[key].get(pair) == "FAIL" for pair in active)
            label = "证据不足" if secondary is None else f"{secondary:.4f}"
            if request.target_avg_cost_cny and cost is None:
                item.reason += "。人均消费（未知）"
            item.reason += f"。明确冲突 {failures} 项，同分参考分 {label}"
            priority = int(bool(choice and not matches_cuisine(shops[key].cuisine, choice)))
            # A usable alternative must precede an option that leaves a member out.
            insufficient = group is rec.ranking and bool(failures or any(s.lower == 0 for s in item.scores))
            order[key] = (int(insufficient), -(item.group_score or 0), priority, failures,
                          -round(secondary, 10) if secondary is not None else 1, key)
        group.sort(key=lambda item: order[item.business_id])
