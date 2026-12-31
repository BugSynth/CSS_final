"""Exercise the desktop error states with synthetic responses and no API server."""
import argparse
import json
import subprocess
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from playwright.sync_api import sync_playwright


def check(browser, url, code, expected):
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(10000)
    requests = []

    def intercept(route):
        if route.request.url.endswith("/health"):
            route.fulfill(json={}, headers={"X-Hexi-Model": "deepseek-flash"})
            return
        requests.append(route.request.method)
        body = '{"phase":"start","role":"requirement","trigger":"user_request"}\n'
        if code:
            body += '{"phase":"error","code":"' + code + '"}\n'
        route.fulfill(status=201, content_type="application/x-ndjson", body=body)

    page.route("**/api/**", intercept)
    page.goto(url + "/?mode=deepseek")
    message = "上海两人聚餐，人均最多80元。"
    page.locator("textarea").fill(message)
    page.locator("form button.primary").click()
    page.locator(".send [role=alert]").filter(has_text=expected).wait_for()
    page.locator(".crew-head").filter(has_text="执行中断").wait_for()
    if (requests != ["POST"] or page.locator("button.card").count()
            or page.locator("textarea").input_value() != message
            or not page.locator("form button.primary").is_enabled()):
        raise RuntimeError("Unsafe failure state")
    page.close()
    print(code or "stream_closed", "PASS")


def check_update(browser, url, versions, fault):
    """Simulate an interrupted second POST. The fixture server never calls DSH."""
    first, latest = versions
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(15000)
    submits, reads = [], []

    def intercept(route):
        req = route.request
        if req.url.endswith("/health"):
            route.fulfill(json={}, headers={"X-Hexi-Model": "deepseek-flash"})
        elif req.method == "GET" and req.url.endswith("/sessions/" + first["session_id"]):
            reads.append(req.url)
            route.fulfill(json=latest if fault != "timeout" else first)
        elif req.method == "POST":
            submits.append(req.post_data_json)
            if req.url.endswith("/sessions"):
                body = json.dumps({"phase": "result", "view": first}, ensure_ascii=False)
            elif fault == "conflict":
                route.fulfill(status=409, json={"detail": "stale_context"})
                return
            else:
                body = json.dumps({"phase":"start", "role":"requirement", "trigger":"user_reply"}) + chr(10)
                if fault == "timeout":
                    body += json.dumps({"phase":"error","code":"model_timeout"})
            route.fulfill(status=200 if len(submits)>1 else 201, content_type="application/x-ndjson",
                          body=body + chr(10))
        else:
            route.abort()

    page.route("**/api/**", intercept)
    page.goto(url + "/?mode=deepseek")
    editor = page.locator("textarea")
    send = page.locator("form button.primary")
    editor.fill(first["request"]["original_text"])
    send.click()
    card = page.locator("button.card").first
    original = card.inner_text()
    change = "人均上限调整到120元"
    editor.fill(change)
    send.click()
    if fault == "conflict":
        page.locator(".send [role=alert]").filter(has_text="已加载最新会话").wait_for()
    else:
        warning = "响应超时" if fault == "timeout" else "请勿重复提交"
        page.locator(".send [role=alert]").filter(has_text=warning).wait_for()
        page.locator(".updating").filter(has_text="上次核验结果").wait_for()
        if card.inner_text() != original:
            raise RuntimeError("Draft replaced last verified result")
        page.get_by_label("刷新会话").click()
        page.locator(".updating").wait_for(state="detached")
    expected = "80" if fault == "timeout" else "120"
    page.locator(".chips").filter(has_text="上限 ¥" + expected).wait_for()
    if (len(submits) != 2 or submits[1].get("request_version") != 1 or len(reads) != 1
            or editor.input_value() != change or not send.is_enabled()
            or (card.inner_text() == original) != (fault == "timeout")):
        raise RuntimeError("Unsafe second-turn recovery")
    page.close()
    print("update", fault, "PASS")


def versions(python):
    # Obtain two verified local responses, then mock only the browser transport.
    code = """
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from fastapi.testclient import TestClient
from backend.app.main import create_app
from experiments.verify_workspace import MESSAGE
with TemporaryDirectory() as tmp, TestClient(create_app(session_path=Path(tmp)/'session.db')) as client:
    first = client.post('/api/sessions', json=dict(mode='local',message=MESSAGE)).raise_for_status().json()
    second = client.post('/api/sessions/'+first['session_id']+'/messages',
                         json=dict(request_version=1,message='人均上限调整到120元')).raise_for_status().json()
    print(json.dumps([first,second]))
"""
    views = json.loads(subprocess.check_output([python, "-c", code]))
    for view in views:
        if view["verification"]["verdict"] != "PASS":
            raise RuntimeError("Expected verified local fixtures")
        view["mode"] = "dsh"
    return views


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-python", help="Also simulate updates using two locally verified snapshot views")
    args = parser.parse_args()
    handler = partial(SimpleHTTPRequestHandler, directory="frontend/dist")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                url = f"http://127.0.0.1:{server.server_port}"
                for code, text in [("model_timeout", "响应超时"), ("model_rate_limited", "请求过于频繁"),
                                   ("", "请勿重复提交")]:
                    check(browser, url, code, text)
                if args.backend_python:
                    views = versions(args.backend_python)
                    for fault in ("timeout", "disconnect", "conflict"):
                        check_update(browser, url, views, fault)
                browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
