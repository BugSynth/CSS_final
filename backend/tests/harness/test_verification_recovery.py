"""Final verification must survive only the loss of its optional model summary."""
import json
from http.server import ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from backend.app.harness import business, dsh
from backend.app.harness.llm import ModelError
from backend.app.orchestration import local
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.tests.harness.test_dsh import LocalModel
from experiments import day9, runner

TOOL = "verify_recommendation"
PLAN = json.loads(runner.PLAN.read_bytes())
FIXTURES = json.loads(day9.INPUTS.read_bytes())


@pytest.fixture
def bundle(tmp_path):
    path = tmp_path / "snapshot.db"
    runner.snapshot(path, PLAN)
    ctx = TaskContext(session_id="test", run_id="test", task_id="test:8", request_version=1,
                      snapshot_id=PLAN["snapshot_id"])
    return path, AgentInput(context=ctx, **FIXTURES["120"])


class BrokenSummary(LocalModel):
    def do_POST(self):
        if not self.server.requests:
            return super().do_POST()
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.failures += 1
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"type":"error","error":{"type":"invalid_request_error","message":"private diagnostic"}}')


@pytest.mark.skipif(not dsh.CLI.is_file(), reason="DSH runtime required")
def test_real_dsh_rejected_summary_after_successful_verification(bundle, monkeypatch):
    path, body = bundle
    monkeypatch.setattr(dsh, "api_key", lambda: "fixture-local")
    patch = dsh.profile_patch
    trace = []
    with ThreadingHTTPServer(("127.0.0.1", 0), BrokenSummary) as server:
        config = {"baseURL": f"http://127.0.0.1:{server.server_port}", "apiKeyEnv": "DEEPSEEK_API_KEY"}
        monkeypatch.setattr(dsh, "profile_patch", lambda plugin: patch(plugin) + [
            {"id": "llm-deepseek", "config": config}])
        server.requests, server.failures = [], 0
        server.steps = [(TOOL, "")]
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            output = business.run_business("verification", body, path, local.dispatch, trace)
        finally:
            server.shutdown()
    assert server.failures == 1 and output.data.verdict == "PASS"
    projected = list(local.trace_events(body.context, "verification", trace))
    assert projected[-1].trigger == "dsh/summary/missing"
    assert projected[-1].action == "model_request_rejected"
    assert "private diagnostic" not in str(projected)
    assert sum(e.trigger == "dsh/tool/call" for e in projected) == 1


def frames_for(summary):
    return [
        {"type": "request/header", "data": {"header": {"tools": [{"name": TOOL}]}}},
        {"type": "tool/call", "data": {"name": TOOL, "turn": 1, "step": 1, "callId": "a", "arguments": "{}"}},
        {"type": "tool/result", "data": {"turn": 1, "step": 1, "message": {
            "role": "tool", "isError": False, "toolCallId": "a",
            "content": [{"type": "text", "text": json.dumps(summary)}]}}},
    ]


@pytest.mark.parametrize("fault", [
    "early", "missing", "duplicate", "permission", "identity", "step", "payload", "error", "cancel", "schema", "wrong_id_completed",
])
def test_rejects_incomplete_or_invalid_receipts(bundle, monkeypatch, fault):
    path, body = bundle

    def interrupt(role, prompt, *, business_env, events_out, **kwargs):
        if fault == "early":
            raise TimeoutError
        with httpx.Client(trust_env=False) as client:
            response = client.post(business_env["DINING_URL"] + "/" + TOOL,
                                   headers={"Authorization": "Bearer " + business_env["DINING_TOKEN"]})
        response.raise_for_status()
        frames = frames_for(response.json())
        receipt = frames[2]["data"]
        if fault == "missing":
            frames.pop()
        elif fault == "duplicate":
            frames.append(frames[1])
        elif fault == "permission":
            frames[0]["data"]["header"]["tools"].append({"name": "other"})
        elif fault in ("identity", "wrong_id_completed"):
            receipt["message"]["toolCallId"] = "b"
            if fault == "wrong_id_completed":
                frames.append({"type": "turn/end", "data": {"turn": 1, "reason": {"kind": "completed"}}})
                return "ok", frames
        elif fault == "step":
            receipt["step"] = 2
        elif fault == "payload":
            receipt["message"]["content"][0]["text"] = '{"verdict":"FAIL","issues":1}'
        elif fault == "error":
            receipt["message"]["isError"] = True
        elif fault == "cancel":
            frames.append({"type": "turn/end", "data": {"turn": 1, "reason": {"kind": "cancelled"}}})
        events_out.extend(frames)
        if fault == "schema":
            raise dsh.HarnessError("invalid_model_frame")
        raise TimeoutError("private diagnostic")

    monkeypatch.setattr(dsh, "run_agent", interrupt)
    trace = []
    with pytest.raises(ModelError) as error:
        business.run_business("verification", body, path, local.dispatch, trace)
    if fault == "wrong_id_completed":
        assert str(error.value) == "verification_receipt_mismatch"
    else:
        assert trace[-1]["type"] == "turn/failed"
    assert "private diagnostic" not in str(trace)


def test_paired_repair_with_both_summaries_lost(monkeypatch):
    # Only replace the provider. Use the actual loopback bridge and verification code.
    verdicts = []

    def respond(role, prompt, *, business_env=None, events_out=None, **kwargs):
        names = dsh.TOOLS[role]
        frames = [{"type": "request/header", "data": {"header": {"tools": [{"name": n} for n in names]}}},
                  {"type": "assistant/message", "data": {"message": {"id": "msg"},
                   "usage": {"inputTokens": 7, "outputTokens": 4}}}]
        if role == "requirement":
            members = FIXTURES["120"]["request"]["members"]
            return json.dumps({"city": "上海", "members": members}), frames
        with httpx.Client(trust_env=False) as client:
            for tool in names:
                response = client.post(business_env["DINING_URL"] + "/" + tool,
                                       headers={"Authorization": "Bearer " + business_env["DINING_TOKEN"]})
                response.raise_for_status()
                if tool == TOOL:
                    verdicts.append(response.json()["verdict"])
                    events_out.extend(frames_for(response.json()))
                    raise TimeoutError("lost after receipt")
                call, receipt = frames_for(response.json())[1:]
                call["data"].update(name=tool, callId=tool)
                receipt["data"]["message"]["toolCallId"] = tool
                frames.extend([call, receipt])
        return "ok", frames

    monkeypatch.setattr(dsh, "run_agent", respond)
    monkeypatch.setenv("ENABLE_DSH", "1")
    report, costs = runner.replay("dsh", allow_paid=True, cross_store_only=True)
    audit = day9.audit(PLAN, FIXTURES, report, costs)
    assert verdicts == ["FAIL", "PASS", "FAIL", "PASS"]
    assert [r["tasks"] for r in audit["runs"]] == [7, 8]
    for row, cost in zip(report["runs"], costs["runs"], strict=True):
        assert row["passed"] and row["detected"] and row["propagated"] is False
        assert cost["tool_calls"] == 8
        assert cost["model_calls"] is cost["input_tokens"] is cost["output_tokens"] is None
        turn = row["turns"][0]
        assert turn["checks"]["cold_match"] and turn["repairs"] == 1
        warnings = [e for e in turn["events"] if e["trigger"] == "dsh/summary/missing"]
        assert len(warnings) == 2 and all(e["action"] == "model_timeout" for e in warnings)
        turn["events"].remove(warnings[-1])
        assert not day9.check_cost(turn, cost["turns"][0], "dsh", dsh.TOOLS)
