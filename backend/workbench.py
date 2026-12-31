"""Windows launcher for a prebuilt, single-origin HeXi workbench."""
import argparse
import asyncio
import ctypes
from ctypes import wintypes
from contextlib import closing
import hashlib
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:5177/"
DIST = ROOT / "frontend/dist"
LOG = ROOT / "data/workbench.log"
NAME = "Local\\Hexi-" + hashlib.sha256(str(ROOT).casefold().encode()).hexdigest()[:24]


def kernel_function(name, result, *args):
    fn = getattr(ctypes.WinDLL("kernel32", use_last_error=True), name)
    fn.argtypes, fn.restype = args, result
    return fn


class StopSignal:
    """A per-checkout, per-login Windows event. No HTTP shutdown endpoint or PID file."""
    def __init__(self):
        handle, flag, word = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
        self.create = kernel_function("CreateEventW", handle, ctypes.c_void_p, flag, flag, wintypes.LPCWSTR)
        self.open = kernel_function("OpenEventW", handle, word, flag, wintypes.LPCWSTR)
        self.close = kernel_function("CloseHandle", flag, handle)
        self.signal = kernel_function("SetEvent", flag, handle)
        self.wait = kernel_function("WaitForSingleObject", word, handle, word)

    def active(self, stop=False):
        event = self.open(0x0002, False, NAME)  # EVENT_MODIFY_STATE
        if not event:
            if ctypes.get_last_error() == 2:
                return False
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if stop and not self.signal(event):
                raise ctypes.WinError(ctypes.get_last_error())
            return True
        finally:
            self.close(event)


def serve(signal):
    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from backend.app.main import app

    app.mount("/", StaticFiles(directory=DIST, html=True))
    event = signal.create(None, True, False, NAME)
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=5177, access_log=False))

        async def monitor():
            while not server.should_exit:
                if signal.wait(event, 0) == 0:
                    server.should_exit = True
                    return
                await asyncio.sleep(0.2)

        async def run():
            watcher = asyncio.create_task(monitor())
            try:
                await server.serve()
            finally:
                watcher.cancel()

        asyncio.run(run())
    finally:
        signal.close(event)


def preflight(online):
    from backend.app.services.dianping import DB
    from backend.app.harness import dsh

    if not (DIST / "index.html").is_file():
        raise RuntimeError("缺少前端构建。请先在 frontend 中执行 corepack pnpm@11.28.5 build。")
    if not DB.is_file():
        raise RuntimeError(f"未找到三城快照：{DB}")
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != ("dianping-cn-v1",):
            raise RuntimeError("三城快照版本不匹配。")
        for table in ("business", "review"):
            if not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise RuntimeError("快照没有商户或评论。")
    if online:
        import shutil
        if not dsh.CLI.is_file() or not (os.getenv("DSH_NODE") or dsh.LOCAL_NODE.is_file() or shutil.which("node")):
            raise RuntimeError("DeepSeek 需要安装 DSH 和 Node。")
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", 5177))
        except OSError:
            raise RuntimeError("5177 已被占用或不可用。未关闭其他服务。") from None


def start(signal, args):
    model = None
    child = None
    if not signal.active():
        preflight(args.deepseek)
        with LOG.open("wb") as log:
            child = subprocess.Popen(
                [sys.executable, "-m", "backend.workbench", "serve"], cwd=ROOT,
                env=dict(os.environ, ENABLE_DSH="1" if args.deepseek else "0", PYTHONUTF8="1"),
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if child and child.poll() is not None and not signal.active():
            break
        if signal.active():
            try:
                with client.open(URL + "api/health", timeout=2) as response:
                    model = response.headers.get("X-Hexi-Model")
                with client.open(URL, timeout=2) as response:
                    if model and "合席" in response.read().decode("utf8"):
                        break
            except (OSError, UnicodeError):
                pass
        time.sleep(0.3)
    else:
        model = None
    if not signal.active() or not model:
        raise RuntimeError(f"启动失败或超时，请查看 {LOG}")
    print("合席工作台已就绪", URL)
    print("DeepSeek 可选，发送时会计费。" if model != "off" else "当前为本地模式。")
    if args.deepseek and model == "off":
        print("未启用 DeepSeek。请检查本机配置，关闭后带 --deepseek 重新启动。")
    if not args.no_browser:
        os.startfile(URL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop", "serve"])
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--deepseek", action="store_true")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows only")
    signal = StopSignal()
    if args.action == "serve":
        serve(signal)
    elif args.action == "start":
        start(signal, args)
    elif not signal.active(stop=True):
        print("没有由本脚本启动的工作台，其他服务保持不变。")
    else:
        for _ in range(100):
            time.sleep(0.15)
            if not signal.active():
                print("工作台已关闭，会话记录已保留。")
                return
        raise RuntimeError("已请求关闭，仍有任务结束中。稍后可再次检查。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ImportError, sqlite3.Error) as error:
        print("工作台操作失败：", error, file=sys.stderr)
        sys.exit(1)
