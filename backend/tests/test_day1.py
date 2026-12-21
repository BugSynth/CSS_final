import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.harness.dsh import TOOLS
from backend.app.orchestration.routing import after_request, after_tool_failure, after_verification
from backend.app.schemas.api import AgentInput, CreateSession, EventPage, SessionView, UserMessage
from backend.app.schemas.contracts import (
    AgentResult, CandidateRestaurant, GroupRequest, RecommendationSet, RestaurantInsights,
    RunEvent, SamplingManifest, VerificationReport,
)
from backend.tests.harness.check_dsh import Probe, synthetic_tools


@pytest.fixture
def sample():
    return json.loads((Path(__file__).parent / "fixtures/day1.json").read_text(encoding="utf8"))


@pytest.fixture
def cases(sample):
    return {case["id"]: case for case in sample["cases"]}


def test_normal_contract_and_evidence(sample, cases):
    request = GroupRequest.model_validate(cases["normal"]["request"])
    assert after_request(request) == "restaurant"
    outputs = sample["outputs"]
    insights = RestaurantInsights.model_validate(outputs["restaurant"])
    ranking = RecommendationSet.model_validate(outputs["recommendation"])
    report = VerificationReport.model_validate(outputs["verification"])
    assert after_verification(report) == "complete"
    assert ranking.ranking[0].group_score == cases["normal"]["expected"]["score"]
    assert ranking.pending[0].constraints["max_avg_cost_cny"] == "UNKNOWN"
    assert [x.business_id for x in ranking.ranking] == insights.sampling_manifest.selected_ids
    owners = {row["review_id"]: row["business_id"] for row in sample["reviews"]}
    for evidence in insights.evidence:
        if evidence.review_id is not None:
            assert owners[evidence.review_id] == evidence.business_id
    assert set(ranking.ranking[0].evidence_refs) == {e.evidence_id for e in insights.evidence}


def test_missing_origin_pauses_then_resumes(cases):
    case = cases["missing_origin"]
    request = GroupRequest.model_validate(case["request"])
    assert request.required_inputs() == case["expected"]["missing"]
    assert after_request(request) == case["expected"]["action"]
    reply = {**case["request"], **case["reply"], "pending_questions": []}
    assert after_request(GroupRequest.model_validate(reply)) == "restaurant"


def test_wrong_store_is_a_successful_verification_with_failed_verdict(sample, cases):
    case = cases["cross_store"]
    review = next(r for r in sample["reviews"] if r["review_id"] == case["inject"]["review_id"])
    assert review["business_id"] != case["inject"]["business_id"]
    result = AgentResult[VerificationReport](
        run_id="r1", task_id="t4", agent_name="verification", request_version=1,
        success=True, data=sample["outputs"]["cross_store_report"],
    )
    assert result.data.verdict == case["expected"]["verdict"]
    assert result.data.issues[0].actual == review["business_id"]
    assert after_verification(result.data) == case["expected"]["repair_role"]


def test_budget_fixture_and_missing_price(sample, cases):
    base = cases["normal"]
    changed = cases["budget_change"]
    shops = [CandidateRestaurant.model_validate(row) for row in sample["businesses"]]
    previous = set()
    for case in (base, changed):
        request = GroupRequest.model_validate({**base["request"], **case.get("reply", {})})
        eligible = {shop.business_id for shop in shops if shop.avg_cost_cny is not None
                    and shop.avg_cost_cny <= request.max_avg_cost_cny}
        assert eligible == set(case["expected"]["eligible"])
        assert [s.business_id for s in shops if s.avg_cost_cny is None] == case["expected"]["pending"]
        if previous:
            assert eligible - previous == set(case["expected"]["added"])
            assert eligible & previous == set(case["expected"]["reuse"])
        previous = eligible


def test_versions_and_event_order(sample, cases):
    data = dict(session_id="s", run_id="r", request_version=1, snapshot_id=sample["snapshot_id"])
    event = RunEvent(**data, task_id="t", seq=1, event_id="e", sender="requirement",
                     recipient="restaurant", trigger="ready", action="search", status="pending")
    state = SessionView(**data, status="running", request=cases["normal"]["request"],
                        scoring_config_version="equal-mean-min-v1", events=[event],
                        insights=sample["outputs"]["restaurant"])
    assert SessionView.model_validate_json(state.model_dump_json()) == state
    for changes in ({"events": [event, event]}, {"snapshot_id": "other"}, {"request_version": 2}):
        with pytest.raises(ValidationError):
            SessionView.model_validate({**state.model_dump(), **changes})
    assert EventPage(run_id="r", events=[event], next_seq=1).events[0] == event
    assert AgentInput(context=event.model_dump(include={"session_id", "run_id", "task_id",
                      "request_version", "snapshot_id"}), request=state.request).request == state.request


@pytest.mark.parametrize("score, verdict, action", [
    (100, "PASS", "complete"),
    (99, "FAIL", "recommendation"),
    (98, "FAIL", "recommendation"),
    (0, "FAIL", "recommendation"),
    (99.5, "FAIL", "recommendation"),
    (None, "UNKNOWN", "unresolved"),
])
def test_probe_score(score, verdict, action):
    probe = Probe(run_id="r", task_id="t", score=score)
    report = VerificationReport.model_validate(synthetic_tools(probe)["verify_recommendation"])
    assert report.verdict == verdict
    assert after_verification(report) == action
    if verdict == "FAIL":
        assert report.issues[0].actual == str(score)
        assert report.issues[0].expected == "100"


def test_event_page_context_and_cursor():
    first = dict(session_id="s", run_id="r", request_version=1, snapshot_id="v1",
                 task_id="t1", seq=5, event_id="e1", sender="requirement",
                 recipient="restaurant", trigger="ready", action="search", status="pending")
    last = {**first, "task_id": "t2", "seq": 6, "event_id": "e2"}
    assert EventPage(run_id="r", events=[], next_seq=5).next_seq == 5
    assert EventPage(run_id="r", events=[first, last], next_seq=6).events[-1].seq == 6
    with pytest.raises(ValidationError):
        EventPage(run_id="other", events=[first], next_seq=5)
    with pytest.raises(ValidationError):
        EventPage(run_id="r", events=[first, last], next_seq=7)
    for change in ({"session_id": "other"}, {"run_id": "other"}, {"request_version": 2},
                   {"snapshot_id": "v2"}, {"event_id": "e1"}, {"event_id": ""},
                   {"seq": 5}, {"seq": 4}):
        invalid = {**last, **change}
        with pytest.raises(ValidationError):
            EventPage(run_id="r", events=[first, invalid], next_seq=invalid["seq"])


def test_contract_boundaries(sample):
    with pytest.raises(ValidationError):
        CreateSession(message="  ")
    with pytest.raises(ValidationError):
        UserMessage(message="预算变更", request_version=0)
    manifest = sample["outputs"]["restaurant"]["sampling_manifest"]
    with pytest.raises(ValidationError):
        SamplingManifest.model_validate({**manifest, "truncated": True})
    with pytest.raises(ValidationError):
        VerificationReport(verdict="FAIL")
    assert after_verification(VerificationReport(verdict="UNKNOWN")) == "unresolved"
    assert after_tool_failure(1) == "retry"
    assert after_tool_failure(2) == "unresolved"
    assert "verify_recommendation" not in TOOLS["recommendation"]
