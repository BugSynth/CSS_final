"""Contract tests for hybrid sessions, independent of the large snapshot or online models."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration.local import SNAPSHOT_ID, SCORING
from backend.app.orchestration.sampling import SessionSearch
from backend.app.schemas.contracts import GroupRequest, Member
from backend.app.services.search import _digest


@pytest.fixture
def snapshot(restaurant_sample):
    path, _, _ = restaurant_sample
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE metadata SET snapshot_id=?,source_type='dianping_snapshot'", (SNAPSHOT_ID,))
        for name in ("flavor", "service", "environment"):
            db.execute(f"ALTER TABLE business ADD COLUMN {name} REAL")
        db.execute("UPDATE business SET flavor=10,service=10,environment=10 WHERE business_id='s80'")
        db.execute("UPDATE business SET flavor=20,service=20,environment=20 WHERE business_id='s100'")
    return path


@pytest.fixture
def client(snapshot, tmp_path):
    with TestClient(create_app(session_path=tmp_path/"sessions.db", snapshot_path=snapshot)) as http:
        yield http


def run(client, msg):
    response = client.post("/api/sessions", json={"message": msg, "mode": "local"})
    assert response.status_code == 201
    view = response.json()
    assert view["verification"]["verdict"] == "PASS"
    assert view["scoring_config_version"] == SCORING
    return view


def probe(client, v, **inputs):
    ctx = {k: v[k] for k in ("session_id", "run_id", "request_version", "snapshot_id")}
    r = client.post("/api/agents/verification/runs?mode=local&from_session=true",
                    json={"context": dict(ctx, task_id="probe"), **inputs}).json()
    return r["data"]["verdict"]


@pytest.mark.parametrize("answer,first", [("优先川菜", "s100"), ("本帮菜", "s80"), ("都可以", "s100")])
def test_conflict_and_reply(client, answer, first):
    v = run(client, "上海两人聚餐，甲喜欢本帮菜，乙喜欢川菜，人均最多120元。")
    assert v["status"] == "waiting" and v["stop_reason"] == "ask_user"
    q, = v["request"]["pending_questions"]
    assert "本帮菜可选" in q and "川菜可选" in q
    assert probe(client, v) == "PASS"
    assert client.get(f"/api/runs/{v['run_id']}/evidence/s80").status_code == 200
    reply = client.post(f"/api/sessions/{v['session_id']}/messages",
                        json={"message": answer, "request_version": 1}).json()
    assert reply["status"] == "completed" and not reply["request"]["pending_questions"]
    assert reply["request"]["members"] == v["request"]["members"]
    assert reply["request"]["max_avg_cost_cny"] == 120
    assert reply["recommendation"]["ranking"][0]["business_id"] == first
    assert reply["verification"]["verdict"] == "PASS"


def test_quiet_evidence_is_not_just_a_room(client, snapshot):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE review SET content='包间很安静。' WHERE review_id=2")
    v = run(client, "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。")
    assert not v["recommendation"]["ranking"] and v["status"] == "waiting"
    m = next(m for m in v["insights"]["matches"] if m["preference"] == "安静")
    assert m["verdict"] == "UNKNOWN"
    m["verdict"] = "PASS"
    assert probe(client, v, insights=v["insights"]) == "FAIL"


def test_secondary_order_and_independent_audit(client, snapshot):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET cuisine='本帮菜' WHERE business_id='s100'")
    v = run(client, "上海两人聚餐，甲喜欢本帮菜，人均最多120元。")
    rec = v["recommendation"]
    assert [d["business_id"] for d in rec["ranking"]] == ["s100","s80"]
    assert all(d["group_score"] == 100 for d in rec["ranking"])
    assert any(":flavor:" in ref for ref in rec["ranking"][0]["evidence_refs"])
    rec["ranking"].reverse()
    assert probe(client, v, recommendation=rec) == "FAIL"
    rec["ranking"].reverse()
    rec["ranking"][0]["reason"] += "篡改"
    assert probe(client, v, recommendation=rec) == "FAIL"
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET flavor=1, service=1, environment=1 WHERE business_id='s100'")
    assert probe(client, v) == "FAIL"


def test_explicit_beats_quality_and_budget_never_relaxes(client):
    v = run(client, "上海两人聚餐，甲喜欢本帮菜，人均最多120元。")
    assert v["recommendation"]["ranking"][0]["business_id"] == "s80"
    v = run(client, "上海两人聚餐，甲喜欢川菜，人均最多80元。")
    assert v["status"] == "waiting"
    assert all(r["avg_cost_cny"] <= 80 for r in v["insights"]["candidates"])
    assert "s100" not in v["insights"]["sampling_manifest"]["selected_ids"]


@pytest.mark.parametrize("case,size", [("full20",20), ("full40",40), ("partial",300),
                                       ("unserved",320), ("conflict",320)])
def test_stopping_boundaries(snapshot, case, size):
    ids = sorted((str(i) for i in range(340)), key=lambda k: (_digest(SNAPSHOT_ID, 0, k), k))
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("DELETE FROM business")
        db.execute("DELETE FROM review")
        db.executemany("INSERT INTO business(business_id,city,name,cuisine,avg_cost_cny) VALUES(?, '上海', '测试', '本帮菜', 50)",
                       [(k,) for k in ids])
        at = {"full20": 19, "full40": 39, "unserved": 300, "conflict": 300}.get(case)
        reviews = []
        for i,k in enumerate(ids):
            if i==at or (case=="conflict" and i<300):
                word = "安静" if i==at else "特别吵"
                reviews.extend([(i*2+2,k,1,"大厅"+word), (i*2+3,k,2,"就餐环境"+word)])
        db.executemany("INSERT INTO review VALUES(?,?,?,?)", reviews)
    prefs = {"本帮菜": 1, "安静": 1}
    members = [Member(member_id="甲",preferences=prefs)]
    if case=="unserved":
        members = [Member(member_id="甲",preferences={"本帮菜":1}), Member(member_id="乙",preferences={"安静":1})]
    request = GroupRequest(city="上海", original_text="上海聚餐", members=members)
    search = SessionSearch(request, SNAPSHOT_ID, snapshot)
    sample = search.finish(search.first())
    assert sample.sampling_manifest.selected_ids == ids[:size]
    assert len(set(e.evidence_id for e in sample.evidence)) == len(sample.evidence)



def test_partial_with_conflicting_alternative_and_reply(client, snapshot):
    # Both shops have a supported cuisine. Only one has explicit negative noise evidence.
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET cuisine='本帮菜' WHERE business_id='s100'")
        db.execute("UPDATE review SET content='普通的一餐' WHERE business_id='s80'")
        db.execute("UPDATE review SET content='特别吵' WHERE review_id=4")
        db.execute("INSERT INTO review VALUES(5,'s100',2,'大厅太吵')")
    v = run(client, "上海两人聚餐，甲喜欢本帮菜和安静，人均最多120元。")
    assert v["status"] == "completed"
    first, other = v["recommendation"]["ranking"]
    assert first["group_score"] == other["group_score"] == 50
    assert first["business_id"] == "s80" and "安静（未知）" in first["reason"]
    assert "安静（冲突）" in other["reason"]
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE review SET content='很吵' WHERE review_id=2")
        db.execute("UPDATE review SET content='真的太吵' WHERE review_id=3")
    v = run(client, "上海两人聚餐，甲喜欢本帮菜和安静，人均最多120元。")
    assert v["status"] == "waiting" and "安静" in v["request"]["pending_questions"][0]
    resumed = client.post(f"/api/sessions/{v['session_id']}/messages",
                          json={"request_version": 1, "message": "接受部分匹配"}).json()
    assert resumed["status"] == "completed" and not resumed["request"]["pending_questions"]
    assert resumed["request"]["members"] == v["request"]["members"]
    assert "安静（冲突）" in resumed["recommendation"]["ranking"][0]["reason"]


def test_target_only_changes_reference_score(client):
    view = run(client, "上海两人聚餐，甲喜欢本帮菜，人均60元，最多120元。")
    assert view["request"]["target_avg_cost_cny"] == 60
    best = view["recommendation"]["ranking"][0]
    assert best["business_id"] == "s80" and best["group_score"] == 100
    assert "同分参考分" in best["reason"]
