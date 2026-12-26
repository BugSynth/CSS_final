"""Agent 2 candidate retrieval and repeatable evidence sampling."""
import hashlib
import json
import math
import sqlite3
from contextlib import closing

from backend.app.schemas.contracts import (
    CandidateRestaurant, EvidenceRecord, GroupRequest, RestaurantInsights, SamplingManifest,
)
from backend.app.services.dianping import DB


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def _distance(origin, snapshot_id, row):
    # The original coordinates have no published CRS. Only compare same-grid points.
    if origin is None or origin.coordinate_system != snapshot_id:
        return None
    lat, lng = row["latitude"], row["longitude"]
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    a, b = map(math.radians, (origin.latitude, lat))
    h = (math.sin((a - b) / 2) ** 2 + math.cos(a) * math.cos(b)
         * math.sin(math.radians(origin.longitude - lng) / 2) ** 2)
    return 12_742_000 * math.asin(math.sqrt(min(1, h)))


def review_ids(db, version, seed, key, limit):
    ids = db.execute("SELECT review_id FROM review WHERE business_id=?", (key,))
    return sorted((r[0] for r in ids), key=lambda i: (_digest(version, seed, key, i), i))[:limit]


def search_restaurants(request: GroupRequest, snapshot_id: str, *, seed: int = 0,
                       limit: int = 20, review_limit: int = 10, path=DB) -> RestaurantInsights:
    """Read one snapshot. Only return references to reviews, never their text."""
    if request.required_inputs() or request.pending_questions:
        raise ValueError(f"Unresolved request: {request.required_inputs() or ['pending_questions']}")
    if limit < 1 or review_limit < 1:
        raise ValueError("Sample limits must be positive")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        version, source = db.execute("SELECT snapshot_id,source_type FROM metadata").fetchone()
        if version != snapshot_id:
            raise ValueError("Snapshot version mismatch")
        pool, pending, ordered = eligible_pool(db, request, version, seed)
        return sample_pool(db, version, source, seed, pool, pending, ordered[:limit], limit, review_limit)


def eligible_pool(db, request, version, seed):
    """Filter once, before any sampling policy or review lookup."""
    pool, pending = {}, []
    rows = db.execute("""SELECT business_id,name,city,cuisine,avg_cost_cny,latitude,longitude
                         FROM business WHERE city=?""", (request.city,))
    for row in rows:
        key, cuisine = row["business_id"], row["cuisine"]
        if request.required_cuisines and not any(
            cuisine == option or (option == "火锅" and cuisine.endswith("火锅"))
            for option in request.required_cuisines
        ):
            continue
        cost = row["avg_cost_cny"]
        cost = cost if cost and cost > 0 else None
        distance = _distance(request.origin, version, row)
        bounds = ((cost, request.max_avg_cost_cny), (distance, request.max_distance_m))
        if any(cap is not None and value is not None and value > cap for value, cap in bounds):
            continue
        # No verified structured restriction evidence in the current snapshot.
        if (any(cap is not None and value is None for value, cap in bounds)
                or any(member.restrictions for member in request.members)):
            pending.append(key)
            continue
        pool[key] = CandidateRestaurant(
            business_id=key, city=row["city"], name=row["name"], cuisine=cuisine,
            avg_cost_cny=cost, distance_m=distance,
        )

    return pool, pending, sorted(pool, key=lambda k: (_digest(version, seed, k), k))


def sample_pool(db, version, source, seed, pool, pending, selected, limit, review_limit):
    """Materialize only selected shops and their deterministic review references."""
    manifest = SamplingManifest(
        snapshot_id=version, seed=seed, limit=limit, eligible_count=len(pool),
        selected_ids=selected, truncated=len(pool) > limit,
        pool_ref="sha256:" + _digest(version, sorted(pool)),
    )
    evidence = []
    for key in selected:
        def add(field, review_id=None):
            evidence.append(EvidenceRecord(
                evidence_id=f"{version}:{key}:{field}:{review_id or 0}",
                source_type=source, snapshot_id=version, business_id=key,
                field=field, review_id=review_id,
            ))

        for field in ("city", "cuisine", "avg_cost_cny"):
            if getattr(pool[key], field) is not None:
                add(field)
        if pool[key].distance_m is not None:
            add("latitude")
            add("longitude")
        for review_id in review_ids(db, version, seed, key, review_limit):
            add("content", review_id)

    return RestaurantInsights(sampling_manifest=manifest, candidates=[pool[k] for k in selected],
                              pending_ids=sorted(pending), evidence=evidence)
