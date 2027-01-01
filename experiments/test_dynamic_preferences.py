"""Synthetic checks for the offline preference experiment."""
from math import isclose

from experiments.dynamic_preferences import choose, member_score, signal


def test_signed_and_bounded():
    assert signal(0, 0, 0) == signal(3, 3, 0) == 0
    assert 0 < signal(1, 0, 0) < signal(2, 0, 0) < signal(20, 0, 0) < 1
    assert signal(1, 2, 0) == -signal(2, 1, 0)
    assert 0 < signal(4, 1, 1) < signal(4, 1, 0) < signal(4, 0, 0)
    assert signal(0, 1, 0) < signal(0, 0, 0)


def test_unknown_dislike_alias_and_relative_weight():
    features = {"安静": dict(positive=2, negative=0, mixed=0, limited=9)}

    def score(weights, dislikes=()):
        member = dict(member_id="甲", preferences=weights, dislikes=dislikes)
        return member_score(member, features, {}, None, 20, 4)

    assert score({"服务好": 1}) == 50
    assert isclose(score({"安静": 1}), 50 + 50/3)
    assert isclose(score({}, ["安静"]), 50 - 50/3)
    assert isclose(score({"安静": 2, "服务好": 1}), 50 + 50*2/9)
    assert isclose(score({"安静": 1, "服务好": 1}), score({"安静": 3, "服务好": 3}))
    assert score({"安静": 1, "服务好": 1}) < score({"安静": 2, "服务好": 1})
    features["服务"] = dict(positive=0, negative=2, mixed=0)
    assert score({"安静": 1, "服务好": 1}) == 50


def test_preserve_price_confirmation_and_no_quality_order():
    base = dict(q=50, p=70, full=True, target=80, cost=70, composite=62)
    over = dict(base, cost=90, composite=90)
    partial = dict(base, full=False, composite=95)
    assert choose([base, over, partial], "guarded") == base
    assert choose([base, over, partial], "blend") == partial
    assert choose([base, over, partial], "protected") == over
    assert choose([over, dict(over, composite=99)], "guarded") == over
    assert choose([dict(base, q=None), dict(over, q=None)], "guarded")["cost"] == 70
    assert choose([base, dict(base, cost=75)], "guarded") == base
