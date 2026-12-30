"""One opt-in verification role against the frozen, corrected Day 9 fixture."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from backend.app.harness import business, dsh
from backend.app.harness.llm import ModelError
from backend.app.orchestration import local
from backend.app.orchestration.usage import record
from backend.app.schemas.api import AgentInput, RunUsage
from backend.app.schemas.contracts import TaskContext
from experiments import day9, runner


def verify(path, body):
    control = local.dispatch("verification", body.model_copy(deep=True), path)
    if not control.success or control.data.verdict != "PASS":
        raise ValueError("Local verification failed, no provider request made")
    usage, trace = RunUsage(), []
    output, failure = None, None
    start = perf_counter_ns()
    try:
        output = business.run_business("verification", body, path, local.dispatch, trace)
    except ModelError as exc:
        failure = str(exc)
    record(usage, body.context, "verification", "dsh", trace, start)
    events = [e.model_dump(include={"trigger", "action", "status", "disposition"})
              for e in local.trace_events(body.context, "verification", trace)]
    calls = [e["action"] for e in events if e["trigger"] == "dsh/tool/call"]
    verified = bool(output and output.success and output.data == control.data and calls == dsh.TOOLS["verification"])
    missing = any(e["trigger"] == "dsh/summary/missing" for e in events)
    return dict(role="verification", mode="dsh", model=dsh.MODEL_SETTINGS, events=events,
                tool_verified=verified, summary_missing=missing, failure=failure,
                passed=verified and not missing, verdict=output.data.verdict if output else None,
                usage=usage.model_dump(exclude={"attempts"}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-paid", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.allow_paid or os.getenv("ENABLE_DSH") != "1":
        parser.error("Requires ENABLE_DSH=1 and --allow-paid")
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    fixtures = json.loads(day9.INPUTS.read_bytes())
    if (runner.digest(plan) != day9.PLAN_SHA or runner.digest(fixtures) !=
            "def6d04cd87c26cf77601b9690bf6f2d9df78a4f9666a0f2026fa59e77226ca3"):
        parser.error("Unrecognized synthetic inputs")
    ctx = TaskContext(session_id="check", run_id="check", task_id="check:8",
                      request_version=1, snapshot_id=plan["snapshot_id"])
    body = AgentInput(context=ctx, **fixtures["120"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp, args.output.open("xb") as stream:
        path = Path(tmp) / "fixture.db"
        runner.snapshot(path, plan)
        result = verify(path, body)
        result.update(plan_sha256=runner.digest(plan), inputs_sha256=runner.digest(fixtures), input_key="120")
        stream.write(runner.encode(result))
    print("Verified:", result["tool_verified"], "Summary missing:", result["summary_missing"],
          "Failure:", result["failure"])
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
