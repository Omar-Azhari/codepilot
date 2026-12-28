"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { RunButton } from "@/components/run-dialog";
import { useRepo } from "@/components/shell";
import { Callout, Empty, ErrorState, Loading, Sha, Time } from "@/components/ui";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import type { Dependencies, Dependency } from "@/lib/types";

const RESOLUTION: Record<string, { label: string; tone: string; hint: string }> = {
  resolved: {
    label: "Matches lock",
    tone: "run-completed",
    hint: "The lockfile version satisfies the declared range.",
  },
  drift: {
    label: "Lock drift",
    tone: "run-failed",
    hint: "The lockfile version does not satisfy the declared range.",
  },
  missing_in_lock: {
    label: "Not in lock",
    tone: "run-outdated",
    hint: "Declared in the manifest but absent from the lockfile.",
  },
  no_lockfile: {
    label: "No lockfile",
    tone: "run-outdated",
    hint: "No lockfile was found next to this manifest.",
  },
  dist_tag: {
    label: "Dist-tag",
    tone: "run-outdated",
    hint: "Declared as a tag such as latest, so the version is whatever is newest.",
  },
  non_registry: {
    label: "Non-registry",
    tone: "run-cancelled",
    hint: "Git, file, link or workspace source: not compared.",
  },
  unparseable_range: {
    label: "Unparsed range",
    tone: "run-cancelled",
    hint: "The declared range could not be parsed as semver.",
  },
};

const ADVISORY: Record<string, { label: string; cls: string }> = {
  unknown: { label: "Unknown", cls: "run-cancelled" },
  none_reported: { label: "None reported", cls: "run-completed" },
  affected: { label: "Advisory", cls: "run-failed" },
};

const TYPE_ORDER = ["prod", "dev", "peer", "optional"];

export default function DependenciesPage() {
  const repo = useRepo();
  const q = useQuery({
    queryKey: ["deps", repo.id],
    queryFn: () => api.get<Dependencies>(`/repositories/${repo.id}/dependencies`),
  });
  const [type, setType] = useState("");
  const [onlyIssues, setOnlyIssues] = useState(false);
  const items = useMemo(() => {
    let list = q.data?.items ?? [];
    if (type) list = list.filter((d) => d.dependency_type === type);
    if (onlyIssues)
      list = list.filter((d) => d.resolution_status !== "resolved" || d.advisory_status === "affected");
    // Production dependencies first, then dev, peer and optional; alphabetical within each type.
    const rank = (t: string) => {
      const i = TYPE_ORDER.indexOf(t);
      return i === -1 ? TYPE_ORDER.length : i;
    };
    return [...list].sort(
      (a, b) => rank(a.dependency_type) - rank(b.dependency_type) || a.name.localeCompare(b.name),
    );
  }, [q.data, type, onlyIssues]);
  const types = [...new Set((q.data?.items ?? []).map((d) => d.dependency_type))].sort();
  const manifests = useMemo(() => {
    const m = new Map<string, Dependency[]>();
    for (const d of items) m.set(d.manifest_path, [...(m.get(d.manifest_path) ?? []), d]);
    return [...m.entries()];
  }, [items]);

  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <h1>Dependencies</h1>
          <p className="lede">
            Declared ranges from <span className="mono">package.json</span> compared with versions resolved in
            the lockfile. Nothing is installed; manifests and lockfiles are read as data.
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
          <Empty title="No dependency data yet" actions={<RunButton />}>
            Run an analysis on the default branch to parse manifests and lockfiles.
          </Empty>
        </section>
      ) : (
        <div className="stack">
          <Callout
            tone={q.data.advisory_configured ? "info" : "warn"}
            title={
              q.data.advisory_configured
                ? `Advisories from ${q.data.advisory_source}.`
                : "No advisory feed configured."
            }
          >
            {q.data.advisory_configured
              ? "Advisory status reflects the last lookup for each resolved version. A package with no match shows None reported, which is not a guarantee it is safe."
              : "Advisory status is Unknown for every package. CodePilot does not call any vulnerability service unless a server operator configures one and a workspace owner enables lookups. Unknown never means safe."}
          </Callout>
          <div className="row xsmall muted" style={{ gap: 14 }}>
            <span>
              Run #{q.data.run.number} at <Sha sha={q.data.run.commit_sha} />,{" "}
              <Time iso={q.data.run.finished_at} />
            </span>
            <span>{num(q.data.items.length)} direct dependencies</span>
            <span>{num(q.data.transitive)} transitive entries in lockfiles (listed in counts only)</span>
          </div>
          {q.data.notes.length ? (
            <Callout tone="neutral" title="Parse notes.">
              {q.data.notes.join(" ")}
            </Callout>
          ) : null}
          <div>
            <div className="filterbar">
              <label className="xsmall muted" htmlFor="dep-type">
                Type
              </label>
              <select
                id="dep-type"
                className="select select-sm"
                style={{ width: "auto" }}
                value={type}
                onChange={(e) => setType(e.target.value)}
              >
                <option value="">All</option>
                {types.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
              <button
                className="toggle-chip"
                aria-pressed={onlyIssues}
                onClick={() => setOnlyIssues(!onlyIssues)}
              >
                Only drift and advisories
              </button>
            </div>
            <section className="panel" aria-label="Dependencies by manifest">
              {manifests.length === 0 ? (
                <Empty title="No dependencies match" />
              ) : (
                manifests.map(([path, deps]) => (
                  <div key={path}>
                    <div className="panel-header" style={{ background: "var(--surface-page)" }}>
                      <h2 className="panel-title mono" style={{ fontSize: "var(--text-sm)" }}>
                        {path}
                      </h2>
                      <span className="panel-note">
                        Lockfile: <span className="mono">{deps[0]?.lockfile_path ?? "none found"}</span>
                      </span>
                    </div>
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Package</th>
                            <th scope="col">Type</th>
                            <th scope="col">Declared</th>
                            <th scope="col">Resolved</th>
                            <th scope="col">Lock check</th>
                            <th scope="col">Advisory</th>
                          </tr>
                        </thead>
                        <tbody>
                          {deps.map((d) => {
                            const r = RESOLUTION[d.resolution_status] ?? {
                              label: d.resolution_status,
                              tone: "run-cancelled",
                              hint: "",
                            };
                            const a = ADVISORY[d.advisory_status]!;
                            return (
                              <tr key={d.id}>
                                <td>
                                  <span className="mono" style={{ fontWeight: 500 }}>
                                    {d.name}
                                  </span>
                                  {d.manifest_line ? (
                                    <div className="cell-sub">line {d.manifest_line}</div>
                                  ) : null}
                                </td>
                                <td className="xsmall">{d.dependency_type}</td>
                                <td className="mono xsmall">{d.declared}</td>
                                <td className="mono xsmall">
                                  {d.resolved_version ?? <span className="muted">–</span>}
                                </td>
                                <td>
                                  <span className={`badge ${r.tone}`} title={r.hint}>
                                    {r.label}
                                  </span>
                                </td>
                                <td>
                                  <span className={`badge ${a.cls}`} title={d.advisory_note ?? undefined}>
                                    {a.label}
                                  </span>
                                  {d.advisory_ids.length ? (
                                    <div className="cell-sub mono">{d.advisory_ids.join(", ")}</div>
                                  ) : null}
                                  {d.advisory_fetched_at ? (
                                    <div className="cell-sub">
                                      checked <Time iso={d.advisory_fetched_at} />
                                    </div>
                                  ) : null}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ))
              )}
            </section>
          </div>
        </div>
      )}
    </main>
  );
}
