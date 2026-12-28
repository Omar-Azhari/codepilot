"""Relational model. All timestamps are timezone-aware UTC (`timestamptz`).

Tenant boundary: every repository belongs to exactly one workspace, and every other
analysis row hangs off a repository (directly or through a run / pull request). API
queries always resolve the repository first and check membership of its workspace.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=new_id)


def _ts(nullable: bool = False, default: bool = True) -> Mapped[Any]:
    return mapped_column(DateTime(timezone=True), nullable=nullable, default=utcnow if default else None)


ROLES = ("viewer", "reviewer", "maintainer", "owner")
RUN_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
FINDING_STATUSES = ("open", "acknowledged", "dismissed", "resolved")
SEVERITIES = ("info", "low", "medium", "high")


# ---------------------------------------------------------------- identity & tenancy


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (Index("uq_users_email_lower", text("lower(email)"), unique=True),)


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts(default=False)
    last_seen_at: Mapped[datetime] = _ts()
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))

    user: Mapped[User] = relationship()


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = _id()
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # advisory_lookup; validated by api.schemas.WorkspaceSettings
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = _ts()


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = _ts()

    workspace: Mapped[Workspace] = relationship()
    user: Mapped[User] = relationship()

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_membership"),
        CheckConstraint(f"role IN {ROLES}", name="ck_membership_role"),
    )


class Credential(Base):
    """Encrypted provider credential. The plaintext never leaves `security.crypto`."""

    __tablename__ = "credentials"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------- repositories & snapshots


class Repository(Base):
    __tablename__ = "repositories"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)  # fixture | github
    provider_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    default_branch: Mapped[str] = mapped_column(String(200), nullable=False, default="main")
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="private")
    credential_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("credentials.id", ondelete="SET NULL"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_indexed_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    last_indexed_sha: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()

    workspace: Mapped[Workspace] = relationship()

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_repository_name"),
        CheckConstraint("provider IN ('fixture','github')", name="ck_repository_provider"),
    )


class Commit(Base):
    """A repository snapshot at one exact commit (`repository_snapshots` in the brief)."""

    __tablename__ = "commits"
    id: Mapped[uuid.UUID] = _id()
    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    branch: Mapped[str | None] = mapped_column(String(200))
    parent_sha: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    committed_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    indexed_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    tree_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (UniqueConstraint("repository_id", "sha", name="uq_commit_sha"),)


class Blob(Base):
    """Redacted text content, content-addressed per repository (never shared across tenants)."""

    __tablename__ = "blobs"
    id: Mapped[uuid.UUID] = _id()
    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    redaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("repository_id", "sha256", name="uq_blob"),)


class SnapshotFile(Base):
    __tablename__ = "files"
    id: Mapped[uuid.UUID] = _id()
    commit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("commits.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64))  # hash of the original bytes
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    language: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # indexed | skipped
    skip_reason: Mapped[str | None] = mapped_column(String(64))
    parse_status: Mapped[str] = mapped_column(String(16), nullable=False, default="not_parsed")
    parse_diagnostics: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    redaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Metadata of masked secret-looking literals (kind, line, length, HMAC digest). Never values.
    secret_matches: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    blob_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("blobs.id", ondelete="SET NULL"))

    __table_args__ = (
        UniqueConstraint("commit_id", "path", name="uq_file_path"),
        CheckConstraint("status IN ('indexed','skipped')", name="ck_file_status"),
    )


# ---------------------------------------------------------------- pull requests


class PullRequest(Base):
    __tablename__ = "pull_requests"
    id: Mapped[uuid.UUID] = _id()
    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")  # untrusted text
    author: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    base_branch: Mapped[str] = mapped_column(String(200), nullable=False)
    head_branch: Mapped[str] = mapped_column(String(200), nullable=False)
    base_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    head_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    additions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deletions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    changed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("repository_id", "number", name="uq_pull_number"),)


class DiffFile(Base):
    __tablename__ = "diff_files"
    id: Mapped[uuid.UUID] = _id()
    pull_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"))
    head_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    old_path: Mapped[str | None] = mapped_column(String(1024))
    change_type: Mapped[str] = mapped_column(String(16), nullable=False)  # added|modified|deleted
    # ok | binary | skipped | truncated | too_large
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    skip_reason: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(32))
    additions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deletions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # [{"t": "ctx|add|del|hunk", "o": old_no, "n": new_no, "s": text}]; text is redacted
    rows: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)

    __table_args__ = (UniqueConstraint("pull_request_id", "head_sha", "path", name="uq_diff_file"),)


# ---------------------------------------------------------------- jobs & runs


class Job(Base):
    """Durable queue row. Claimed with FOR UPDATE SKIP LOCKED and a lease."""

    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = _ts()
    locked_by: Mapped[str | None] = mapped_column(String(120))
    locked_until: Mapped[datetime | None] = _ts(nullable=True, default=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        Index("ix_jobs_claim", "status", "available_at"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="ck_job_status"
        ),
    )


class JobAttempt(Base):
    __tablename__ = "job_attempts"
    id: Mapped[uuid.UUID] = _id()
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str] = mapped_column(String(120), nullable=False)
    started_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    outcome: Mapped[str | None] = mapped_column(String(32))  # succeeded|retry|failed|cancelled|lost
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("job_id", "attempt_no", name="uq_job_attempt"),)


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"
    id: Mapped[uuid.UUID] = _id()
    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # branch | pull_request
    ref: Mapped[str] = mapped_column(String(200), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    pull_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(120), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    retried_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    finished_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    cancel_requested_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    stages: Mapped[list[RunStage]] = relationship(order_by="RunStage.position", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("repository_id", "number", name="uq_run_number"),
        CheckConstraint(f"status IN {RUN_STATUSES}", name="ck_run_status"),
        # At most one active run per (repo, commit, PR, config): duplicate requests collapse.
        Index(
            "uq_run_active",
            "repository_id",
            "commit_sha",
            text("coalesce(pull_request_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            "config_hash",
            unique=True,
            postgresql_where=text("status IN ('queued','running')"),
        ),
        Index("ix_runs_repo_created", "repository_id", "created_at"),
    )


class RunStage(Base):
    __tablename__ = "run_stages"
    id: Mapped[uuid.UUID] = _id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    started_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    finished_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("run_id", "name", name="uq_run_stage"),)


# ---------------------------------------------------------------- import graph


class ModuleNode(Base):
    __tablename__ = "module_nodes"
    id: Mapped[uuid.UUID] = _id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(1024), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # file | package | builtin
    path: Mapped[str | None] = mapped_column(String(1024))
    language: Mapped[str | None] = mapped_column(String(32))
    parse_status: Mapped[str | None] = mapped_column(String(16))
    limitations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    in_cycle: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (UniqueConstraint("run_id", "key", name="uq_module_node"),)


class ImportEdge(Base):
    __tablename__ = "import_edges"
    id: Mapped[uuid.UUID] = _id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("module_nodes.id", ondelete="CASCADE"))
    target_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("module_nodes.id", ondelete="CASCADE"))
    specifier: Mapped[str] = mapped_column(String(1024), nullable=False)
    resolution: Mapped[str] = mapped_column(String(16), nullable=False)  # local|external|builtin|unresolved
    import_kind: Mapped[str] = mapped_column(
        String(16), nullable=False
    )  # static|type|reexport|require|dynamic
    line: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(200))


# ---------------------------------------------------------------- findings


class Finding(Base):
    """Stable finding identity: one row per (repository, fingerprint)."""

    __tablename__ = "findings"
    id: Mapped[uuid.UUID] = _id()
    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # deterministic | heuristic
    confidence_basis: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    first_seen_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    first_seen_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    first_seen_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    # The ref whose runs may resolve this finding: the ref it was first seen on, promoted to
    # the default branch as soon as a default-branch run sees it.
    home_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    first_seen_at: Mapped[datetime] = _ts()
    last_seen_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    last_seen_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    last_seen_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    last_seen_at: Mapped[datetime] = _ts()
    resolved_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="SET NULL")
    )
    resolved_sha: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    # Status to return to if a resolved finding reappears (triage is never silently lost).
    status_before_resolution: Mapped[str | None] = mapped_column(String(16))

    __table_args__ = (
        UniqueConstraint("repository_id", "fingerprint", name="uq_finding_fingerprint"),
        CheckConstraint(f"status IN {FINDING_STATUSES}", name="ck_finding_status"),
        CheckConstraint(f"severity IN {SEVERITIES}", name="ck_finding_severity"),
        Index("ix_findings_repo_status", "repository_id", "status"),
    )


class FindingOccurrence(Base):
    __tablename__ = "finding_occurrences"
    id: Mapped[uuid.UUID] = _id()
    finding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"))
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    is_new: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    in_changed_lines: Mapped[bool | None] = mapped_column(Boolean)

    __table_args__ = (UniqueConstraint("finding_id", "run_id", name="uq_occurrence"),)


class FindingDisposition(Base):
    """Append-only triage log."""

    __tablename__ = "finding_dispositions"
    id: Mapped[uuid.UUID] = _id()
    finding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_label: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    from_status: Mapped[str] = mapped_column(String(16), nullable=False)
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("analysis_runs.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    repository_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_label: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------- dependencies & advisories


class DependencyRecord(Base):
    __tablename__ = "dependency_records"
    id: Mapped[uuid.UUID] = _id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    ecosystem: Mapped[str] = mapped_column(String(16), nullable=False)
    manifest_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    manifest_line: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(214), nullable=False)
    dependency_type: Mapped[str] = mapped_column(String(16), nullable=False)
    declared: Mapped[str] = mapped_column(String(200), nullable=False)
    resolved_version: Mapped[str | None] = mapped_column(String(64))
    lockfile_path: Mapped[str | None] = mapped_column(String(1024))
    # resolved | drift | missing_in_lock | no_lockfile | unparseable_range
    resolution_status: Mapped[str] = mapped_column(String(24), nullable=False)
    # unknown | none_reported | affected
    advisory_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    advisory_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    advisory_source: Mapped[str | None] = mapped_column(String(32))
    advisory_fetched_at: Mapped[datetime | None] = _ts(nullable=True, default=False)
    advisory_note: Mapped[str | None] = mapped_column(String(300))


class AdvisorySnapshot(Base):
    __tablename__ = "advisory_snapshots"
    id: Mapped[uuid.UUID] = _id()
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    ecosystem: Mapped[str] = mapped_column(String(16), nullable=False)
    package: Mapped[str] = mapped_column(String(214), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    advisory_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    fetched_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("source", "ecosystem", "package", "version", name="uq_advisory"),)


# ---------------------------------------------------------------- summaries


class Summary(Base):
    __tablename__ = "summaries"
    id: Mapped[uuid.UUID] = _id()
    pull_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    paragraphs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    rejected_claims: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()


class SummaryCitation(Base):
    __tablename__ = "summary_citations"
    id: Mapped[uuid.UUID] = _id()
    summary_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("summaries.id", ondelete="CASCADE"), index=True)
    paragraph_index: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(16), nullable=False)  # finding | file | stat
    path: Mapped[str | None] = mapped_column(String(1024))
    line: Mapped[int | None] = mapped_column(Integer)


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    id: Mapped[uuid.UUID] = _id()
    delivery_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    event: Mapped[str] = mapped_column(String(64), nullable=False)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("repositories.id", ondelete="SET NULL")
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime] = _ts()
