"""Path validation for untrusted repository paths.

Repository paths are POSIX, relative, and come from an untrusted tree listing. They are
validated before they are joined to anything, and on-disk access (fixture mode) goes
through `safe_join`, which refuses symlinks and anything resolving outside the root.
"""

from __future__ import annotations

import os
import posixpath
import re
import stat
from pathlib import Path

MAX_PATH_LENGTH = 1024
_DRIVE = re.compile(r"^[A-Za-z]:")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class UnsafePathError(ValueError):
    """Raised for any path that could escape the snapshot root or confuse a consumer."""


def normalize_repo_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise UnsafePathError("empty path")
    if len(raw) > MAX_PATH_LENGTH:
        raise UnsafePathError("path too long")
    if _CONTROL.search(raw):
        raise UnsafePathError("control character in path")
    if "\\" in raw:
        raise UnsafePathError("backslash in path")
    if raw.startswith("/") or _DRIVE.match(raw) or raw.startswith("~"):
        raise UnsafePathError("absolute path")
    segments = raw.split("/")
    for seg in segments:
        if seg in ("", ".", ".."):
            raise UnsafePathError("empty, '.' or '..' path segment")
        if seg.lower() == ".git":
            raise UnsafePathError(".git directory")
        # Windows device names and trailing dots/spaces are refused so that a fixture
        # checkout behaves the same on every OS.
        if seg.endswith((".", " ")):
            raise UnsafePathError("segment ends with dot or space")
        if seg.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", "COM1", "LPT1"}:
            raise UnsafePathError("reserved device name")
    normalized = posixpath.normpath(raw)
    if normalized != raw:
        raise UnsafePathError("path is not in normal form")
    return normalized


def safe_join(root: Path, rel: str) -> Path:
    """Join `rel` under `root`, refusing traversal and any symlink along the way."""
    rel = normalize_repo_path(rel)
    root_resolved = root.resolve(strict=True)
    current = root_resolved
    for seg in rel.split("/"):
        current = current / seg
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            raise UnsafePathError("path does not exist") from None
        # st_reparse_tag only exists on Windows (junctions and other reparse points).
        reparse_tag: int = getattr(st, "st_reparse_tag", 0)
        if stat.S_ISLNK(st.st_mode) or reparse_tag:
            raise UnsafePathError("symlink or reparse point in path")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root_resolved):
        raise UnsafePathError("path resolves outside the snapshot root")
    return resolved
