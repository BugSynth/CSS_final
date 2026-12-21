import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from backend.app.schemas.contracts import GroupRequest, Origin
from backend.app.services.search import search_restaurants


@pytest.fixture
def sample():
    data = json.loads(Path(__file__).with_name("fixtures").joinpath("day1.json").read_text("utf8"))
    with TemporaryDirectory() as folder:
        path = Path(folder) / "sample.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE metadata(snapshot_id, source_type);
                CREATE TABLE business(business_id, name, city, cuisine, avg_cost_cny, latitude, longitude);
                CREATE TABLE review(review_id, business_id);
            """)
            db.execute("INSERT INTO metadata VALUES (?, 'synthetic')", (data["snapshot_id"],))
            db.executemany("""INSERT INTO business VALUES
                (:business_id,:name,:city,:cuisine,:avg_cost_cny,31.23,121.47)""", data["businesses"])
            db.execute("UPDATE business SET latitude=32 WHERE business_id='s100'")
            db.executemany("INSERT INTO review VALUES (:review_id,:business_id)", data["reviews"])
        yield path, data["snapshot_id"], {case["id"]: case for case in data["cases"]}


def test_budget_and_same_name_evidence(sample):
    path, version, cases = sample
    req = GroupRequest(**cases["normal"]["request"])
    for case in ("normal", "budget_change"):
        item = cases[case]
        req = GroupRequest(**(req.model_dump() | item.get("reply", {})))
        result = search_restaurants(req, version, path=path)
        assert set(result.sampling_manifest.selected_ids) == set(item["expected"]["eligible"])
        assert result.pending_ids == item["expected"]["pending"]
        owners = {e.review_id: e.business_id for e in result.evidence if e.review_id}
        assert owners == ({2: "s80", 3: "s80"} if case == "normal"
                          else {2: "s80", 3: "s80", 4: "s100"})
        assert "安静。" not in result.model_dump_json()


def test_stable_limits_and_empty_pool(sample):
    path, version, cases = sample
    req = GroupRequest(**cases["normal"]["request"])
    req.max_avg_cost_cny = 120
    args = dict(seed=33, limit=1, review_limit=1, path=path)
    result = search_restaurants(req, version, **args)
    assert result == search_restaurants(req, version, **args)
    assert result.sampling_manifest.truncated
    assert result.sampling_manifest.eligible_count == 2
    assert sum(bool(e.review_id) for e in result.evidence) == 1
    req.required_cuisines = ["火锅"]
    assert not search_restaurants(req, version, **args).candidates
    req.city = "北京"
    req.required_cuisines = []
    assert not search_restaurants(req, version, **args).candidates


def test_distance_and_unknown_grid(sample):
    path, version, cases = sample
    case = cases["missing_origin"]
    req = GroupRequest(**case["request"])
    with pytest.raises(ValueError, match="origin"):
        search_restaurants(req, version, path=path)
    req.origin = Origin(**case["reply"]["origin"])
    req.pending_questions = []
    result = search_restaurants(req, version, path=path)
    assert sorted(result.sampling_manifest.selected_ids) == ["s0", "s80"]
    assert all(c.distance_m == 0 for c in result.candidates)
    req.origin.coordinate_system = "unverified"
    assert search_restaurants(req, version, path=path).pending_ids == ["s0", "s100", "s80"]


def test_invalid_version_limits_and_restrictions(sample):
    path, version, cases = sample
    req = GroupRequest(**cases["normal"]["request"])
    with pytest.raises(ValueError, match="version"):
        search_restaurants(req, "wrong", path=path)
    with pytest.raises(ValueError, match="positive"):
        search_restaurants(req, version, path=path, limit=0)
    req.members[0].restrictions = ["花生过敏"]
    result = search_restaurants(req, version, path=path)
    assert not result.candidates and result.pending_ids == ["s0", "s80"]
