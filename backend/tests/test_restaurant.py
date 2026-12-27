import pytest

from backend.app.agents.restaurant import run
from backend.app.schemas.contracts import GroupRequest, TaskContext
from backend.app.services.reviews import _features, analyze_reviews
from backend.app.services.search import search_restaurants


def context(version):
    return TaskContext(session_id="s", run_id="r", task_id="t", attempt=2,
                       request_version=3, snapshot_id=version)


def test_agent_and_budget_change(restaurant_sample):
    path, version, cases = restaurant_sample
    req = GroupRequest(**cases["normal"]["request"])
    result = run(context(version), req, path=path)
    assert result.success and result.attempt == 2 and result.request_version == 3
    assert result.next_actions == ["recommendation"]
    data = result.data
    assert [(m.preference, m.verdict) for m in data.matches] == [("本帮菜", "PASS"), ("安静", "PASS")]
    feature, = data.review_features
    assert (feature.sample_size, feature.start_ms, feature.end_ms) == (2, 1300000000000, 1310000000000)
    refs = {e.evidence_id: e.review_id for e in data.evidence}
    assert {refs[r] for r in feature.evidence_refs} == {2, 3}
    assert data.matches[1].evidence_refs == feature.evidence_refs
    assert "包间很安静" not in result.model_dump_json()
    assert analyze_reviews(req, data, path=path) == data
    req.max_avg_cost_cny = 120
    more = run(context(version), req, path=path).data
    assert feature in more.review_features
    assert {m.preference: m.verdict for m in more.matches if m.business_id == "s100"} == {
        "本帮菜": "FAIL", "安静": "UNKNOWN",
    }


def test_cross_store_evidence_rejected(restaurant_sample):
    path, version, cases = restaurant_sample
    req = GroupRequest(**cases["normal"]["request"])
    data = search_restaurants(req, version, path=path)
    next(e for e in data.evidence if e.review_id).review_id = 4
    with pytest.raises(ValueError, match="cross-store"):
        analyze_reviews(req, data, path=path)


def test_missing_inputs_and_version(restaurant_sample):
    path, version, cases = restaurant_sample
    req = GroupRequest(**cases["missing_origin"]["request"])
    reply = run(context(version), req, path=path)
    assert not reply.success and reply.missing_fields == ["origin"]
    assert reply.next_actions == ["ask_user"]
    req = GroupRequest(**cases["normal"]["request"])
    assert not run(context("other"), req, path=path).success
    req.required_cuisines = ["火锅"]
    empty = run(context(version), req, path=path)
    assert empty.success and not empty.data.candidates and empty.next_actions == ["recommendation"]
    assert len(empty.data.filtered) == 3


@pytest.mark.parametrize("aspect,a,b,expected", [
    ("安静", "不安静", "太吵了", "FAIL"),
    ("安静", "不吵", "很安静", "PASS"),
    ("安静", "很安静", "很吵", "UNKNOWN"),
    ("安静", "很安静但很吵", "很安静", "UNKNOWN"),
    ("安静", "安静", "安 静", "UNKNOWN"),
    ("口味", "不好吃", "太难吃", "FAIL"),
    ("服务", "服务很好", "服务态度热情", "PASS"),
    ("环境", "环境很差", "环境不好", "FAIL"),
    ("少排队", "没排队", "不用等位", "PASS"),
    ("性价比", "价格实惠", "很划算", "PASS"),
])
def test_conservative_votes(aspect, a, b, expected):
    feature, = _features("shop", [("1", a, -1), ("2", b, -1)])
    assert feature.aspect == aspect and feature.verdict == expected
    assert feature.start_ms is feature.end_ms is None
