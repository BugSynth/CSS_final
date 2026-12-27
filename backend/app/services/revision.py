"""A-side invalidation policy for B's scheduler. No model or storage access."""
from backend.app.schemas.contracts import GroupRequest


def plan_revision(before: GroupRequest, after: GroupRequest, *, snapshot_changed=False):
    """Compare actual fields, ignoring client-supplied changed_fields."""
    if after.required_inputs() or after.pending_questions:
        return {"action": "ask_user", "invalidated": ["ranking", "verification"],
                "reason": "需求未完整，暂停推荐"}
    keys = ("city", "origin", "max_distance_m", "max_avg_cost_cny", "required_cuisines")
    changes = [key for key in keys if getattr(before, key) != getattr(after, key)]
    if snapshot_changed:
        changes.append("snapshot_id")

    def scope(request):
        return sorted((m.member_id, sorted(m.restrictions), sorted(m.dislikes),
                       sorted(k for k, v in m.preferences.items() if v > 0)) for m in request.members)

    if scope(before) != scope(after):
        changes.append("members")
    if changes:
        return {"action": "restaurant", "invalidated": ["insights", "ranking", "verification"],
                "reason": "重新检索并匹配 " + ", ".join(changes)}
    return {"action": "recommendation", "invalidated": ["ranking", "verification"],
            "reason": "检索范围及有效偏好维度未变，复用洞察并复算"}
