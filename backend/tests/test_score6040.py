"""Replay frozen candidate-level scores without a snapshot, network, or model."""
import csv
import io
import json
from decimal import Decimal
from pathlib import Path

from experiments.score6040 import (CASES, REVIEW_EXPECTED, BASE, display, encoded, residual,
                                   score, score_case, sha)
from experiments.score6040_summary import summary

ROOT = Path(__file__).resolve().parents[2] / "experiments/results/score6040"
WEIGHTS = [
    {"flavor":2, "service":1}, {"flavor":2, "environment":1},
    {"flavor":2, "service":1}, {}, {}, {"flavor":2},
    {"flavor":2,"service":1,"environment":1}, {"flavor":2,"service":1,"environment":1},
    {"flavor":2,"service":1},
]


def test_avoid_duplicate_aspects():
    assert residual(["安静","环境好","环境","服务好","服务"]) == {"flavor":20}
    assert residual(["好吃","服务","安静"]) == {}
    assert score(75, {}, {}) == (None,75)
    assert score(75, {"flavor":90,"service":None},{"flavor":20,"service":10}) == (60,69)
    assert display(75.125)==7513


def test_paired_bundle():
    actual=json.loads((ROOT/"summary.json").read_bytes())
    for name,digest in actual["replay_sha256"].items():
        assert sha((ROOT/name).read_bytes())==digest
    baseline=json.loads(BASE.read_bytes())
    assert sha(encoded(baseline))==REVIEW_EXPECTED
    inputs=json.loads((ROOT/"inputs.json").read_bytes())
    assert len(inputs)==81
    assert [(x["case"],x["seed"]) for x in inputs[:80]]==[(name,i) for name,_ in CASES for i in range(10)]
    for old,c in zip(baseline,inputs):
        assert all(old[k]==c[k] for k in ("sample_sha256","ranking_sha256"))
        assert old["first"]==c["rows"][0]["id"] and bool(old["question"])==c["ask"]
    rows=[score_case(c) for c in inputs]
    assert rows[-1]==json.loads((ROOT/"example.json").read_bytes())
    assert actual["normal"]==summary(rows[:60])
    for i,(name,_) in enumerate(CASES):
        assert summary(rows[i*10:i*10+10])==actual["cases"][name]
    buf=io.StringIO()
    writer=csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows[:80])
    assert buf.getvalue().encode("utf-8-sig")== (ROOT/"paired.csv").read_bytes()

    # Independently derive both rankings using fixed scenario-specific exclusions
    # and decimal arithmetic, including the no-extra-dimension cases.
    for i,(case,row) in enumerate(zip(inputs,rows)):
        weights=WEIGHTS[i//10]
        assert {k:w/10 for k,w in residual(case["aspects"]).items()}==weights
        keys={"blend":[],"guarded":[]}
        for shop in case["rows"]:
            p=Decimal(str(shop["p"]))
            s=p
            if weights:
                q=sum(w*Decimal(str(shop["quality"][k] or 0)) for k,w in weights.items())/sum(weights.values())
                s=(p*60+q*40)/100
            fail=shop["fail"]
            bad=case["bucket"]=="ranking" and bool(fail or not shop["worst"])
            keys["blend"].append((bad,-round(s,10),fail,shop["id"]))
            keys["guarded"].append((bad,-round(p,10),fail,-round(s,10),shop["id"]))
        for method,order in keys.items():
            assert sha(encoded([key[-1] for key in sorted(order)]))==row[method+"_order"]
        if i<60:
            assert not row["ask"] and row["bucket"]=="ranking"
            assert row["guarded_p"]==row["base_p"] and row["guarded_worst"]>=row["base_worst"]
        elif i<70:
            assert row["ask"]
        elif i<80:
            assert row["bucket"]=="pending" and not row["ask"]


def test_production_archive():
    from backend.app.orchestration.criteria import V2
    raw = (ROOT/"production.json").read_bytes()
    assert sha(raw) == "a8159da50e7dc5a704d528252338f5de7d0c7f3b690e12a74b91904856dc4f3f"
    doc = json.loads(raw)
    inputs = (ROOT/"inputs.json").read_bytes()
    assert doc["inputs_sha256"] == sha(inputs) and doc["version"] == V2
    rows = doc["pairs"]
    assert len(rows) == 80 and sum(r["fallback"] for r in rows) == 20
    assert sum(r["previous"] != r["first"] for r in rows) == 2
    for frozen, actual in zip(json.loads(inputs), rows + [doc["example"]], strict=True):
        trial = score_case(frozen)
        assert actual["sample_sha256"] == frozen["sample_sha256"]
        assert actual["fallback"] == (not residual(frozen["aspects"]))
        assert actual["order_sha256"] == trial["base_order" if actual["fallback"] else "guarded_order"]


def test_more_alternatives_without_losing_coverage():
    from backend.app.orchestration.criteria import VERSION
    raw = (ROOT/"options.json").read_bytes()
    assert sha(raw) == "e53ffeb3d0a0652ee2ce321ea8d60ad050f33ed23467a2cf800e3199f8365947"
    report = json.loads(raw)
    assert report["version"] == VERSION
    old = json.loads((ROOT/"inputs.json").read_bytes())[:80]
    pairs = report["pairs"]
    assert len(pairs) == 80
    assert [(x["case"],x["seed"]) for x in pairs] == [(x["case"],x["seed"]) for x in old]
    counts = [sum(shop["p"] == 100 for shop in case["rows"]) for case in old[:60]]
    assert sum(n >= 3 for n in counts) == 11
    assert sum(x["full"] >= 3 for x in pairs[:60]) == 45
    assert all(bool(n) == bool(x["full"]) for n,x in zip(counts, pairs[:60], strict=True))
    assert all(x["ask"] for x in pairs[60:70])
    assert all(x["pending"] and not x["ranking"] for x in pairs[70:])
    assert len(report["after"]) == 9
    assert sum(x["sampled"] for x in report["before"]) == 440
    assert sum(x["sampled"] for x in report["after"]) == 900
