"""Model -> response-schema conversion shared by the routers."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from codepilot.api import schemas as s
from codepilot.models import AnalysisRun, Commit, Finding, PullRequest, Repository, User, Workspace


def run_out(db: Session, run: AnalysisRun) -> s.RunOut:
    pr_number = (
        db.scalar(select(PullRequest.number).where(PullRequest.id == run.pull_request_id))
        if run.pull_request_id
        else None
    )
    requester = (
        db.scalar(select(User.display_name).where(User.id == run.requested_by)) if run.requested_by else None
    )
    duration = None
    if run.started_at and run.finished_at:
        duration = int((run.finished_at - run.started_at).total_seconds() * 1000)
    return s.RunOut(
        id=run.id,
        number=run.number,
        kind=run.kind,  # type: ignore[arg-type]  # validated by pydantic
        ref=run.ref,
        commit_sha=run.commit_sha,
        pull_request_number=pr_number,
        status=run.status,  # type: ignore[arg-type]  # validated by pydantic
        trigger=run.trigger,
        requested_by_name=requester or ("seed data" if run.trigger == "seed" else None),
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_ms=duration,
        error_code=run.error_code,
        error_message=run.error_message,
        stats=run.stats or {},
        analyzer_version=run.analyzer_version,
        retried_from_id=run.retried_from_id,
        cancel_requested=run.cancel_requested_at is not None,
    )


def repo_brief(db: Session, repo: Repository) -> s.RepositoryBrief:
    open_findings = (
        db.scalar(
            select(func.count(Finding.id)).where(
                Finding.repository_id == repo.id,
                Finding.status.in_(("open", "acknowledged")),
                Finding.home_ref == repo.default_branch,
            )
        )
        or 0
    )
    open_prs = (
        db.scalar(
            select(func.count(PullRequest.id)).where(
                PullRequest.repository_id == repo.id, PullRequest.state == "open"
            )
        )
        or 0
    )
    return s.RepositoryBrief(
        id=repo.id,
        name=repo.name,
        provider=repo.provider,  # type: ignore[arg-type]  # validated by pydantic
        provider_ref=repo.provider_ref,
        description=repo.description,
        default_branch=repo.default_branch,
        visibility=repo.visibility,
        synthetic=repo.synthetic,
        last_indexed_at=repo.last_indexed_at,
        last_indexed_sha=repo.last_indexed_sha,
        open_findings=open_findings,
        open_pull_requests=open_prs,
    )


def freshness(db: Session, repo: Repository) -> s.Freshness:
    head = db.scalars(
        select(Commit)
        .where(Commit.repository_id == repo.id, Commit.branch == repo.default_branch)
        .order_by(Commit.committed_at.desc().nulls_last())
    ).first()
    active = db.scalar(
        select(func.count(AnalysisRun.id)).where(
            AnalysisRun.repository_id == repo.id,
            AnalysisRun.ref == repo.default_branch,
            AnalysisRun.status.in_(("queued", "running")),
        )
    )
    last = db.scalars(
        select(AnalysisRun)
        .where(
            AnalysisRun.repository_id == repo.id,
            AnalysisRun.ref == repo.default_branch,
            AnalysisRun.status == "completed",
        )
        .order_by(AnalysisRun.finished_at.desc())
    ).first()
    head_sha = head.sha if head else None
    if active:
        return s.Freshness(
            state="analysing",
            head_sha=head_sha,
            analysed_sha=repo.last_indexed_sha,
            commits_behind=None,
            last_run_at=last.finished_at if last else None,
            message="An analysis of the default branch is in progress.",
        )
    if not repo.last_indexed_sha:
        return s.Freshness(
            state="never_analysed",
            head_sha=head_sha,
            analysed_sha=None,
            commits_behind=None,
            last_run_at=None,
            message=f"{repo.default_branch} has not been analysed yet.",
        )
    behind = 0
    if head_sha and head_sha != repo.last_indexed_sha:
        analysed = db.scalar(
            select(Commit).where(Commit.repository_id == repo.id, Commit.sha == repo.last_indexed_sha)
        )
        cutoff = analysed.committed_at if analysed else None
        q = select(func.count(Commit.id)).where(
            Commit.repository_id == repo.id, Commit.branch == repo.default_branch
        )
        if cutoff is not None:
            q = q.where(Commit.committed_at > cutoff)
        behind = db.scalar(q) or 0
    if behind == 0:
        return s.Freshness(
            state="current",
            head_sha=head_sha,
            analysed_sha=repo.last_indexed_sha,
            commits_behind=0,
            last_run_at=last.finished_at if last else None,
            message=f"Latest {repo.default_branch} commit is analysed.",
        )
    return s.Freshness(
        state="stale",
        head_sha=head_sha,
        analysed_sha=repo.last_indexed_sha,
        commits_behind=behind,
        last_run_at=last.finished_at if last else None,
        message=f"{repo.default_branch} has {behind} newer {'commit' if behind == 1 else 'commits'} than the last analysis.",
    )


def repo_detail(db: Session, repo: Repository, role: str) -> s.RepositoryDetail:
    brief = repo_brief(db, repo)
    ws = db.get(Workspace, repo.workspace_id)
    assert ws is not None
    branches: dict[str, str] = {}
    for c in db.scalars(
        select(Commit)
        .where(Commit.repository_id == repo.id)
        .order_by(Commit.committed_at.asc().nulls_first())
    ):
        if c.branch:
            branches[c.branch] = c.sha
    return s.RepositoryDetail(
        **brief.model_dump(),
        workspace_id=ws.id,
        workspace_slug=ws.slug,
        role=role,  # type: ignore[arg-type]
        branches=branches,
        freshness=freshness(db, repo),
    )


def finding_out(f: Finding) -> s.FindingOut:
    return s.FindingOut.model_validate(f)
