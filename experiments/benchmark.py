"""Measure one local session and the same 10,000 review texts without exporting raw data."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from backend.app.orchestration.local import run_session
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import LocalSession
from backend.app.services.dianping import DB
from backend.app.services.reviews import _signals
from backend.tests.replay_day7 import INITIAL


def measure(path):
    path = path.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        store = SessionStore(Path(tmp) / "session.db")
        start = perf_counter()
        view = run_session(store, LocalSession(mode="local", message=INITIAL), path=path)
        session_ms = round((perf_counter() - start) * 1000)
    if view.status != "completed" or view.verification.verdict != "PASS":
        raise ValueError("Expected a verified local session")
    digest = hashlib.sha256()
    for artifact in (view.insights, view.recommendation, view.verification):
        digest.update(artifact.model_dump_json().encode())

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        texts = [row[0] for row in db.execute("SELECT content FROM review ORDER BY review_id LIMIT 10000")]
    start = perf_counter()
    signals = [list(_signals(t)) for t in texts]
    signals_ms = round((perf_counter() - start) * 1000)
    return dict(session_ms=session_ms, session_sha256=digest.hexdigest(), review_count=len(texts),
                signals_ms=signals_ms, signals_sha256=hashlib.sha256(json.dumps(signals).encode()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=DB)
    print(json.dumps(measure(parser.parse_args().snapshot), indent=2))
