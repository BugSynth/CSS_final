"""Offline group run and read-only standalone dispatch. No model or network required."""
import sqlite3
from uuid import uuid4

from backend.app.agents import recommendation, restaurant, verification
from backend.app.agents.requirement.parser import parse
from backend.app.orchestration.allergy import mark_pending, preference_request
from backend.app.orchestration.routing import after_tool_failure
from backend.app.schemas.api import AgentInput, AgentOutput, SessionView
from backend.app.schemas.contracts import RunEvent, TaskContext
from backend.app.services.dianping import DB, DianpingSnapshotProvider

SNAPSHOT_ID = "dianping-cn-v1"
SCORING = "equal-mean-min-v1"
OUTPUTS = {"requirement": "request", "restaurant": "insights",
           "recommendation": "recommendation", "verification": "verification"}


def dispatch(role, body, path=DB):
    ctx = body.context
    if role == "requirement":
        return parse(body)
    if role == "restaurant":
        result = restaurant.run(ctx, preference_request(body.request), path=path)
    elif role == "recommendation":
        result = recommendation.run(ctx, preference_request(body.request), body.insights)
        try:
            mark_pending(result, body.request, path, ctx.snapshot_id)
        except (sqlite3.Error, ValueError, OSError):
            return AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=role,
                               success=False, errors=["allergy_snapshot_unavailable"],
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


def run_session(store, body, previous=None, *, path=DB, max_tasks=20):
    """Reserve a version after parsing. Store task boundaries, never hold a lock during a tool call."""
    if max_tasks < 1:
        raise ValueError("A run needs at least one task")
    run_id = uuid4().hex
    ctx = TaskContext(session_id=previous.session_id if previous else uuid4().hex,
                      request_version=previous.request_version + 1 if previous else 1,
                      run_id=run_id, task_id=f"{run_id}:1", snapshot_id=SNAPSHOT_ID)
    parsed = parse(AgentInput(context=ctx, message=body.message, origin=body.origin,
                              request=previous.request if previous else None))
    role = parsed.next_actions[0]
    waiting = role == "ask_user"
    view = SessionView(**ctx.model_dump(exclude={"task_id", "attempt"}),
                       parent_run_id=previous.run_id if previous else None,
                       scoring_config_version=SCORING, request=parsed.data,
                       completed_tasks=[ctx.task_id], status="waiting" if waiting else "running",
                       stop_reason="ask_user" if waiting else None,
                       events=[event(ctx, "requirement", "user" if waiting else role,
                                     "user_reply" if previous else "user_request", role,
                                     "completed", "accepted", parsed)])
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
            result = dispatch(role, AgentInput(context=ctx, request=view.request, insights=view.insights,
                                               recommendation=view.recommendation), path)
            if (result.run_id, result.task_id, result.attempt, result.request_version,
                result.snapshot_id, result.agent_name) != (
                    run_id, ctx.task_id, attempt, view.request_version, view.snapshot_id, role):
                raise ValueError("Mismatched result context")
        except (ValueError, ArithmeticError, sqlite3.Error, OSError):
            result = AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=role,
                                 success=False, errors=["invalid_tool_result"])
        if not result.success:
            action = after_tool_failure(attempt)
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
            action = "recommendation" if role == "restaurant" else "verification"
        store.append(view, event(ctx, role, action if action in OUTPUTS else "user",
                                 trigger, action, "completed",
                                 "rejected" if view.status == "failed" else "accepted", result))
        trigger = OUTPUTS[role] + "_ready"
        role, attempt = action, 1
    return view
