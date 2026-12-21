"""Opt-in integration check: real DSH sessions with synthetic tool responses."""

import json
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.harness.dsh import TOOLS, run_agent
from backend.app.orchestration.routing import after_request, after_tool_failure, after_verification
from backend.app.schemas.contracts import Contract, GroupRequest, Role, VerificationReport

HERE = Path(__file__).resolve().parent
SAMPLE = json.loads((HERE.parent / "fixtures/day1.json").read_text(encoding="utf8"))
WAITING = next(case for case in SAMPLE["cases"] if case["id"] == "missing_origin")
app = FastAPI()


class Probe(Contract):
    run_id: str
    task_id: str
    fault: bool = False
    request: GroupRequest | None = None
    score: float | None = None


def synthetic_tools(probe: Probe) -> dict:
    # No production data or scoring logic. Inject a known discrepancy for routing.
    outputs = SAMPLE["outputs"]
    report = outputs["verification"]
    if probe.score == 99:
        report = {"verdict": "FAIL", "issues": [{
            "field": "group_score", "business_id": "s80", "expected": "100",
            "actual": "99", "evidence_refs": ["price", "cuisine", "r2", "r3"],
            "repair_role": "recommendation", "action": "rescore",
        }]}
    return {
        "search_restaurants": {"ids": ["s80"]},
        "analyze_reviews": {"evidence": ["r2", "r3"]},
        "score_restaurants": {"score": outputs["recommendation"]["ranking"][0]["group_score"]},
        "verify_recommendation": report,
    }


@app.post("/api/agents/{role}/runs")
def probe(role: Role, probe: Probe):
    tools = TOOLS[role]
    instruction = "按顺序各调用一次 " + "、".join(tools) if tools else "无需工具"
    prompt = (
        f"合成联调，角色代号 {role}。{WAITING['request']['original_text']}{instruction}。"
        "出现工具错误立即停止调用。最后仅输出 JSON 对象，字段 role 为角色代号，"
        "status 为 ok 或 error，禁止 Markdown。"
    )
    if role == "requirement":
        prompt += "另外输出 missing_fields 数组，缺出发点时只填 origin。"
    if probe.request and probe.request.origin:
        prompt += "出发点已补充，沿用合成位置。"
    fixtures = synthetic_tools(probe)
    text, events = run_agent(
        role, prompt, plugin=HERE / "fixture-tools.mjs",
        tool_outputs={tool: fixtures[tool] for tool in tools},
        fault="score_restaurants" if probe.fault else "",
    )
    headers = [e["data"]["header"] for e in events if e["type"] == "request/header"]
    if not headers:
        raise ValueError("No model request recorded")
    for header in headers:
        if sorted(t["name"] for t in header.get("tools", [])) != sorted(tools):
            raise ValueError("Unexpected model tool permissions")
    calls = [e["data"]["name"] for e in events if e["type"] == "tool/call"]
    results = [e["data"]["message"] for e in events if e["type"] == "tool/result"]
    failed = any(item["isError"] for item in results)
    final = json.loads(text.strip().removeprefix("```json").removesuffix("```").strip())
    if final["role"] != role or final["status"] != ("error" if failed else "ok"):
        raise ValueError("Invalid role output")
    action = "accepted"
    output = None
    if failed:
        action = after_tool_failure(1)
    elif role == "requirement":
        request = GroupRequest.model_validate(WAITING["request"])
        if final["missing_fields"] != request.required_inputs():
            raise ValueError("Incorrect missing fields")
        action = after_request(request)
    elif results:
        output = json.loads(results[-1]["content"][0]["text"])
        if role == "verification":
            action = after_verification(VerificationReport.model_validate(output))
    return {
        "run_id": probe.run_id, "task_id": probe.task_id, "role": role,
        "visible": [tool["name"] for tool in headers[0].get("tools", [])],
        "calls": calls, "results": len(results), "failed": failed,
        "action": action, "output": output,
    }


def main():
    run_id = uuid4().hex
    history = []

    def invoke(role, **kwargs):
        body = {"run_id": run_id, "task_id": str(len(history) + 1), **kwargs}
        response = client.post(f"/api/agents/{role}/runs", json=body)
        response.raise_for_status()
        result = response.json()
        print(json.dumps(result), flush=True)
        assert result["calls"] == TOOLS[role] and result["results"] == len(TOOLS[role])
        assert result["failed"] == kwargs.get("fault", False)
        history.append(role)
        return result

    with TestClient(app) as client:
        first = invoke("requirement")
        assert first["action"] == "ask_user" and history == ["requirement"]
        resumed = GroupRequest.model_validate({**WAITING["request"], **WAITING["reply"],
                                               "pending_questions": []})
        invoke(after_request(resumed), request=resumed.model_dump())
        attempt = invoke("recommendation", fault=True)
        assert attempt["action"] == "retry"
        score = invoke("recommendation")["output"]["score"]
        assert score == 100
        report = invoke("verification", score=score - 1)
        assert report["action"] == "recommendation"
        repaired = invoke(report["action"])
        assert invoke("verification", score=repaired["output"]["score"])["action"] == "complete"
        assert history[-2:] == ["recommendation", "verification"]
        print("PASS: DSH roles, tool isolation, HTTP, fault events and external routing")


if __name__ == "__main__":
    main()
