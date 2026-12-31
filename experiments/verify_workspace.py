"""Compare one desktop sample locally and, only on explicit opt-in, via DSH."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app.harness.dsh import MODEL_SETTINGS, TOOLS
from backend.app.live import MEDIA_TYPE
from backend.app.main import create_app
from backend.app.orchestration.criteria import VERSION
from experiments.runner import digest, encode

MESSAGE = "上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。"
ROLES = ["requirement", "restaurant", "recommendation", "verification"]


def inspect_run(client, mode):
    body = dict(mode=mode, strategy="dynamic", message=MESSAGE, snapshot_id="dianping-cn-v1")
    live = mode == "dsh"
    response = client.post("/api/sessions", json=body,
                           headers={"Accept": MEDIA_TYPE if live else "application/json"})
    result = dict(mode=mode, status=response.status_code, passed=False)
    if response.status_code != 201:
        return result
    checks = result["checks"] = {}
    if live:
        frames = [json.loads(line) for line in response.iter_lines() if line]
        steps = frames[:-1]
        calls = [s["tool"] for s in steps if s["phase"] == "call"]
        receipts = [s["ok"] for s in steps if s["phase"] == "receipt"]
        checks["roles"] = [s["role"] for s in steps if s["phase"] == "start"] == ROLES
        checks["calls"] = calls == [name for role in ROLES for name in TOOLS[role]]
        checks["receipts"] = len(receipts) == 4 and all(ok is True for ok in receipts)
        checks["progress"] = (response.headers["content-type"].startswith(MEDIA_TYPE)
                              and sum(s["phase"] == "finish" for s in steps) == 4
                              and all("view" not in s for s in steps))
        result["phases"] = [s["phase"] for s in frames]
        if not frames or frames[-1]["phase"] != "result":
            return result
        view = frames[-1]["view"]
    else:
        view = response.json()
    usage = view["usage"]
    result["usage"] = {k: usage[k] for k in ("model_calls", "tool_calls", "input_tokens", "output_tokens", "elapsed_ms")}
    checks["attempts"] = [a["role"] for a in usage["attempts"]] == ROLES
    checks["verified"] = (view["status"] == "completed" and view["mode"] == mode
                          and (view.get("verification") or {}).get("verdict") == "PASS")
    if not checks["verified"]:
        return result
    rec = view["recommendation"]
    rows = rec["ranking"]
    checks["version"] = rec["scoring_config_version"] == VERSION
    if not rows:
        return result
    top = rows[0]["business_id"]
    refs = set(rows[0]["evidence_refs"])
    detail = client.get(f"/api/runs/{view['run_id']}/evidence/{top}")
    data = detail.json() if detail.is_success else {}
    cited = {r["evidence_id"] for r in data.get("reviews", []) if r["cited"]}
    owned = {e["evidence_id"]: e for e in view["insights"]["evidence"] if e["business_id"] == top}
    comments = {ref for ref in refs if ref in owned and owned[ref]["field"] == "content"}
    result["review_citations"] = len(comments)
    checks["ownership"] = bool(refs) and refs <= owned.keys() and all(
        owned[ref]["snapshot_id"] == body["snapshot_id"] for ref in refs)
    checks["evidence"] = (bool(comments) and comments == cited and data.get("run_id") == view["run_id"]
                          and data["business"]["business_id"] == top and data["snapshot_id"] == body["snapshot_id"])
    result.update(first=top, ranked=len(rows), citations=len(refs), ranking_sha256=digest(rows))
    result["passed"] = all(checks.values())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-paid", action="store_true")
    args = parser.parse_args()
    if args.allow_paid and os.getenv("ENABLE_DSH") != "1":
        parser.error("Set ENABLE_DSH=1 to authorize the online comparison")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = dict(message=MESSAGE, scoring=VERSION, strategy="dynamic", snapshot="dianping-cn-v1")
    with args.output.open("xb") as stream, TemporaryDirectory() as folder:
        with TestClient(create_app(session_path=Path(folder) / "sessions.db")) as client:
            local = report["local"] = inspect_run(client, "local")
            passed = local["passed"]
            if args.allow_paid and passed:
                report["model"] = MODEL_SETTINGS
                online = report["dsh"] = inspect_run(client, "dsh")
                passed = report["same_ranking"] = (online["passed"] and
                                                   online["ranking_sha256"] == local["ranking_sha256"])
            report["passed"] = passed
            stream.write(encode(report))
    print("Checks passed:", passed)
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
