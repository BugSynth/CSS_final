"""Deterministic, foreground search for both local and DSH sessions."""
import sqlite3
from collections import defaultdict
from contextlib import closing
from itertools import zip_longest

from pydantic import PrivateAttr

from backend.app.schemas.api import AgentInput

from backend.app.orchestration.allergy import allergies, preference_request
from backend.app.services.reviews import preference_weights
from backend.app.orchestration.criteria import VERSION, directed_votes, scoring_version
from backend.app.orchestration.criteria import meal_first, residual_weights, snack_category
from backend.app.orchestration.hybrid import quality_percentiles, residual_quality
from backend.app.orchestration.criteria import QUALITY, cuisines, direct_quiet, direct_reviews, exclusive, matches_cuisine
from backend.app.schemas.contracts import EvidenceRecord, Judgment, RestaurantInsights
from backend.app.services.reviews import analyze_reviews
from backend.app.services.search import eligible_pool, sample_pool

SOFT_LIMIT = 300
FULL_OPTIONS = 3


def stratify(ordered, pool, wanted):
    if not wanted:
        return ordered[:20], [], ordered[20:], []
    groups = [[k for k in ordered if matches_cuisine(pool[k].cuisine, c)] for c in wanted]
    focused = list(dict.fromkeys(k for row in zip_longest(*groups) for k in row if k is not None))
    selected = set(focused)
    others = [k for k in ordered if k not in selected]
    count = min(len(focused), max(10, 20 - len(others)))
    rest = 20 - count
    return focused[:count] + others[:rest], focused[count:], others[rest:], focused[:count]


def guard_quiet(data, db):
    for feature in data.review_features:
        if feature.aspect != "安静" or feature.verdict != "PASS":
            continue
        direct = 0
        for ref in feature.evidence_refs:
            row = db.execute("SELECT content FROM review WHERE business_id=? AND review_id=?",
                             (feature.business_id, int(ref.rsplit(":", 1)[1]))).fetchone()
            if row and direct_quiet(row[0]):
                direct += 1
        if direct < 2:
            feature.verdict = "UNKNOWN"
            for match in data.matches:
                if match.business_id == feature.business_id and match.preference == "安静":
                    match.verdict = "UNKNOWN"


def quality_refs(db, snapshot, source, rows):
    columns = {r[1] for r in db.execute("PRAGMA table_info(business)")}
    fields = [f for f in QUALITY if f in columns]
    if not fields:
        return
    query = f"SELECT {','.join(fields)} FROM business WHERE business_id=?"
    for key, row in rows.items():
        values = db.execute(query, (key,)).fetchone()
        for field in fields:
            if values[field] and values[field] > 0:
                row["evidence"].append(EvidenceRecord(evidence_id=f"{snapshot}:{key}:{field}:0",
                    source_type=source, snapshot_id=snapshot, business_id=key, field=field))


def fit(request, matches):
    """Calculate support from evidence alone, without using the quality tie-breaker."""
    verdicts = {pair: value for _, pair, value in directed_votes(request, matches)}
    complete = True
    for m in request.members:
        if not (m.preferences or m.dislikes):
            continue
        votes = {verdicts.get((m.member_id, p), "UNKNOWN") for p, w in preference_weights(m).items() if w}
        if "FAIL" in votes or "PASS" not in votes:
            return "insufficient"
        complete &= "UNKNOWN" not in votes
    return "full" if complete else "partial"


class SessionSearch:
    def __init__(self, request, snapshot, path, seed=0, *, cache=None):
        self.cache = cache
        self.expand_shop = None
        self.options = FULL_OPTIONS if scoring_version() == VERSION else 1
        self.reused, self.analyzed = set(), set()
        if request.required_inputs() or request.pending_questions:
            raise ValueError("Unresolved requirement")
        self.request = preference_request(request)
        self.snapshot, self.path, self.seed = snapshot, path, seed
        self.allergy = bool(allergies(request))
        self.wanted = cuisines(request)
        self.conflict = exclusive(request)
        # With opposite sole cuisine wishes no larger sample can yield a full match.
        likes = {p for m in request.members if not m.dislikes and len(m.preferences) == 1
                 for p in m.preferences if p in self.wanted}
        self.opposed = likes & {p for m in request.members if not m.preferences and len(m.dislikes) == 1
                                for p in m.dislikes}

    def connect(self):
        db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN")
            version, self.source = db.execute("SELECT snapshot_id,source_type FROM metadata").fetchone()
            if version != self.snapshot:
                raise ValueError("Snapshot version mismatch")
            return db
        except Exception:
            db.close()
            raise

    def sample(self, db, keys, reviews):
        return sample_pool(db, self.snapshot, self.source, self.seed, self.pool, [], keys,
                           max(1, len(keys)), reviews)

    def first(self):
        with closing(self.connect()) as db:
            self.pool, self.pending, filtered, ordered = eligible_pool(db, self.request, self.snapshot, self.seed)
            if direct_reviews() and not self.allergy and meal_first(self.request):
                # Stable partition: preserve the seeded order inside both pools.
                ordered.sort(key=lambda k: snack_category(self.pool[k].cuisine))
            first, self.focus, self.general, self.refresh = stratify(ordered, self.pool, self.wanted)
            if not self.wanted:
                self.refresh = first
            sample = self.sample(db, first, 10)
            sample.pending_ids = sorted(self.pending)
            sample.filtered = filtered
            return sample

    def extra_candidates(self, db, support):
        """Reserve up to three quality and two value checks before an early stop."""
        if (not direct_reviews() or self.allergy or len(self.wanted) != 1 or
                self.conflict or self.opposed or len(support) >= SOFT_LIMIT):
            return []
        full = [k for k, state in support.items() if state == "full"]
        rest = [k for k in self.focus if k not in support]
        if len(full) < FULL_OPTIONS or not rest:
            return []
        weights = residual_weights((m.member_id, p) for m in self.request.members
                                   for p, w in preference_weights(m).items() if w)
        if not weights:
            return []
        values = quality_percentiles(db, self.request.city, set(full + rest))
        quality = {k: residual_quality(row, weights) for k, row in values.items()}

        def cost(k):
            return self.pool[k].avg_cost_cny or float("inf")

        # These bounds only choose which reviews to read. Final scoring and
        # verification see the same raw fields as for the original sample.
        best = min(full, key=lambda k: (-quality[k], cost(k), k))
        peers = [k for k in rest if self.pool[k].avg_cost_cny and cost(k) <= cost(best)]
        better = [k for k in peers if quality[k] > quality[best] or
                  (quality[k] == quality[best] and cost(k) < cost(best))]
        better.sort(key=lambda k: (-quality[k], cost(k), k))
        extra = better[:3]
        anchor = extra[0] if extra else best
        # Use the same bounds as the cheaper alternative in diningChoices.
        cheaper = [k for k in peers if k not in extra and cost(k) <= cost(anchor) - 10
                   and quality[k] >= quality[anchor] - 20
                   and self.pool[k].cuisine == self.pool[anchor].cuisine]
        if cheaper and self.pool[anchor].avg_cost_cny:
            extra.append(min(cheaper, key=lambda k: (-quality[k], cost(k), k)))
            lowest = min(cheaper, key=lambda k: (cost(k), -quality[k], k))
            if lowest not in extra:
                extra.append(lowest)
        return extra[:SOFT_LIMIT-len(support)]

    def finish(self, sample):
        # Fixed cycles still recheck the ordered eligible pool before using a full hit.
        if self.cache and self.cache.same_pool(sample, self.pool):
            self.reused.update(self.cache.shops)
            return self.cache.whole.model_copy(deep=True)
        # Keep exactly one evidence set per shop. A refresh replaces the 10-review pass.
        selected, rows, support = {}, {}, {}
        def accept(batch, db, initial=False):
            hits = self.cache.select(batch) if self.cache else {}
            missing = [s for s in batch.candidates if s.business_id not in hits]
            for shop in batch.candidates:
                key = shop.business_id
                selected[key] = shop
                rows[key] = hits[key] if key in hits else defaultdict(list)
            self.reused.update(hits)
            if missing:
                self.analyzed.update(s.business_id for s in missing)
                if hits:
                    ids = [s.business_id for s in missing]
                    manifest = batch.sampling_manifest.model_copy(update={
                        "selected_ids": ids, "limit": len(ids),
                        "truncated": batch.sampling_manifest.eligible_count > len(ids)})
                    subset = RestaurantInsights(sampling_manifest=manifest, candidates=missing,
                                                evidence=[e for e in batch.evidence if e.business_id not in hits])
                else:
                    subset = batch
                data = analyze_reviews(self.request, subset, path=self.path,
                                       expand_to=50 if initial else None, direct=direct_reviews())
                if not direct_reviews():
                    guard_quiet(data, db)
                for field in ("matches", "review_features", "evidence"):
                    for item in getattr(data, field):
                        rows[item.business_id][field].append(item)
            for shop in batch.candidates:
                key = shop.business_id
                support[key] = fit(self.request, rows[key]["matches"])

        def enough():
            if self.allergy or not self.pool:
                return True
            if self.opposed:
                return all({matches_cuisine(shop.cuisine, p) for shop in selected.values()} == {True, False}
                           for p in self.opposed)
            if self.conflict:
                return all(any(matches_cuisine(shop.cuisine, c) for shop in selected.values())
                           for c in self.conflict)
            full = sum(status == "full" for status in support.values())
            return full >= self.options or (len(selected) >= SOFT_LIMIT and
                                            (full > 0 or "partial" in support.values()))

        with closing(self.connect()) as db:
            accept(sample, db, True)
            # Once we have a full match, spend the extra search on alternatives.
            # Keep the evidence for that match stable instead of resampling it.
            if not enough() and self.refresh and (self.options == 1 or "full" not in support.values()):
                accept(self.sample(db, self.refresh, 50), db)
            for focused, keys in ((True, self.focus), (False, self.general)):
                # A non-target cuisine cannot improve a conflict-free partial result
                # once all target cuisines have been examined.
                if not focused and self.wanted:
                    if "partial" in support.values() or "full" in support.values():
                        break
                    # No remaining restaurant could satisfy even one preference of this member.
                    if any(m.preferences and all(p in self.wanted for p, w in preference_weights(m).items() if w)
                           for m in self.request.members):
                        break
                offset = 0
                while offset < len(keys) and not enough():
                    # The target cuisine may run out mid-batch. Evaluate at exactly 300.
                    gap = SOFT_LIMIT - len(selected)
                    step = min(20, gap) if gap > 0 else 20
                    accept(self.sample(db, keys[offset:offset+step], 50), db)
                    offset += step
            challengers = self.extra_candidates(db, support)
            if challengers:
                accept(self.sample(db, challengers, 50), db)
            if self.expand_shop in selected:
                # Replace one shop with a larger deterministic prefix before recomputing quality.
                key = self.expand_shop
                self.reused.discard(key)
                accept(self.sample(db, [key], 100), db)
            quality_refs(db, self.snapshot, self.source, rows)
        size = max(20, len(selected))
        manifest = sample.sampling_manifest.model_copy(update={
            "limit": size, "selected_ids": list(selected), "truncated": len(self.pool) > size})
        combined = {field: [item for key in selected for item in rows[key][field]]
                    for field in ("matches", "review_features", "evidence")}
        return RestaurantInsights(sampling_manifest=manifest, candidates=list(selected.values()),
                                  pending_ids=sample.pending_ids, filtered=sample.filtered, **combined)


class ScheduledInput(AgentInput):
    # Internal only. HTTP callers cannot supply or select cached results.
    _handoff: Judgment | None = PrivateAttr(default=None)
    _search: SessionSearch | None = PrivateAttr(default=None)


def search_for(body, path):
    if isinstance(body, ScheduledInput) and body._search is not None:
        return body._search
    return SessionSearch(body.request, body.context.snapshot_id, path)
