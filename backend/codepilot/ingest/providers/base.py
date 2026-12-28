"""Provider interface. A provider turns (repository, commit) into an immutable snapshot.

Providers are read-only by construction: the interface has no write operations, so no
provider implementation can post comments, push commits or change repository settings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol


class ProviderError(Exception):
    """Base for provider failures. `transient` errors are retried with backoff."""

    code = "provider_error"
    transient = False

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"
    transient = True


class ProviderRateLimited(ProviderError):
    code = "provider_rate_limited"
    transient = True


class ProviderAuthError(ProviderError):
    code = "provider_auth"


class ProviderNotFound(ProviderError):
    code = "provider_not_found"


class ProviderLimitExceeded(ProviderError):
    code = "provider_limit"


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    parent_sha: str | None
    message: str
    author: str
    committed_at: datetime | None
    branch: str | None = None


@dataclass(frozen=True)
class TreeEntry:
    path: str
    size: int
    kind: Literal["file", "symlink", "submodule"] = "file"
    blob_sha: str | None = None


@dataclass(frozen=True)
class PullInfo:
    number: int
    title: str
    body: str
    author: str
    state: str
    base_branch: str
    head_branch: str
    base_sha: str
    head_sha: str
    created_at: datetime | None


@dataclass(frozen=True)
class ChangedFile:
    path: str
    old_path: str | None
    change_type: Literal["added", "modified", "deleted", "renamed"]
    # Provider-supplied unified patch, if the provider computes diffs (GitHub). Fixture
    # mode leaves this None and the diff is computed from the two snapshots.
    patch: str | None = None
    patch_omitted: bool = False


@dataclass
class RepoMetadata:
    name: str
    description: str | None
    default_branch: str
    visibility: str
    branches: dict[str, str] = field(default_factory=dict)


class SnapshotProvider(Protocol):
    name: str

    def metadata(self) -> RepoMetadata: ...

    def resolve(self, ref_or_sha: str) -> CommitInfo: ...

    def list_commits(self, limit: int = 30) -> list[CommitInfo]: ...

    def list_tree(self, sha: str) -> tuple[list[TreeEntry], bool]: ...

    def read_file(self, sha: str, entry: TreeEntry, max_bytes: int) -> bytes: ...

    def list_pulls(self) -> list[PullInfo]: ...

    def changed_files(self, pull: PullInfo, max_files: int) -> tuple[list[ChangedFile], bool]: ...
