"""Two independent edits against a fixed local state. Each paid turn runs at most once."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter_ns

from backend.app.agents.requirement.parser import parse
from backend.app.harness.llm import ModelError
from backend.app.orchestration.usage import record
from backend.app.schemas.api import AgentInput, RunUsage
from experiments.requirement_skills import CTX

INITIAL = "上海三人，小王喜欢火锅，小李喜欢安静，小周花生过敏，总预算301元，均摊。"
EDITS = {
    "exit_split": "小王退出聚餐，其他条件不变。",
    "withdraw_keep": "去掉小王的火锅偏好，小李不吃川菜，其他条件不变。",
}


def evaluate(name, online):
    prior = parse(AgentInput(context=CTX, message=INITIAL)).data
    inputs = AgentInput(context=CTX, message=EDITS[name], request=prior)
    row = dict(case=name, mode="dsh" if online else "local", interruption=None, business_pass=None)
    trace, usage, start = [], RunUsage(), perf_counter_ns()
    try:
        result = parse(inputs, use_model=online, trace=trace)
    except ModelError as error:
        row["interruption"] = str(error)
    else:
        req = result.data
        expected = {m.member_id: m.model_copy(deep=True) for m in prior.members}
        if name == "exit_split":
            del expected["小王"]
        else:
            expected["小王"].preferences.clear()
            expected["小李"].restrictions.append("不吃川菜")
        checks = dict(people=expected == {m.member_id: m for m in req.members},
                      city=req.city == "上海", ready=result.next_actions == ["restaurant"],
                      budget=req.target_avg_cost_cny is None and req.max_avg_cost_cny == (
                          150.5 if name == "exit_split" else 100.33))
        row.update(checks=checks, business_pass=all(checks.values()))
    record(usage, inputs.context, "requirement", row["mode"], trace, start)
    return dict(**row, **usage.model_dump(exclude={"attempts"}))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--allow-paid", action="store_true")
    args = cli.parse_args()
    if args.allow_paid and (os.getenv("ENABLE_DSH") != "1" or os.getenv("HEXI_REQUIREMENT_PROFILE", "skills") != "skills"):
        cli.error("ENABLE_DSH=1 and skills profile required")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as stream:
        for online in ([False, True] if args.allow_paid else [False]):
            for case in EDITS:
                row = evaluate(case, online)
                print(json.dumps(row), file=stream, flush=True)
                if not row["business_pass"]:
                    return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
