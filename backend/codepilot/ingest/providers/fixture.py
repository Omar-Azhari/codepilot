"""Local fixture provider: synthetic repositories stored as layered snapshot directories.

Layout (see fixtures/README.md):

    fixtures/repos/<key>/repo.json           commits, branches, pull requests
    fixtures/repos/<key>/layers/<layer>/...  files added or changed by that commit
    fixtures/repos/<key>/layers/<layer>/.cp-deleted   paths removed by that commit

A commit's tree is its parent's tree with its layer applied. Commit SHAs are derived from
content (tree digest + parent + message), so they are stable and change if a fixture file
changes. They look like Git SHAs but are not Git objects.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path

from codepilot.config import get_settings
from codepilot.ingest.paths import safe_join
from codepilot.ingest.providers.base import (
    ChangedFile,
    CommitInfo,
    ProviderError,
    ProviderLimitExceeded,
    ProviderNotFound,
    ProviderUnavailable,
    PullInfo,
    RepoMetadata,
    TreeEntry,
)

DELETED_MARKER = ".cp-deleted"


@dataclass(frozen=True)
class _FixtureFile:
    path: str
    layer_dir: Path
    size: int
    is_symlink: bool


def _parse_ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class FixtureProvider:
    name = "fixture"

    def __init__(self, key: str, root: Path | None = None, *, fault: str | None = None) -> None:
        if not key.replace("-", "").replace("_", "").isalnum():
            raise ProviderNotFound("invalid fixture key")
        base = (root or get_settings().fixtures_dir).resolve()
        self.root = base / key
        if not self.root.is_dir() or not self.root.resolve().is_relative_to(base):
            raise ProviderNotFound(f"fixture repository {key!r} not found")
        self.key = key
        self._fault = fault
        manifest_path = self.root / "repo.json"
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self._commits = {c["id"]: c for c in self.manifest["commits"]}
        self._tree_cache: dict[str, dict[str, _FixtureFile]] = {}

    # ------------------------------------------------------------------ tree building

    def _layer_files(self, layer: str) -> tuple[dict[str, _FixtureFile], set[str]]:
        layer_dir = (self.root / "layers" / layer).resolve()
        if not layer_dir.is_relative_to(self.root.resolve()):
            raise ProviderError("layer escapes fixture root")
        files: dict[str, _FixtureFile] = {}
        deleted: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(layer_dir, followlinks=False):
            dirnames.sort()
            rel_dir = Path(dirpath).relative_to(layer_dir).as_posix()
            for fname in sorted(filenames):
                rel = fname if rel_dir == "." else f"{rel_dir}/{fname}"
                full = Path(dirpath) / fname
                if rel == DELETED_MARKER:
                    deleted.update(
                        line.strip() for line in full.read_text("utf-8").splitlines() if line.strip()
                    )
                    continue
                st = os.lstat(full)
                files[rel] = _FixtureFile(rel, layer_dir, st.st_size, stat.S_ISLNK(st.st_mode))
            # directories that are symlinks are listed but never descended into
            for d in list(dirnames):
                if os.path.islink(Path(dirpath) / d):
                    rel = d if rel_dir == "." else f"{rel_dir}/{d}"
                    files[rel] = _FixtureFile(rel, layer_dir, 0, True)
                    dirnames.remove(d)
        return files, deleted

    def _chain(self, commit_id: str) -> list[dict]:
        chain = []
        cur: str | None = commit_id
        seen = set()
        while cur:
            if cur in seen:
                raise ProviderError("fixture commit graph has a cycle")
            seen.add(cur)
            chain.append(self._commits[cur])
            cur = self._commits[cur].get("parent")
        return list(reversed(chain))

    def _tree_for(self, commit_id: str) -> dict[str, _FixtureFile]:
        if commit_id in self._tree_cache:
            return self._tree_cache[commit_id]
        tree: dict[str, _FixtureFile] = {}
        for commit in self._chain(commit_id):
            files, deleted = self._layer_files(commit["layer"])
            for path in deleted:
                tree.pop(path, None)
            tree.update(files)
        self._tree_cache[commit_id] = dict(sorted(tree.items()))
        return self._tree_cache[commit_id]

    @cached_property
    def _sha_by_id(self) -> dict[str, str]:
        shas: dict[str, str] = {}
        for cid in self._commits:
            self._sha(cid, shas)
        return shas

    def _sha(self, cid: str, memo: dict[str, str]) -> str:
        if cid in memo:
            return memo[cid]
        commit = self._commits[cid]
        parent = commit.get("parent")
        parent_sha = self._sha(parent, memo) if parent else ""
        h = hashlib.sha1(usedforsecurity=False)
        h.update(f"parent {parent_sha}\nmessage {commit['message']}\n".encode())
        for path, f in self._tree_for(cid).items():
            content = b"" if f.is_symlink else (f.layer_dir / path).read_bytes()
            h.update(path.encode() + b"\0" + hashlib.sha256(content).hexdigest().encode() + b"\n")
        memo[cid] = h.hexdigest()
        return memo[cid]

    def _id_for_sha(self, sha: str) -> str:
        for cid, s in self._sha_by_id.items():
            if s == sha:
                return cid
        raise ProviderNotFound(f"commit {sha[:12]} not found in fixture {self.key}")

    def _info(self, cid: str) -> CommitInfo:
        c = self._commits[cid]
        parent = c.get("parent")
        return CommitInfo(
            sha=self._sha_by_id[cid],
            parent_sha=self._sha_by_id[parent] if parent else None,
            message=c["message"],
            author=c["author"],
            committed_at=_parse_ts(c.get("date")),
            branch=c.get("branch"),
        )

    def _maybe_fault(self) -> None:
        if self._fault == "provider_unavailable":
            raise ProviderUnavailable("fixture adapter fault injection: provider unavailable")

    # ------------------------------------------------------------------ provider API

    def metadata(self) -> RepoMetadata:
        m = self.manifest
        return RepoMetadata(
            name=m["name"],
            description=m.get("description"),
            default_branch=m.get("default_branch", "main"),
            visibility=m.get("visibility", "private"),
            branches={b: self._sha_by_id[cid] for b, cid in m.get("branches", {}).items()},
        )

    def resolve(self, ref_or_sha: str) -> CommitInfo:
        self._maybe_fault()
        branches = self.manifest.get("branches", {})
        if ref_or_sha in branches:
            return self._info(branches[ref_or_sha])
        if ref_or_sha in self._commits:
            return self._info(ref_or_sha)
        return self._info(self._id_for_sha(ref_or_sha))

    def list_commits(self, limit: int = 30) -> list[CommitInfo]:
        infos = [self._info(cid) for cid in self._commits]
        infos.sort(key=lambda c: c.committed_at or datetime.min, reverse=True)
        return infos[:limit]

    def list_tree(self, sha: str) -> tuple[list[TreeEntry], bool]:
        self._maybe_fault()
        cid = self._id_for_sha(sha)
        entries = []
        for path, f in self._tree_for(cid).items():
            entries.append(TreeEntry(path=path, size=f.size, kind="symlink" if f.is_symlink else "file"))
        return entries, False

    def read_file(self, sha: str, entry: TreeEntry, max_bytes: int) -> bytes:
        if entry.kind != "file":
            raise ProviderError("refusing to read a non-regular file")
        cid = self._id_for_sha(sha)
        f = self._tree_for(cid).get(entry.path)
        if f is None:
            raise ProviderNotFound(f"{entry.path} not in snapshot")
        full = safe_join(f.layer_dir, entry.path)  # raises on traversal / symlink
        size = full.stat().st_size
        if size > max_bytes:
            raise ProviderLimitExceeded(f"{entry.path} exceeds {max_bytes} bytes")
        with open(full, "rb") as fh:
            return fh.read(max_bytes + 1)[:max_bytes]

    def list_pulls(self) -> list[PullInfo]:
        pulls = []
        for p in self.manifest.get("pull_requests", []):
            pulls.append(
                PullInfo(
                    number=int(p["number"]),
                    title=p["title"],
                    body=p.get("body", ""),
                    author=p["author"],
                    state=p["state"],
                    base_branch=p["base_branch"],
                    head_branch=p["head_branch"],
                    base_sha=self._sha_by_id[p["base"]],
                    head_sha=self._sha_by_id[p["head"]],
                    created_at=_parse_ts(p.get("created_at")),
                )
            )
        return pulls

    def changed_files(self, pull: PullInfo, max_files: int) -> tuple[list[ChangedFile], bool]:
        base = self._tree_for(self._id_for_sha(pull.base_sha))
        head = self._tree_for(self._id_for_sha(pull.head_sha))
        changed: list[ChangedFile] = []
        for path in sorted(set(base) | set(head)):
            b, h = base.get(path), head.get(path)
            if b and not h:
                changed.append(ChangedFile(path, path, "deleted"))
            elif h and not b:
                changed.append(ChangedFile(path, None, "added"))
            elif (
                b
                and h
                and b.layer_dir != h.layer_dir
                and (b.layer_dir / path).read_bytes() != (h.layer_dir / path).read_bytes()
            ):
                changed.append(ChangedFile(path, path, "modified"))
        truncated = len(changed) > max_files
        return changed[:max_files], truncated

    def file_text_at(self, sha: str, path: str, max_bytes: int) -> bytes | None:
        cid = self._id_for_sha(sha)
        f = self._tree_for(cid).get(path)
        if f is None or f.is_symlink:
            return None
        return self.read_file(sha, TreeEntry(path=path, size=f.size), max_bytes)
