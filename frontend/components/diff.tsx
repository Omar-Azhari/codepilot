"use client";

import { Fragment, useMemo } from "react";

import { SEVERITY_LABEL, SKIP_REASON_LABEL } from "@/lib/format";
import type { DiffFileDetail, DiffRow, Occurrence } from "@/lib/types";

import { Callout, RuleMessage } from "./ui";

export type DiffView = "unified" | "split";

export function rowId(fileId: string, line: number): string {
  return `L-${fileId}-${line}`;
}

interface Placement {
  /** new-side line -> occurrences whose evidence covers it */
  evidence: Map<number, Occurrence[]>;
  /** new-side line after which annotation chips render */
  anchors: Map<number, Occurrence[]>;
  /** occurrences with no evidence line inside the shown rows */
  outside: Occurrence[];
}

function place(rows: DiffRow[], findings: Occurrence[]): Placement {
  const shown = new Set<number>();
  for (const r of rows) if (r.n !== null && r.t !== "del" && r.t !== "hunk") shown.add(r.n);
  const evidence = new Map<number, Occurrence[]>();
  const anchors = new Map<number, Occurrence[]>();
  const outside: Occurrence[] = [];
  for (const f of findings) {
    let last: number | null = null;
    for (let n = f.start_line; n <= f.end_line; n++) {
      if (!shown.has(n)) continue;
      evidence.set(n, [...(evidence.get(n) ?? []), f]);
      last = n;
    }
    if (last === null) outside.push(f);
    else anchors.set(last, [...(anchors.get(last) ?? []), f]);
  }
  return { evidence, anchors, outside };
}

function Marker({ t }: { t: DiffRow["t"] }) {
  if (t === "add")
    return (
      <>
        <span aria-hidden>+</span>
        <span className="visually-hidden">added</span>
      </>
    );
  if (t === "del")
    return (
      <>
        <span aria-hidden>−</span>
        <span className="visually-hidden">removed</span>
      </>
    );
  return null;
}

function EvidenceLabel({ list }: { list: Occurrence[] | undefined }) {
  if (!list?.length) return null;
  return <span className="visually-hidden"> Evidence for {list.map((f) => f.rule_id).join(", ")}.</span>;
}

function AnnotationRow({
  list,
  colSpan,
  selectedId,
  onSelect,
}: {
  list: Occurrence[];
  colSpan: number;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <tr className="anno">
      <td colSpan={colSpan}>
        <div style={{ display: "grid", gap: 4 }}>
          {list.map((f) => (
            <button
              key={f.finding_id}
              className="anno-chip"
              aria-pressed={selectedId === f.finding_id}
              onClick={() => onSelect(f.finding_id)}
              aria-label={`${SEVERITY_LABEL[f.severity]} ${f.rule_id}, ${f.title}, lines ${f.start_line} to ${f.end_line}. Open in inspector.`}
            >
              <span className={`badge sev sev-${f.severity}`}>{SEVERITY_LABEL[f.severity]}</span>
              <span className="rule">{f.rule_id}</span>
              <span className="msg">
                <RuleMessage text={f.message} />
              </span>
              {f.status !== "open" ? <span className={`badge st-${f.status}`}>{f.status}</span> : null}
            </button>
          ))}
        </div>
      </td>
    </tr>
  );
}

export function FileState({ file }: { file: DiffFileDetail }) {
  const reason = file.skip_reason ? (SKIP_REASON_LABEL[file.skip_reason] ?? file.skip_reason) : null;
  if (file.status === "binary")
    return (
      <div className="diff-state">
        <Callout tone="neutral" title="Binary file, not rendered.">
          CodePilot does not display or analyse binary content.{" "}
          {file.change_type === "added" ? "Added" : file.change_type === "deleted" ? "Deleted" : "Changed"} in
          this pull request.
        </Callout>
      </div>
    );
  if (file.status === "skipped")
    return (
      <div className="diff-state">
        <Callout tone="neutral" title="Skipped by ingestion rules.">
          This file was not rendered or analysed{reason ? `: ${reason}` : ""}. Skipped files are listed so
          nothing is hidden silently. Repository settings control exclusions.
        </Callout>
      </div>
    );
  if (file.status === "too_large")
    return (
      <div className="diff-state">
        <Callout tone="warn" title="File too large to render.">
          Over the per-file size limit, so neither the diff nor the analysis covers it.
        </Callout>
      </div>
    );
  if (file.rows.length === 0)
    return (
      <div className="diff-state">
        <Callout tone="neutral" title="No content changes.">
          {file.change_type === "renamed"
            ? `Renamed from ${file.old_path ?? "another path"} without changing its content.`
            : "Only metadata changed (for example the file mode). There are no lines to show."}
        </Callout>
      </div>
    );
  return null;
}

export function DiffTable({
  file,
  view,
  selectedId,
  onSelect,
  wrap = true,
}: {
  file: DiffFileDetail;
  view: DiffView;
  selectedId: string | null;
  onSelect: (id: string) => void;
  wrap?: boolean;
}) {
  const placement = useMemo(() => place(file.rows, file.findings), [file.rows, file.findings]);
  const selected = file.findings.find((f) => f.finding_id === selectedId) ?? null;
  const isFocused = (n: number | null) =>
    n !== null && !!selected && n >= selected.start_line && n <= selected.end_line;
  const caption = `Diff of ${file.path}, ${file.rows_shown} rows${file.status === "truncated" ? ` of ${file.total_rows}` : ""}, ${view} view`;

  if (view === "split") {
    const pairs = pairRows(file.rows);
    return (
      <table className={`diff${wrap ? "" : " nowrap"}`}>
        <caption className="visually-hidden">{caption}</caption>
        <colgroup>
          <col className="c-ln" />
          <col className="c-mk" />
          <col />
          <col className="c-ln" />
          <col className="c-mk" />
          <col />
        </colgroup>
        <thead className="visually-hidden">
          <tr>
            <th scope="col">Old line</th>
            <th scope="col">Change</th>
            <th scope="col">Old code</th>
            <th scope="col">New line</th>
            <th scope="col">Change</th>
            <th scope="col">New code</th>
          </tr>
        </thead>
        <tbody>
          {pairs.map((p, i) => {
            if (p.hunk)
              return (
                <tr key={i} className="d-hunk">
                  <td colSpan={6}>{p.hunk.s}</td>
                </tr>
              );
            const l = p.left;
            const r = p.right;
            const rn = r?.n ?? null;
            const ev = rn !== null ? placement.evidence.get(rn) : undefined;
            const anchor = rn !== null ? placement.anchors.get(rn) : undefined;
            const lc = l ? (l.t === "del" ? "d-del" : "") : "";
            const rc = r ? (r.t === "add" ? "d-add" : "") : "";
            return (
              <Fragment key={i}>
                <tr id={rn !== null && r?.t !== "del" ? rowId(file.id, rn) : undefined}>
                  {l ? (
                    <>
                      <td
                        className={`ln ${lc ? "d-del-ln" : ""}`}
                        style={
                          lc ? { background: "var(--diff-del-num)", color: "var(--diff-del-ink)" } : undefined
                        }
                      >
                        {l.o}
                      </td>
                      <td
                        className="mk"
                        style={
                          lc ? { background: "var(--diff-del-bg)", color: "var(--diff-del-ink)" } : undefined
                        }
                      >
                        <Marker t={l.t} />
                      </td>
                      <td className="code" style={lc ? { background: "var(--diff-del-bg)" } : undefined}>
                        {l.s || " "}
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="ln empty-side" />
                      <td className="mk empty-side" />
                      <td className="code empty-side" />
                    </>
                  )}
                  {r ? (
                    <>
                      <td
                        className={`ln${ev ? " ev" : ""}`}
                        style={
                          !ev && rc
                            ? { background: "var(--diff-add-num)", color: "var(--diff-add-ink)" }
                            : undefined
                        }
                      >
                        {r.n}
                      </td>
                      <td
                        className="mk"
                        style={
                          rc ? { background: "var(--diff-add-bg)", color: "var(--diff-add-ink)" } : undefined
                        }
                      >
                        <Marker t={r.t} />
                      </td>
                      <td
                        className={`code${ev ? " ev" : ""}${isFocused(rn) ? " focused" : ""}`}
                        style={rc ? { backgroundColor: "var(--diff-add-bg)" } : undefined}
                      >
                        {r.s || " "}
                        <EvidenceLabel list={ev} />
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="ln empty-side" />
                      <td className="mk empty-side" />
                      <td className="code empty-side" />
                    </>
                  )}
                </tr>
                {anchor ? (
                  <AnnotationRow list={anchor} colSpan={6} selectedId={selectedId} onSelect={onSelect} />
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    );
  }

  return (
    <table className={`diff${wrap ? "" : " nowrap"}`}>
      <caption className="visually-hidden">{caption}</caption>
      <colgroup>
        <col className="c-ln" />
        <col className="c-ln" />
        <col className="c-mk" />
        <col />
      </colgroup>
      <thead className="visually-hidden">
        <tr>
          <th scope="col">Old line</th>
          <th scope="col">New line</th>
          <th scope="col">Change</th>
          <th scope="col">Code</th>
        </tr>
      </thead>
      <tbody>
        {file.rows.map((r, i) => {
          if (r.t === "hunk")
            return (
              <tr key={i} className="d-hunk">
                <td colSpan={4}>{r.s}</td>
              </tr>
            );
          const n = r.t === "del" ? null : r.n;
          const ev = n !== null ? placement.evidence.get(n) : undefined;
          const anchor = n !== null ? placement.anchors.get(n) : undefined;
          return (
            <Fragment key={i}>
              <tr
                id={n !== null ? rowId(file.id, n) : undefined}
                className={`${r.t === "add" ? "d-add" : r.t === "del" ? "d-del" : ""}${ev ? " ev" : ""}${isFocused(n) ? " focused" : ""}`}
              >
                <td className="ln">{r.o}</td>
                <td className={`ln${ev ? " ln-n" : ""}`}>{r.n}</td>
                <td className="mk">
                  <Marker t={r.t} />
                </td>
                <td className="code">
                  {r.s || " "}
                  <EvidenceLabel list={ev} />
                </td>
              </tr>
              {anchor ? (
                <AnnotationRow list={anchor} colSpan={4} selectedId={selectedId} onSelect={onSelect} />
              ) : null}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

export function OutsideFindings({
  file,
  selectedId,
  onSelect,
}: {
  file: DiffFileDetail;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { outside } = useMemo(() => place(file.rows, file.findings), [file.rows, file.findings]);
  if (!outside.length) return null;
  return (
    <div
      style={{
        padding: "8px 14px",
        borderBottom: "1px solid var(--rule-1)",
        background: "var(--surface-panel)",
      }}
    >
      <div className="xsmall muted" style={{ marginBottom: 6 }}>
        {outside.length === 1 ? "1 finding is" : `${outside.length} findings are`} in this file but outside
        the lines shown in the diff. Open in the inspector to read the source.
      </div>
      <div style={{ display: "grid", gap: 4 }}>
        {outside.map((f) => (
          <button
            key={f.finding_id}
            className="anno-chip"
            aria-pressed={selectedId === f.finding_id}
            onClick={() => onSelect(f.finding_id)}
          >
            <span className={`badge sev sev-${f.severity}`}>{SEVERITY_LABEL[f.severity]}</span>
            <span className="rule">{f.rule_id}</span>
            <span className="msg">
              line {f.start_line}: <RuleMessage text={f.message} />
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

interface Pair {
  hunk?: DiffRow;
  left?: DiffRow;
  right?: DiffRow;
}

/** Pair deletions with the additions that follow them, the way side-by-side review tools do. */
export function pairRows(rows: DiffRow[]): Pair[] {
  const out: Pair[] = [];
  let dels: DiffRow[] = [];
  let adds: DiffRow[] = [];
  const flush = () => {
    const n = Math.max(dels.length, adds.length);
    for (let i = 0; i < n; i++) out.push({ left: dels[i], right: adds[i] });
    dels = [];
    adds = [];
  };
  for (const r of rows) {
    if (r.t === "del") {
      if (adds.length) flush();
      dels.push(r);
    } else if (r.t === "add") {
      adds.push(r);
    } else {
      flush();
      if (r.t === "hunk") out.push({ hunk: r });
      else out.push({ left: r, right: r });
    }
  }
  flush();
  return out;
}
