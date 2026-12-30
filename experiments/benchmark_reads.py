"""Local HTTP read benchmark. Print timings and digests only, never review excerpts."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration.local import run_session
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import LocalSession
from backend.app.services.dianping import DB
from backend.tests.replay_day7 import INITIAL


def measure(path, repeats):
    path = path.resolve(strict=True)
    if repeats < 1:
        raise ValueError("Expected at least one measured request")
    with TemporaryDirectory() as tmp:
        sessions = Path(tmp) / "sessions.db"
        view = run_session(SessionStore(sessions), LocalSession(mode="local", message=INITIAL), path=path)
        if view.status != "completed" or view.verification.verdict != "PASS":
            raise ValueError("Expected a verified local session")
        shop = view.recommendation.ranking[0].business_id
        root = "/api/runs/" + view.run_id
        urls = {"poll": root + f"/events?after_seq={len(view.events)}",
                "evidence": root + "/evidence/" + shop}
        result = {"repeats": repeats, "events": len(view.events), "shop": shop}
        with TestClient(create_app(session_path=sessions, snapshot_path=path)) as client:
            for name, url in urls.items():
                reference = client.get(url).raise_for_status().json()
                times = []
                for _ in range(repeats):
                    start = perf_counter_ns()
                    page = client.get(url)
                    times.append(perf_counter_ns() - start)
                    if page.raise_for_status().json() != reference:
                        raise ValueError("Inconsistent response")
                # The run ID is random and also prefixes each task ID.
                data = json.dumps(reference, sort_keys=True).replace(view.run_id, "RUN").encode()
                result[name] = dict(median_ms=round(median(times) / 1e6, 3),
                                    sha256=hashlib.sha256(data).hexdigest())
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=DB)
    parser.add_argument("--repeats", type=int, default=15)
    args = parser.parse_args()
    print(json.dumps(measure(args.snapshot, args.repeats)))
