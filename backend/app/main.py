"""Demo sessions and persistent offline snapshot runs."""

import os
import sqlite3
from time import perf_counter_ns
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from backend.app.agents.requirement.parser import parse
from backend.app.harness import dsh
from backend.app.live import (MEDIA_TYPE, change_settings, configured_model, model_worker,
                              run_model_session, settings_generation, stream_session)
from backend.app.harness.business import run_business
from backend.app.harness.llm import ModelError
from backend.app.orchestration.synthetic import REQUIRED, CASES, SCORING, SNAPSHOT, run_role
from backend.app.orchestration.local import SNAPSHOT_ID, dispatch, run_session, trace_events
from backend.app.orchestration.usage import record
from backend.app.orchestration.reuse import snapshot_revision
from backend.app.services.reviews import review_signals
from backend.app.services.locations import coordinates
from backend.app.orchestration.review_dishes import dish_highlights, review_excerpt
from backend.app.orchestration.store import SESSION_DB, SessionStore, StaleRun
from backend.app.services.dianping import DB, DianpingSnapshotProvider
from backend.app.schemas.api import (
    LocalSession, EvidenceDetail, ReviewExcerpt, LocationBatch, MapPlace,
    AgentInput, AgentOutput, ProbeOutput, RunUsage, Conflict, CreateSession, EventPage, Health, SessionView, UserMessage,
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
    api = FastAPI(title="多人聚餐联调 API", version="0.8.0",
                  description="Default: in-memory fixtures. mode=local uses the offline snapshot. mode=dsh requires ENABLE_DSH=1 and calls the model.")
    store = SessionStore(session_path)
    api.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
                       expose_headers=["X-Snapshot-Id"])
    sessions: dict[str, SessionView] = {}
    runs: dict[str, list[RunEvent]] = {}

    @api.middleware("http")
    async def snapshot_header(request, call_next):
        request.state.model_generation = settings_generation()
        response = await call_next(request)
        if request.url.path == "/api/health":
            response.headers["X-Hexi-Model"] = configured_model()
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Snapshot-Id"] = getattr(request.state, "snapshot_id", SNAPSHOT)
        return response

    def save(view: SessionView) -> SessionView:
        sessions[view.session_id] = view
        runs[view.run_id] = list(view.events)
        return view

    async def lookup(session_id):
        return sessions.get(session_id) or await run_in_threadpool(store.current, session_id)

    async def current(session_id: str) -> SessionView:
        view = await lookup(session_id)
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

    def check_mode(mode):
        if mode == "dsh" and os.getenv("ENABLE_DSH") != "1":
            raise HTTPException(503, "dsh_disabled")

    @api.exception_handler(ModelError)
    async def model_error(request: Request, exc: ModelError):
        return JSONResponse(status_code=504 if str(exc) == "model_timeout" else 502,
                            content={"detail": str(exc)})

    async def local_run(body, request, previous=None):
        mode = previous.mode if previous else body.mode
        check_mode(mode)
        if mode == "dsh" and request.headers.get("accept") == MEDIA_TYPE:
            if configured_model() == "off":
                raise HTTPException(503, "dsh_disabled")
            return stream_session(store, body, previous, snapshot_path, request.state.model_generation)
        try:
            if mode == "dsh":
                return await run_in_threadpool(run_model_session, request.state.model_generation,
                                               store, body, previous, snapshot_path)
            return await run_in_threadpool(run_session, store, body, previous, path=snapshot_path)
        except (ValueError, ArithmeticError):
            raise HTTPException(422, "invalid_local_input") from None

    @api.post("/api/settings/deepseek", response_model=dict[str, bool])
    async def configure_deepseek(request: Request):
        """Local desktop only. POST a temporary key, enable local credentials or disable DSH."""
        host = request.headers.get("host", "")
        if (not request.client or request.client.host not in ("127.0.0.1", "::1")
                or request.url.hostname not in ("127.0.0.1", "localhost", "::1")
                or request.headers.get("origin") != "http://" + host
                or request.headers.get("sec-fetch-site") != "same-origin"
                or request.headers.get("x-hexi-settings") != "1"):
            raise HTTPException(403, "local_only")
        action = request.query_params.get("action")
        key = None
        if action == "temporary":
            # Read raw bytes so validation errors cannot return submitted input.
            raw = (await request.body()).strip()
            if not 12 <= len(raw) <= 256 or not all(33 <= b <= 126 for b in raw):
                raise HTTPException(400, "invalid_key")
            key = raw.decode("ascii")
        elif action == "local":
            try:
                dsh.local_key()
            except (RuntimeError, OSError, ValueError):
                raise HTTPException(400, "missing_key") from None
        elif action != "disable":
            raise HTTPException(400, "invalid_action")
        if action != "disable" and (not dsh.CLI.is_file() or not dsh.resolve_node()):
            raise HTTPException(503, "missing_runtime")
        if not change_settings(key, action != "disable"):
            raise HTTPException(409, "model_busy")
        return {"enabled": action != "disable"}

    @api.get("/api/health")
    async def health() -> Health:
        return Health()

    @api.post("/api/sessions", status_code=201)
    async def create_session(body: CreateSession | LocalSession, request: Request) -> SessionView:
        if isinstance(body, LocalSession):
            request.state.snapshot_id = SNAPSHOT_ID
            return await local_run(body, request)
        return save(build_session(body.message))

    @api.get("/api/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> SessionView:
        view = await current(session_id)
        request.state.snapshot_id = view.snapshot_id
        return view

    @api.post("/api/sessions/{session_id}/messages", response_model=SessionView, responses=CONFLICT)
    async def send_message(session_id: str, body: UserMessage, request: Request):
        previous = await current(session_id)
        request.state.snapshot_id = previous.snapshot_id
        if body.request_version != previous.request_version:
            return conflict(previous)
        if previous.snapshot_id == SNAPSHOT_ID:
            return await local_run(body, request, previous)
        if body.origin:
            raise HTTPException(422, "origin_requires_local_session")
        return save(build_session(body.message, previous))

    @api.post("/api/agents/{role}/runs", response_model=ProbeOutput, responses=CONFLICT)
    async def single_agent(role: Role, body: AgentInput, request: Request, from_session: bool = False,
                           mode: Literal["fixture", "local", "dsh"] = "fixture"):
        """四个角色均支持 local 和 dsh。模型模式调用外部服务，需显式启用。"""
        ctx = body.context
        check_mode(mode)
        trace = []
        if body.origin and (mode == "fixture" or role != "requirement"):
            raise HTTPException(422, "提供起点时请选择解析模式")
        if ctx.snapshot_id not in (SNAPSHOT, "dianping-cn-v1"):
            raise HTTPException(422, "unsupported_snapshot")
        request.state.snapshot_id = ctx.snapshot_id
        stored = await run_in_threadpool(store.events, ctx.run_id)
        view = await lookup(ctx.session_id)
        history = stored if stored is not None else runs.get(ctx.run_id, [])
        if stored is not None and (not stored or stored[0].session_id != ctx.session_id or mode == "fixture"):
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
                if body.request is None and view.status == "waiting" and view.verification and view.verification.verdict == "PASS":
                    body.request = view.request.model_copy(update={"pending_questions": []})
                body.request = body.request or view.request
                if role in ("recommendation", "verification"):
                    body.insights = body.insights or view.insights
                if role == "verification":
                    body.recommendation = body.recommendation or view.recommendation

        started = perf_counter_ns()

        def metering():
            usage = RunUsage()
            record(usage, ctx, role, mode, trace, started)
            return usage.attempts[0]

        def interrupted(exc):
            return JSONResponse(status_code=504 if str(exc) == "model_timeout" else 502,
                                content={"detail": str(exc), "usage": metering().model_dump()})

        if mode == "fixture":
            result = run_role(role, body)
        elif role != "requirement":
            if ctx.snapshot_id != SNAPSHOT_ID:
                raise HTTPException(422, "local_snapshot_required")
            missing = [k for k in REQUIRED[role] if getattr(body, k) is None]
            if missing:
                raise HTTPException(422, {"role": role, "missing_fields": missing})
            if mode == "dsh":
                try:
                    result = await run_in_threadpool(model_worker, request.state.model_generation,
                                                     run_business, role, body, snapshot_path, dispatch, trace)
                except ModelError as exc:
                    return interrupted(exc)
            else:
                result = await run_in_threadpool(dispatch, role, body, snapshot_path)
        else:
            if not body.message:
                raise HTTPException(422, {"role": role, "missing_fields": ["message"]})
            try:
                if mode == "dsh":
                    result = await run_in_threadpool(model_worker, request.state.model_generation,
                                                     parse, body, use_model=True, trace=trace, path=snapshot_path)
                else:
                    result = parse(body, path=snapshot_path)
            except ModelError as exc:
                return interrupted(exc)
            except (ValueError, ArithmeticError):
                raise HTTPException(422, "请检查人数、成员、金额和距离") from None
        # Use the validated result directly. Avoid serializing a large graph twice.
        result = ProbeOutput(**dict(result), usage=metering() if mode != "fixture" else None,
                             summary_interrupted=any(e["type"] == "summary/missing" for e in trace))
        # A tool call may have yielded while the user edited the session.
        view = await lookup(ctx.session_id)
        if view and (view.run_id, view.request_version) != (ctx.run_id, ctx.request_version):
            return conflict(view)
        history = view.events if view else runs.get(ctx.run_id, [])
        if history and (history[0].session_id, history[0].request_version, history[0].snapshot_id) != (
            ctx.session_id, ctx.request_version, ctx.snapshot_id
        ):
            raise HTTPException(422, "run_context_mismatch")
        frames = list(trace_events(ctx, role, trace))
        for seq, item in enumerate(frames, len(history) + 1):
            item.seq = seq
        event = event_for(ctx, result, len(history) + len(frames) + 1, "single_agent")
        event.judgment = result.judgment
        event.result_ref = f"single_agent/{ctx.task_id}/{ctx.attempt}"
        if not result.success:
            event.status, event.disposition = "failed", "rejected"
        if stored is not None:
            await run_in_threadpool(store.append_many, view, [*frames, event], probe=True)
            return result
        runs[ctx.run_id] = [*history, *frames, event]
        # Single-role probes append to the log without overwriting group results.
        if view:
            sessions[ctx.session_id] = view.model_copy(update={"events": runs[ctx.run_id]})
        return result

    @api.get("/api/runs/{run_id}/events")
    def get_events(run_id: str, request: Request, after_seq: int = Query(default=0, ge=0)) -> EventPage:
        history = store.events(run_id)
        if history is None:
            history = runs.get(run_id)
        if not history:
            raise HTTPException(404, "run_not_found")
        request.state.snapshot_id = history[0].snapshot_id
        page = history[after_seq:]
        return EventPage(run_id=run_id, events=page, next_seq=page[-1].seq if page else after_seq)

    @api.get("/inspect", include_in_schema=False)
    def inspect_page():
        return FileResponse(Path(__file__).with_name("inspect.html"), media_type="text/html")

    @api.get("/api/runs/{run_id}/locations")
    def locations(run_id: str, request: Request,
                  business_id: list[str] = Query(min_length=1, max_length=6)) -> LocationBatch:
        """按输入顺序只读本轮推荐或待核实门店位置，不加载评论或触发模型。"""
        if len(set(business_id)) != len(business_id) or not all(s.strip() for s in business_id):
            raise HTTPException(422, "invalid_location_selection")
        view = store.evidence(run_id)
        if not view:
            raise HTTPException(404, "verified_run_not_found")
        request.state.snapshot_id = view.snapshot_id
        if not all(k in view.mappable for k in business_id):
            raise HTTPException(404, "not_in_verified_selection")
        places = []
        try:
            with DianpingSnapshotProvider(snapshot_path).reader(view.snapshot_id) as reader:
                for key in business_id:
                    row = reader.get_business(view.snapshot_id, key)
                    shop = view.shops[key]
                    if (not row or row["business_id"] != key or row["name"].strip() != shop.name
                            or row["city"].strip() != shop.city):
                        raise HTTPException(409, "snapshot_changed")
                    point = coordinates(row)
                    if point:
                        places.append(MapPlace(business_id=key, name=shop.name, pending=view.mappable[key],
                                               latitude=point[0], longitude=point[1],
                                               address=(row.get("address") or "").strip() or None))
            if not view.snapshot_revision or snapshot_revision(snapshot_path) != view.snapshot_revision:
                raise HTTPException(409, "snapshot_changed")
        except (ValueError, sqlite3.Error, OSError):
            raise HTTPException(503, "snapshot_unavailable") from None
        return LocationBatch(run_id=run_id, snapshot_id=view.snapshot_id, places=places)

    @api.get("/api/runs/{run_id}/evidence/{business_id}")
    def evidence_detail(run_id: str, business_id: str, request: Request) -> EvidenceDetail:
        """仅允许回查该次核验已通过的样本，摘录不进入模型或事件日志。"""
        view = store.evidence(run_id)
        if not view:
            raise HTTPException(404, "verified_run_not_found")
        request.state.snapshot_id = view.snapshot_id
        shop = view.shops.get(business_id)
        if not shop:
            raise HTTPException(404, "not_in_sample")
        src = DianpingSnapshotProvider(snapshot_path)
        cited = view.cited.get(business_id, ())
        info = view.allergy.get(business_id)
        excerpts, samples = [], []
        try:
            with src.reader(view.snapshot_id) as reader:
                row = reader.get_business(view.snapshot_id, business_id)
                if not row or row["name"].strip() != shop.name:
                    raise HTTPException(409, "snapshot_changed")
                for e in view.reviews.get(business_id, ()):
                    aspects = view.aspects.get((business_id, e.evidence_id))
                    review = reader.get_review(view.snapshot_id, e.review_id)
                    if not review or review["business_id"] != business_id:
                        raise HTTPException(409, "review_owner_mismatch")
                    samples.append((e.review_id, review["content"]))
                    excerpts.append(ReviewExcerpt(evidence_id=e.evidence_id, review_id=e.review_id,
                                  time_ms=review["time_ms"], excerpt=review_excerpt(review["content"], info, e.review_id),
                                  signals=review_signals(review["content"], aspects, direct=view.direct) if aspects else {},
                                  cited=e.evidence_id in cited))
            if not view.snapshot_revision or snapshot_revision(snapshot_path) != view.snapshot_revision:
                raise HTTPException(409, "snapshot_changed")
        except (ValueError, sqlite3.Error, OSError):
            raise HTTPException(503, "snapshot_unavailable") from None
        excerpts.sort(key=lambda item: (not item.cited, item.review_id))
        tasks = list(view.tasks)
        if view.reuse and business_id in view.reuse.reused_ids:
            tasks.extend(view.reuse.retained_task_ids)
        point = coordinates(row)
        return EvidenceDetail(run_id=run_id, snapshot_id=view.snapshot_id, business=shop,
                              latitude=point[0] if point else None, longitude=point[1] if point else None,
                              address=(row.get("address") or "").strip() or None,
                              dish_highlights=dish_highlights(row.get("dishes"), samples),
                              reviews=excerpts, task_ids=tasks)

    return api


app = create_app()
