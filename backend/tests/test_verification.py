import pytest

from backend.app.agents import recommendation, restaurant, verification
from backend.app.schemas.contracts import GroupRequest, TaskContext
from backend.app.services.dianping import DianpingSnapshotProvider


@pytest.fixture
def audit(restaurant_sample):
    path, version, cases = restaurant_sample
    ctx = TaskContext(session_id="s", run_id="run", request_version=1, task_id="check", snapshot_id=version)
    req = GroupRequest(**cases["normal"]["request"])
    req.max_avg_cost_cny = 120
    req.members[0].preferences["海景"] = 3
    req.members[1].preferences["本帮菜"] = 1
    data = restaurant.run(ctx, req, path=path).data
    rec = recommendation.run(ctx, req, data).data

    def check():
        return verification.run(ctx, req, data, rec, provider=DianpingSnapshotProvider(path))
    return req, data, rec, check


def test_correct_control_and_independence(audit, monkeypatch):
    req, data, rec, check = audit
    assert [d.business_id for d in rec.ranking] == ["s80", "s100"]
    assert rec.ranking[0].group_score == 43.75
    assert rec.pending[0].business_id == "s0"
    monkeypatch.setattr(recommendation, "score_restaurants", lambda *_: pytest.fail("not independent"))
    result = check()
    assert result.success and result.data.verdict == "PASS"
    assert result.next_actions == ["complete"]
    req.max_avg_cost_cny = 80
    result = check()
    assert any(i.business_id == "s100" and i.field == "bucket" and i.expected == "rejected"
               for i in result.data.issues)


@pytest.mark.parametrize("fault", ["cross_store", "missing", "price", "wrong_verdict", "no_ref", "pending"])
def test_evidence_faults_go_to_restaurant(audit, fault):
    _, data, rec, check = audit
    ref = next(e for e in data.evidence if e.review_id == 2)
    if fault in ("cross_store", "missing"):
        ref.review_id = 4 if fault == "cross_store" else 999
        ref.evidence_id = f"{ref.snapshot_id}:s80:content:{ref.review_id}"
    elif fault == "price":
        data.candidates[0].avg_cost_cny = 1
    elif fault == "wrong_verdict":
        data.review_features[0].verdict = "FAIL"
    elif fault == "no_ref":
        next(m for m in data.matches if m.evidence_refs).evidence_refs.clear()
    else:
        data.pending_ids.append("fake")
    result = check()
    assert result.success and result.data.verdict == "FAIL"
    assert result.next_actions == ["restaurant"]
    assert all(i.repair_role == "restaurant" for i in result.data.issues)
    if fault == "cross_store":
        assert any(i.field == "review.business_id" and i.actual == "s100" and i.evidence_refs == [ref.evidence_id]
                   for i in result.data.issues)


@pytest.mark.parametrize("field", ["group_score", "scores.甲.upper", "scores.甲.coverage",
                                    "ranking", "bucket", "constraints", "decision", "reason", "evidence_refs"])
def test_bad_recommendation_goes_to_agent_three(audit, field):
    _, data, rec, check = audit
    first = rec.ranking[0]
    if field == "group_score":
        first.group_score = 99
    elif field.startswith("scores"):
        setattr(first.scores[0], field.split(".")[-1], 0)
    elif field == "ranking":
        rec.ranking.reverse()
    elif field == "bucket":
        rec.ranking.append(rec.pending.pop())
    elif field == "constraints":
        rec.pending[0].constraints["eligibility"] = "PASS"
    elif field == "decision":
        rec.ranking.pop()
    elif field == "reason":
        first.reason = "全员满足"
    else:
        first.evidence_refs.append(rec.ranking[1].evidence_refs[0])
    result = check()
    assert result.success and result.data.verdict == "FAIL"
    assert result.next_actions == ["recommendation"]
    assert any(i.field == field and i.expected != i.actual for i in result.data.issues)
    assert all(i.repair_role == "recommendation" for i in result.data.issues)


def test_filtered_tampering(audit):
    req, data, rec, check = audit
    data.filtered[0].avg_cost_cny = 50
    report = check().data
    assert report.verdict == "FAIL"
    assert any(i.field == "filtered" and i.repair_role == "restaurant" for i in report.issues)


def test_independent_budget_and_negative_review(restaurant_sample):
    path, version, _ = restaurant_sample
    ctx = TaskContext(session_id="s", run_id="r", task_id="a", request_version=1, snapshot_id=version)
    req = GroupRequest(original_text="甲不喜欢安静", city="上海", target_avg_cost_cny=60,
                       members=[dict(member_id="甲", dislikes=["安静"])])
    data = restaurant.run(ctx, req, path=path).data
    rec = recommendation.run(ctx, req, data).data
    def report():
        return verification.run(ctx, req, data, rec, provider=DianpingSnapshotProvider(path)).data
    assert report().verdict == "PASS"
    row = next(d for d in rec.ranking if d.business_id == "s80")
    assert row.group_score == 37.5
    row.scores[0].lower = 87.5
    assert report().verdict == "FAIL"


def test_direct_allergy_remains_unconfirmed(restaurant_sample):
    path, version, cases = restaurant_sample
    ctx = TaskContext(session_id="s", run_id="r", task_id="a", request_version=1, snapshot_id=version)
    req = GroupRequest(**cases["normal"]["request"])
    req.members[0].restrictions = ["花生过敏"]
    data = restaurant.run(ctx, req, path=path).data
    rec = recommendation.run(ctx, req, data).data
    assert not rec.ranking and len(rec.pending) == 2 and len(rec.rejected) == 1
    report = verification.run(ctx, req, data, rec, provider=DianpingSnapshotProvider(path)).data
    assert report.verdict == "PASS"
