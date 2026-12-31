"""Exercise the desktop error states with synthetic responses and no API server."""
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


def main():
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
                browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
