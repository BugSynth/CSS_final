"""Session-local reuse of immutable, audited evidence. No global result cache."""
import hashlib
from collections import defaultdict
from pathlib import Path

from backend.app.orchestration.criteria import QUALITY, direct_reviews, meal_first, scoring_version
from backend.app.schemas.api import AnalysisReuse


def snapshot_revision(path):
    """Local invalidation guard for replacement or in-place updates, including WAL."""
    path = Path(path).resolve()
    parts = [str(path)]
    for file in (path, Path(str(path) + "-wal")):
        try:
            st = file.stat()
        except OSError:
            if file == path:
                return None
            continue
        parts.append((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns))
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def dependency_key(req):
    # Weight magnitudes do not affect sampling or evidence. Crossing zero does.
    members = [(m.member_id, [(p, w > 0) for p, w in m.preferences.items()],
                m.restrictions, m.dislikes) for m in req.members]
    return req.city, req.origin, req.max_distance_m, req.required_cuisines, members, meal_first(req)


def plan_reuse(previous, view):
    if (not previous or previous.status not in ("completed", "waiting")
            or not previous.verification or previous.verification.verdict != "PASS"
            or not previous.insights or not previous.recommendation
            or previous.scoring_config_version != scoring_version()
            or any(hasattr(f, "positive") != direct_reviews() for f in previous.insights.review_features)
            or not view.snapshot_revision or previous.snapshot_revision != view.snapshot_revision
            or previous.snapshot_id != view.snapshot_id or previous.insights.sampling_manifest.seed != 0
            or dependency_key(previous.request) != dependency_key(view.request)):
        return None
    changed_cap = previous.request.max_avg_cost_cny != view.request.max_avg_cost_cny
    if changed_cap or view.strategy == "fixed":
        return AnalysisReuse(scope="resample", source_run_id=previous.run_id)
    tasks = [e.task_id for e in previous.events if e.sender == "restaurant"
             and e.disposition == "accepted" and e.result_ref == "insights"]
    if not tasks and previous.reuse:
        tasks = previous.reuse.retained_task_ids
    return AnalysisReuse(scope="insights", source_run_id=previous.run_id,
                         retained_task_ids=tasks[-1:],
                         reused_ids=previous.insights.sampling_manifest.selected_ids)


class ShopCache:
    """Index per-shop analysis only. Rebuild the pool, sampling manifest and quality refs."""
    def __init__(self, insights, exclude=(), *, unchanged=False):
        self.whole = insights if unchanged and not exclude else None
        self.shops = {s.business_id: s for s in insights.candidates if s.business_id not in exclude}
        self.rows = defaultdict(lambda: defaultdict(list))
        for field in ("matches", "review_features", "evidence"):
            for value in getattr(insights, field):
                if value.business_id not in self.shops:
                    continue
                if field == "evidence" and value.field in QUALITY:
                    continue
                self.rows[value.business_id][field].append(value)

    def same_pool(self, first, pool):
        if self.whole is None:
            return False
        old, new = self.whole.sampling_manifest, first.sampling_manifest
        return (old.snapshot_id == new.snapshot_id and old.seed == new.seed
                and old.pool_ref == new.pool_ref and old.eligible_count == new.eligible_count
                and old.selected_ids[:len(new.selected_ids)] == new.selected_ids
                and self.whole.pending_ids == first.pending_ids
                and self.whole.filtered == first.filtered
                and all(pool.get(k) == shop for k, shop in self.shops.items()))

    def select(self, batch):
        current = defaultdict(list)
        for ref in batch.evidence:
            current[ref.business_id].append(ref)
        hits = {}
        for shop in batch.candidates:
            key = shop.business_id
            if self.shops.get(key) != shop:
                continue
            row = self.rows[key]
            # Tag references were derived by analysis, not present in a fresh sample.
            original = [ref for ref in row["evidence"] if ref.field not in ("atmosphere", "special", "dishes")]
            if original == current[key]:
                hits[key] = row
        return hits
