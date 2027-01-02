"""Real DSH, synthetic SQLite and a loopback-only provider. No paid execution path."""
import argparse
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from backend.app.harness import dsh
from backend.app.orchestration.local import run_session
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import LocalSession, UserMessage
from backend.app.services.search import review_ids
from backend.tests.harness.test_dsh import LocalModel
from experiments import current_pairs as pairs, runner

DETAILS = dict(city="上海", members=[dict(member_id="甲", preferences={"本帮菜": 1}),
                                   dict(member_id="乙", preferences={"安静": 1})])
EDIT = dict(operations=[dict(action="like", member="乙", value="安静", weight=4, quote="乙把安静权重改为4")])
CASES = ("normal", "weight", "cross_store")


@contextmanager
def loopback(*, requirement_answer=None):
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as server:
        server.requests, server.steps = [], []
        config = {"baseURL": f"http://127.0.0.1:{server.server_port}", "apiKeyEnv": "DEEPSEEK_API_KEY"}
        profile, execute = dsh.profile_patch, dsh.run_agent

        def scripted(role, prompt, **kwargs):
            if role == "requirement":
                answer = (requirement_answer(prompt) if requirement_answer else
                          EDIT if server.edit else DETAILS)
            else:
                server.steps.extend((name, "") for name in dsh.TOOLS[role])
                answer = {"pick": server.pick if role == "restaurant" else 0}
                if role == "restaurant":
                    server.pick = 0
            server.steps.append((None, json.dumps(answer)))
            return execute(role, prompt, **kwargs)

        def local_profile(plugin):
            return profile(plugin) + [{"id": "llm-deepseek", "config": config}]

        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with patch.object(dsh, "api_key", return_value="local-fixture"), \
                 patch.object(dsh, "profile_patch", local_profile), patch.object(dsh, "run_agent", scripted), \
                 patch.dict(os.environ, ENABLE_DSH="1", HEXI_REQUIREMENT_PROFILE="skills"):
                yield server
        finally:
            server.shutdown()


def gap_fixture(path, snapshot):
    # Place two synthetic signals just outside the standard 50-review window.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM review WHERE business_id='s80'")
        db.executemany("INSERT INTO review VALUES(?, 's80', 1000, '合成中性样本')", [(i,) for i in range(500, 600)])
        keys = review_ids(db, snapshot, 0, "s80", 52)
        db.executemany("UPDATE review SET content=? WHERE review_id=?",
                       [(f"合成样本{i}，环境安静", i) for i in keys[50:]])


def trial(root, server, plan, case, strategy, profile="skills", pick=0):
    root.mkdir()
    path = root / "snapshot.db"
    runner.snapshot(path, plan)
    if case == "gap":
        gap_fixture(path, plan["snapshot_id"])
    store = SessionStore(root / "sessions.db")
    view = None
    for version, (text, expected) in enumerate(pairs.CASES["normal" if case == "gap" else case], 1):
        server.pick, server.edit = pick, version > 1
        body = UserMessage(message=text, request_version=version-1) if view else LocalSession(
            message=text, mode="dsh", strategy=strategy)
        with patch.dict(os.environ, HEXI_BUSINESS_PROFILE=profile):
            view = run_session(store, body, view, path=path, snapshot_id=plan["snapshot_id"],
                               before_first_verification=pairs.intervention(case, plan))
        tasks = view.usage.attempts
        events = [e for e in view.events if e.judgment]
        checks = pairs.inspect(view, path, case, expected) if case != "gap" else {}
        checks["usage"] = all(a.model_calls == 1 + len(dsh.TOOLS.get(a.role, []))
                              and a.tool_calls == len(dsh.TOOLS.get(a.role, [])) for a in tasks)
        checks["judgments"] = (len(events) == (sum(a.role != "requirement" for a in tasks)
                                               if profile == "skills" else 0)
                               and all(e.judgment.action != "invalid" for e in events))
        if case == "cross_store":
            checks["challenge"] = any(e.judgment.action == "challenge" and
                                      e.judgment.repair_role == "restaurant" for e in events)
        rec = view.recommendation
        ranked = rec.ranking if rec else []
        owners = {e.evidence_id: e.business_id for e in view.insights.evidence} if view.insights else {}
        supported = sum(bool(d.evidence_refs) and all(owners.get(r) == d.business_id for r in d.evidence_refs)
                        for d in ranked)
        if case == "gap":
            expanded = pick == 1 and profile == "skills"
            checks["expanded"] = sum(e.trigger == "evidence_gap" and e.action == "dispatch"
                                     for e in view.events) == int(expanded)
            checks["verified"] = bool(view.verification and view.verification.verdict == "PASS")
            checks["result"] = (view.status == "completed" and bool(ranked) and ranked[0].business_id == "s80"
                                if expanded else view.status == "waiting" and not ranked)
            checks["sample"] = bool(view.insights) and sum(
                e.business_id == "s80" and e.review_id is not None for e in view.insights.evidence
            ) == (100 if expanded else 50)
        yield dict(case=case, version=version, strategy=strategy, profile=profile, pick=pick,
                   message=text, checks=checks, passed=all(checks.values()), status=view.status,
                   top=ranked[0].business_id if ranked else None, citations=[supported, len(ranked)],
                   roles=[a.role for a in tasks], skills=[a.skills for a in tasks],
                   decisions=[e.model_dump(include={"seq", "sender", "action", "disposition", "judgment"})
                              for e in events], usage=view.usage.model_dump(exclude={"attempts"}))


def run():
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    matrix = [(c, s, "skills", 0) for c in CASES for s in plan["strategies"]]
    matrix += [("gap", "dynamic", "skills", 0), ("gap", "dynamic", "skills", 1),
               ("gap", "dynamic", "legacy", 1), ("gap", "fixed", "skills", 1)]
    with TemporaryDirectory() as temp, loopback() as server:
        for i, args in enumerate(matrix):
            for row in trial(Path(temp)/str(i), server, plan, *args):
                print(*args, row["version"], row["roles"], row["top"],
                      [k for k, v in row["checks"].items() if not v], flush=True)
                yield row


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    rows = list(run())
    with args.out.open("x", encoding="utf8") as out:
        json.dump(dict(provider="scripted-loopback", paid_calls=0, rows=rows), out, ensure_ascii=False, indent=2)
    raise SystemExit(int(not all(r["passed"] for r in rows)))
