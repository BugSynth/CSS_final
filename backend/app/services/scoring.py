"""Deterministic group ranking over the supplied sample, independent of the model."""
from collections import defaultdict
from math import fsum

from backend.app.schemas.contracts import (
    Decision, GroupRequest, MemberScore, RecommendationSet, RestaurantInsights,
)

VERSION = "equal-mean-min-v1"


def _constraints(request, shop):
    checks = {"city": "PASS" if shop.city == request.city else "FAIL"}
    if request.required_cuisines:
        hit = any(shop.cuisine == c or (c == "火锅" and shop.cuisine.endswith(c))
                  for c in request.required_cuisines)
        checks["required_cuisines"] = "PASS" if hit else "FAIL"
    for field, value, cap in (
        ("max_avg_cost_cny", shop.avg_cost_cny, request.max_avg_cost_cny),
        ("max_distance_m", shop.distance_m, request.max_distance_m),
    ):
        if cap is not None:
            checks[field] = "UNKNOWN" if value is None else ("PASS" if value <= cap else "FAIL")
    if any(member.restrictions for member in request.members):
        checks["restrictions"] = "UNKNOWN"
    return checks


def _member_score(member, key, matches, refs):
    # Scaling first keeps the sum finite even for very large, valid weights.
    scale = max(member.preferences.values())
    votes = {"PASS": [], "UNKNOWN": [], "FAIL": []}
    summary = []
    for preference, weight in member.preferences.items():
        if not weight:
            continue
        match = matches.get((key, member.member_id, preference))
        verdict = "UNKNOWN"
        if match and match.evidence_refs:
            verdict = match.verdict
            refs.update(match.evidence_refs)
        label = {"PASS": "支持", "FAIL": "冲突", "UNKNOWN": "未知"}[verdict]
        summary.append(f"{preference}（{label}）")
        votes[verdict].append(weight / scale)
    total = fsum(w for weights in votes.values() for w in weights)
    score = MemberScore(
        member_id=member.member_id,
        lower=100 * (fsum(votes["PASS"]) / total),
        upper=100 * (fsum(votes["PASS"] + votes["UNKNOWN"]) / total),
        coverage=fsum(votes["PASS"] + votes["FAIL"]) / total,
    )
    return score, "、".join(summary)


def score_restaurants(request: GroupRequest, insights: RestaurantInsights,
                      *, scoring_config_version: str = VERSION) -> RecommendationSet:
    if scoring_config_version != VERSION:
        raise ValueError("Unsupported scoring configuration")
    if request.required_inputs() or request.pending_questions:
        raise ValueError("Unresolved request")
    shops = {shop.business_id for shop in insights.candidates}
    pending_ids = set(insights.pending_ids)
    if shops & pending_ids or len(pending_ids) != len(insights.pending_ids):
        raise ValueError("Ambiguous pending IDs")
    owners, matches = {}, {}
    fields = defaultdict(set)
    for e in insights.evidence:
        if (e.evidence_id in owners or e.business_id not in shops
                or e.snapshot_id != insights.sampling_manifest.snapshot_id):
            raise ValueError("Invalid evidence identity")
        owners[e.evidence_id] = e.business_id
        if e.field in {"city", "cuisine", "avg_cost_cny", "latitude", "longitude"}:
            fields[e.business_id].add(e.evidence_id)
    review_ids = {e.evidence_id: e.review_id for e in insights.evidence if e.field == "content"}
    supported = set()
    for feature in insights.review_features:
        refs = feature.evidence_refs
        if (feature.business_id not in shops or any(
                owners.get(ref) != feature.business_id or not review_ids.get(ref) for ref in refs)):
            raise ValueError("Missing or cross-store aspect evidence")
        if feature.verdict != "UNKNOWN" and (
            feature.sample_size < 2 or len({review_ids[ref] for ref in refs}) < 2
        ):
            raise ValueError("Insufficient review evidence")
        supported.add((feature.business_id, feature.verdict, frozenset(refs)))
    for m in insights.matches:
        index = (m.business_id, m.member_id, m.preference)
        if index in matches or m.business_id not in shops:
            raise ValueError("Invalid or duplicate preference match")
        if any(owners.get(ref) != m.business_id for ref in m.evidence_refs):
            raise ValueError("Missing or cross-store evidence")
        if (m.verdict != "UNKNOWN" and any(r in review_ids for r in m.evidence_refs)
                and (m.business_id, m.verdict, frozenset(m.evidence_refs)) not in supported):
            raise ValueError("Unsupported review verdict")
        matches[index] = m

    result = RecommendationSet(scoring_config_version=VERSION, ranking=[], pending=[], rejected=[])
    for key in sorted(pending_ids):
        result.pending.append(Decision(business_id=key, constraints={"eligibility": "UNKNOWN"},
                                       reason="检索阶段缺少硬约束依据"))
    for shop in sorted(insights.candidates, key=lambda c: c.business_id):
        key = shop.business_id
        checks = _constraints(request, shop)
        refs = fields[key]
        decision = Decision(business_id=key, constraints=checks, reason="", evidence_refs=sorted(refs))
        failures = [field for field, status in checks.items() if status == "FAIL"]
        unknown = [field for field, status in checks.items() if status == "UNKNOWN"]
        if failures:
            decision.reason = "未满足硬约束 " + "、".join(failures)
            result.rejected.append(decision)
            continue
        if unknown:
            decision.reason = "硬约束待核实 " + "、".join(unknown)
            result.pending.append(decision)
            continue

        scores, reasons = [], []
        for member in request.members:
            if not member.preferences:
                continue
            score, summary = _member_score(member, key, matches, refs)
            scores.append(score)
            reasons.append(f"{member.member_id} {summary}，匹配区间 {score.lower:.2f}–"
                           f"{score.upper:.2f}，覆盖率 {score.coverage:.1%}")
        decision.scores = scores
        decision.evidence_refs = sorted(refs)
        uncovered = [s.member_id for s in scores if not s.coverage]
        if uncovered:
            decision.reason = "缺少偏好证据的成员为 " + "、".join(uncovered)
            result.pending.append(decision)
            continue
        if scores:
            low = [s.lower for s in scores]
            decision.group_score = (fsum(low) / len(low) + min(low)) / 2
            decision.reason = "。".join(reasons)
        else:
            decision.reason = "硬约束通过，全员未设置软偏好"
        result.ranking.append(decision)
    result.ranking.sort(key=lambda d: (-(d.group_score or 0), d.business_id))
    result.pending.sort(key=lambda d: d.business_id)
    return result
