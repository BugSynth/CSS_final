"""Offline release check. Only replay synthetic local cases and read archived DSH data."""
import hashlib
import json
import sys
import tomllib
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.main import create_app
from experiments import day9, runner
from experiments.cases import a_acceptance

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "experiments/results/day9"
RUNS = ("seed0", "seed97", "online", "retest")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path):
    return json.loads(path.read_bytes())


def environment():
    require(sys.version_info[:2] == (3, 12), "Python 3.12 required")
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf8"))["package"]
    installed = {}
    for package in packages:
        name = package["name"]
        if "registry" not in package["source"] or (name == "colorama" and sys.platform != "win32"):
            continue
        installed[name] = version(name)
        require(installed[name] == package["version"], f"Version mismatch: {name}")
    require(create_app().openapi() == read(ROOT / "docs/openapi.json"), "OpenAPI drift")
    return installed


def joint_acceptance(roles):
    """Replay A's isolated fixtures, then count each role once under its owner's tests."""
    fixture = read(a_acceptance.FIXTURE)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "a.sqlite3"
        a_acceptance.snapshot(path, fixture)
        a = a_acceptance.independent_report(path, fixture)
    require(a == read(ARCHIVE.parent / "a-independent.json"), "A independent archive drift")
    require(a["mode"] == roles["mode"] == "local" and a["system_roles"] == len(day9.ROLES),
            "Independent scope mismatch")
    require(len(a["cases"]) == 4 and all(
        c["roles_executed"] == [c["role"]] and c["passed"] and c["expected"] == c["actual"]
        for c in a["cases"]), "A independent execution failed")

    # A uses day1.json, B uses day9_inputs.json. Identical shop IDs do not imply identical evidence.
    selected = {}
    for role in day9.ROLES:
        if role in ("restaurant", "recommendation"):
            cases = {c["case"]: c for c in a["cases"] if c["role"] == role}
            source = "a-independent.json"
            require(set(cases) == {role + "-80", role + ("-120" if role == "restaurant" else "-70")},
                    f"Missing default or changed A input: {role}")
        else:
            cases = {"changed" if t["variant"] else "default": t for t in roles["tests"] if t["role"] == role}
            source = "day9/roles.json"
            require(set(cases) == {"default", "changed"} and
                    len({t["input_sha256"] for t in cases.values()}) == 2,
                    f"Missing default or changed B input: {role}")
        require(all(c["passed"] and c["expected"] == c["actual"] for c in cases.values()),
                f"Independent result mismatch: {role}")
        selected[role] = dict(source=source, cases=sorted(cases))
    return dict(roles_exercised=len(selected), roles_passing=len(selected),
                cases_passed=sum(len(r["cases"]) for r in selected.values()),
                by_role=selected, a_report_sha256=runner.digest(a), day9_roles_sha256=runner.digest(roles))


def verify():
    installed = environment()
    manifest = read(ARCHIVE / "manifest.json")
    plan, fixtures = read(runner.PLAN), read(day9.INPUTS)
    require(runner.digest(plan) == manifest["plan_sha256"], "Changed plan")
    require(runner.digest(fixtures) == manifest["inputs_sha256"], "Changed role inputs")
    files = {f"{run}/{name}.json" for run in RUNS for name in ("report", "usage")} | {"roles.json"}
    require(set(manifest["sha256"]) == files, "Incomplete archive manifest")
    for name in sorted(files):
        data = (ARCHIVE / name).read_bytes().replace(b"\r\n", b"\n")
        require(hashlib.sha256(data).hexdigest() == manifest["sha256"][name], f"Changed record: {name}")

    roles = day9.independent(plan, fixtures)
    require(roles == read(ARCHIVE / "roles.json") and roles["passed"] == 8 and roles["roles"] == 4,
            "Independent role mismatch")
    joint = joint_acceptance(roles)
    report, costs = runner.replay(mode="local")
    current = day9.audit(plan, fixtures, report, costs)
    require(all(r["passed"] for r in current["runs"]), "Local paired replay failed")
    history = {}
    for name in RUNS:
        source = ARCHIVE / name
        stored = read(source / "report.json")
        audit = day9.audit(plan, fixtures, stored, read(source / "usage.json"))
        rows = audit["runs"]
        if name.startswith("seed"):
            require(audit["mode"] == "local" and report == stored, f"Local replay drift: {name}")
        else:
            require(audit["mode"] == "dsh", "Expected archived DSH observations")
        # The initial failure must remain visible even when the retest passes.
        failures = [(r["case"], r["strategy"]) for r in rows if not r["verified"]]
        require(failures == ([("cross_store", "fixed")] if name == "online" else []),
                f"Unexpected archived failure: {name}")
        counts = (len(rows), sum(r["passed"] for r in rows))
        expected = {"online": (6, 4), "retest": (2, 2)}.get(name, (6, 6))
        require(counts == expected, f"Unexpected paired results: {name}")
        history[name] = dict(records=counts[0], paired_pass=counts[1], verified=len(rows)-len(failures),
                             report_sha256=audit["report_sha256"])
    return dict(python=sys.version.split()[0], installed=installed, openapi=create_app().version,
                local_sha256=runner.digest(report), independent_pass=roles["passed"],
                joint_acceptance=joint, archive=history, live_model_calls=0)


if __name__ == "__main__":
    print(json.dumps(verify(), sort_keys=True, indent=2))
