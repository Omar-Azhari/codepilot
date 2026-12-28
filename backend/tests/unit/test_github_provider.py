"""GitHub adapter against canned API responses (httpx.MockTransport, no network)."""

from __future__ import annotations

import base64
from typing import Any

import httpx
import pytest

from codepilot.ingest.providers.base import (
    ProviderAuthError,
    ProviderLimitExceeded,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUnavailable,
    TreeEntry,
)
from codepilot.ingest.providers.github import GitHubProvider, validate_repo_ref

TOKEN = "test-token"
HEAD = "a" * 40
PARENT = "b" * 40

ROUTES: dict[str, Any] = {
    "/repos/acme/web": {
        "name": "web",
        "description": "Storefront",
        "default_branch": "trunk",
        "private": False,
    },
    f"/repos/acme/web/commits/{HEAD}": {
        "sha": HEAD,
        "parents": [{"sha": PARENT}],
        "commit": {
            "message": "Fix checkout totals",
            "author": {"name": "Jo Park"},
            "committer": {"date": "2026-11-02T10:00:00Z"},
        },
    },
    f"/repos/acme/web/git/trees/{HEAD}": {
        "truncated": False,
        "tree": [
            {"path": "src", "mode": "040000", "type": "tree", "sha": "t1"},
            {"path": "src/cart.ts", "mode": "100644", "type": "blob", "sha": "blob1", "size": 12},
            {"path": "src/link.ts", "mode": "120000", "type": "blob", "sha": "blob2", "size": 9},
            {"path": "vendor/lib", "mode": "160000", "type": "commit", "sha": "c0ffee"},
        ],
    },
    "/repos/acme/web/git/blobs/blob1": {
        "encoding": "base64",
        "content": base64.b64encode(b"export {};\n").decode(),
    },
    "/repos/acme/web/pulls": [
        {
            "number": 7,
            "title": "Round totals",
            "body": None,
            "user": {"login": "jopark"},
            "state": "closed",
            "merged_at": "2026-11-03T09:00:00Z",
            "base": {"ref": "trunk", "sha": PARENT},
            "head": {"ref": "fix/totals", "sha": HEAD},
            "created_at": "2026-11-02T11:00:00Z",
        }
    ],
    "/repos/acme/web/pulls/7/files": [
        {"filename": "src/cart.ts", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"},
        {"filename": "src/new.ts", "status": "added", "patch": "@@ -0,0 +1 @@\n+x"},
        {"filename": "assets/logo.png", "status": "added"},
        {"filename": "src/price.ts", "previous_filename": "src/cost.ts", "status": "renamed"},
    ],
}


def provider(handler=None, token: str | None = TOKEN) -> tuple[GitHubProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def default(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = ROUTES.get(request.url.path)
        return httpx.Response(200, json=body) if body is not None else httpx.Response(404, json={})

    transport = httpx.MockTransport(handler or default)
    return GitHubProvider("acme/web", token, api_url="https://api.test", transport=transport), seen


def test_reads_metadata_commit_tree_blob_and_pulls() -> None:
    gh, seen = provider()
    meta = gh.metadata()
    assert (meta.name, meta.default_branch, meta.visibility) == ("web", "trunk", "public")

    commit = gh.resolve(HEAD)
    assert commit.parent_sha == PARENT and commit.author == "Jo Park"
    assert commit.committed_at is not None and commit.committed_at.tzinfo is not None

    entries, truncated = gh.list_tree(HEAD)
    kinds = {e.path: e.kind for e in entries}
    assert kinds == {"src/cart.ts": "file", "src/link.ts": "symlink", "vendor/lib": "submodule"}
    assert truncated is False
    assert gh.read_file(HEAD, next(e for e in entries if e.path == "src/cart.ts"), 1024) == b"export {};\n"

    (pull,) = gh.list_pulls()
    assert (pull.state, pull.body, pull.head_sha) == ("merged", "", HEAD)

    files, more = gh.changed_files(pull, max_files=10)
    assert more is False
    by_path = {f.path: f for f in files}
    assert by_path["src/new.ts"].change_type == "added" and by_path["src/new.ts"].old_path is None
    assert by_path["src/price.ts"].old_path == "src/cost.ts"
    assert by_path["assets/logo.png"].patch_omitted is True

    assert all(r.method == "GET" for r in seen), "the adapter must never write"
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_changed_files_reports_when_capped() -> None:
    gh, _ = provider()
    pull = gh.list_pulls()[0]
    files, more = gh.changed_files(pull, max_files=2)
    assert len(files) == 2 and more is True


def test_refuses_non_regular_files_and_oversized_blobs() -> None:
    gh, seen = provider()
    with pytest.raises(Exception, match="non-regular"):
        gh.read_file(HEAD, TreeEntry("src/link.ts", 9, "symlink", "blob2"), 1024)
    with pytest.raises(ProviderLimitExceeded):
        gh.read_file(HEAD, TreeEntry("src/cart.ts", 5000, "file", "blob1"), 1024)
    assert seen == [], "limits are checked before any request is made"


@pytest.mark.parametrize("ref", ["acme", "acme/web/extra", "../etc", "acme/..", "acme/we b"])
def test_rejects_malformed_repository_refs(ref: str) -> None:
    with pytest.raises(ProviderNotFound):
        validate_repo_ref(ref)


def test_rejects_unsafe_commit_refs() -> None:
    gh, seen = provider()
    with pytest.raises(ProviderNotFound):
        gh.resolve("../../user")
    assert seen == []


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (401, {}, ProviderAuthError),
        (403, {"x-ratelimit-remaining": "10"}, ProviderAuthError),
        (403, {"x-ratelimit-remaining": "0", "retry-after": "30"}, ProviderRateLimited),
        (429, {"retry-after": "5"}, ProviderRateLimited),
        (404, {}, ProviderNotFound),
        (502, {}, ProviderUnavailable),
    ],
)
def test_maps_http_errors(status: int, headers: dict[str, str], error: type[Exception]) -> None:
    gh, _ = provider(lambda request: httpx.Response(status, headers=headers, json={}))
    with pytest.raises(error) as info:
        gh.metadata()
    if error is ProviderRateLimited:
        assert info.value.retry_after == float(headers["retry-after"])  # type: ignore[attr-defined]


def test_network_failure_is_unavailable_not_a_crash() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    gh, _ = provider(boom)
    with pytest.raises(ProviderUnavailable):
        gh.metadata()


def test_no_authorization_header_without_a_token() -> None:
    gh, seen = provider(token=None)
    gh.metadata()
    assert "authorization" not in seen[0].headers
