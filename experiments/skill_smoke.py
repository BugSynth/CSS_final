"""One synthetic dynamic group; no retry or provider text in the report."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments import runner


def run(mode):
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    case = next(c for c in plan["cases"] if c["id"] == "normal")
    with TemporaryDirectory() as tmp, runner.legacy_replay():
        path = Path(tmp) / "synthetic.db"
        runner.snapshot(path, plan)
        result, cost = runner.run_case(runner.SessionStore(Path(tmp) / "session.db"), path,
                                       plan, case, "dynamic", mode)
    turn, = result["turns"]
    interrupts = [e["action"] for e in turn["events"]
                  if e["trigger"] in ("dsh/summary/missing", "dsh/turn/failed")]
    if not turn["events"]:
        interrupts.append(turn["stop"])
    return dict(mode=mode, plan=runner.digest(plan), checks=turn.get("checks"),
                top=turn.get("top"), business_sha256=turn["business_sha256"],
                interruptions=interrupts, failures=result["failures"], usage=cost)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--allow-paid", action="store_true")
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    if args.allow_paid and os.getenv("ENABLE_DSH") != "1":
        cli.error("ENABLE_DSH=1 required")
    if any(os.getenv(k, "skills") != "skills" for k in ("HEXI_REQUIREMENT_PROFILE", "HEXI_BUSINESS_PROFILE")):
        cli.error("Use default skill profiles")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("x", encoding="utf8") as file:
        ref = run("local")
        print(json.dumps(ref), file=file, flush=True)
        if ref["failures"]:
            return 1
        if args.allow_paid:
            row = run("dsh")
            row["same_business"] = ref["business_sha256"] == row["business_sha256"]
            print(json.dumps(row), file=file, flush=True)
            return int(bool(row["interruptions"] or row["failures"] or not row["same_business"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
