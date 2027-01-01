"""Price guard boundary tests, without a database."""
from experiments.price_benefit import evaluate, protect, winner

PLAN = dict(max_individual_loss=5, max_composite_loss=3, rates=[5, 10, 15])
BASE = dict(composite=90, personal={"甲": 80, "乙": 90}, cost=100, q=80, p=80, full=True, target=None)


def test_price_must_compensate_for_loss():
    trial = evaluate(BASE, dict(BASE, cost=80, composite=88), PLAN)
    assert winner([trial], 5) is None
    assert winner([trial], 10) is None
    assert winner([trial], 15) is trial
    assert trial["candidate"]["composite"] == 88


def test_one_member_and_group_guards():
    drop = evaluate(BASE, dict(BASE, cost=30, personal={"甲": 74, "乙": 100}), PLAN)
    assert drop["rejected"] == "individual_loss"
    steep = evaluate(BASE, dict(BASE, cost=30, composite=86.99), PLAN)
    assert steep["rejected"] == "composite_loss"
    assert winner([drop, steep], 15) is None
    limit = evaluate(BASE, dict(BASE, cost=30, composite=87, personal={"甲": 75, "乙": 85}), PLAN)
    assert winner([limit], 10) is limit


def test_no_repeat_price_or_partial_reorder():
    empty = {"members": []}
    for p in ("性价比", "性价比高"):
        req = {"members": [{"preferences": {p: 1}, "dislikes": []}]}
        assert protect(req, BASE, "川菜") == "value_already_requested"
    assert protect(empty, dict(BASE, q=None), "川菜") == "no_score"
    assert protect(empty, dict(BASE, full=False), "川菜") == "partial"
    assert protect(empty, dict(BASE, target=80), "川菜") == "price_unresolved"
    assert protect(empty, BASE, "其他") == "unknown_category"
    assert protect(empty, dict(BASE, target=100), "川菜") is None


def test_tied_margin_keeps_more_quality_then_input_order():
    a = evaluate(BASE, dict(BASE, cost=70, composite=88), PLAN)
    b = evaluate(BASE, dict(BASE, cost=80, composite=89), PLAN)
    assert winner([a, b, dict(b)], 10) is b
