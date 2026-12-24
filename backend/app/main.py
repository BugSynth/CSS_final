"""Demo sessions and persistent offline snapshot runs."""

import os
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.agents.requirement.parser import parse
from backend.app.harness.llm import ModelError
from backend.app.orchestration.synthetic import REQUIRED, CASES, SCORING, SNAPSHOT, run_role
from backend.app.orchestration.local import SNAPSHOT_ID, dispatch, run_session
from backend.app.orchestration.store import SESSION_DB, SessionStore, StaleRun
from backend.app.services.dianping import DB
from backend.app.schemas.api import (
    LocalSession,
    AgentInput, AgentOutput, Conflict, CreateSession, EventPage, Health, SessionView, UserMessage,
)
from backend.app.schemas.contracts import Role, RunEvent, TaskContext

CONFLICT = {409: {"model": Conflict, "description": "会话已更新，请读取最新版本"}}
FIELDS = {"requirement": "request", "restaurant": "insights",
          "recommendation": "recommendation", "verification": "verification"}


def event_for(context: TaskContext, result: AgentOutput, seq: int, trigger: str) -> RunEvent:
    action = result.next_actions[0]
    rejected = result.agent_name == "verification" and action != "complete"
    return RunEvent(**context.model_dump(), event_id=uuid4().hex, seq=seq,
                    sender=result.agent_name, recipient=action if action in FIELDS else "user",
                    trigger=trigger, action=action, status="completed",
                    result_ref=FIELDS[result.agent_name], evidence_refs=result.evidence_refs,
                    disposition="rejected" if rejected else "accepted")


def build_session(message: str, previous: SessionView | None = None) -> SessionView:
    session_id = previous.session_id if previous else uuid4().hex
    version = previous.request_version + 1 if previous else 1
    run_id = uuid4().hex
    events = []
    inputs = {"message": message, "request": previous.request if previous else None}
    trigger = "user_reply" if previous else "user_request"
    for seq, role in enumerate(FIELDS, start=1):
        context = TaskContext(session_id=session_id, run_id=run_id, task_id=f"{run_id}:{seq}",
                              request_version=version, snapshot_id=SNAPSHOT)
        body = AgentInput(context=context, **inputs)
        if role == "verification" and message == "cross_store":
            # Corrupt a private copy only after the recommendation has been built.
            body.insights = body.insights.model_copy(deep=True)
            bad = CASES["cross_store"]["inject"]
            record = next(e for e in body.insights.evidence if e.review_id is not None)
            record.review_id = bad["review_id"]
            trigger = "cross_store"
        result = run_role(role, body)
        inputs[FIELDS[role]] = result.data
        events.append(event_for(context, result, seq, trigger))
        trigger = f"{FIELDS[role]}_ready"
        if result.next_actions == ["ask_user"]:
            break

    action = events[-1].action
    status = {"ask_user": "waiting", "complete": "completed"}.get(action, "failed")
    if status == "failed":
        inputs.pop("recommendation", None)
        events[-2].disposition = "rejected"
    inputs.pop("message")
    return SessionView(**inputs, session_id=session_id, run_id=run_id, request_version=version,
                       parent_run_id=previous.run_id if previous else None, snapshot_id=SNAPSHOT,
                       scoring_config_version=SCORING, status=status, stop_reason=action, events=events,
                       completed_tasks=[e.task_id for e in events if e.disposition == "accepted"],
                       invalidated_tasks=previous.completed_tasks if previous else [])


def create_app(*, session_path=SESSION_DB, snapshot_path=DB) -> FastAPI:
    api = FastAPI(title="多人聚餐联调 API", version="0.5.0",
                  description="Default: in-memory fixtures. mode=local: persistent SQLite snapshot sessions.")
    store = SessionStore(session_path)
    api.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
                       expose_headers=["X-Snapshot-Id"])
    sessions: dict[str, SessionView] = {}
    runs: dict[str, list[RunEvent]] = {}

    @api.middleware("http")
    async def snapshot_header(request, call_next):
        response = await call_next(request)
        response.headers["X-Snapshot-Id"] = getattr(request.state, "snapshot_id", SNAPSHOT)
        return response

    def save(view: SessionView) -> SessionView:
        sessions[view.session_id] = view
        runs[view.run_id] = list(view.events)
        return view

    def lookup(session_id):
        return sessions.get(session_id) or store.current(session_id)

    def current(session_id: str) -> SessionView:
        view = lookup(session_id)
        if not view:
            raise HTTPException(404, "session_not_found")
        return view

    def conflict(view: SessionView) -> JSONResponse:
        error = Conflict(detail="stale_context", request_version=view.request_version, run_id=view.run_id)
        return JSONResponse(status_code=409, content=error.model_dump())

    @api.exception_handler(StaleRun)
    async def stale_run(request: Request, error: StaleRun):
        request.state.snapshot_id = error.current.snapshot_id
        return conflict(error.current)

    async def local_run(body, previous=None):
        try:
            return await run_in_threadpool(run_session, store, body, previous, path=snapshot_path)
        except (ValueError, ArithmeticError):
            raise HTTPException(422, "invalid_local_input") from None

    @api.get("/api/health")
    async def health() -> Health:
        return Health()

    @api.post("/api/sessions", status_code=201)
    async def create_session(body: CreateSession | LocalSession, request: Request) -> SessionView:
        if isinstance(body, LocalSession):
            request.state.snapshot_id = SNAPSHOT_ID
            return await local_run(body)
        return save(build_session(body.message))

    @api.get("/api/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> SessionView:
        view = current(session_id)
        request.state.snapshot_id = view.snapshot_id
        return view

    @api.post("/api/sessions/{session_id}/messages", response_model=SessionView, responses=CONFLICT)
    async def send_message(session_id: str, body: UserMessage, request: Request):
        previous = current(session_id)
        request.state.snapshot_id = previous.snapshot_id
        if body.request_version != previous.request_version:
            return conflict(previous)
        if previous.snapshot_id == SNAPSHOT_ID:
            return await local_run(body, previous)
        if body.origin:
            raise HTTPException(422, "origin_requires_local_session")
        return save(build_session(body.message, previous))

    @api.post("/api/agents/{role}/runs", response_model=AgentOutput, responses=CONFLICT)
    async def single_agent(role: Role, body: AgentInput, request: Request, from_session: bool = False,
                           mode: Literal["fixture", "local", "dsh"] = "fixture"):
        """需求解析使用 mode=local 或 dsh。将上次 data 传到 request 字段可继续追问。"""
        ctx = body.context
        if mode == "dsh" and role != "requirement":
            raise HTTPException(422, "仅 requirement 支持解析模式")
        if body.origin and (mode == "fixture" or role != "requirement"):
            raise HTTPException(422, "提供起点时请选择解析模式")
        if ctx.snapshot_id not in (SNAPSHOT, "dianping-cn-v1"):
            raise HTTPException(422, "unsupported_snapshot")
        request.state.snapshot_id = ctx.snapshot_id
        view = lookup(ctx.session_id)
        stored = store.run(ctx.run_id)
        history = stored.events if stored else runs.get(ctx.run_id, [])
        if stored and (stored.session_id != ctx.session_id or mode == "fixture"):
            raise HTTPException(422, "local_run_context_mismatch")
        if history and history[0].snapshot_id != ctx.snapshot_id:
            raise HTTPException(422, "run_snapshot_mismatch")
        if view:
            if (view.run_id, view.request_version) != (ctx.run_id, ctx.request_version):
                return conflict(view)
        elif history:
            first = history[0]
            if (first.session_id, first.request_version) != (ctx.session_id, ctx.request_version):
                raise HTTPException(422, "run_context_mismatch")

        if from_session:
            if view is None:
                raise HTTPException(404, "session_not_found")
            if role == "requirement" and body.message is None:
                body.message = view.request.original_text
            elif role == "requirement" and mode != "fixture":
                body.request = body.request or view.request
            elif role != "requirement":
                body.request = body.request or view.request
                if role in ("recommendation", "verification"):
                    body.insights = body.insights or view.insights
                if role == "verification":
                    body.recommendation = body.recommendation or view.recommendation

        if mode == "fixture":
            result = run_role(role, body)
        elif role != "requirement":
            if ctx.snapshot_id != SNAPSHOT_ID:
                raise HTTPException(422, "local_snapshot_required")
            missing = [k for k in REQUIRED[role] if getattr(body, k) is None]
            if missing:
                raise HTTPException(422, {"role": role, "missing_fields": missing})
            result = await run_in_threadpool(dispatch, role, body, snapshot_path)
        else:
            if not body.message:
                raise HTTPException(422, {"role": role, "missing_fields": ["message"]})
            if mode == "dsh" and os.getenv("ENABLE_DSH") != "1":
                raise HTTPException(503, "dsh_disabled")
            try:
                if mode == "dsh":
                    result = await run_in_threadpool(parse, body, use_model=True)
                else:
                    result = parse(body)
            except ModelError as exc:
                raise HTTPException(504 if str(exc) == "model_timeout" else 502, str(exc)) from None
            except (ValueError, ArithmeticError):
                raise HTTPException(422, "请检查人数、成员、金额和距离") from None
        # A tool call may have yielded while the user edited the session.
        view = lookup(ctx.session_id)
        if view and (view.run_id, view.request_version) != (ctx.run_id, ctx.request_version):
            return conflict(view)
        history = view.events if view else runs.get(ctx.run_id, [])
        if history and (history[0].session_id, history[0].request_version, history[0].snapshot_id) != (
            ctx.session_id, ctx.request_version, ctx.snapshot_id
        ):
            raise HTTPException(422, "run_context_mismatch")
        event = event_for(ctx, result, len(history) + 1, "single_agent")
        event.result_ref = f"single_agent/{ctx.task_id}/{ctx.attempt}"
        if not result.success:
            event.status, event.disposition = "failed", "rejected"
        if stored:
            store.append(view, event, probe=True)
            return result
        runs[ctx.run_id] = [*history, event]
        # Single-role probes append to the log without overwriting group results.
        if view:
            sessions[ctx.session_id] = view.model_copy(update={"events": runs[ctx.run_id]})
        return result

    @api.get("/api/runs/{run_id}/events")
    async def get_events(run_id: str, request: Request, after_seq: int = Query(default=0, ge=0)) -> EventPage:
        stored = store.run(run_id)
        history = stored.events if stored else runs.get(run_id)
        if not history:
            raise HTTPException(404, "run_not_found")
        request.state.snapshot_id = history[0].snapshot_id
        page = history[after_seq:]
        return EventPage(run_id=run_id, events=page, next_seq=page[-1].seq if page else after_seq)

    return api


app = create_app()
