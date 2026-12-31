"""Offline Day 7 replay. Only deterministic business outputs go into the digest."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.orchestration import local
from backend.app.orchestration.criteria import LEGACY, legacy_replay
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import AgentInput, LocalSession, UserMessage
from backend.app.schemas.contracts import TaskContext
from backend.app.services.dianping import DB

INITIAL = "上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。"
CHANGES = ("人均上限调整到120元", "甲把安静权重改为4")


def cold(request):
    ctx = TaskContext(session_id="day7", run_id="cold", task_id="1",
                      request_version=1, snapshot_id=local.SNAPSHOT_ID)
    args = dict(context=ctx, request=request.model_copy(update={"pending_questions": []}))
    for role, key in (("restaurant", "insights"), ("recommendation", "recommendation")):
        result = local.dispatch(role, AgentInput(**args))
        assert result.success, result.errors
        args[key] = result.data
    check = local.dispatch("verification", AgentInput(**args))
    assert check.success and check.data.verdict == "PASS"
    return args["insights"], args["recommendation"], check.data


@legacy_replay()
def replay():
    rows, controls = [], {}
    with TemporaryDirectory() as tmp:
        store = SessionStore(Path(tmp) / "day7.db")
        for strategy in ("dynamic", "fixed"):
            view = None
            for step, msg in enumerate((INITIAL, *CHANGES)):
                body = (UserMessage(message=msg, request_version=view.request_version) if view else
                        LocalSession(mode="local", strategy=strategy, message=msg))
                view = local.run_session(store, body, view)
                assert view.status == "completed" and view.verification.verdict == "PASS"
                if step not in controls:
                    controls[step] = cold(view.request)
                actual = view.insights, view.recommendation, view.verification
                assert actual == controls[step], (strategy, step, "differs from cold replay")
                digest = hashlib.sha256()
                for part in actual:
                    digest.update(part.model_dump_json().encode())
                summary = dict(strategy=strategy, step=step, cap=view.request.max_avg_cost_cny,
                               tasks=len(view.completed_tasks), sample=len(view.insights.candidates),
                               reused=len(view.reuse.reused_ids) if view.reuse else 0,
                               top=view.recommendation.ranking[0].business_id,
                               sha256=digest.hexdigest())
                rows.append(summary)
                print(json.dumps(summary), flush=True)
    assert rows[1]["cap"] == 120 and rows[1]["reused"] > 0
    assert rows[2]["tasks"] == 3 and rows[2]["reused"] == rows[2]["sample"]
    assert all(r["tasks"] == 4 for r in rows[3:])
    assert rows[5]["reused"] == rows[5]["sample"]
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with DB.open("rb") as stream:
        snapshot = hashlib.file_digest(stream, "sha256").hexdigest()
    doc = dict(snapshot=local.SNAPSHOT_ID, database_sha256=snapshot, scoring=LEGACY,
               inputs=[INITIAL, *CHANGES], runs=replay())
    blob = json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2).encode()
    if args.output:
        args.output.write_bytes(blob)
    print("Report SHA-256", hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
