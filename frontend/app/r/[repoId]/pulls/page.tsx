"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { PullSize, PullStatus } from "@/components/pulls";
import { useRepo } from "@/components/shell";
import { Empty, ErrorState, Loading, Pager, Sha, Time } from "@/components/ui";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import type { Page, Pull } from "@/lib/types";

const STATES = [
  { key: "open", label: "Open" },
  { key: "merged", label: "Merged" },
  { key: "closed", label: "Closed" },
  { key: "all", label: "All" },
] as const;

export default function PullsPage() {
  const repo = useRepo();
  const [state, setState] = useState<string>("open");
  const [page, setPage] = useState(1);
  const q = useQuery({
    queryKey: ["pulls", repo.id, state, page],
    queryFn: () =>
      api.get<Page<Pull>>(`/repositories/${repo.id}/pulls`, {
        state: state === "all" ? undefined : state,
        page,
        page_size: 25,
      }),
    refetchInterval: (query) =>
      query.state.data?.items.some((p) => p.analysis_status === "queued" || p.analysis_status === "running")
        ? 3000
        : false,
  });

  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <h1>Pull requests</h1>
          <p className="lede">
            {repo.synthetic
              ? "Synthetic pull requests from the fixture adapter. Authors are fictional."
              : "Read from GitHub. CodePilot never posts comments or reviews."}{" "}
            Open one to read the diff with its findings.
          </p>
        </div>
      </header>

      <div className="filterbar" role="group" aria-label="Filter pull requests">
        <div className="segmented" role="group" aria-label="State">
          {STATES.map((s) => (
            <button
              key={s.key}
              aria-pressed={state === s.key}
              onClick={() => {
                setState(s.key);
                setPage(1);
              }}
            >
              {s.label}
            </button>
          ))}
        </div>
        <span className="spacer" />
        {q.data ? <span className="xsmall muted num">{num(q.data.total)} pull requests</span> : null}
      </div>
      <section className="panel" aria-label="Pull requests">
        {q.isPending ? (
          <div style={{ padding: 14 }}>
            <Loading />
          </div>
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : q.data.items.length === 0 ? (
          <Empty title={state === "open" ? "No open pull requests" : "No pull requests"}>
            {state === "open" ? "Nothing is waiting for review." : "Try another filter."}
          </Empty>
        ) : (
          <>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Title</th>
                    <th scope="col">Author</th>
                    <th scope="col">Branch</th>
                    <th scope="col" className="num">
                      Size
                    </th>
                    <th scope="col">Analysis</th>
                    <th
                      scope="col"
                      className="num"
                      title="Findings on changed lines / all findings in the PR run"
                    >
                      Findings
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {q.data.items.map((p) => (
                    <tr key={p.id}>
                      <td style={{ minWidth: 260 }}>
                        <Link className="cell-title" href={`/r/${repo.id}/pulls/${p.number}`}>
                          <span className="muted num">#{p.number}</span> {p.title}
                        </Link>
                        <div className="cell-sub">
                          {p.state} · opened <Time iso={p.created_at} />
                        </div>
                      </td>
                      <td className="nowrap">{p.author}</td>
                      <td>
                        <span className="mono xsmall">
                          {p.head_branch} <span className="muted">into</span> {p.base_branch}
                        </span>
                        <div className="cell-sub">
                          head <Sha sha={p.head_sha} />
                        </div>
                      </td>
                      <td className="num nowrap mono xsmall">
                        <PullSize pull={p} />
                      </td>
                      <td>
                        <PullStatus pull={p} />
                      </td>
                      <td className="num nowrap">
                        {p.findings_total === null ? (
                          <span className="muted">–</span>
                        ) : (
                          <>
                            <strong style={{ fontWeight: 600 }}>{num(p.findings_in_changes)}</strong>
                            <span className="muted"> / {num(p.findings_total)}</span>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} pageSize={25} total={q.data.total} onPage={setPage} />
          </>
        )}
      </section>
      <p className="xsmall muted" style={{ marginTop: 10 }}>
        Findings column: findings on lines this pull request changed, then all findings the PR run reported.
        Dash means not analysed at the current head.
      </p>
    </main>
  );
}
