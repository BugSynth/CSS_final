"""Run the production desktop bundle against isolated local sessions. Requires Playwright."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import urllib.request

CASES = {
    "北京": ["北京两人聚餐，小李喜欢安静，小张喜欢味道好，期望人均80元，最高120元。"],
    "成都": ["成都三人家庭聚餐，小林爱吃川菜，小陈喜欢环境好，小周喜欢服务好，人均最多100元。"],
    "上海": ["上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。",
           "人均上限调整到120元", "甲把安静权重改为4"],
}
SERVER = """
import socket, sys, uvicorn
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from backend.app.main import create_app
app = create_app(session_path=Path(sys.argv[1])/'sessions.db')
app.mount('/', StaticFiles(directory='frontend/dist', html=True))
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='error')).run(sockets=[sock])
"""


def digest(rows):
    body = json.dumps(rows, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    return hashlib.sha256(body.encode()).hexdigest()


def summarize(view, city, version, mode):
    usage = view["usage"]
    req = view["request"]
    rec = view.get("recommendation") or {}
    rows = rec.get("ranking", [])
    top = rows[0] if rows else {}
    refs = set(top.get("evidence_refs", []))
    owned = {e["evidence_id"]: e for e in (view.get("insights") or {}).get("evidence", [])
             if e["business_id"] == top.get("business_id") and e["snapshot_id"] == "dianping-cn-v1"}
    comments = {k for k in refs if k in owned and owned[k]["field"] == "content"}
    weights = {m["member_id"]: m["preferences"] for m in req["members"]}
    cap = {"北京": 120, "成都": 100, "上海": 80 if version == 1 else 120}[city]
    checks = dict(verified=view["status"] == "completed" and (view.get("verification") or {}).get("verdict") == "PASS",
                  context=view["request_version"] == version and view["mode"] == mode
                  and view["strategy"] == "dynamic" and req["city"] == city
                  and view["snapshot_id"] == "dianping-cn-v1",
                  scoring=rec.get("scoring_config_version") == "hybrid-explicit-first-v3",
                  budget=req["max_avg_cost_cny"] == cap and (city != "北京" or req["target_avg_cost_cny"] == 80),
                  members=len(weights) == (3 if city == "成都" else 2),
                  ownership=bool(refs) and refs <= owned.keys())
    if city == "上海":
        checks["weight"] = weights.get("甲", {}).get("安静") == (4 if version == 3 else 1)
    safe_errors = {"snapshot_unreadable", "search_unavailable", "scoring_snapshot_unavailable",
                   "snapshot_changed", "model_rate_limited", "model_timeout", "model_request_rejected"}
    failures = [e["trigger"] if e.get("trigger") in safe_errors else "role_failed"
                for e in view.get("events", []) if e["status"] == "failed"]
    return dict(city=city, version=version, mode=mode, checks=checks, first=top.get("business_id"),
                failures=failures,
                ranked=len(rows), ranking_sha256=digest(rows), citations=len(refs), comments=len(comments),
                reused=len((view.get("reuse") or {}).get("reused_ids", [])),
                roles=[a["role"] for a in usage["attempts"]],
                usage={k: usage[k] for k in ("model_calls","tool_calls","input_tokens","output_tokens","elapsed_ms")}), comments


def submit(page, city, version, message, mode, previous):
    live = mode == "dsh"
    page.locator("textarea").fill(message)
    with page.expect_response(lambda r: r.request.method == "POST" and "/sessions" in r.url) as pending:
        page.locator('form button.primary').click()
    response = pending.value
    visible = False
    if live:
        from playwright.sync_api import TimeoutError as BrowserTimeout
        try:
            page.locator(".crew li.working").first.wait_for(timeout=8000)
            visible = page.locator("form button.primary").is_disabled()
        except BrowserTimeout:
            pass
    raw = response.body()
    frames = [json.loads(line) for line in raw.splitlines() if line] if live and response.ok else []
    if not response.ok or (live and (not frames or frames[-1]["phase"] != "result")):
        return dict(city=city, version=version, mode=mode, status=response.status,
                    checks={"finished": False}, usage=None), None
    view = frames[-1]["view"] if live else json.loads(raw)
    row, comments = summarize(view, city, version, mode)
    checks = row["checks"]
    checks["chain"] = not previous or (view["session_id"] == previous[0] and view["parent_run_id"] == previous[1])
    if live:
        row["frames"] = len(frames)
        checks["progress"] = visible and [s["role"] for s in frames if s["phase"] == "start"] == row["roles"]
        checks["receipts"] = (sum(s["phase"] == "call" for s in frames) == row["usage"]["tool_calls"]
                              and [s["ok"] for s in frames if s["phase"] == "receipt"] == [True]*row["usage"]["tool_calls"])
    if checks["verified"] and row["first"]:
        page.locator("textarea").wait_for()
        page.wait_for_function("() => !document.querySelector('textarea').disabled")
        page.locator("button.card").first.wait_for()
        detail = page.request.get(f"/api/runs/{view['run_id']}/evidence/{row['first']}")
        data = detail.json() if detail.ok else {}
        checks["evidence"] = (data.get("run_id") == view["run_id"] and data["business"]["business_id"] == row["first"]
                              and comments == {r["evidence_id"] for r in data["reviews"] if r["cited"]})
        checks["layout"] = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    return row, (view["session_id"], view["run_id"])


def check_modes(browser, url):
    # Only the health signal is simulated. Reject every write, including a stray paid request.
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    writes = []
    def intercept(route):
        if route.request.method != "GET":
            writes.append(route.request.method)
            return route.abort()
        if route.request.url.endswith("/api/health"):
            return route.fulfill(status=200, headers={"X-Hexi-Model": "deepseek-flash"})
        route.continue_()
    page.route("**/*", intercept)
    page.goto(url)
    page.locator(".model-note").get_by_text("按量计费").wait_for()
    assert page.get_by_role("button", name="AI 多智能体").get_attribute("aria-pressed") == "true"
    page.get_by_role("button", name="离线规则").click()
    page.reload()
    page.get_by_role("button", name="新建聚餐").click()
    assert page.locator(".engines [aria-pressed=true]").inner_text() == "离线规则"
    page.goto(url+"/?mode=deepseek")
    page.locator(".model-note").get_by_text("按量计费").wait_for()
    page.get_by_role("button", name="离线规则").click()
    page.reload()
    assert page.locator(".engines [aria-pressed=true]").inner_text() == "离线规则"
    page.goto(url+"/?mode=local")
    assert page.locator(".engines [aria-pressed=true]").inner_text() == "离线规则"
    assert not writes
    page.close()


def run(browser, url, mode, output, baseline):
    for city, messages in CASES.items():
        page = browser.new_page(base_url=url, viewport={"width":1440, "height":960})
        page.set_default_timeout(180000)
        page.goto(url + ("/?mode=deepseek" if mode == "dsh" else "/"))
        previous = None
        for version, msg in enumerate(messages, 1):
            row, previous = submit(page, city, version, msg, mode, previous)
            name = f"{city}-{version}.json"
            if baseline and previous:
                ref = json.loads((baseline/name).read_bytes())
                row["checks"]["same_ranking"] = row["ranking_sha256"] == ref["ranking_sha256"]
                row["checks"]["same_path"] = row["roles"] == ref["roles"] and row["reused"] == ref["reused"]
            (output/name).write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf8")
            print(city, version, row.get("first"), [k for k,v in row["checks"].items() if not v], flush=True)
            if not previous or not row["checks"]["verified"]:
                break
        if mode == "local" and previous and city == "北京":
            # Simulate a later model activation. The stored offline run must remain offline.
            page.route("**/api/health", lambda route: route.fulfill(
                status=200, headers={"X-Hexi-Model": "deepseek-flash"}))
            page.reload()
            page.locator("button.card").first.wait_for()
            assert "离线规则" in page.locator(".over").first.inner_text()
            page.get_by_role("button", name="新建聚餐").click()
            page.locator(".model-note").get_by_text("按量计费").wait_for()
        page.close()


def main():
    from playwright.sync_api import sync_playwright
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--backend-python", default=sys.executable)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--baseline", type=Path)
    p.add_argument("--allow-paid", action="store_true")
    args = p.parse_args()
    if args.allow_paid:
        if os.getenv("ENABLE_DSH") != "1" or not args.baseline:
            p.error("Online runs require ENABLE_DSH=1 and --baseline")
        for city, messages in CASES.items():
            for version in range(1, len(messages)+1):
                row = json.loads((args.baseline/f"{city}-{version}.json").read_bytes())
                if row["mode"] != "local" or not all(row["checks"].values()):
                    p.error("Local baseline failed")
    elif args.baseline:
        p.error("--baseline requires --allow-paid")
    args.output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as folder:
        proc = subprocess.Popen([args.backend_python, "-c", SERVER, folder], stdout=subprocess.PIPE,
                                env=dict(os.environ, ENABLE_DSH=str(int(args.allow_paid))))
        try:
            url = "http://127.0.0.1:" + str(int(proc.stdout.readline()))
            for _ in range(60):
                try:
                    with urllib.request.urlopen(url+"/api/health",timeout=3) as status:
                        if args.allow_paid and status.headers.get("X-Hexi-Model") != "deepseek-flash":
                            raise RuntimeError("DeepSeek unavailable")
                    break
                except OSError:
                    time.sleep(1)
            else:
                raise RuntimeError("Server unavailable")
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                if not args.allow_paid:
                    check_modes(browser, url)
                run(browser, url, "dsh" if args.allow_paid else "local", args.output, args.baseline)
                browser.close()
        finally:
            proc.terminate()
            proc.wait()
    files = list(args.output.glob("*.json"))
    return int(len(files) != 5 or not all(all(json.loads(f.read_bytes())["checks"].values()) for f in files))


if __name__ == "__main__":
    raise SystemExit(main())
