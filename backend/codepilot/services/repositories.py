"""Repository metadata sync: commits and pull requests from the provider into the DB."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from codepilot.ingest.providers.factory import provider_for
from codepilot.ingest.secrets import scan_and_mask
from codepilot.models import Commit, PullRequest, Repository, utcnow


def sync_repository(db: Session, repo: Repository) -> dict[str, int]:
    provider = provider_for(db, repo)
    meta = provider.metadata()
    repo.description = meta.description
    repo.default_branch = meta.default_branch
    repo.visibility = meta.visibility
    branch_heads = {sha: name for name, sha in meta.branches.items()}
    commits = provider.list_commits(limit=50)
    for c in commits:
        db.execute(
            pg_insert(Commit)
            .values(
                repository_id=repo.id,
                sha=c.sha,
                branch=c.branch or branch_heads.get(c.sha) or meta.default_branch,
                parent_sha=c.parent_sha,
                message=c.message[:2000],
                author_name=c.author[:120],
                committed_at=c.committed_at,
            )
            .on_conflict_do_nothing(constraint="uq_commit_sha")
        )
    pulls = provider.list_pulls()
    for p in pulls:
        body, _ = scan_and_mask(p.body)  # PR bodies are untrusted text and may contain secrets too
        existing = db.scalar(
            select(PullRequest).where(PullRequest.repository_id == repo.id, PullRequest.number == p.number)
        )
        values = dict(
            title=p.title[:300],
            body=body[:20_000],
            author=p.author[:120],
            state=p.state,
            base_branch=p.base_branch,
            head_branch=p.head_branch,
            base_sha=p.base_sha,
            head_sha=p.head_sha,
        )
        if existing:
            for k, v in values.items():
                setattr(existing, k, v)
            existing.updated_at = utcnow()
        else:
            db.add(
                PullRequest(
                    repository_id=repo.id, number=p.number, created_at=p.created_at or utcnow(), **values
                )
            )
        for sha, branch in ((p.head_sha, p.head_branch),):
            db.execute(
                pg_insert(Commit)
                .values(
                    repository_id=repo.id,
                    sha=sha,
                    branch=branch,
                    message=f"Head of #{p.number}",
                    author_name=p.author[:120],
                )
                .on_conflict_do_nothing(constraint="uq_commit_sha")
            )
    db.flush()
    return {"commits": len(commits), "pull_requests": len(pulls)}
