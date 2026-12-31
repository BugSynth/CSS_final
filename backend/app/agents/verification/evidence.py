"""Rebuild factual inputs from the read-only snapshot, using the shared vocabulary."""
from collections import defaultdict
from math import asin, cos, isclose, radians, sin, sqrt

from backend.app.orchestration.criteria import QUALITY, direct_quiet
from backend.app.services.reviews import _ALIASES, _CUISINES, _signals

FIELDS = {"city", "cuisine", "avg_cost_cny", "latitude", "longitude"}
TAGS = {"atmosphere", "special", "dishes"}


def category_hit(cuisine, requested):
    # Independent of retrieval and scoring, including category aliases.
    return (requested == cuisine or {requested, cuisine} == {"日料", "日本料理"}
            or requested == "火锅" and cuisine.endswith("火锅"))


def distance(origin, version, row):
    lat, lon = row.get("latitude"), row.get("longitude")
    if not origin or origin.coordinate_system != version or lat is None or lon is None:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    a, b = radians(origin.latitude), radians(lat)
    arc = sin((a - b) / 2) ** 2 + cos(a) * cos(b) * sin(radians(origin.longitude - lon) / 2) ** 2
    return 2 * 6371000 * asin(sqrt(min(1, arc)))


def audit_evidence(request, data, provider, issue, *, hybrid=False):
    version = data.sampling_manifest.snapshot_id
    shops = {c.business_id: c for c in data.candidates}
    rows, records = {}, {}
    samples = defaultdict(dict)
    quality = set(QUALITY) if hybrid else set()
    fields = defaultdict(set)
    for key, shop in shops.items():
        row = provider.get_business(version, key)
        if not row or row["business_id"] != key:
            issue("business_id", key, key, "missing")
            continue
        rows[key] = row
        price = row["avg_cost_cny"]
        values = {f: row[f].strip() for f in ("name", "city", "cuisine")}
        values["avg_cost_cny"] = price if price and price > 0 else None
        values["distance_m"] = distance(request.origin, version, row)
        for field, expected in values.items():
            actual = getattr(shop, field)
            if expected != actual and not (field == "distance_m" and actual is not None
                    and expected is not None and isclose(actual, expected, rel_tol=0, abs_tol=1e-6)):
                issue(field, key, expected, actual)

    for e in data.evidence:
        key, ref = e.business_id, e.evidence_id
        source = "dianping_snapshot" if version == "dianping-cn-v1" else "synthetic"
        canonical = f"{version}:{key}:{e.field}:{e.review_id or 0}"
        if key not in rows or ref in records or ref != canonical or e.source_type != source:
            issue("evidence_id", key, canonical + " (unique, same snapshot)", ref, [ref])
        records[ref] = e
        if e.field == "content" and e.review_id is not None:
            review = provider.get_review(version, e.review_id)
            if not review or review["business_id"] != key or review["review_id"] != e.review_id:
                issue("review.business_id", key, key, review["business_id"] if review else "missing", [ref])
            elif not review["content"].strip():
                issue("review.content", key, "nonempty", "empty", [ref])
            else:
                samples[key][ref] = review
        elif e.review_id is not None or e.field not in FIELDS | TAGS | quality or rows.get(key, {}).get(e.field) is None:
            issue("evidence.field", key, "existing snapshot field", e.field, [ref])
        elif e.field in FIELDS | quality:
            fields[key].add(e.field)
    features = {}
    for f in data.review_features:
        index = (f.business_id, f.aspect)
        if index in features or f.business_id not in rows:
            issue("review_features", f.business_id, "unique shop aspect", f.aspect, f.evidence_refs)
        features[index] = f
    expected = {}
    for key, shop in shops.items():
        needed = {"city", "cuisine"}
        needed.update(f for f in quality if (rows.get(key, {}).get(f) or 0) > 0)
        if shop.avg_cost_cny is not None:
            needed.add("avg_cost_cny")
        if shop.distance_m is not None:
            needed.update(("latitude", "longitude"))
        if fields[key] != needed:
            issue("business.evidence", key, sorted(needed), sorted(fields[key]))
        seen = set()
        aspects = defaultdict(dict)
        for ref, review in samples[key].items():
            content = "".join(review["content"].split())
            if content in seen:
                continue
            seen.add(content)
            for aspect, sign in _signals(review["content"]):
                aspects[aspect].setdefault(ref, set()).add(sign)
        for aspect, hits in aspects.items():
            signs = set().union(*hits.values())
            verdict = "UNKNOWN"
            if len(hits) >= 2 and len(signs) == 1:
                verdict = "PASS" if True in signs else "FAIL"
            if hybrid and aspect == "安静" and verdict == "PASS":
                if sum(direct_quiet(samples[key][r]["content"]) for r in hits) < 2:
                    verdict = "UNKNOWN"
            times = [samples[key][r]["time_ms"] for r in hits if (samples[key][r]["time_ms"] or 0) > 0]
            expected[key, aspect] = (verdict, set(hits))
            f = features.pop((key, aspect), None)
            if not f or (f.verdict, f.sample_size, f.start_ms, f.end_ms, sorted(f.evidence_refs)) != (
                    verdict, len(hits), min(times, default=None), max(times, default=None), sorted(hits)):
                issue("review_features." + aspect, key, (verdict, len(hits)),
                      (f.verdict, f.sample_size) if f else "missing", f.evidence_refs if f else list(hits))
    for (key, aspect), f in features.items():
        issue("review_features." + aspect, key, "supported aspect", "unsupported", f.evidence_refs)

    matches = {}
    interests = {(m.member_id, pref) for m in request.members for pref in set(m.preferences).union(m.dislikes)}
    for m in data.matches:
        key, pref = m.business_id, m.preference
        index = (key, m.member_id, pref)
        if key not in rows or index in matches or (m.member_id, pref) not in interests:
            issue("matches", key, "unique requested preference", index, m.evidence_refs)
            continue
        matches[index] = m
        cuisine = shops[key].cuisine
        want = expected.get((key, _ALIASES.get(pref, pref)))
        if want is None:
            want = ("UNKNOWN", set())
            if cuisine not in {"", "未知", "其他", "其它"} and (pref in _CUISINES or pref == cuisine):
                hit = category_hit(cuisine, pref)
                want = ("PASS" if hit else "FAIL", {f"{version}:{key}:cuisine:0"})
            for field in ("atmosphere", "special", "dishes"):
                ref = f"{version}:{key}:{field}:0"
                if ref in records and pref not in _CUISINES:
                    for item in (rows[key].get(field) or "").strip("{}").split(","):
                        label, _, count = item.strip().rpartition("=")
                        if label == pref and count.isdecimal() and int(count) >= 2:
                            want = ("PASS", {ref})
        if ((m.verdict, sorted(m.evidence_refs)) != (want[0], sorted(want[1]))
                or any(ref not in records for ref in m.evidence_refs)):
            issue("matches." + pref, key, (want[0], sorted(want[1])),
                  (m.verdict, m.evidence_refs), m.evidence_refs)
    for key in shops:
        for member, pref in sorted(interests):
            if (key, member, pref) not in matches:
                issue("matches." + pref, key, member, "missing")
    return matches
