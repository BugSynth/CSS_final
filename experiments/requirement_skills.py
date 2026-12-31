"""Small fixed requirement-only comparison. Never archive model text or keys."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

from backend.app.agents.requirement.parser import parse
from backend.app.harness import dsh
from backend.app.harness.llm import ModelError
from backend.app.orchestration.usage import record
from backend.app.schemas.api import AgentInput, RunUsage
from backend.app.skills.requirement import PROFILES

CTX = dict(session_id="skills-eval", run_id="skills-1", task_id="req", request_version=2,
           snapshot_id="dianping-cn-v1")
BASE = "上海三人聚餐，小王喜欢火锅，小李喜欢安静，小周花生过敏，人均最多100元。"
CASES = {
    "roster": "小王今天不来了，小林也来，小林喜欢川菜，其他不变。",
    "preference": "小李把安静换成环境好，小王不再喜欢火锅，其他照旧。",
    "clarify": "小李改吃素，预算可以再高一点，其他不变。",
}


def assess(name, result):
    req = result.data
    people = {m.member_id: m for m in req.members}
    checks = {
        "city": req.city == "上海",
        "budget": req.max_avg_cost_cny == 100 and req.target_avg_cost_cny is None,
        "allergy": "小周" in people and people["小周"].restrictions == ["花生过敏"],
        "names": set(people) == {"小李", "小周", "小林" if name == "roster" else "小王"},
    }
    if name == "clarify":
        questions = "".join(req.pending_questions)
        checks.update(budget_question=any(word in questions for word in ("预算", "上限", "多少钱", "金额")),
                      diet_question=any(word in questions for word in ("素", "蛋", "奶")),
                      ask=result.next_actions == ["ask_user"])
    else:
        checks["ready"] = result.next_actions == ["restaurant"]
    expected = {"roster": {"小林": {"川菜": 1}, "小李": {"安静": 1}},
                "preference": {"小李": {"环境好": 1}, "小王": {}},
                "clarify": {"小王": {"火锅": 1}, "小李": {"安静": 1}}}
    checks["preferences"] = all(k in people and people[k].preferences == prefs
                                for k, prefs in expected[name].items())
    return checks


def run(online=False, *, clarification_only=False):
    prior = parse(AgentInput(context=CTX, message=BASE)).data
    assert len(prior.members) == 3 and prior.members[2].restrictions == ["花生过敏"]
    count = 0
    for name, text in CASES.items():
        if clarification_only and name != "clarify":
            continue
        for profile in (("local", *PROFILES) if online else ("local",)):
            model = profile != "local"
            if model and count >= 9:
                return
            inputs = AgentInput(context=CTX, message=text, request=prior.model_copy(deep=True))
            usage, trace, start = RunUsage(), [], perf_counter_ns()
            row = dict(case=name, profile=profile)
            try:
                with patch.dict(os.environ, {"HEXI_REQUIREMENT_PROFILE": profile}):
                    result = parse(inputs, use_model=model, trace=trace)
                checks = assess(name, result)
                row.update(passed=all(checks.values()), checks=checks)
            except ModelError as exc:
                row.update(passed=False, error=str(exc))
            record(usage, inputs.context, "requirement", "dsh" if model else "local", trace, start)
            row.update(usage.model_dump(exclude={"attempts"}))
            yield row
            if model:
                count += usage.model_calls or 1
                if row.get("error") in {"model_request_rejected", "model_rate_limited", "model_unavailable"}:
                    return


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--allow-paid", action="store_true")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--clarify-2400", action="store_true")
    args = cli.parse_args()
    if args.allow_paid and os.getenv("ENABLE_DSH") != "1":
        cli.error("Paid comparison requires ENABLE_DSH=1")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("x", encoding="utf8") as output:
        if args.clarify_2400:
            dsh.MODEL_SETTINGS["maxTokens"] = 2400
        for row in run(args.allow_paid, clarification_only=args.clarify_2400):
            print(json.dumps(row), file=output, flush=True)
            print(row["case"], row["profile"], row.get("error", row["passed"]), flush=True)
