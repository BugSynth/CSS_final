"""Synthetic regression checks for the isolated ranking experiment."""
import sqlite3

from experiments.stable_preferences import PRIORS, comparison, decide, score
from experiments.confirm_preferences import expand


def shop(key, price, total, individual, votes=None):
    prefs = [] if votes is None else [
        dict(member_id="甲", preference="性价比高", positive=votes, negative=0, mixed=0)]
    return dict(id=key, name=key, cuisine="川菜", cost=price, composite=total,
                preferences=prefs, personal={"甲":individual})


def test_residual_weight_not_renormalized_to_forty():
    assert score(80, 60, ["flavor","service","environment"]) == 72
    assert score(80, 60, ["flavor"]) == 75
    assert score(80, 60, ["environment"]) == 5400/70
    assert score(80, None, []) == 80


def test_reject_chained_member_downgrade():
    rows = {r["id"]: r for r in [shop("a",83,85,75), shop("b",59,84,71), shop("c",40,83,67)]}
    pools = {k:rows for k in PRIORS}
    assert comparison(rows["b"],rows["c"],4)["reason"] == "ok"
    winner, checks = decide(pools,"b",original_anchor="a")
    assert winner == "b"
    assert checks[-1]["checks"][1]["reason"] == "cumulative_loss"


def test_value_only_breaks_ties_on_equal_evidence():
    a = shop("a",50,83,80,3)
    b = shop("b",20,81,79,3)
    assert comparison(a,b,4)["margin"] is None
    assert comparison(a,b,4)["reason"] == "ok"
    assert comparison(a,shop("c",20,81,79,2),4)["reason"] == "different_value_evidence"
    assert comparison(a,shop("d",20,79,80,3),4)["reason"] == "loss"


def test_uncertain_price_gain_retains_incumbent():
    a = shop("a",70,83,80)
    pools = {k:{"a":a,"b":shop("b",80,85 if k==4 else 84,81)} for k in PRIORS}
    assert decide(pools,"a")[0] == "a"


def test_expansion_replaces_prefix_and_counts_unique_comments():
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE review(review_id INTEGER, business_id TEXT, content TEXT,time_ms INTEGER)")
        db.executemany("INSERT INTO review VALUES (?, 's', ?, 1)",
                       enumerate(["服务好","服务不错","服务好","服务很差"],1))
        member = dict(member_id="甲", preferences={"服务好":1}, dislikes=[])
        row = shop("s",50,80,80)
        row.update(q=70, quality_fields={"flavor":70}, evidence_refs=["dianping-cn-v1:s:content:1"],
                   preferences=[dict(member_id="甲",preference="服务好",positive=2,negative=0)])
        variants, record = expand(db,dict(members=[member]),0,row,100,True)
        assert record["facts"][0]["positive"] == 2
        assert record["facts"][0]["negative"] == 1
        assert record["issues"] == [["甲","服务好","UNKNOWN"]]
        assert not variants[4]["full"]
    finally:
        db.close()
