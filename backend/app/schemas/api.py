"""B-side session and single-role HTTP contracts."""

from typing import Literal

from pydantic import Field, model_validator

from backend.app.schemas.contracts import (
    AgentResult, Judgment, CandidateRestaurant, Contract, GroupRequest, Origin, RecommendationSet, RestaurantInsights, RunEvent,
    Role, SharedState, TaskContext, VerificationReport, validate_events,
)


SyntheticSnapshot = Literal["synthetic-cn-v1"]


class Health(Contract):
    status: Literal["ok"] = "ok"
    snapshot_id: SyntheticSnapshot = "synthetic-cn-v1"


class CreateSession(Contract):
    message: str = Field(min_length=1, examples=["normal", "missing_origin", "cross_store"])
    snapshot_id: SyntheticSnapshot = "synthetic-cn-v1"


Strategy = Literal["dynamic", "fixed"]


class LocalSession(Contract):
    strategy: Strategy = "dynamic"
    mode: Literal["local", "dsh"]
    snapshot_id: Literal["dianping-cn-v1"] = "dianping-cn-v1"
    message: str = Field(min_length=1)
    origin: Origin | None = None


class UserMessage(Contract):
    origin: Origin | None = None
    message: str = Field(min_length=1, examples=["从人民广场出发", "人均改为120元"])
    request_version: int = Field(ge=1)


class Conflict(Contract):
    detail: str
    request_version: int
    run_id: str


class AnalysisReuse(Contract):
    scope: Literal["insights", "resample"]
    source_run_id: str
    retained_task_ids: list[str] = Field(default_factory=list)
    reused_ids: list[str] = Field(default_factory=list)
    analyzed_ids: list[str] = Field(default_factory=list)


class AttemptUsage(Contract):
    skills: list[str] = Field(default_factory=list)
    task_id: str
    attempt: int = Field(ge=1)
    role: Role
    elapsed_ms: int = Field(ge=0)
    model_calls: int | None = Field(ge=0)
    tool_calls: int | None = Field(ge=0)
    input_tokens: int | None = Field(ge=0)
    output_tokens: int | None = Field(ge=0)


class RunUsage(Contract):
    attempts: list[AttemptUsage] = Field(default_factory=list)
    elapsed_ms: int = Field(default=0, ge=0)
    model_calls: int | None = Field(default=0, ge=0)
    tool_calls: int | None = Field(default=0, ge=0)
    input_tokens: int | None = Field(default=0, ge=0)
    output_tokens: int | None = Field(default=0, ge=0)


class SessionView(SharedState):
    usage: RunUsage | None = None
    strategy: Strategy | None = None
    snapshot_revision: str | None = None
    reuse: AnalysisReuse | None = None
    repair_history: list[VerificationReport] = Field(default_factory=list)
    mode: Literal["fixture", "local", "dsh"] = "fixture"
    status: Literal["running", "waiting", "completed", "failed", "cancelled"]
    stop_reason: str | None = None


class AgentInput(Contract):
    context: TaskContext
    origin: Origin | None = Field(default=None, description="仅用于需求解析。由调用方提供已核对的同源起点")
    message: str | None = Field(default=None, min_length=1)
    request: GroupRequest | None = None
    insights: RestaurantInsights | None = None
    recommendation: RecommendationSet | None = None

    @model_validator(mode="after")
    def consistent_snapshot(self):
        if self.insights and self.insights.sampling_manifest.snapshot_id != self.context.snapshot_id:
            raise ValueError("Agent input snapshot mismatch")
        return self


class AgentOutput(AgentResult[GroupRequest | RestaurantInsights | RecommendationSet | VerificationReport]):
    judgment: Judgment | None = None
    snapshot_id: Literal["synthetic-cn-v1", "dianping-cn-v1"] = "synthetic-cn-v1"


class ProbeOutput(AgentOutput):
    """Standalone telemetry is separate from scheduled session usage."""
    usage: AttemptUsage | None = None
    summary_interrupted: bool = False


class EventPage(Contract):
    run_id: str = Field(min_length=1)
    events: list[RunEvent]
    next_seq: int = Field(ge=0)

    @model_validator(mode="after")
    def consistent_page(self):
        validate_events(self.events, self.run_id)
        if self.events and self.next_seq != self.events[-1].seq:
            raise ValueError("Cursor must match the last event sequence")
        return self


class ReviewExcerpt(Contract):
    evidence_id: str
    review_id: int
    time_ms: int | None
    excerpt: str
    cited: bool
    signals: dict[str, Literal["positive", "negative", "mixed", "limited"]] = Field(default_factory=dict)


class DishHighlight(Contract):
    name: str
    count: int = Field(gt=0)
    source: Literal["dishes", "reviews"]


class MapPlace(Contract):
    business_id: str
    name: str
    pending: bool
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    address: str | None = None


class LocationBatch(Contract):
    run_id: str
    snapshot_id: str
    places: list[MapPlace] = Field(max_length=6)


class EvidenceDetail(Contract):
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    address: str | None = None
    dish_highlights: list[DishHighlight] = Field(default_factory=list)
    run_id: str
    snapshot_id: str
    business: CandidateRestaurant
    reviews: list[ReviewExcerpt]
    task_ids: list[str]
