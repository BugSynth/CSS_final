import json

from experiments import current_pairs, runner


def test_current_pairs():
    first = current_pairs.run()
    assert first["sha256"] == runner.digest(first["report"])
    rows = first["report"]["rows"]
    assert len(rows) == 16
    assert all(row["passed"] for row in rows)
    assert all(cost["model_calls"] == 0 for cost in first["usage"])
    assert all("session_id" not in t and "run_id" not in t for r in rows for t in r["turns"])
    assert not any(review[-1] in json.dumps(first, ensure_ascii=False)
                   for review in json.loads(runner.PLAN.read_bytes())["reviews"])
    counts = {(r["case"], r["strategy"]): sum(len(t["roles"]) for t in r["turns"]) for r in rows}
    for case in ("score", "explanation"):
        assert counts[case, "dynamic"] == 6
        assert counts[case, "fixed"] == 8
    assert counts["weight", "dynamic"] == 7
    assert counts["weight", "fixed"] == 8
