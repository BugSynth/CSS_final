"""Local and opt-in DSH sessions share the same state machine and business results."""
import sqlite3
from time import perf_counter_ns
from uuid import uuid4

from backend.app.agents import recommendation, restaurant, verification
from backend.app.agents.requirement.parser import parse
from backend.app.harness.business import run_business
from backend.app.harness.dsh import TOOLS
from backend.app.harness.llm import ModelError
from backend.app.orchestration.allergy import mark_pending, preference_request
from backend.app.orchestration.criteria import VERSION as SCORING, scoring_version
from backend.app.orchestration.followup import question
from backend.app.orchestration.hybrid import rank
from backend.app.orchestration.reuse import ShopCache, plan_reuse, snapshot_revision
from backend.app.orchestration.sampling import ScheduledInput, SessionSearch, search_for
from backend.app.orchestration.routing import after_tool_failure, after_verification
from backend.app.orchestration.usage import record
from backend.app.orchestration.progress import emit, finish_step
from backend.app.schemas.api import AgentInput, AgentOutput, RunUsage, SessionView
from backend.app.schemas.contracts import RunEvent, TaskContext
from backend.app.services.dianping import DB, DianpingSnapshotProvider

SNAPSHOT_ID = "dianping-cn-v1"
OUTPUTS = {"requirement": "request", "restaurant": "insights",
           "recommendation": "recommendation", "verification": "verification"}


def dispatch(role, body, path=DB):
    ctx = body.context
    if role == "requirement":
        return parse(body, path=path)
    if role == "restaurant":
        if body.request.required_inputs() or body.request.pending_questions:
            result = restaurant.run(ctx, preference_request(body.request), path=path)
        else:
            meta = ctx.model_dump(exclude={"session_id"})
            try:
                search = search_for(body, path)
                data = search.finish(search.first())
            except (sqlite3.Error, ValueError, OSError) as exc:
                # Distinguish an unreadable file from an empty search without exposing its path.
                code = getattr(exc, "sqlite_errorcode", 0)
                failure = "snapshot_unreadable" if code & 255 == sqlite3.SQLITE_CANTOPEN else "search_unavailable"
                return AgentOutput(**meta, agent_name=role, success=False,
                                   errors=[failure], next_actions=["unresolved"])
            return AgentOutput(**meta, agent_name=role, success=True, data=data,
                               evidence_refs=[e.evidence_id for e in data.evidence],
                               next_actions=["recommendation"] if data.candidates or data.filtered else ["unresolved"])
    elif role == "recommendation":
        # Hybrid price belongs only to the secondary score.
        primary = preference_request(body.request).model_copy(update={"target_avg_cost_cny": None})
        result = recommendation.run(ctx, primary, body.insights)
        try:
            mark_pending(result, body.request, path, ctx.snapshot_id, body.insights)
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
        if kind in ("summary/missing", "turn/failed"):
            code = str(ModelError(item.get("code", "model_unavailable")))
            yield event(ctx, role, "scheduler", "dsh/" + kind, code, "failed", "rejected")
            continue
        if kind not in ("request/header", "tool/call", "tool/result", "turn/end"):
            continue
        if kind == "tool/call":
            name = item["data"]["name"]
            tool = name if name in TOOLS[role] else "unexpected_tool"
        failed = kind == "tool/result" and item["data"]["message"].get("isError")
        action = tool if kind.startswith("tool/") and tool else kind
        yield event(ctx, role, "scheduler", "dsh/" + kind, action,
                    "failed" if failed else "completed", "rejected" if failed else "accepted")


def _failure(ctx, role, message):
    return AgentOutput(**ctx.model_dump(exclude={"session_id"}), agent_name=role,
                       success=False, errors=[message])


def _execute(store, view, ctx, role, inputs, path):
    trace = []
    start_ns = perf_counter_ns()
    try:
        if role == "requirement":
            result = parse(inputs, use_model=view.mode == "dsh", trace=trace, path=path)
        elif view.mode == "dsh":
            result = run_business(role, inputs, path, dispatch, trace)
        else:
            result = dispatch(role, inputs, path)
        if (result.run_id, result.task_id, result.attempt, result.request_version,
            result.snapshot_id, result.agent_name) != (
                ctx.run_id, ctx.task_id, ctx.attempt, ctx.request_version, ctx.snapshot_id, role):
            raise ValueError("Mismatched result context")
        return result
    except ModelError as exc:
        return _failure(ctx, role, str(exc))
    except (ValueError, ArithmeticError, sqlite3.Error, OSError):
        return _failure(ctx, role, "invalid_tool_result")
    finally:
        record(view.usage, ctx, role, view.mode, trace, start_ns)
        store.append_many(view, trace_events(ctx, role, trace))


def _invalidate(view, roles):
    for e in view.events:
        if (e.sender in roles and e.result_ref == OUTPUTS[e.sender]
                and e.task_id not in view.invalidated_tasks):
            view.invalidated_tasks.append(e.task_id)
    if "restaurant" in roles and view.reuse:
        view.invalidated_tasks.extend(view.reuse.retained_task_ids)
        view.reuse = None


def _repair(view, report, attempted, judgment=None):
    """Withdraw a failed draft. Fixed scheduling restarts the cycle on the same version."""
    target = after_verification(report)
    if (judgment and judgment.action == "challenge" and judgment.repair_role in ("restaurant", "recommendation")
            and any(i.repair_role == judgment.repair_role and i.business_id == judgment.business_id
                    for i in report.issues)):
        target = judgment.repair_role
    view.repair_history.append(report)
    view.recommendation = None
    cache = None
    if target not in ("restaurant", "recommendation"):
        target = "unresolved"
    if target == "restaurant" or view.strategy == "fixed":
        bad = {issue.business_id for issue in report.issues if issue.repair_role == "restaurant"}
        if None not in bad and view.insights and target != "unresolved":
            cache = ShopCache(view.insights, exclude=bad, unchanged=target == "recommendation")
        _invalidate(view, ("restaurant", "recommendation"))
        view.insights = None
    else:
        _invalidate(view, ("recommendation",))
    if target == "unresolved" or target in attempted:
        view.status = "failed"
        view.stop_reason = "unresolved" if target == "unresolved" else "repair_limit"
        return view.stop_reason, None
    attempted.add(target)
    return ("requirement" if view.strategy == "fixed" else target), cache


def run_session(store, body, previous=None, *, path=DB, max_tasks=20, snapshot_id=SNAPSHOT_ID,
                before_first_verification=None):
    """All roles, including retries and fixed-cycle re-entry, share one task budget."""
    if max_tasks < 1:
        raise ValueError("A run needs at least one task")
    run_id = uuid4().hex
    ctx = TaskContext(session_id=previous.session_id if previous else uuid4().hex,
                      request_version=previous.request_version + 1 if previous else 1,
                      run_id=run_id, task_id=f"{run_id}:1", snapshot_id=previous.snapshot_id if previous else snapshot_id)
    mode = previous.mode if previous else body.mode
    strategy = (previous.strategy or "dynamic") if previous else body.strategy
    trace = []

    def requirement_input():
        return AgentInput(context=ctx, message=body.message, origin=body.origin,
                          request=previous.request if previous else None)

    emit("start", role="requirement", trigger="user_reply" if previous else "user_request")
    usage = RunUsage()
    start_ns = perf_counter_ns()
    try:
        parsed = parse(requirement_input(), use_model=mode == "dsh", trace=trace, path=path)
    except ModelError as exc:
        # Preserve the existing HTTP error contract while accounting for failed first turns.
        exc.usage = usage
        raise
    finally:
        record(usage, ctx, "requirement", mode, trace, start_ns)
    role = parsed.next_actions[0]
    waiting = role == "ask_user"
    view = SessionView(mode=mode, strategy=strategy, usage=usage, snapshot_revision=snapshot_revision(path),
                       **ctx.model_dump(exclude={"task_id", "attempt"}),
                       parent_run_id=previous.run_id if previous else None,
                       scoring_config_version=scoring_version(), request=parsed.data,
                       completed_tasks=[ctx.task_id], status="waiting" if waiting else "running",
                       stop_reason="ask_user" if waiting else None)
    cache = None
    if not waiting:
        view.reuse = plan_reuse(previous, view)
        if view.reuse and view.reuse.scope == "insights":
            view.insights = previous.insights.model_copy(deep=True)
            role = "recommendation"
        elif view.reuse:
            cache = ShopCache(previous.insights, unchanged=(
                previous.request.max_avg_cost_cny == view.request.max_avg_cost_cny))

    events = list(trace_events(ctx, "requirement", trace))
    events.append(event(ctx, "requirement", "user" if waiting else role,
                        "user_reply" if previous else "user_request", role, "completed", "accepted", parsed))
    if view.reuse:
        entry = event(ctx, "scheduler", role, "prior_verified", "reuse_" + view.reuse.scope,
                      "completed", "accepted")
        entry.result_ref = "reuse"
        events.append(entry)
    for seq, item in enumerate(events, 1):
        item.seq = seq
    view.events = events
    store.start(view)
    finish_step(view, events[-2] if view.reuse else events[-1])
    # Only the verifier sees the candidate draft. Readers see the last committed state.
    draft = None
    count, attempt = 1, 1
    trigger = "insights_reused" if view.insights else "request_ready"
    attempted = set()
    expansion = handoff = None
    while view.status == "running":
        if count >= max_tasks:
            view.status, view.stop_reason = "failed", "task_limit"
            view.recommendation = None
            store.append(view, event(ctx, "scheduler", "user", trigger, "stop", "task_limit", "rejected"))
            break
        count += 1
        if attempt == 1:
            ctx.task_id = f"{run_id}:{count}"
        ctx.attempt = attempt
        store.append(view, event(ctx, "scheduler", role, trigger, "dispatch", "running", "accepted"))
        emit("start", role=role, trigger=trigger)
        inputs = (requirement_input() if role == "requirement" else ScheduledInput(
            context=ctx, request=view.request, insights=view.insights, recommendation=draft))
        if role != "requirement":
            inputs._handoff = handoff
        if role == "restaurant":
            inputs._search = SessionSearch(view.request, ctx.snapshot_id, path, cache=cache)
            inputs._search.expand_shop = expansion
        if role == "verification" and before_first_verification is not None:
            # The experiment runner alone supplies a callback. Never mutate the stored draft.
            inputs = inputs.model_copy(deep=True)
            before_first_verification(inputs)
            before_first_verification = None
        result = _execute(store, view, ctx, role, inputs, path)
        if not result.success:
            action = "unresolved" if mode == "dsh" else after_tool_failure(attempt)
            if action != "retry":
                view.status, view.stop_reason = "failed", "tool_failure"
                view.recommendation = None
            store.append(view, event(ctx, role, "scheduler", result.errors[0], action, "failed", "rejected"))
            attempt += 1
            trigger = "retry"
            continue

        if role == "requirement" and result.data != view.request:
            view.status, view.stop_reason = "failed", "requirement_drift"
            store.append(view, event(ctx, role, "user", trigger, "stop", "failed", "rejected"))
            break
        if role == "verification" and (
                not view.snapshot_revision or view.snapshot_revision != snapshot_revision(path)):
            view.status, view.stop_reason = "failed", "snapshot_changed"
            view.verification = None
            _invalidate(view, ("restaurant", "recommendation"))
            view.insights = None
            store.append(view, event(ctx, role, "user", "snapshot_changed", "stop", "failed", "rejected"))
            break
        if role == "recommendation":
            draft = result.data
        else:
            setattr(view, OUTPUTS[role], result.data)
        view.completed_tasks.append(ctx.task_id)
        rejected = False
        judgment = result.judgment
        if role != "requirement":
            handoff = judgment if judgment and judgment.action != "invalid" else None
        if role == "verification":
            if result.data.verdict != "PASS":
                draft = None
                rejected = True
                action, cache = _repair(view, result.data, attempted, judgment)
            else:
                view.recommendation = draft
                followup = question(view.request, view.insights, view.recommendation)
                if followup:
                    view.request.pending_questions = [followup]
                view.status = "waiting" if followup else "completed"
                action = view.stop_reason = "ask_user" if followup else "complete"
        elif role == "restaurant":
            search = inputs._search
            if view.reuse:
                view.reuse.reused_ids = sorted(search.reused - search.analyzed)
                view.reuse.analyzed_ids = sorted(search.analyzed)
            cache = None
            action = "recommendation"
            if judgment and judgment.action == "expand" and not expansion:
                expansion = judgment.business_id
                cache = ShopCache(view.insights, exclude={expansion})
                action = "restaurant" if strategy == "dynamic" else "requirement"
                view.invalidated_tasks.append(ctx.task_id)
                view.insights = None
        else:
            action = "restaurant" if role == "requirement" else "verification"
        entry = event(ctx, role, action if action in OUTPUTS else "user", trigger, action, "completed",
                      "rejected" if rejected else "accepted", result)
        entry.judgment = judgment
        if rejected:
            entry.result_ref = f"repair_history/{len(view.repair_history)-1}"
        store.append(view, entry)
        finish_step(view, entry)
        trigger = "verification_failed" if rejected else OUTPUTS[role] + "_ready"
        if role == "restaurant" and action != "recommendation":
            trigger = "evidence_gap"
        role, attempt = action, 1
    return view
