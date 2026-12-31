import hashlib
import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration.local import SNAPSHOT_ID
from backend.app.orchestration.criteria import legacy_replay
from backend.app.services.dianping import DB
from backend.app.schemas.contracts import RecommendationSet
from backend.tests.legacy_allergy import menu_only

MESSAGE = "上海两人聚餐，甲喜欢本帮菜，乙花生过敏，人均最多80元。"


@pytest.fixture
def client(restaurant_sample, tmp_path):
    path, _, _ = restaurant_sample
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE metadata SET snapshot_id=?,source_type='dianping_snapshot'", (SNAPSHOT_ID,))
        db.execute("ALTER TABLE business ADD COLUMN dishes TEXT")
        db.execute("UPDATE business SET dishes=? WHERE business_id='s80'",
                   ("{花生虾=3, 花生虾=5, 花生汤=1, 宫保鸡丁=2, 清炒菜心=4, 花生饼=0}",))
        db.execute("UPDATE business SET dishes='{担担面=4}' WHERE business_id='s100'")
    with TestClient(create_app(session_path=tmp_path / "sessions.db", snapshot_path=path)) as api:
        yield api


def create(client, message=MESSAGE):
    result = client.post("/api/sessions", json={"mode": "local", "message": message})
    assert result.status_code == 201
    view = result.json()
    assert view["verification"]["verdict"] == "PASS", view["verification"]
    return view


def test_pending_ranking_and_annotations(client):
    message = MESSAGE.replace("80", "120")
    view = create(client, message)
    rec = view["recommendation"]
    assert rec == create(client, message)["recommendation"]
    assert not rec["ranking"]
    assert [(x["business_id"], x["group_score"]) for x in rec["pending"]] == [
        ("s80", 100), ("s100", 0), ("s0", None)]
    for d in rec["pending"]:
        assert d["constraints"]["restrictions"] == "UNKNOWN"
        assert d["reason"].startswith("【过敏待核实】")
        assert "硬约束通过" not in d["reason"]
    a, b, c = (d["allergy"] for d in rec["pending"])
    assert a["dish_count"] == 4 and a["explicit_count"] == 2 and a["possible_count"] == 1
    assert set(a["alerts"][0]["explicit"]) == {"花生汤", "花生虾"}
    assert a["alerts"][0]["possible"] == ["宫保鸡丁"]
    assert b["alerts"][0]["status"] == "possible"
    assert c["alerts"][0]["status"] == "no_data"
    assert a["source_ref"] == f"{SNAPSHOT_ID}:s80:dishes:0"
    assert a["version"] == "allergen-v1"


def test_multiple_members_and_unmatched_names(client):
    view = create(client, "上海三人聚餐，甲虾过敏，乙花生过敏，丙牛奶过敏，人均最多80元。")
    rec = view["recommendation"]
    assert not rec["ranking"] and all(d["group_score"] is None for d in rec["pending"])
    # Prefer the sampled shop with a verified price to one missing the hard cap evidence.
    assert [d["business_id"] for d in rec["pending"]] == ["s80", "s0"]
    assert rec["pending"][0]["composite_score"] is None
    assert "quality_fields" not in rec["pending"][1]
    info = rec["pending"][0]["allergy"]
    assert info["explicit_count"] == 2
    assert {a["member_id"]: a["status"] for a in info["alerts"]} == {
        "甲": "explicit", "乙": "explicit", "丙": "no_match"}


@pytest.mark.parametrize("fault", ["allergy", "reason", "pending.order", "bucket", "group_score"])
def test_verifier_rejects_tampering(client, fault):
    view = create(client)
    rec = view["recommendation"]
    first = rec["pending"][0]
    if fault == "bucket":
        rec["ranking"].append(rec["pending"].pop(0))
    elif fault == "pending.order":
        rec["pending"].reverse()
    elif fault == "reason":
        first["reason"] = "无需核实"
    elif fault == "group_score":
        first["group_score"] = 3
    else:
        first["allergy"]["explicit_count"] = 0
    ctx = {k: view[k] for k in ("session_id", "run_id", "request_version", "snapshot_id")}
    response = client.post("/api/agents/verification/runs?mode=local&from_session=true",
                           json={"context": dict(ctx, task_id="audit"), "recommendation": rec}).json()
    assert response["data"]["verdict"] == "FAIL"
    assert any(i["field"] == fault for i in response["data"]["issues"])


@pytest.mark.skipif(not DB.is_file(), reason="Requires dianping-cn-v1")
@legacy_replay()
def test_real_snapshot_replay(tmp_path):
    with TestClient(create_app(session_path=tmp_path / "sessions.db")) as api:
        results = [create(api)["recommendation"] for _ in range(3)]
    assert results[0] == results[1] == results[2]
    rec = results[0]
    assert not rec["ranking"] and len(rec["pending"]) == 20
    review_data = [d["allergy"] for d in rec["pending"] if "review_count" in d["allergy"]]
    assert len(review_data) == 4 and all(a["review_dishes"] for a in review_data)
    current = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(current).hexdigest() == "3976cad5d38e165a0a2b8bbefda7a34e361b2a0c5ebb49ca34518571cd3b5a74"
    rec = menu_only(RecommendationSet.model_validate(rec)).model_dump()
    # Day 7 omitted shops rejected before sampling. Keep its original digest
    # for every other field, and check the new full payload separately.
    assert rec["rejected"] and all(d["constraints"]["max_avg_cost_cny"] == "FAIL" for d in rec["rejected"])
    full = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(full).hexdigest() == "dc070796b6db511659c3e746aced730ae761d847ba1b25b8fd3c123ab4e0f39c"
    payload = json.dumps(dict(rec, rejected=[]), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert rec["scoring_config_version"] == "hybrid-explicit-first-v1"
    assert hashlib.sha256(payload).hexdigest() == "375c4edc34e7e405700ff559b8bd0bdfcbfe9045c4f05d5cf054232b324a2c05"


@pytest.mark.skipif(not DB.is_file(), reason="Requires dianping-cn-v1")
def test_original_allergy_baseline():
    from backend.app.agents import restaurant, recommendation
    from backend.app.agents.requirement.parser import parse
    from backend.app.orchestration.allergy import mark_pending, preference_request
    from backend.app.schemas.api import AgentInput
    from backend.app.schemas.contracts import TaskContext

    ctx = TaskContext(session_id="baseline", run_id="replay", task_id="1",
                      request_version=1, snapshot_id=SNAPSHOT_ID)
    req = parse(AgentInput(context=ctx, message=MESSAGE)).data
    sample_req = preference_request(req)
    data = restaurant.run(ctx, sample_req).data
    result = recommendation.run(ctx, sample_req, data)
    mark_pending(result, req, DB, SNAPSHOT_ID)
    full = json.dumps(result.data.model_dump(), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(full).hexdigest() == "77ed60873af61c1a26650c37e1eccb3963ed3db88514c9e492d585f18e6e933d"
    payload = json.dumps(dict(result.data.model_dump(), rejected=[]), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(payload).hexdigest() == "97ad4ab9309be0f1ce5b1a0cb492fb1f8bce3dc2527591132bad85463f030a97"


def test_missing_menu_rebuilds_from_own_sample_and_checks_sources(client, restaurant_sample):
    path, _, _ = restaurant_sample
    long_review = "风景很好。" * 65 + "点了宫保鸡丁、花生汤，蘸料还放了花生。"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE business SET dishes='{}' WHERE business_id='s80'")
        db.execute("UPDATE review SET content=? WHERE review_id=2", (long_review,))
        db.execute("UPDATE review SET content='花生汤和花生汤都喝了。' WHERE review_id=3")
        db.execute("UPDATE review SET content='花生虾好吃' WHERE review_id=4")
    view = create(client, MESSAGE.replace("80", "120"))
    rec = view["recommendation"]
    assert not rec["ranking"]
    dishes = {item["business_id"]: item for item in rec["pending"]}
    assert "review_dishes" not in dishes["s100"]["allergy"]  # native dish data takes priority
    info = dishes["s80"]["allergy"]
    assert info["review_dishes"] == {"花生汤": [2, 3], "宫保鸡丁": [2]}
    assert info["ingredient_mentions"] == {"花生": [2]}
    assert info["review_count"] == 2
    assert info["version"] == "allergen-v1+review-dishes-v1"
    assert info["source_ref"] == f"{SNAPSHOT_ID}:s80:review-dishes-v1"
    assert (info["dish_count"], info["explicit_count"], info["possible_count"]) == (2, 1, 1)
    assert dishes["s80"]["constraints"]["restrictions"] == "UNKNOWN"
    assert "风景很好" not in json.dumps(view, ensure_ascii=False)
    detail = client.get(f"/api/runs/{view['run_id']}/evidence/s80").json()
    excerpt = next(r["excerpt"] for r in detail["reviews"] if r["review_id"] == 2)
    assert "花生汤" in excerpt and len(excerpt) <= 240
    ctx = {k: view[k] for k in ("session_id", "run_id", "request_version", "snapshot_id")}
    info["review_dishes"]["花生汤"] = [4]
    result = client.post("/api/agents/verification/runs?mode=local&from_session=true",
                         json={"context": dict(ctx, task_id="audit"), "recommendation": rec}).json()
    assert result["data"]["verdict"] == "FAIL"
    assert any(i["field"] == "allergy" for i in result["data"]["issues"])


def test_review_rules_are_stable_and_do_not_invent_dishes():
    from backend.app.orchestration.review_dishes import extract
    samples = [(11, "我对花生过敏，没点花生汤。隔壁的红烧肉。"),
               (10, "没有花生，没放花生，不含花生，花生汤售罄。"),
               (5, "吃了胡萝卜蛋糕、胡萝卜蛋糕。"),
               (8, " 吃了胡萝卜蛋糕、胡萝卜蛋糕。 "),
               (14, "蘸料含花生。")]
    expected = (4, {"胡萝卜蛋糕": [5]}, {"花生": [14]})
    assert extract(samples, ["花生"]) == extract(reversed(samples), ["花生"]) == expected
    assert extract([(2, "仅有花生碎")], ["花生"]) == (1, {}, {"花生": [2]})
    assert extract([(2, "服务很好")], ["花生"]) == (1, {}, {})
