"use client";

import { AlertTriangle, CheckCircle2, Info, RotateCw, WifiOff, XOctagon } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

import { ApiError } from "@/lib/api";
import { absoluteTime, relativeTime, SEVERITY_LABEL, STATUS_LABEL } from "@/lib/format";
import type { FindingStatus, Role, Severity } from "@/lib/types";

const ROLE_ORDER: Role[] = ["viewer", "reviewer", "maintainer", "owner"];
export function can(role: Role | undefined, needed: Role): boolean {
  return !!role && ROLE_ORDER.indexOf(role) >= ROLE_ORDER.indexOf(needed);
}
export function roleNeeded(needed: Role): string {
  return `Needs the ${needed} role or higher.`;
}

export function SeverityBadge({ severity }: { severity: Severity | string }) {
  return <span className={`badge sev sev-${severity}`}>{SEVERITY_LABEL[severity] ?? severity}</span>;
}

export function StatusBadge({ status }: { status: FindingStatus | string }) {
  return <span className={`badge st-${status}`}>{STATUS_LABEL[status] ?? status}</span>;
}

const RUN_LABEL: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  outdated: "Outdated",
  not_analysed: "Not analysed",
  skipped: "Skipped",
  pending: "Pending",
};
export function RunBadge({ status }: { status: string }) {
  return (
    <span className={`badge run-${status}`}>
      {status === "running" || status === "queued" ? <span className="dot" aria-hidden /> : null}
      {RUN_LABEL[status] ?? status}
    </span>
  );
}

export function SourceBadge({ source }: { source: string }) {
  return (
    <span
      className={`badge src-${source}`}
      title={
        source === "heuristic"
          ? "Heuristic: a signal that needs a reviewer's judgement, not a proven defect."
          : "Deterministic: produced by a documented rule from parsed source."
      }
    >
      {source === "heuristic" ? "Heuristic" : "Rule"}
    </span>
  );
}

export function Time({
  iso,
  mode = "relative",
}: {
  iso: string | null | undefined;
  mode?: "relative" | "absolute";
}) {
  if (!iso) return <span className="muted">–</span>;
  return (
    <time dateTime={iso} title={absoluteTime(iso)} suppressHydrationWarning>
      {mode === "relative" ? relativeTime(iso) : absoluteTime(iso)}
    </time>
  );
}

export function Sha({ sha, n = 7 }: { sha: string | null | undefined; n?: number }) {
  if (!sha) return <span className="muted">–</span>;
  return (
    <code className="mono" title={sha}>
      {sha.slice(0, n)}
    </code>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

export function Callout({
  tone = "info",
  title,
  children,
  action,
}: {
  tone?: "info" | "warn" | "danger" | "ok" | "neutral";
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const Icon =
    tone === "danger" ? XOctagon : tone === "warn" ? AlertTriangle : tone === "ok" ? CheckCircle2 : Info;
  return (
    <div className={`callout callout-${tone}`} role={tone === "danger" ? "alert" : undefined}>
      <Icon size={16} aria-hidden />
      <div style={{ flex: 1, minWidth: 0 }}>
        {title ? <strong>{title}</strong> : null}
        {title && children ? " " : null}
        {children}
      </div>
      {action}
    </div>
  );
}

export function Empty({
  title,
  children,
  actions,
}: {
  title: string;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children ? <p>{children}</p> : null}
      {actions ? <div className="row">{actions}</div> : null}
    </div>
  );
}

export function Skeleton({ lines = 4, widths }: { lines?: number; widths?: string[] }) {
  return (
    <div aria-hidden className="skeleton-block">
      {Array.from({ length: lines }).map((_, i) => (
        <div
          key={i}
          className="skeleton skeleton-line"
          style={{ width: widths?.[i] ?? `${92 - ((i * 17) % 40)}%` }}
        />
      ))}
    </div>
  );
}

export function Loading({ label = "Loading", lines = 5 }: { label?: string; lines?: number }) {
  return (
    <div role="status" aria-live="polite" style={{ padding: "8px 2px" }}>
      <span className="visually-hidden">{label}…</span>
      <Skeleton lines={lines} />
    </div>
  );
}

/** One component for every failed query: offline, permission, not found, server error. */
export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const e = error instanceof ApiError ? error : null;
  if (e?.code === "offline") {
    return (
      <div className="empty" role="alert">
        <WifiOff size={20} aria-hidden style={{ color: "var(--ink-3)" }} />
        <h3>Can&apos;t reach CodePilot</h3>
        <p>{e.message}</p>
        {onRetry ? (
          <div className="row">
            <button className="btn" onClick={onRetry}>
              <RotateCw size={14} aria-hidden /> Try again
            </button>
          </div>
        ) : null}
      </div>
    );
  }
  if (e?.status === 403) {
    return (
      <Empty title="You don't have access to this">
        {e.message} Ask a workspace owner if you need a different role.
      </Empty>
    );
  }
  if (e?.status === 404) {
    return (
      <Empty title="Not found">
        It may have been removed, or it belongs to a workspace you are not a member of.
      </Empty>
    );
  }
  return (
    <div className="empty" role="alert">
      <h3>Something went wrong</h3>
      <p>
        {e?.message ?? "The request failed."}
        {e?.requestId ? (
          <>
            {" "}
            Request id <code>{e.requestId}</code>.
          </>
        ) : null}
      </p>
      {onRetry ? (
        <div className="row">
          <button className="btn" onClick={onRetry}>
            <RotateCw size={14} aria-hidden /> Try again
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** Native <dialog>: modal focus trap, Escape to close and inert background come from the platform. */
export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  labelledBy,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  labelledBy?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = labelledBy ?? `dlg-${title.replace(/\W+/g, "-").toLowerCase()}`;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      className="dialog"
      aria-labelledby={id}
      onClose={onClose}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      {open ? (
        <>
          <div className="dialog-head">
            <h2 id={id} style={{ fontSize: "var(--text-lg)" }}>
              {title}
            </h2>
            {description ? <p>{description}</p> : null}
          </div>
          <div className="dialog-body">{children}</div>
          {footer ? <div className="dialog-foot">{footer}</div> : null}
        </>
      ) : null}
    </dialog>
  );
}

export function Pager({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (p: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="pager">
      <span className="num">
        {from}–{to} of {total}
      </span>
      <div className="row">
        <button className="btn btn-sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          Previous
        </button>
        <button className="btn btn-sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          Next
        </button>
      </div>
    </div>
  );
}

export function Panel({
  title,
  note,
  actions,
  children,
  foot,
  tight,
  id,
}: {
  title: ReactNode;
  note?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  foot?: ReactNode;
  tight?: boolean;
  id?: string;
}) {
  const headingId = id ? `${id}-title` : undefined;
  return (
    <section className="panel" aria-labelledby={headingId}>
      <div className="panel-header">
        <div>
          <h2 className="panel-title" id={headingId}>
            {title}
          </h2>
          {note ? <div className="panel-note">{note}</div> : null}
        </div>
        {actions}
      </div>
      <div className={`panel-body${tight ? " tight" : ""}`}>{children}</div>
      {foot ? <div className="panel-foot">{foot}</div> : null}
    </section>
  );
}

/**
 * Render a rule message, turning Markdown code spans (`x`, or ``x`` when x holds backticks)
 * into <code>. Everything else stays plain text: messages quote repository content and are
 * never interpreted as HTML or Markdown beyond code spans.
 */
export function RuleMessage({ text, max }: { text: string; max?: number }) {
  const parts: ReactNode[] = [];
  let shown = 0;
  let i = 0;
  let key = 0;
  const push = (node: ReactNode, len: number) => {
    parts.push(node);
    shown += len;
  };
  const room = () => (max === undefined ? Infinity : Math.max(0, max - shown));
  const pushText = (s: string) => push(s.slice(0, room()), Math.min(s.length, room()));
  while (i < text.length && (max === undefined || shown < max)) {
    const start = text.indexOf("`", i);
    if (start === -1) {
      pushText(text.slice(i));
      i = shown >= (max ?? Infinity) ? i + 1 : text.length;
      break;
    }
    if (start > i) pushText(text.slice(i, start));
    if (max !== undefined && shown >= max) break;
    let run = 0;
    while (text[start + run] === "`") run++;
    const fence = "`".repeat(run);
    let end = text.indexOf(fence, start + run);
    // A closing fence must be exactly `run` backticks long.
    while (end !== -1 && text[end + run] === "`") end = text.indexOf(fence, end + run + 1);
    if (end === -1) {
      pushText(text.slice(start));
      i = text.length;
      break;
    }
    let inner = text.slice(start + run, end);
    if (inner.length > 1 && inner.startsWith(" ") && inner.endsWith(" ") && inner.trim())
      inner = inner.slice(1, -1);
    push(<code key={key++}>{inner}</code>, inner.length);
    i = end + run;
  }
  if (max !== undefined && shown >= max && i < text.length) parts.push("…");
  return <>{parts}</>;
}
