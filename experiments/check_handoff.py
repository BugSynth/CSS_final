"""Check the post-experiment reply parser on a synthetic, loopback-only repair."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.app.harness import judgments
from experiments import judgment_pairs, runner

# The real response body is deliberately not archived. These are synthetic probes.
PROBES = {"fenced": '```json\n{"pick":0}\n```', "ambiguous": '{"pick":0,"pick":1}'}


def replay(out):
    plan = json.loads(runner.PLAN.read_bytes())
    runner.validate(plan)
    original = judgments.select
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("xb") as file, TemporaryDirectory() as tmp, judgment_pairs.loopback() as server:
        for name, reply in PROBES.items():
            responses = [reply]

            def select(text, options):
                return original(responses.pop() if responses else text, options)

            with patch.object(judgments, "select", select):
                row, = judgment_pairs.trial(Path(tmp)/name, server, plan, "cross_store", "dynamic")
            first = row["decisions"][0]
            checks = dict(row["checks"])
            checks["judgments"] = checks["judgments"] == (name=="fenced")
            checks["first"] = (not responses and first["sender"]=="restaurant" and
                               first["judgment"]["action"]==("focus" if name=="fenced" else "invalid"))
            checks["repair"] = row["top"]=="s100" and row["citations"]==[2,2] and len(row["roles"])==7
            result = dict(probe=name, provider="scripted-loopback", paid_calls=0, checks=checks,
                          passed=all(checks.values()), original_strict_check=row["passed"],
                          decisions=row["decisions"], top=row["top"], roles=row["roles"], usage=row["usage"])
            file.write((json.dumps(result, ensure_ascii=False, sort_keys=True)+"\n").encode())
            file.flush()
            print(name,result["passed"],flush=True)
            if not result["passed"]:
                raise ValueError("Reply parser regression")


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path,required=True)
    replay(cli.parse_args().out)
