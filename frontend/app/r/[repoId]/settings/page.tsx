"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { useRepo } from "@/components/shell";
import { useToast } from "@/components/toast";
import {
  Callout,
  can,
  Dialog,
  Empty,
  ErrorState,
  Loading,
  Pager,
  Panel,
  roleNeeded,
  SeverityBadge,
  SourceBadge,
  Time,
} from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { CATEGORY_LABEL, num } from "@/lib/format";
import { useSystemStatus, useWorkspace } from "@/lib/hooks";
import type { AnalysisSettings, AuditEvent, Credential, Page, RepositorySettings } from "@/lib/types";

const SECTIONS = [
  { id: "analysis", label: "Analysis" },
  { id: "rules", label: "Rules" },
  { id: "limits", label: "Ingestion limits" },
  { id: "workspace", label: "Workspace" },
  { id: "credentials", label: "Credentials" },
  { id: "members", label: "Members" },
  { id: "audit", label: "Audit log" },
  { id: "system", label: "System" },
];

export default function SettingsPage() {
  const repo = useRepo();
  const q = useQuery({
    queryKey: ["repo-settings", repo.id],
    queryFn: () => api.get<RepositorySettings>(`/repositories/${repo.id}/settings`),
  });
  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <h1>Settings</h1>
          <p className="lede">
            Repository analysis configuration, then workspace controls. Changes are recorded in the audit log
            and take effect on the next run.
          </p>
        </div>
      </header>
      <nav aria-label="Settings sections" className="row small" style={{ marginBottom: 16, gap: 14 }}>
        {SECTIONS.map((s) => (
          <a key={s.id} href={`#${s.id}`}>
            {s.label}
          </a>
        ))}
      </nav>
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : (
        <div className="stack" style={{ maxWidth: 980 }}>
          <AnalysisForm key={JSON.stringify(q.data.analysis)} settings={q.data} />
          <RulesTable settings={q.data} />
          <Limits settings={q.data} />
          <WorkspaceSection />
          <Credentials />
          <Members />
          <Audit />
          <SystemSection />
        </div>
      )}
    </main>
  );
}

function AnalysisForm({ settings }: { settings: RepositorySettings }) {
  const repo = useRepo();
  const qc = useQueryClient();
  const toast = useToast();
  const allowed = can(repo.role, "maintainer");
  const [threshold, setThreshold] = useState(String(settings.analysis.complexity_threshold));
  const [excludes, setExcludes] = useState(settings.analysis.exclude_paths.join("\n"));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: (body: AnalysisSettings) =>
      api.patch<RepositorySettings>(`/repositories/${repo.id}/settings`, body),
    onSuccess: (data) => {
      qc.setQueryData(["repo-settings", repo.id], data);
      setErrors({});
      toast.show("Analysis settings saved. They apply from the next run.");
    },
    onError: (e) => {
      if (e instanceof ApiError) {
        const fe = e.fieldErrors();
        setErrors(Object.keys(fe).length ? fe : { form: e.message });
      }
    },
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    const n = Number(threshold);
    const local: Record<string, string> = {};
    if (!Number.isInteger(n) || n < 5 || n > 50)
      local.complexity_threshold = "Use a whole number from 5 to 50.";
    const paths = excludes
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    if (paths.length > 20) local.exclude_paths = "At most 20 patterns.";
    if (paths.some((p) => p.startsWith("/") || p.includes("..")))
      local.exclude_paths = "Use repository-relative patterns without .. or a leading slash.";
    setErrors(local);
    if (Object.keys(local).length) return;
    save.mutate({ ...settings.analysis, complexity_threshold: n, exclude_paths: paths });
  }
  return (
    <Panel id="analysis" title="Analysis" note={allowed ? undefined : roleNeeded("maintainer")}>
      <form onSubmit={submit} className="stack-sm" noValidate>
        <fieldset disabled={!allowed} style={{ border: 0, padding: 0, margin: 0, display: "grid", gap: 14 }}>
          <div className="field" style={{ maxWidth: 260 }}>
            <label htmlFor="threshold">Complexity threshold (CP-MNT-001)</label>
            <input
              id="threshold"
              className="input"
              inputMode="numeric"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
              aria-invalid={!!errors.complexity_threshold}
              aria-describedby="threshold-hint"
            />
            <span id="threshold-hint" className={errors.complexity_threshold ? "field-error" : "field-hint"}>
              {errors.complexity_threshold ??
                "Cyclomatic complexity above this is reported. 5 to 50, default 10."}
            </span>
          </div>
          <div className="field">
            <label htmlFor="excludes">Excluded paths</label>
            <textarea
              id="excludes"
              className="textarea mono"
              style={{ fontSize: "var(--text-sm)" }}
              value={excludes}
              onChange={(e) => setExcludes(e.target.value)}
              aria-invalid={!!errors.exclude_paths}
              aria-describedby="excludes-hint"
              placeholder={"fixtures/**\nscripts/legacy/*.js"}
            />
            <span id="excludes-hint" className={errors.exclude_paths ? "field-error" : "field-hint"}>
              {errors.exclude_paths ??
                "One glob per line. Excluded files are listed as skipped, never silently dropped."}
            </span>
          </div>
          {errors.form ? <Callout tone="danger">{errors.form}</Callout> : null}
          <div>
            <button className="btn btn-primary" type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save analysis settings"}
            </button>
          </div>
        </fieldset>
      </form>
    </Panel>
  );
}

function RulesTable({ settings }: { settings: RepositorySettings }) {
  const repo = useRepo();
  const qc = useQueryClient();
  const toast = useToast();
  const allowed = can(repo.role, "maintainer");
  const save = useMutation({
    mutationFn: (disabled: string[]) =>
      api.patch<RepositorySettings>(`/repositories/${repo.id}/settings`, {
        ...settings.analysis,
        disabled_rules: disabled,
      }),
    onSuccess: (data, disabled) => {
      qc.setQueryData(["repo-settings", repo.id], data);
      toast.show(
        `${disabled.length} rule${disabled.length === 1 ? "" : "s"} disabled. Applies from the next run.`,
      );
    },
    onError: (e) => toast.show(e instanceof ApiError ? e.message : "Save failed.", { tone: "error" }),
  });
  const disabled = settings.analysis.disabled_rules;
  return (
    <Panel
      id="rules"
      title="Rules"
      note="Ruleset 1. Disabling a rule stops new findings and keeps existing ones as they are: a run without the rule cannot prove them resolved."
      tight
    >
      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Enabled</th>
              <th scope="col">Rule</th>
              <th scope="col">Category</th>
              <th scope="col">Default</th>
              <th scope="col">Basis</th>
            </tr>
          </thead>
          <tbody>
            {settings.rules.map((r) => {
              const on = !disabled.includes(r.id);
              return (
                <tr key={r.id}>
                  <td>
                    <input
                      type="checkbox"
                      checked={on}
                      disabled={!allowed || save.isPending}
                      aria-label={`${on ? "Disable" : "Enable"} ${r.id}`}
                      title={allowed ? undefined : roleNeeded("maintainer")}
                      onChange={() =>
                        save.mutate(on ? [...disabled, r.id] : disabled.filter((x) => x !== r.id))
                      }
                      style={{ accentColor: "var(--accent)" }}
                    />
                  </td>
                  <td style={{ minWidth: 260 }}>
                    <div className="cell-title">
                      <span className="mono">{r.id}</span> {r.title}
                    </div>
                    <div className="cell-sub">{r.rationale}</div>
                    <div className="cell-sub">Scope: {r.scope}</div>
                  </td>
                  <td className="xsmall">{CATEGORY_LABEL[r.category] ?? r.category}</td>
                  <td>
                    <SeverityBadge severity={r.default_severity} />
                  </td>
                  <td>
                    <SourceBadge source={r.source} />
                    <div className="cell-sub" style={{ maxWidth: 260 }}>
                      {r.confidence_basis}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function Limits({ settings }: { settings: RepositorySettings }) {
  return (
    <Panel
      id="limits"
      title="Ingestion limits"
      note="Set by the server operator. Files over a limit are listed as skipped or truncated."
    >
      <dl className="meta-list">
        {Object.entries(settings.limits).map(([k, v]) => (
          <div key={k} style={{ display: "contents" }}>
            <dt>{k.replace(/_/g, " ")}</dt>
            <dd className="num">{num(v)}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

function WorkspaceSection() {
  const repo = useRepo();
  const ws = useWorkspace(repo.workspace_id);
  const status = useSystemStatus();
  const qc = useQueryClient();
  const toast = useToast();
  const owner = can(repo.role, "owner");
  const save = useMutation({
    mutationFn: (body: { advisory_lookup: boolean }) =>
      api.patch(`/workspaces/${repo.workspace_id}/settings`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["workspace", repo.workspace_id] });
      qc.invalidateQueries({ queryKey: ["deps", repo.id] });
      toast.show("Workspace settings saved.");
    },
    onError: (e) => toast.show(e instanceof ApiError ? e.message : "Save failed.", { tone: "error" }),
  });
  if (ws.isPending || status.isPending)
    return (
      <Panel id="workspace" title="Workspace">
        <Loading lines={3} />
      </Panel>
    );
  if (ws.isError)
    return (
      <Panel id="workspace" title="Workspace">
        <ErrorState error={ws.error} />
      </Panel>
    );
  const s = ws.data.settings;
  const advServer = !!status.data && status.data.advisory_source !== "none";
  const advWhy = !owner
    ? roleNeeded("owner")
    : !advServer
      ? "No advisory source is configured on this server (CODEPILOT_ADVISORY_SOURCE)."
      : null;
  return (
    <Panel
      id="workspace"
      title={`Workspace: ${ws.data.name}`}
      note="Opt-in data sharing. Off unless an owner turns it on."
    >
      <div className="stack-sm">
        <label className="check">
          <input
            type="checkbox"
            checked={s.advisory_lookup}
            disabled={!!advWhy && !s.advisory_lookup}
            onChange={(e) => save.mutate({ ...s, advisory_lookup: e.target.checked })}
          />
          <span>
            <strong style={{ fontWeight: 500 }}>Look up advisories.</strong> Package names and resolved
            versions (no source code) are sent to{" "}
            {advServer ? status.data!.advisory_source : "the advisory source"}; results are cached.
            {advWhy ? (
              <span className="field-hint" style={{ display: "block" }}>
                Unavailable: {advWhy}
              </span>
            ) : null}
          </span>
        </label>
      </div>
    </Panel>
  );
}

function Credentials() {
  const repo = useRepo();
  const owner = can(repo.role, "owner");
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({
    queryKey: ["credentials", repo.workspace_id],
    queryFn: () => api.get<Credential[]>(`/workspaces/${repo.workspace_id}/credentials`),
    enabled: owner,
  });
  const [label, setLabel] = useState("");
  const [token, setToken] = useState("");
  const [verify, setVerify] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<Credential | null>(null);
  const create = useMutation({
    mutationFn: () =>
      api.post<Credential>(`/workspaces/${repo.workspace_id}/credentials`, {
        label: label.trim(),
        token: token.trim(),
        verify,
      }),
    onSuccess: () => {
      setLabel("");
      setToken("");
      setErr(null);
      qc.invalidateQueries({ queryKey: ["credentials", repo.workspace_id] });
      toast.show("Token stored encrypted. Only its last four characters are shown again.");
    },
    onError: (e) => setErr(e instanceof ApiError ? e.message : "Could not store the token."),
  });
  const del = useMutation({
    mutationFn: (id: string) => api.del(`/workspaces/${repo.workspace_id}/credentials/${id}`),
    onSuccess: () => {
      setToDelete(null);
      qc.invalidateQueries({ queryKey: ["credentials", repo.workspace_id] });
      toast.show("Credential deleted.");
    },
    onError: (e) => toast.show(e instanceof ApiError ? e.message : "Delete failed.", { tone: "error" }),
  });
  if (!owner) {
    return (
      <Panel id="credentials" title="Credentials">
        <p className="small muted">{roleNeeded("owner")} Credentials are never shown to other roles.</p>
      </Panel>
    );
  }
  return (
    <Panel
      id="credentials"
      title="Credentials"
      note="Read-only GitHub tokens for connecting private repositories you are authorised to analyse. Encrypted at rest; never logged or returned."
    >
      {q.isPending ? (
        <Loading lines={2} />
      ) : q.isError ? (
        <ErrorState error={q.error} />
      ) : q.data.length === 0 ? (
        <p className="small muted">No stored credentials. Public repositories need none.</p>
      ) : (
        <table className="data-table" style={{ marginBottom: 14 }}>
          <tbody>
            {q.data.map((c) => (
              <tr key={c.id}>
                <td>
                  <KeyRound size={13} aria-hidden style={{ verticalAlign: -2, marginRight: 6 }} />
                  {c.label}
                </td>
                <td className="mono xsmall">••••{c.last4}</td>
                <td className="xsmall">
                  added <Time iso={c.created_at} />
                </td>
                <td className="num">
                  <button className="btn btn-sm btn-danger" onClick={() => setToDelete(c)}>
                    <Trash2 size={12} aria-hidden /> Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form
        className="stack-sm"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          if (!label.trim()) return setErr("Give the token a label.");
          if (token.trim().length < 20) return setErr("That does not look like a GitHub token.");
          create.mutate();
        }}
      >
        <div className="row" style={{ alignItems: "flex-end" }}>
          <div className="field" style={{ flex: "1 1 180px" }}>
            <label htmlFor="cred-label">Label</label>
            <input
              id="cred-label"
              className="input"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              maxLength={120}
            />
          </div>
          <div className="field" style={{ flex: "2 1 260px" }}>
            <label htmlFor="cred-token">Fine-grained token (contents: read)</label>
            <input
              id="cred-token"
              className="input mono"
              type="password"
              autoComplete="off"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              maxLength={255}
            />
          </div>
          <button className="btn" type="submit" disabled={create.isPending}>
            {create.isPending ? "Checking…" : "Store token"}
          </button>
        </div>
        <label className="check">
          <input type="checkbox" checked={verify} onChange={(e) => setVerify(e.target.checked)} />
          <span>Check the token with GitHub before storing it (one read-only API call).</span>
        </label>
        {err ? <Callout tone="danger">{err}</Callout> : null}
      </form>
      <Dialog
        open={!!toDelete}
        onClose={() => setToDelete(null)}
        title="Delete credential?"
        description={`“${toDelete?.label}” (••••${toDelete?.last4}) is removed permanently. Repositories that use it stop syncing until you add another token.`}
        footer={
          <>
            <button className="btn" onClick={() => setToDelete(null)}>
              Keep it
            </button>
            <button
              className="btn btn-danger"
              disabled={del.isPending}
              onClick={() => toDelete && del.mutate(toDelete.id)}
            >
              Delete credential
            </button>
          </>
        }
      />
    </Panel>
  );
}

function Members() {
  const repo = useRepo();
  const ws = useWorkspace(repo.workspace_id);
  return (
    <Panel
      id="members"
      title="Members"
      note="Roles: viewer reads; reviewer triages and exports; maintainer runs analyses and edits settings; owner manages credentials and data sharing."
      tight
    >
      {ws.isPending ? (
        <div style={{ padding: 14 }}>
          <Loading lines={3} />
        </div>
      ) : ws.isError ? (
        <ErrorState error={ws.error} />
      ) : (
        <table className="data-table">
          <tbody>
            {ws.data.members.map((m) => (
              <tr key={m.display_name + m.role}>
                <td className="cell-title">{m.display_name}</td>
                <td className="mono xsmall">
                  {m.email ?? <span className="muted">hidden for your role</span>}
                </td>
                <td>
                  <span className="badge outline">{m.role}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}

function Audit() {
  const repo = useRepo();
  const allowed = can(repo.role, "maintainer");
  const [page, setPage] = useState(1);
  const q = useQuery({
    queryKey: ["audit", repo.workspace_id, page],
    queryFn: () =>
      api.get<Page<AuditEvent>>(`/workspaces/${repo.workspace_id}/audit`, { page, page_size: 20 }),
    enabled: allowed,
  });
  return (
    <Panel
      id="audit"
      title="Audit log"
      note="Triage decisions, exports, settings and credential changes, newest first."
      tight
    >
      {!allowed ? (
        <p className="small muted" style={{ padding: 14 }}>
          {roleNeeded("maintainer")}
        </p>
      ) : q.isPending ? (
        <div style={{ padding: 14 }}>
          <Loading lines={4} />
        </div>
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.items.length === 0 ? (
        <Empty title="No events yet" />
      ) : (
        <>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Who</th>
                  <th scope="col">Action</th>
                  <th scope="col">Detail</th>
                </tr>
              </thead>
              <tbody>
                {q.data.items.map((a) => (
                  <tr key={a.id}>
                    <td className="xsmall nowrap">
                      <Time iso={a.created_at} mode="absolute" />
                    </td>
                    <td className="xsmall">{a.actor_label}</td>
                    <td className="mono xsmall">{a.action}</td>
                    <td className="mono xsmall" style={{ maxWidth: 380, overflowWrap: "anywhere" }}>
                      {summariseDetail(a.detail)}
                      {a.request_id ? <div className="cell-sub">req {a.request_id.slice(0, 12)}</div> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} pageSize={20} total={q.data.total} onPage={setPage} />
        </>
      )}
    </Panel>
  );
}

function summariseDetail(d: Record<string, unknown>): string {
  const s = JSON.stringify(d);
  return s.length > 220 ? `${s.slice(0, 220)}…` : s;
}

function SystemSection() {
  const q = useSystemStatus();
  return (
    <Panel id="system" title="System" note="What this server is configured to do. Secrets are never shown.">
      {q.isPending ? (
        <Loading lines={4} />
      ) : q.isError ? (
        <ErrorState error={q.error} />
      ) : (
        <dl className="meta-list">
          <dt>Environment</dt>
          <dd>
            {q.data.environment}
            {q.data.demo_mode ? " · demo mode (synthetic seed accounts)" : ""}
          </dd>
          <dt>Database</dt>
          <dd>{q.data.database}</dd>
          <dt>Redis</dt>
          <dd>{q.data.redis}</dd>
          <dt>Parser</dt>
          <dd className="mono xsmall">{q.data.parser}</dd>
          <dt>Analyser</dt>
          <dd className="mono xsmall">{q.data.analyzer_version}</dd>
          <dt>GitHub token</dt>
          <dd>
            {q.data.github_token_configured
              ? "Server token configured (read-only use)"
              : "None on the server"}
          </dd>
          <dt>Advisory source</dt>
          <dd>
            {q.data.advisory_source === "none"
              ? "None: advisory status stays Unknown"
              : q.data.advisory_source}
          </dd>
        </dl>
      )}
    </Panel>
  );
}
