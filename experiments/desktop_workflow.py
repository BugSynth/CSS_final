"""Offline desktop interaction checks. Temporary sessions, no model or tile service."""
import argparse
import json
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory
import time
import urllib.request

from experiments.desktop_cities import SERVER


def check(page, url):
    errors = []
    page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
    page.set_default_timeout(45000)
    page.goto(url)
    for width, height in [(1366, 768), (1440, 900)]:
        page.set_viewport_size(dict(width=width, height=height))
        page.locator(".intro").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    draft = page.locator("textarea")
    send = page.locator('[aria-label="发送"]')
    draft.fill("上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，总预算160元。")
    send.click()
    page.get_by_role("button", name="按人数均摊").click()
    assert draft.input_value() == "按人数均摊"
    assert not page.locator(".card").count()
    send.click()
    page.locator(".card").first.wait_for()
    assert "上限 ¥80" in page.locator(".hero").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not page.locator(".usage").evaluate("e=>e.open")
    page.locator(".usage summary").click()
    assert "本地模式不调用外部模型" in page.locator(".usage").inner_text()
    page.locator(".usage summary").click()
    first = page.locator(".card .shop-name").first.inner_text()
    page.get_by_role("button", name="单独运行", exact=True).click()
    page.locator(".probe-edit input").fill("人均上限改为120元")
    for role, expected in [("需求分析", "人均上限 ¥120"), ("餐厅检索", "条依据"),
                           ("协同推荐", "推荐草稿"), ("独立核验", "核验 PASS")]:
        page.locator(".roles").get_by_role("button", name=role).click()
        page.locator(".probe-summary").filter(has_text=expected).wait_for()
        assert "模型回复 0" in page.locator(".probe-summary").inner_text()
        assert not page.locator("dialog pre").is_visible()
    page.keyboard.press("Escape")
    assert "上限 ¥80" in page.locator(".hero").inner_text()
    assert first == page.locator(".card .shop-name").first.inner_text()
    page.locator(".card").first.click()
    page.locator("dialog blockquote").first.wait_for()
    assert "安静 · 正向" in page.locator("dialog[open]").inner_text()
    assert "成员下界平均" in page.locator("dialog[open]").inner_text()
    page.keyboard.press("Escape")
    page.locator(".pick-toggle").first.click()
    page.locator(".pager button").last.click()
    second = page.locator(".card .shop-name").first.inner_text()
    assert second != first
    page.locator(".pick-toggle").first.click()
    page.locator(".pick-bar button").click()
    assert page.locator(".short-name").all_inner_texts() == [first, second]
    page.wait_for_function("!document.querySelector('.short-scroll').innerText.includes('读取中')")
    assert "重新核对" not in page.locator(".short-scroll").inner_text()
    page.locator(".short-tools button").click()
    page.locator(".map-pin").first.wait_for()
    assert page.locator(".map-options button span").all_inner_texts() == [first, second]
    page.locator(".map-options button").last.click()
    page.get_by_text("门店详情", exact=True).click()
    assert page.locator("dialog[open] h2").last.inner_text() == second
    page.keyboard.press("Escape")
    page.reload()
    page.locator(".pick-bar button").click()
    assert page.locator(".short-name").all_inner_texts() == [first, second]
    page.locator(".shortlist [aria-label^=移除]").first.click()
    assert page.locator(".short-name").all_inner_texts() == [second]
    page.keyboard.press("Escape")
    page.get_by_text("新建聚餐", exact=True).click()
    page.locator(".intro").wait_for()
    assert not page.locator(".pick-bar").count() and not errors
    print("PASS layout / clarification / four probes / signals / shortlist / map / restore / isolation")


def loopback_server(folder):
    """Test-only process. Replace the provider and its credential before opening the app."""
    import socket
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from unittest.mock import patch

    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from backend.app.harness import dsh
    from backend.app.main import create_app
    from backend.tests.harness.test_dsh import LocalModel

    cfg = dsh.profile_patch
    initial = dict(city="上海", members=[dict(member_id="甲", preferences={"本帮菜": 1}),
                                        dict(member_id="乙", preferences={"安静": 1})])
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as server:
        config = {"baseURL": f"http://127.0.0.1:{server.server_port}", "apiKeyEnv": "DEEPSEEK_API_KEY"}
        server.requests = []
        server.steps = [(None, json.dumps(initial)), ("search_restaurants", ""), ("analyze_reviews", ""),
                        (None, "ignored"), ("score_restaurants", ""), (None, "ignored"),
                        ("verify_recommendation", ""), (None, "ignored"), (None, '{"operations":[]}')]
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with patch.object(dsh, "api_key", return_value="fixture-local"), patch.object(
                    dsh, "profile_patch", lambda plugin: cfg(plugin) + [{"id":"llm-deepseek", "config":config}]):
                app = create_app(session_path=Path(folder) / "loopback.db")
                app.mount("/", StaticFiles(directory="frontend/dist", html=True))
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    print(sock.getsockname()[1], flush=True)
                    uvicorn.Server(uvicorn.Config(app, log_level="error")).run(sockets=[sock])
        finally:
            server.shutdown()


def check_skills(page, url):
    page.set_default_timeout(90000)
    page.goto(url + "/?mode=deepseek")
    message = "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。"
    page.locator("textarea").fill(message)
    page.locator("form button.primary").click()
    page.locator("button.card").first.wait_for()
    assert not page.locator(".usage").evaluate("e=>e.open")
    page.locator(".usage summary").click()
    page.locator(".usage").get_by_text("已加载技能", exact=False).first.wait_for()
    usage = page.locator(".usage").inner_text()
    assert all(label in usage for label in ("聚餐意图", "快照检索", "评论与反例", "评分与引用", "多人取舍", "独立回查"))
    page.locator(".journal-open").click()
    with page.expect_download() as download:
        page.get_by_role("button", name="导出全部 JSON").click()
    exported = download.value.path().read_text(encoding="utf8")
    attempts = [event["usage"] for event in json.loads(exported)["events"] if event.get("usage")]
    assert [a["model_calls"] for a in attempts] == [1, 3, 2, 2]
    assert all(a["skills"] for a in attempts)
    assert not any(term in exported for term in (message, "fixture-local", "ignored", "original_text", "excerpt"))
    page.keyboard.press("Escape")
    page.get_by_role("button", name="单独运行", exact=True).click()
    page.locator(".probe-edit input").fill("人均上限改为120元")
    page.locator(".roles").get_by_role("button", name="需求分析").click()
    page.locator(".probe-summary").filter(has_text="多轮修改").wait_for()
    assert "人均上限 ¥120" in page.locator(".probe-summary").inner_text()
    page.keyboard.press("Escape")
    assert "上限 ¥80" in page.locator(".hero").inner_text()
    print("PASS loopback DSH / collapsed skills / journal export / isolated update")


def main():
    from playwright.sync_api import sync_playwright
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend-python", required=True)
    cli.add_argument("--loopback", action="store_true", help="Use fixture replies through real DSH")
    args = cli.parse_args()
    command = ("from experiments.desktop_workflow import loopback_server; import sys; loopback_server(sys.argv[1])"
               if args.loopback else SERVER)
    with TemporaryDirectory() as folder:
        proc = subprocess.Popen([args.backend_python, "-c", command, folder], stdout=subprocess.PIPE,
                                env=dict(os.environ, ENABLE_DSH=str(int(args.loopback)),
                                         HEXI_REQUIREMENT_PROFILE="skills", HEXI_BUSINESS_PROFILE="skills"))
        try:
            url = "http://127.0.0.1:" + str(int(proc.stdout.readline()))
            for _ in range(60):
                try:
                    with urllib.request.urlopen(url + "/api/health", timeout=3):
                        break
                except OSError:
                    time.sleep(.5)
            else:
                raise RuntimeError("Server unavailable")
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                exercise = check_skills if args.loopback else check
                exercise(browser.new_page(), url)
                browser.close()
        finally:
            proc.terminate()
            proc.wait()


if __name__ == "__main__":
    main()
