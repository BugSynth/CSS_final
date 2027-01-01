"""Independent tie-break audit from the transaction's raw business rows."""
from bisect import bisect_left, bisect_right
from math import fsum

from backend.app.orchestration.criteria import QUALITY, dimensions, direct_reviews, exclusive, matches_cuisine
from backend.app.orchestration.followup import PRIORITY
from backend.app.orchestration.criteria import LEGACY, VERSION, OVERLAP, QUALITY_WEIGHTS, score_note
from backend.app.services.reviews import review_aspect


class TieAudit:
    def __init__(self, req, data, matches, reader, version):
        self.specs = list(dimensions(req))
        self.target = req.target_avg_cost_cny
        self.choice = next((c for c in exclusive(req) if PRIORITY+c in req.preference_conflicts), None)
        negative = {(m.member_id, p) for m in req.members for p in m.dislikes}
        self.matches = {}
        for index, match in matches.items():
            if index[1:] in negative and match.verdict != "UNKNOWN":
                match = match.model_copy(update={"verdict": "FAIL" if match.verdict == "PASS" else "PASS"})
            self.matches[index] = match
        self.restricted = any(r.endswith("过敏") for m in req.members for r in m.restrictions)
        self.active = [(m.member_id, p) for m in req.members for p, w in m.preferences.items() if w] + sorted(negative)
        self.v2 = version != LEGACY
        self.quality_only = version == VERSION and self.restricted and not self.active
        self.details = {}
        self.weights = QUALITY_WEIGHTS.copy()
        for _, p in self.active:
            self.weights.pop(OVERLAP.get(review_aspect(p)), None)
        self.keys = {}
        self.ratings = {}
        self.rows = {}
        if not data.candidates:
            return
        fields = {r[1] for r in reader.db.execute("PRAGMA table_info(business)")}
        for f in QUALITY:
            if f in fields:
                self.ratings[f] = [r[0] for r in reader.db.execute(
                    f"SELECT {f} FROM business WHERE city=? AND {f}>0 ORDER BY {f}", (req.city,))]
        for shop in data.candidates:
            self.rows[shop.business_id] = reader.get_business(data.sampling_manifest.snapshot_id, shop.business_id)

    def percentile(self, field, value):
        values = self.ratings.get(field)
        if value and value > 0 and values:
            return round(100 * ((bisect_left(values, value) + bisect_right(values, value)) / 2) / len(values), 4)
        return None

    def value(self, key, who, field):
        row = self.rows[key]
        if field == "price":
            cost = row.get("avg_cost_cny")
            return min(1, self.target / cost) * 100 if cost and cost > 0 else None
        if field in QUALITY:
            return self.percentile(field, row.get(field))
        match = self.matches[key, who, field[1]]
        if match.evidence_refs and match.verdict != "UNKNOWN":
            return 100 if match.verdict == "PASS" else 0
        return None

    def check(self, key, group, formal):
        if key not in self.rows or (group is None and (self.active or (self.restricted and not self.quality_only))):
            self.keys[key] = (1, 0, 0, 0, key)
            return ""
        failures = sum(self.matches[key, who, p].verdict == "FAIL" for who, p in self.active)
        priority = int(bool(self.choice and not matches_cuisine(self.rows[key]["cuisine"], self.choice)))
        supported = {who for who, p in self.active if self.matches[key, who, p].verdict == "PASS"}
        insufficient = formal and (failures > 0 or supported != {who for who, p in self.active})
        if self.v2:
            parts = {f: self.percentile(f, self.rows[key].get(f)) for f in self.weights}
            q, combined = None, group
            if parts:
                q = fsum((v or 0) * self.weights[f] for f, v in parts.items()) / sum(self.weights.values())
                if group is not None:
                    combined = (60 * group + 40 * q) / 100
            self.details[key] = dict(quality_fields=parts, quality_score=q, composite_score=combined)
            note = score_note(failures, self.target, self.rows[key].get("avg_cost_cny"))
            if parts and group is not None:
                price = self.value(key, None, "price") if self.target else None
                cost = self.rows[key].get("avg_cost_cny")
                tie_cost = 0
                if formal and direct_reviews() and not insufficient:
                    tie_cost = cost if cost and cost > 0 else float("inf")
                self.keys[key] = (int(insufficient), -round(group, 10), priority, failures,
                                  -(price or 0), -round(combined, 10), tie_cost, key)
                return note
        scores = []
        for who, weights in self.specs:
            terms = [(weight, self.value(key, who, field)) for field, weight in weights.items()]
            if all(v is None for w, v in terms):
                break
            scores.append(fsum(w * (v or 0) for w, v in terms) / fsum(w for w, v in terms))
        score = None
        if len(scores) == len(self.specs):
            score = 0.5 * min(scores) + 0.5 * (fsum(scores) / len(scores))
        self.keys[key] = (int(insufficient), -(group or 0), priority, failures,
                          -round(score, 10) if score is not None else 1, key)
        if self.v2:
            return note
        text = "证据不足" if score is None else f"{score:.4f}"
        price = "。人均消费（未知）" if self.target and not self.rows[key].get("avg_cost_cny") else ""
        return price + f"。明确冲突 {failures} 项，同分参考分 {text}"
