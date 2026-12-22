import pytest

from backend.app.agents import recommendation, restaurant
from backend.app.schemas.contracts import GroupRequest, Member, MemberMatch, Origin, TaskContext
from backend.app.services.scoring import score_restaurants


@pytest.fixture
def case(restaurant_sample):
    path, version, cases = restaurant_sample
    context = TaskContext(session_id="s", run_id="run", request_version=2,
                          task_id="search", snapshot_id=version)
    req = GroupRequest(**cases["normal"]["request"])
    req.max_avg_cost_cny = 120
    data = restaurant.run(context, req, path=path).data
    return context.model_copy(update={"task_id": "score"}), req, data


def test_chain_and_tighter_budget(case):
    ctx, req, data = case
    res = recommendation.run(ctx, req, data)
    assert res.success and res.next_actions == ["verification"]
    assert res.task_id == "score" and res.request_version == 2
    assert [(d.business_id, d.group_score) for d in res.data.ranking] == [("s80", 100)]
    assert [d.business_id for d in res.data.pending] == ["s0", "s100"]
    req.max_avg_cost_cny = 80
    second = recommendation.run(ctx, req, data).data
    assert second.ranking == res.data.ranking
    assert second.rejected[0].business_id == "s100"
    assert second.rejected[0].constraints["max_avg_cost_cny"] == "FAIL"
    assert second.pending[0].group_score is None


def test_interval_fairness_and_weight_change(case):
    _, req, data = case
    req.members[0].preferences = {"本帮菜": 1, "海景": 3}
    req.members.append(Member(member_id="无偏好"))
    first = score_restaurants(req, data).ranking[0]
    assert len(first.scores) == 2
    score = first.scores[0]
    assert (score.lower, score.upper, score.coverage) == (25, 100, .25)
    assert first.group_score == 43.75
    req.members[0].preferences = {"本帮菜": 3, "海景": 1}
    assert score_restaurants(req, data).ranking[0].group_score == 81.25


def test_conflict_and_tie(case):
    _, req, data = case
    req.members[1].preferences = {"川菜": 1}
    for shop in data.candidates:
        ref = next(e for e in data.evidence if e.business_id == shop.business_id and e.field == "cuisine")
        data.matches.append(MemberMatch(business_id=shop.business_id, member_id="乙",
                                       preference="川菜", verdict="PASS" if shop.cuisine == "川菜" else "FAIL",
                                       evidence_refs=[ref.evidence_id]))
    ranked = score_restaurants(req, data).ranking
    assert [(d.business_id, d.group_score) for d in ranked] == [("s100", 25), ("s80", 25)]
    data.candidates.reverse()
    assert score_restaurants(req, data).ranking == ranked


def test_hard_only_distance_and_restrictions(case):
    _, req, data = case
    req.members = [Member(member_id="甲")]
    req.origin = Origin(latitude=31, longitude=121, coordinate_system="synthetic-cn-v1")
    req.max_distance_m = 1000
    for shop in data.candidates:
        shop.distance_m = 1000 if shop.business_id == "s80" else None
    result = score_restaurants(req, data)
    assert len(result.ranking) == 1 and result.ranking[0].group_score is None
    assert result.pending[-1].constraints["max_distance_m"] == "UNKNOWN"
    req.members[0].restrictions = ["花生过敏"]
    assert not score_restaurants(req, data).ranking
    req.required_cuisines = ["粤菜"]
    assert len(score_restaurants(req, data).rejected) == 2


def test_version_and_reference_integrity(case):
    ctx, req, data = case
    bad = ctx.model_copy(update={"snapshot_id": "other"})
    assert recommendation.run(bad, req, data).next_actions == ["restaurant"]
    assert not recommendation.run(ctx, req, data, scoring_config_version="other").success
    match = next(m for m in data.matches if m.business_id == "s80" and m.preference == "安静")
    match.evidence_refs = []
    assert not score_restaurants(req, data).ranking
    match.evidence_refs = [next(e.evidence_id for e in data.evidence if e.business_id == "s100")]
    assert recommendation.run(ctx, req, data).next_actions == ["restaurant"]
    data.matches.append(match)
    with pytest.raises(ValueError):
        score_restaurants(req, data)
