import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from backend.app.services import dianping as dp


def write_dump(path, records):
    with path.open("w", encoding="utf8") as stream:
        print("synthetic header", file=stream)
        for key, row in records:
            print(f"https://example.invalid/shop/{key} ^ {json.dumps(row)}", file=stream)


@pytest.fixture
def sample_dir():
    with TemporaryDirectory() as folder:
        yield Path(folder)


def test_lookup_and_filtering(sample_dir, monkeypatch):
    monkeypatch.setitem(dp.SPEC, "cities", {"2": ["北京", 116.4, 39.9, 1]})
    (sample_dir / "city.txt").write_text("北京=2", encoding="utf8")
    shops, reviews = [], []
    for key, count, cost in [("101", 10, 80), ("102", 9, 90), ("103", 10, 0)]:
        shop = {str(i): "" for i in range(22)}
        shop.update({"0": key, "1": "合成同名店", "2": "2", "7": "示例路",
                     "16": "39.9", "17": "116.4", "18": "火锅", "19": str(cost)})
        shops.append((key, shop))
        for i in range(count + 1):
            reviews.append((key, dict(restId=int(key), time=123, rate=-1, flavor=2,
                                      environment=1, service=2, cost=0, stage=-1, waiting=-1,
                                      content="合成 ^ 评论" if i else "  ")))
    write_dump(sample_dir / "businesses.txt", shops)
    write_dump(sample_dir / "reviews.txt", reviews)
    path = sample_dir / "test.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        dp.populate(db, sample_dir)
        assert db.execute("SELECT count(*) FROM review").fetchone()[0] == 10
    provider = dp.DianpingSnapshotProvider(path)
    version = dp.SPEC["snapshot_id"]
    assert provider.get_business(version, "101")["avg_cost_cny"] == 80
    assert provider.get_business(version, "102") is None
    assert provider.get_business(version, "103") is None
    assert provider.get_review(version, 2) is None
    row = provider.get_review(version, 3)
    assert row["business_id"] == "101" and row["content"] == "合成 ^ 评论"
    with pytest.raises(ValueError, match="version"):
        provider.get_review("wrong", 3)


def test_reject_mismatched_review(sample_dir):
    write_dump(sample_dir / "reviews.txt", [("101", {"restId": 102})])
    with pytest.raises(ValueError, match="line 2"):
        list(dp.reviews(sample_dir, {"101"}))


def test_invalid_source_preserves_snapshot(sample_dir, monkeypatch):
    path = sample_dir / "existing.sqlite3"
    path.write_bytes(b"prior")
    monkeypatch.setattr(dp, "DB", path)
    (sample_dir / "businesses.txt").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="Wrong input version"):
        dp.build(sample_dir)
    assert path.read_bytes() == b"prior"



@pytest.mark.parametrize("fail", [False, True])
def test_stage_with_destination_permissions(sample_dir, monkeypatch, fail):
    target = sample_dir / "processed" / "snapshot.sqlite3"
    target.parent.mkdir()
    target.write_bytes(b"previous")
    monkeypatch.setattr(dp, "DB", target)
    monkeypatch.setitem(dp.SPEC, "sha256", {})

    def populate(db, raw):
        staged = Path(db.execute("PRAGMA database_list").fetchone()[2])
        assert staged.parent.resolve() == target.parent.resolve() and staged != target
        assert target.read_bytes() == b"previous"
        db.execute("CREATE TABLE example (id INTEGER)")
        if fail:
            raise ValueError("import interrupted")

    monkeypatch.setattr(dp, "populate", populate)
    if fail:
        with pytest.raises(ValueError, match="interrupted"):
            dp.build(sample_dir)
        assert target.read_bytes() == b"previous"
    else:
        dp.build(sample_dir)
        with closing(sqlite3.connect(target)) as db:
            assert db.execute("SELECT count(*) FROM example").fetchone() == (0,)
    assert list(target.parent.iterdir()) == [target]
