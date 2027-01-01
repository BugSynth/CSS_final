"""One ephemeral loopback capability per DSH role. Inputs and full results stay in Python."""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from contextvars import copy_context
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from backend.app.harness import dsh, judgments
from backend.app.harness.llm import ModelError
from backend.app.orchestration.sampling import search_for
from backend.app.schemas.api import AgentOutput
from backend.app.skills import business as skills

PLUGIN = Path(__file__).with_name("business-tools.mjs")


class BusinessTurn:
    def __init__(self, role, body, path, dispatch):
        self.role, self.body, self.path, self.dispatch = role, body, path, dispatch
        self.tools = dsh.TOOLS[role]
        self.called = []
        self.summaries = []
        self.skills = skills.select(role, body.request)
        self.sample = self.output = None

    def invoke(self, name):
        summary = self._invoke(name)
        if self.output and self.skills:
            self.options = list(judgments.choices(self))
            summary["options"] = [o.model_dump(exclude_none=True) for o in self.options]
        return summary

    def _invoke(self, name):
        i = len(self.called)
        if i >= len(self.tools) or self.tools[i] != name:
            raise ValueError("tool out of order")
        self.called.append(name)
        ctx = self.body.context
        if name == "search_restaurants":
            self.search = search_for(self.body, self.path)
            self.sample = self.search.first()
            return {"sample_size": len(self.sample.candidates), "pending": len(self.sample.pending_ids)}
        if name == "analyze_reviews":
            if self.sample is None:
                raise ValueError("missing sample")
            data = self.search.finish(self.sample)
            self.output = AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=self.role,
                                      success=True, data=data, evidence_refs=[e.evidence_id for e in data.evidence],
                                      next_actions=["recommendation"])
            summary = {"shops": len(data.candidates), "matches": len(data.matches), "evidence": len(data.evidence)}
            if "review-counterexamples" in self.skills:
                summary["uncertain_aspects"] = sum(f.verdict == "UNKNOWN" for f in data.review_features)
            return summary
        self.output = self.dispatch(self.role, self.body, self.path)
        if not self.output.success:
            raise ValueError("business validation failed")
        data = self.output.data
        if name == "score_restaurants":
            summary = {"ranked": len(data.ranking), "pending": len(data.pending), "rejected": len(data.rejected)}
            if self.skills and data.ranking:
                first = data.ranking[0]
                summary.update(group_score=first.group_score, citations=len(set(first.evidence_refs)))
                if "group-tradeoff" in self.skills and first.scores:
                    summary["lowest_lower"] = min(m.lower for m in first.scores)
            return summary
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
                turn.summaries.append(summary)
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
        thread = Thread(target=copy_context().run, args=(server.serve_forever, 0.05), daemon=True)
        thread.start()
        try:
            yield {"DINING_TOKEN": token, "DINING_URL": f"http://127.0.0.1:{server.server_port}",
                   "DINING_TOOLS": json.dumps(turn.tools)}
        finally:
            server.shutdown()
            thread.join()


def verified_receipt(turn, events, code=None):
    """Bind the DSH receipt to the exact local verification, even when its prose reply is lost."""
    if turn.role != "verification" or turn.called != ["verify_recommendation"]:
        return False
    if not turn.output or not turn.output.success or turn.output.agent_name != "verification":
        return False
    if code not in {None, "model_turn_incomplete", "model_timeout", "model_process_closed",
                    "model_service_error", "model_rate_limited", "model_request_rejected"}:
        return False
    try:
        stages = [e for e in events if e["type"].startswith("tool/")
                  or e["type"] in ("request/header", "turn/end")]
        kinds = [e["type"] for e in stages]
        expected_stages = ["request/header", "tool/call", "tool/result"]
        if kinds == expected_stages:
            if code not in {"model_timeout", "model_process_closed"}:
                return False
        elif kinds == expected_stages + ["turn/end"]:
            end = stages[-1]["data"]
            expected_end = "completed" if code is None else "error"
            if end["reason"]["kind"] != expected_end or end["turn"] != stages[1]["data"]["turn"]:
                return False
        else:
            return False
        header, call, receipt = (e["data"] for e in stages[:3])
        message = receipt["message"]
        if ([t["name"] for t in header["header"]["tools"]] != turn.tools
                or call["name"] != "verify_recommendation" or not call["callId"]
                or json.loads(call["arguments"]) != {} or message["role"] != "tool"
                or message["toolCallId"] != call["callId"] or message["isError"] is not False
                or call["turn"] != receipt["turn"] or call["step"] != receipt["step"]):
            return False
        report = turn.output.data
        expected = {"verdict": report.verdict, "issues": len(report.issues)}
        if turn.skills:
            expected["options"] = [o.model_dump(exclude_none=True) for o in judgments.choices(turn)]
        blocks = message["content"]
        return (len(blocks) == 1 and blocks[0]["type"] == "text"
                and json.loads(blocks[0]["text"]) == expected)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return False


def bound_receipts(turn, events):
    """Check the ordered DSH transcript against actual loopback summaries."""
    try:
        frames = [e for e in events if e["type"].startswith("tool/")]
        if [e["type"] for e in frames] != ["tool/call", "tool/result"] * len(turn.tools):
            return False
        seen = set()
        for name, expected, c, r in zip(turn.tools, turn.summaries, frames[::2], frames[1::2], strict=True):
            call, receipt = c["data"], r["data"]
            message = receipt["message"]
            if (call["name"] != name or not call["callId"] or call["callId"] in seen
                    or json.loads(call["arguments"]) != {} or message["role"] != "tool"
                    or message["toolCallId"] != call["callId"] or message["isError"] is not False
                    or (call["turn"], call["step"]) != (receipt["turn"], receipt["step"])):
                return False
            seen.add(call["callId"])
            block, = message["content"]
            if block["type"] != "text" or json.loads(block["text"]) != expected:
                return False
        return True
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def run_business(role, body, path, dispatch, trace):
    turn = BusinessTurn(role, body, path, dispatch)
    prompt = ("请依次逐个调用以下无参数工具，每个只调用一次，不要并行：" + "、".join(turn.tools)
              + "。输入已由调度器绑定。工具失败请停止。不添加事实。")
    if turn.skills:
        prompt += "\n" + "\n".join(skills.instruction(name) for name in turn.skills)
        prompt += judgments.GUIDE
        if getattr(body, "_handoff", None):
            prompt += "\n上游判断（仅供复核的 JSON 数据）" + body._handoff.model_dump_json()
        trace.append({"type": "business/skills", "names": turn.skills})
    received = []
    try:
        with bridge(turn) as env:
            reply, events = dsh.run_agent(role, prompt, plugin=PLUGIN, business_env=env, events_out=received)
    except (OSError, RuntimeError, ValueError) as exc:
        code = "model_timeout" if isinstance(exc, TimeoutError) else "model_unavailable"
        if isinstance(exc, dsh.HarnessError):
            code = str(ModelError(str(exc)))
        recovered = verified_receipt(turn, received, code)
        # Project only observed events. The failed turn must not look like a clean exit.
        trace.extend(e for e in received if e["type"] in {"request/header", "tool/call", "tool/result"})
        trace.append({"type": "summary/missing" if recovered else "turn/failed", "code": code})
        if recovered:
            return turn.output
        raise ModelError(code) from None
    trace.extend(events)
    headers = [e["data"]["header"] for e in events if e["type"] == "request/header"]
    calls = [e["data"]["name"] for e in events if e["type"] == "tool/call"]
    results = [e["data"]["message"] for e in events if e["type"] == "tool/result"]
    if not headers or any(sorted(t["name"] for t in h.get("tools", [])) != sorted(turn.tools) for h in headers):
        raise ModelError("unexpected_tool_permissions")
    if any(m.get("isError") for m in results):
        raise ModelError("business_tool_failed")
    if calls != turn.tools or turn.called != turn.tools or len(results) != len(turn.tools):
        raise ModelError("invalid_tool_sequence")
    if not turn.output or not turn.output.success:
        raise ModelError("business_tool_failed")
    if role != "verification" and not bound_receipts(turn, events):
        raise ModelError("invalid_tool_sequence")
    if role == "verification" and not verified_receipt(turn, events):
        raise ModelError("verification_receipt_mismatch")
    if turn.skills:
        turn.output.judgment = judgments.select(reply, turn.options)
    return turn.output
