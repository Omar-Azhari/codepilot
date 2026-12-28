"use client";

import { useQuery } from "@tanstack/react-query";
import { Download, Search } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";

import { DismissDialog, FindingDetailView, useDisposition } from "@/components/findings";
import { RunButton } from "@/components/run-dialog";
import { useRepo } from "@/components/shell";
import {
  can,
  Empty,
  ErrorState,
  Kbd,
  Loading,
  Pager,
  roleNeeded,
  RuleMessage,
  SeverityBadge,
  Sha,
  SourceBadge,
  StatusBadge,
  Time,
} from "@/components/ui";
import { api, buildQuery, downloadUrl } from "@/lib/api";
import { baseName, CATEGORY_LABEL, dirOf, num, SEVERITIES, SEVERITY_LABEL, STATUS_LABEL } from "@/lib/format";
import { useHotkeys } from "@/lib/hooks";
import type { Finding, FindingStatus, Page } from "@/lib/types";

type Facets = Record<
  "status" | "severity" | "category" | "rule_id" | "source" | "home_ref",
  Record<string, number>
>;

const STATUSES: FindingStatus[] = ["open", "acknowledged", "dismissed", "resolved"];
const SORTS = [
  { key: "severity", label: "Severity" },
  { key: "first_seen", label: "First seen" },
  { key: "last_seen", label: "Last seen" },
  { key: "path", label: "File" },
  { key: "rule", label: "Rule" },
] as const;
const PAGE_SIZE = 50;

export default function FindingsPage() {
  return (
    <Suspense>
      <FindingsTriage />
    </Suspense>
  );
}

function toggle<T>(list: T[], v: T): T[] {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

function FindingsTriage() {
  const repo = useRepo();
  const router = useRouter();
  const search = useSearchParams();
  // Filters start from the URL so a filtered view can be linked and survives reloads.
  const [status, setStatus] = useState<FindingStatus[]>(() => {
    const v = search.getAll("status").filter((x): x is FindingStatus => (STATUSES as string[]).includes(x));
    return v.length ? v : ["open", "acknowledged"];
  });
  const [severity, setSeverity] = useState<string[]>(() => search.getAll("severity"));
  const [category, setCategory] = useState(() => search.get("category") ?? "");
  const [source, setSource] = useState(() => search.get("source") ?? "");
  const [ref, setRef] = useState(() => search.get("ref") ?? "");
  const [rule, setRule] = useState(() => search.get("rule_id") ?? "");
  const [qText, setQText] = useState(() => search.get("q") ?? "");
  const [q, setQ] = useState(() => (search.get("q") ?? "").trim());
  const [sort, setSort] = useState(() => search.get("sort") ?? "severity");
  const [page, setPage] = useState(1);
  const [cursor, setCursor] = useState<string | null>(search.get("finding"));
  const tableRef = useRef<HTMLTableElement>(null);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setQ(qText.trim());
      setPage(1);
    }, 250);
    return () => window.clearTimeout(t);
  }, [qText]);

  const params = {
    status,
    severity,
    category: category || undefined,
    source: source || undefined,
    ref: ref || undefined,
    rule_id: rule || undefined,
    q: q || undefined,
  };
  const list = useQuery({
    queryKey: ["findings", repo.id, params, sort, page],
    queryFn: () =>
      api.get<Page<Finding>>(`/repositories/${repo.id}/findings`, {
        ...params,
        sort,
        page,
        page_size: PAGE_SIZE,
      }),
    placeholderData: (prev) => prev,
  });
  const facets = useQuery({
    queryKey: ["facets", repo.id],
    queryFn: () => api.get<Facets>(`/repositories/${repo.id}/findings/facets`),
  });

  const items = useMemo(() => list.data?.items ?? [], [list.data]);
  const selected = items.find((f) => f.id === cursor) ?? null;

  const urlState = buildQuery({
    status: status.join() === "open,acknowledged" ? undefined : status,
    severity,
    category: category || undefined,
    source: source || undefined,
    ref: ref || undefined,
    rule_id: rule || undefined,
    q: q || undefined,
    sort: sort === "severity" ? undefined : sort,
    finding: cursor || undefined,
  }).replace(/^\?/, "");
  useEffect(() => {
    if (urlState !== search.toString()) router.replace(`?${urlState}`, { scroll: false });
  }, [urlState, router, search]);

  const move = (delta: number) => {
    if (!items.length) return;
    const i = items.findIndex((f) => f.id === cursor);
    const next = items[Math.min(items.length - 1, Math.max(0, i === -1 ? 0 : i + delta))]!;
    setCursor(next.id);
    const row = tableRef.current?.querySelector<HTMLTableRowElement>(`tr[data-id="${next.id}"]`);
    row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: "nearest" });
  };
  const hotkeys = useMemo(
    () => ({
      j: () => move(1),
      k: () => move(-1),
      ArrowDown: () => move(1),
      ArrowUp: () => move(-1),
      "/": () => document.getElementById("finding-search")?.focus(),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, cursor],
  );
  useHotkeys(hotkeys);

  const canExport = can(repo.role, "reviewer");
  const exportQuery = { ...params, format: "csv" };
  const refs = Object.keys(facets.data?.home_ref ?? {});
  const categories = Object.keys(facets.data?.category ?? {});
  const rules = Object.keys(facets.data?.rule_id ?? {}).sort();
  const filtersActive =
    severity.length || category || source || ref || rule || q || status.join() !== "open,acknowledged";

  return (
    <main className="main" id="main">
      <header className="page-header">
        <div>
          <h1>Findings</h1>
          <p className="lede">
            Rule output from static analysis, tracked by fingerprint across commits. Your triage decision
            stays with the finding when it reappears.
          </p>
        </div>
        <div className="page-actions">
          <a
            className={`btn${canExport ? "" : " is-disabled"}`}
            href={
              canExport ? downloadUrl(`/repositories/${repo.id}/findings/export`, exportQuery) : undefined
            }
            aria-disabled={!canExport}
            title={canExport ? "Export the filtered list as CSV" : roleNeeded("reviewer")}
            download
          >
            <Download size={13} aria-hidden /> Export CSV
          </a>
          <a
            className={`btn${canExport ? "" : " is-disabled"}`}
            href={
              canExport
                ? downloadUrl(`/repositories/${repo.id}/findings/export`, { ...params, format: "json" })
                : undefined
            }
            aria-disabled={!canExport}
            title={canExport ? "Export the filtered list as JSON" : roleNeeded("reviewer")}
            download
          >
            JSON
          </a>
          <RunButton label="Re-run analysis" />
        </div>
      </header>

      <div className="filterbar" role="search" aria-label="Filter findings">
        <div className="filter-group" role="group" aria-label="Status">
          <span>Status</span>
          {STATUSES.map((s) => (
            <button
              key={s}
              className="toggle-chip"
              aria-pressed={status.includes(s)}
              onClick={() => {
                setStatus((v) => toggle(v, s));
                setPage(1);
              }}
            >
              {STATUS_LABEL[s]} <span className="num">{num(facets.data?.status[s] ?? 0)}</span>
            </button>
          ))}
        </div>
        <div className="filter-group" role="group" aria-label="Severity">
          <span>Severity</span>
          {SEVERITIES.map((s) => (
            <button
              key={s}
              className="toggle-chip"
              aria-pressed={severity.includes(s)}
              onClick={() => {
                setSeverity((v) => toggle(v, s));
                setPage(1);
              }}
            >
              {SEVERITY_LABEL[s]} <span className="num">{num(facets.data?.severity[s] ?? 0)}</span>
            </button>
          ))}
        </div>
      </div>
      <div className="filterbar" style={{ borderTop: "1px solid var(--rule-1)", borderRadius: 0 }}>
        <label className="visually-hidden" htmlFor="finding-search">
          Search findings
        </label>
        <div style={{ position: "relative", flex: "1 1 220px", maxWidth: 320 }}>
          <Search
            size={13}
            aria-hidden
            style={{ position: "absolute", left: 9, top: 8, color: "var(--ink-3)" }}
          />
          <input
            id="finding-search"
            className="input input-sm"
            style={{ paddingLeft: 28 }}
            placeholder="Search path, message or rule"
            value={qText}
            onChange={(e) => setQText(e.target.value)}
          />
        </div>
        <Select
          label="Category"
          value={category}
          onChange={(v) => {
            setCategory(v);
            setPage(1);
          }}
          options={categories.map((c) => [c, CATEGORY_LABEL[c] ?? c])}
        />
        <Select
          label="Rule"
          value={rule}
          onChange={(v) => {
            setRule(v);
            setPage(1);
          }}
          options={rules.map((r) => [r, r])}
        />
        <Select
          label="Basis"
          value={source}
          onChange={(v) => {
            setSource(v);
            setPage(1);
          }}
          options={[
            ["deterministic", "Rule (deterministic)"],
            ["heuristic", "Heuristic"],
          ]}
        />
        <Select
          label="Tracked on"
          value={ref}
          onChange={(v) => {
            setRef(v);
            setPage(1);
          }}
          options={refs.map((r) => [r, r])}
        />
        <span className="spacer" />
        <label className="xsmall muted" htmlFor="finding-sort">
          Sort
        </label>
        <select
          id="finding-sort"
          className="select select-sm"
          style={{ width: "auto" }}
          value={sort}
          onChange={(e) => setSort(e.target.value)}
        >
          {SORTS.map((s) => (
            <option key={s.key} value={s.key}>
              {s.label}
            </option>
          ))}
        </select>
        {filtersActive ? (
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => {
              setStatus(["open", "acknowledged"]);
              setSeverity([]);
              setCategory("");
              setSource("");
              setRef("");
              setRule("");
              setQText("");
              setPage(1);
            }}
          >
            Reset filters
          </button>
        ) : null}
      </div>

      <div className="split" style={{ borderTopLeftRadius: 0, borderTopRightRadius: 0 }}>
        <div className="split-main">
          {list.isPending ? (
            <div style={{ padding: 14 }}>
              <Loading lines={8} />
            </div>
          ) : list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : items.length === 0 ? (
            <Empty
              title={filtersActive ? "No findings match these filters" : "No open findings"}
              actions={
                filtersActive ? (
                  <button
                    className="btn"
                    onClick={() => {
                      setStatus(STATUSES);
                      setSeverity([]);
                      setQText("");
                      setCategory("");
                      setRule("");
                      setSource("");
                      setRef("");
                    }}
                  >
                    Show all statuses
                  </button>
                ) : null
              }
            >
              {filtersActive
                ? "Try widening the status filter or clearing the search."
                : "No rule matched at the analysed commits. That is not proof the code is free of problems."}
            </Empty>
          ) : (
            <>
              <div className="table-wrap findings-wrap">
                <table
                  className="data-table findings-table"
                  ref={tableRef}
                  aria-label="Findings"
                  aria-rowcount={list.data.total}
                >
                  <thead>
                    <tr>
                      <th scope="col">Severity</th>
                      <th scope="col">Rule</th>
                      <th scope="col">Location</th>
                      <th scope="col">Basis</th>
                      <th scope="col">Status</th>
                      <th scope="col">Tracked on</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((f) => (
                      <tr
                        key={f.id}
                        data-id={f.id}
                        className="clickable"
                        tabIndex={f.id === cursor || (!cursor && f === items[0]) ? 0 : -1}
                        aria-selected={f.id === cursor}
                        onClick={() => setCursor(f.id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setCursor(f.id);
                            document.getElementById("finding-detail")?.focus();
                          }
                        }}
                        onFocus={() => setCursor(f.id)}
                      >
                        <td>
                          <SeverityBadge severity={f.severity} />
                        </td>
                        <td style={{ minWidth: 200 }}>
                          <div className="cell-title">{f.title}</div>
                          <div className="cell-sub">
                            <span className="mono">{f.rule_id}</span> ·{" "}
                            <RuleMessage text={f.message} max={90} />
                          </div>
                        </td>
                        <td className="nowrap" title={`${f.path}:${f.start_line}`}>
                          <span className="loc">
                            {baseName(f.path)}
                            <span className="line">:{f.start_line}</span>
                          </span>
                          {dirOf(f.path) ? <div className="cell-sub mono">{dirOf(f.path)}/</div> : null}
                        </td>
                        <td>
                          <SourceBadge source={f.source} />
                        </td>
                        <td>
                          <StatusBadge status={f.status} />
                        </td>
                        <td className="nowrap clip-cell" title={f.home_ref}>
                          <span className="mono xsmall">{f.home_ref}</span>
                          <div className="cell-sub">
                            first <Sha sha={f.first_seen_sha} /> <Time iso={f.first_seen_at} />
                          </div>
                          <div className="cell-sub">
                            last <Sha sha={f.last_seen_sha} />
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager page={page} pageSize={PAGE_SIZE} total={list.data.total} onPage={setPage} />
            </>
          )}
        </div>
        <aside className="split-side" id="finding-detail" tabIndex={-1} aria-label="Finding detail">
          {cursor ? (
            <>
              {selected ? (
                <KeyboardTriage key={`keys-${selected.id}`} finding={selected} />
              ) : list.isSuccess ? (
                <div className="inspector-section xsmall muted" role="status">
                  This finding no longer matches the filters, so it is not in the table.{" "}
                  <button className="link-button" onClick={() => setCursor(null)}>
                    Close
                  </button>
                </div>
              ) : null}
              <FindingDetailView key={`detail-${cursor}`} id={cursor} />
            </>
          ) : (
            <div className="inspector-section">
              <h3>Select a finding</h3>
              <p className="small muted">Its evidence, rationale, identity and triage history appear here.</p>
              <dl className="meta-list xsmall" style={{ marginTop: 12 }}>
                <dt>
                  <Kbd>j</Kbd> <Kbd>k</Kbd>
                </dt>
                <dd>Next and previous finding</dd>
                <dt>
                  <Kbd>a</Kbd>
                </dt>
                <dd>Acknowledge</dd>
                <dt>
                  <Kbd>d</Kbd>
                </dt>
                <dd>Dismiss with a reason</dd>
                <dt>
                  <Kbd>r</Kbd>
                </dt>
                <dd>Mark resolved (only when the latest run no longer reports it)</dd>
                <dt>
                  <Kbd>o</Kbd>
                </dt>
                <dd>Reopen</dd>
                <dt>
                  <Kbd>/</Kbd>
                </dt>
                <dd>Search</dd>
              </dl>
            </div>
          )}
        </aside>
      </div>
      <p className="xsmall muted" style={{ marginTop: 10 }}>
        Basis: Rule means a documented deterministic check over parsed source; Heuristic means a signal for
        judgement. Counts next to filters cover all findings in this repository. Static analysis is not a
        security review.
      </p>
    </main>
  );
}

function Select({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
}) {
  const id = `f-${label.toLowerCase().replace(/\s+/g, "-")}`;
  return (
    <span className="filter-group">
      <label htmlFor={id} className="xsmall muted">
        {label}
      </label>
      <select
        id={id}
        className="select select-sm"
        style={{ width: "auto", maxWidth: 170 }}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">Any</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </span>
  );
}

/** a / d / r / o act on the selected row. */
function KeyboardTriage({ finding }: { finding: Finding }) {
  const repo = useRepo();
  const m = useDisposition(finding.id);
  const [dismissOpen, setDismissOpen] = useState(false);
  const allowed = can(repo.role, "reviewer");
  const s = finding.status;
  const keys = useMemo(
    () => ({
      a: () => allowed && s === "open" && m.mutate({ action: "acknowledge" }),
      d: () => {
        if (allowed && (s === "open" || s === "acknowledged")) {
          m.reset();
          setDismissOpen(true);
        }
      },
      r: () => allowed && (s === "open" || s === "acknowledged") && m.mutate({ action: "resolve" }),
      o: () => allowed && s !== "open" && m.mutate({ action: "reopen" }),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [allowed, s],
  );
  useHotkeys(keys);
  return (
    <DismissDialog
      open={dismissOpen}
      onClose={() => setDismissOpen(false)}
      pending={m.isPending}
      error={m.error}
      title={`${finding.rule_id} at ${finding.path}:${finding.start_line}`}
      onSubmit={(code, reason) =>
        m.mutate({ action: "dismiss", reason_code: code, reason }, { onSuccess: () => setDismissOpen(false) })
      }
    />
  );
}
