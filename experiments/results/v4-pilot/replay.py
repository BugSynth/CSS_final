"""Verify published totals, or reproduce all result files from local inputs."""
import argparse
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import evaluate
import pilot

ROOT = Path(__file__).resolve().parent
OLD = Path("original/results")
MAIN = Path("validation/results")
EXTRA = Path("validation/sensitivity")


def read(file):
    return json.loads((ROOT / file).read_bytes())


def scalar(value):
    if value == "":
        return None
    if value in ("True", "False"):
        return value == "True"
    try:
        return float(value)
    except ValueError:
        return value


def verify():
    for line in (ROOT / "SHA256SUMS").read_text("utf8").splitlines():
        expected, name = line.split("  ", 1)
        pilot.check(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected, name)
    pairs = read(OLD / "pairs.json")
    stats = read(OLD / "summary.json")
    pilot.check(len(pairs) == 89, "expected 80 + 9 pairs")
    for label, rows in [("normal", pairs[:80]), ("web", pairs[80:])]:
        pilot.check(pilot.aggregate(rows) == stats[label], label)
    for group in (MAIN, EXTRA):
        with (ROOT / group / "paired60.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = [{k: scalar(v) for k, v in r.items()} for r in csv.DictReader(f)]
        pilot.check(len(rows) == 60 and evaluate.report(rows) == read(group / "summary.json")["all"],
                    str(group))
    print("OK: SHA256SUMS and paired totals (80 + 9, 60, sensitivity 60)")


def run(script, *args):
    subprocess.run([sys.executable, "-B", ROOT / (script + ".py"), *args],
                   env=dict(os.environ, PYTHONUTF8="1"), check=True, stdout=subprocess.DEVNULL)


def replay(args, tmp):
    data = args.inputs or tmp
    previous = None
    for name, group in [("frozen", OLD), ("inputs", MAIN), ("check", EXTRA)]:
        source = data / (name + ".json.gz")
        if args.repo:
            flags = ["--revised"] if group == EXTRA else []
            run("capture" if group == OLD else "collect", args.repo.resolve(), source,
                "--workers", str(args.workers), *flags)
        raw = gzip.decompress(source.read_bytes())
        summary = read(group / "summary.json")
        expected = summary["source" if group == OLD else "input_sha256"]
        pilot.check(hashlib.sha256(raw).hexdigest() == expected, source.name)
        if group != OLD:
            refs = [case["ref"] for case in json.loads(raw)["cases"]]
            pilot.check(previous is None or refs == previous, "sensitivity pairing")
            previous = refs
        for script in (["pilot", "diagnostics", "audit"] if group == OLD else ["evaluate"]):
            run(script, source, tmp / group)
        print("OK:", group, flush=True)
    run("ballot", data / "inputs.json.gz", tmp / "validation/blind")
    count = 0
    for group in (OLD, MAIN, EXTRA, Path("validation/blind")):
        for file in (ROOT / group).iterdir():
            if file.suffix in {".csv", ".json"}:
                pilot.check(file.read_bytes() == (tmp / group / file.name).read_bytes(), str(file))
                count += 1
    pilot.check(count == 14, "incomplete archive")
    print("OK: 14 byte-identical output files")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group()
    source.add_argument("--repo", type=Path, help="clean cabef81 checkout with local snapshot")
    source.add_argument("--inputs", type=Path, help="directory containing all three .json.gz inputs")
    cli.add_argument("--workers", type=int, default=3)
    args = cli.parse_args()
    verify()
    if args.inputs or args.repo:
        with TemporaryDirectory() as temp:
            replay(args, Path(temp))
