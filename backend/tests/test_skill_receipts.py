import json

import pytest

from experiments.verify_skills import ROOT, receipts, total


def test_receipt_failures_are_distinct():
    def lines(name):
        return [json.loads(line) for line in (ROOT / name).read_text(encoding="utf8").splitlines()]
    smoke = lines("day21/smoke.jsonl")
    updates = lines("day24/updates.jsonl")
    report = receipts(smoke, updates)
    assert report["input_tokens"] == 2647 and report["output_tokens"] == 1207
    assert report["model_calls"] == 10 and report["tool_calls"] == 4
    updates[-1].update(interruption="model_timeout", business_pass=None, input_tokens=None)
    updates[-2]["checks"]["budget"] = updates[-2]["business_pass"] = False
    report = receipts(smoke, updates)
    assert report["input_tokens"] is None
    assert report["interruptions"] == report["business_failures"] == 1
    smoke[1]["usage"]["model_calls"] += 1
    with pytest.raises(ValueError, match="mismatched model_calls"):
        receipts(smoke, updates)
    with pytest.raises(ValueError):
        total([{"tool_calls": -1}], "tool_calls")
