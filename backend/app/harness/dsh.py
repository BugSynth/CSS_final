"""One isolated DSH SDK protocol turn. Only explicitly registered tools are mounted."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
from uuid import uuid4

from backend.app.schemas.contracts import Role

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "node_modules/@deepseek-ai/dsh/lib/bin.js"
LOCAL_NODE = ROOT / "tools/node-v24.22.3-win-x64/node.exe"
TOOLS = {
    "requirement": [],
    "restaurant": ["search_restaurants", "analyze_reviews"],
    "recommendation": ["score_restaurants"],
    "verification": ["verify_recommendation"],
}
PROMPTS = {
    "requirement": "你负责识别多人需求和缺失字段。",
    "restaurant": "你负责餐厅检索和评论方面证据。",
    "recommendation": "你负责依据评分工具的数值解释推荐。",
    "verification": "你负责独立核验，指出错误字段和修复对象。",
}


def api_key() -> str:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    path = ROOT / ".env"
    if not key and path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "DEEPSEEK_API_KEY":
                key = value.strip().strip("\"'")
                break
    if not key:
        raise RuntimeError("Set DEEPSEEK_API_KEY in the environment or .env")
    return key


def profile_patch(plugin: Path | None) -> list[dict]:
    disabled = [
        "persistent-pwsh", "persistent-bash", "tool-fs", "working-directory-context",
        "session-log-deepseek", "plugin-package-inventory-deepseek",
    ]
    patch = [{"id": item, "disabled": True} for item in disabled]
    if plugin:
        patch.append({"insert": [{"id": "restaurant-tools", "name": plugin.resolve().as_posix()}]})
    return patch


def rpc(process, sequence, method, params, events):
    message = {"jsonrpc": "2.0", "id": sequence, "method": method, "params": params}
    process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()
    for line in process.stdout:
        frame = json.loads(line)
        if frame.get("method") == "session.event":
            events.append(frame["params"]["event"])
        if frame.get("id") == sequence and "method" not in frame:
            if "error" in frame:
                raise RuntimeError(f"DSH {method} failed: {frame['error']['code']}")
            return frame["result"]
    raise RuntimeError(f"DSH closed before {method} completed")


def run_agent(role: Role, prompt: str, *, plugin: Path | None = None,
              tool_outputs: dict | None = None, fault: str = "",
              timeout: int = 55) -> tuple[str, list[dict]]:
    """Run an isolated session. The caller owns cross-turn state and evidence."""
    if not CLI.is_file():
        raise RuntimeError("Install the pinned DSH runtime using pnpm install --frozen-lockfile")
    allowed = {"path", "systemroot", "comspec", "temp", "tmp", "pathext", "windir",
               "userprofile", "localappdata", "appdata"}
    env = {key: value for key, value in os.environ.items() if key.lower() in allowed}
    events = []
    with TemporaryDirectory(prefix="css-dsh-") as directory:
        root = Path(directory)
        patch = root / "profile.yml"
        patch.write_text(json.dumps(profile_patch(plugin)), encoding="utf8")
        env.update(DSH_HOME=str(root / "home"), DSH_SYSTEM_PROMPT=PROMPTS[role],
                   DEEPSEEK_API_KEY=api_key())
        if plugin:
            env.update(PROBE_TOOLS=json.dumps(TOOLS[role]), PROBE_FAULT=fault,
                       PROBE_OUTPUTS=json.dumps(tool_outputs or {}))
        node = os.getenv("DSH_NODE") or (str(LOCAL_NODE) if LOCAL_NODE.is_file() else "node")
        command = [node, str(CLI), "--profile", "sdk-minimal",
                   "--patch", str(patch)]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf8", env=env, cwd=root) as process:
            timer = Timer(timeout, process.kill)
            timer.start()
            try:
                rpc(process, 1, "initialize", {
                    "cwd": str(root), "provider": "deepseek-official",
                    "model": "deepseek-flash", "maxTokens": 1200,
                }, events)
                session = {"sessionId": "test-" + uuid4().hex}
                rpc(process, 2, "session/prompt", {
                    **session, "contentBlocks": [{"type": "text", "text": prompt}],
                }, events)
                rpc(process, 3, "session/wait", session, events)
                rpc(process, 4, "shutdown", {}, events)
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                timer.cancel()
    endings = [e["data"]["reason"]["kind"] for e in events if e["type"] == "turn/end"]
    if not endings or endings[-1] != "completed":
        raise RuntimeError("DSH did not complete the turn")
    for event in reversed(events):
        if event["type"] == "assistant/message":
            blocks = event["data"]["message"]["content"]
            return "".join(b["text"] for b in blocks if b["type"] == "text"), events
    raise RuntimeError("DSH produced no assistant message")
