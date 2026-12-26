"""Local and opt-in DSH sessions share the same state machine and business results."""
import sqlite3
from uuid import uuid4

from backend.app.agents import recommendation, restaurant, verification
from backend.app.agents.requirement.parser import parse
from backend.app.harness.business import run_business
from backend.app.harness.dsh import TOOLS
from backend.app.harness.llm import ModelError
from backend.app.orchestration.allergy import mark_pending, preference_request
from backend.app.orchestration.criteria import VERSION as SCORING
from backend.app.orchestration.followup import question
from backend.app.orchestration.hybrid import rank
from backend.app.orchestration.sampling import SessionSearch
from backend.app.orchestration.routing import after_tool_failure
from backend.app.schemas.api import AgentInput, AgentOutput, SessionView
from backend.app.schemas.contracts import RunEvent, TaskContext
from backend.app.services.dianping import DB, DianpingSnapshotProvider

SNAPSHOT_ID = "dianping-cn-v1"
OUTPUTS = {"requirement": "request", "restaurant": "insights",
           "recommendation": "recommendation", "verification": "verification"}


def dispatch(role, body, path=DB):
    ctx = body.context
    if role == "requirement":
        return parse(body)
    if role == "restaurant":
        if body.request.required_inputs() or body.request.pending_questions:
            result = restaurant.run(ctx, preference_request(body.request), path=path)
        else:
            meta = ctx.model_dump(exclude={"session_id"})
            try:
                search = SessionSearch(body.request, ctx.snapshot_id, path)
                data = search.finish(search.first())
            except (sqlite3.Error, ValueError, OSError):
                return AgentOutput(**meta, agent_name=role, success=False,
                                   errors=["search_unavailable"], next_actions=["unresolved"])
            return AgentOutput(**meta, agent_name=role, success=True, data=data,
                               evidence_refs=[e.evidence_id for e in data.evidence],
                               next_actions=["recommendation"] if data.candidates else ["unresolved"])
    elif role == "recommendation":
        result = recommendation.run(ctx, preference_request(body.request), body.insights)
        try:
            mark_pending(result, body.request, path, ctx.snapshot_id)
            if result.success:
                rank(body.request, body.insights, result.data, path)
                result.evidence_refs = sorted({ref for bucket in (result.data.ranking, result.data.pending,
                                               result.data.rejected) for d in bucket for ref in d.evidence_refs})
        except (sqlite3.Error, ValueError, OSError):
            return AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=role,
                               success=False, errors=["scoring_snapshot_unavailable"],
                               next_actions=["unresolved"])
    else:
        result = verification.run(ctx, body.request, body.insights, body.recommendation,
                                  provider=DianpingSnapshotProvider(path))
    return AgentOutput(snapshot_id=ctx.snapshot_id, **result.model_dump())


def event(ctx, sender, recipient, trigger, action, status, disposition, result=None):
    return RunEvent(**ctx.model_dump(), event_id=uuid4().hex, seq=1, sender=sender,
                    recipient=recipient, trigger=trigger, action=action, status=status,
                    disposition=disposition, result_ref=OUTPUTS[sender] if result and result.data else None,
                    evidence_refs=result.evidence_refs if result else [])


def trace_events(ctx, role, trace):
    """Keep only event kinds and registered tool names. Never log raw model frames."""
    tool = None
    for item in trace:
        kind = item["type"]
        if kind not in ("request/header", "tool/call", "tool/result", "turn/end"):
            continue
        if kind == "tool/call":
            name = item["data"]["name"]
            tool = name if name in TOOLS[role] else "unexpected_tool"
        failed = kind == "tool/result" and item["data"]["message"].get("isError")
        action = tool if kind.startswith("tool/") and tool else kind
        yield event(ctx, role, "scheduler", "dsh/" + kind, action,
                    "failed" if failed else "completed", "rejected" if failed else "accepted")


def run_session(store, body, previous=None, *, path=DB, max_tasks=20):
    """Reserve a version after parsing. Store task boundaries, never hold a lock during a tool call."""
    if max_tasks < 1:
        raise ValueError("A run needs at least one task")
    run_id = uuid4().hex
    ctx = TaskContext(session_id=previous.session_id if previous else uuid4().hex,
                      request_version=previous.request_version + 1 if previous else 1,
                      run_id=run_id, task_id=f"{run_id}:1", snapshot_id=SNAPSHOT_ID)
    mode = previous.mode if previous else body.mode
    trace = []
    parsed = parse(AgentInput(context=ctx, message=body.message, origin=body.origin,
                              request=previous.request if previous else None), use_model=mode == "dsh", trace=trace)
    role = parsed.next_actions[0]
    waiting = role == "ask_user"
    events = list(trace_events(ctx, "requirement", trace))
    events.append(event(ctx, "requirement", "user" if waiting else role,
                        "user_reply" if previous else "user_request", role, "completed", "accepted", parsed))
    for seq, item in enumerate(events, 1):
        item.seq = seq
    view = SessionView(mode=mode, **ctx.model_dump(exclude={"task_id", "attempt"}),
                       parent_run_id=previous.run_id if previous else None,
                       scoring_config_version=SCORING, request=parsed.data,
                       completed_tasks=[ctx.task_id], status="waiting" if waiting else "running",
                       stop_reason="ask_user" if waiting else None,
                       events=events)
    store.start(view)
    if waiting:
        return view

    count = 1
    attempt = 1
    trigger = "request_ready"
    while view.status == "running":
        if count >= max_tasks:
            view.status, view.stop_reason = "failed", "task_limit"
            store.append(view, event(ctx, "scheduler", "user", trigger, "stop", "task_limit", "rejected"))
            break
        count += 1
        if attempt == 1:
            ctx.task_id = f"{run_id}:{count}"
        ctx.attempt = attempt
        store.append(view, event(ctx, "scheduler", role, trigger, "dispatch", "running", "accepted"))
        try:
            inputs = AgentInput(context=ctx, request=view.request, insights=view.insights,
                                recommendation=view.recommendation)
            if mode == "dsh":
                trace = []
                try:
                    result = run_business(role, inputs, path, dispatch, trace)
                finally:
                    for item in trace_events(ctx, role, trace):
                        store.append(view, item)
            else:
                result = dispatch(role, inputs, path)
            if (result.run_id, result.task_id, result.attempt, result.request_version,
                result.snapshot_id, result.agent_name) != (
                    run_id, ctx.task_id, attempt, view.request_version, view.snapshot_id, role):
                raise ValueError("Mismatched result context")
        except ModelError as exc:
            result = AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=role,
                                 success=False, errors=[str(exc)])
        except (ValueError, ArithmeticError, sqlite3.Error, OSError):
            result = AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=role,
                                 success=False, errors=["invalid_tool_result"])
        if not result.success:
            action = "unresolved" if mode == "dsh" else after_tool_failure(attempt)
            if action != "retry":
                view.status, view.stop_reason = "failed", "tool_failure"
            store.append(view, event(ctx, role, "scheduler", result.errors[0], action, "failed", "rejected"))
            attempt += 1
            trigger = "retry"
            continue

        setattr(view, OUTPUTS[role], result.data)
        view.completed_tasks.append(ctx.task_id)
        # Pending-only and empty samples still need a decision set and an audit.
        if role == "verification":
            action = result.next_actions[0]
            view.stop_reason = action
            view.status = "completed" if action == "complete" else "failed"
            if view.status == "failed":
                view.recommendation = None
            else:
                followup = question(view.request, view.insights, view.recommendation)
                if followup:
                    view.request.pending_questions = [followup]
                    action = view.stop_reason = "ask_user"
                    view.status = "waiting"
        else:
            action = "recommendation" if role == "restaurant" else "verification"
        store.append(view, event(ctx, role, action if action in OUTPUTS else "user",
                                 trigger, action, "completed",
                                 "rejected" if view.status == "failed" else "accepted", result))
        trigger = OUTPUTS[role] + "_ready"
        role, attempt = action, 1
    return view
