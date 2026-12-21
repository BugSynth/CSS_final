"""B-side session and single-role HTTP contracts."""

from typing import Literal

from pydantic import Field, model_validator

from backend.app.schemas.contracts import (
    Contract, GroupRequest, RecommendationSet, RestaurantInsights, RunEvent,
    SharedState, TaskContext, validate_events,
)


class CreateSession(Contract):
    message: str = Field(min_length=1)
    snapshot_id: str = Field(default="dianping-cn-v1", min_length=1)


class UserMessage(Contract):
    message: str = Field(min_length=1)
    request_version: int = Field(ge=1)


class SessionView(SharedState):
    status: Literal["running", "waiting", "completed", "failed", "cancelled"]
    stop_reason: str | None = None


class AgentInput(Contract):
    context: TaskContext
    message: str | None = None
    request: GroupRequest | None = None
    insights: RestaurantInsights | None = None
    recommendation: RecommendationSet | None = None

    @model_validator(mode="after")
    def consistent_snapshot(self):
        if self.insights and self.insights.sampling_manifest.snapshot_id != self.context.snapshot_id:
            raise ValueError("Agent input snapshot mismatch")
        return self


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
