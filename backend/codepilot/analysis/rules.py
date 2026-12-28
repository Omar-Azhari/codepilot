"""Deterministic rules. Each rule is documented in docs/rules.md with its exact definition.

A rule turns analysis facts (parser output, secret matches, graph, manifests, diffs) into
candidates. Candidates carry evidence ranges and an `evidence_key` used for the stable
fingerprint; they never carry raw secret values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from codepilot.analysis.text import code_span
from codepilot.ingest.secrets import SecretMatch

RULESET_VERSION = 1


@dataclass(frozen=True)
class Rule:
    id: str
    version: int
    title: str
    category: str
    default_severity: str
    source: str  # deterministic | heuristic
    rationale: str
    confidence_basis: str
    scope: str = "file"  # file | repository | pull_request
    configurable: tuple[str, ...] = ()


RULES: dict[str, Rule] = {
    r.id: r
    for r in [
        Rule(
            "CP-SEC-001",
            1,
            "Secret-looking literal in source",
            "secret-hygiene",
            "high",
            "heuristic",
            "A string literal matches a known credential format, or is a high-entropy value assigned to an "
            "identifier named like a secret. Committed credentials are readable by anyone with repository "
            "access and survive in history after removal.",
            "Pattern match on provider token formats (deterministic) or identifier-name + Shannon entropy "
            ">= 3.5 bits/char (heuristic). Does not verify whether the value is a live credential.",
        ),
        Rule(
            "CP-SEC-002",
            1,
            "Dynamic code execution",
            "code-safety",
            "high",
            "deterministic",
            "eval(), the Function constructor and string-argument timers execute strings as code. If any part "
            "of the string can be influenced by input, this becomes code injection. Flagged regardless of "
            "data flow; CodePilot does not perform taint analysis.",
            "AST match on CallExpression/NewExpression callee (eval, Function, setTimeout/setInterval with a "
            "string literal first argument), including window./globalThis./self./global. receivers.",
        ),
        Rule(
            "CP-MNT-001",
            1,
            "High cyclomatic complexity",
            "maintainability",
            "low",
            "deterministic",
            "Functions with many independent paths are harder to test exhaustively and to change safely.",
            "Complexity proxy = 1 + number of if, ?:, case, for, for-in, for-of, while, do-while, catch, &&, ||, "
            "?? (and their assignment forms) inside the function, excluding nested functions. Flagged at or "
            "above the repository threshold (default 10); medium at twice the threshold.",
            configurable=("complexity_threshold",),
        ),
        Rule(
            "CP-MNT-002",
            1,
            "TODO without a ticket reference",
            "maintainability",
            "info",
            "deterministic",
            "Untracked TODO/FIXME/HACK/XXX comments tend to outlive the context that explains them.",
            "Comment tokens from the AST trivia (never strings) containing TODO, FIXME, HACK or XXX with no "
            "ticket key (ABC-123), issue number (#123) or URL in the same comment.",
        ),
        Rule(
            "CP-ARC-001",
            1,
            "Runtime import cycle",
            "architecture",
            "low",
            "deterministic",
            "Modules that import each other at runtime depend on evaluation order and can observe each other "
            "half-initialised.",
            "Strongly connected component (size > 1, or a self-import) over resolved local import edges. "
            "Type-only imports are excluded because they are erased at compile time.",
            scope="repository",
        ),
        Rule(
            "CP-ARC-002",
            1,
            "Local import does not resolve",
            "correctness",
            "medium",
            "deterministic",
            "A relative or path-alias import points at a file that is not in this snapshot.",
            "Resolution against the snapshot file list only (extension/index probing, NodeNext .js->.ts, "
            "tsconfig paths). A missing generated file or an unsupported resolution feature can cause a false "
            "positive; the reason is shown on the finding.",
        ),
        Rule(
            "CP-DEP-001",
            1,
            "Manifest and lockfile disagree",
            "dependencies",
            "medium",
            "deterministic",
            "The version installed from the lockfile does not satisfy the range declared in package.json, or "
            "the dependency is missing from the lockfile. Builds then depend on which file a tool trusts.",
            "npm semver range check (node-semver) of the lockfile version against the declared range.",
            scope="repository",
        ),
        Rule(
            "CP-DEP-002",
            1,
            "Unbounded dependency version",
            "dependencies",
            "low",
            "deterministic",
            "'*', 'latest' or another non-range specifier accepts any future release, including breaking ones.",
            "Declared specifier is '*', 'x', empty, or not a valid semver range (for example a dist-tag).",
            scope="repository",
        ),
        Rule(
            "CP-DEP-003",
            1,
            "Install lifecycle script",
            "dependencies",
            "info",
            "deterministic",
            "preinstall/install/postinstall/prepare scripts run automatically on `npm install`. CodePilot never "
            "runs them; reviewers should know they exist.",
            "package.json `scripts` contains one of the lifecycle keys.",
            scope="repository",
        ),
        Rule(
            "CP-TST-001",
            1,
            "Source changed without test changes",
            "testing",
            "info",
            "heuristic",
            "Behavioural changes usually come with test changes. This is a reminder to check, not a defect.",
            "Pull request adds at least 10 lines to non-test source files and changes no file whose path "
            "looks like a test (tests/, __tests__/, *.test.*, *.spec.*). Path-based heuristic.",
            scope="pull_request",
        ),
    ]
}

TICKET_PATTERN = re.compile(r"(?:\b[A-Z][A-Z0-9]{1,9}-\d+\b|#\d+\b|https?://)")
TODO_PATTERN = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
TEST_PATH_PATTERN = re.compile(r"(^|/)(tests?|__tests__|fixtures?|__mocks__)/|\.(test|spec)\.[cm]?[jt]sx?$")
LIFECYCLE_SCRIPTS = ("preinstall", "install", "postinstall", "prepare")
SEVERITY_ORDER = ["info", "low", "medium", "high"]


@dataclass
class Candidate:
    rule_id: str
    path: str
    start_line: int
    end_line: int
    message: str
    evidence_key: str
    severity: str
    evidence: dict[str, Any] = field(default_factory=dict)
    path_independent: bool = False


def is_test_path(path: str) -> bool:
    return bool(TEST_PATH_PATTERN.search(path))


def _downgrade(sev: str) -> str:
    i = SEVERITY_ORDER.index(sev)
    return SEVERITY_ORDER[max(0, i - 1)]


def secret_candidates(path: str, matches: list[SecretMatch]) -> list[Candidate]:
    out = []
    for m in matches:
        provider = m.kind != "generic-assignment"
        severity = "high" if provider else "medium"
        notes = []
        if is_test_path(path):
            severity = _downgrade(severity)
            notes.append("Path looks like a test or fixture file; severity lowered one level.")
        what = (
            f"matches the {m.kind} format"
            if provider
            else f"is assigned to '{m.identifier}' and has {m.entropy:.1f} bits/char entropy"
        )
        out.append(
            Candidate(
                "CP-SEC-001",
                path,
                m.line,
                m.line,
                f"A {m.length}-character literal {what}. The value is masked in CodePilot and was not stored.",
                f"{m.kind}:{m.identifier or ''}:{m.digest}",
                severity,
                {
                    "pattern": m.kind,
                    "identifier": m.identifier,
                    "length": m.length,
                    "entropy": round(m.entropy, 2),
                    "masked": True,
                    "notes": notes,
                    "basis": "deterministic pattern" if provider else "identifier + entropy heuristic",
                },
            )
        )
    return out


def dynamic_code_candidates(path: str, parsed: dict[str, Any]) -> list[Candidate]:
    labels = {
        "eval": ("eval() executes its argument as code", "high"),
        "function-constructor": ("The Function constructor compiles a string into a function", "high"),
        "string-timer": ("A timer is given a string, which is evaluated as code", "medium"),
    }
    out = []
    for d in parsed.get("dynamicCode", []):
        text, sev = labels[d["kind"]]
        out.append(
            Candidate(
                "CP-SEC-002",
                path,
                d["line"],
                d["endLine"],
                f"{text}: {code_span(d['text'][:120])}",
                re.sub(r"\s+", " ", d["text"]).strip(),
                sev,
                {"call_kind": d["kind"]},
            )
        )
    return out


def complexity_candidates(path: str, parsed: dict[str, Any], threshold: int) -> list[Candidate]:
    out = []
    for f in parsed.get("functions", []):
        c = int(f["complexity"])
        if c >= threshold:
            sev = "medium" if c >= threshold * 2 else "low"
            out.append(
                Candidate(
                    "CP-MNT-001",
                    path,
                    f["line"],
                    f["endLine"],
                    f"{code_span(f['name'])} has complexity {c} (threshold {threshold}).",
                    f"function:{f['name']}",
                    sev,
                    {"function": f["name"], "complexity": c, "threshold": threshold},
                )
            )
    return out


def todo_candidates(path: str, parsed: dict[str, Any]) -> list[Candidate]:
    out = []
    for c in parsed.get("comments", []):
        text = c["text"]
        m = TODO_PATTERN.search(text)
        if not m or TICKET_PATTERN.search(text):
            continue
        # report on the line where the marker appears inside a multi-line comment
        line = c["line"] + text[: m.start()].count("\n")
        summary = re.sub(
            r"^\s*(//+|/\*+|\*)\s*", "", text.splitlines()[text[: m.start()].count("\n")]
        ).strip()
        out.append(
            Candidate(
                "CP-MNT-002",
                path,
                line,
                line,
                f"{m.group(1)} without a ticket reference: “{summary[:140]}”",
                re.sub(r"\s+", " ", summary),
                "info",
                {"marker": m.group(1)},
            )
        )
    return out


def unresolved_import_candidates(path: str, edges: list[Any]) -> list[Candidate]:
    out = []
    for e in edges:
        if (
            e.source == path
            and e.resolution == "unresolved"
            and (e.specifier.startswith(".") or (e.reason and "alias" in e.reason))
        ):
            out.append(
                Candidate(
                    "CP-ARC-002",
                    path,
                    e.line,
                    e.line,
                    f"{code_span(e.specifier)} does not resolve: {e.reason}.",
                    f"import:{e.specifier}",
                    "medium",
                    {"specifier": e.specifier, "reason": e.reason},
                )
            )
    return out


def cycle_candidates(cycles: list[list[str]], edges: list[Any]) -> list[Candidate]:
    out = []
    for members in cycles:
        member_set = set(members)
        evidence_edges = [
            {"source": e.source, "target": e.target, "line": e.line, "specifier": e.specifier}
            for e in edges
            if e.source in member_set and e.target in member_set and e.resolution == "local"
        ]
        anchor = members[0]
        first = next((x for x in evidence_edges if x["source"] == anchor), None)
        line = first["line"] if first else 1
        chain = " → ".join([*members, members[0]]) if len(members) > 1 else f"{anchor} imports itself"
        out.append(
            Candidate(
                "CP-ARC-001",
                anchor,
                line,
                line,
                f"Runtime import cycle between {len(members)} modules: {chain}",
                "cycle:" + "|".join(members),
                "low",
                {"members": members, "edges": evidence_edges},
                path_independent=True,
            )
        )
    return out


def test_change_candidate(pr_number: int, changed: list[dict[str, Any]]) -> Candidate | None:
    source = [
        f for f in changed if f["parseable"] and not is_test_path(f["path"]) and f["change_type"] != "deleted"
    ]
    tests = [f for f in changed if is_test_path(f["path"])]
    added = sum(f["additions"] for f in source)
    if tests or added < 10 or not source:
        return None
    anchor = source[0]
    return Candidate(
        "CP-TST-001",
        anchor["path"],
        anchor.get("first_added_line") or 1,
        anchor.get("first_added_line") or 1,
        f"{len(source)} source {'file gains' if len(source) == 1 else 'files gain'} {added} lines "
        "and no test file changed. Heuristic: check whether the behaviour change is covered.",
        f"pr:{pr_number}",
        "info",
        {"source_files": [f["path"] for f in source], "added_lines": added, "test_files_changed": 0},
        path_independent=True,
    )
