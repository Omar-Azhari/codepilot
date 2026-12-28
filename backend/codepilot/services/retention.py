"""Retention: keep the newest N runs per repository (default 25).

Runs referenced by a finding's first/last-seen/resolved pointers are kept so finding
history stays navigable. Deleting a run cascades to its stages, graph, dependency
records, occurrences and summaries. Snapshots and blobs of commits no longer referenced
by any run or pull request are removed too.
"""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from codepilot.config import get_settings
from codepilot.models import AnalysisRun, Blob, Commit, Finding, PullRequest, Repository, SnapshotFile


def prune_runs(db: Session) -> int:
    keep = get_settings().retention_runs_per_repository
    removed = 0
    for repo in db.scalars(select(Repository)):
        runs = db.scalars(
            select(AnalysisRun)
            .where(
                AnalysisRun.repository_id == repo.id,
                AnalysisRun.status.in_(("completed", "failed", "cancelled")),
            )
            .order_by(AnalysisRun.created_at.desc())
        ).all()
        pinned = set(
            db.scalars(
                select(AnalysisRun.id).where(
                    AnalysisRun.repository_id == repo.id,
                    or_(
                        AnalysisRun.id.in_(
                            select(Finding.first_seen_run_id).where(Finding.repository_id == repo.id)
                        ),
                        AnalysisRun.id.in_(
                            select(Finding.last_seen_run_id).where(Finding.repository_id == repo.id)
                        ),
                        AnalysisRun.id.in_(
                            select(Finding.resolved_run_id).where(Finding.repository_id == repo.id)
                        ),
                    ),
                )
            )
        )
        for run in runs[keep:]:
            if run.id in pinned:
                continue
            db.delete(run)
            removed += 1
        db.flush()
        used_shas = set(
            db.scalars(select(AnalysisRun.commit_sha).where(AnalysisRun.repository_id == repo.id))
        )
        used_shas |= set(db.scalars(select(PullRequest.base_sha).where(PullRequest.repository_id == repo.id)))
        used_shas |= set(db.scalars(select(PullRequest.head_sha).where(PullRequest.repository_id == repo.id)))
        for commit in db.scalars(
            select(Commit).where(Commit.repository_id == repo.id, Commit.indexed_at.is_not(None))
        ):
            if commit.sha not in used_shas:
                db.query(SnapshotFile).filter(SnapshotFile.commit_id == commit.id).delete()
                commit.indexed_at = None
        db.flush()
        live_blobs = select(SnapshotFile.blob_id).where(SnapshotFile.blob_id.is_not(None))
        db.query(Blob).filter(Blob.repository_id == repo.id, Blob.id.not_in(live_blobs)).delete(
            synchronize_session=False
        )
    return removed
