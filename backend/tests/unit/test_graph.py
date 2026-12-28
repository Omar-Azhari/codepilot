"""Import resolution and cycles. Edges come only from parsed imports; none are invented."""

from codepilot.analysis import parser_bridge
from codepilot.analysis.graph import build_graph, find_cycles
from codepilot.analysis.imports import Resolver, make_alias_config

FILES = {
    "src/a.ts": "import { b } from './b';\nimport type { T } from './types';\nexport const a = b;\n",
    "src/b.ts": "import { a } from './a.js';\nexport const b = 1;\nexport const c = () => a;\n",
    "src/types.ts": "import type { b } from './b';\nexport type T = typeof b;\n",
    "src/c.ts": "import { x } from '@lib/x';\nimport fs from 'node:fs';\nimport React from 'react';\nimport { m } from './missing';\n",
    "src/lib/x.ts": "export const x = 1;\n",
    "src/d.ts": "const name = process.argv[2];\nexport const p = import(`./plugins/${name}`);\n",
    "src/broken.ts": "export function oops(a: string {\n",
}


def _graph(aliases=None):
    parsed = parser_bridge.analyze(list(FILES.items()))
    resolver = Resolver(
        set(FILES), aliases or [make_alias_config("tsconfig.json", ".", {"@lib/*": ["src/lib/*"]}, None)]
    )
    return build_graph(parsed, set(FILES), resolver)


def test_alias_builtin_external_and_missing() -> None:
    g = _graph()
    by_spec = {(e.source, e.specifier): e for e in g.edges}
    assert by_spec[("src/c.ts", "@lib/x")].target == "src/lib/x.ts"
    assert by_spec[("src/c.ts", "node:fs")].resolution == "builtin"
    assert by_spec[("src/c.ts", "react")].resolution == "external"
    assert "react" in g.packages
    missing = by_spec[("src/c.ts", "./missing")]
    assert missing.resolution == "unresolved" and missing.target is None


def test_js_extension_maps_to_ts_source() -> None:
    g = _graph()
    edge = next(e for e in g.edges if e.source == "src/b.ts")
    assert edge.target == "src/a.ts"


def test_runtime_cycle_found_type_only_cycle_ignored() -> None:
    g = _graph()
    assert g.cycles == [["src/a.ts", "src/b.ts"]]
    # src/a.ts <-> src/types.ts exists only through type imports, so it is not a cycle
    assert not any("src/types.ts" in c for c in g.cycles)


def test_unsupported_dynamic_import_is_a_limitation_not_an_edge() -> None:
    g = _graph()
    assert not [e for e in g.edges if e.source == "src/d.ts"]
    kinds = [x["kind"] for x in g.limitations["src/d.ts"]]
    assert kinds == ["unsupported_import"]


def test_syntax_errors_recorded_as_limitation() -> None:
    g = _graph()
    assert g.limitations["src/broken.ts"][0]["kind"] == "syntax_errors"


def test_without_alias_config_alias_is_external() -> None:
    parsed = parser_bridge.analyze([("src/c.ts", FILES["src/c.ts"])])
    g = build_graph(parsed, set(FILES), Resolver(set(FILES), []))
    assert next(e for e in g.edges if e.specifier == "@lib/x").resolution == "external"


def test_cycle_detection_cases() -> None:
    assert find_cycles([("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")]) == [["a", "b", "c"]]
    assert find_cycles([("a", "a")]) == [["a"]]
    assert find_cycles([("a", "b"), ("b", "c")]) == []
    two = find_cycles([("a", "b"), ("b", "a"), ("x", "y"), ("y", "x")])
    assert sorted(two) == [["a", "b"], ["x", "y"]]


def test_large_chain_does_not_recurse() -> None:
    n = 5000
    edges = [(f"m{i}", f"m{i + 1}") for i in range(n)] + [(f"m{n}", "m0")]
    cycles = find_cycles(edges)
    assert len(cycles) == 1 and len(cycles[0]) == n + 1


def test_escaping_specifier_unresolved() -> None:
    r = Resolver({"src/a.ts"}, []).resolve("src/a.ts", "../../etc/passwd")
    assert r.kind == "unresolved" and "escapes" in (r.reason or "")
