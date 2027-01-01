"""Build the offline three-city snapshot and expose read-only evidence lookups."""
import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import mkstemp

ROOT = Path(__file__).resolve().parents[3]
SPEC = json.loads((ROOT / "data/manifests/dianping.json").read_text(encoding="utf8"))
DB = ROOT / "data/processed/dianping.sqlite3"


def records(path):
    with path.open("rb") as stream:
        next(stream)  # dump header, counted in physical line numbers
        for line_no, line in enumerate(stream, 2):
            url, payload = line.split(b" ^ ", 1)
            yield line_no, url.rsplit(b"/", 1)[-1].decode(), payload


def businesses(raw):
    cities = {}
    for line in (raw / "city.txt").read_text(encoding="utf8").splitlines():
        if "=" in line:
            name, code = line.strip().split("=", 1)
            cities[code] = name
    for line, key, payload in records(raw / "businesses.txt"):
        d = json.loads(payload)
        if d.get("2") not in SPEC["cities"]:
            continue
        city, x, y, _ = SPEC["cities"][d["2"]]
        if key != d["0"] or cities[d["2"]] != city:
            raise ValueError(f"Business key mismatch on line {line}")
        if any(d[k].strip() in ("", "{}", "[]", "null", "-1") for k in ("1", "7", "18")):
            continue
        try:
            lat, lng, cost = (float(d[k]) for k in ("16", "17", "19"))
        except ValueError:
            continue
        if abs(lat-y) < 1 and abs(lng-x) < 1 and cost > 0:
            yield (key, line, city, d["1"], d["7"], d["18"], lat, lng, cost,
                   d["3"], d["4"], d["5"], d["6"], d["11"], d["12"], d["13"],
                   d["14"] or None, d["20"], d["21"])


def reviews(raw, keys):
    for line, key, payload in records(raw / "reviews.txt"):
        if key not in keys:
            continue
        d = json.loads(payload)
        if key != str(d["restId"]):
            raise ValueError(f"Review key mismatch on line {line}")
        if d["content"].strip():
            yield (line, key, d["time"], d["content"], d["rate"], d["flavor"],
                   d["environment"], d["service"], d["cost"], d["stage"], d["waiting"])


def populate(db, raw):
    db.executescript("""
        CREATE TABLE metadata(snapshot_id TEXT, source_type TEXT);
        CREATE TABLE business(
            business_id TEXT PRIMARY KEY, source_line INTEGER, city TEXT, name TEXT,
            address TEXT, cuisine TEXT, latitude REAL, longitude REAL, avg_cost_cny REAL,
            score REAL, flavor REAL, environment REAL, service REAL, dishes TEXT,
            atmosphere TEXT, special TEXT, hours TEXT, tags TEXT, areas TEXT);
        CREATE TABLE review(
            review_id INTEGER PRIMARY KEY, business_id TEXT, time_ms INTEGER, content TEXT,
            rate INTEGER, flavor INTEGER, environment INTEGER, service INTEGER,
            cost INTEGER, stage INTEGER, waiting INTEGER);
    """)
    db.execute("INSERT INTO metadata VALUES (?,?)", (SPEC["snapshot_id"], SPEC["source_type"]))
    db.executemany("INSERT INTO business VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   businesses(raw))
    keys = {r[0] for r in db.execute("SELECT business_id FROM business")}
    db.executemany("INSERT INTO review VALUES (?,?,?,?,?,?,?,?,?,?,?)", reviews(raw, keys))
    db.execute("CREATE INDEX review_shop ON review(business_id)")
    db.execute("""DELETE FROM business WHERE business_id NOT IN
                  (SELECT business_id FROM review GROUP BY business_id HAVING count(*) >= ?)""",
               (SPEC["minimum_reviews"],))
    db.execute("DELETE FROM review WHERE business_id NOT IN (SELECT business_id FROM business)")
    db.execute("CREATE INDEX city_cost ON business(city, avg_cost_cny)")
    counts = dict(db.execute("SELECT city,count(*) FROM business GROUP BY city"))
    if counts != {name: count for name, _, _, count in SPEC["cities"].values()}:
        raise ValueError(f"Unexpected snapshot coverage: {counts}")
    print(counts, "reviews", db.execute("SELECT count(*) FROM review").fetchone()[0])


def build(raw):
    for name, expected in SPEC["sha256"].items():
        with (raw / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Wrong input version: {name}")
    DB.parent.mkdir(parents=True, exist_ok=True)
    # On Windows, moving a database out of a private temporary directory
    # retains that directory's protected ACL. Stage beside the final file
    # so the data directory's own permissions govern the published snapshot.
    fd, staging = mkstemp(prefix=DB.name + ".", suffix=".tmp", dir=DB.parent)
    os.close(fd)
    target = Path(staging)
    try:
        with closing(sqlite3.connect(target)) as db, db:
            populate(db, raw)
        target.replace(DB)
    finally:
        target.unlink(missing_ok=True)


class SnapshotReader:
    """Read all rows of one audit or evidence page under the same SQLite snapshot."""
    def __init__(self, db, version):
        db.execute("BEGIN")
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != (version,):
            raise ValueError("Snapshot version mismatch")
        db.row_factory = sqlite3.Row
        self.db, self.version = db, version

    def _get(self, version, query, key):
        if version != self.version:
            raise ValueError("Snapshot version mismatch")
        row = self.db.execute(query, (key,)).fetchone()
        return dict(row) if row else None

    def get_business(self, snapshot_id, business_id):
        return self._get(snapshot_id, "SELECT * FROM business WHERE business_id=?", business_id)

    def get_review(self, snapshot_id, review_id):
        return self._get(snapshot_id, "SELECT * FROM review WHERE review_id=?", review_id)


class DianpingSnapshotProvider:
    def __init__(self, path=DB):
        self.path = Path(path).resolve()

    @contextmanager
    def reader(self, snapshot_id):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            yield SnapshotReader(db, snapshot_id)

    def get_business(self, snapshot_id: str, business_id: str):
        with self.reader(snapshot_id) as reader:
            return reader.get_business(snapshot_id, business_id)

    def get_review(self, snapshot_id: str, review_id: int):
        with self.reader(snapshot_id) as reader:
            return reader.get_review(snapshot_id, review_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path, default=os.getenv("DIANPING_DIR"))
    args = parser.parse_args()
    if not args.raw:
        parser.error("Set DIANPING_DIR or pass --raw with the extracted directory")
    build(args.raw)
