"""Opt-in integration check: real DSH sessions with synthetic tool responses."""

import json
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI

from backend.app.harness.dsh import TOOLS, run_agent
from backend.app.orchestration.routing import after_request, after_tool_failure, after_verification
from backend.app.schemas.contracts import Contract, GroupRequest, Role, VerificationReport

HERE = Path(__file__).resolve().parent
SAMPLE = json.loads((HERE.parent / "fixtures/day1.json").read_text(encoding="utf8"))
WAITING = next(case for case in SAMPLE["cases"] if case["id"] == "missing_origin")
EXPECTED_SCORE = next(case for case in SAMPLE["cases"] if case["id"] == "normal")["expected"]["score"]
app = FastAPI()


class Probe(Contract):
    run_id: str
    task_id: str
    fault: bool = False
    request: GroupRequest | None = None
    score: float | None = None


def synthetic_tools(probe: Probe) -> dict:
    # Compare the submitted value to the independent expectation in the fixture.
    outputs = SAMPLE["outputs"]
    ranking = outputs["recommendation"]["ranking"][0]
    if probe.score is None:
        report = {"verdict": "UNKNOWN", "issues": []}
    elif probe.score != EXPECTED_SCORE:
        report = {"verdict": "FAIL", "issues": [{
            "field": "group_score", "business_id": ranking["business_id"],
            "expected": str(EXPECTED_SCORE), "actual": str(probe.score).removesuffix(".0"),
            "evidence_refs": ranking["evidence_refs"],
            "repair_role": "recommendation", "action": "rescore",
        }]}
    else:
        report = outputs["verification"]
    return {
        "search_restaurants": {"ids": ["s80"]},
        "analyze_reviews": {"evidence": ["r2", "r3"]},
        "score_restaurants": {"score": ranking["group_score"]},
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
    from fastapi.testclient import TestClient

    run_id = uuid4().hex
    history = []

    def invoke(role, **kwargs):
        body = {"run_id": run_id, "task_id": str(len(history) + 1), **kwargs}
        response = client.post(f"/api/agents/{role}/runs", json=body)
        response.raise_for_status()
        result = response.json()
        print(json.dumps(result), flush=True)
        if result["calls"] != TOOLS[role] or result["results"] != len(TOOLS[role]):
            raise RuntimeError(f"Unexpected tool calls for {role}")
        if result["failed"] != kwargs.get("fault", False):
            raise RuntimeError(f"Unexpected failure status for {role}")
        history.append(role)
        return result

    with TestClient(app) as client:
        first = invoke("requirement")
        if first["action"] != "ask_user" or history != ["requirement"]:
            raise RuntimeError("Missing origin must pause the run")
        resumed = GroupRequest.model_validate({**WAITING["request"], **WAITING["reply"],
                                               "pending_questions": []})
        invoke(after_request(resumed), request=resumed.model_dump())
        attempt = invoke("recommendation", fault=True)
        if attempt["action"] != "retry":
            raise RuntimeError("Tool failure did not trigger a retry")
        score = invoke("recommendation")["output"]["score"]
        if score != EXPECTED_SCORE:
            raise RuntimeError("Unexpected initial fixture score")
        report = invoke("verification", score=score - 1)
        if report["action"] != "recommendation":
            raise RuntimeError("Wrong repair target")
        repaired = invoke(report["action"])
        final = invoke("verification", score=repaired["output"]["score"])
        if final["action"] != "complete" or history[-2:] != ["recommendation", "verification"]:
            raise RuntimeError("Repair did not pass re-verification")
        print("PASS: DSH roles, tool isolation, HTTP, fault events and external routing")


if __name__ == "__main__":
    main()
