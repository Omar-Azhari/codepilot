"""Snapshot ingestion: tree listing -> filtered, bounded, masked file set.

A snapshot is indexed once per (repository, commit) and is immutable afterwards. Later
runs on the same commit reuse it. What is persisted:

  * `files`: path, size, hash of the original bytes, language, status/skip reason,
    secret-match metadata (no values)
  * `blobs`: masked text of indexed files only, deduplicated within one repository

Nothing from a skipped file is persisted beyond its path, size and skip reason.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from codepilot.config import Settings
from codepilot.ingest.filters import classify_content, classify_path
from codepilot.ingest.paths import UnsafePathError, normalize_repo_path
from codepilot.ingest.providers.base import CommitInfo, ProviderLimitExceeded, SnapshotProvider
from codepilot.ingest.secrets import scan_and_mask
from codepilot.models import Blob, Commit, Repository, SnapshotFile, utcnow

LOCKFILE_NAMES = {"package-lock.json", "npm-shrinkwrap.json"}


@dataclass
class FileData:
    path: str
    status: str
    skip_reason: str | None
    language: str | None
    parseable: bool
    size: int
    line_count: int = 0
    text: str | None = None  # masked text, only for indexed files
    secrets: list[dict[str, Any]] = field(default_factory=list)
    sha256: str | None = None  # hash of the original bytes


@dataclass
class Snapshot:
    commit_id: Any
    sha: str
    files: dict[str, FileData]
    tree_truncated: bool
    reused: bool

    def indexed(self) -> dict[str, FileData]:
        return {p: f for p, f in self.files.items() if f.status == "indexed"}

    def skip_counts(self) -> dict[str, int]:
        return dict(Counter(f.skip_reason or "unknown" for f in self.files.values() if f.status == "skipped"))


def _limit_for(path: str, settings: Settings) -> int:
    name = path.rsplit("/", 1)[-1]
    return (
        max(settings.max_file_bytes * 4, 1024 * 1024) if name in LOCKFILE_NAMES else settings.max_file_bytes
    )


def _load_existing(db: Session, commit: Commit) -> Snapshot:
    rows = db.execute(
        select(SnapshotFile, Blob.content)
        .outerjoin(Blob, Blob.id == SnapshotFile.blob_id)
        .where(SnapshotFile.commit_id == commit.id)
    ).all()
    files: dict[str, FileData] = {}
    for f, content in rows:
        files[f.path] = FileData(
            path=f.path,
            status=f.status,
            skip_reason=f.skip_reason,
            language=f.language,
            parseable=f.status == "indexed" and f.parse_status != "not_applicable",
            size=f.size_bytes,
            line_count=f.line_count,
            text=content,
            secrets=list(f.secret_matches or []),
            sha256=f.sha256,
        )
    return Snapshot(commit.id, commit.sha, dict(sorted(files.items())), commit.tree_truncated, reused=True)


def ingest_snapshot(
    db: Session,
    repo: Repository,
    provider: SnapshotProvider,
    info: CommitInfo,
    settings: Settings,
    checkpoint: Callable[[], None],
) -> Snapshot:
    """Index `info.sha` for `repo` (or reuse an existing index). Caller commits."""
    db.execute(
        pg_insert(Commit)
        .values(
            repository_id=repo.id,
            sha=info.sha,
            branch=info.branch,
            parent_sha=info.parent_sha,
            message=info.message[:2000],
            author_name=info.author[:120],
            committed_at=info.committed_at,
        )
        .on_conflict_do_nothing(constraint="uq_commit_sha")
    )
    # Row lock serialises concurrent runs indexing the same commit.
    commit = db.scalars(
        select(Commit).where(Commit.repository_id == repo.id, Commit.sha == info.sha).with_for_update()
    ).one()
    if commit.indexed_at is not None:
        return _load_existing(db, commit)

    entries, truncated = provider.list_tree(info.sha)
    files: dict[str, FileData] = {}
    total_bytes = 0
    indexed_count = 0
    for entry in sorted(entries, key=lambda e: e.path):
        checkpoint()
        path = entry.path
        try:
            normalize_repo_path(path)
        except UnsafePathError:
            files[path[:1024]] = FileData(path[:1024], "skipped", "unsafe_path", None, False, entry.size)
            continue
        if entry.kind == "symlink":
            files[path] = FileData(path, "skipped", "symlink", None, False, entry.size)
            continue
        if entry.kind == "submodule":
            files[path] = FileData(path, "skipped", "submodule", None, False, 0)
            continue
        cls = classify_path(path)
        if not cls.allowed:
            files[path] = FileData(path, "skipped", cls.reason, cls.language, False, entry.size)
            continue
        limit = _limit_for(path, settings)
        if entry.size > limit:
            reason = "lockfile_too_large" if path.rsplit("/", 1)[-1] in LOCKFILE_NAMES else "too_large"
            files[path] = FileData(path, "skipped", reason, cls.language, cls.parseable, entry.size)
            continue
        if indexed_count >= settings.max_files:
            files[path] = FileData(path, "skipped", "file_limit", cls.language, cls.parseable, entry.size)
            continue
        if total_bytes + entry.size > settings.max_total_bytes:
            files[path] = FileData(path, "skipped", "byte_budget", cls.language, cls.parseable, entry.size)
            continue
        try:
            data = provider.read_file(info.sha, entry, limit)
        except ProviderLimitExceeded:
            files[path] = FileData(path, "skipped", "too_large", cls.language, cls.parseable, entry.size)
            continue
        text, content_reason = classify_content(path, data)
        if text is None:
            files[path] = FileData(path, "skipped", content_reason, cls.language, cls.parseable, len(data))
            continue
        masked, matches = scan_and_mask(text)
        total_bytes += len(data)
        indexed_count += 1
        files[path] = FileData(
            path,
            "indexed",
            None,
            cls.language,
            cls.parseable,
            len(data),
            line_count=len(masked.splitlines()),
            text=masked,
            secrets=[asdict(m) for m in matches],
            sha256=hashlib.sha256(data).hexdigest(),
        )

    for f in files.values():
        blob_id = None
        if f.status == "indexed" and f.text is not None:
            digest = hashlib.sha256(f.text.encode("utf-8")).hexdigest()
            db.execute(
                pg_insert(Blob)
                .values(repository_id=repo.id, sha256=digest, content=f.text, redaction_count=len(f.secrets))
                .on_conflict_do_nothing(constraint="uq_blob")
            )
            blob_id = db.scalar(select(Blob.id).where(Blob.repository_id == repo.id, Blob.sha256 == digest))
        db.add(
            SnapshotFile(
                commit_id=commit.id,
                path=f.path,
                sha256=f.sha256,
                size_bytes=f.size,
                line_count=f.line_count,
                language=f.language,
                status=f.status,
                skip_reason=f.skip_reason,
                parse_status="pending" if (f.status == "indexed" and f.parseable) else "not_applicable",
                redaction_count=len(f.secrets),
                secret_matches=f.secrets,
                blob_id=blob_id,
            )
        )
    commit.indexed_at = utcnow()
    commit.tree_truncated = truncated
    commit.file_count = len(files)
    db.flush()
    return Snapshot(commit.id, commit.sha, dict(sorted(files.items())), truncated, reused=False)
