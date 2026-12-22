import sqlite3
from contextlib import closing

import pytest

from backend.app.agents.restaurant import run
from backend.app.schemas.contracts import GroupRequest, TaskContext
from backend.app.services.reviews import analyze_reviews
from backend.app.services.scoring import score_restaurants


@pytest.fixture
def case(restaurant_sample):
    path, version, cases = restaurant_sample
    ctx = TaskContext(session_id="s", run_id="r", task_id="t", request_version=1, snapshot_id=version)
    return path, ctx, GroupRequest(**cases["normal"]["request"])


def test_expand_for_uncovered_member_and_replay(case):
    path, ctx, req = case
    first = run(ctx, req, path=path, review_limit=1).data
    assert not score_restaurants(req, first).ranking
    more = run(ctx, req, path=path, review_limit=1, expand_to=2).data
    assert more.sampling_manifest == first.sampling_manifest
    assert more.evidence[:len(first.evidence)] == first.evidence
    assert score_restaurants(req, more).ranking[0].group_score == 100
    assert analyze_reviews(req, more, path=path, expand_to=2) == more
    assert not run(ctx, req, path=path, review_limit=2, expand_to=1).success
    req.members.pop()
    fixed = run(ctx, req, path=path, review_limit=1, expand_to=2).data
    assert sum(e.review_id is not None for e in fixed.evidence) == 1


def test_exact_attributes_and_weak_mentions(case):
    path, ctx, req = case
    with closing(sqlite3.connect(path)) as db, db:
        for field in ("atmosphere", "special", "dishes"):
            db.execute(f"ALTER TABLE business ADD COLUMN {field} TEXT")
        db.execute("""UPDATE business SET atmosphere='{家庭聚会=1, 朋友聚餐=5}',
                      special='{免费停车=2}', dishes='{红烧肉=12}' WHERE business_id='s80'""")
    req.members[1].preferences = dict.fromkeys(["朋友聚餐", "免费停车", "红烧肉", "家庭聚会", "停车"], 1)
    data = run(ctx, req, path=path).data
    refs = {e.evidence_id: e.field for e in data.evidence}
    matches = {m.preference: m for m in data.matches}
    for label, field in zip(["朋友聚餐", "免费停车", "红烧肉"], ["atmosphere", "special", "dishes"]):
        assert matches[label].verdict == "PASS"
        assert [refs[r] for r in matches[label].evidence_refs] == [field]
    assert matches["家庭聚会"].verdict == matches["停车"].verdict == "UNKNOWN"
    assert score_restaurants(req, data).ranking[0].scores[1].coverage == pytest.approx(.6)
    req.members[1].restrictions = ["免费停车"]
    assert not run(ctx, req, path=path).data.candidates


def test_conflict_is_not_overruled_by_extra_votes(case):
    path, ctx, req = case
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE review SET content='非常吵' WHERE review_id=2")
    data = run(ctx, req, path=path).data
    assert data.review_features[0].verdict == "UNKNOWN"
    data.matches[1].verdict = "PASS"
    with pytest.raises(ValueError, match="Unsupported"):
        score_restaurants(req, data)


def test_forged_review_count(case):
    path, ctx, req = case
    data = run(ctx, req, path=path).data
    feature = data.review_features[0]
    feature.evidence_refs = feature.evidence_refs[:1] * 2
    with pytest.raises(ValueError, match="Insufficient"):
        score_restaurants(req, data)
