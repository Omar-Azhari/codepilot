"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Maximize2, Minus, Network, Plus, Table2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent } from "react";

import { RunButton } from "@/components/run-dialog";
import { useRepo } from "@/components/shell";
import { Callout, Empty, ErrorState, Loading, Sha, Time } from "@/components/ui";
import { api } from "@/lib/api";
import { baseName, dirOf, num, plural } from "@/lib/format";
import { bounds, edgePath, force, layered, NODE_H, NODE_W, type LEdge, type LNode } from "@/lib/graph-layout";
import type { Graph, GraphEdge, GraphNode } from "@/lib/types";

type Layout = "layered" | "force";

interface View {
  k: number;
  x: number;
  y: number;
}

export default function ArchitecturePage() {
  const repo = useRepo();
  const q = useQuery({
    queryKey: ["graph", repo.id],
    queryFn: () => api.get<Graph>(`/repositories/${repo.id}/graph`),
  });
  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <h1>Architecture</h1>
          <p className="lede">
            Module import graph of <span className="mono">{repo.default_branch}</span>, built from import,
            export and require statements parsed by the TypeScript compiler. Edges are never inferred: an
            import that does not resolve is drawn as unresolved.
          </p>
        </div>
        <div className="page-actions">
          <RunButton label="Re-index" primary={false} />
        </div>
      </header>
      {q.isPending ? (
        <Loading lines={8} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : !q.data.run ? (
        <section className="panel">
          <Empty title="No graph yet" actions={<RunButton />}>
            Run an analysis on the default branch to build the import graph.
          </Empty>
        </section>
      ) : (
        <GraphExplorer graph={q.data} />
      )}
    </main>
  );
}

function GraphExplorer({ graph }: { graph: Graph }) {
  const [mode, setMode] = useState<"graph" | "list">("graph");
  const [layout, setLayout] = useState<Layout>("layered");
  const [showPackages, setShowPackages] = useState(false);
  const [showTypes, setShowTypes] = useState(true);
  const [showUnresolved, setShowUnresolved] = useState(true);
  const [onlyCycles, setOnlyCycles] = useState(false);
  const [dir, setDir] = useState("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);

  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph.nodes]);
  const dirs = useMemo(
    () => [...new Set(graph.nodes.filter((n) => n.kind === "file").map((n) => n.directory ?? ""))].sort(),
    [graph.nodes],
  );

  // Visible model: real nodes plus one synthetic marker per unresolved import (labelled as such).
  const model = useMemo(() => {
    const edges = graph.edges.filter((e) => showTypes || e.import_kind !== "type");
    const fileIds = new Set(graph.nodes.filter((n) => n.kind === "file").map((n) => n.id));
    let keep = new Set<string>(fileIds);
    if (onlyCycles) keep = new Set(graph.nodes.filter((n) => n.in_cycle).map((n) => n.id));
    if (dir) {
      const inDir = new Set(
        graph.nodes.filter((n) => n.kind === "file" && (n.directory ?? "") === dir).map((n) => n.id),
      );
      const ctx = new Set<string>();
      for (const e of edges) {
        if (e.target && inDir.has(e.source) && fileIds.has(e.target)) ctx.add(e.target);
        if (e.target && inDir.has(e.target)) ctx.add(e.source);
      }
      keep = new Set([...keep].filter((id) => inDir.has(id) || ctx.has(id)));
    }
    if (showPackages) {
      for (const e of edges)
        if (e.target && keep.has(e.source) && byId.get(e.target)?.kind !== "file") keep.add(e.target);
    }
    const lnodes: LNode[] = [...keep].map((id) => {
      const n = byId.get(id)!;
      return {
        id,
        label: n.kind === "file" ? baseName(n.path ?? n.key) : n.key,
        sub: n.kind === "file" ? (n.directory ?? "") : n.kind,
        kind: n.kind,
      };
    });
    const ledges: (LEdge & { raw: GraphEdge })[] = [];
    for (const e of edges) {
      if (!keep.has(e.source)) continue;
      if (e.target) {
        if (keep.has(e.target)) ledges.push({ id: e.id, source: e.source, target: e.target, raw: e });
      } else if (showUnresolved && !onlyCycles) {
        const uid = `unresolved:${e.id}`;
        lnodes.push({ id: uid, label: e.specifier, sub: "unresolved", kind: "unresolved" });
        ledges.push({ id: e.id, source: e.source, target: uid, raw: e });
      }
    }
    return { nodes: lnodes, edges: ledges };
  }, [graph, byId, showTypes, showPackages, showUnresolved, onlyCycles, dir]);

  const positions = useMemo(() => {
    const base = layered(model.nodes, model.edges);
    return layout === "force" ? force(model.nodes, model.edges, base) : base;
  }, [model, layout]);

  const neighbors = useMemo(() => {
    if (!selected) return new Set<string>();
    const s = new Set<string>();
    for (const e of model.edges) {
      if (e.source === selected) s.add(e.target);
      if (e.target === selected) s.add(e.source);
    }
    return s;
  }, [selected, model.edges]);

  const cycleEdge = useCallback(
    (e: GraphEdge) => {
      const a = byId.get(e.source);
      const b = e.target ? byId.get(e.target) : undefined;
      if (!a?.in_cycle || !b?.in_cycle || e.import_kind === "type") return false;
      return graph.cycles.some((c) => c.includes(a.path ?? "") && c.includes(b.path ?? ""));
    },
    [byId, graph.cycles],
  );

  const matches = useMemo(() => {
    const t = query.trim().toLowerCase();
    if (!t) return new Set<string>();
    return new Set(
      model.nodes.filter((n) => `${n.sub}/${n.label}`.toLowerCase().includes(t)).map((n) => n.id),
    );
  }, [query, model.nodes]);

  const fileCount = graph.nodes.filter((n) => n.kind === "file").length;
  const unresolvedCount = graph.edges.filter((e) => e.resolution === "unresolved").length;
  const limited = graph.nodes.filter(
    (n) => n.limitations.length > 0 || (n.parse_status && n.parse_status !== "ok"),
  ).length;

  return (
    <div className="stack">
      <div className="row xsmall muted" style={{ gap: 14 }}>
        <span>
          Run #{graph.run!.number} at <Sha sha={graph.run!.commit_sha} />,{" "}
          <Time iso={graph.run!.finished_at} />
        </span>
        <span>{plural(fileCount, "module")}</span>
        <span>{plural(graph.edges.length, "import edge")}</span>
        <span>{plural(graph.cycles.length, "runtime cycle")}</span>
        <span>{num(unresolvedCount)} unresolved</span>
        {limited ? (
          <span>{limited === 1 ? "1 module" : `${num(limited)} modules`} with parse limitations</span>
        ) : null}
      </div>

      <div className="graph-layout">
        <div style={{ minWidth: 0 }}>
          <div className="graph-toolbar">
            <div className="segmented" role="group" aria-label="Representation">
              <button aria-pressed={mode === "graph"} onClick={() => setMode("graph")}>
                <Network size={12} aria-hidden /> Graph
              </button>
              <button aria-pressed={mode === "list"} onClick={() => setMode("list")}>
                <Table2 size={12} aria-hidden /> List
              </button>
            </div>
            {mode === "graph" ? (
              <div className="segmented" role="group" aria-label="Layout">
                <button aria-pressed={layout === "layered"} onClick={() => setLayout("layered")}>
                  Layered
                </button>
                <button aria-pressed={layout === "force"} onClick={() => setLayout("force")}>
                  Force
                </button>
              </div>
            ) : null}
            <label className="visually-hidden" htmlFor="g-dir">
              Directory
            </label>
            <select
              id="g-dir"
              className="select select-sm"
              style={{ width: "auto", maxWidth: 180 }}
              value={dir}
              onChange={(e) => setDir(e.target.value)}
            >
              <option value="">All directories</option>
              {dirs.map((d) => (
                <option key={d} value={d}>
                  {d || "(root)"}
                </option>
              ))}
            </select>
            <label className="visually-hidden" htmlFor="g-search">
              Find module
            </label>
            <input
              id="g-search"
              className="input input-sm"
              style={{ width: 170 }}
              placeholder="Find module"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && matches.size) setSelected([...matches][0]!);
              }}
            />
            <span className="spacer" />
            <Toggle label="Type-only imports" on={showTypes} set={setShowTypes} />
            <Toggle label="Packages" on={showPackages} set={setShowPackages} />
            <Toggle label="Unresolved" on={showUnresolved} set={setShowUnresolved} />
            <Toggle label="Cycles only" on={onlyCycles} set={setOnlyCycles} />
          </div>
          {mode === "graph" ? (
            model.nodes.length === 0 ? (
              <Empty title="Nothing to draw">No modules match these filters.</Empty>
            ) : (
              <Canvas
                model={model}
                positions={positions}
                selected={selected}
                neighbors={neighbors}
                matches={matches}
                onSelect={setSelected}
                cycleEdge={cycleEdge}
                byId={byId}
              />
            )
          ) : (
            <ModuleList graph={graph} selected={selected} onSelect={setSelected} dir={dir} query={query} />
          )}
        </div>
        <aside className="graph-side" aria-label="Module detail">
          <NodePanel graph={graph} byId={byId} id={selected} onSelect={setSelected} />
        </aside>
      </div>
      <p className="xsmall muted">
        Layered layout puts importers above the modules they import; edges that close a cycle point upwards.
        Type-only imports are dashed and are excluded from runtime cycle detection. Packages are external
        modules named in import specifiers, not resolved package contents.
      </p>
      {graph.notes.length ? (
        <Callout tone="neutral" title="Parse notes.">
          {graph.notes.join(" ")}
        </Callout>
      ) : null}
    </div>
  );
}

function Toggle({ label, on, set }: { label: string; on: boolean; set: (v: boolean) => void }) {
  return (
    <button className="toggle-chip" aria-pressed={on} onClick={() => set(!on)}>
      {label}
    </button>
  );
}

function Canvas({
  model,
  positions,
  selected,
  neighbors,
  matches,
  onSelect,
  cycleEdge,
  byId,
}: {
  model: { nodes: LNode[]; edges: (LEdge & { raw: GraphEdge })[] };
  positions: Map<string, { x: number; y: number }>;
  selected: string | null;
  neighbors: Set<string>;
  matches: Set<string>;
  onSelect: (id: string | null) => void;
  cycleEdge: (e: GraphEdge) => boolean;
  byId: Map<string, GraphNode>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<View>({ k: 1, x: 20, y: 20 });
  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const size = useMemo(() => bounds(positions), [positions]);

  const fit = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const pad = 40;
    const k = Math.min(
      1.4,
      Math.max(0.2, Math.min((el.clientWidth - pad * 2) / size.w, (el.clientHeight - pad * 2) / size.h)),
    );
    setView({
      k,
      x: (el.clientWidth - size.w * k) / 2,
      y: Math.max(pad, (el.clientHeight - size.h * k) / 2),
    });
  }, [size]);
  useEffect(() => {
    fit();
  }, [fit]);

  const zoomAt = (factor: number, cx?: number, cy?: number) => {
    const el = ref.current;
    if (!el) return;
    const px = cx ?? el.clientWidth / 2;
    const py = cy ?? el.clientHeight / 2;
    setView((v) => {
      const k = Math.min(3, Math.max(0.15, v.k * factor));
      return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k };
    });
  };

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    // Plain wheel scrolls the page; Ctrl or Cmd with the wheel (and trackpad pinch) zooms.
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoomAt(e.deltaY < 0 ? 1.12 : 1 / 1.12, e.clientX - r.left, e.clientY - r.top);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  });

  const onDown = (e: RPointerEvent) => {
    if ((e.target as Element).closest(".g-node")) return;
    drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const onMove = (e: RPointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
    setView((v) => ({ ...v, x: d.vx + dx, y: d.vy + dy }));
  };
  const onUp = () => {
    if (drag.current && !drag.current.moved) onSelect(null);
    drag.current = null;
  };

  const dim = !!selected || matches.size > 0;

  return (
    <div
      ref={ref}
      className="graph-canvas"
      onPointerDown={onDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      tabIndex={0}
      role="application"
      aria-label="Import graph. Use Tab to move between modules, Enter to select, arrow keys to pan, plus and minus to zoom, 0 to fit."
      onKeyDown={(e) => {
        const step = 60;
        if (e.target !== e.currentTarget && !["+", "-", "=", "0"].includes(e.key)) return;
        if (e.key === "ArrowLeft") setView((v) => ({ ...v, x: v.x + step }));
        else if (e.key === "ArrowRight") setView((v) => ({ ...v, x: v.x - step }));
        else if (e.key === "ArrowUp") setView((v) => ({ ...v, y: v.y + step }));
        else if (e.key === "ArrowDown") setView((v) => ({ ...v, y: v.y - step }));
        else if (e.key === "+" || e.key === "=") zoomAt(1.2);
        else if (e.key === "-") zoomAt(1 / 1.2);
        else if (e.key === "0") fit();
        else return;
        e.preventDefault();
      }}
    >
      <svg
        aria-hidden={false}
        role="img"
        aria-label={`${model.nodes.length} modules and ${model.edges.length} import edges`}
      >
        <defs>
          <marker
            id="arrow"
            viewBox="0 0 8 8"
            refX="7"
            refY="4"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L8,4 L0,8 z" className="g-arrow" />
          </marker>
          <marker
            id="arrow-hl"
            viewBox="0 0 8 8"
            refX="7"
            refY="4"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L8,4 L0,8 z" fill="var(--accent)" />
          </marker>
          <marker
            id="arrow-cycle"
            viewBox="0 0 8 8"
            refX="7"
            refY="4"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L8,4 L0,8 z" fill="var(--evidence)" />
          </marker>
        </defs>
        <g
          transform={`translate(${view.x},${view.y}) scale(${view.k})`}
          className={dim ? "dimmed" : undefined}
        >
          {model.edges.map((e) => {
            const a = positions.get(e.source);
            const b = positions.get(e.target);
            if (!a || !b) return null;
            const hl = !!selected && (e.source === selected || e.target === selected);
            const cyc = cycleEdge(e.raw);
            const cls = [
              "g-edge",
              e.raw.import_kind === "type" ? "type" : "",
              cyc ? "cycle" : "",
              e.raw.resolution === "unresolved" ? "unresolved" : "",
              hl ? "hl" : "",
            ]
              .filter(Boolean)
              .join(" ");
            return (
              <path
                key={e.id}
                d={edgePath(a, b)}
                className={cls}
                markerEnd={hl ? "url(#arrow-hl)" : cyc ? "url(#arrow-cycle)" : "url(#arrow)"}
              >
                <title>
                  {e.raw.specifier} ({e.raw.import_kind}, line {e.raw.line})
                </title>
              </path>
            );
          })}
          {model.nodes.map((n) => {
            const p = positions.get(n.id);
            if (!p) return null;
            const real = byId.get(n.id);
            const limited =
              !!real && (real.limitations.length > 0 || (!!real.parse_status && real.parse_status !== "ok"));
            const cls = [
              "g-node",
              n.kind === "package" ? "pkg" : "",
              n.kind === "builtin" ? "builtin" : "",
              n.kind === "unresolved" ? "unresolved" : "",
              real?.in_cycle ? "cycle" : "",
              limited ? "limited" : "",
              selected === n.id ? "selected" : "",
              neighbors.has(n.id) || matches.has(n.id) ? "neighbor" : "",
            ]
              .filter(Boolean)
              .join(" ");
            const label = n.label.length > 24 ? `${n.label.slice(0, 23)}…` : n.label;
            const sub = n.sub.length > 28 ? `…${n.sub.slice(-27)}` : n.sub;
            return (
              <g
                key={n.id}
                className={cls}
                transform={`translate(${p.x},${p.y})`}
                tabIndex={n.kind === "unresolved" ? -1 : 0}
                role="button"
                aria-pressed={selected === n.id}
                aria-label={`${n.kind === "file" ? "Module" : n.kind} ${n.sub ? `${n.sub}/` : ""}${n.label}${real?.in_cycle ? ", in a cycle" : ""}${limited ? ", has parse limitations" : ""}`}
                onClick={() => n.kind !== "unresolved" && onSelect(n.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelect(n.id);
                  }
                }}
              >
                <rect width={NODE_W} height={NODE_H} rx={n.kind === "package" ? 12 : 3} />
                <text x={10} y={15}>
                  {label}
                </text>
                <text x={10} y={28} className="dir">
                  {sub || "(root)"}
                </text>
                {limited ? (
                  <g transform={`translate(${NODE_W - 16},6)`} className="warn">
                    <path d="M5,0 L10,9 L0,9 z" />
                  </g>
                ) : null}
              </g>
            );
          })}
        </g>
      </svg>
      <div className="graph-zoom">
        <button className="btn btn-sm btn-icon" onClick={() => zoomAt(1.2)} aria-label="Zoom in">
          <Plus size={13} aria-hidden />
        </button>
        <button className="btn btn-sm btn-icon" onClick={() => zoomAt(1 / 1.2)} aria-label="Zoom out">
          <Minus size={13} aria-hidden />
        </button>
        <button className="btn btn-sm btn-icon" onClick={fit} aria-label="Fit graph to view">
          <Maximize2 size={13} aria-hidden />
        </button>
      </div>
      <div className="graph-legend" aria-hidden>
        <span>
          <span className="lg-line" /> import
        </span>
        <span>
          <span className="lg-line type" /> type-only
        </span>
        <span>
          <span className="lg-line cycle" /> runtime cycle
        </span>
        <span>
          <span className="lg-line unres" /> unresolved
        </span>
        <span>
          <span className="lg-box pkg" /> package
        </span>
        <span>
          <AlertTriangle size={10} style={{ color: "var(--warn)" }} /> parse limitation
        </span>
        <span className="lg-hint">Drag to pan · Ctrl + scroll to zoom</span>
      </div>
    </div>
  );
}

function ModuleList({
  graph,
  selected,
  onSelect,
  dir,
  query,
}: {
  graph: Graph;
  selected: string | null;
  onSelect: (id: string) => void;
  dir: string;
  query: string;
}) {
  const t = query.trim().toLowerCase();
  const rows = graph.nodes
    .filter((n) => n.kind === "file")
    .filter((n) => !dir || (n.directory ?? "") === dir)
    .filter((n) => !t || (n.path ?? "").toLowerCase().includes(t))
    .sort((a, b) => (a.path ?? "").localeCompare(b.path ?? ""));
  return (
    <div className="table-wrap" style={{ maxHeight: 620, overflowY: "auto" }}>
      <table className="data-table" aria-label="Modules">
        <thead>
          <tr>
            <th scope="col">Module</th>
            <th scope="col" className="num">
              Imported by
            </th>
            <th scope="col" className="num">
              Imports
            </th>
            <th scope="col">Cycle</th>
            <th scope="col">Parse</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((n) => (
            <tr
              key={n.id}
              className="clickable"
              aria-selected={selected === n.id}
              onClick={() => onSelect(n.id)}
            >
              <td>
                <button className="link-button mono xsmall" onClick={() => onSelect(n.id)}>
                  {n.path}
                </button>
              </td>
              <td className="num">{n.inbound}</td>
              <td className="num">{n.outbound}</td>
              <td>
                {n.in_cycle ? (
                  <span
                    className="badge"
                    style={{ color: "var(--evidence-ink)", background: "var(--evidence-soft)" }}
                  >
                    in cycle
                  </span>
                ) : (
                  <span className="muted">–</span>
                )}
              </td>
              <td className="xsmall">
                {n.parse_status ?? "–"}
                {n.limitations.length ? (
                  <span className="muted"> · {n.limitations.length} limitation(s)</span>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function NodePanel({
  graph,
  byId,
  id,
  onSelect,
}: {
  graph: Graph;
  byId: Map<string, GraphNode>;
  id: string | null;
  onSelect: (id: string) => void;
}) {
  const n = id ? byId.get(id) : undefined;
  if (!n) {
    return (
      <div className="inspector-section">
        <h3>Select a module</h3>
        <p className="small muted">
          Click a node, or tab to it and press Enter, to see its path, what it imports, what imports it, and
          anything the parser could not handle.
        </p>
        {graph.cycles.length ? (
          <>
            <h3 style={{ marginTop: 16 }}>Runtime cycles</h3>
            <ol className="small" style={{ paddingLeft: 18, margin: 0, display: "grid", gap: 6 }}>
              {graph.cycles.map((c, i) => (
                <li key={i} className="mono xsmall">
                  {c.join(" → ")} → {c[0]}
                </li>
              ))}
            </ol>
          </>
        ) : null}
      </div>
    );
  }
  const outgoing = graph.edges.filter((e) => e.source === n.id).sort((a, b) => a.line - b.line);
  const incoming = graph.edges.filter((e) => e.target === n.id);
  const label = (nid: string | null) => {
    if (!nid) return null;
    const t = byId.get(nid);
    return t?.path ?? t?.key ?? nid;
  };
  return (
    <div>
      <div className="inspector-section">
        <div className="eyebrow">
          {n.kind === "file"
            ? `Module · ${n.language ?? "unknown language"}`
            : n.kind === "package"
              ? "External package"
              : "Runtime built-in"}
        </div>
        <h2 className="mono" style={{ fontSize: "var(--text-md)", overflowWrap: "anywhere" }}>
          {n.path ?? n.key}
        </h2>
        <dl className="meta-list xsmall" style={{ marginTop: 10 }}>
          <dt>Imported by</dt>
          <dd>{n.inbound}</dd>
          <dt>Imports</dt>
          <dd>{n.outbound}</dd>
          {n.kind === "file" ? (
            <>
              <dt>Parse status</dt>
              <dd>{n.parse_status ?? "not parsed"}</dd>
              <dt>In a cycle</dt>
              <dd>{n.in_cycle ? "Yes, runtime imports loop back to this module" : "No"}</dd>
            </>
          ) : null}
        </dl>
      </div>
      {n.kind === "file" ? (
        <div className="inspector-section">
          <h3>Parse limitations</h3>
          {n.limitations.length === 0 ? (
            <p className="small muted">None reported. Every import statement in this file was read.</p>
          ) : (
            <ul className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>
              {n.limitations.map((l, i) => (
                <li key={i}>
                  {l.message ?? l.kind ?? "Limitation"}
                  {l.line ? <span className="muted"> (line {l.line})</span> : null}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
      {n.kind === "file" ? (
        <div className="inspector-section">
          <h3>Imports ({outgoing.length})</h3>
          {outgoing.length === 0 ? (
            <p className="small muted">No import statements.</p>
          ) : (
            <ul className="import-list">
              {outgoing.map((e) => (
                <li key={e.id}>
                  <span>
                    <span className="spec">{e.specifier}</span>
                    <span className="muted">
                      {" "}
                      · line {e.line} · {e.import_kind}
                    </span>
                    <br />
                    {e.target ? (
                      <button className="link-button mono xsmall" onClick={() => onSelect(e.target!)}>
                        {label(e.target)}
                      </button>
                    ) : (
                      <span className="xsmall" style={{ color: "var(--danger)" }}>
                        unresolved{e.reason ? `: ${e.reason}` : ""}
                      </span>
                    )}
                  </span>
                  <span className="badge outline">{e.resolution}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
      <div className="inspector-section">
        <h3>Imported by ({incoming.length})</h3>
        {incoming.length === 0 ? (
          <p className="small muted">Nothing in the analysed files imports this.</p>
        ) : (
          <ul className="import-list">
            {incoming.map((e) => (
              <li key={e.id}>
                <span>
                  <button className="link-button mono xsmall" onClick={() => onSelect(e.source)}>
                    {label(e.source)}
                  </button>
                  <span className="muted xsmall">
                    {" "}
                    · line {e.line} · {e.import_kind}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {n.kind === "file" && n.path ? (
        <div className="inspector-section xsmall muted">Directory: {dirOf(n.path) || "(root)"}</div>
      ) : null}
    </div>
  );
}
