"""Measure scheduled role attempts. Never persist prompts, response text or raw DSH frames."""
from time import perf_counter_ns

from backend.app.schemas.api import AttemptUsage, RunUsage


def _total(items, key):
    values = [x.get(key) for x in items]
    if not values or any(type(n) is not int or n < 0 for n in values):
        return None
    return sum(values)


def record(usage: RunUsage, ctx, role, mode, trace, start_ns):
    duration = (perf_counter_ns() - start_ns) // 1_000_000
    calls = tool_calls = inputs = outputs = 0
    if mode == "dsh":
        # A single request/header can precede several model steps. Message IDs
        # identify responses within this attempt. Never sum streaming deltas.
        responses = {}
        if not any(frame.get("type") not in ("requirement/skills", "business/skills") for frame in trace):
            tool_calls = None
        for i, frame in enumerate(trace):
            if frame.get("type") == "tool/call":
                tool_calls += 1
            if frame.get("type") == "assistant/message":
                data = frame.get("data")
                if not isinstance(data, dict):
                    data = {}
                message = data.get("message")
                ident = message.get("id") if isinstance(message, dict) else None
                key = ("id", ident) if isinstance(ident, (str, int)) and ident != "" else ("frame", i)
                stats = data.get("usage")
                if isinstance(stats, dict):
                    responses.setdefault(key, {}).update(stats)
                else:
                    responses.setdefault(key, {})
        incomplete = {e["type"] for e in trace if e.get("type") in ("summary/missing", "turn/failed")}
        if incomplete:
            # The failed provider request can have unreported usage. Only a confirmed
            # verification receipt establishes the complete tool count.
            calls = inputs = outputs = None
            if "turn/failed" in incomplete:
                tool_calls = None
        else:
            calls = len(responses) or None
            inputs = _total(responses.values(), "inputTokens")
            outputs = _total(responses.values(), "outputTokens")
    row = AttemptUsage(task_id=ctx.task_id, attempt=ctx.attempt, role=role, elapsed_ms=duration,
                       model_calls=calls, tool_calls=tool_calls, input_tokens=inputs, output_tokens=outputs)
    if role == "requirement" and mode == "dsh" and trace and trace[0].get("type") == "requirement/skills":
        from backend.app.skills.requirement import NAMES
        row.skills = [name for name in trace[0]["names"] if name in NAMES]
    if role != "requirement" and mode == "dsh" and trace and trace[0].get("type") == "business/skills":
        from backend.app.skills.business import DIET, ROUTES
        row.skills = [name for name in trace[0]["names"] if name in (*ROUTES[role], DIET)]
    usage.attempts.append(row)
    usage.elapsed_ms += duration
    for field in ("model_calls", "tool_calls", "input_tokens", "output_tokens"):
        prior, value = getattr(usage, field), getattr(row, field)
        setattr(usage, field, None if prior is None or value is None else prior + value)
