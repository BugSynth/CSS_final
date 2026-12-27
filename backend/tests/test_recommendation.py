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
    assert {d.business_id for d in score_restaurants(req, data).rejected} == {"s80", "s100"}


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


def test_soft_budget_and_reuse(case):
    from backend.app.services.revision import plan_revision
    _, req, data = case
    req.members = [Member(member_id="甲", preferences={"本帮菜": 1})]
    before = req.model_copy(deep=True)
    req.target_avg_cost_cny = 60
    assert plan_revision(before, req)["action"] == "recommendation"
    assert score_restaurants(req, data).ranking[0].group_score == 87.5
    req.target_avg_cost_cny = 90
    assert score_restaurants(req, data).ranking[0].group_score == 100


def test_dislikes_and_unknown_price(restaurant_sample, case):
    from backend.app.services.revision import plan_revision
    path, _, _ = restaurant_sample
    ctx, req, _ = case
    before = req.model_copy(deep=True)
    req.members = [Member(member_id="甲", preferences={"安静": 1}),
                   Member(member_id="乙", dislikes=["安静"])]
    assert plan_revision(before, req)["action"] == "restaurant"
    req.max_avg_cost_cny = None
    data = restaurant.run(ctx, req, path=path).data
    result = score_restaurants(req, data)
    best, = result.ranking
    assert [s.lower for s in best.scores] == [100, 0]
    assert best.group_score == 25
    assert all(d.scores[1].coverage == 0 for d in result.pending)
    req.preference_conflicts = ["另外的冲突"]
    assert score_restaurants(req, data).ranking == result.ranking
    req.target_avg_cost_cny = 80
    unknown, = score_restaurants(req, data).pending
    assert unknown.business_id == "s0" and "人均消费（未知）" in unknown.reason


def test_empty_ranking_and_allergy(restaurant_sample, case):
    path, _, _ = restaurant_sample
    ctx, req, _ = case
    req.members = [Member(member_id="乙", restrictions=["不吃川菜", "花生过敏"])]
    result = restaurant.run(ctx, req, path=path)
    assert result.next_actions == ["recommendation"]
    output = score_restaurants(req, result.data)
    assert not output.ranking
    assert [d.business_id for d in output.rejected] == ["s100"]
    assert "不吃川菜" in output.rejected[0].reason
    assert [d.business_id for d in output.pending] == ["s0", "s80"]
    assert all("花生过敏" in d.reason for d in output.pending)
    assert "人均消费" in output.pending[0].reason
    req.max_avg_cost_cny = 70
    assert len(score_restaurants(req, restaurant.run(ctx, req, path=path).data).rejected) == 2


def test_hotpot_subcategory_and_uncertain_ingredient():
    from backend.app.schemas.contracts import CandidateRestaurant
    from backend.app.services.constraints import constraints
    req = GroupRequest(original_text="不吃火锅和海鲜", city="上海",
                       members=[Member(member_id="甲", restrictions=["不吃火锅", "不吃海鲜"])])
    shop = CandidateRestaurant(business_id="p", name="样例", city="上海", cuisine="重庆火锅")
    checks = constraints(req, shop)
    assert checks["restrictions/甲/不吃火锅"] == "FAIL"
    assert checks["restrictions/甲/不吃海鲜"] == "UNKNOWN"
    shop.cuisine = "未知"
    assert constraints(req, shop)["restrictions/甲/不吃火锅"] == "UNKNOWN"
