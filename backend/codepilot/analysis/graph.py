"""Import graph construction and cycle detection (Tarjan's SCC, iterative)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from codepilot.analysis.imports import Resolver

# Type-only imports and re-exports of types are erased at compile time, so they cannot
# create runtime initialisation cycles. They are kept in the graph but not in cycles.
RUNTIME_KINDS = {"static", "reexport", "require", "dynamic"}


@dataclass
class Edge:
    source: str
    target: str | None
    specifier: str
    resolution: str
    import_kind: str
    line: int
    reason: str | None = None


@dataclass
class Graph:
    files: list[str]
    edges: list[Edge]
    packages: set[str] = field(default_factory=set)
    builtins: set[str] = field(default_factory=set)
    limitations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    cycles: list[list[str]] = field(default_factory=list)


def build_graph(parse_results: dict[str, dict[str, Any]], all_paths: set[str], resolver: Resolver) -> Graph:
    edges: list[Edge] = []
    packages: set[str] = set()
    builtins: set[str] = set()
    limitations: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path, res in sorted(parse_results.items()):
        if not res.get("ok"):
            limitations[path].append({"kind": "parse_failed", "detail": res.get("error", "not parsed")})
            continue
        if res.get("diagnostics"):
            d = res["diagnostics"][0]
            n_diag = len(res["diagnostics"])
            limitations[path].append(
                {
                    "kind": "syntax_errors",
                    "detail": f"{n_diag} syntax {'error' if n_diag == 1 else 'errors'}; "
                    f"first at line {d['line']}: {d['message']}",
                }
            )
        for u in res.get("unsupportedImports", []):
            limitations[path].append({"kind": "unsupported_import", "line": u["line"], "detail": u["reason"]})
        for imp in res.get("imports", []):
            r = resolver.resolve(path, imp["specifier"])
            if r.kind == "external" and r.target:
                packages.add(r.target)
            if r.kind == "builtin" and r.target:
                builtins.add(r.target)
            edges.append(Edge(path, r.target, imp["specifier"], r.kind, imp["kind"], imp["line"], r.reason))
    graph = Graph(
        files=sorted(parse_results),
        edges=edges,
        packages=packages,
        builtins=builtins,
        limitations=dict(limitations),
    )
    graph.cycles = find_cycles(
        [
            (e.source, e.target)
            for e in edges
            if e.resolution == "local" and e.import_kind in RUNTIME_KINDS and e.target
        ]
    )
    return graph


def find_cycles(edges: list[tuple[str, str | None]]) -> list[list[str]]:
    """Strongly connected components with more than one member, or a self-loop."""
    adj: dict[str, list[str]] = defaultdict(list)
    nodes: set[str] = set()
    self_loops: set[str] = set()
    for s, t in edges:
        if t is None:
            continue
        nodes.update((s, t))
        if s == t:
            self_loops.add(s)
        elif t not in adj[s]:
            adj[s].append(t)
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    counter = 0
    sccs: list[list[str]] = []
    for root in sorted(nodes):
        if root in index:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            node, child_i = work.pop()
            if child_i == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            children = sorted(adj[node])
            recursed = False
            for i in range(child_i, len(children)):
                child = children[i]
                if child not in index:
                    work.append((node, i + 1))
                    work.append((child, 0))
                    recursed = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if recursed:
                continue
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1 or node in self_loops:
                    sccs.append(sorted(comp))
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
    return sorted(sccs)
