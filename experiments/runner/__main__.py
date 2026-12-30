"""Run from the repository root with python -m experiments.runner."""
import argparse
from pathlib import Path

from . import encode, replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("local", "dsh"), default="local")
    parser.add_argument("--allow-paid", action="store_true", help="Permit live model calls in DSH mode")
    parser.add_argument("--cross-store-only", action="store_true", help="Separate paired cross-store retest")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if any((args.output / name).exists() for name in ("report.json", "usage.json")):
        parser.error("Choose a fresh output directory to preserve previous runs")
    report, costs = replay(args.mode, allow_paid=args.allow_paid, cross_store_only=args.cross_store_only)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in (("report", report), ("usage", costs)):
        with (args.output / f"{name}.json").open("xb") as stream:
            stream.write(encode(data))
    for row in report["runs"]:
        print(row["case"], row["strategy"], row["tasks"], row["failures"] or "PASS")
    print("Report SHA-256", costs["report_sha256"])
    return int(any(not r["passed"] for r in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
