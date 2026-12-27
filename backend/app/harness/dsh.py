"""DSH SDK turns with optional per-run, per-role conversation history."""

import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Timer
from uuid import NAMESPACE_URL, uuid4, uuid5

from backend.app.schemas.contracts import Role

ROOT = Path(__file__).resolve().parents[3]
SESSIONS = ROOT / "data/dsh-sessions"
CLI = ROOT / "node_modules/@deepseek-ai/dsh/lib/bin.js"
LOCAL_NODE = ROOT / "tools/node-v24.22.3-win-x64/node.exe"
MODEL_SETTINGS = {"provider": "deepseek-official", "model": "deepseek-flash", "maxTokens": 1200}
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


@contextmanager
def session_workspace(role: Role, run_id: str | None, resume: bool):
    if run_id is None and not resume:
        with TemporaryDirectory(prefix="css-dsh-") as directory:
            yield Path(directory), uuid4().hex
        return
    if not run_id or not run_id.strip():
        raise ValueError("A nonempty run_id is required")
    # Never use caller-provided IDs as path components.
    session_id = uuid5(NAMESPACE_URL, f"css-dsh/{role}/{run_id}").hex
    root = SESSIONS / session_id
    ready = root / "ready"
    if resume:
        if not ready.is_file():
            raise FileNotFoundError("No completed DSH turn for this run and role")
    else:
        root.mkdir(parents=True, exist_ok=False)
    lock = root / "in-use"
    lock.touch(exist_ok=False)
    try:
        yield root, session_id
        ready.touch()
    finally:
        if not resume and not ready.exists():
            # Only discard the new directory created by this failed first turn.
            shutil.rmtree(root)
        else:
            lock.unlink()


def resume_run(run_id: str, user_message: str, *, role: Role = "requirement", **options):
    """Resume the previous DSH conversation without replaying a synthetic history."""
    return run_agent(role, user_message, run_id=run_id, resume=True, **options)


def run_agent(role: Role, prompt: str, *, plugin: Path | None = None,
              tool_outputs: dict | None = None, fault: str = "", business_env: dict | None = None,
              run_id: str | None = None, resume: bool = False,
              timeout: int = 55) -> tuple[str, list[dict]]:
    """Omit run_id for an isolated turn. A supplied ID starts a resumable session."""
    if not CLI.is_file():
        raise RuntimeError("Install the pinned DSH runtime using pnpm install --frozen-lockfile")
    allowed = {"path", "systemroot", "comspec", "temp", "tmp", "pathext", "windir",
               "userprofile", "localappdata", "appdata"}
    env = {key: value for key, value in os.environ.items() if key.lower() in allowed}
    events = []
    with session_workspace(role, run_id, resume) as (root, session_id):
        patch = root / "profile.yml"
        patch.write_text(json.dumps(profile_patch(plugin)), encoding="utf8")
        env.update(DSH_HOME=str(root / "home"), DSH_SYSTEM_PROMPT=PROMPTS[role],
                   DEEPSEEK_API_KEY=api_key())
        if business_env:
            env.update(business_env)
        elif plugin:
            env.update(PROBE_TOOLS=json.dumps(TOOLS[role]), PROBE_FAULT=fault,
                       PROBE_OUTPUTS=json.dumps(tool_outputs or {}))
        node = os.getenv("DSH_NODE") or (str(LOCAL_NODE) if LOCAL_NODE.is_file() else "node")
        command = [node, str(CLI), "--profile", "sdk-minimal",
                   "--patch", str(patch)]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf8", env=env, cwd=root) as process:
            expired = Event()

            def stop():
                expired.set()
                process.kill()

            timer = Timer(timeout, stop)
            timer.start()
            try:
                rpc(process, 1, "initialize", {
                    "cwd": str(root), **MODEL_SETTINGS,
                }, events)
                session = {"sessionId": session_id}
                if resume:
                    rpc(process, 2, "session/resume", session, events)
                rpc(process, 3, "session/prompt", {
                    **session, "contentBlocks": [{"type": "text", "text": prompt}],
                }, events)
                rpc(process, 4, "session/wait", session, events)
                rpc(process, 5, "shutdown", {}, events)
            finally:
                timer.cancel()
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                if expired.is_set():
                    raise TimeoutError("DSH turn timed out")
        return completed_turn(events)


def completed_turn(events: list[dict]) -> tuple[str, list[dict]]:
    endings = [e["data"]["reason"]["kind"] for e in events if e["type"] == "turn/end"]
    if not endings or endings[-1] != "completed":
        raise RuntimeError("DSH did not complete the turn")
    for event in reversed(events):
        if event["type"] == "assistant/message":
            blocks = event["data"]["message"]["content"]
            return "".join(b["text"] for b in blocks if b["type"] == "text"), events
    raise RuntimeError("DSH produced no assistant message")
