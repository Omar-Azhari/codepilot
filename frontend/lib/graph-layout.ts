// Layouts for the import graph. Both are deterministic: the same graph always gives the same picture.
// They position nodes only; every edge drawn comes from a parsed import statement.

export interface LNode {
  id: string;
  label: string;
  sub: string;
  kind: "file" | "package" | "builtin" | "unresolved";
}
export interface LEdge {
  id: string;
  source: string;
  target: string;
}
export interface Pos {
  x: number;
  y: number;
}

export const NODE_W = 172;
export const NODE_H = 36;
const GAP_X = 28;
const GAP_Y = 64;

/** Longest-path layering (importers above what they import), cycles broken by DFS back edges, barycentre ordering. */
export function layered(nodes: LNode[], edges: LEdge[]): Map<string, Pos> {
  const ids = nodes.map((n) => n.id);
  const out = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const e of edges)
    if (out.has(e.source) && out.has(e.target) && e.source !== e.target) out.get(e.source)!.push(e.target);
  for (const list of out.values()) list.sort();

  // Remove back edges so layering terminates.
  const state = new Map<string, 0 | 1 | 2>();
  const dag = new Map<string, string[]>(ids.map((id) => [id, []]));
  const visit = (v: string) => {
    state.set(v, 1);
    for (const w of out.get(v)!) {
      const s = state.get(w) ?? 0;
      if (s === 1) continue; // back edge: part of a cycle
      dag.get(v)!.push(w);
      if (s === 0) visit(w);
    }
    state.set(v, 2);
  };
  const sorted = [...ids].sort();
  for (const id of sorted) if (!state.get(id)) visit(id);

  const indeg = new Map<string, number>(ids.map((id) => [id, 0]));
  for (const [, ws] of dag) for (const w of ws) indeg.set(w, (indeg.get(w) ?? 0) + 1);
  const layer = new Map<string, number>(ids.map((id) => [id, 0]));
  const queue = sorted.filter((id) => indeg.get(id) === 0);
  while (queue.length) {
    const v = queue.shift()!;
    for (const w of dag.get(v)!) {
      layer.set(w, Math.max(layer.get(w)!, layer.get(v)! + 1));
      indeg.set(w, indeg.get(w)! - 1);
      if (indeg.get(w) === 0) queue.push(w);
    }
  }
  // Packages and unresolved specifiers sit on the bottom row: they are leaves by definition.
  const kind = new Map(nodes.map((n) => [n.id, n.kind]));
  const fileMax = Math.max(0, ...ids.filter((id) => kind.get(id) === "file").map((id) => layer.get(id)!));
  for (const id of ids) if (kind.get(id) !== "file") layer.set(id, fileMax + 1);

  const rows = new Map<number, string[]>();
  for (const id of sorted) rows.set(layer.get(id)!, [...(rows.get(layer.get(id)!) ?? []), id]);
  const labelOf = new Map(nodes.map((n) => [n.id, `${n.sub}/${n.label}`]));
  for (const r of rows.values()) r.sort((a, b) => labelOf.get(a)!.localeCompare(labelOf.get(b)!));

  const preds = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const [v, ws] of out) for (const w of ws) preds.get(w)!.push(v);
  const layers = [...rows.keys()].sort((a, b) => a - b);
  const index = new Map<string, number>();
  const reindex = () => {
    for (const l of layers) rows.get(l)!.forEach((id, i) => index.set(id, i));
  };
  reindex();
  for (let sweep = 0; sweep < 4; sweep++) {
    for (const l of layers.slice(1)) {
      const r = rows.get(l)!;
      const bc = new Map(
        r.map((id) => {
          const ps = preds.get(id)!.filter((p) => layer.get(p)! < l);
          return [id, ps.length ? ps.reduce((a, p) => a + index.get(p)!, 0) / ps.length : index.get(id)!];
        }),
      );
      r.sort((a, b) => bc.get(a)! - bc.get(b)! || labelOf.get(a)!.localeCompare(labelOf.get(b)!));
      reindex();
    }
  }

  const widest = Math.max(1, ...[...rows.values()].map((r) => r.length));
  const totalW = widest * (NODE_W + GAP_X);
  const pos = new Map<string, Pos>();
  for (const l of layers) {
    const r = rows.get(l)!;
    const rowW = r.length * (NODE_W + GAP_X);
    const x0 = (totalW - rowW) / 2;
    r.forEach((id, i) => pos.set(id, { x: x0 + i * (NODE_W + GAP_X), y: l * (NODE_H + GAP_Y) }));
  }
  return pos;
}

/** Small spring simulation seeded from the layered positions: groups tightly coupled modules. */
export function force(nodes: LNode[], edges: LEdge[], seed: Map<string, Pos>): Map<string, Pos> {
  const ids = nodes.map((n) => n.id);
  const p = new Map(ids.map((id) => [id, { ...(seed.get(id) ?? { x: 0, y: 0 }) }]));
  const links = edges.filter((e) => p.has(e.source) && p.has(e.target) && e.source !== e.target);
  const k = 190;
  for (let iter = 0; iter < 260; iter++) {
    const temp = 18 * (1 - iter / 260) + 0.5;
    const disp = new Map(ids.map((id) => [id, { x: 0, y: 0 }]));
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const a = p.get(ids[i]!)!;
        const b = p.get(ids[j]!)!;
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        if (dx === 0 && dy === 0) {
          dx = 0.01 * (i - j);
          dy = 0.01;
        }
        const d2 = Math.max(dx * dx + dy * dy, 100);
        const f = (k * k) / d2;
        const d = Math.sqrt(d2);
        const da = disp.get(ids[i]!)!;
        const db = disp.get(ids[j]!)!;
        da.x += (dx / d) * f;
        da.y += (dy / d) * f;
        db.x -= (dx / d) * f;
        db.y -= (dy / d) * f;
      }
    }
    for (const e of links) {
      const a = p.get(e.source)!;
      const b = p.get(e.target)!;
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const d = Math.max(Math.sqrt(dx * dx + dy * dy), 1);
      const f = (d * d) / k / 6;
      disp.get(e.source)!.x -= (dx / d) * f;
      disp.get(e.source)!.y -= (dy / d) * f;
      disp.get(e.target)!.x += (dx / d) * f;
      disp.get(e.target)!.y += (dy / d) * f;
    }
    for (const id of ids) {
      const d = disp.get(id)!;
      const len = Math.max(Math.sqrt(d.x * d.x + d.y * d.y), 0.01);
      const pt = p.get(id)!;
      pt.x += (d.x / len) * Math.min(len, temp * 10);
      pt.y += (d.y / len) * Math.min(len, temp * 10);
    }
  }
  const minX = Math.min(...[...p.values()].map((v) => v.x));
  const minY = Math.min(...[...p.values()].map((v) => v.y));
  for (const v of p.values()) {
    v.x -= minX;
    v.y -= minY;
  }
  return p;
}

export function bounds(pos: Map<string, Pos>): { w: number; h: number } {
  let w = 0;
  let h = 0;
  for (const v of pos.values()) {
    w = Math.max(w, v.x + NODE_W);
    h = Math.max(h, v.y + NODE_H);
  }
  return { w, h };
}

/** Edge path from the bottom of the source box to the top of the target box (or sideways on the same row). */
export function edgePath(a: Pos, b: Pos): string {
  const ax = a.x + NODE_W / 2;
  const bx = b.x + NODE_W / 2;
  if (Math.abs(a.y - b.y) < 4) {
    const y = a.y + NODE_H / 2;
    const dir = bx > ax ? 1 : -1;
    const sx = ax + (dir * NODE_W) / 2;
    const tx = bx - (dir * NODE_W) / 2;
    return `M${sx},${y} C${sx + dir * 30},${y - 34} ${tx - dir * 30},${y - 34} ${tx},${y}`;
  }
  if (b.y > a.y) {
    const sy = a.y + NODE_H;
    const ty = b.y;
    const my = (sy + ty) / 2;
    return `M${ax},${sy} C${ax},${my} ${bx},${my} ${bx},${ty}`;
  }
  // Upward edge (a back edge in a cycle): leave from the top and enter from the bottom.
  const sy = a.y;
  const ty = b.y + NODE_H;
  return `M${ax},${sy} C${ax + 40},${sy - 50} ${bx + 40},${ty + 50} ${bx},${ty}`;
}
