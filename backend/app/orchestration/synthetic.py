"""Fixed day-two responses. No database, network or model calls."""

import json
from pathlib import Path

from fastapi import HTTPException

from backend.app.orchestration.routing import after_request, after_verification
from backend.app.schemas.api import AgentInput, AgentOutput
from backend.app.schemas.contracts import (
    Decision, EvidenceRecord, GroupRequest, RecommendationSet, RestaurantInsights,
    Role, VerificationReport,
)

FIXTURES = Path(__file__).resolve().parents[2] / "tests/fixtures"
SAMPLE = json.loads((FIXTURES / "day1.json").read_text(encoding="utf8"))
HTTP = json.loads((FIXTURES / "day2.json").read_text(encoding="utf8"))
CASES = {case["id"]: case for case in SAMPLE["cases"]}
OUTPUTS = SAMPLE["outputs"]
SNAPSHOT = SAMPLE["snapshot_id"]
SCORING = OUTPUTS["recommendation"]["scoring_config_version"]
REQUIRED = {
    "requirement": ("message",),
    "restaurant": ("request",),
    "recommendation": ("request", "insights"),
    "verification": ("request", "insights", "recommendation"),
}


def requirement(message: str, previous: GroupRequest | None) -> GroupRequest:
    if previous is None:
        if message in ("missing_origin", CASES["missing_origin"]["request"]["original_text"]):
            return GroupRequest(**CASES["missing_origin"]["request"])
        if message in ("normal", "cross_store", CASES["normal"]["request"]["original_text"]):
            return GroupRequest(**CASES["normal"]["request"])
        raise HTTPException(422, "请选择 normal、missing_origin、cross_store 或样例原文")

    if previous == GroupRequest(**CASES["missing_origin"]["request"]):
        if message not in ("origin", HTTP["origin"]["message"]):
            raise HTTPException(422, "请使用样例起点回复：从人民广场出发")
        change = {**CASES["missing_origin"]["reply"], "pending_questions": [], "changed_fields": ["origin"]}
    elif previous == GroupRequest(**CASES["normal"]["request"]) and message in (
        "budget_change", HTTP["budget"]["message"], "120", "120元"
    ):
        change = CASES["budget_change"]["reply"]
    else:
        raise HTTPException(422, "当前样例仅支持将人均上限从80元改为120元")
    return GroupRequest.model_validate({**previous.model_dump(), **change})


def scenario(request: GroupRequest) -> str:
    """Accept only the structured inputs covered by the fixed examples."""
    if request.max_distance_m is not None:
        case = "missing_origin"
        expected = {**CASES[case]["request"], **CASES[case]["reply"], "pending_questions": []}
    else:
        case = "budget_change" if request.max_avg_cost_cny == 120 else "normal"
        expected = {**CASES["normal"]["request"], **CASES[case].get("reply", {})}
    ignore = {"original_text", "changed_fields"}
    if request.model_dump(exclude=ignore) != GroupRequest(**expected).model_dump(exclude=ignore):
        raise HTTPException(422, "需求不匹配已提供的合成样例")
    return case


def insights_for(case: str) -> RestaurantInsights:
    data = RestaurantInsights(**OUTPUTS["restaurant"])
    if case == "normal":
        return data
    data.sampling_manifest.pool_ref = case
    if case == "missing_origin":
        data.candidates[0].distance_m = HTTP["distance_m"]["s80"]
        data.review_features.clear()
        data.matches.clear()
        data.evidence = [EvidenceRecord(evidence_id="distance80", field="distance_m",
                         business_id="s80", source_type="synthetic", snapshot_id=SNAPSHOT)]
        return data

    data.sampling_manifest.selected_ids.append("s100")
    data.sampling_manifest.eligible_count += 1
    shop = next(b for b in SAMPLE["businesses"] if b["business_id"] == "s100")
    extra = {**data.model_dump(), "candidates": [*data.candidates, shop]}
    extra["evidence"].extend(
        dict(evidence_id=key, field=field, business_id="s100", source_type="synthetic",
             snapshot_id=SNAPSHOT, review_id=review)
        for key, field, review in (("price100", "avg_cost_cny", None),
                                   ("cuisine100", "cuisine", None), ("r4", "content", 4))
    )
    extra["review_features"].append(dict(business_id="s100", aspect="安静", sample_size=1,
                                         verdict="FAIL", evidence_refs=["r4"]))
    for member, preference, ref in (("甲", "本帮菜", "cuisine100"), ("乙", "安静", "r4")):
        extra["matches"].append(dict(business_id="s100", member_id=member, preference=preference,
                                     verdict="FAIL", evidence_refs=[ref]))
    return RestaurantInsights(**extra)


def ranking_for(case: str) -> RecommendationSet:
    data = RecommendationSet(**OUTPUTS["recommendation"])
    if case == "budget_change":
        data.ranking[0].reason = "人均80元在预算内。菜系和安静环境符合两位成员的偏好。"
        data.ranking.append(Decision(**HTTP["added_decision"]))
        data.rejected.clear()
    elif case == "missing_origin":
        distances = HTTP["distance_m"]
        for row, verdict in ((data.ranking, "PASS"), (data.pending, "UNKNOWN"), (data.rejected, "FAIL")):
            shop = row[0].business_id
            distance = distances[shop]
            row[0] = Decision(business_id=shop, constraints={"max_distance_m": verdict},
                              reason=f"合成直线距离{distance}米" if distance is not None else "距离未知",
                              evidence_refs=["distance80"] if verdict == "PASS" else [])
    return data


def verify(case: str, insights: RestaurantInsights, result: RecommendationSet) -> VerificationReport:
    # Only attest to the supplied examples. Independent rescoring is scheduled for day 5.
    bad = CASES["cross_store"]["inject"]
    if any(e.business_id == bad["business_id"] and e.review_id == bad["review_id"]
           for e in insights.evidence):
        return VerificationReport(**OUTPUTS["cross_store_report"])
    if insights != insights_for(case) or result != ranking_for(case):
        return VerificationReport(verdict="UNKNOWN")
    return VerificationReport(**OUTPUTS["verification"])


def run_role(role: Role, inputs: AgentInput) -> AgentOutput:
    context = inputs.context
    if context.snapshot_id != SNAPSHOT:
        raise HTTPException(422, "仅支持 synthetic-cn-v1")
    missing = [key for key in REQUIRED[role] if getattr(inputs, key) is None]
    if not missing and role != "requirement":
        missing = [f"request.{key}" for key in inputs.request.required_inputs()]
    if missing:
        raise HTTPException(422, {"role": role, "missing_fields": missing})

    refs = []
    if role == "requirement":
        data = requirement(inputs.message, inputs.request)
        action = after_request(data)
        missing = data.required_inputs()
    else:
        case = scenario(inputs.request)
        if role == "restaurant":
            data = insights_for(case)
            refs = [e.evidence_id for e in data.evidence]
            action = "recommendation"
        elif role == "recommendation":
            if inputs.insights != insights_for(case):
                raise HTTPException(422, "候选与当前合成样例不一致")
            data = ranking_for(case)
            refs = [ref for item in data.ranking for ref in item.evidence_refs]
            action = "verification"
        else:
            data = verify(case, inputs.insights, inputs.recommendation)
            refs = [ref for issue in data.issues for ref in issue.evidence_refs]
            action = after_verification(data)
    return AgentOutput(run_id=context.run_id, task_id=context.task_id, attempt=context.attempt,
                       request_version=context.request_version, agent_name=role, success=True,
                       data=data, missing_fields=missing, evidence_refs=refs, next_actions=[action])
