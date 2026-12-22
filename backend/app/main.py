"""Day-two single-process, in-memory API for frontend integration."""

from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.orchestration.synthetic import CASES, SCORING, SNAPSHOT, run_role
from backend.app.schemas.api import (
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


def create_app() -> FastAPI:
    api = FastAPI(title="多人聚餐联调 API", version="0.2.0",
                  description="仅使用 synthetic-cn-v1 样例。单进程内存存储，重启后清空。")
    api.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
                       expose_headers=["X-Snapshot-Id"])
    sessions: dict[str, SessionView] = {}
    runs: dict[str, list[RunEvent]] = {}

    @api.middleware("http")
    async def snapshot_header(request, call_next):
        response = await call_next(request)
        response.headers["X-Snapshot-Id"] = SNAPSHOT
        return response

    def save(view: SessionView) -> SessionView:
        sessions[view.session_id] = view
        runs[view.run_id] = list(view.events)
        return view

    def current(session_id: str) -> SessionView:
        if session_id not in sessions:
            raise HTTPException(404, "session_not_found")
        return sessions[session_id]

    def conflict(view: SessionView) -> JSONResponse:
        error = Conflict(detail="stale_context", request_version=view.request_version, run_id=view.run_id)
        return JSONResponse(status_code=409, content=error.model_dump())

    @api.get("/api/health")
    async def health() -> Health:
        return Health()

    @api.post("/api/sessions", status_code=201)
    async def create_session(body: CreateSession) -> SessionView:
        return save(build_session(body.message))

    @api.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> SessionView:
        return current(session_id)

    # These local read/check/write sections never yield to another request.
    @api.post("/api/sessions/{session_id}/messages", response_model=SessionView, responses=CONFLICT)
    async def send_message(session_id: str, body: UserMessage):
        previous = current(session_id)
        if body.request_version != previous.request_version:
            return conflict(previous)
        return save(build_session(body.message, previous))

    @api.post("/api/agents/{role}/runs", response_model=AgentOutput, responses=CONFLICT)
    async def single_agent(role: Role, body: AgentInput, from_session: bool = False):
        """可用 from_session=true 从当前运行补齐缺少的上游产物，显式输入优先。"""
        ctx = body.context
        view = sessions.get(ctx.session_id)
        history = runs.get(ctx.run_id, [])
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
            elif role != "requirement":
                body.request = body.request or view.request
                if role in ("recommendation", "verification"):
                    body.insights = body.insights or view.insights
                if role == "verification":
                    body.recommendation = body.recommendation or view.recommendation

        result = run_role(role, body)
        event = event_for(ctx, result, len(history) + 1, "single_agent")
        event.result_ref = f"single_agent/{ctx.task_id}/{ctx.attempt}"
        runs[ctx.run_id] = [*history, event]
        # Single-role probes append to the log without overwriting group results.
        if view:
            sessions[ctx.session_id] = view.model_copy(update={"events": runs[ctx.run_id]})
        return result

    @api.get("/api/runs/{run_id}/events")
    async def get_events(run_id: str, after_seq: int = Query(default=0, ge=0)) -> EventPage:
        if run_id not in runs:
            raise HTTPException(404, "run_not_found")
        page = runs[run_id][after_seq:]
        return EventPage(run_id=run_id, events=page, next_seq=page[-1].seq if page else after_seq)

    return api


app = create_app()
