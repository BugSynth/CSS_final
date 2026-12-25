"""One ephemeral loopback capability per DSH role. Inputs and full results stay in Python."""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from backend.app.harness import dsh
from backend.app.harness.llm import ModelError
from backend.app.orchestration.allergy import preference_request
from backend.app.schemas.api import AgentOutput
from backend.app.services.reviews import analyze_reviews
from backend.app.services.search import search_restaurants

PLUGIN = Path(__file__).with_name("business-tools.mjs")


class BusinessTurn:
    def __init__(self, role, body, path, dispatch):
        self.role, self.body, self.path, self.dispatch = role, body, path, dispatch
        self.tools = dsh.TOOLS[role]
        self.called = []
        self.sample = self.output = None

    def invoke(self, name):
        i = len(self.called)
        if i >= len(self.tools) or self.tools[i] != name:
            raise ValueError("tool out of order")
        self.called.append(name)
        ctx = self.body.context
        if name == "search_restaurants":
            self.sample = search_restaurants(preference_request(self.body.request), ctx.snapshot_id,
                                             path=self.path, seed=0, limit=20, review_limit=10)
            return {"sample_size": len(self.sample.candidates), "pending": len(self.sample.pending_ids)}
        if name == "analyze_reviews":
            if self.sample is None:
                raise ValueError("missing sample")
            data = analyze_reviews(preference_request(self.body.request), self.sample, path=self.path, expand_to=50)
            self.output = AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=self.role,
                                      success=True, data=data, evidence_refs=[e.evidence_id for e in data.evidence],
                                      next_actions=["recommendation"])
            return {"shops": len(data.candidates), "matches": len(data.matches), "evidence": len(data.evidence)}
        self.output = self.dispatch(self.role, self.body, self.path)
        if not self.output.success:
            raise ValueError("business validation failed")
        data = self.output.data
        if name == "score_restaurants":
            return {"ranked": len(data.ranking), "pending": len(data.pending), "rejected": len(data.rejected)}
        return {"verdict": data.verdict, "issues": len(data.issues)}


@contextmanager
def bridge(turn):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + token:
                self.send_error(403)
                return
            try:
                summary = turn.invoke(self.path.removeprefix("/"))
            except (ValueError, OSError, sqlite3.Error, ArithmeticError):
                self.send_error(409)
                return
            body = json.dumps(summary).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield {"DINING_TOKEN": token, "DINING_URL": f"http://127.0.0.1:{server.server_port}",
                   "DINING_TOOLS": json.dumps(turn.tools)}
        finally:
            server.shutdown()
            thread.join()


def run_business(role, body, path, dispatch, trace):
    turn = BusinessTurn(role, body, path, dispatch)
    prompt = ("请依次逐个调用以下无参数工具，每个只调用一次，不要并行：" + "、".join(turn.tools)
              + "。输入已由调度器绑定。工具失败请停止。完成后简短概述工具结果，不添加事实。")
    try:
        with bridge(turn) as env:
            _, events = dsh.run_agent(role, prompt, plugin=PLUGIN, business_env=env)
    except TimeoutError:
        raise ModelError("model_timeout") from None
    except (OSError, RuntimeError, ValueError):
        raise ModelError("model_unavailable") from None
    trace.extend(events)
    headers = [e["data"]["header"] for e in events if e["type"] == "request/header"]
    calls = [e["data"]["name"] for e in events if e["type"] == "tool/call"]
    results = [e["data"]["message"] for e in events if e["type"] == "tool/result"]
    if not headers or any(sorted(t["name"] for t in h.get("tools", [])) != sorted(turn.tools) for h in headers):
        raise ModelError("unexpected_tool_permissions")
    if (calls != turn.tools or turn.called != turn.tools or len(results) != len(turn.tools)
            or any(m.get("isError") for m in results) or not turn.output or not turn.output.success):
        raise ModelError("business_tool_failed")
    return turn.output
