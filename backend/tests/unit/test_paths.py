"""Malicious and malformed repository paths are refused before they touch the filesystem."""

from pathlib import Path

import pytest

from codepilot.ingest.paths import UnsafePathError, normalize_repo_path, safe_join


@pytest.mark.parametrize(
    "path",
    [
        "../etc/passwd",
        "src/../../secret",
        "/etc/passwd",
        "C:/Windows/system.ini",
        "~/.ssh/id_rsa",
        "src\\windows\\path.ts",
        "src//double.ts",
        "./src/index.ts",
        "src/./index.ts",
        ".git/config",
        "sub/.GIT/hooks/pre-commit",
        "src/name\x00.ts",
        "src/new\nline.ts",
        "src/trailing.",
        "src/trailing ",
        "CON",
        "src/nul.txt",
        "",
        "a" * 1025,
    ],
)
def test_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(UnsafePathError):
        normalize_repo_path(path)


@pytest.mark.parametrize(
    "path", ["src/index.ts", "README.md", "a/b/c/d.tsx", "packages/@scope/x.json", "src/con-tainer.ts"]
)
def test_accepts_normal_paths(path: str) -> None:
    assert normalize_repo_path(path) == path


def test_safe_join_stays_inside_root(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.ts").write_text("x")
    assert safe_join(tmp_path, "src/a.ts") == (tmp_path / "src" / "a.ts").resolve()
    with pytest.raises(UnsafePathError):
        safe_join(tmp_path, "src/missing.ts")
    with pytest.raises(UnsafePathError):
        safe_join(tmp_path, "../outside.ts")


def test_safe_join_refuses_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks needs extra privileges on this platform")
    with pytest.raises(UnsafePathError):
        safe_join(root, "link/secret.txt")
