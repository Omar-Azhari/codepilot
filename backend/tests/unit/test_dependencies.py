"""Manifest and lockfile parsing: declared vs resolved, drift, dist-tags, lifecycle scripts."""

import json

from codepilot.analysis.dependencies import analyse_manifests

MANIFEST = json.dumps(
    {
        "name": "demo",
        "scripts": {"postinstall": "node scripts/setup.js", "test": "vitest"},
        "dependencies": {"date-fns": "^3.6.0", "express": "^4.19.2", "pino": "latest", "anything": "*"},
        "devDependencies": {"@types/node": "^20.0.0"},
    },
    indent=2,
)
LOCK = json.dumps(
    {
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "demo"},
            "node_modules/date-fns": {"version": "4.1.0"},
            "node_modules/express": {"version": "4.19.2"},
            "node_modules/pino": {"version": "9.4.0"},
            "node_modules/anything": {"version": "1.0.0"},
            "node_modules/qs": {"version": "6.13.0"},
            "node_modules/express/node_modules/qs": {"version": "6.11.0"},
        },
    }
)


def _by_name(result):
    return {r.name: r for r in result.rows}


def test_declared_vs_resolved() -> None:
    result = analyse_manifests({"package.json": MANIFEST, "package-lock.json": LOCK})
    rows = _by_name(result)
    assert rows["express"].resolution_status == "resolved"
    assert rows["express"].resolved_version == "4.19.2"
    assert rows["date-fns"].resolution_status == "drift"
    assert rows["pino"].resolution_status == "dist_tag"
    assert rows["@types/node"].resolution_status == "missing_in_lock"
    assert rows["@types/node"].dependency_type == "dev"
    assert result.transitive_count == 1  # qs; the nested copy under express is not counted again


def test_findings_for_drift_tags_and_scripts() -> None:
    result = analyse_manifests({"package.json": MANIFEST, "package-lock.json": LOCK})
    rules = sorted(
        (c.rule_id, c.evidence.get("package") or c.evidence.get("script")) for c in result.candidates
    )
    assert ("CP-DEP-001", "date-fns") in rules
    assert ("CP-DEP-001", "@types/node") in rules
    assert ("CP-DEP-002", "pino") in rules
    assert ("CP-DEP-002", "anything") in rules
    assert ("CP-DEP-003", "postinstall") in rules
    assert not any(r == ("CP-DEP-001", "express") for r in rules)


def test_manifest_line_numbers() -> None:
    result = analyse_manifests({"package.json": MANIFEST, "package-lock.json": LOCK})
    lines = MANIFEST.splitlines()
    row = _by_name(result)["date-fns"]
    assert '"date-fns"' in lines[row.manifest_line - 1]


def test_missing_lockfile_marks_rows() -> None:
    result = analyse_manifests({"package.json": MANIFEST})
    assert {r.resolution_status for r in result.rows} == {"no_lockfile"}


def test_unparseable_manifest_reported() -> None:
    result = analyse_manifests({"package.json": "{not json"})
    assert result.rows == []
    assert result.errors and result.errors[0]["path"] == "package.json"
