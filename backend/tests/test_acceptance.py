import json

import pytest

from backend.app.schemas.contracts import GroupRequest
from backend.app.services.revision import plan_revision
from experiments.cases.a_acceptance import CRITERIA, FIXTURE, independent_report, run_case


@pytest.mark.parametrize("name", CRITERIA)
def test_offline_case(name, restaurant_sample):
    path, _, _ = restaurant_sample
    record = run_case(name, path, json.loads(FIXTURE.read_text(encoding="utf8")))
    assert record["passed"], record.get("failure")
    if name in ("restaurant", "recommendation"):
        assert [event["action"] for event in record["events"]] == [name]
    if name in ("wrong_aspect", "cross_store"):
        assert record["events"][-2]["action"] == "restaurant"
        assert record["trace"]["s80"]


def test_actual_changes_not_hints(restaurant_sample):
    _, _, cases = restaurant_sample
    a = GroupRequest(**cases["normal"]["request"])
    b = a.model_copy(deep=True)
    b.members[0].preferences["本帮菜"] = 2
    assert plan_revision(a, b)["action"] == "recommendation"
    b.members[0].preferences["本帮菜"] = 0
    b.members[0].preferences["川菜"] = 1
    assert plan_revision(a, b)["action"] == "restaurant"
    assert plan_revision(a, a, snapshot_changed=True)["action"] == "restaurant"
    b.max_distance_m = 1000
    assert plan_revision(a, b)["action"] == "ask_user"

def test_independent_report_checks_default_and_changed_inputs(restaurant_sample):
    path, _, _ = restaurant_sample
    result = independent_report(path, json.loads(FIXTURE.read_text(encoding="utf8")))
    assert result["roles_exercised"] == result["roles_passing"] == ["recommendation", "restaurant"]
    assert [(case["case"], case["request"]["max_avg_cost_cny"]) for case in result["cases"]] == [
        ("restaurant-80", 80), ("restaurant-120", 120),
        ("recommendation-80", 80), ("recommendation-70", 70),
    ]
    assert all(case["passed"] and case["roles_executed"] == [case["role"]] for case in result["cases"])
