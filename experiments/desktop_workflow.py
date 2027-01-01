"""Offline desktop interaction checks. Temporary sessions, no model or tile service."""
import argparse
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
    print("PASS layout / clarification / signals / shortlist / map / restore / isolation")


def main():
    from playwright.sync_api import sync_playwright
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend-python", required=True)
    args = cli.parse_args()
    with TemporaryDirectory() as folder:
        proc = subprocess.Popen([args.backend_python, "-c", SERVER, folder], stdout=subprocess.PIPE,
                                env=dict(os.environ, ENABLE_DSH="0"))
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
                check(browser.new_page(), url)
                browser.close()
        finally:
            proc.terminate()
            proc.wait()


if __name__ == "__main__":
    main()
