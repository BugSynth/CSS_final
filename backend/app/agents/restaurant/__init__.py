"""Local Agent 2 entry point for the scheduler."""
import sqlite3

from backend.app.schemas.contracts import AgentResult, GroupRequest, RestaurantInsights, TaskContext
from backend.app.services.dianping import DB
from backend.app.services.reviews import analyze_reviews
from backend.app.services.search import search_restaurants


def run(context: TaskContext, request: GroupRequest, *, path=DB, seed=0, limit=20,
        review_limit=None, expand_to=None) -> AgentResult[RestaurantInsights]:
    result = AgentResult[RestaurantInsights]
    meta = context.model_dump(exclude={"session_id", "snapshot_id"})
    meta["agent_name"] = "restaurant"
    missing = request.required_inputs()
    if missing or request.pending_questions:
        return result(**meta, success=False, errors=["需求待补充"], missing_fields=missing,
                      next_actions=["ask_user"])
    # Explicit review_limit retains the fixed-size experiment protocol.
    if review_limit is None:
        review_limit = 10
        if expand_to is None:
            expand_to = 50
    try:
        if expand_to is not None and expand_to < review_limit:
            raise ValueError("Expansion cap below initial sample")
        selected = search_restaurants(request, context.snapshot_id, path=path, seed=seed,
                                      limit=limit, review_limit=review_limit)
        data = analyze_reviews(request, selected, path=path, expand_to=expand_to)
    except (ValueError, sqlite3.Error) as exc:
        return result(**meta, success=False, errors=[str(exc)], next_actions=["unresolved"])
    return result(**meta, success=True, data=data, evidence_refs=[e.evidence_id for e in data.evidence],
                  next_actions=["recommendation"] if data.candidates or data.filtered else ["unresolved"])
