"""Secondary scoring for sessions. Preserve Agent 3's primary scores and buckets."""
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from math import fsum

from backend.app.services.reviews import preference_weights
from backend.app.schemas.contracts import ScoredDecision
from backend.app.orchestration.criteria import directed_votes, direct_reviews, residual_weights, scoring_version, score_note
from backend.app.orchestration.criteria import LEGACY, QUALITY, VERSION, dimensions, exclusive, matches_cuisine
from backend.app.orchestration.followup import PRIORITY


def city_quality(path, snapshot, city, keys):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != (snapshot,):
            raise ValueError("Snapshot mismatch")
        return quality_percentiles(db, city, keys)


def quality_percentiles(db, city, keys):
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


def residual_quality(fields, weights):
    return fsum(w * (fields[f] or 0) for f, w in weights.items()) / sum(weights.values()) if weights else None


def rank(request, data, rec, path):
    rec.scoring_config_version = scoring_version()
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
    remaining = residual_weights(active)
    order = {}
    for group in (rec.ranking, rec.pending):
        for i, item in enumerate(group):
            key = item.business_id
            # A sampled allergy-only request can compare restaurants on quality,
            # without claiming a preference score or clearing the restriction.
            quality_only = rec.scoring_config_version == VERSION and item.allergy and not active
            if key not in shops or (item.group_score is None and (active or (group is rec.pending and not quality_only))):
                order[key] = (1, 0, 0, 0, key)
                continue
            item.evidence_refs = sorted(set(item.evidence_refs + sources[key]))
            if key not in quality:
                raise ValueError("Candidate outside the snapshot city")
            values = quality[key]
            cost = shops[key].avg_cost_cny
            if request.target_avg_cost_cny and cost:
                values["price"] = 100 * min(1, request.target_avg_cost_cny / cost)
            failures = sum(votes[key].get(pair) == "FAIL" for pair in active)
            priority = int(bool(choice and not matches_cuisine(shops[key].cuisine, choice)))
            insufficient = group is rec.ranking and bool(failures or any(s.lower == 0 for s in item.scores))
            if rec.scoring_config_version != LEGACY:
                fields = {field: values[field] for field in remaining}
                q = residual_quality(fields, remaining)
                p = item.group_score
                combined = p if q is None or p is None else (3 * p + 2 * q) / 5
                item = group[i] = ScoredDecision(**item.model_dump(), quality_fields=fields,
                                                 quality_score=q, composite_score=combined)
                item.reason += score_note(failures, request.target_avg_cost_cny, cost)
                if remaining and p is not None:
                    # The target is a separate tie preference; the cap is only a hard constraint.
                    # A known lower price beats an arbitrary ID only on an exact
                    # tie. Preserve historical, pending and unresolved ordering.
                    tie_cost = 0
                    if direct_reviews() and group is rec.ranking and not insufficient:
                        tie_cost = cost or float("inf")
                    order[key] = (int(insufficient), -round(p, 10), priority, failures,
                                  -values.get("price", 0), -round(combined, 10), tie_cost, key)
                    continue
            # Preserve the exact v1 order if no independent quality dimension or no P exists.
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
            if rec.scoring_config_version == LEGACY:
                label = "证据不足" if secondary is None else f"{secondary:.4f}"
                if request.target_avg_cost_cny and cost is None:
                    item.reason += "。人均消费（未知）"
                item.reason += f"。明确冲突 {failures} 项，同分参考分 {label}"
            order[key] = (int(insufficient), -(item.group_score or 0), priority, failures,
                          -round(secondary, 10) if secondary is not None else 1, key)
        group.sort(key=lambda item: order[item.business_id])
