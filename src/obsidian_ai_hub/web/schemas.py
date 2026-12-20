from datetime import datetime, timezone, timedelta
import re
from typing import Literal, Optional, Any

from pydantic import BaseModel, Field, field_validator, model_validator

from obsidian_ai_hub.news.source_marks import SourceSyncStatus
from obsidian_ai_hub.planner.feedback import ALLOWED_REJECTION_REASONS

EDITABLE_FIELDS = (
    "content",
    "topics",
    "tags",
    "valid_from",
    "valid_until",
    "review_due_at",
    "stability",
    "injection_mode",
)


def _validate_date_str(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string in YYYY-MM-DD format")
    datetime.strptime(value.strip(), "%Y-%m-%d")
    return value.strip()

ALLOWED_STABILITY = {"stable", "tentative", "explicitly_settled"}
ALLOWED_STATUS = {"candidate", "approved", "rejected", "expired", "superseded"}
ALLOWED_ACTIONS = {"approve", "reject"}
ALLOWED_KINDS = {
    "preference",
    "decision_policy",
    "fact",
    "commitment",
    "pattern",
    "episode",
}


class Evidence(BaseModel):
    path: str = Field(
        ..., min_length=1, description="Vault-relative path to the source note"
    )
    quote: str = ""
    observed_at: Optional[str] = None


class ManualEvidence(BaseModel):
    path: Optional[str] = None
    quote: str = Field(..., min_length=1, description="手動で入力した根拠メモ")
    observed_at: str = Field(..., description="根拠を確認した日 (YYYY-MM-DD)")

    @field_validator("path")
    @classmethod
    def _normalize_path(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        value = v.strip()
        return value or None

    @field_validator("quote")
    @classmethod
    def _normalize_quote(cls, v: str) -> str:
        value = v.strip()
        if not value:
            raise ValueError("quote must be non-empty")
        return value

    @field_validator("observed_at")
    @classmethod
    def _validate_observed_at(cls, v: str) -> str:
        return _validate_date_str(v, "observed_at")


class DedupSuggestion(BaseModel):
    target_memory_id: str
    relation: str
    reason: Optional[str] = None
    score: Optional[float] = None


class DedupAssessment(BaseModel):
    decision: Literal["merge", "new", "supersede", "failed"]
    target_memory_id: Optional[str] = None
    target_fingerprint: Optional[str] = None
    reassessment_required: Optional[bool] = False
    reassessment_reason: Optional[str] = None
    similarity_score: Optional[float] = None
    reason: Optional[str] = None
    integrated_content: Optional[str] = None
    failure_kind: Optional[Literal["request_failed", "response_invalid"]] = None


class MemoryPersonRef(BaseModel):
    person_id: str
    display_name: str


class Memory(BaseModel):
    model_config = {"populate_by_name": True}

    memory_id: str
    status: Literal["candidate", "approved", "rejected", "expired", "superseded"]
    scope: Literal["user", "person"] = "user"
    kind: Optional[
        Literal[
            "preference",
            "decision_policy",
            "fact",
            "commitment",
            "pattern",
            "episode",
        ]
    ] = None
    memory_key: Optional[str] = None
    content: str
    topics: Optional[list[str]] = Field(default_factory=list)
    tags: Optional[list[str]] = Field(default_factory=list)
    evidence: Optional[list[Evidence]] = Field(default_factory=list)
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    review_due_at: Optional[str] = None
    review_policy: Literal["scheduled", "permanent"] = "scheduled"
    stability: Optional[Literal["stable", "tentative", "explicitly_settled"]] = None
    sensitivity: Optional[str] = None
    extraction_confidence: Optional[float] = None
    injection_mode: Literal["relevant", "always"] = "relevant"
    supersedes: Optional[str] = None
    contradicts: Optional[list[str]] = Field(default_factory=list)
    dedup_suggestions: Optional[list[DedupSuggestion]] = Field(default_factory=list)
    dedup_assessment: Optional[DedupAssessment] = None
    review_state: Optional[
        Literal[
            "ready",
            "merge_proposed",
            "supersede_proposed",
            "reassessment_required",
            "assessment_failed",
        ]
    ] = None
    expiration_reason: Optional[
        Literal[
            "valid_until_expired",
            "review_due_at_expired",
            "evidence_stale",
            "unknown",
        ]
    ] = None
    provenance: Optional[dict] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[str] = None
    people: Optional[list[MemoryPersonRef]] = Field(default_factory=list)


class MemoryEvent(BaseModel):
    event_id: str
    occurred_at: str
    actor: Optional[str] = None
    event_type: str
    memory_id: str
    previous_status: Optional[str] = None
    new_status: Optional[str] = None
    changes: dict = Field(default_factory=dict)
    reason: Optional[str] = None


class MemoryDetail(Memory):
    events: list[MemoryEvent] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class MemoryListResponse(BaseModel):
    items: list[Memory]
    total: int


class ReviewRequest(BaseModel):
    action: Literal["approve", "reject", "edit"]
    new_content: Optional[str] = None


class RenewRequest(BaseModel):
    content: Optional[str] = None
    review_due_at: str
    valid_until: Optional[str] = None
    reason: Optional[str] = None
    evidence: Optional[ManualEvidence] = None

    @field_validator("review_due_at")
    @classmethod
    def _validate_future_review_due_at(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("review_due_at is required")
        v = v.strip()
        _validate_date_str(v, "review_due_at")
        today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
        if v <= today:
            raise ValueError("review_due_at must be in the future")
        return v

    @field_validator("valid_until")
    @classmethod
    def _validate_future_valid_until(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        v = v.strip()
        _validate_date_str(v, "valid_until")
        today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
        if v <= today:
            raise ValueError("valid_until must be in the future")
        return v

    @model_validator(mode="after")
    def _validate_dates_order(self) -> "RenewRequest":
        if self.valid_until:
            today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
            if self.valid_until <= today:
                raise ValueError("valid_until must be in the future")
        return self


class ReviewResponse(BaseModel):
    memory: Memory


class EditRequest(BaseModel):
    content: Optional[str] = None
    topics: Optional[list[str]] = None
    tags: Optional[list[str]] = None
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    review_due_at: Optional[str] = None
    review_policy: Optional[Literal["scheduled", "permanent"]] = None
    stability: Optional[Literal["stable", "tentative", "explicitly_settled"]] = None
    injection_mode: Optional[Literal["relevant", "always"]] = None
    person_ids: Optional[list[str]] = None


class MemoryCreateRequest(BaseModel):
    content: str = Field(..., min_length=1)
    scope: Literal["user", "person"] = "user"
    kind: Literal[
        "preference",
        "decision_policy",
        "fact",
        "commitment",
        "pattern",
        "episode",
    ]
    person_ids: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    evidence: ManualEvidence
    stability: Optional[Literal["stable", "tentative", "explicitly_settled"]] = None
    memory_key: Optional[str] = None
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    review_due_at: Optional[str] = None
    review_policy: Literal["scheduled", "permanent"] = "scheduled"
    injection_mode: Literal["relevant", "always"] = "relevant"
    sensitivity: Optional[str] = "personal"
    supersedes_memory_id: Optional[str] = None

    @field_validator("content")
    @classmethod
    def _content_non_empty(cls, v: str) -> str:
        value = v.strip()
        if not value:
            raise ValueError("content must be non-empty")
        return value

    @field_validator("topics")
    @classmethod
    def _topics_list(cls, v: list[str]) -> list[str]:
        if not isinstance(v, list) or not all(isinstance(t, str) for t in v):
            raise ValueError("topics must be a list of strings")
        return v

    @field_validator("tags")
    @classmethod
    def _tags_list(cls, v: list[str]) -> list[str]:
        if not isinstance(v, list) or not all(isinstance(t, str) for t in v):
            raise ValueError("tags must be a list of strings")
        return v

    @model_validator(mode="after")
    def _validate_create_contract(self) -> "MemoryCreateRequest":
        for field_name in ("valid_from", "valid_until", "review_due_at"):
            value = getattr(self, field_name)
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                setattr(self, field_name, None)
                continue
            setattr(self, field_name, _validate_date_str(value, field_name))
        if self.scope == "person" and not self.person_ids:
            raise ValueError("person scope requires at least one person_id")
        if self.injection_mode == "always" and self.scope != "user":
            raise ValueError(
                "injection_mode 'always' is only available for user-scope memories"
            )
        if self.review_policy == "permanent":
            if self.valid_until is not None or self.review_due_at is not None:
                raise ValueError(
                    "permanent memories must not have valid_until or review_due_at"
                )
        if (
            self.valid_from is not None
            and self.valid_until is not None
            and self.valid_from > self.valid_until
        ):
            raise ValueError("valid_from must be on or before valid_until")
        if (
            self.valid_from is not None
            and self.review_due_at is not None
            and self.valid_from > self.review_due_at
        ):
            raise ValueError("valid_from must be on or before review_due_at")
        return self


class BatchReviewRequest(BaseModel):
    memory_ids: list[str]
    action: Literal["approve", "reject"]

    @field_validator("memory_ids")
    @classmethod
    def _memory_ids_must_be_unique_and_non_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("memory_ids must not be empty")
        if len(v) != len(set(v)):
            raise ValueError("memory_ids must not contain duplicates")
        return v


class BatchReviewResponse(BaseModel):
    updated: list[str]
    not_found: list[str]
    skipped: list[str] = Field(default_factory=list)
    events: int


class UpdateResponse(BaseModel):
    found: bool
    updated: bool
    changes: dict
    memory: Optional[Memory] = None


class ResolveRequest(BaseModel):
    action: Literal[
        "keep_both", "replace_existing", "merge_existing", "supersede_existing"
    ]
    target_memory_id: str
    integrated_content: Optional[str] = None
    switch_date: Optional[str] = None

    @model_validator(mode="after")
    def validate_action_fields(self) -> "ResolveRequest":
        if self.action == "merge_existing":
            if not self.integrated_content or not self.integrated_content.strip():
                raise ValueError(
                    "integrated_content is required when action is merge_existing"
                )
        elif self.action == "supersede_existing":
            if not self.switch_date or not self.switch_date.strip():
                raise ValueError(
                    "switch_date is required when action is supersede_existing"
                )
        return self


class ResolveResponse(BaseModel):
    candidate: Memory
    target: Optional[Memory] = None


class DeleteResponse(BaseModel):
    found: bool
    deleted: bool
    events_deleted: int = 0
    memory: Optional[Memory] = None


class BatchDeleteRequest(BaseModel):
    memory_ids: list[str]

    @field_validator("memory_ids")
    @classmethod
    def _memory_ids_must_be_unique_and_non_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("memory_ids must not be empty")
        if len(v) != len(set(v)):
            raise ValueError("memory_ids must not contain duplicates")
        return v


class BatchDeleteResponse(BaseModel):
    deleted: list[str]
    not_found: list[str]
    events_deleted: int = 0


class MemoryOptionsResponse(BaseModel):
    kinds: list[str]
    topics: list[str]


class RenderCopilotProfileResponse(BaseModel):
    updated_files: list[str]


# --- Research Theme schemas ---

ALLOWED_RESEARCH_THEME_STATUS = frozenset(
    {"candidate", "approved", "rejected", "duplicate"}
)
ALLOWED_RESEARCH_JOB_STATUS = frozenset({"pending", "running", "succeeded", "failed"})


class ResearchJob(BaseModel):
    job_id: str
    status: str
    generated_title: Optional[str] = None
    mode: Optional[str] = None
    markdown: Optional[str] = None
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    project_id: Optional[int] = None
    vault_id: Optional[str] = None
    relative_path: Optional[str] = None


class ResearchThemeReference(BaseModel):
    theme_id: str
    theme: str


class ResearchTheme(BaseModel):
    theme_id: str
    status: str
    theme: str
    direction: Optional[str] = None
    kind: Optional[str] = None
    why_now: Optional[str] = None
    confidence: Optional[float] = None
    normalized_key: str
    duplicate_of_theme_id: Optional[str] = None
    duplicate_of_theme: Optional[ResearchThemeReference] = None
    duplicate_reason: Optional[str] = None
    related_theme_ids: list[str] = []
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    reviewed_at: Optional[str] = None
    reviewed_by: Optional[str] = None
    latest_job: Optional[ResearchJob] = None
    origin: Optional[str] = None
    hitl_run_id: Optional[str] = None
    project_id: Optional[int] = None


class ResearchThemeListResponse(BaseModel):
    items: list[ResearchTheme]
    total: int


class ResearchRunRequest(BaseModel):
    theme: str
    mode: Literal["auto", "internal", "web", "deep", "project"] = "auto"
    project_id: Optional[int] = None


class ResearchRunAcceptedResponse(BaseModel):
    theme: ResearchTheme
    job: ResearchJob


# --- Vault Search schemas ---

ALLOWED_VAULT_SEARCH_MODES = frozenset({"keyword", "similarity", "hybrid"})


class VaultSearchHitMetadata(BaseModel):
    collection_name: Optional[str] = None
    source_path: Optional[str] = None
    file_path: Optional[str] = None
    relative_path: Optional[str] = None
    vault_id: Optional[str] = None
    vault_name: Optional[str] = None
    chunk_index: Optional[int] = None
    mtime: Optional[float] = None
    content_hash: Optional[str] = None


class VaultSearchHit(BaseModel):
    content: str
    metadata: VaultSearchHitMetadata
    score: float


class VaultSearchResponse(BaseModel):
    items: list[VaultSearchHit]
    total: int


class VaultFileResponse(BaseModel):
    model_config = {"extra": "forbid"}
    content: str
    relative_path: str
    vault_id: Optional[str] = None
    vault_name: str
    # Raw-byte SHA-256; the human editor sends it back as expected_revision.
    revision: str


class VaultFileListItem(BaseModel):
    vault_id: Optional[str] = None
    relative_path: str
    size: int
    mtime: float


class VaultFilesResponse(BaseModel):
    items: list[VaultFileListItem]
    total: int


class VaultInfo(BaseModel):
    vault_id: str
    display_name: str
    is_primary: bool = False


class VaultListResponse(BaseModel):
    items: list[VaultInfo]
    total: int


# --- Summary schemas ---

ALLOWED_PERIOD_TYPES = frozenset({"day", "week", "month"})


class SummaryItem(BaseModel):
    summary_item_id: str
    kind: str
    body: str
    display_order: int = 0


class SummaryPerson(BaseModel):
    name: str
    note: str = ""
    person_id: Optional[str] = None
    resolution_status: Optional[str] = None
    candidate_id: Optional[str] = None


class SummaryProjectNote(BaseModel):
    project_id: int
    display_name: str
    note: str = ""
    display_order: int = 0


class SummaryProjectNoteInput(BaseModel):
    project_id: int
    note: str = ""


class ProjectCandidate(BaseModel):
    candidate_id: int
    display_name: str
    normalized_name: str
    domain: Literal["work", "personal"]
    status: Literal["unresolved", "resolved", "rejected"]
    goal: Optional[str] = None
    description: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    start_date: Optional[str] = None
    target_date: Optional[str] = None
    completed_date: Optional[str] = None
    evidence: Optional[str] = None
    created_at: str
    updated_at: str


class SummaryListItem(BaseModel):
    summary_id: str
    period_type: Literal["day", "week", "month"]
    period_key: str
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    generated_at: Optional[str] = None
    summary: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    mood: Optional[str] = None
    sleep_raw: Optional[str] = None
    sleep_hours: Optional[float] = None
    topics: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    project_notes: list[SummaryProjectNote] = Field(default_factory=list)
    project_candidates: list[ProjectCandidate] = Field(default_factory=list)
    people: list[SummaryPerson] = Field(default_factory=list)


class SummaryDetail(BaseModel):
    summary_id: str
    period_type: Literal["day", "week", "month"]
    period_key: str
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    generated_at: Optional[str] = None
    summary: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    mood: Optional[str] = None
    sleep_raw: Optional[str] = None
    sleep_hours: Optional[float] = None
    topics: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    project_notes: list[SummaryProjectNote] = Field(default_factory=list)
    project_candidates: list[ProjectCandidate] = Field(default_factory=list)
    people: list[SummaryPerson] = Field(default_factory=list)
    items: list[SummaryItem] = Field(default_factory=list)


class SummaryItemInput(BaseModel):
    kind: str
    body: str
    display_order: int = 0


class SummaryPersonInput(BaseModel):
    person_id: str
    note: str = ""


class SummaryUpdateRequest(BaseModel):
    summary: Optional[str] = None
    keywords: Optional[list[str]] = None
    mood: Optional[str] = None
    sleep_raw: Optional[str] = None
    items: Optional[list[SummaryItemInput]] = None
    topics: Optional[list[str]] = None
    projects: Optional[list[int]] = None
    project_notes: Optional[list[SummaryProjectNoteInput]] = None
    people: Optional[list[SummaryPersonInput]] = None


class SummaryDeleteResponse(BaseModel):
    deleted: bool
    summary_id: str


class EditOptionsResponse(BaseModel):
    topics: list[str]
    item_kinds: dict[str, list[str]]


class SummaryOptionsResponse(BaseModel):
    period_types: list[Literal["day", "week", "month"]] = Field(
        default_factory=lambda: ["day", "week", "month"]
    )
    topics: list[str]
    projects: list[str]
    people: list[str]


class SummaryListResponse(BaseModel):
    items: list[SummaryListItem]
    total: int


# --- Dashboard schemas ---


class DashboardActivityLog(BaseModel):
    activity_id: str
    occurred_at: str
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    duration_seconds: Optional[float] = None
    app_name: Optional[str] = None
    window_title: Optional[str] = None
    summary: Optional[str] = None
    category: Optional[str] = None
    keywords: list[str] = []
    project_id: Optional[int] = None
    project_name: Optional[str] = None


class TodayActivity(BaseModel):
    date: str
    active_minutes: float
    inactive_minutes: float
    logs: list[DashboardActivityLog] = []


class DashboardHomeResponse(BaseModel):
    previous_month_summary: Optional[SummaryDetail] = None
    latest_week_summary: Optional[SummaryDetail] = None
    yesterday_summary: Optional[SummaryDetail] = None
    today_activity: TodayActivity


class BrowseDayItem(BaseModel):
    date: str
    has_summary: bool
    summary_id: Optional[str] = None
    summary: Optional[str] = None
    topics: list[str] = []


class DashboardBrowseResponse(BaseModel):
    selectable_years: list[str]
    selected_year: str
    selected_month: Optional[str] = None
    months: list[SummaryDetail] = []
    weeks: list[SummaryDetail] = []
    days: list[BrowseDayItem] = []
    missing_summary_targets: list["MissingSummaryTarget"] = []


class MissingSummaryTarget(BaseModel):
    period_type: Literal["day", "week", "month"]
    period_key: str
    period_start: str
    period_end: str


class SummaryGenerateRequest(BaseModel):
    period_type: Literal["day", "week", "month"]
    target_date: Optional[str] = None
    target_month: Optional[str] = None

    @model_validator(mode="after")
    def validate_target(self):
        if self.period_type in {"day", "week"}:
            if not self.target_date or self.target_month is not None:
                raise ValueError("day and week generation require target_date only")
            datetime.strptime(self.target_date, "%Y-%m-%d")
        else:
            if not self.target_month or self.target_date is not None:
                raise ValueError("month generation requires target_month only")
            datetime.strptime(self.target_month, "%Y-%m")
        return self


class DashboardDayDetailsResponse(BaseModel):
    date: str
    summary: Optional[SummaryDetail] = None
    active_minutes: float
    inactive_minutes: float
    logs: list[DashboardActivityLog] = []


class StatsBucket(BaseModel):
    key: str
    display_label: str
    start_date: str
    end_date: str
    active_minutes: float
    inactive_minutes: float
    daily_summary_count: int
    topic_counts: dict[str, int] = {}
    keyword_counts: dict[str, int] = {}


class HourlyCategoryBucket(BaseModel):
    hour: int
    total_log_count: int
    category_counts: dict[str, int] = {}


class DashboardStatsResponse(BaseModel):
    granularity: Literal["day", "week", "month"]
    buckets: list[StatsBucket]
    candidate_topics: list[str]
    candidate_keywords: list[str]
    activity_categories: list[str] = []
    hourly_category_buckets: list[HourlyCategoryBucket] = []


# --- Healthcare Dashboard schemas ---


class HealthcareBucket(BaseModel):
    key: str
    display_label: str
    start_date: str
    end_date: str
    value: Optional[float] = None
    avg: Optional[float] = None
    min: Optional[float] = None
    max: Optional[float] = None
    sum: Optional[float] = None
    count: int = 0


class HealthcareMetricSeries(BaseModel):
    key: str
    label: str
    type: str
    unit: str
    aggregation: Literal["sum", "avg"]
    latest_value: Optional[float] = None
    previous_value: Optional[float] = None
    delta_pct: Optional[float] = None
    buckets: list[HealthcareBucket] = Field(default_factory=list)


class HealthcareOverviewResponse(BaseModel):
    start_date: str
    end_date: str
    granularity: Literal["day", "week", "month"]
    metrics: list[HealthcareMetricSeries] = Field(default_factory=list)


class HealthcareCorrelationPoint(BaseModel):
    date: str
    x: float
    y: float


class HealthcareCorrelationResponse(BaseModel):
    metric_x: str
    metric_y: str
    x_label: str
    y_label: str
    x_unit: str
    y_unit: str
    x_type: str
    y_type: str
    start_date: str
    end_date: str
    granularity: Literal["day"] = "day"
    n: int
    pearson_r: Optional[float] = None
    regression_slope: Optional[float] = None
    regression_intercept: Optional[float] = None
    points: list[HealthcareCorrelationPoint] = Field(default_factory=list)


class HealthcareImportStats(BaseModel):
    records: int = 0
    workouts: int = 0
    activity_summaries: int = 0
    ecg_files: int = 0
    ignored_duplicates: int = 0
    metadata_entries: int = 0
    hrv_beats: int = 0
    records_inserted: int = 0
    workouts_inserted: int = 0
    activity_summaries_inserted: int = 0


class HealthcareImportResponse(BaseModel):
    import_id: str
    status: Literal["succeeded"]
    source: str
    stats: HealthcareImportStats


class HealthcareImportStatusResponse(BaseModel):
    last_import_id: Optional[str] = None
    last_finished_at: Optional[str] = None
    last_export_date: Optional[str] = None
    days_since: Optional[int] = None
    latest_record_date: Optional[str] = None
    record_count: int = 0
    stale_after_days: int
    is_stale: bool


class HealthcareSummaryItem(BaseModel):
    summary_id: str
    period_type: Literal["month", "quarter", "year"]
    period_key: str
    period_label: str
    period_start: str
    period_end: str
    generated_at: str
    provider: str
    model: str
    narrative: str
    highlights: list[str] = Field(default_factory=list)
    flags: dict[str, Any] = Field(default_factory=dict)


class HealthcareSummaryListResponse(BaseModel):
    items: list[HealthcareSummaryItem] = Field(default_factory=list)


# --- People Management schemas ---


class PersonAlias(BaseModel):
    normalized_name: str
    display_name: str


class Person(BaseModel):
    person_id: str
    display_name: str
    normalized_name: str
    vault_id: Optional[str] = None
    aliases: list[PersonAlias] = []
    summary_count: int = 0


class PersonCandidate(BaseModel):
    candidate_id: str
    display_name: str
    normalized_name: str
    status: str


class AssociatedSummary(BaseModel):
    summary_id: str
    period_type: str
    period_key: str
    note: Optional[str] = None
    display_order: Optional[int] = None


class PersonCandidateDetail(PersonCandidate):
    summaries: list[AssociatedSummary] = []
    assigned_summaries_count: int = 0


class PersonAssignmentRequest(BaseModel):
    target_person_id: str


class RelationCounts(BaseModel):
    summaries: int
    aliases: int
    assignments: int
    subject_relations: int = 0
    object_relations: int = 0
    evidence: int = 0


class PersonDetail(Person):
    summaries: list[AssociatedSummary] = []
    relation_counts: Optional[RelationCounts] = None


class PersonEditRequest(BaseModel):
    display_name: Optional[str] = None
    aliases: Optional[list[str]] = None


class PersonDeleteResponse(BaseModel):
    success: bool
    deleted_summary_people: int
    deleted_aliases: int
    deleted_assignments: int
    deleted_subject_relations: int = 0
    deleted_object_relations: int = 0
    deleted_relation_evidence: int = 0
    deleted_property_values: int = 0


class PersonActionResponse(BaseModel):
    success: bool


class CandidateResolveRequest(BaseModel):
    target_person_id: str


class PrincipalPersonResponse(BaseModel):
    principal_person_id: Optional[str] = None
    display_name: Optional[str] = None


class PrincipalPersonSetRequest(BaseModel):
    person_id: str


class PersonPromoteRequest(BaseModel):
    display_name: str


LineIdentityStatus = Literal["unresolved", "confirmed", "ignored"]


class LineIdentity(BaseModel):
    identity_id: str
    person_id: str
    person_display_name: str
    room_key: str
    room_display_name: str
    sender_name: str
    status: LineIdentityStatus
    note: Optional[str] = None
    created_at: str
    confirmed_at: Optional[str] = None


class LineIdentityListResponse(BaseModel):
    identities: list[LineIdentity] = []


class LineIdentitySuggestionResponse(BaseModel):
    created: list[LineIdentity] = []


class LineIdentityCreateRequest(BaseModel):
    person_id: str
    room_key: str
    sender_name: str
    note: Optional[str] = None


class LineRoom(BaseModel):
    room_key: str
    display_name: str
    kind: Optional[str] = None
    coverage_start: Optional[str] = None
    coverage_end: Optional[str] = None
    message_count: int = 0


class LineRoomListResponse(BaseModel):
    rooms: list[LineRoom] = []


class LineSenderIdentity(BaseModel):
    identity_id: str
    person_id: str
    person_display_name: str
    status: LineIdentityStatus


class LineRoomSender(BaseModel):
    sender_name: str
    message_count: int = 0
    first_seen_at: Optional[str] = None
    last_seen_at: Optional[str] = None
    identities: list[LineSenderIdentity] = []


class LineRoomSenderListResponse(BaseModel):
    senders: list[LineRoomSender] = []


class PeopleMergeRequest(BaseModel):
    from_person_id: str
    to_person_id: str


class DuplicateVaultMatch(BaseModel):
    unlinked_person: Person
    vault_person: dict[str, Any]


class DuplicateSameVaultIdGroup(BaseModel):
    vault_id: str
    people: list[Person]


class DuplicatesResponse(BaseModel):
    vault_matches: list[DuplicateVaultMatch] = []
    same_vault_id_groups: list[DuplicateSameVaultIdGroup] = []


class SkippedRelationItem(BaseModel):
    relation_id: str
    relation_type_slug: str
    other_person_id: str
    other_person_name: str
    started_on: Optional[str] = None
    ended_on: Optional[str] = None


class SkippedRelationMerge(BaseModel):
    from_person_id: str
    from_person_name: str
    to_person_id: str
    to_person_name: str
    reason: str
    skipped_relations: list[SkippedRelationItem] = []


class InvalidPropertyItem(BaseModel):
    person_id: str
    person_name: str
    property_key: str
    property_display_name: str
    reason: str


class SkippedPropertyMerge(BaseModel):
    from_person_id: str
    from_person_name: str
    to_person_id: str
    to_person_name: str
    property_key: str
    property_display_name: str
    reason: str


class PropertySyncReport(BaseModel):
    replaced_properties_count: int = 0
    replaced_values_count: int = 0
    deleted_properties_count: int = 0
    deleted_values_count: int = 0
    invalid_properties: list[InvalidPropertyItem] = Field(default_factory=list)
    skipped_property_merges: list[SkippedPropertyMerge] = Field(default_factory=list)


class SyncPeopleResponse(BaseModel):
    # True when a sync was actually applied (POST /people/sync); False for the
    # read-only vault report (GET /people/vault-report), which never syncs.
    synced: bool
    loader_report: dict[str, Any]
    db_conflicts: dict[str, Any]
    skipped_relation_merges: list[SkippedRelationMerge] = []
    property_report: Optional[PropertySyncReport] = None


class MergedSummaryPreview(BaseModel):
    summary_id: str
    period_key: str
    period_type: str
    from_note: Optional[str] = None
    to_note: Optional[str] = None
    merged_note: Optional[str] = None
    merged_display_order: Optional[int] = None


class AliasTransferPreview(BaseModel):
    normalized_name: str
    display_name: str


class RelationImpactItem(BaseModel):
    relation_id: str
    other_person_id: str
    other_person_name: str
    relation_type_id: str
    relation_type_slug: str
    relation_type_forward_label: str
    relation_type_reverse_label: str
    started_on: Optional[str] = None
    ended_on: Optional[str] = None
    result_type: Literal["transferred", "merged_into_existing", "self_relation_conflict"]
    surviving_relation_id: Optional[str] = None


class PropertyImpactItem(BaseModel):
    property_value_id: str
    property_definition_id: str
    property_key: str
    property_display_name: str
    source_type: Literal["database", "vault"]
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    result_type: Literal["transferred", "merged_into_existing", "property_conflict"]
    conflict_reason: Optional[str] = None


class PeopleMergePreviewResponse(BaseModel):
    allowed: bool
    reason: Optional[str] = None
    from_person: Optional[Person] = None
    to_person: Optional[Person] = None
    transferred_summaries_count: int
    transferred_aliases_count: int
    transferred_relations_count: int = 0
    merged_relations_count: int = 0
    self_relation_conflicts_count: int = 0
    transferred_properties_count: int = 0
    merged_properties_count: int = 0
    property_conflicts_count: int = 0
    alias_transfers: list[AliasTransferPreview] = []
    merged_summaries: list[MergedSummaryPreview] = []
    relation_impacts: list[RelationImpactItem] = []
    property_impacts: list[PropertyImpactItem] = []


# --- Project Management Schemas ---

class Project(BaseModel):
    project_id: int
    normalized_name: str
    display_name: str
    domain: Literal["work", "personal"]
    status: Literal["inquiry", "active", "paused", "completed", "cancelled"]
    goal: Optional[str] = None
    description: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    start_date: Optional[str] = None
    target_date: Optional[str] = None
    completed_date: Optional[str] = None
    project_path: Optional[str] = None
    reference_url: Optional[str] = None
    created_at: str
    updated_at: str
    summary_count: int = 0


class ProjectDetail(Project):
    summaries: list[AssociatedSummary] = []


class ProjectCreateRequest(BaseModel):
    display_name: str
    domain: Literal["work", "personal"] = "personal"
    status: Literal["inquiry", "active", "paused", "completed", "cancelled"] = "inquiry"
    goal: Optional[str] = None
    description: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    start_date: Optional[str] = None
    target_date: Optional[str] = None
    completed_date: Optional[str] = None
    project_path: Optional[str] = None
    reference_url: Optional[str] = None


class ProjectUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    domain: Optional[Literal["work", "personal"]] = None
    status: Optional[Literal["inquiry", "active", "paused", "completed", "cancelled"]] = None
    goal: Optional[str] = None
    description: Optional[str] = None
    keywords: Optional[list[str]] = None
    start_date: Optional[str] = None
    target_date: Optional[str] = None
    completed_date: Optional[str] = None
    project_path: Optional[str] = None
    reference_url: Optional[str] = None


class ProjectCandidateDetail(ProjectCandidate):
    summaries: list[AssociatedSummary] = []
    assigned_summaries_count: int = 0


class ProjectCandidateResolveRequest(BaseModel):
    action: Literal["approve_new", "link_existing", "reject", "reopen_rejected"]
    target_project_id: Optional[int] = None
    # Allowed editing field values during resolution/approval
    display_name: Optional[str] = None
    domain: Optional[Literal["work", "personal"]] = None
    status: Optional[Literal["inquiry", "active", "paused", "completed", "cancelled"]] = None
    goal: Optional[str] = None
    description: Optional[str] = None
    keywords: Optional[list[str]] = None
    start_date: Optional[str] = None
    target_date: Optional[str] = None
    completed_date: Optional[str] = None
    project_path: Optional[str] = None
    reference_url: Optional[str] = None

    @model_validator(mode="after")
    def validate_resolve_request(self) -> "ProjectCandidateResolveRequest":
        if self.action == "link_existing":
            if self.target_project_id is None or self.target_project_id <= 0:
                raise ValueError("target_project_id is required and must be a valid positive integer for link_existing")
        return self


# --- Scheduler Job schemas ---

class AgentJobSource(BaseModel):
    agent_id: str
    session_id: Optional[str] = None
    run_id: Optional[str] = None
    registered_at: Optional[str] = None


class WorkflowJobTarget(BaseModel):
    workflow_id: str
    inputs: dict = {}
    workflow_name: Optional[str] = None
    published_revision_id: Optional[str] = None


class TaskAgentJobTarget(BaseModel):
    prompt: str


class DispatchInfo(BaseModel):
    status: str
    scheduled_for: str
    run_id: Optional[str] = None
    failure_reason: Optional[str] = None


class RecurringJob(BaseModel):
    id: str
    enabled: bool = True
    schedule: dict
    command: Optional[str] = None
    workflow: Optional[WorkflowJobTarget] = None
    task_agent: Optional[TaskAgentJobTarget] = None
    is_preset: bool = False
    preset_flag: Optional[str] = None
    preset_name: Optional[str] = None
    next_run: Optional[str] = None
    agent_source: Optional[AgentJobSource] = None
    latest_dispatch: Optional[DispatchInfo] = None


# --- Execution Log schemas ---

class ExecutionLogItem(BaseModel):
    id: str
    kind: Literal["command", "llm"]
    status: Literal["running", "succeeded", "failed"]
    name: str
    started_at: str
    finished_at: Optional[str] = None
    summary: Optional[str] = None


class ExecutionLogListResponse(BaseModel):
    items: list[ExecutionLogItem]
    total: int


class ExecutionChildLLMCall(BaseModel):
    call_id: str
    provider: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    finish_reason: Optional[str] = None
    started_at: str
    finished_at: Optional[str] = None
    status: str
    exception_type: Optional[str] = None
    exception_message: Optional[str] = None


class BackupRunTarget(BaseModel):
    target_order: int
    source: str
    destination: str
    status: Literal["succeeded", "failed"]
    error_message: Optional[str] = None


class CommandRunDetail(BaseModel):
    run_id: str
    command: str
    args_json: Optional[str] = None
    started_at: str
    finished_at: Optional[str] = None
    status: str
    summary: Optional[str] = None
    exception_type: Optional[str] = None
    exception_message: Optional[str] = None
    traceback: Optional[str] = None
    llm_calls: list[ExecutionChildLLMCall] = []
    backup_targets: Optional[list[BackupRunTarget]] = None


class LLMToolCallDetail(BaseModel):
    call_id: str
    provider_call_id: Optional[str] = None
    tool_name: str
    args: Any = Field(default_factory=dict)
    status: Literal["requested", "running", "succeeded", "failed", "skipped", "interrupted"]
    result: Optional[str] = None
    error: Optional[str] = None


class LLMCallDetail(BaseModel):
    call_id: str
    run_id: Optional[str] = None
    agent_run_id: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    prompt: Optional[str] = None
    system_prompt: Optional[str] = None
    response: Optional[str] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    finish_reason: Optional[str] = None
    started_at: str
    finished_at: Optional[str] = None
    status: str
    exception_type: Optional[str] = None
    exception_message: Optional[str] = None
    traceback: Optional[str] = None
    tool_calls: list[LLMToolCallDetail] = Field(default_factory=list)


# --- Job State schemas ---

class JobState(BaseModel):
    job_id: str
    last_check_at: str
    consecutive_empty_count: int
    last_processed_at: Optional[str] = None
    last_error_at: Optional[str] = None
    last_error_message: Optional[str] = None
    last_error_type: Optional[str] = None
    processed_count: int
    skipped_count: int
    failed_count: int
    updated_at: str


class JobStateListResponse(BaseModel):
    items: list[JobState]


class SchedulerJobConfigResponse(BaseModel):
    jobs: list[RecurringJob]
    filepath: str
    revision: str


class SchedulerJobConfigRequest(BaseModel):
    revision: str
    jobs: list[dict]


class SchedulerJobConfigUpdateResponse(BaseModel):
    success: bool
    revision: str


class CommandPreviewRequest(BaseModel):
    command: str


class CommandSegment(BaseModel):
    cwd: Optional[str] = None
    args: list[str]


class CommandPreviewResponse(BaseModel):
    segments: list[CommandSegment]
    is_preset: bool
    preset_flag: Optional[str] = None
    preset_name: Optional[str] = None


class OneShotJobSummary(BaseModel):
    job_id: str
    target_kind: str = "command"
    command: Optional[str] = None
    workflow_id: Optional[str] = None
    inputs: dict = {}
    workflow_run_id: Optional[str] = None
    task_id: Optional[str] = None
    run_at_utc: str
    status: str
    agent_id: Optional[str] = None
    session_id: Optional[str] = None
    run_id: Optional[str] = None
    source: str = "agent"
    source_job_id: Optional[str] = None
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    output_truncated: bool = False
    error_summary: Optional[str] = None


class OneShotJobSegment(BaseModel):
    cwd: Optional[str] = None
    args: list[str]
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    truncated_stdout: bool = False
    truncated_stderr: bool = False


class OneShotJobDetail(OneShotJobSummary):
    segments: list[OneShotJobSegment] = []


class OneShotJobListResponse(BaseModel):
    items: list[OneShotJobSummary]
    total: int


class OneShotWorkflowJobCreateRequest(BaseModel):
    workflow_id: str
    inputs: dict = {}
    run_at: Optional[str] = None

# --- HITL schemas ---

class HitlQuestion(BaseModel):
    question_id: str
    run_id: str
    question_set_id: str
    question_key: str
    status: str
    question_type: str
    display_text: str
    choices: Optional[Any] = None
    answer: Optional[Any] = None
    is_required: int
    expires_at: Optional[str] = None
    answered_at: Optional[str] = None
    created_at: str
    updated_at: str
    sequence: int = 0
    title: Optional[str] = None
    prompt: Optional[str] = None
    context: Optional[Any] = None


class HitlRun(BaseModel):
    run_id: str
    handler: str
    status: str
    checkpoint: Optional[str] = None
    active_question_set_id: Optional[str] = None
    lease_owner: Optional[str] = None
    lease_expires_at: Optional[str] = None
    retry_count: int
    error_message: Optional[str] = None
    created_at: str
    updated_at: str
    title: Optional[str] = None
    description: Optional[str] = None
    display_type: Optional[str] = None
    completion_mode: str = "required"
    display_title: Optional[str] = None


class HitlRunDetail(HitlRun):
    questions: list[HitlQuestion] = []


class HitlRunListResponse(BaseModel):
    items: list[HitlRun]
    total: int


class SubmitAnswerRequest(BaseModel):
    answer: Any
    comment: Optional[str] = None


class HitlBatchAnswer(BaseModel):
    question_key: str
    answer: Any
    comment: Optional[str] = None


class HitlBatchAnswersRequest(BaseModel):
    answers: list[HitlBatchAnswer] = Field(default_factory=list)


class HitlCompleteAnswer(BaseModel):
    question_key: str
    answer: Optional[str] = Field(default=None, max_length=300)
    comment: Optional[str] = Field(default=None, max_length=300)


class HitlCompleteRunRequest(BaseModel):
    answers: list[HitlCompleteAnswer] = Field(default_factory=list)


class HitlCompleteRunResponse(BaseModel):
    success: bool
    status: str


class PlannerCategory(BaseModel):
    category_id: str
    name: str
    color: str
    description: Optional[str] = None
    sort_order: int
    activity_enabled: bool = False
    is_fallback: bool = False
    archived: bool = False
    created_at: str
    updated_at: str


class PlannerCategoryCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    name: str
    color: Optional[str] = None


class PlannerCategoryUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    name: Optional[str] = None
    color: Optional[str] = None
    description: Optional[str] = None
    activity_enabled: Optional[bool] = None
    archived: Optional[bool] = None


class PlannerCategoryListResponse(BaseModel):
    categories: list[PlannerCategory]


class PlannerCategoryReorderRequest(BaseModel):
    model_config = {"extra": "forbid"}
    category_ids: list[str]


class PlannerAppleEvent(BaseModel):
    title: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    location: Optional[str] = None
    all_day: bool = False
    source: str = "apple"
    source_ref: str
    status: str = "planned"
    entry_id: Optional[str] = None


class PlannerAppleReminder(BaseModel):
    title: str
    due_date: Optional[str] = None
    source: str = "apple"


class PlannerRecurringItem(BaseModel):
    title: str
    date: str
    category: int
    source: str = "recurring"
    rule_id: str
    source_ref: str
    auto_record: bool = True
    status: Literal["planned", "recorded", "skipped"] = "planned"
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    all_day: bool = True


class PlannerActivityCandidate(BaseModel):
    candidate_id: str
    date: str
    title: str
    category_id: Optional[str] = None
    category: str
    category_color: Optional[str] = None
    start_at: str
    end_at: str
    duration_minutes: int
    sample_count: int
    summary: Optional[str] = None
    keywords: list[str] = []
    status: Literal["known", "unknown", "unknown_conflict"] = "known"
    confidence: Literal["high", "medium", "low"] = "medium"
    concurrent_activities: list[dict[str, Any]] = Field(default_factory=list)
    background_info: list[dict[str, Any]] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)


class PlannerProvisionalActivity(BaseModel):
    segment_id: str
    date: str
    start_at: str
    end_at: str
    duration_minutes: int
    label: str
    app_name: Optional[str] = None


class PlannerActivityCandidateConfirmRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = None
    category_id: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    note: Optional[str] = None


class PlannerAppleEventConfirmRequest(BaseModel):
    model_config = {"extra": "forbid"}
    source_ref: str
    title: str
    start_at: str
    end_at: str
    category_id: Optional[str] = None
    note: Optional[str] = None


class PlannerTimeEntry(BaseModel):
    entry_id: str
    entry_date: str
    start_at: str
    end_at: str
    title: str
    category_id: Optional[str] = None
    category: Optional[str] = None
    category_color: Optional[str] = None
    note: Optional[str] = None
    source: str
    source_ref: Optional[str] = None
    status: str
    created_at: str
    updated_at: str


class PlannerTimeEntryCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: str
    category_id: Optional[str] = None
    start_at: str
    end_at: str
    note: Optional[str] = None


class PlannerTimeEntryUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = None
    category_id: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    note: Optional[str] = None


class PlannerTimeEntryOverlap(BaseModel):
    entry_id: str
    title: str
    start_at: str
    end_at: str
    source: str
    status: str


class PlannerTimeEntryMutationResponse(BaseModel):
    entry: PlannerTimeEntry
    overlaps: list[PlannerTimeEntryOverlap] = []


class PlannerDailyTotal(BaseModel):
    date: str
    recorded_minutes: int
    overlap_minutes: int


class PlannerTimeEntrySkipRequest(BaseModel):
    model_config = {"extra": "forbid"}
    source: Literal["recurring", "activity"]
    source_ref: str


class PlannerTimeEntryRestoreResponse(BaseModel):
    entry: Optional[PlannerTimeEntry] = None
    deleted: bool = False


class PlannerTimeTemplate(BaseModel):
    template_id: str
    title: str
    category_id: Optional[str] = None
    category: Optional[str] = None
    category_color: Optional[str] = None
    default_duration_min: int
    color: Optional[str] = None
    sort_order: int
    archived: bool
    created_at: str
    updated_at: str


class PlannerTimeTemplateCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: str
    category_id: Optional[str] = None
    default_duration_min: int = 30
    color: Optional[str] = None
    sort_order: Optional[int] = None


class PlannerTimeTemplateUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = None
    category_id: Optional[str] = None
    default_duration_min: Optional[int] = None
    color: Optional[str] = None
    sort_order: Optional[int] = None
    archived: Optional[bool] = None


class PlannerTimeTemplateListResponse(BaseModel):
    templates: list[PlannerTimeTemplate]


class PlannerTimePlan(BaseModel):
    plan_id: str
    plan_date: str
    start_at: str
    end_at: str
    title: str
    category_id: Optional[str] = None
    category: Optional[str] = None
    category_color: Optional[str] = None
    note: Optional[str] = None
    status: str
    record_entry_id: Optional[str] = None
    created_at: str
    updated_at: str


class PlannerTimePlanCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: str
    start_at: str
    end_at: str
    category_id: Optional[str] = None
    note: Optional[str] = None


class PlannerTimePlanUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = None
    category_id: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    note: Optional[str] = None


class PlannerTimePlanConfirmRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = None
    category_id: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    note: Optional[str] = None


class PlannerTimePlanConfirmResponse(BaseModel):
    plan: PlannerTimePlan
    entry: PlannerTimeEntry
    overlaps: list[PlannerTimeEntryOverlap] = []


class PlannerTimePlanListResponse(BaseModel):
    plans: list[PlannerTimePlan]


class PlannerInboxPending(BaseModel):
    run_id: str
    handler: str
    title: str
    kind: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    location: Optional[str] = None
    due_date: Optional[str] = None


class PlannerProposal(BaseModel):
    proposal_id: str
    kind: str
    title: str
    rationale: str
    generation_source: str
    status: str
    fingerprint: Optional[str] = None
    external_result: Optional[str] = None
    rejection_reason: Optional[str] = None
    rejection_comment: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    location: Optional[str] = None
    due_date: Optional[str] = None
    created_at: str
    updated_at: str
    expired_at: Optional[str] = None
    promoted_at: Optional[str] = None
    rejected_at: Optional[str] = None


class PlannerTimelineResponse(BaseModel):
    categories: list[PlannerCategory] = []
    apple_events: list[PlannerAppleEvent]
    apple_reminders: list[PlannerAppleReminder]
    apple_error: Optional[str] = None
    recurring_events: list[PlannerRecurringItem]
    inbox_pending: list[PlannerInboxPending]
    ai_proposals: list[PlannerProposal]
    activity_candidates: list[PlannerActivityCandidate] = []
    provisional_activities: list[PlannerProvisionalActivity] = []
    time_entries: list[PlannerTimeEntry] = []
    daily_totals: list[PlannerDailyTotal] = []
    time_templates: list[PlannerTimeTemplate] = []
    time_plans: list[PlannerTimePlan] = []


class PlannerProposalListResponse(BaseModel):
    items: list[PlannerProposal]
    total: int


class PlannerProposalUpdateRequest(BaseModel):
    title: Optional[str] = None
    rationale: Optional[str] = None
    kind: Optional[Literal["calendar", "reminder"]] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    location: Optional[str] = None
    due_date: Optional[str] = None

    @field_validator("start_time", "end_time", "due_date")
    @classmethod
    def _validate_iso_datetime(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        try:
            datetime.fromisoformat(v.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid ISO datetime: {v}") from exc
        return v.strip()


class PlannerRejectRequest(BaseModel):
    reason: Optional[str] = None
    comment: Optional[str] = None

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        key = v.strip()
        if key not in ALLOWED_REJECTION_REASONS:
            raise ValueError(f"Invalid rejection reason: {v}")
        return key


class PlannerGenerateResponse(BaseModel):
    generated: int
    proposals: list[PlannerProposal]


# --- Person Relation schemas ---

RelationStatus = Literal["upcoming", "active", "ended", "undated"]


def _validate_partial_date_or_none(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    s = v.strip()
    if not s:
        return None
    from obsidian_ai_hub.utils.dates import parse_and_normalize_partial_date
    try:
        return parse_and_normalize_partial_date(s)
    except ValueError as exc:
        raise ValueError("Invalid date format") from exc


def _validate_relation_date_order(started_on: str, ended_on: str) -> None:
    """Raise ValueError unless started_on_min <= ended_on_max.

    Inputs are normalized partial dates (YYYY, YYYY-MM, or YYYY-MM-DD), so
    mixed-precision pairs such as ("2023-05", "2023") compare on bounds.
    """
    from obsidian_ai_hub.utils.dates import get_partial_date_bounds

    s_min, _ = get_partial_date_bounds(started_on)
    _, e_max = get_partial_date_bounds(ended_on)
    if s_min is not None and e_max is not None and s_min > e_max:
        raise ValueError("started_on must be less than or equal to ended_on")


def _validate_yyyy_mm_dd_or_none(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = v.strip()
    if not v:
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        raise ValueError("Date must be in YYYY-MM-DD format")
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Date must be in YYYY-MM-DD format") from exc
    return v


class PersonRelationType(BaseModel):
    relation_type_id: str
    slug: str
    forward_label: str
    reverse_label: str
    directionality: Literal["directed", "symmetric"]
    description: Optional[str] = None
    is_builtin: bool
    is_active: bool
    created_at: str
    updated_at: str


class PersonRelationTypeCreateRequest(BaseModel):
    slug: str
    forward_label: str
    reverse_label: str
    directionality: Literal["directed", "symmetric"]
    description: Optional[str] = None

    @field_validator("slug", "forward_label", "reverse_label")
    @classmethod
    def _validate_non_empty(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field must not be empty")
        return s


class PersonRelationTypeUpdateRequest(BaseModel):
    forward_label: Optional[str] = None
    reverse_label: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None

    @field_validator("forward_label", "reverse_label")
    @classmethod
    def _validate_non_empty_if_present(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Field must not be empty")
        return s


class PersonRelationTypeListResponse(BaseModel):
    items: list[PersonRelationType]
    total: int


class PersonRelationEvidence(BaseModel):
    evidence_id: str
    relation_id: str
    source_type: Literal["manual"] = "manual"
    source_ref: Optional[str] = None
    quote: Optional[str] = None
    note: Optional[str] = None
    observed_at: Optional[str] = None
    created_at: str
    updated_at: str


class PersonRelationEvidenceCreateRequest(BaseModel):
    source_type: Literal["manual"] = "manual"
    source_ref: Optional[str] = None
    quote: Optional[str] = None
    note: Optional[str] = None
    observed_at: Optional[str] = None

    @field_validator("source_type")
    @classmethod
    def _validate_source_type_manual(cls, v: str) -> str:
        if v != "manual":
            raise ValueError("source_type must be 'manual'")
        return v

    @model_validator(mode="after")
    def _reject_empty_evidence(self) -> "PersonRelationEvidenceCreateRequest":
        if not any(
            (v or "").strip()
            for v in (self.source_ref, self.quote, self.note, self.observed_at)
        ):
            raise ValueError(
                "At least one of source_ref, quote, note, or observed_at is required"
            )
        return self

    @field_validator("observed_at")
    @classmethod
    def _validate_observed_at(cls, v: Optional[str]) -> Optional[str]:
        return _validate_yyyy_mm_dd_or_none(v)


class PersonRelationEvidenceUpdateRequest(BaseModel):
    source_ref: Optional[str] = None
    quote: Optional[str] = None
    note: Optional[str] = None
    observed_at: Optional[str] = None

    @field_validator("observed_at")
    @classmethod
    def _validate_observed_at(cls, v: Optional[str]) -> Optional[str]:
        return _validate_yyyy_mm_dd_or_none(v)


class PersonRelation(BaseModel):
    relation_id: str
    subject_person_id: str
    object_person_id: str
    relation_type_id: str
    started_on: Optional[str] = None
    ended_on: Optional[str] = None
    note: Optional[str] = None
    status: Literal["upcoming", "active", "ended", "undated"]
    created_at: str
    updated_at: str
    evidence: list[PersonRelationEvidence] = Field(default_factory=list)
    relation_type: Optional[PersonRelationType] = None


class PersonRelationParty(BaseModel):
    person_id: str
    display_name: str


class PersonRelationSummary(BaseModel):
    relation_id: str
    subject: PersonRelationParty
    object: PersonRelationParty
    relation_type: PersonRelationType
    started_on: Optional[str] = None
    ended_on: Optional[str] = None
    note: Optional[str] = None
    status: Literal["upcoming", "active", "ended", "undated"]
    evidence_count: int = 0
    created_at: str
    updated_at: str


class PersonRelationSummaryListResponse(BaseModel):
    items: list[PersonRelationSummary]
    total: int
    limit: int
    offset: int


class PersonRelationCreateRequest(BaseModel):
    subject_person_id: str
    object_person_id: str
    relation_type_id: str
    started_on: Optional[str] = None
    ended_on: Optional[str] = None
    note: Optional[str] = None
    initial_evidence: list[PersonRelationEvidenceCreateRequest] = Field(
        default_factory=list
    )

    @field_validator("started_on", "ended_on")
    @classmethod
    def _validate_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_partial_date_or_none(v)

    @model_validator(mode="after")
    def _validate_relation_request(self) -> "PersonRelationCreateRequest":
        if self.started_on and self.ended_on:
            _validate_relation_date_order(self.started_on, self.ended_on)
        return self


class PersonRelationUpdateRequest(BaseModel):
    started_on: Optional[str] = None
    ended_on: Optional[str] = None
    note: Optional[str] = None

    @field_validator("started_on", "ended_on")
    @classmethod
    def _validate_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_partial_date_or_none(v)

    @model_validator(mode="after")
    def _validate_dates_order(self) -> "PersonRelationUpdateRequest":
        if self.started_on and self.ended_on:
            _validate_relation_date_order(self.started_on, self.ended_on)
        return self


class PersonRelationListResponse(BaseModel):
    items: list[PersonRelation]
    total: int


class RelationDuplicateMergeResponse(BaseModel):
    action: Literal["created", "updated", "merged_into_existing"]
    relation: PersonRelation


# --- Person Property schemas ---

PropertyDataType = Literal["text", "date", "number", "boolean", "select"]
PropertyCardinality = Literal["single", "multiple"]
PropertySourceType = Literal["database", "vault"]


class PersonPropertyOption(BaseModel):
    option_id: str
    option_key: str
    display_name: str
    display_order: int = 0
    aliases: list[str] = Field(default_factory=list)


class PersonPropertyOptionInput(BaseModel):
    option_key: str
    display_name: str
    display_order: int = 0
    aliases: list[str] = Field(default_factory=list)

    @field_validator("option_key", "display_name")
    @classmethod
    def _validate_non_empty_str(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field must not be empty")
        return s


class PersonPropertyDefinition(BaseModel):
    property_definition_id: str
    key: str
    display_name: str
    data_type: PropertyDataType
    cardinality: PropertyCardinality
    source_type: PropertySourceType
    aliases: list[str] = Field(default_factory=list)
    options: list[PersonPropertyOption] = Field(default_factory=list)
    created_at: str
    updated_at: str


class PersonPropertyDefinitionCreateRequest(BaseModel):
    key: str
    display_name: str
    data_type: PropertyDataType
    cardinality: PropertyCardinality
    source_type: PropertySourceType = "database"
    aliases: list[str] = Field(default_factory=list)
    options: list[PersonPropertyOptionInput] = Field(default_factory=list)

    @field_validator("key", "display_name")
    @classmethod
    def _validate_non_empty_key_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field must not be empty")
        return s

    @model_validator(mode="after")
    def _validate_options_and_data_type(self) -> "PersonPropertyDefinitionCreateRequest":
        if self.data_type == "select":
            if not self.options:
                raise ValueError("options are required for data_type 'select'")
        else:
            if self.options:
                raise ValueError("options are only allowed for data_type 'select'")
        return self


class PersonPropertyDefinitionUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    aliases: Optional[list[str]] = None
    options: Optional[list[PersonPropertyOptionInput]] = None

    @field_validator("display_name")
    @classmethod
    def _validate_display_name_if_present(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("display_name must not be empty")
        return s


class PersonPropertyValue(BaseModel):
    property_value_id: str
    person_id: str
    property_definition_id: str
    property_key: str
    property_display_name: str
    data_type: PropertyDataType
    cardinality: PropertyCardinality
    source_type: PropertySourceType
    value: Any
    value_text: Optional[str] = None
    value_date: Optional[str] = None
    value_number: Optional[float] = None
    value_boolean: Optional[bool] = None
    option_id: Optional[str] = None
    option_key: Optional[str] = None
    option_display_name: Optional[str] = None
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    note: Optional[str] = None
    created_at: str
    updated_at: str


class PersonPropertyValueCreateRequest(BaseModel):
    property_definition_id: str
    value: Any
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    note: Optional[str] = None

    @field_validator("valid_from", "valid_until")
    @classmethod
    def _validate_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_partial_date_or_none(v)

    @model_validator(mode="after")
    def _validate_dates_order(self) -> "PersonPropertyValueCreateRequest":
        if self.valid_from and self.valid_until:
            from obsidian_ai_hub.utils.dates import get_partial_date_bounds
            s_min, _ = get_partial_date_bounds(self.valid_from)
            _, e_max = get_partial_date_bounds(self.valid_until)
            if s_min and e_max and s_min > e_max:
                raise ValueError("valid_from must be less than or equal to valid_until")
        return self


class PersonPropertyValueUpdateRequest(BaseModel):
    value: Optional[Any] = None
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    note: Optional[str] = None

    @field_validator("valid_from", "valid_until")
    @classmethod
    def _validate_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_partial_date_or_none(v)

    @model_validator(mode="after")
    def _validate_dates_order(self) -> "PersonPropertyValueUpdateRequest":
        if self.valid_from and self.valid_until:
            from obsidian_ai_hub.utils.dates import get_partial_date_bounds
            s_min, _ = get_partial_date_bounds(self.valid_from)
            _, e_max = get_partial_date_bounds(self.valid_until)
            if s_min and e_max and s_min > e_max:
                raise ValueError("valid_from must be less than or equal to valid_until")
        return self


class PersonPropertyBulkValueItem(BaseModel):
    property_value_id: Optional[str] = None
    value: Any
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    note: Optional[str] = None

    @field_validator("valid_from", "valid_until")
    @classmethod
    def _validate_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_partial_date_or_none(v)

    @model_validator(mode="after")
    def _validate_dates_order(self) -> "PersonPropertyBulkValueItem":
        if self.valid_from and self.valid_until:
            from obsidian_ai_hub.utils.dates import get_partial_date_bounds
            s_min, _ = get_partial_date_bounds(self.valid_from)
            _, e_max = get_partial_date_bounds(self.valid_until)
            if s_min and e_max and s_min > e_max:
                raise ValueError("valid_from must be less than or equal to valid_until")
        return self


class PersonPropertyBulkSaveRequest(BaseModel):
    values: list[PersonPropertyBulkValueItem] = Field(default_factory=list)


class PersonPropertyDefinitionDeleteResponse(BaseModel):
    success: bool
    deleted_property_definition_id: str
    deleted_values_count: int
    deleted_options_count: int


class PersonPropertyValueDeleteResponse(BaseModel):
    success: bool
    deleted_property_value_id: str


# --- Person Search v2 schemas ---

PropertyOperator = Literal["contains", "eq", "gte", "lte", "between", "overlaps"]
ValidPeriodMode = Literal["current", "as_of", "between", "all"]


class PropertyCondition(BaseModel):
    property_definition_id: str
    operator: PropertyOperator
    value: Optional[Any] = None
    value_from: Optional[Any] = None
    value_to: Optional[Any] = None


class ValidPeriodCondition(BaseModel):
    mode: ValidPeriodMode = "current"
    as_of: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None

    @field_validator("as_of", "start", "end")
    @classmethod
    def _validate_period_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_partial_date_or_none(v)

    @model_validator(mode="after")
    def _validate_period_condition(self) -> "ValidPeriodCondition":
        if self.mode == "as_of":
            if not self.as_of or not self.as_of.strip():
                raise ValueError("as_of is required when mode is 'as_of'")
        elif self.mode == "between":
            if not self.start and not self.end:
                raise ValueError("at least one of start or end is required when mode is 'between'")
            if self.start and self.end:
                from obsidian_ai_hub.utils.dates import get_partial_date_bounds
                s_min, _ = get_partial_date_bounds(self.start)
                _, e_max = get_partial_date_bounds(self.end)
                if s_min and e_max and s_min > e_max:
                    raise ValueError("start date must be less than or equal to end date")
        return self


class PersonSearchRequest(BaseModel):
    name_query: Optional[str] = None
    conditions: list[PropertyCondition] = Field(default_factory=list)
    valid_period: ValidPeriodCondition = Field(default_factory=ValidPeriodCondition)
    limit: int = Field(default=100, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @field_validator("conditions")
    @classmethod
    def _validate_conditions_count(cls, v: list[PropertyCondition]) -> list[PropertyCondition]:
        if len(v) > 10:
            raise ValueError("Maximum 10 property conditions allowed")
        return v


class MatchedPropertyValue(BaseModel):
    property_value_id: str
    property_definition_id: str
    property_key: str
    property_display_name: str
    data_type: PropertyDataType
    value: Any
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None


class PersonSearchItem(BaseModel):
    person: Person
    matched_properties: list[MatchedPropertyValue] = Field(default_factory=list)


class PersonSearchResponse(BaseModel):
    items: list[PersonSearchItem]
    total: int


# --- NEWS schemas ---


class NewsSourceOption(BaseModel):
    source_id: int
    name: str


class NewsMark(BaseModel):
    status: Literal["candidate", "selected"]
    note: Optional[str] = None
    marked_at: str
    updated_at: str


class NewsMarkSetResponse(NewsMark):
    source_sync: SourceSyncStatus


class NewsMarkUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    status: Literal["candidate", "selected"]
    note: Optional[str] = Field(default=None, max_length=10000)


class NewsMarkDeleteResponse(BaseModel):
    deleted: bool
    source_sync: SourceSyncStatus


class NewsArticle(BaseModel):
    id: str
    source_id: Optional[int] = None
    source_name: Optional[str] = None
    title: str
    summary: Optional[str] = None
    long_summary: Optional[str] = None
    category: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    score: int = 0
    url: Optional[str] = None
    published_at: Optional[str] = None
    created_at: Optional[str] = None
    mark: Optional[NewsMark] = None


class NewsListResponse(BaseModel):
    items: list[NewsArticle]
    total: int
    limit: int
    offset: int
    sources: list[NewsSourceOption] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


# --- Trend schemas ---


class TrendOssRepo(BaseModel):
    id: str
    rank: int
    full_name: str
    owner: Optional[str] = None
    repo: Optional[str] = None
    description: Optional[str] = None
    stars: Optional[int] = None
    summary: Optional[str] = None
    long_summary: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    url: Optional[str] = None
    first_seen: Optional[str] = None
    published_at: Optional[str] = None
    is_new: bool = False


class TrendOssListResponse(BaseModel):
    items: list[TrendOssRepo]
    total: int
    limit: int
    fetched_at: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class TrendKeywordArticle(BaseModel):
    id: str
    title: str
    summary: Optional[str] = None
    source_name: Optional[str] = None
    score: int = 0
    url: Optional[str] = None
    published_at: Optional[str] = None
    created_at: Optional[str] = None


class TrendKeyword(BaseModel):
    tag: str
    display: Optional[str] = None
    concept_key: Optional[str] = None
    label: Optional[str] = None
    first_seen: Optional[str] = None
    velocity: float
    recent_count: int
    baseline_count: int
    is_new: bool = False
    article_total: int = 0
    articles: list[TrendKeywordArticle] = Field(default_factory=list)


class TrendKeywordWindow(BaseModel):
    recent_days: int
    baseline_days: int
    min_recent: int


class TrendKeywordListResponse(BaseModel):
    items: list[TrendKeyword]
    total: int
    limit: int
    window: TrendKeywordWindow


# --- Task Agent schemas ---


class TaskAgentTask(BaseModel):
    task_id: str
    prompt_text: str
    status: str
    origin: str = "user"
    current_plan_id: Optional[str] = None
    worker_instance_id: Optional[str] = None
    active_child_kind: Optional[str] = None
    active_child_run_id: Optional[str] = None
    result_summary: Optional[str] = None
    error_summary: Optional[str] = None
    created_at: str
    updated_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None


class TaskAgentPlan(BaseModel):
    plan_id: str
    task_id: str
    version: int
    plan: dict[str, Any]
    approval_policy_snapshot: dict[str, Any]
    status: str
    rejection_reason: Optional[str] = None
    created_at: str
    decided_at: Optional[str] = None


class TaskAgentEvent(BaseModel):
    event_id: int
    task_id: str
    seq: int
    event_type: str
    payload: dict[str, Any]
    created_at: str


class TaskAgentTaskDetail(BaseModel):
    task: TaskAgentTask
    plans: list[TaskAgentPlan]
    events: list[TaskAgentEvent]


class TaskAgentListResponse(BaseModel):
    items: list[TaskAgentTask]
    total: int


class CreateTaskRequest(BaseModel):
    model_config = {"extra": "forbid"}

    prompt_text: str

    @field_validator("prompt_text")
    @classmethod
    def _prompt_text_must_not_be_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("prompt_text must not be blank")
        return v


class RejectTaskRequest(BaseModel):
    model_config = {"extra": "forbid"}

    reason: str

    @field_validator("reason")
    @classmethod
    def _reason_must_not_be_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("reason must not be blank")
        return v


class TargetResolutionRequest(BaseModel):
    """Human-selected task target: a project or a general task."""

    model_config = {"extra": "forbid"}

    kind: Literal["project", "general"]
    project_id: Optional[int] = None

    @model_validator(mode="after")
    def _check_kind_fields(self) -> "TargetResolutionRequest":
        if self.kind == "project":
            if self.project_id is None or int(self.project_id) <= 0:
                raise ValueError("project kind requires a positive project_id")
        elif self.project_id is not None:
            raise ValueError("general kind must not carry a project_id")
        return self


class TaskAgentTargetOption(BaseModel):
    project_id: int
    name: str
    git_root: str
    keywords: list[str] = []


class TaskAgentTargetOptionsResponse(BaseModel):
    items: list[TaskAgentTargetOption]


class TaskAgentCapability(BaseModel):
    capability_key: str
    adapter_kind: str
    enabled: bool
    approval_policy: str
    updated_at: str
    label: str = ""
    description: str = ""


class CapabilityUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    enabled: Optional[bool] = None
    approval_policy: Optional[Literal["auto", "plan_required"]] = None

    @model_validator(mode="after")
    def _at_least_one_field(self) -> "CapabilityUpdateRequest":
        if self.enabled is None and self.approval_policy is None:
            raise ValueError("Nothing to update.")
        return self


# --- Long-term Coach schemas ---

CoachGoalStatus = Literal["active", "paused", "ended"]
CoachFocusStatus = Literal["candidate", "active", "paused"]
CoachDecisionType = Literal["continue", "narrow", "change", "pause"]


class CoachFocus(BaseModel):
    focus_id: str
    goal_id: str
    name: str
    status: CoachFocusStatus
    created_at: str
    updated_at: str


class CoachFocusCreateRequest(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _validate_non_blank_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Focus name must not be blank")
        return s


class CoachFocusUpdateRequest(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _validate_non_blank_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Focus name must not be blank")
        return s


class CoachWeeklyReflection(BaseModel):
    reflection_id: str
    focus_id: str
    iso_week_monday: str
    worked_well: Optional[str] = None
    difficult_reason: Optional[str] = None
    learnings: Optional[str] = None
    next_week_scope: Optional[str] = None
    decision_type: CoachDecisionType
    target_focus_id: Optional[str] = None
    created_at: str
    updated_at: str
    focus_name: Optional[str] = None
    target_focus_name: Optional[str] = None


class CoachWeeklyReflectionCreateRequest(BaseModel):
    focus_id: str
    iso_week_monday: str
    worked_well: Optional[str] = None
    difficult_reason: Optional[str] = None
    learnings: Optional[str] = None
    next_week_scope: Optional[str] = None
    decision_type: CoachDecisionType
    target_focus_id: Optional[str] = None

    @field_validator("iso_week_monday")
    @classmethod
    def _validate_iso_week_monday(cls, v: str) -> str:
        s = v.strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            raise ValueError("iso_week_monday must be in YYYY-MM-DD format")
        try:
            dt = datetime.strptime(s, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("iso_week_monday must be a valid date in YYYY-MM-DD format") from exc
        if dt.weekday() != 0:
            raise ValueError("iso_week_monday must be a Monday")
        return s

    @model_validator(mode="after")
    def _validate_decision_requirements(self) -> "CoachWeeklyReflectionCreateRequest":
        if self.decision_type == "narrow":
            if not self.next_week_scope or not self.next_week_scope.strip():
                raise ValueError("next_week_scope is required when decision_type is 'narrow'")
        elif self.decision_type == "change":
            if not self.target_focus_id or not self.target_focus_id.strip():
                raise ValueError("target_focus_id is required when decision_type is 'change'")
        return self


class CoachWeeklyReflectionUpdateRequest(BaseModel):
    worked_well: Optional[str] = None
    difficult_reason: Optional[str] = None
    learnings: Optional[str] = None
    next_week_scope: Optional[str] = None


class CoachGoal(BaseModel):
    goal_id: str
    statement: str
    reason: str
    status: CoachGoalStatus
    created_at: str
    updated_at: str
    active_focus: Optional[CoachFocus] = None


class CoachGoalDetail(CoachGoal):
    focuses: list[CoachFocus] = Field(default_factory=list)


class CoachGoalCreateRequest(BaseModel):
    statement: str
    reason: str
    initial_focuses: list[str] = Field(default_factory=list)

    @field_validator("statement", "reason")
    @classmethod
    def _validate_non_blank_str(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field must not be blank")
        return s

    @field_validator("initial_focuses")
    @classmethod
    def _validate_initial_focuses(cls, v: list[str]) -> list[str]:
        cleaned = [item.strip() for item in v if item and item.strip()]
        if not cleaned:
            raise ValueError("At least one initial focus candidate is required")
        return cleaned


class CoachGoalUpdateRequest(BaseModel):
    statement: Optional[str] = None
    reason: Optional[str] = None

    @field_validator("statement", "reason")
    @classmethod
    def _validate_non_blank_if_present(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Field must not be blank")
        return s


class CoachGoalListResponse(BaseModel):
    items: list[CoachGoalDetail]
    total: int


class CoachThreadEvent(BaseModel):
    event_id: str
    goal_id: str
    focus_id: Optional[str] = None
    reflection_id: Optional[str] = None
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class CoachThreadResponse(BaseModel):
    items: list[CoachThreadEvent]
    total: int


class TodoItem(BaseModel):
    id: str
    text: str
    checked: bool


class TodoSection(BaseModel):
    ordinal: int
    heading: str
    kind: Literal["open", "completed"]
    items: list[TodoItem]


class TodoView(BaseModel):
    vault_id: str
    path: str
    file_revision: str
    sections: list[TodoSection]


class TodoAddRequest(BaseModel):
    section_ordinal: int
    text: str
    file_revision: str


class TodoEditRequest(BaseModel):
    expected_text: str
    text: str
    file_revision: str


class TodoToggleRequest(BaseModel):
    expected_text: str
    checked: bool
    file_revision: str


class TodoMoveRequest(BaseModel):
    expected_text: str
    target_section_ordinal: int
    file_revision: str


class TodoDeleteRequest(BaseModel):
    expected_text: str
    file_revision: str


# --- Notebook workspace (docs/notebook/plan.md Phase 2) ---
# Response models filter store rows down to the fields the workspace UI uses.
# IDs stay opaque: nothing here accepts a display name or URL as identity.


class Notebook(BaseModel):
    notebook_id: str
    name: str
    description: Optional[str] = None
    status: str
    default_vault_id: Optional[str] = None
    default_note_dir: Optional[str] = None
    created_at: str
    updated_at: str
    # Phase 5: "" means the per-turn brief is disabled.
    brief: str = ""
    # List-only counts (None on single-notebook responses).
    source_count: Optional[int] = None
    note_count: Optional[int] = None
    chat_count: Optional[int] = None


class NotebookListResponse(BaseModel):
    items: list[Notebook]
    total: int


class NotebookResponse(BaseModel):
    notebook: Notebook


class NotebookCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(..., min_length=1)
    description: Optional[str] = None
    default_vault_id: Optional[str] = None
    default_note_dir: Optional[str] = None


class NotebookUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    name: Optional[str] = Field(default=None, min_length=1)
    description: Optional[str] = None
    default_vault_id: Optional[str] = None
    default_note_dir: Optional[str] = None


class NotebookSourceSummary(BaseModel):
    source_id: str
    provider_kind: str
    canonical_key: str
    normalized_url: Optional[str] = None
    title: Optional[str] = None
    language: Optional[str] = None


class NotebookRepresentationSummary(BaseModel):
    representation_id: Optional[str] = None
    kind: str
    status: str


class NotebookSourceCapabilities(BaseModel):
    search: bool = False
    fetch: bool = False
    ingest: bool = False


class NotebookSourceItem(BaseModel):
    notebook_source_id: str
    source: NotebookSourceSummary
    representation: Optional[NotebookRepresentationSummary] = None
    capabilities: NotebookSourceCapabilities = Field(
        default_factory=NotebookSourceCapabilities
    )
    context_policy: str
    added_at: str


class NotebookSourceListResponse(BaseModel):
    items: list[NotebookSourceItem]


class NotebookSourcePassage(BaseModel):
    passage_id: str
    ordinal: int
    position_label: Optional[str] = None
    text: str


class NotebookSourceContentResponse(BaseModel):
    notebook_source_id: str
    representation: Optional[NotebookRepresentationSummary] = None
    body: Optional[str] = None
    passages: list[NotebookSourcePassage] = Field(default_factory=list)


class NotebookSourceMembership(BaseModel):
    notebook_source_id: str
    notebook_id: str
    source_id: str
    display_order: int
    context_policy: str
    added_at: str
    removed_at: Optional[str] = None


class NotebookSourceResponse(BaseModel):
    notebook_source: NotebookSourceMembership


class NotebookSourceCandidate(BaseModel):
    # Extra fields are ignored: a manual source may arrive with UI-only
    # metadata and that must not turn registration into a 422.
    model_config = {"extra": "ignore"}
    provider_kind: str
    # ``manual`` sources may omit the key (or send an empty string); the
    # service derives it from the normalized URL or another input string.
    canonical_key: Optional[str] = None
    normalized_url: Optional[str] = None
    title: Optional[str] = None
    language: Optional[str] = None
    excerpt: Optional[str] = None
    position_label: Optional[str] = None
    #: Phase 5: an already-indexed passage this result refers to, when known.
    passage_id: Optional[str] = None


class NotebookSourceRegisterRequest(BaseModel):
    model_config = {"extra": "forbid"}
    candidate: NotebookSourceCandidate
    context_policy: Literal["manual", "retrievable"] = "retrievable"


class NotebookSourceRegisterResponse(BaseModel):
    source: NotebookSourceSummary
    representation: Optional[NotebookRepresentationSummary] = None
    notebook_source: NotebookSourceMembership


class NotebookPastedTextRequest(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = None
    text: str
    context_policy: Literal["manual", "retrievable"] = "retrievable"


class NotebookWebExtractSourceRequest(BaseModel):
    model_config = {"extra": "forbid"}
    url: str = Field(..., min_length=1)
    title: Optional[str] = None
    context_policy: Literal["manual", "retrievable"] = "retrievable"


class NotebookSourcePolicyRequest(BaseModel):
    model_config = {"extra": "forbid"}
    context_policy: Literal["manual", "retrievable", "pinned"]


class NotebookBriefRequest(BaseModel):
    """Per-turn Notebook brief. ``""`` clears it."""

    model_config = {"extra": "forbid"}
    brief: str


class NotebookPinnedPassage(BaseModel):
    """A pinned passage as the detail screen shows it (text is a preview)."""

    passage_id: str
    source_id: Optional[str] = None
    source_title: Optional[str] = None
    position_label: Optional[str] = None
    text: str
    added_at: Optional[str] = None


class NotebookPinRequest(BaseModel):
    model_config = {"extra": "forbid"}
    passage_id: str = Field(..., min_length=1)


class NotebookPinResponse(BaseModel):
    pin: NotebookPinnedPassage


class NotebookPinRemoveResponse(BaseModel):
    model_config = {"extra": "forbid"}
    notebook_id: str
    passage_id: str
    removed: bool


class NotebookSourceCandidateListResponse(BaseModel):
    items: list[NotebookSourceCandidate]
    provider: str


class NotebookNoteItem(BaseModel):
    notebook_note_id: str
    vault_id: str
    relative_path: str
    display_name: Optional[str] = None
    context_policy: str
    added_at: str


class NotebookNoteListResponse(BaseModel):
    items: list[NotebookNoteItem]


class NotebookNoteResponse(BaseModel):
    note: NotebookNoteItem


class NotebookNoteCreateRequest(BaseModel):
    # Unknown fields are ignored on purpose: the UI may send extra note
    # metadata and the link itself must not fail on it.
    model_config = {"extra": "ignore"}
    vault_id: str = Field(..., min_length=1)
    relative_path: str = Field(..., min_length=1)
    display_name: Optional[str] = None
    # Only ``manual`` is accepted in Phase 2; anything else is a 400.
    context_policy: Optional[str] = None


class NotebookChatItem(BaseModel):
    session_id: str
    agent_id: str
    title: str
    updated_at: str


class NotebookChatListResponse(BaseModel):
    items: list[NotebookChatItem]


class NotebookChatResponse(BaseModel):
    session: NotebookChatItem


class NotebookChatCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    agent_id: str = Field(..., min_length=1)
    title: Optional[str] = None


class NotebookFetchRequest(BaseModel):
    """Queue a full-text fetch for one Source already registered here."""

    model_config = {"extra": "forbid"}
    source_id: str = Field(..., min_length=1)


class NotebookFetchEnqueueResponse(BaseModel):
    model_config = {"extra": "forbid"}
    job_id: str
    source_id: str
    state: str


class NotebookWebExtractSourceResponse(BaseModel):
    source: NotebookSourceSummary
    representation: Optional[NotebookRepresentationSummary] = None
    notebook_source: NotebookSourceMembership
    fetch_job: Optional[NotebookFetchEnqueueResponse] = None


class NotebookFetchError(BaseModel):
    code: Optional[str] = None
    message: Optional[str] = None


class NotebookFetchRepresentation(BaseModel):
    representation_id: str
    representation_kind: str
    fetch_status: str
    content_hash: Optional[str] = None
    content_rel_path: Optional[str] = None
    fetched_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    error: Optional[NotebookFetchError] = None


class NotebookFetchJobResponse(BaseModel):
    """Progress payload for one queued fetch (``representations.build_progress``)."""

    job_id: str
    source_id: str
    state: str
    in_progress: bool
    ready_representation_id: Optional[str] = None
    latest_representation: Optional[NotebookFetchRepresentation] = None
    representations: list[NotebookFetchRepresentation] = Field(default_factory=list)


class NotebookDetailResponse(BaseModel):
    notebook: Notebook
    sources: list[NotebookSourceItem]
    notes: list[NotebookNoteItem]
    chats: list[NotebookChatItem]
    pinned_passages: list[NotebookPinnedPassage] = Field(default_factory=list)


class VaultFileCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    vault_id: str = Field(..., min_length=1)
    relative_path: str = Field(..., min_length=1)
    content: str


class VaultFileWriteResponse(BaseModel):
    model_config = {"extra": "forbid"}
    vault_id: str
    relative_path: str
    bytes_written: int
    revision: str


class VaultFileSaveRequest(BaseModel):
    """Human editor save: compare-and-swap on the revision that was read.

    ``actor`` and ``bounded_operation`` are intentionally absent: this is the
    human path only, and the route fixes the actor to ``human``.
    """

    model_config = {"extra": "forbid"}
    vault_id: Optional[str] = None
    path: str = Field(..., min_length=1)
    content: str
    expected_revision: str = Field(..., min_length=1)
