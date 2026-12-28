"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { PullSize, PullStatus } from "@/components/pulls";
import { RunButton } from "@/components/run-dialog";
import { useRepo } from "@/components/shell";
import { Callout, Empty, ErrorState, Loading, Panel, RunBadge, Sha, Time } from "@/components/ui";
import { api } from "@/lib/api";
import { CATEGORY_LABEL, duration, num, SEVERITIES, SEVERITY_LABEL, shortSha } from "@/lib/format";
import type { Overview } from "@/lib/types";

const SEV_COLOR: Record<string, string> = {
  high: "var(--sev-high)",
  medium: "var(--sev-medium)",
  low: "var(--sev-low)",
  info: "var(--sev-info)",
};

export default function OverviewPage() {
  const repo = useRepo();
  const q = useQuery({
    queryKey: ["overview", repo.id],
    queryFn: () => api.get<Overview>(`/repositories/${repo.id}/overview`),
    refetchInterval: repo.freshness.state === "analysing" ? 4000 : false,
  });

  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <div className="eyebrow">
            {repo.synthetic ? "Synthetic fixture repository" : "GitHub repository, read-only"} ·{" "}
            <span className="mono">{repo.provider_ref}</span>
          </div>
          <h1>{repo.name}</h1>
          {repo.description ? <p className="lede">{repo.description}</p> : null}
        </div>
        <div className="page-actions">
          <Link className="btn" href={`/r/${repo.id}/findings`}>
            Triage findings
          </Link>
          <RunButton />
        </div>
      </header>

      <FreshnessCallout />

      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : (
        <div className="grid-2" style={{ marginTop: "var(--s-5)" }}>
          <div className="stack">
            <ReviewQueue data={q.data} />
            <FindingsBreakdown data={q.data} />
          </div>
          <div className="stack">
            <MetadataPanel data={q.data} />
            <ChangedAreas data={q.data} />
            <RecentRuns data={q.data} />
          </div>
        </div>
      )}
    </main>
  );
}

function FreshnessCallout() {
  const repo = useRepo();
  const f = repo.freshness;
  const tone = f.state === "current" ? "ok" : f.state === "analysing" ? "info" : "warn";
  const title =
    f.state === "current"
      ? "Index is current."
      : f.state === "analysing"
        ? "Analysis in progress."
        : f.state === "stale"
          ? "Index is behind the branch."
          : "Not analysed yet.";
  return (
    <Callout
      tone={tone}
      title={title}
      action={
        f.state === "stale" || f.state === "never_analysed" ? (
          <RunButton label="Analyse head" size="sm" primary={false} />
        ) : null
      }
    >
      {f.message}
      {f.analysed_sha ? (
        <>
          {" "}
          Analysed <Sha sha={f.analysed_sha} />
          {f.head_sha && f.head_sha !== f.analysed_sha ? (
            <>
              , branch head <Sha sha={f.head_sha} />
            </>
          ) : null}
          .
        </>
      ) : null}
    </Callout>
  );
}

function ReviewQueue({ data }: { data: Overview }) {
  const repo = useRepo();
  return (
    <Panel
      id="queue"
      title="Pull request review queue"
      note="Open pull requests, newest first. In changes counts findings on lines each PR changes, from its latest run."
      actions={
        <Link className="small" href={`/r/${repo.id}/pulls`}>
          All pull requests
        </Link>
      }
      tight
    >
      {data.review_queue.length === 0 ? (
        <Empty title="Nothing waiting for review">No open pull requests in this repository.</Empty>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Pull request</th>
                <th scope="col">Analysis</th>
                <th scope="col" className="num">
                  Size
                </th>
                <th scope="col" className="num">
                  In changes
                </th>
              </tr>
            </thead>
            <tbody>
              {data.review_queue.map((p) => (
                <tr key={p.id}>
                  <td>
                    <Link className="cell-title" href={`/r/${repo.id}/pulls/${p.number}`}>
                      #{p.number} {p.title}
                    </Link>
                    <div className="cell-sub">
                      <span className="mono">{p.head_branch}</span> · {p.author} · opened{" "}
                      <Time iso={p.created_at} />
                    </div>
                  </td>
                  <td>
                    <PullStatus pull={p} />
                  </td>
                  <td className="num nowrap mono xsmall">
                    <PullSize pull={p} />
                  </td>
                  <td className="num">
                    {p.findings_in_changes === null ? (
                      <span className="muted">–</span>
                    ) : (
                      num(p.findings_in_changes)
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function Bars({
  rows,
  label,
  colorFor,
  labelFor,
}: {
  rows: { key: string; count: number }[];
  label: string;
  colorFor: (k: string) => string;
  labelFor: (k: string) => string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <dl className="bars" aria-label={label}>
      {rows.map((r) => (
        <div className="bar-row" key={r.key}>
          <dt>{labelFor(r.key)}</dt>
          <div className="bar-track" aria-hidden style={{ color: colorFor(r.key) }}>
            <div
              className="bar-fill"
              style={{ width: `${(r.count / max) * 100}%`, display: r.count ? "block" : "none" }}
            />
          </div>
          <dd>{num(r.count)}</dd>
        </div>
      ))}
    </dl>
  );
}

function FindingsBreakdown({ data }: { data: Overview }) {
  const repo = useRepo();
  const sev = SEVERITIES.map((k) => ({
    key: k,
    count: data.findings_by_severity.find((r) => r.key === k)?.count ?? 0,
  }));
  const total = sev.reduce((a, r) => a + r.count, 0);
  return (
    <Panel
      id="breakdown"
      title="Open findings"
      note={data.findings_basis}
      foot={
        <>
          Unit: open findings (status open or acknowledged). Source: deterministic and heuristic rules, run{" "}
          {data.latest_run
            ? `#${data.latest_run.number} at ${shortSha(data.latest_run.commit_sha)}`
            : "none yet"}
          . Not a measure of code quality or security coverage.
        </>
      }
    >
      {total === 0 ? (
        <Empty title="No open findings">
          {data.latest_run
            ? "The latest analysis produced no open findings."
            : "Run an analysis to see findings."}
        </Empty>
      ) : (
        <div
          className="grid-2"
          style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: "var(--s-6)" }}
        >
          <div>
            <h3 className="small" style={{ marginBottom: 10 }}>
              By severity <span className="muted">· {num(total)} total</span>
            </h3>
            <Bars
              rows={sev}
              label="Open findings by severity"
              colorFor={(k) => SEV_COLOR[k] ?? "var(--ink-3)"}
              labelFor={(k) => SEVERITY_LABEL[k] ?? k}
            />
          </div>
          <div>
            <h3 className="small" style={{ marginBottom: 10 }}>
              By category
            </h3>
            <Bars
              rows={data.findings_by_category}
              label="Open findings by category"
              colorFor={() => "var(--ink-3)"}
              labelFor={(k) => CATEGORY_LABEL[k] ?? k}
            />
          </div>
        </div>
      )}
      <div style={{ marginTop: 14 }}>
        <Link className="small" href={`/r/${repo.id}/findings`}>
          Open the triage table
        </Link>
      </div>
    </Panel>
  );
}

function MetadataPanel({ data }: { data: Overview }) {
  const repo = useRepo();
  const run = data.latest_run;
  return (
    <Panel id="meta" title="Repository">
      <dl className="meta-list">
        <dt>Provider</dt>
        <dd>{repo.provider === "fixture" ? "Fixture adapter (synthetic)" : "GitHub REST, read-only"}</dd>
        <dt>Default branch</dt>
        <dd className="mono">{repo.default_branch}</dd>
        <dt>Branch head</dt>
        <dd>
          <Sha sha={repo.branches[repo.default_branch]} />
        </dd>
        <dt>Last indexed</dt>
        <dd>
          {repo.last_indexed_sha ? (
            <>
              <Sha sha={repo.last_indexed_sha} /> · <Time iso={repo.last_indexed_at} mode="absolute" />
            </>
          ) : (
            "Never"
          )}
        </dd>
        <dt>Branches</dt>
        <dd>{Object.keys(repo.branches).length}</dd>
        <dt>Visibility</dt>
        <dd>{repo.visibility}</dd>
        {run ? (
          <>
            <dt>Analyser</dt>
            <dd className="mono xsmall">{run.analyzer_version}</dd>
            <dt>Files</dt>
            <dd>
              {num(run.stats?.files?.indexed)} indexed of {num(run.stats?.files?.total)}
              <span className="muted"> · {num(run.stats?.parse?.files)} parsed</span>
            </dd>
            <dt>Import graph</dt>
            <dd>
              {num(run.stats?.graph?.modules)} modules · {num(run.stats?.graph?.edges)} edges ·{" "}
              {num(run.stats?.graph?.cycles)} {run.stats?.graph?.cycles === 1 ? "cycle" : "cycles"}
            </dd>
          </>
        ) : null}
      </dl>
    </Panel>
  );
}

function ChangedAreas({ data }: { data: Overview }) {
  const areas = data.top_changed_areas.filter((a) => a.lines > 0);
  const hidden = data.top_changed_areas.length - areas.length;
  const max = Math.max(1, ...areas.map((a) => a.lines));
  return (
    <Panel
      id="areas"
      title="Most changed areas"
      note="Directories with the most added plus deleted lines across open pull requests."
    >
      {areas.length === 0 ? (
        <Empty title="No open changes">Analyse a pull request to see where it changes code.</Empty>
      ) : (
        <dl className="bars" aria-label="Changed lines by directory across open pull requests">
          {areas.map((a) => (
            <div
              className="bar-row"
              key={a.directory}
              style={{ gridTemplateColumns: "minmax(0,1.2fr) minmax(0,1fr) 52px" }}
            >
              <dt className="mono xsmall truncate" title={a.directory || "(repository root)"}>
                {a.directory ? `${a.directory}/` : "(root)"}
              </dt>
              <div className="bar-track" aria-hidden style={{ color: "var(--accent)" }}>
                <div className="bar-fill" style={{ width: `${(a.lines / max) * 100}%` }} />
              </div>
              <dd title={`${a.lines} lines in ${a.files} files across ${a.pulls} pull requests`}>
                {num(a.lines)}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {hidden ? (
        <p className="xsmall muted" style={{ marginTop: 10 }}>
          {hidden} more {hidden === 1 ? "directory changes" : "directories change"} only binary or skipped
          files, which have no line counts.
        </p>
      ) : null}
    </Panel>
  );
}

function RecentRuns({ data }: { data: Overview }) {
  const repo = useRepo();
  return (
    <Panel
      id="recent-runs"
      title="Recent runs"
      actions={
        <Link className="small" href={`/r/${repo.id}/runs`}>
          All runs
        </Link>
      }
      tight
    >
      {data.recent_runs.length === 0 ? (
        <Empty title="No runs yet" />
      ) : (
        <table className="data-table">
          <tbody>
            {data.recent_runs.map((r) => (
              <tr key={r.id}>
                <td>
                  <Link href={`/r/${repo.id}/runs/${r.id}`}>Run #{r.number}</Link>
                  <div className="cell-sub mono">
                    {r.kind === "pull_request" ? `PR #${r.pull_request_number}` : r.ref} @{" "}
                    {shortSha(r.commit_sha)}
                  </div>
                </td>
                <td>
                  <RunBadge status={r.status} />
                </td>
                <td className="num xsmall muted nowrap">
                  {duration(r.duration_ms)}
                  <div>
                    <Time iso={r.created_at} />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}
