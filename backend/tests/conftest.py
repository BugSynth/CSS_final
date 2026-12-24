import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

@pytest.fixture
def restaurant_sample():
    data = json.loads(Path(__file__).with_name("fixtures").joinpath("day1.json").read_text("utf8"))
    with TemporaryDirectory() as folder:
        path = Path(folder) / "sample.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE metadata(snapshot_id, source_type);
                CREATE TABLE business(business_id, name, city, cuisine, avg_cost_cny, latitude, longitude);
                CREATE TABLE review(review_id, business_id, time_ms, content);
            """)
            db.execute("INSERT INTO metadata VALUES (?, 'synthetic')", (data["snapshot_id"],))
            db.executemany("""INSERT INTO business VALUES
                (:business_id,:name,:city,:cuisine,:avg_cost_cny,31.23,121.47)""", data["businesses"])
            db.execute("UPDATE business SET latitude=32 WHERE business_id='s100'")
            db.executemany("INSERT INTO review VALUES (:review_id,:business_id,:time_ms,:content)", data["reviews"])
        yield path, data["snapshot_id"], {case["id"]: case for case in data["cases"]}
