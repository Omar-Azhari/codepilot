"""Typed API contract. The OpenAPI document generated from these models is the source
for the frontend's TypeScript types (frontend/src/lib/api-types.ts)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

T = TypeVar("T")

Role = Literal["viewer", "reviewer", "maintainer", "owner"]
Severity = Literal["info", "low", "medium", "high"]
FindingStatus = Literal["open", "acknowledged", "dismissed", "resolved"]
RunStatus = Literal["queued", "running", "completed", "failed", "cancelled"]


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(Model, Generic[T]):
    items: list[T]
    page: int
    page_size: int
    total: int


# ---------------------------------------------------------------- auth


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class UserOut(Model):
    id: uuid.UUID
    email: str
    display_name: str


class MembershipOut(Model):
    workspace_id: uuid.UUID
    workspace_slug: str
    workspace_name: str
    role: Role


class MeOut(Model):
    user: UserOut
    csrf_token: str
    memberships: list[MembershipOut]


# ---------------------------------------------------------------- workspaces & repos


class RepositoryBrief(Model):
    id: uuid.UUID
    name: str
    provider: Literal["fixture", "github"]
    provider_ref: str
    description: str | None
    default_branch: str
    visibility: str
    synthetic: bool
    last_indexed_at: datetime | None
    last_indexed_sha: str | None
    open_findings: int = 0
    open_pull_requests: int = 0


class WorkspaceOut(Model):
    id: uuid.UUID
    slug: str
    name: str
    synthetic: bool
    role: Role
    repositories: list[RepositoryBrief]


class MemberOut(Model):
    display_name: str
    email: str | None
    role: Role


class CredentialOut(Model):
    id: uuid.UUID
    provider: str
    label: str
    last4: str
    created_at: datetime


class WorkspaceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    advisory_lookup: bool = False


class WorkspaceDetail(Model):
    id: uuid.UUID
    slug: str
    name: str
    synthetic: bool
    role: Role
    settings: WorkspaceSettings
    members: list[MemberOut]


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["github"] = "github"
    label: str = Field(min_length=1, max_length=120)
    token: str = Field(min_length=20, max_length=255)
    verify: bool = True


class RepositoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["github"] = "github"
    repo: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
    credential_id: uuid.UUID | None = None


class CommitOut(Model):
    sha: str
    branch: str | None
    message: str
    author_name: str
    committed_at: datetime | None
    indexed_at: datetime | None
    analysed: bool = False


class Freshness(Model):
    state: Literal["never_analysed", "current", "stale", "analysing"]
    head_sha: str | None
    analysed_sha: str | None
    commits_behind: int | None
    last_run_at: datetime | None
    message: str


class RepositoryDetail(RepositoryBrief):
    workspace_id: uuid.UUID
    workspace_slug: str
    role: Role
    branches: dict[str, str]
    freshness: Freshness


class AnalysisSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disabled_rules: list[str] = Field(default_factory=list)
    complexity_threshold: int = Field(default=10, ge=5, le=50)
    exclude_paths: list[str] = Field(default_factory=list, max_length=20)


class RuleOut(Model):
    id: str
    version: int
    title: str
    category: str
    default_severity: Severity
    source: Literal["deterministic", "heuristic"]
    rationale: str
    confidence_basis: str
    scope: str
    enabled: bool


class RepositorySettingsOut(Model):
    analysis: AnalysisSettings
    rules: list[RuleOut]
    limits: dict[str, int | float]


# ---------------------------------------------------------------- runs


class StageOut(Model):
    name: str
    position: int
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    detail: dict[str, Any]
    error: str | None


class AttemptOut(Model):
    attempt_no: int
    worker_id: str
    started_at: datetime
    finished_at: datetime | None
    outcome: str | None
    error: str | None


class RunOut(Model):
    id: uuid.UUID
    number: int
    kind: Literal["branch", "pull_request"]
    ref: str
    commit_sha: str
    pull_request_number: int | None = None
    status: RunStatus
    trigger: str
    requested_by_name: str | None = None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None = None
    error_code: str | None
    error_message: str | None
    stats: dict[str, Any]
    analyzer_version: str
    retried_from_id: uuid.UUID | None
    cancel_requested: bool = False


class RunDetail(RunOut):
    config: dict[str, Any]
    config_hash: str
    stages: list[StageOut]
    attempts: list[AttemptOut]


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commit: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9._/-]+$")
    pull_number: int | None = Field(default=None, ge=1, le=10_000_000)


class RunCreated(Model):
    run: RunOut
    deduplicated: bool


# ---------------------------------------------------------------- pull requests


class PullOut(Model):
    id: uuid.UUID
    number: int
    title: str
    author: str
    state: str
    base_branch: str
    head_branch: str
    base_sha: str
    head_sha: str
    additions: int
    deletions: int
    changed_files: int
    created_at: datetime
    analysis_status: Literal[
        "not_analysed", "queued", "running", "completed", "failed", "cancelled", "outdated"
    ]
    latest_run_id: uuid.UUID | None
    findings_in_changes: int | None
    findings_total: int | None


class SummaryParagraph(Model):
    text: str
    citations: list[str]


class EvidenceRef(Model):
    id: str
    type: str
    path: str | None
    line: int | None
    label: str
    finding_id: str | None = None
    diff_file_id: str | None = None


class SummaryOut(Model):
    id: uuid.UUID
    created_at: datetime
    paragraphs: list[SummaryParagraph]
    rejected_claims: list[dict[str, Any]]
    evidence: list[EvidenceRef]


class PullDetail(PullOut):
    body: str
    summary: SummaryOut | None
    run: RunOut | None


class DiffFileOut(Model):
    id: uuid.UUID
    path: str
    old_path: str | None
    change_type: str
    status: Literal["ok", "binary", "skipped", "truncated", "too_large"]
    skip_reason: str | None
    language: str | None
    additions: int
    deletions: int
    total_rows: int
    analysed: bool
    finding_count: int = 0


class DiffRow(Model):
    t: Literal["hunk", "ctx", "add", "del"]
    o: int | None
    n: int | None
    s: str


class OccurrenceOut(Model):
    finding_id: uuid.UUID
    rule_id: str
    title: str
    severity: Severity
    category: str
    source: str
    status: FindingStatus
    path: str
    start_line: int
    end_line: int
    message: str
    is_new: bool
    in_changed_lines: bool | None


class DiffFileDetail(DiffFileOut):
    rows: list[DiffRow]
    rows_shown: int
    findings: list[OccurrenceOut]


# ---------------------------------------------------------------- findings


class FindingOut(Model):
    id: uuid.UUID
    fingerprint: str
    rule_id: str
    title: str
    category: str
    severity: Severity
    source: Literal["deterministic", "heuristic"]
    confidence_basis: str
    message: str
    path: str
    start_line: int
    end_line: int
    status: FindingStatus
    first_seen_at: datetime
    first_seen_sha: str
    first_seen_ref: str
    last_seen_at: datetime
    last_seen_sha: str
    last_seen_ref: str
    home_ref: str
    resolved_at: datetime | None
    resolved_sha: str | None


class SourceLine(Model):
    n: int
    s: str
    in_evidence: bool


class DispositionOut(Model):
    action: str
    from_status: str
    to_status: str
    reason_code: str | None
    reason: str | None
    actor_label: str
    created_at: datetime
    run_number: int | None = None


class FindingOccurrenceHistory(Model):
    run_id: uuid.UUID
    run_number: int
    ref: str
    sha: str
    path: str
    start_line: int
    is_new: bool
    created_at: datetime


class FindingDetail(FindingOut):
    evidence: dict[str, Any]
    rationale: str
    snippet: list[SourceLine]
    snippet_sha: str | None
    snippet_note: str | None
    history: list[FindingOccurrenceHistory]
    dispositions: list[DispositionOut]


DismissReason = Literal["false_positive", "accepted_risk", "test_fixture", "wont_fix", "other"]


class DispositionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["acknowledge", "dismiss", "reopen", "resolve", "undo"]
    reason_code: DismissReason | None = None
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v else v


# ---------------------------------------------------------------- graph & deps


class GraphNode(Model):
    id: uuid.UUID
    key: str
    kind: Literal["file", "package", "builtin"]
    path: str | None
    language: str | None
    parse_status: str | None
    limitations: list[dict[str, Any]]
    in_cycle: bool
    inbound: int
    outbound: int
    directory: str | None


class GraphEdge(Model):
    id: uuid.UUID
    source: uuid.UUID
    target: uuid.UUID | None
    specifier: str
    resolution: Literal["local", "external", "builtin", "unresolved"]
    import_kind: str
    line: int
    reason: str | None


class GraphOut(Model):
    run: RunOut | None
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    cycles: list[list[str]]
    notes: list[str]


class DependencyOut(Model):
    id: uuid.UUID
    ecosystem: str
    manifest_path: str
    manifest_line: int | None
    name: str
    dependency_type: str
    declared: str
    resolved_version: str | None
    lockfile_path: str | None
    resolution_status: str
    advisory_status: Literal["unknown", "none_reported", "affected"]
    advisory_ids: list[str]
    advisory_source: str | None
    advisory_fetched_at: datetime | None
    advisory_note: str | None


class DependenciesOut(Model):
    run: RunOut | None
    items: list[DependencyOut]
    advisory_source: str
    advisory_configured: bool
    transitive: int
    notes: list[str]


# ---------------------------------------------------------------- overview & system


class CountRow(Model):
    key: str
    count: int


class OverviewOut(Model):
    repository: RepositoryDetail
    latest_run: RunOut | None
    findings_by_severity: list[CountRow]
    findings_by_category: list[CountRow]
    findings_basis: str
    review_queue: list[PullOut]
    top_changed_areas: list[dict[str, Any]]
    recent_runs: list[RunOut]


class SystemStatus(Model):
    demo_mode: bool
    environment: str
    database: str
    redis: str
    parser: str
    analyzer_version: str
    github_token_configured: bool
    advisory_source: str
    limits: dict[str, int | float]


class AuditOut(Model):
    id: uuid.UUID
    actor_label: str
    action: str
    target_type: str
    target_id: str | None
    detail: dict[str, Any]
    created_at: datetime
    request_id: str | None
