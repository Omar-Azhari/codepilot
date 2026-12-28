"""Bounded Node subprocess running the TypeScript compiler API (parser/src/cli.mjs).

Hardening:
  * `--permission` with `--allow-fs-read` limited to the parser package: the subprocess
    cannot read anything else on disk, write files, spawn processes or load addons.
  * `--disallow-code-generation-from-strings`: no eval/new Function inside the parser.
  * heap cap, wall-clock timeout, output size cap.
  * a scrubbed environment: provider tokens and API keys are never inherited.
  * the analysed source is passed on stdin and is only ever parsed, never executed.
"""

from __future__ import annotations

import json
import os
import subprocess
from functools import lru_cache
from typing import Any

from codepilot.config import get_settings

MAX_OUTPUT_BYTES = 64 * 1024 * 1024
_ENV_PASSTHROUGH = ("PATH", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "WINDIR")


class ParserError(RuntimeError):
    code = "parser_failed"


class ParserTimeout(ParserError):
    code = "parser_timeout"


def _command() -> list[str]:
    s = get_settings()
    parser_dir = s.parser_dir.resolve()
    return [
        s.node_binary,
        "--permission",
        f"--allow-fs-read={parser_dir}",
        "--disallow-code-generation-from-strings",
        f"--max-old-space-size={s.parser_heap_mb}",
        str(parser_dir / "src" / "cli.mjs"),
    ]


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in _ENV_PASSTHROUGH}


def call(request: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
    s = get_settings()
    payload = json.dumps(request).encode("utf-8")
    try:
        proc = subprocess.run(  # noqa: S603
            _command(),
            input=payload,
            capture_output=True,
            timeout=timeout or s.parser_timeout_seconds,
            env=_env(),
            cwd=str(s.parser_dir.resolve()),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ParserTimeout(f"parser exceeded {timeout or s.parser_timeout_seconds:.0f}s") from exc
    except OSError as exc:
        raise ParserError(f"could not start node parser: {exc.strerror}") from exc
    if len(proc.stdout) > MAX_OUTPUT_BYTES:
        raise ParserError("parser output exceeded the size limit")
    try:
        data = json.loads(proc.stdout or b"{}")
    except json.JSONDecodeError as exc:
        stderr = proc.stderr.decode("utf-8", "replace")[:300]
        raise ParserError(f"parser returned invalid JSON (exit {proc.returncode}): {stderr}") from exc
    if not data.get("ok"):
        raise ParserError(f"parser error: {str(data.get('error'))[:300]}")
    return data


def analyze(files: list[tuple[str, str]], timeout: float | None = None) -> dict[str, dict[str, Any]]:
    """Analyse (path, masked_content) pairs in batches. Returns results keyed by path."""
    s = get_settings()
    results: dict[str, dict[str, Any]] = {}
    for i in range(0, len(files), s.parser_batch_files):
        batch = files[i : i + s.parser_batch_files]
        data = call({"command": "analyze", "files": [{"path": p, "content": c} for p, c in batch]}, timeout)
        for r in data.get("results", []):
            results[r["path"]] = r
    return results


def parse_tsconfig(path: str, content: str) -> dict[str, Any]:
    try:
        return call({"command": "tsconfig", "path": path, "content": content})
    except ParserError as exc:
        return {"ok": False, "path": path, "error": str(exc)}


def semver_checks(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not checks:
        return []
    return list(call({"command": "semver", "checks": checks}).get("results", []))


@lru_cache
def parser_version() -> str:
    try:
        return str(call({"command": "version"}, timeout=15).get("version"))
    except ParserError:
        return "cp-parser/unavailable"
