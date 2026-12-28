"""Creating, cancelling and retrying analysis runs."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from codepilot.analysis.config import ANALYZER_VERSION, AnalysisConfig
from codepilot.analysis.parser_bridge import parser_version
from codepilot.models import AnalysisRun, Commit, PullRequest, Repository, User, utcnow
from codepilot.services.audit import record_audit
from codepilot.worker import queue


class RunRequestError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class RunRequestResult:
    run: AnalysisRun
    deduplicated: bool


def repository_config(repo: Repository) -> AnalysisConfig:
    return AnalysisConfig(**(repo.settings or {}).get("analysis", {}))


def _active_duplicate(
    db: Session, repo_id: uuid.UUID, sha: str, pr_id: uuid.UUID | None, config_hash: str
) -> AnalysisRun | None:
    q = select(AnalysisRun).where(
        AnalysisRun.repository_id == repo_id,
        AnalysisRun.commit_sha == sha,
        AnalysisRun.config_hash == config_hash,
        AnalysisRun.status.in_(("queued", "running")),
    )
    q = (
        q.where(AnalysisRun.pull_request_id.is_(None))
        if pr_id is None
        else q.where(AnalysisRun.pull_request_id == pr_id)
    )
    return db.scalars(q).first()


def resolve_target(
    db: Session, repo: Repository, commit: str | None, pull_number: int | None
) -> tuple[str, str, PullRequest | None]:
    """Return (sha, ref, pull_request) for a run request. Only known commits are accepted."""
    if pull_number is not None:
        pr = db.scalar(
            select(PullRequest).where(PullRequest.repository_id == repo.id, PullRequest.number == pull_number)
        )
        if pr is None:
            raise RunRequestError(
                "pull_request_not_found", f"Pull request #{pull_number} is not known for this repository."
            )
        return pr.head_sha, pr.head_branch, pr
    target = commit or repo.default_branch
    row = db.scalar(select(Commit).where(Commit.repository_id == repo.id, Commit.sha == target))
    if row is None and len(target) >= 7:
        matches = db.scalars(
            select(Commit).where(Commit.repository_id == repo.id, Commit.sha.startswith(target))
        ).all()
        if len(matches) > 1:
            raise RunRequestError("ambiguous_commit", "That short SHA matches more than one commit.")
        row = matches[0] if matches else None
    if row is None:
        # a branch name: newest known commit on it
        row = db.scalars(
            select(Commit)
            .where(Commit.repository_id == repo.id, Commit.branch == target)
            .order_by(Commit.committed_at.desc())
        ).first()
    if row is None:
        raise RunRequestError(
            "commit_not_found", "Unknown commit or branch. Sync the repository or pick a listed commit."
        )
    return row.sha, row.branch or repo.default_branch, None


def request_run(
    db: Session,
    repo: Repository,
    *,
    commit: str | None,
    pull_number: int | None,
    actor: User | None,
    trigger: str = "manual",
    retried_from: AnalysisRun | None = None,
    request_id: str | None = None,
) -> RunRequestResult:
    sha, ref, pr = resolve_target(db, repo, commit, pull_number)
    config = repository_config(repo)
    config_hash = config.digest()
    existing = _active_duplicate(db, repo.id, sha, pr.id if pr else None, config_hash)
    if existing:
        return RunRequestResult(existing, True)

    db.execute(select(Repository.id).where(Repository.id == repo.id).with_for_update())  # serialise numbering
    number = (
        db.scalar(select(func.max(AnalysisRun.number)).where(AnalysisRun.repository_id == repo.id)) or 0
    ) + 1
    run = AnalysisRun(
        repository_id=repo.id,
        number=number,
        kind="pull_request" if pr else "branch",
        ref=ref,
        commit_sha=sha,
        pull_request_id=pr.id if pr else None,
        status="queued",
        trigger=trigger,
        requested_by=actor.id if actor else None,
        config=config.model_dump(),
        config_hash=config_hash,
        analyzer_version=f"{ANALYZER_VERSION} {parser_version()}",
        retried_from_id=retried_from.id if retried_from else None,
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:
        dup = _active_duplicate(db, repo.id, sha, pr.id if pr else None, config_hash)
        if dup:
            return RunRequestResult(dup, True)
        raise
    job = queue.enqueue(db, "analysis", {"run_id": str(run.id)})
    run.job_id = job.id
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=actor,
        action="run.requested",
        target_type="analysis_run",
        target_id=str(run.id),
        detail={
            "number": number,
            "commit": sha,
            "ref": ref,
            "pull_request": pr.number if pr else None,
            "trigger": trigger,
        },
        request_id=request_id,
    )
    db.flush()
    return RunRequestResult(run, False)


def cancel_run(db: Session, run: AnalysisRun, actor: User, request_id: str | None = None) -> AnalysisRun:
    if run.status not in ("queued", "running"):
        raise RunRequestError("not_cancellable", f"A {run.status} run cannot be cancelled.")
    run.cancel_requested_at = utcnow()
    if run.status == "queued":
        run.status = "cancelled"
        run.finished_at = utcnow()
        if run.job_id:
            from codepilot.models import Job

            job = db.get(Job, run.job_id)
            if job is not None and job.status == "queued":
                job.status = "cancelled"
    repo = db.get(Repository, run.repository_id)
    assert repo is not None
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=actor,
        action="run.cancel_requested",
        target_type="analysis_run",
        target_id=str(run.id),
        detail={"number": run.number},
        request_id=request_id,
    )
    return run


def retry_run(db: Session, run: AnalysisRun, actor: User, request_id: str | None = None) -> RunRequestResult:
    if run.status not in ("failed", "cancelled"):
        raise RunRequestError(
            "not_retryable", "Only failed or cancelled runs can be retried; use Re-run for completed runs."
        )
    repo = db.get(Repository, run.repository_id)
    assert repo is not None
    pr_number = None
    if run.pull_request_id:
        pr = db.get(PullRequest, run.pull_request_id)
        pr_number = pr.number if pr else None
    return request_run(
        db,
        repo,
        commit=run.commit_sha if pr_number is None else None,
        pull_number=pr_number,
        actor=actor,
        trigger="retry",
        retried_from=run,
        request_id=request_id,
    )
