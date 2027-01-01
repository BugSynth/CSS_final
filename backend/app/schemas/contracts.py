"""Version 1 of the shared contracts for the four restaurant agents."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator


Role = Literal["requirement", "restaurant", "recommendation", "verification"]
Verdict = Literal["PASS", "FAIL", "UNKNOWN"]
City = Literal["北京", "上海", "成都"]
T = TypeVar("T")


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Member(Contract):
    member_id: str = Field(min_length=1)
    preferences: dict[str, float] = Field(default_factory=dict)
    dislikes: list[str] = Field(default_factory=list, description="尽量避开的软偏好，不作为忌口过滤")
    restrictions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_weights(self):
        if any(self.preferences.get(p) for p in self.dislikes):
            raise ValueError("Contradictory preferences for one member")
        if self.preferences and (min(self.preferences.values()) < 0 or sum(self.preferences.values()) <= 0):
            raise ValueError("Preference weights must be nonnegative with positive total")
        return self


class Origin(Contract):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    coordinate_system: str = Field(min_length=1)


class GroupRequest(Contract):
    original_text: str = Field(min_length=1)
    city: City | None = None
    members: list[Member] = Field(default_factory=list)
    target_avg_cost_cny: float | None = Field(default=None, gt=0, description="期望人均，例如人均80元，不用于淘汰")
    max_avg_cost_cny: float | None = Field(default=None, gt=0, description="人均硬上限，例如人均最多80元")
    preference_conflicts: list[str] = Field(default_factory=list, description="可供推荐解释的偏好分歧")
    max_distance_m: float | None = Field(default=None, gt=0)
    origin: Origin | None = None
    required_cuisines: list[str] = Field(default_factory=list)
    changed_fields: list[str] = Field(default_factory=list)
    pending_questions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_members(self):
        if len({member.member_id for member in self.members}) != len(self.members):
            raise ValueError("Duplicate member_id")
        return self

    def required_inputs(self) -> list[str]:
        missing = []
        if not self.city:
            missing.append("city")
        if not self.members:
            missing.append("members")
        if self.max_distance_m is not None and self.origin is None:
            missing.append("origin")
        return missing


class EvidenceRecord(Contract):
    evidence_id: str = Field(min_length=1)
    source_type: Literal["synthetic", "dianping_snapshot"]
    snapshot_id: str = Field(min_length=1)
    business_id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    review_id: int | None = Field(default=None, ge=2)


class CandidateRestaurant(Contract):
    business_id: str = Field(min_length=1)
    name: str
    city: City
    cuisine: str
    avg_cost_cny: float | None = Field(default=None, gt=0)
    distance_m: float | None = Field(default=None, ge=0)


class SamplingManifest(Contract):
    snapshot_id: str
    seed: int
    limit: int = Field(gt=0)
    eligible_count: int = Field(ge=0)
    selected_ids: list[str]
    pool_ref: str = Field(min_length=1)
    truncated: bool

    @model_validator(mode="after")
    def check_selection(self):
        if self.truncated != (self.eligible_count > self.limit):
            raise ValueError("Inconsistent truncation flag")
        if len(self.selected_ids) != min(self.eligible_count, self.limit):
            raise ValueError("Unexpected sample size")
        if len(set(self.selected_ids)) != len(self.selected_ids):
            raise ValueError("Duplicate sampled business")
        return self


class AspectEvidence(Contract):
    business_id: str
    aspect: str
    verdict: Verdict
    evidence_refs: list[str]
    sample_size: int = Field(ge=0)
    start_ms: int | None = None
    end_ms: int | None = None


class DirectEvidence(AspectEvidence):
    """One mutually exclusive outcome per distinct review mentioning the aspect."""
    positive: int = Field(ge=0)
    negative: int = Field(ge=0)
    mixed: int = Field(ge=0)
    limited: int = Field(ge=0)


class MemberMatch(Contract):
    member_id: str
    business_id: str
    preference: str
    verdict: Verdict
    evidence_refs: list[str]


class RestaurantInsights(Contract):
    sampling_manifest: SamplingManifest
    candidates: list[CandidateRestaurant]
    filtered: list[CandidateRestaurant] = Field(default_factory=list)
    pending_ids: list[str] = Field(default_factory=list)
    review_features: list[DirectEvidence | AspectEvidence] = Field(default_factory=list)
    matches: list[MemberMatch] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent_snapshot(self):
        ids = [item.business_id for item in self.candidates]
        if sorted(ids) != sorted(self.sampling_manifest.selected_ids):
            raise ValueError("Candidate IDs differ from the sampled IDs")
        if any(item.snapshot_id != self.sampling_manifest.snapshot_id for item in self.evidence):
            raise ValueError("Mixed snapshots")
        return self


class MemberScore(Contract):
    member_id: str
    lower: float = Field(ge=0, le=100)
    upper: float = Field(ge=0, le=100)
    coverage: float = Field(ge=0, le=1)


class DishAlert(Contract):
    member_id: str
    allergen: str
    status: Literal["explicit", "possible", "no_match", "no_data"]
    explicit: list[str]
    possible: list[str]


class AllergyNotice(Contract):
    version: str
    source_ref: str
    dish_count: int = Field(ge=0)
    explicit_count: int = Field(ge=0)
    possible_count: int = Field(ge=0)
    alerts: list[DishAlert]


class ReviewAllergyNotice(AllergyNotice):
    # IDs refer to this shop's sampled reviews. Neither raw text nor arbitrary phrases are stored.
    review_count: int = Field(ge=1)
    review_dishes: dict[str, list[int]]
    ingredient_mentions: dict[str, list[int]]


class Decision(Contract):
    allergy: ReviewAllergyNotice | AllergyNotice | None = None
    business_id: str
    constraints: dict[str, Verdict]
    scores: list[MemberScore] = Field(default_factory=list)
    group_score: float | None = Field(default=None, ge=0, le=100)
    reason: str
    evidence_refs: list[str] = Field(default_factory=list)


class ScoredDecision(Decision):
    quality_score: float | None = Field(ge=0, le=100)
    composite_score: float | None = Field(ge=0, le=100)
    quality_fields: dict[Literal["flavor", "service", "environment"], float | None]


class RecommendationSet(Contract):
    scoring_config_version: str
    ranking: list[ScoredDecision | Decision]
    pending: list[ScoredDecision | Decision]
    rejected: list[Decision]


class Issue(Contract):
    field: str
    business_id: str | None = None
    expected: str
    actual: str
    evidence_refs: list[str]
    repair_role: Role | None = None
    action: str


class VerificationReport(Contract):
    verdict: Verdict
    issues: list[Issue] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent_verdict(self):
        if self.verdict == "PASS" and self.issues:
            raise ValueError("PASS cannot contain unresolved issues")
        if self.verdict == "FAIL" and not self.issues:
            raise ValueError("FAIL must identify a problem")
        return self


class TaskContext(Contract):
    session_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    request_version: int = Field(ge=1)
    attempt: int = Field(default=1, ge=1)
    snapshot_id: str = Field(min_length=1)


class AgentResult(Contract, Generic[T]):
    run_id: str
    task_id: str
    request_version: int = Field(ge=1)
    attempt: int = Field(default=1, ge=1)
    agent_name: Role
    success: bool
    data: T | None = None
    errors: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_execution(self):
        if self.success and self.data is None:
            raise ValueError("Successful execution requires a result")
        if not self.success and not self.errors:
            raise ValueError("Failed execution requires an error")
        return self


class Judgment(Contract):
    action: Literal["focus", "expand", "challenge", "invalid"]
    basis: str
    business_id: str | None = None
    refs: list[str] = Field(default_factory=list)
    repair_role: Role | None = None


class RunEvent(TaskContext):
    judgment: Judgment | None = None
    event_id: str = Field(min_length=1)
    seq: int = Field(ge=1)
    sender: str
    recipient: str
    trigger: str
    action: str
    status: str
    result_ref: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    disposition: Literal["accepted", "rejected", "pending"] = "pending"


def validate_events(events: list[RunEvent], run_id: str) -> None:
    if not events:
        return
    first = events[0]
    seen = set()
    last_seq = 0
    for event in events:
        if (event.run_id, event.session_id, event.request_version, event.snapshot_id) != (
            run_id, first.session_id, first.request_version, first.snapshot_id
        ):
            raise ValueError("Mixed event contexts")
        if event.seq <= last_seq or event.event_id in seen:
            raise ValueError("Repeated or unordered event")
        seen.add(event.event_id)
        last_seq = event.seq


def validate_run_events(view) -> None:
    validate_events(view.events, view.run_id)
    if view.events:
        first = view.events[0]
        if (first.session_id, first.request_version, first.snapshot_id) != (
            view.session_id, view.request_version, view.snapshot_id
        ):
            raise ValueError("Stale event")


class SharedState(Contract):
    session_id: str
    run_id: str
    parent_run_id: str | None = None
    request_version: int = Field(ge=1)
    snapshot_id: str
    scoring_config_version: str
    request: GroupRequest
    insights: RestaurantInsights | None = None
    recommendation: RecommendationSet | None = None
    verification: VerificationReport | None = None
    completed_tasks: list[str] = Field(default_factory=list)
    invalidated_tasks: list[str] = Field(default_factory=list)
    events: list[RunEvent] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent_versions(self):
        if self.insights and self.insights.sampling_manifest.snapshot_id != self.snapshot_id:
            raise ValueError("Insights belong to a different snapshot")
        if self.recommendation and self.recommendation.scoring_config_version != self.scoring_config_version:
            raise ValueError("Scoring configuration mismatch")
        validate_run_events(self)
        return self
