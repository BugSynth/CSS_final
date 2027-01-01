"""Real DSH subprocesses, loopback model responses and no API credential."""

import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from backend.app.harness import dsh
from backend.app.agents.requirement.parser import parse
from backend.app.schemas.api import AgentInput


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(request)
        index = len(self.server.requests)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(event, **data):
            payload = json.dumps({"type": event, **data})
            self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode())

        send("message_start", message=dict(id=f"msg_{index}", type="message", role="assistant",
             content=[], model="deepseek-flash", stop_reason=None, stop_sequence=None,
             usage={"input_tokens": 7, "output_tokens": 0}))
        if hasattr(self.server, "steps"):
            tool, reply = self.server.steps[index - 1]
        else:
            tool = "verify_recommendation" if index == 3 else None
            reply = getattr(self.server, "reply", f"fixture-reply-{index}")
        if tool:
            block = dict(type="tool_use", id=f"call-{index}", name=tool, input={})
            delta = dict(type="input_json_delta", partial_json="{}")
        else:
            block = dict(type="text", text="")
            delta = dict(type="text_delta", text=reply)
        send("content_block_start", index=0, content_block=block)
        send("content_block_delta", index=0, delta=delta)
        send("content_block_stop", index=0)
        send("message_delta", delta={"stop_reason": "tool_use" if tool else "end_turn",
                                    "stop_sequence": None}, usage={"output_tokens": 4})
        send("message_stop")


def test_failed_start_allows_retry_and_failed_resume_preserves_history(tmp_path, monkeypatch):
    monkeypatch.setattr(dsh, "SESSIONS", tmp_path)
    with pytest.raises(RuntimeError):
        with dsh.session_workspace("requirement", "r1", False):
            raise RuntimeError("failed first turn")
    with dsh.session_workspace("requirement", "r1", False) as original:
        pass
    with pytest.raises(RuntimeError):
        with dsh.session_workspace("requirement", "r1", True):
            raise RuntimeError("failed resume")
    with dsh.session_workspace("requirement", "r1", True) as resumed:
        assert resumed == original
        with pytest.raises(FileExistsError):
            with dsh.session_workspace("requirement", "r1", True):
                pytest.fail("concurrent writer accepted")


def test_native_resume_and_tool_isolation(tmp_path, monkeypatch):
    node = os.getenv("DSH_NODE") or (str(dsh.LOCAL_NODE) if dsh.LOCAL_NODE.is_file() else "node")
    if not dsh.CLI.is_file():
        pytest.skip("DSH runtime is not installed")
    try:
        version = subprocess.check_output([node, "-p", "process.versions.node"], text=True)
    except FileNotFoundError:
        pytest.skip("Node is not installed")
    v = tuple(map(int, version.strip().split(".")))
    if not ((24, 22, 3) <= v < (25,) or v >= (26, 13, 1)):
        pytest.skip("Node does not meet the pinned DSH engine requirement")

    monkeypatch.setattr(dsh, "SESSIONS", tmp_path)
    monkeypatch.setattr(dsh, "api_key", lambda: "fixture-local")
    patch = dsh.profile_patch
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as server:
        server.requests = []
        config = {"baseURL": f"http://127.0.0.1:{server.server_port}", "apiKeyEnv": "DEEPSEEK_API_KEY"}
        monkeypatch.setattr(dsh, "profile_patch", lambda plugin: patch(plugin) + [
            {"id": "llm-deepseek", "config": config}])
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            first, _ = dsh.run_agent("requirement", "initial-551", run_id="r1")
            assert first == "fixture-reply-1"
            with pytest.raises(FileExistsError):
                dsh.run_agent("requirement", "duplicate", run_id="r1")
            with pytest.raises(FileNotFoundError):
                dsh.resume_run("r1", "wrong role", role="restaurant")
            with pytest.raises(FileNotFoundError):
                dsh.resume_run("missing", "unknown run")
            second, _ = dsh.resume_run("r1", "followup-999")
            assert second == "fixture-reply-2"
            context = json.dumps(server.requests[1]["messages"])
            assert all(value in context for value in ("initial-551", first, "followup-999"))

            _, events = dsh.run_agent("recommendation", "check tools",
                                      plugin=Path(__file__).with_name("fixture-tools.mjs"))
            request = server.requests[2]
            assert "initial-551" not in json.dumps(request["messages"])
            assert [tool["name"] for tool in request["tools"]] == ["score_restaurants"]
            results = [e["data"]["message"] for e in events if e["type"] == "tool/result"]
            assert results and results[0]["isError"]

            # Exercise the complete DSH transport and typed Agent 1 response.
            sample = json.loads((Path(__file__).parents[1] / "fixtures/day3.json").read_text("utf8"))
            server.reply = json.dumps({"city": "北京", "members": [
                {"member_id": "甲", "preferences": {"清淡": 1}},
                {"member_id": "乙"}, {"member_id": "丙"}]})
            body = AgentInput(context=sample["context"], message=sample["messages"]["budget"] + "甲口味清淡。")
            result = parse(body, use_model=True)
            assert result.data.members[0].preferences == {"清淡": 1}
            assert result.missing_fields == ["budget"]
            monkeypatch.setenv("HEXI_REQUIREMENT_PROFILE", "skills")
            server.reply = json.dumps({"operations": [
                {"action": "like", "member": "乙", "value": "安静", "quote": "乙喜欢安静"}]})
            follow = AgentInput(context=sample["context"], request=result.data, message="按人数均摊，乙喜欢安静")
            updated = parse(follow, use_model=True)
            assert updated.data.members[1].preferences == {"安静": 1}
            assert updated.data.max_avg_cost_cny == 100
            assert "conversation-update" in json.dumps(server.requests[-1]["messages"])
            with pytest.raises(TimeoutError):
                dsh.run_agent("requirement", "timeout", timeout=0.01)
        finally:
            server.shutdown()
