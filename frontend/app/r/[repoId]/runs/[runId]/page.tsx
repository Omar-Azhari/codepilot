"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CheckCircle2,
  Circle,
  CircleDashed,
  Loader2,
  RotateCw,
  Square,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useRepo } from "@/components/shell";
import { useToast } from "@/components/toast";
import {
  Callout,
  can,
  Dialog,
  ErrorState,
  Loading,
  Panel,
  roleNeeded,
  RunBadge,
  Sha,
  Time,
} from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { absoluteTime, duration, num } from "@/lib/format";
import type { Run, RunDetail, Stage } from "@/lib/types";

const STAGE_LABEL: Record<string, string> = {
  resolve: "Resolve commit",
  ingest: "Ingest snapshot",
  diff: "Compute diff",
  parse: "Parse sources",
  graph: "Import graph",
  dependencies: "Dependencies",
  rules: "Run rules",
  persist: "Persist and track",
  summarize: "Summary",
};

function StageIcon({ status }: { status: string }) {
  if (status === "completed") return <CheckCircle2 className="stage-icon" aria-hidden />;
  if (status === "failed") return <XCircle className="stage-icon" aria-hidden />;
  if (status === "running") return <Loader2 className="stage-icon spin" aria-hidden />;
  if (status === "skipped") return <CircleDashed className="stage-icon" aria-hidden />;
  return <Circle className="stage-icon" aria-hidden />;
}

function detailText(s: Stage): string {
  const d = s.detail ?? {};
  if (s.status === "skipped" && typeof d.reason === "string") return d.reason;
  const parts: string[] = [];
  for (const [k, v] of Object.entries(d)) {
    if (v === null || v === undefined) continue;
    if (typeof v === "object") {
      if (!Array.isArray(v)) {
        const inner = Object.entries(v as Record<string, unknown>)
          .filter(([, x]) => typeof x !== "object")
          .map(([ik, x]) => `${ik.replace(/_/g, " ")} ${x}`);
        if (inner.length) parts.push(`${k.replace(/_/g, " ")}: ${inner.join(", ")}`);
      }
      continue;
    }
    parts.push(`${k.replace(/_/g, " ")} ${typeof v === "number" ? num(v) : String(v)}`);
  }
  return parts.join(" · ");
}

export default function RunPage() {
  const repo = useRepo();
  const { runId } = useParams<{ runId: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const [confirmCancel, setConfirmCancel] = useState(false);
  const q = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.get<RunDetail>(`/runs/${runId}`),
    refetchInterval: (query) =>
      query.state.data && ["queued", "running"].includes(query.state.data.status) ? 1500 : false,
  });
  // When this run finishes, everything derived from the index (header, findings, graph,
  // pull request state) may have changed: refetch it all rather than wait for polling.
  const status = q.data?.status;
  const prevStatus = useRef(status);
  useEffect(() => {
    const was = prevStatus.current;
    prevStatus.current = status;
    if (was && ["queued", "running"].includes(was) && status && !["queued", "running"].includes(status)) {
      qc.invalidateQueries({ predicate: (query) => query.queryKey[0] !== "run" });
    }
  }, [status, qc]);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["run", runId] });
    qc.invalidateQueries({ queryKey: ["runs", repo.id] });
    qc.invalidateQueries({ queryKey: ["repo", repo.id] });
    qc.invalidateQueries({ queryKey: ["overview", repo.id] });
  };
  const cancel = useMutation({
    mutationFn: () => api.post<RunDetail>(`/runs/${runId}/cancel`),
    onSuccess: () => {
      setConfirmCancel(false);
      toast.show("Cancellation requested. The worker stops at the next stage boundary.");
      refresh();
    },
    onError: (e) => toast.show(e instanceof ApiError ? e.message : "Cancel failed.", { tone: "error" }),
  });
  const retry = useMutation({
    mutationFn: () => api.post<{ run: Run; deduplicated: boolean }>(`/runs/${runId}/retry`),
    onSuccess: (res) => {
      toast.show(
        res.deduplicated
          ? `Run #${res.run.number} is already active for that commit.`
          : `Retry queued as run #${res.run.number}.`,
      );
      refresh();
      router.push(`/r/${repo.id}/runs/${res.run.id}`);
    },
    onError: (e) => toast.show(e instanceof ApiError ? e.message : "Retry failed.", { tone: "error" }),
  });

  if (q.isPending)
    return (
      <main className="main" id="main">
        <Loading />
      </main>
    );
  if (q.isError)
    return (
      <main className="main" id="main">
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      </main>
    );
  const r = q.data;
  const active = r.status === "queued" || r.status === "running";
  const canAct = can(repo.role, "maintainer");
  const f = r.stats?.findings;

  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <Link href={`/r/${repo.id}/runs`} className="xsmall muted">
            <ArrowLeft size={12} aria-hidden style={{ verticalAlign: -1 }} /> Runs
          </Link>
          <h1 style={{ marginTop: 4, display: "flex", gap: 10, alignItems: "center" }}>
            Run #{r.number} <RunBadge status={r.status} />
          </h1>
          <p className="lede">
            {r.kind === "pull_request" ? (
              <>
                Pull request{" "}
                <Link href={`/r/${repo.id}/pulls/${r.pull_request_number}`}>#{r.pull_request_number}</Link> at
                head{" "}
              </>
            ) : (
              <>
                Branch <span className="mono">{r.ref}</span> at{" "}
              </>
            )}
            <Sha sha={r.commit_sha} n={12} />.{" "}
            {r.trigger === "manual"
              ? "Requested"
              : r.trigger === "webhook"
                ? "Triggered by a GitHub webhook"
                : r.trigger === "seed"
                  ? "Queued by the demo seed"
                  : r.trigger === "retry"
                    ? "Retried"
                    : `Triggered (${r.trigger})`}
            {r.requested_by_name ? ` by ${r.requested_by_name}` : ""} <Time iso={r.created_at} />.
          </p>
        </div>
        <div className="page-actions">
          {active ? (
            <button
              className="btn btn-danger"
              disabled={!canAct || r.cancel_requested || cancel.isPending}
              title={canAct ? undefined : roleNeeded("maintainer")}
              onClick={() => setConfirmCancel(true)}
            >
              <Square size={12} aria-hidden /> {r.cancel_requested ? "Cancelling…" : "Cancel run"}
            </button>
          ) : null}
          {r.status === "failed" || r.status === "cancelled" ? (
            <button
              className="btn btn-primary"
              disabled={!canAct || retry.isPending}
              title={canAct ? undefined : roleNeeded("maintainer")}
              onClick={() => retry.mutate()}
            >
              <RotateCw size={13} aria-hidden /> Retry
            </button>
          ) : null}
        </div>
      </header>

      {r.status === "failed" ? (
        <div style={{ marginBottom: 16 }}>
          <Callout tone="danger" title={`Failed: ${r.error_code ?? "error"}.`}>
            {r.error_message ?? "The run failed."} Earlier stages&apos; results were not published; findings
            and triage are unchanged.
          </Callout>
        </div>
      ) : null}
      {r.status === "cancelled" ? (
        <div style={{ marginBottom: 16 }}>
          <Callout tone="neutral" title="Cancelled.">
            Nothing from this run was published.
          </Callout>
        </div>
      ) : null}

      <div className="grid-2">
        <div className="stack">
          <Panel
            id="stages"
            title="Stages"
            note={active ? "Updates live while the run is active." : `Total ${duration(r.duration_ms)}`}
          >
            <ol className="stages" aria-live="polite">
              {r.stages.map((s) => (
                <li key={s.name} className={`stage ${s.status}`}>
                  <StageIcon status={s.status} />
                  <span className="stage-name">
                    {STAGE_LABEL[s.name] ?? s.name}
                    <span className="visually-hidden">: {s.status}</span>
                  </span>
                  <span className="stage-detail">
                    {s.error ? (
                      <span style={{ color: "var(--danger)" }}>{s.error}</span>
                    ) : (
                      detailText(s) || <span>{s.status}</span>
                    )}
                  </span>
                  <span className="stage-time">{duration(s.duration_ms)}</span>
                </li>
              ))}
            </ol>
          </Panel>
          {f ? (
            <Panel
              id="lifecycle"
              title="Finding lifecycle"
              note="New means first seen anywhere in this repository. Unchanged and resolved compare with the findings tracked on this branch."
            >
              <dl className="meta-list">
                <dt>Reported</dt>
                <dd>{num(f.total)}</dd>
                <dt>New</dt>
                <dd>{num(f.new ?? 0)}</dd>
                <dt>Unchanged</dt>
                <dd>{num(f.unchanged ?? 0)}</dd>
                <dt>Resolved</dt>
                <dd>{num(f.resolved ?? 0)}</dd>
                <dt>Reappeared</dt>
                <dd>{num(f.reappeared ?? 0)}</dd>
                <dt>Not re-evaluated</dt>
                <dd>
                  {num(f.not_reevaluated ?? 0)}
                  {f.not_reevaluated ? (
                    <span className="muted xsmall">
                      {" "}
                      (outside this run&apos;s evidence scope, status kept)
                    </span>
                  ) : null}
                </dd>
                <dt>Lifecycle applied</dt>
                <dd>
                  {f.lifecycle_applied
                    ? "Yes, statuses were updated"
                    : "No, this run does not move statuses (PR run or not the newest commit on the branch)"}
                </dd>
              </dl>
            </Panel>
          ) : null}
        </div>
        <div className="stack">
          <Panel id="run-meta" title="Run">
            <dl className="meta-list">
              <dt>Created</dt>
              <dd>{absoluteTime(r.created_at)}</dd>
              <dt>Started</dt>
              <dd>{absoluteTime(r.started_at)}</dd>
              <dt>Finished</dt>
              <dd>{absoluteTime(r.finished_at)}</dd>
              <dt>Analyser</dt>
              <dd className="mono xsmall">{r.analyzer_version}</dd>
              <dt>Config hash</dt>
              <dd className="mono xsmall">{r.config_hash.slice(0, 16)}</dd>
              {r.retried_from_id ? (
                <>
                  <dt>Retry of</dt>
                  <dd>
                    <Link href={`/r/${repo.id}/runs/${r.retried_from_id}`}>previous run</Link>
                  </dd>
                </>
              ) : null}
            </dl>
          </Panel>
          <Panel
            id="attempts"
            title="Worker attempts"
            note="A run is retried automatically when a worker dies mid-run, up to the attempt limit."
            tight
          >
            {r.attempts.length === 0 ? (
              <p className="small muted" style={{ padding: 14 }}>
                Not claimed by a worker yet.
              </p>
            ) : (
              <table className="data-table">
                <tbody>
                  {r.attempts.map((a) => (
                    <tr key={a.attempt_no}>
                      <td>#{a.attempt_no}</td>
                      <td className="mono xsmall">{a.worker_id}</td>
                      <td className="xsmall">
                        {a.outcome ?? "running"}
                        {a.error ? <div className="cell-sub">{a.error}</div> : null}
                      </td>
                      <td className="xsmall nowrap">
                        <Time iso={a.started_at} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>
          <Panel
            id="config"
            title="Configuration"
            note="Effective analysis settings and limits for this run."
          >
            <pre className="json-view">{JSON.stringify(r.config, null, 2)}</pre>
          </Panel>
        </div>
      </div>
      <Dialog
        open={confirmCancel}
        onClose={() => setConfirmCancel(false)}
        title={`Cancel run #${r.number}?`}
        description="The worker stops at the next stage boundary and publishes nothing. You can retry it afterwards."
        footer={
          <>
            <button className="btn" onClick={() => setConfirmCancel(false)}>
              Keep running
            </button>
            <button className="btn btn-danger" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
              Cancel run
            </button>
          </>
        }
      />
    </main>
  );
}
