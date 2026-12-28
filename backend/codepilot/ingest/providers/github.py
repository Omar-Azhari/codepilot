"""Read-only GitHub REST adapter.

Uses only GET endpoints. Credentials (a fine-grained personal access token with
"Contents: read" and "Pull requests: read", or the server-wide CODEPILOT_GITHUB_TOKEN)
are passed in by the caller and never logged. Every failure is mapped to a typed
ProviderError with a message that is safe to show in the Runs screen.
"""

from __future__ import annotations

import base64
import re
from datetime import datetime
from typing import Any, Literal

import httpx

from codepilot.ingest.providers.base import (
    ChangedFile,
    CommitInfo,
    ProviderAuthError,
    ProviderError,
    ProviderLimitExceeded,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUnavailable,
    PullInfo,
    RepoMetadata,
    TreeEntry,
)

_REPO_REF = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
MAX_PAGES = 10


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def validate_repo_ref(ref: str) -> str:
    if not _REPO_REF.match(ref) or ".." in ref:
        raise ProviderNotFound("repository must look like owner/name")
    return ref


class GitHubProvider:
    name = "github"

    def __init__(
        self,
        repo_ref: str,
        token: str | None,
        *,
        api_url: str = "https://api.github.com",
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.repo_ref = validate_repo_ref(repo_ref)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "codepilot-readonly-adapter",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(
            base_url=api_url.rstrip("/"), headers=headers, timeout=timeout, transport=transport
        )
        self._tree_cache: dict[str, dict[str, TreeEntry]] = {}

    # ------------------------------------------------------------------ HTTP

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        try:
            resp = self._client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable("GitHub did not respond in time") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"GitHub unreachable ({type(exc).__name__})") from exc
        if resp.status_code == 401:
            raise ProviderAuthError("GitHub rejected the credential (401). Check the token.")
        if resp.status_code in (403, 429):
            remaining = resp.headers.get("x-ratelimit-remaining")
            if resp.status_code == 429 or remaining == "0":
                reset = resp.headers.get("x-ratelimit-reset")
                retry_after = resp.headers.get("retry-after")
                delay = float(retry_after) if retry_after else None
                if delay is None and reset and reset.isdigit():
                    delay = max(1.0, float(reset) - datetime.now().timestamp())
                raise ProviderRateLimited("GitHub rate limit reached", retry_after=delay)
            raise ProviderAuthError("GitHub refused access (403). The token may lack read scope.")
        if resp.status_code == 404:
            raise ProviderNotFound("Not found on GitHub, or the token cannot see this repository.")
        if resp.status_code >= 500:
            raise ProviderUnavailable(f"GitHub returned {resp.status_code}")
        if resp.status_code >= 400:
            raise ProviderError(f"GitHub returned {resp.status_code}")
        return resp

    def _json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._get(path, params).json()

    def _paged(self, path: str, params: dict[str, Any], limit: int) -> list[Any]:
        items: list[Any] = []
        for page in range(1, MAX_PAGES + 1):
            batch = self._json(path, {**params, "per_page": 100, "page": page})
            items.extend(batch)
            if len(batch) < 100 or len(items) >= limit:
                break
        return items[:limit]

    # ------------------------------------------------------------------ provider API

    def metadata(self) -> RepoMetadata:
        repo = self._json(f"/repos/{self.repo_ref}")
        return RepoMetadata(
            name=repo["name"],
            description=repo.get("description"),
            default_branch=repo.get("default_branch", "main"),
            visibility="private" if repo.get("private") else "public",
        )

    def resolve(self, ref_or_sha: str) -> CommitInfo:
        if not re.match(r"^[A-Za-z0-9._/-]{1,200}$", ref_or_sha) or ".." in ref_or_sha:
            raise ProviderNotFound("invalid ref")
        c = self._json(f"/repos/{self.repo_ref}/commits/{ref_or_sha}")
        parents = c.get("parents") or []
        return CommitInfo(
            sha=c["sha"],
            parent_sha=parents[0]["sha"] if parents else None,
            message=(c.get("commit", {}).get("message") or "")[:2000],
            author=(c.get("commit", {}).get("author") or {}).get("name") or "unknown",
            committed_at=_ts((c.get("commit", {}).get("committer") or {}).get("date")),
        )

    def list_commits(self, limit: int = 30) -> list[CommitInfo]:
        out = []
        for c in self._json(f"/repos/{self.repo_ref}/commits", {"per_page": min(limit, 100)}):
            parents = c.get("parents") or []
            out.append(
                CommitInfo(
                    sha=c["sha"],
                    parent_sha=parents[0]["sha"] if parents else None,
                    message=(c["commit"].get("message") or "")[:2000],
                    author=(c["commit"].get("author") or {}).get("name") or "unknown",
                    committed_at=_ts((c["commit"].get("committer") or {}).get("date")),
                )
            )
        return out

    def list_tree(self, sha: str) -> tuple[list[TreeEntry], bool]:
        data = self._json(f"/repos/{self.repo_ref}/git/trees/{sha}", {"recursive": "1"})
        entries: dict[str, TreeEntry] = {}
        for item in data.get("tree", []):
            mode, typ = item.get("mode"), item.get("type")
            if typ == "tree":
                continue
            kind: Literal["file", "symlink", "submodule"] = "file"
            if mode == "120000":
                kind = "symlink"
            elif typ == "commit" or mode == "160000":
                kind = "submodule"
            entries[item["path"]] = TreeEntry(
                path=item["path"],
                size=int(item.get("size") or 0),
                kind=kind,
                blob_sha=item.get("sha"),
            )
        self._tree_cache[sha] = entries
        return list(entries.values()), bool(data.get("truncated"))

    def read_file(self, sha: str, entry: TreeEntry, max_bytes: int) -> bytes:
        if entry.kind != "file" or not entry.blob_sha:
            raise ProviderError("refusing to read a non-regular file")
        if entry.size > max_bytes:
            raise ProviderLimitExceeded(f"{entry.path} exceeds {max_bytes} bytes")
        blob = self._json(f"/repos/{self.repo_ref}/git/blobs/{entry.blob_sha}")
        if blob.get("encoding") != "base64":
            raise ProviderError("unexpected blob encoding")
        data = base64.b64decode(blob.get("content", ""))
        if len(data) > max_bytes:
            raise ProviderLimitExceeded(f"{entry.path} exceeds {max_bytes} bytes")
        return data

    def list_pulls(self) -> list[PullInfo]:
        pulls = []
        for p in self._json(f"/repos/{self.repo_ref}/pulls", {"state": "all", "per_page": 30}):
            pulls.append(
                PullInfo(
                    number=p["number"],
                    title=p["title"][:300],
                    body=(p.get("body") or "")[:20_000],
                    author=(p.get("user") or {}).get("login") or "unknown",
                    state="merged" if p.get("merged_at") else p["state"],
                    base_branch=p["base"]["ref"],
                    head_branch=p["head"]["ref"],
                    base_sha=p["base"]["sha"],
                    head_sha=p["head"]["sha"],
                    created_at=_ts(p.get("created_at")),
                )
            )
        return pulls

    def changed_files(self, pull: PullInfo, max_files: int) -> tuple[list[ChangedFile], bool]:
        raw = self._paged(f"/repos/{self.repo_ref}/pulls/{pull.number}/files", {}, max_files + 1)
        out: list[ChangedFile] = []
        mapping = {"added": "added", "removed": "deleted", "renamed": "renamed"}
        for f in raw[:max_files]:
            change = mapping.get(f.get("status", "modified"), "modified")
            patch = f.get("patch")
            out.append(
                ChangedFile(
                    path=f["filename"],
                    old_path=f.get("previous_filename") or (f["filename"] if change != "added" else None),
                    change_type=change,  # type: ignore[arg-type]
                    patch=patch,
                    patch_omitted=patch is None,
                )
            )
        return out, len(raw) > max_files

    def close(self) -> None:
        self._client.close()


def check_token(token: str, api_url: str, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Validate a token with GET /user. Returns non-sensitive facts only."""
    with httpx.Client(
        base_url=api_url,
        timeout=10.0,
        transport=transport,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "codepilot-readonly-adapter",
        },
    ) as client:
        try:
            resp = client.get("/user")
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"GitHub unreachable ({type(exc).__name__})") from exc
    if resp.status_code == 401:
        raise ProviderAuthError("GitHub rejected the token (401)")
    if resp.status_code >= 400:
        raise ProviderError(f"GitHub returned {resp.status_code}")
    return {"login": resp.json().get("login"), "scopes": resp.headers.get("x-oauth-scopes")}


__all__ = ["GitHubProvider", "ProviderLimitExceeded", "check_token", "validate_repo_ref"]
