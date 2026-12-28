"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { RunButton } from "@/components/run-dialog";
import { useRepo } from "@/components/shell";
import { Empty, ErrorState, Loading, Pager, RunBadge, Sha, Time } from "@/components/ui";
import { api } from "@/lib/api";
import { duration, num } from "@/lib/format";
import type { Page, Run } from "@/lib/types";

const STATUS = ["", "queued", "running", "completed", "failed", "cancelled"] as const;

export default function RunsPage() {
  const repo = useRepo();
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(1);
  const q = useQuery({
    queryKey: ["runs", repo.id, status, kind, page],
    queryFn: () =>
      api.get<Page<Run>>(`/repositories/${repo.id}/runs`, {
        status: status || undefined,
        kind: kind || undefined,
        page,
        page_size: 25,
      }),
    refetchInterval: (query) =>
      query.state.data?.items.some((r) => r.status === "queued" || r.status === "running") ? 2500 : false,
  });
  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <h1>Runs</h1>
          <p className="lede">
            Each run analyses one exact commit through fixed stages. A worker claims it from the queue; you
            can cancel a queued or running run and retry a failed one.
          </p>
        </div>
        <div className="page-actions">
          <RunButton />
        </div>
      </header>
      <div className="filterbar">
        <label className="xsmall muted" htmlFor="run-status">
          Status
        </label>
        <select
          id="run-status"
          className="select select-sm"
          style={{ width: "auto" }}
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setPage(1);
          }}
        >
          {STATUS.map((s) => (
            <option key={s} value={s}>
              {s ? s[0]!.toUpperCase() + s.slice(1) : "Any"}
            </option>
          ))}
        </select>
        <label className="xsmall muted" htmlFor="run-kind">
          Kind
        </label>
        <select
          id="run-kind"
          className="select select-sm"
          style={{ width: "auto" }}
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setPage(1);
          }}
        >
          <option value="">Any</option>
          <option value="branch">Branch</option>
          <option value="pull_request">Pull request</option>
        </select>
        <span className="spacer" />
        {q.data ? <span className="xsmall muted">{num(q.data.total)} runs</span> : null}
      </div>
      <section className="panel" aria-label="Runs">
        {q.isPending ? (
          <div style={{ padding: 14 }}>
            <Loading />
          </div>
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : q.data.items.length === 0 ? (
          <Empty title="No runs match" actions={<RunButton />}>
            Queue a run to analyse a commit.
          </Empty>
        ) : (
          <>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Run</th>
                    <th scope="col">Target</th>
                    <th scope="col">Status</th>
                    <th scope="col">Trigger</th>
                    <th scope="col" className="num">
                      Findings
                    </th>
                    <th scope="col" className="num">
                      Duration
                    </th>
                    <th scope="col">Requested</th>
                  </tr>
                </thead>
                <tbody>
                  {q.data.items.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <Link className="cell-title" href={`/r/${repo.id}/runs/${r.id}`}>
                          #{r.number}
                        </Link>
                        {r.retried_from_id ? <div className="cell-sub">retry</div> : null}
                      </td>
                      <td>
                        <span className="mono xsmall">
                          {r.kind === "pull_request" ? `PR #${r.pull_request_number}` : r.ref}
                        </span>
                        <div className="cell-sub">
                          <Sha sha={r.commit_sha} />
                        </div>
                      </td>
                      <td>
                        <RunBadge status={r.status} />
                        {r.error_code ? <div className="cell-sub mono">{r.error_code}</div> : null}
                      </td>
                      <td className="xsmall">
                        {r.trigger}
                        {r.requested_by_name ? <div className="cell-sub">{r.requested_by_name}</div> : null}
                      </td>
                      <td className="num">
                        {r.stats?.findings ? (
                          <>
                            {num(r.stats.findings.total)}
                            {r.stats.findings.new || r.stats.findings.resolved ? (
                              <div className="cell-sub">
                                +{num(r.stats.findings.new ?? 0)} new · {num(r.stats.findings.resolved ?? 0)}{" "}
                                resolved
                              </div>
                            ) : null}
                          </>
                        ) : (
                          <span className="muted">–</span>
                        )}
                      </td>
                      <td className="num xsmall">{duration(r.duration_ms)}</td>
                      <td className="xsmall nowrap">
                        <Time iso={r.created_at} />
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
    </main>
  );
}
