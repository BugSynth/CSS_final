"""Local Agent 3 entry point."""
from backend.app.schemas.contracts import (
    AgentResult, GroupRequest, RecommendationSet, RestaurantInsights, TaskContext,
)
from backend.app.services.scoring import VERSION, score_restaurants


def run(context: TaskContext, request: GroupRequest, insights: RestaurantInsights,
        *, scoring_config_version: str = VERSION) -> AgentResult[RecommendationSet]:
    result = AgentResult[RecommendationSet]
    meta = context.model_dump(exclude={"session_id", "snapshot_id"})
    meta["agent_name"] = "recommendation"
    missing = request.required_inputs()
    if missing or request.pending_questions:
        return result(**meta, success=False, errors=["需求待补充"], missing_fields=missing,
                      next_actions=["ask_user"])
    if context.snapshot_id != insights.sampling_manifest.snapshot_id:
        return result(**meta, success=False, errors=["快照版本不一致"], next_actions=["restaurant"])
    if scoring_config_version != VERSION:
        return result(**meta, success=False, errors=["评分配置版本不支持"], next_actions=["unresolved"])
    try:
        data = score_restaurants(request, insights, scoring_config_version=scoring_config_version)
    except ValueError as exc:
        return result(**meta, success=False, errors=[str(exc)], next_actions=["restaurant"])
    refs = {ref for group in (data.ranking, data.pending, data.rejected)
            for item in group for ref in item.evidence_refs}
    return result(**meta, success=True, data=data, evidence_refs=sorted(refs),
                  next_actions=["verification"])
