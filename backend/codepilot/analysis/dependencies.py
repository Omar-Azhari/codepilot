"""npm manifest + lockfile parsing (package.json, package-lock.json v1/v2/v3).

Declared ranges come from package.json; resolved versions come only from the lockfile
next to it. Nothing is installed and no registry is contacted here.
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any

from codepilot.analysis import parser_bridge
from codepilot.analysis.rules import LIFECYCLE_SCRIPTS, Candidate
from codepilot.analysis.text import code_span

DEP_SECTIONS = (
    ("dependencies", "prod"),
    ("devDependencies", "dev"),
    ("optionalDependencies", "optional"),
    ("peerDependencies", "peer"),
)

DIST_TAG = re.compile(r"^[a-z][a-z0-9.-]*$")


@dataclass
class DependencyRow:
    manifest_path: str
    manifest_line: int | None
    name: str
    dependency_type: str
    declared: str
    resolved_version: str | None
    lockfile_path: str | None
    resolution_status: str


@dataclass
class ManifestResult:
    rows: list[DependencyRow] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    transitive_count: int = 0


def _line_index(text: str, section: str, name: str) -> int | None:
    lines = text.splitlines()
    in_section = False
    key = f'"{name}"'
    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith(f'"{section}"'):
            in_section = True
            continue
        if in_section:
            if stripped.startswith("}"):
                in_section = False
            elif stripped.startswith(key):
                return i
    return None


def _script_line(text: str, script: str) -> int | None:
    for i, line in enumerate(text.splitlines(), start=1):
        if re.match(rf'\s*"{re.escape(script)}"\s*:', line):
            return i
    return None


def _lock_versions(lock: dict[str, Any]) -> dict[str, str]:
    versions: dict[str, str] = {}
    packages = lock.get("packages")
    if isinstance(packages, dict):  # lockfile v2 / v3
        for key, meta in packages.items():
            if not key.startswith("node_modules/") or not isinstance(meta, dict):
                continue
            name = key[len("node_modules/") :]
            if "/node_modules/" in name:
                continue  # nested copy, not the top-level resolution
            if isinstance(meta.get("version"), str):
                versions[name] = meta["version"]
    elif isinstance(lock.get("dependencies"), dict):  # lockfile v1
        for name, meta in lock["dependencies"].items():
            if isinstance(meta, dict) and isinstance(meta.get("version"), str):
                versions[name] = meta["version"]
    return versions


def analyse_manifests(texts: dict[str, str]) -> ManifestResult:
    """`texts` maps repository paths to (masked) contents of package.json / package-lock.json."""
    result = ManifestResult()
    manifests = sorted(p for p in texts if posixpath.basename(p) == "package.json")
    checks: list[dict[str, Any]] = []
    for mpath in manifests:
        try:
            manifest = json.loads(texts[mpath])
            if not isinstance(manifest, dict):
                raise ValueError("manifest is not an object")
        except (json.JSONDecodeError, ValueError) as exc:
            result.errors.append({"path": mpath, "error": f"package.json not parseable: {exc}"[:200]})
            continue
        lock_path = (
            posixpath.join(posixpath.dirname(mpath), "package-lock.json")
            if posixpath.dirname(mpath)
            else "package-lock.json"
        )
        lock_versions: dict[str, str] | None = None
        if lock_path in texts:
            try:
                lock = json.loads(texts[lock_path])
                lock_versions = _lock_versions(lock)
            except json.JSONDecodeError as exc:
                result.errors.append({"path": lock_path, "error": f"lockfile not parseable: {exc}"[:200]})
        direct: set[str] = set()
        for section, dtype in DEP_SECTIONS:
            deps = manifest.get(section) or {}
            if not isinstance(deps, dict):
                continue
            for name, declared in sorted(deps.items()):
                if not isinstance(declared, str):
                    continue
                direct.add(name)
                resolved = lock_versions.get(name) if lock_versions is not None else None
                if lock_versions is None:
                    status = "no_lockfile"
                elif resolved is None:
                    status = "missing_in_lock"
                else:
                    status = "pending"
                row = DependencyRow(
                    mpath,
                    _line_index(texts[mpath], section, name),
                    name,
                    dtype,
                    declared,
                    resolved,
                    lock_path if lock_versions is not None else None,
                    status,
                )
                result.rows.append(row)
                checks.append({"name": name, "range": declared, "version": resolved})
        if lock_versions is not None:
            result.transitive_count += len(set(lock_versions) - direct)
        scripts = manifest.get("scripts") or {}
        if isinstance(scripts, dict):
            for script in LIFECYCLE_SCRIPTS:
                if script in scripts and isinstance(scripts[script], str):
                    line = _script_line(texts[mpath], script) or 1
                    result.candidates.append(
                        Candidate(
                            "CP-DEP-003",
                            mpath,
                            line,
                            line,
                            f"{code_span(script)} runs {code_span(scripts[script][:80])} on every install. CodePilot did not run it.",
                            f"script:{script}:{scripts[script]}",
                            "info",
                            {"script": script},
                        )
                    )

    semver = parser_bridge.semver_checks(checks) if checks else []
    for row, check in zip(result.rows, semver, strict=True):
        line = row.manifest_line or 1
        if not check["validRange"] or check["unbounded"]:
            result.candidates.append(
                Candidate(
                    "CP-DEP-002",
                    row.manifest_path,
                    line,
                    line,
                    (
                        f"{code_span(row.name)} is declared as the dist-tag {code_span(row.declared)}, which installs whatever is newest."
                        if DIST_TAG.match(row.declared)
                        else f"{code_span(row.name)} is declared as {code_span(row.declared)}, which accepts any future release."
                    ),
                    f"dep:{row.name}:{row.dependency_type}",
                    "low",
                    {"package": row.name, "declared": row.declared},
                )
            )
        if row.resolution_status == "pending":
            if not check["validRange"]:
                # A dist-tag such as `latest` or `next` is not a range; it means "whatever is newest".
                row.resolution_status = "dist_tag" if DIST_TAG.match(row.declared) else "unparseable_range"
            elif check["satisfies"]:
                row.resolution_status = "resolved"
            else:
                row.resolution_status = "drift"
                result.candidates.append(
                    Candidate(
                        "CP-DEP-001",
                        row.manifest_path,
                        line,
                        line,
                        f"{code_span(row.name)} is declared {code_span(row.declared)} but the lockfile resolves {row.resolved_version}.",
                        f"drift:{row.name}:{row.dependency_type}",
                        "medium",
                        {"package": row.name, "declared": row.declared, "resolved": row.resolved_version},
                    )
                )
        elif row.resolution_status == "missing_in_lock":
            result.candidates.append(
                Candidate(
                    "CP-DEP-001",
                    row.manifest_path,
                    line,
                    line,
                    f"{code_span(row.name)} is declared {code_span(row.declared)} but is missing from {row.lockfile_path}.",
                    f"missing:{row.name}:{row.dependency_type}",
                    "low",
                    {"package": row.name, "declared": row.declared, "resolved": None},
                )
            )
    return result
