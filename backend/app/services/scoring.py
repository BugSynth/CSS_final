"""Deterministic group ranking over the supplied sample, independent of the model."""
from collections import defaultdict
from math import fsum

from backend.app.services.constraints import constraints
from backend.app.services.reviews import preference_weights, review_aspect

from backend.app.schemas.contracts import (
    Decision, GroupRequest, MemberScore, RecommendationSet, RestaurantInsights,
)

VERSION = "equal-mean-min-v1"


def _describe(fields):
    labels = {"city": "所在城市", "required_cuisines": "必选菜系",
              "max_avg_cost_cny": "人均消费上限", "max_distance_m": "距离上限"}
    return "、".join(labels.get(f, f.removeprefix("restrictions/").replace("/", " ")) for f in fields)


def _member_score(member, shop, target, matches, refs):
    weights = preference_weights(member)
    scale = max([*weights.values(), 1.0] if target else weights.values())
    total, earned, unknown, known = [], [], [], []
    summary = []
    for preference, weight in weights.items():
        if not weight:
            continue
        weight /= scale
        total.append(weight)
        match = matches.get((shop.business_id, member.member_id, preference))
        verdict = "UNKNOWN"
        if match and match.evidence_refs:
            verdict = match.verdict
            refs.update(match.evidence_refs)
        if preference in member.dislikes:
            preference = "不喜欢" + preference
            verdict = {"PASS": "FAIL", "FAIL": "PASS", "UNKNOWN": "UNKNOWN"}[verdict]
        label = {"PASS": "支持", "FAIL": "冲突", "UNKNOWN": "未知"}[verdict]
        summary.append(f"{preference}（{label}）")
        (unknown if verdict == "UNKNOWN" else known).append(weight)
        if verdict == "PASS":
            earned.append(weight)
    if target is not None:
        weight = 1.0 / scale
        total.append(weight)
        if shop.avg_cost_cny is None:
            unknown.append(weight)
            summary.append("人均消费（未知）")
        else:
            ratio = min(1.0, target / shop.avg_cost_cny)
            earned.append(weight * ratio)
            known.append(weight)
            summary.append(f"期望预算（{ratio:.1%}）")
    denominator = fsum(total)
    score = MemberScore(
        member_id=member.member_id,
        lower=100 * (fsum(earned) / denominator),
        upper=100 * (fsum(earned + unknown) / denominator),
        coverage=fsum(known) / denominator,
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
    supported = {}
    ref_fields = {e.evidence_id: e.field for e in insights.evidence}
    if len(set(review_ids.values())) != len(review_ids) or None in review_ids.values():
        raise ValueError("Duplicate or missing review identity")
    for feature in insights.review_features:
        refs = feature.evidence_refs
        if (feature.business_id not in shops or any(
                owners.get(ref) != feature.business_id or not review_ids.get(ref) for ref in refs)):
            raise ValueError("Missing or cross-store aspect evidence")
        if feature.verdict != "UNKNOWN" and (
            feature.sample_size < 2 or len({review_ids[ref] for ref in refs}) < 2
        ):
            raise ValueError("Insufficient review evidence")
        identity = (feature.business_id, feature.aspect)
        if identity in supported or feature.sample_size != len(set(refs)) or len(set(refs)) != len(refs):
            raise ValueError("Ambiguous aspect evidence")
        supported[identity] = (feature.verdict, frozenset(refs))
    for m in insights.matches:
        index = (m.business_id, m.member_id, m.preference)
        if index in matches or m.business_id not in shops:
            raise ValueError("Invalid or duplicate preference match")
        if any(owners.get(ref) != m.business_id for ref in m.evidence_refs):
            raise ValueError("Missing or cross-store evidence")
        if m.verdict != "UNKNOWN" and m.evidence_refs:
            aspect = review_aspect(m.preference)
            if aspect:
                if supported.get((m.business_id, aspect)) != (m.verdict, frozenset(m.evidence_refs)):
                    raise ValueError(f"Unsupported review verdict: {m.business_id}/{aspect}")
            elif any(ref_fields[r] not in {"cuisine", "atmosphere", "special", "dishes"}
                     for r in m.evidence_refs):
                raise ValueError("Unrelated preference evidence")
        matches[index] = m

    result = RecommendationSet(scoring_config_version=VERSION, ranking=[], pending=[], rejected=[])
    filtered = {s.business_id for s in insights.filtered}
    if filtered & shops or len(filtered) != len(insights.filtered):
        raise ValueError("Ambiguous filtered IDs")
    for key in sorted(pending_ids - filtered):
        result.pending.append(Decision(business_id=key, constraints={"eligibility": "UNKNOWN"},
                                       reason="检索阶段缺少硬约束依据"))
    for shop in sorted(insights.candidates + insights.filtered, key=lambda c: c.business_id):
        key = shop.business_id
        checks = constraints(request, shop)
        refs = fields[key]
        decision = Decision(business_id=key, constraints=checks, reason="", evidence_refs=sorted(refs))
        failures = [field for field, status in checks.items() if status == "FAIL"]
        unknown = [field for field, status in checks.items() if status == "UNKNOWN"]
        if failures:
            decision.reason = "未满足硬约束 " + _describe(failures)
            result.rejected.append(decision)
            continue
        if unknown:
            decision.reason = "硬约束待核实 " + _describe(unknown)
            result.pending.append(decision)
            continue

        if key in filtered:
            decision.reason = "条件变化，需重新检索并采集评论"
            result.pending.append(decision)
            continue
        scores, reasons = [], []
        for member in request.members:
            if not (member.preferences or member.dislikes or request.target_avg_cost_cny):
                continue
            score, summary = _member_score(member, shop, request.target_avg_cost_cny, matches, refs)
            scores.append(score)
            reasons.append(f"{member.member_id} {summary}，匹配区间 {score.lower:.2f}–"
                           f"{score.upper:.2f}，覆盖率 {score.coverage:.1%}")
        decision.scores = scores
        decision.evidence_refs = sorted(refs)
        uncovered = [s.member_id for s in scores if not s.coverage]
        if uncovered:
            decision.reason = "缺少偏好证据的成员为 " + "、".join(uncovered) + "。" + "。".join(reasons)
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
