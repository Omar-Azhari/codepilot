"""Deterministic rules on parser output, with the TypeScript parser running for real."""

from codepilot.analysis import parser_bridge
from codepilot.analysis.rules import (
    complexity_candidates,
    dynamic_code_candidates,
    secret_candidates,
    todo_candidates,
)
from codepilot.analysis.rules import test_change_candidate as change_candidate
from codepilot.ingest.secrets import scan_and_mask


def _parse(path: str, src: str) -> dict:
    return parser_bridge.analyze([(path, src)])[path]


def test_dynamic_code_lines_map_to_source() -> None:
    src = "\n".join(
        [
            "// header",
            "export function run(rule: string, ms: number) {",
            "  const ok = eval(rule);",
            "  setTimeout('tick()', ms);",
            "  const f = new Function('m', `return ${rule}`);",
            "  return ok && f;",
            "}",
        ]
    )
    found = dynamic_code_candidates("src/a.ts", _parse("src/a.ts", src))
    assert [(c.start_line, c.evidence["call_kind"], c.severity) for c in found] == [
        (3, "eval", "high"),
        (4, "string-timer", "medium"),
        (5, "function-constructor", "high"),
    ]
    assert found[0].message.endswith("`eval(rule)`")
    # nested backticks in evidence use a longer fence
    assert "``new Function('m', `return ${rule}`)``" in found[2].message


def test_lookalikes_not_flagged() -> None:
    src = "const evaluate = (x: number) => x;\nobj.eval = 1;\nsetTimeout(() => evaluate(1), 10);\n"
    assert dynamic_code_candidates("src/b.ts", _parse("src/b.ts", src)) == []


def test_complexity_threshold() -> None:
    branches = "\n".join(f"  if (x === {i}) return {i};" for i in range(12))
    src = f"export function many(x: number) {{\n{branches}\n  return -1;\n}}\nexport const one = () => 1;\n"
    parsed = _parse("src/c.ts", src)
    found = complexity_candidates("src/c.ts", parsed, threshold=10)
    assert len(found) == 1
    assert found[0].evidence["function"] == "many"
    assert found[0].evidence["complexity"] >= 10
    assert complexity_candidates("src/c.ts", parsed, threshold=50) == []


def test_todo_requires_missing_ticket() -> None:
    src = "// TODO: handle DST\n// TODO(QS-118): tracked\n/*\n * FIXME later\n */\nexport {};\n"
    found = todo_candidates("src/d.ts", _parse("src/d.ts", src))
    assert [(c.start_line, c.evidence["marker"]) for c in found] == [(1, "TODO"), (4, "FIXME")]


def test_secret_severity_lowered_for_test_paths() -> None:
    _masked, matches = scan_and_mask("export const SAMPLE_SIGNING_SECRET = 'Zq8vL2pX9mR4tK7wN1cB6hJ3';\n")
    prod = secret_candidates("src/lib/config.ts", matches)[0]
    test = secret_candidates("tests/fixtures/tokens.ts", matches)[0]
    assert prod.severity == "medium"
    assert test.severity == "low"
    assert "Zq8vL2pX9mR4tK7wN1cB6hJ3" not in prod.message
    assert "Zq8vL2pX9mR4tK7wN1cB6hJ3" not in prod.evidence_key


def test_change_without_tests_is_heuristic() -> None:
    src = {
        "path": "src/routes/x.ts",
        "parseable": True,
        "change_type": "added",
        "additions": 30,
        "first_added_line": 1,
    }
    c = change_candidate(41, [src])
    assert (
        c is not None and c.rule_id == "CP-TST-001" and c.message.startswith("1 source file gains 30 lines")
    )
    tests = {"path": "tests/x.test.ts", "parseable": True, "change_type": "added", "additions": 5}
    assert change_candidate(41, [src, tests]) is None
    small = {**src, "additions": 4}
    assert change_candidate(41, [small]) is None


def test_syntax_errors_reported_not_fatal() -> None:
    parsed = _parse("src/broken.ts", "export function f(a: string {\n  return a\n")
    assert parsed["ok"] is True
    assert parsed["diagnostics"], "syntax errors should be reported as diagnostics"
