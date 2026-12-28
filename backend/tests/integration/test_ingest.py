"""Safe ingestion from an untrusted tree: hostile paths, oversized and binary content, links."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from codepilot.config import get_settings
from codepilot.db import session_scope
from codepilot.ingest.providers.base import CommitInfo, ProviderLimitExceeded, TreeEntry
from codepilot.ingest.snapshot import ingest_snapshot
from codepilot.models import Blob, Repository, SnapshotFile

pytestmark = pytest.mark.db

SECRET = "AKIA" + "Z9Y8X7W6V5U4T3S2"


class HostileProvider:
    """A provider whose tree listing tries every trick a compromised remote could."""

    name = "hostile"

    def __init__(self) -> None:
        big = 300 * 1024
        self.files: dict[str, bytes] = {
            "src/ok.ts": f"export const key = '{SECRET}';\n".encode(),
            "src/huge.ts": b"x" * big,
            "src/lying.ts": b"y" * (big + 10),  # listed as small, really large
            "assets/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00",
            "src/blob.ts": b"abc\x00def",
            "src/latin1.ts": "caf\xe9".encode("latin-1"),
        }
        self.entries = [
            TreeEntry("src/ok.ts", len(self.files["src/ok.ts"])),
            TreeEntry("src/huge.ts", big),
            TreeEntry("src/lying.ts", 20),
            TreeEntry("assets/logo.png", 10),
            TreeEntry("src/blob.ts", 7),
            TreeEntry("src/latin1.ts", 4),
            TreeEntry("../escape.ts", 10),
            TreeEntry("/etc/passwd", 10),
            TreeEntry("src/..\\..\\win.ts", 10),
            TreeEntry(".git/config", 10),
            TreeEntry("src/link.ts", 10, kind="symlink"),
            TreeEntry("vendor/sub", 0, kind="submodule"),
            TreeEntry("node_modules/x/index.js", 10),
        ]
        self.reads: list[str] = []

    def list_tree(self, sha: str):
        return self.entries, False

    def read_file(self, sha: str, entry: TreeEntry, max_bytes: int) -> bytes:
        self.reads.append(entry.path)
        data = self.files[entry.path]
        if len(data) > max_bytes:
            raise ProviderLimitExceeded(f"{entry.path} exceeds {max_bytes} bytes")
        return data


def test_hostile_tree_is_contained(seeded: None) -> None:
    provider = HostileProvider()
    info = CommitInfo("f" * 40, None, "hostile tree", "nobody", datetime.now(UTC))
    with session_scope() as db:
        repo = db.scalars(select(Repository).where(Repository.name == "quayside-dock")).one()
        snap = ingest_snapshot(db, repo, provider, info, get_settings(), lambda: None)
        rows = {
            f.path: f
            for f in db.scalars(select(SnapshotFile).where(SnapshotFile.commit_id == snap.commit_id))
        }
        blobs = db.scalars(select(Blob.content).where(Blob.repository_id == repo.id)).all()

    assert rows["src/ok.ts"].status == "indexed"
    assert rows["src/ok.ts"].redaction_count == 1
    assert not any(SECRET in b for b in blobs)

    expected = {
        "src/huge.ts": "too_large",
        "src/lying.ts": "too_large",
        "assets/logo.png": "binary",
        "src/blob.ts": "binary",
        "src/latin1.ts": "not_utf8",
        "../escape.ts": "unsafe_path",
        "/etc/passwd": "unsafe_path",
        "src/..\\..\\win.ts": "unsafe_path",
        ".git/config": "unsafe_path",
        "src/link.ts": "symlink",
        "vendor/sub": "submodule",
        "node_modules/x/index.js": "ignored_directory",
    }
    assert {p: rows[p].skip_reason for p in expected} == expected
    # nothing unsafe, linked, ignored or declared oversized was ever read
    assert set(provider.reads) <= {"src/ok.ts", "src/lying.ts", "src/blob.ts", "src/latin1.ts"}


def test_reingesting_same_commit_reuses_snapshot(seeded: None) -> None:
    provider = HostileProvider()
    info = CommitInfo("e" * 40, None, "twice", "nobody", datetime.now(UTC))
    with session_scope() as db:
        repo = db.scalars(select(Repository).where(Repository.name == "quayside-dock")).one()
        first = ingest_snapshot(db, repo, provider, info, get_settings(), lambda: None)
    reads = len(provider.reads)
    with session_scope() as db:
        repo = db.scalars(select(Repository).where(Repository.name == "quayside-dock")).one()
        second = ingest_snapshot(db, repo, provider, info, get_settings(), lambda: None)
    assert second.commit_id == first.commit_id and second.reused
    assert len(provider.reads) == reads
