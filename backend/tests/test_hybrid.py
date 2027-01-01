"""Contract tests for hybrid sessions, independent of the large snapshot or online models."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration.local import SNAPSHOT_ID, SCORING
from backend.app.orchestration.criteria import legacy_replay, V2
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


def test_review_counts_are_verified_against_snapshot(client, snapshot):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE review SET content='包间安静。大厅很安静。' WHERE review_id=2")
    view = run(client, "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。")
    data = view["insights"]
    f = next(x for x in data["review_features"] if x["aspect"] == "安静" and x["business_id"] == "s80")
    assert (f["positive"], f["negative"], f["mixed"], f["limited"]) == (2, 0, 0, 0)
    f.update(positive=1, negative=1)
    assert probe(client, view, insights=data) == "FAIL"


@pytest.mark.parametrize("positive,negative,mixed,expected", [
    (1, 0, 0, "UNKNOWN"), (2, 0, 0, "PASS"), (2, 1, 0, "UNKNOWN"),
    (3, 1, 0, "UNKNOWN"), (4, 1, 0, "PASS"), (10, 1, 0, "PASS"),
    (1, 4, 0, "FAIL"), (3, 1, 1, "UNKNOWN"), (4, 0, 1, "PASS"),
])
def test_review_majority_and_dedup(positive, negative, mixed, expected):
    from backend.app.services.reviews import _features

    texts = ["服务好"] * positive + ["服务差"] * negative + ["服务好。不过服务差"] * mixed
    samples = [(str(i), str(i) + text, 0) for i, text in enumerate(texts)]
    samples.append(("duplicate", " 0 服务好", 0))
    feature, = _features("shop", samples, direct=True)
    assert (feature.positive, feature.negative, feature.mixed) == (positive, negative, mixed)
    assert feature.verdict == expected


def test_direct_review_scope():
    from backend.app.services.reviews import _features

    texts = ["比五层的那些餐厅安静多了", "人少，所以比较安静", "包房很安静",
             "这里比较安静", "隔壁的服务好。这里性价比高，这家店不错"]
    features = {f.aspect: f for f in _features("shop", [(str(i), t, 0) for i,t in enumerate(texts)], direct=True)}
    quiet = features["安静"]
    assert (quiet.verdict, quiet.positive, quiet.limited) == ("UNKNOWN", 1, 3)
    assert features["性价比"].positive == features["服务"].limited == 1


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
                                       ("unserved",320), ("conflict",320), ("three",60)])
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
            if i==at or (case=="conflict" and i<300) or (case=="three" and i in (19,39,40)):
                word = "安静" if i==at or case=="three" else "特别吵"
                reviews.extend([(i*2+2,k,1,"大厅"+word), (i*2+3,k,2,"就餐环境"+word)])
        db.executemany("INSERT INTO review VALUES(?,?,?,?)", reviews)
    prefs = {"本帮菜": 1, "安静": 1}
    members = [Member(member_id="甲",preferences=prefs)]
    if case=="unserved":
        members = [Member(member_id="甲",preferences={"本帮菜":1}), Member(member_id="乙",preferences={"安静":1})]
    request = GroupRequest(city="上海", original_text="上海聚餐", members=members)
    search = SessionSearch(request, SNAPSHOT_ID, snapshot)
    sample = search.finish(search.first())
    if case.startswith("full"):
        with legacy_replay(V2):
            old = SessionSearch(request, SNAPSHOT_ID, snapshot)
            assert old.finish(old.first()).sampling_manifest.selected_ids == ids[:size]
        size = 300  # Only one full option. End the additional search at the checkpoint.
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
    assert "期望人均匹配 75.0%" in best["reason"]
    assert best["quality_score"] == 25 and best["composite_score"] == 70


@pytest.mark.parametrize("field", ["quality_score", "composite_score", "quality_fields"])
def test_three_scores_round_trip_and_tampering(client, field):
    v = run(client, "上海两人聚餐，甲喜欢本帮菜和安静，人均最多120元。")
    rec = v["recommendation"]
    top = rec["ranking"][0]
    assert set(top["quality_fields"]) == {"flavor", "service"}
    assert top["composite_score"] == pytest.approx(.6*top["group_score"] + .4*top["quality_score"])
    assert client.get(f"/api/sessions/{v['session_id']}").json()["recommendation"] == rec
    top[field] = {"service": 25} if field == "quality_fields" else 1
    assert probe(client, v, recommendation=rec) == "FAIL"


def test_allergy_only_orders_by_quality_without_clearing_restrictions(client):
    v = run(client, "上海两人聚餐，甲花生过敏，人均最多120元。")
    rec = v["recommendation"]
    assert not rec["ranking"]
    best, second, unknown = rec["pending"]
    assert best["business_id"] == "s100" and best["quality_score"] > second["quality_score"]
    assert best["group_score"] is None and best["composite_score"] is None
    assert "quality_fields" not in unknown
    best["quality_score"] = 1
    assert probe(client, v, recommendation=rec) == "FAIL"


def test_dish_highlights_sources():
    from backend.app.orchestration.review_dishes import dish_highlights
    assert dish_highlights("{汤=2,茶=3, 汤=1,鱼=0}", []) == [
        {"name":"茶","count":3,"source":"dishes"}, {"name":"汤","count":2,"source":"dishes"}]
    reviews = [(1,"点了宫保鸡丁"), (2,"点了宫保鸡丁"), (3,"宫保鸡丁很好吃")]
    assert not dish_highlights(None, reviews[:2])
    assert dish_highlights(None, reviews) == [{"name":"宫保鸡丁","count":2,"source":"reviews"}]


@pytest.mark.parametrize("category,alias", [("日料", "日本料理"), ("日本料理", "日料")])
def test_verified_alias_across_retrieval_scoring_and_audit(snapshot, client, category, alias):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET cuisine=? WHERE business_id='s80'", (category,))
    avoid = run(client, f"上海两人，甲不吃{alias}，乙喜欢环境好，人均最多300元")
    assert "s80" in {d["business_id"] for d in avoid["recommendation"]["rejected"]}
    want = run(client, f"上海两人，必须吃{alias}，甲喜欢{alias}，乙喜欢环境好，人均最多300元")
    # This fixture has no environment evidence for the second diner.
    assert "s80" in {d["business_id"] for d in want["recommendation"]["pending"]}
    confirmed = run(client, f"上海两人，必须吃{alias}，甲喜欢{alias}，乙喜欢{category}，人均最多300元")
    assert "s80" in {d["business_id"] for d in confirmed["recommendation"]["ranking"]}
    assert any(m["business_id"] == "s80" and m["preference"] == alias and m["verdict"] == "PASS"
               for m in want["insights"]["matches"])


def test_offline_origin_distance_and_map_batch(client, snapshot, monkeypatch):
    from backend.app.services.dianping import SnapshotReader
    view = run(client, "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多120元，以门店编号s80为起点，直线距离2公里内。")
    req = view["request"]
    assert req["origin"]["coordinate_system"] == SNAPSHOT_ID and req["max_distance_m"] == 2000
    assert req["max_avg_cost_cny"] == 120
    assert all(r["business_id"] != "s100" for r in view["recommendation"]["ranking"])
    shop = next(s for s in view["insights"]["candidates"] if s["business_id"] == "s80")
    assert shop["distance_m"] == 0
    url = "/api/runs/" + view["run_id"] + "/locations"
    monkeypatch.setattr(SnapshotReader, "get_review", lambda *args: pytest.fail("map read a review"))
    response = client.get(url, params={"business_id": "s80"})
    assert response.status_code == 200
    place, = response.json()["places"]
    assert place["business_id"] == "s80" and not place["pending"]
    assert "reviews" not in place and "evidence_refs" not in place
    for ids,status in [(["s80","s80"],422), (["s80","s100"],404), (list("1234567"),422)]:
        assert client.get(url, params={"business_id":ids}).status_code == status
    assert client.get("/api/runs/unknown/locations?business_id=s80").status_code == 404
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET longitude=100 WHERE business_id='s80'")
    assert client.get(url+"?business_id=s80").status_code == 409


def test_route_is_not_straight_line_and_must_be_resolved(client):
    v = client.post("/api/sessions", json={"mode":"local",
        "message":"上海两人，甲喜欢本帮菜，乙喜欢安静，从门店编号s80出发，步行15分钟以内。"}).json()
    def reply(view, text):
        return client.post("/api/sessions/"+view["session_id"]+"/messages",
                           json={"message":text, "request_version":view["request_version"]}).json()
    assert v["status"] == "waiting" and v["request"]["origin"]
    assert v["request"]["max_distance_m"] is None and v["request"]["max_avg_cost_cny"] is None
    assert "步行" in str(v["request"]["pending_questions"])
    still = reply(v,"人均最多100元")
    assert still["status"] == "waiting" and "步行" in str(still["request"]["pending_questions"])
    done = reply(still,"改按直线距离2公里")
    assert done["verification"]["verdict"] == "PASS" and done["request"]["max_distance_m"] == 2000
    changed = reply(done,"从未知地点出发")
    assert changed["status"] == "waiting" and not changed["request"]["origin"]
    assert reply(changed,"取消距离限制")["verification"]["verdict"] == "PASS"


def test_map_pending_and_unusable_coordinates(client, snapshot):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET longitude=0, latitude=0 WHERE business_id='s100'")
    v = run(client,"上海两人，甲花生过敏，乙喜欢本帮菜，人均最多120元。")
    url = "/api/runs/"+v["run_id"]+"/locations"
    response = client.get(url, params={"business_id":["s100","s80"]})
    assert response.status_code == 200
    place, = response.json()["places"]
    assert place["pending"] and place["business_id"] == "s80"


def test_unique_same_city_origin_and_distance_units(client, snapshot):
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET name='河畔小馆' WHERE business_id='s80'")
    v = run(client, "上海两人，甲喜欢本帮菜，乙喜欢安静，从河畔小馆出发，直线距离两公里。")
    assert v["request"]["max_distance_m"] == 2000
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET name='河畔小馆' WHERE business_id='s100'")
    for msg in ["上海两人，从河畔小馆出发，距离五百米", "北京两人，以门店编号s80为起点，距离2公里",
                "上海两人，以门店编号s80为起点，距离-2公里"]:
        data = client.post("/api/sessions", json={"mode":"local","message":msg}).json()
        assert data["status"] == "waiting" and not data["insights"]


def test_tied_quality_prefers_affordable_verified_shop_and_rejects_reordering(client, snapshot):
    # Lexicographic IDs previously put s100 ahead of s80.
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE business SET cuisine='本帮菜', flavor=10, service=10, environment=10")
    view = run(client, "上海两人，甲想吃本帮菜，人均最多120元。")
    ranking = view["recommendation"]["ranking"]
    assert [d["business_id"] for d in ranking] == ["s80", "s100"]
    assert ranking[0]["quality_score"] == ranking[1]["quality_score"]
    ranking.reverse()
    assert probe(client, view, recommendation=view["recommendation"]) == "FAIL"


def test_hidden_quality_and_savings_still_require_fresh_evidence(snapshot):
    ids = sorted(map(str, range(32)), key=lambda k: (_digest(SNAPSHOT_ID, 0, k), k))
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("DELETE FROM business")
        db.execute("DELETE FROM review")
        db.executemany("""INSERT INTO business(business_id,city,name,cuisine,avg_cost_cny,flavor,service,environment)
                           VALUES(?, '上海', ?, '川菜', ?, ?, ?, ?)""", [
            (k, "店"+k, 65 if i==31 else 30 if i==30 else 60, i, i, i)
            for i,k in enumerate(ids)])
    req = GroupRequest(city="上海",original_text="三人聚餐",max_avg_cost_cny=60,
                       members=[Member(member_id="甲", preferences={"川菜": 1})])
    search = SessionSearch(req,SNAPSHOT_ID,snapshot)
    before = search.first()
    assert before.sampling_manifest.selected_ids == ids[:20]
    after = search.finish(before)
    selected = after.sampling_manifest.selected_ids
    assert selected[:20] == ids[:20] and ids[30] in selected and ids[31] not in selected
    assert len(selected) <= 25
    assert any(m.business_id == ids[30] and m.verdict == "PASS" for m in after.matches)
    assert any(e.business_id == ids[30] and e.field == "flavor" for e in after.evidence)


def test_meal_first_is_a_retrieval_hint_only(snapshot):
    from backend.app.orchestration.criteria import meal_first, snack_category
    from backend.app.orchestration.reuse import dependency_key

    req = GroupRequest(city="上海", original_text="三个人吃午饭", members=[Member(member_id="甲")])
    cafe = req.model_copy(update={"original_text": "三个人吃午饭\n改成喝咖啡吃甜点"})
    assert meal_first(req) and not meal_first(cafe)
    assert dependency_key(req) != dependency_key(cafe)
    assert snack_category("酒吧") and snack_category("面包西点") and not snack_category("茶餐厅")
    ids = sorted(map(str,range(30)),key=lambda k: (_digest(SNAPSHOT_ID,0,k),k))
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("DELETE FROM business")
        db.executemany("""INSERT INTO business(business_id,city,name,cuisine,avg_cost_cny)
                           VALUES(?, '上海', ?, ?, 50)""", [
            (k, "店"+k, "甜品饮料" if i<5 else "家常菜") for i,k in enumerate(ids)])
    search = SessionSearch(req,SNAPSHOT_ID,snapshot)
    assert search.first().sampling_manifest.selected_ids == ids[5:25]
    assert search.general[-5:] == ids[:5]
    assert SessionSearch(cafe,SNAPSHOT_ID,snapshot).first().sampling_manifest.selected_ids == ids[:20]
