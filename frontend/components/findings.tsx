"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CircleSlash, RotateCcw, ShieldCheck } from "lucide-react";
import { useState, type ReactNode } from "react";

import { api, ApiError } from "@/lib/api";
import { CATEGORY_LABEL, DISMISS_REASONS, shortSha, STATUS_LABEL } from "@/lib/format";
import type { FindingDetail, FindingStatus } from "@/lib/types";

import { useRepo } from "./shell";
import { useToast } from "./toast";
import {
  Callout,
  can,
  Dialog,
  ErrorState,
  Loading,
  roleNeeded,
  RuleMessage,
  SeverityBadge,
  Sha,
  SourceBadge,
  StatusBadge,
  Time,
} from "./ui";

export function useFinding(id: string | null) {
  return useQuery({
    queryKey: ["finding", id],
    queryFn: () => api.get<FindingDetail>(`/findings/${id}`),
    enabled: !!id,
  });
}

type Action = "acknowledge" | "dismiss" | "reopen" | "resolve" | "undo";

const DONE: Record<Action, string> = {
  acknowledge: "Acknowledged",
  dismiss: "Dismissed",
  reopen: "Reopened",
  resolve: "Marked resolved",
  undo: "Undone",
};

/** Disposition mutation with cache refresh and an undo toast. */
export function useDisposition(findingId: string) {
  const repo = useRepo();
  const qc = useQueryClient();
  const toast = useToast();
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["finding", findingId] });
    qc.invalidateQueries({ queryKey: ["findings", repo.id] });
    qc.invalidateQueries({ queryKey: ["facets", repo.id] });
    qc.invalidateQueries({ queryKey: ["overview", repo.id] });
    qc.invalidateQueries({ queryKey: ["repo", repo.id] });
    qc.invalidateQueries({ queryKey: ["pull-file"] });
    qc.invalidateQueries({ queryKey: ["pull-findings"] });
  };
  const m = useMutation({
    mutationFn: (body: { action: Action; reason_code?: string; reason?: string }) =>
      api.post<FindingDetail>(`/findings/${findingId}/dispositions`, body),
    onSuccess: (detail, body) => {
      qc.setQueryData(["finding", findingId], detail);
      invalidate();
      if (body.action === "undo") {
        toast.show(`Undone. ${detail.rule_id} is ${STATUS_LABEL[detail.status]?.toLowerCase()} again.`);
      } else {
        toast.show(`${DONE[body.action]} ${detail.rule_id} at ${detail.path}:${detail.start_line}.`, {
          action: { label: "Undo", run: () => m.mutate({ action: "undo" }) },
        });
      }
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code !== "reason_required") toast.show(e.message, { tone: "error" });
    },
  });
  return m;
}

export function DismissDialog({
  open,
  onClose,
  onSubmit,
  pending,
  error,
  title,
}: {
  open: boolean;
  onClose: () => void;
  onSubmit: (code: string, reason: string) => void;
  pending: boolean;
  error: unknown;
  title: string;
}) {
  const [code, setCode] = useState("false_positive");
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);
  const tooShort = reason.trim().length < 3;
  const serverErr = error instanceof ApiError ? error : null;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Dismiss finding"
      description={
        <>
          {title}. Dismissal is kept across commits for this finding&apos;s fingerprint and recorded in the
          audit log.
        </>
      }
      footer={
        <>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-primary"
            disabled={pending}
            onClick={() => {
              setTouched(true);
              if (!tooShort) onSubmit(code, reason.trim());
            }}
          >
            {pending ? "Dismissing…" : "Dismiss finding"}
          </button>
        </>
      }
    >
      <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="field-label" style={{ marginBottom: 6 }}>
          Reason
        </legend>
        <div className="radio-cards">
          {DISMISS_REASONS.map((r) => (
            <label className="radio-card" key={r.code}>
              <input
                type="radio"
                name="reason_code"
                value={r.code}
                checked={code === r.code}
                onChange={() => setCode(r.code)}
              />
              <span>
                {r.label}
                <br />
                <span className="muted xsmall">{r.hint}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="field">
        <label htmlFor="dismiss-reason">Explanation for other reviewers</label>
        <textarea
          id="dismiss-reason"
          className="textarea"
          value={reason}
          maxLength={1000}
          onChange={(e) => setReason(e.target.value)}
          onBlur={() => setTouched(true)}
          aria-invalid={touched && tooShort}
          aria-describedby="dismiss-reason-hint"
        />
        <span id="dismiss-reason-hint" className={touched && tooShort ? "field-error" : "field-hint"}>
          {touched && tooShort
            ? "Write at least 3 characters so the decision can be understood later."
            : "Required. Shown in the finding's history."}
        </span>
      </div>
      {serverErr ? <Callout tone="danger">{serverErr.message}</Callout> : null}
    </Dialog>
  );
}

export function FindingActions({
  finding,
  compact,
}: {
  finding: { id: string; status: FindingStatus; rule_id: string; path: string; start_line: number };
  compact?: boolean;
}) {
  const repo = useRepo();
  const m = useDisposition(finding.id);
  const [dismissOpen, setDismissOpen] = useState(false);
  const allowed = can(repo.role, "reviewer");
  const why = allowed ? undefined : roleNeeded("reviewer");
  const sm = compact ? " btn-sm" : "";
  const busy = m.isPending;
  const btn = (label: string, icon: ReactNode, onClick: () => void, extra = "") => (
    <button className={`btn${sm}${extra}`} disabled={!allowed || busy} title={why} onClick={onClick}>
      {icon}
      {label}
    </button>
  );
  const s = finding.status;
  return (
    <div className="row" role="group" aria-label="Triage actions">
      {s === "open"
        ? btn("Acknowledge", <Check size={13} aria-hidden />, () => m.mutate({ action: "acknowledge" }))
        : null}
      {s === "open" || s === "acknowledged"
        ? btn("Dismiss…", <CircleSlash size={13} aria-hidden />, () => {
            m.reset();
            setDismissOpen(true);
          })
        : null}
      {s === "open" || s === "acknowledged"
        ? btn("Mark resolved", <ShieldCheck size={13} aria-hidden />, () => m.mutate({ action: "resolve" }))
        : null}
      {s === "dismissed" || s === "resolved" || s === "acknowledged"
        ? btn("Reopen", <RotateCcw size={13} aria-hidden />, () => m.mutate({ action: "reopen" }))
        : null}
      {!allowed ? <span className="xsmall muted">{why}</span> : null}
      <DismissDialog
        open={dismissOpen}
        onClose={() => setDismissOpen(false)}
        pending={m.isPending}
        error={m.error}
        title={`${finding.rule_id} at ${finding.path}:${finding.start_line}`}
        onSubmit={(code, reason) =>
          m.mutate(
            { action: "dismiss", reason_code: code, reason },
            { onSuccess: () => setDismissOpen(false) },
          )
        }
      />
    </div>
  );
}

const REASON_LABEL = Object.fromEntries(DISMISS_REASONS.map((r) => [r.code, r.label]));

/** Full finding detail: used by the PR inspector and the findings drawer. */
export function FindingDetailView({
  id,
  onJump,
  showSnippet = true,
  header,
}: {
  id: string;
  onJump?: (f: FindingDetail) => void;
  showSnippet?: boolean;
  header?: ReactNode;
}) {
  const q = useFinding(id);
  if (q.isPending)
    return (
      <div className="inspector-section">
        <Loading lines={6} />
      </div>
    );
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const f = q.data;
  return (
    <div>
      <div className="inspector-section">
        {header}
        <div className="row" style={{ marginBottom: 8 }}>
          <SeverityBadge severity={f.severity} />
          <StatusBadge status={f.status} />
          <SourceBadge source={f.source} />
          <span className="badge outline">{CATEGORY_LABEL[f.category] ?? f.category}</span>
        </div>
        <h2 style={{ fontSize: "var(--text-lg)", lineHeight: 1.35 }}>{f.title}</h2>
        <p className="small" style={{ marginTop: 6, color: "var(--ink-2)" }}>
          <RuleMessage text={f.message} />
        </p>
        <div className="loc" style={{ marginTop: 8 }}>
          <span className="mono">{f.rule_id}</span> ·{" "}
          {onJump ? (
            <button className="link-button mono xsmall" onClick={() => onJump(f)}>
              {f.path}:{f.start_line}
              {f.end_line !== f.start_line ? `–${f.end_line}` : ""}
            </button>
          ) : (
            <span>
              {f.path}:{f.start_line}
              {f.end_line !== f.start_line ? `–${f.end_line}` : ""}
            </span>
          )}
        </div>
        <div style={{ marginTop: 12 }}>
          <FindingActions finding={f} compact />
        </div>
      </div>

      {showSnippet ? (
        <div className="inspector-section">
          <h3>
            Evidence{" "}
            <span className="muted xsmall" style={{ fontWeight: 400 }}>
              at {shortSha(f.snippet_sha)}
            </span>
          </h3>
          {f.snippet.length ? (
            <pre
              className="code-block"
              aria-label={`Source lines ${f.snippet[0]?.n} to ${f.snippet.at(-1)?.n} of ${f.path}`}
            >
              {f.snippet.map((l) => (
                <div key={l.n} className={`code-line${l.in_evidence ? " ev" : ""}`}>
                  <span className="ln">
                    {l.n}
                    {l.in_evidence ? <span className="visually-hidden"> (evidence)</span> : null}
                  </span>
                  <span className="tx">{l.s || " "}</span>
                </div>
              ))}
            </pre>
          ) : (
            <p className="small muted">No source lines stored for this location.</p>
          )}
          {f.snippet_note ? (
            <p className="xsmall muted" style={{ marginTop: 6 }}>
              {f.snippet_note}
            </p>
          ) : null}
          <EvidenceFacts evidence={f.evidence} />
        </div>
      ) : (
        <div className="inspector-section">
          <h3>Evidence</h3>
          <EvidenceFacts evidence={f.evidence} />
          {f.snippet_note ? (
            <p className="xsmall muted" style={{ marginTop: 6 }}>
              {f.snippet_note}
            </p>
          ) : null}
        </div>
      )}

      <div className="inspector-section">
        <h3>Why this rule exists</h3>
        <p className="small" style={{ color: "var(--ink-2)" }}>
          {f.rationale}
        </p>
        <h3 style={{ marginTop: 12 }}>Confidence basis</h3>
        <p className="small" style={{ color: "var(--ink-2)" }}>
          {f.confidence_basis}
        </p>
      </div>

      <div className="inspector-section">
        <h3>Identity</h3>
        <dl className="meta-list xsmall">
          <dt>Fingerprint</dt>
          <dd className="mono" title={f.fingerprint}>
            {f.fingerprint.slice(0, 16)}…
          </dd>
          <dt>First seen</dt>
          <dd>
            <Sha sha={f.first_seen_sha} /> on <span className="mono">{f.first_seen_ref}</span> ·{" "}
            <Time iso={f.first_seen_at} />
          </dd>
          <dt>Last seen</dt>
          <dd>
            <Sha sha={f.last_seen_sha} /> on <span className="mono">{f.last_seen_ref}</span> ·{" "}
            <Time iso={f.last_seen_at} />
          </dd>
          <dt>Tracked on</dt>
          <dd className="mono">{f.home_ref}</dd>
          {f.resolved_sha ? (
            <>
              <dt>Resolved</dt>
              <dd>
                <Sha sha={f.resolved_sha} /> · <Time iso={f.resolved_at} />
              </dd>
            </>
          ) : null}
        </dl>
      </div>

      <div className="inspector-section">
        <h3>History</h3>
        {f.dispositions.length === 0 && f.history.length === 0 ? (
          <p className="small muted">No history yet.</p>
        ) : (
          <ol className="timeline">
            {f.dispositions.map((d, i) => (
              <li key={`d${i}`}>
                <div>
                  <strong style={{ fontWeight: 500 }}>{d.actor_label}</strong>{" "}
                  {d.action === "undo" ? "undid the last change" : `${d.action}d`}
                  {d.action !== "undo" ? (
                    <span className="muted">
                      {" "}
                      ({d.from_status} to {d.to_status})
                    </span>
                  ) : null}
                  {d.reason_code ? (
                    <div className="xsmall">Reason: {REASON_LABEL[d.reason_code] ?? d.reason_code}</div>
                  ) : null}
                  {d.reason ? (
                    <div className="xsmall" style={{ color: "var(--ink-2)" }}>
                      &ldquo;{d.reason}&rdquo;
                    </div>
                  ) : null}
                  <div className="when">
                    <Time iso={d.created_at} />
                  </div>
                </div>
              </li>
            ))}
            {f.history.slice(0, 8).map((h) => (
              <li key={h.run_id}>
                <div>
                  Seen by run #{h.run_number} on <span className="mono xsmall">{h.ref}</span> at{" "}
                  <Sha sha={h.sha} />
                  {h.is_new ? (
                    <span className="badge outline" style={{ marginLeft: 6 }}>
                      new
                    </span>
                  ) : null}
                  <div className="when">
                    {h.path}:{h.start_line} · <Time iso={h.created_at} />
                  </div>
                </div>
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}

function EvidenceFacts({ evidence }: { evidence: Record<string, unknown> }) {
  const entries = Object.entries(evidence).filter(
    ([k, v]) => !["snippet", "lines"].includes(k) && v !== null && v !== undefined && typeof v !== "object",
  );
  const arrays = Object.entries(evidence).filter(
    ([, v]) => Array.isArray(v) && (v as unknown[]).every((x) => typeof x !== "object"),
  );
  if (!entries.length && !arrays.length) return null;
  return (
    <dl className="meta-list xsmall" style={{ marginTop: 10 }}>
      {entries.map(([k, v]) => (
        <FragmentRow key={k} k={k} v={String(v)} />
      ))}
      {arrays.map(([k, v]) => (
        <FragmentRow key={k} k={k} v={(v as unknown[]).join(" → ")} />
      ))}
    </dl>
  );
}

function FragmentRow({ k, v }: { k: string; v: string }) {
  return (
    <>
      <dt>{k.replace(/_/g, " ")}</dt>
      <dd className="mono">{v}</dd>
    </>
  );
}
