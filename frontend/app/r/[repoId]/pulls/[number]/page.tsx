"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Columns2, Download, FileText, PanelLeftClose, PanelLeftOpen, Rows3 } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { DiffTable, FileState, OutsideFindings, rowId, type DiffView } from "@/components/diff";
import { FindingDetailView } from "@/components/findings";
import { PullStatus } from "@/components/pulls";
import { RunButton } from "@/components/run-dialog";
import { useRepo } from "@/components/shell";
import { PullSummary } from "@/components/summary";
import {
  Callout,
  can,
  Dialog,
  Empty,
  ErrorState,
  Kbd,
  Loading,
  roleNeeded,
  RuleMessage,
  SeverityBadge,
  Sha,
  Time,
} from "@/components/ui";
import { api, downloadUrl } from "@/lib/api";
import { baseName, dirOf, DIFF_STATUS_LABEL, num, SKIP_REASON_LABEL } from "@/lib/format";
import { useHotkeys, useMediaQuery } from "@/lib/hooks";
import type { DiffFile, DiffFileDetail, EvidenceRef, Occurrence, PullDetail } from "@/lib/types";

export default function PullPage() {
  return (
    <Suspense>
      <PullWorkbench />
    </Suspense>
  );
}

function PullWorkbench() {
  const repo = useRepo();
  const { number } = useParams<{ number: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const narrow = useMediaQuery("(max-width: 760px)");
  const [viewPref, setViewPref] = useState<DiffView>("unified");
  const [treeHidden, setTreeHidden] = useState(false);
  const view: DiffView = narrow ? "unified" : viewPref;

  const pull = useQuery({
    queryKey: ["pull", repo.id, Number(number)],
    queryFn: () => api.get<PullDetail>(`/repositories/${repo.id}/pulls/${number}`),
    refetchInterval: (q) =>
      q.state.data && ["queued", "running"].includes(q.state.data.analysis_status) ? 3000 : false,
  });
  const pr = pull.data;
  const runKey = pr?.run?.id ?? "none";
  const files = useQuery({
    queryKey: ["pull-files", pr?.id, runKey],
    queryFn: () => api.get<DiffFile[]>(`/pulls/${pr!.id}/files`),
    enabled: !!pr,
  });
  const occurrences = useQuery({
    queryKey: ["pull-findings", pr?.id, runKey],
    queryFn: () => api.get<Occurrence[]>(`/pulls/${pr!.id}/findings`),
    enabled: !!pr,
  });

  const fileList = useMemo(() => files.data ?? [], [files.data]);
  const fileParam = search.get("file");
  const findingParam = search.get("finding");
  const currentFile =
    fileList.find((f) => f.id === fileParam) ??
    fileList.find((f) => f.finding_count > 0) ??
    fileList.find((f) => f.status === "ok" || f.status === "truncated") ??
    fileList[0] ??
    null;

  const setParams = useCallback(
    (next: { file?: string | null; finding?: string | null }) => {
      const p = new URLSearchParams(search.toString());
      for (const [k, v] of Object.entries(next)) {
        if (v === null) p.delete(k);
        else if (v !== undefined) p.set(k, v);
      }
      router.replace(`${pathname}?${p.toString()}`, { scroll: false });
    },
    [router, pathname, search],
  );

  const fileDetail = useQuery({
    queryKey: ["pull-file", pr?.id, currentFile?.id, runKey],
    queryFn: () => api.get<DiffFileDetail>(`/pulls/${pr!.id}/files/${currentFile!.id}`),
    enabled: !!pr && !!currentFile,
  });

  const occList = useMemo(() => occurrences.data ?? [], [occurrences.data]);
  const pathToFile = useMemo(() => new Map(fileList.map((f) => [f.path, f])), [fileList]);
  const pendingScroll = useRef<{ fileId: string; line: number } | null>(null);
  // A finding picked before the occurrence list or file list has loaded: place it once they arrive.
  const pendingFinding = useRef<string | null>(null);

  const selectFinding = useCallback(
    (findingId: string | null) => {
      pendingFinding.current = null;
      if (!findingId) {
        setParams({ finding: null });
        return;
      }
      const occ = occList.find((o) => o.finding_id === findingId);
      const f = occ ? pathToFile.get(occ.path) : undefined;
      if (occ && f) pendingScroll.current = { fileId: f.id, line: occ.start_line };
      if (!occ && (occurrences.isPending || files.isPending)) pendingFinding.current = findingId;
      setParams({ finding: findingId, file: f ? f.id : undefined });
    },
    [occList, pathToFile, setParams, occurrences.isPending, files.isPending],
  );

  useEffect(() => {
    if (pendingFinding.current && !occurrences.isPending && !files.isPending)
      selectFinding(pendingFinding.current);
  }, [occurrences.isPending, files.isPending, selectFinding]);

  // Scroll the evidence line into view once the file's rows are on screen.
  useEffect(() => {
    const target = pendingScroll.current;
    if (!target || !fileDetail.data || fileDetail.data.id !== target.fileId) return;
    const el = document.getElementById(rowId(target.fileId, target.line));
    if (el) {
      centreInScroller(el);
      pendingScroll.current = null;
    }
  }, [fileDetail.data, findingParam]);

  const onCite = useCallback(
    (e: EvidenceRef) => {
      if (e.finding_id) selectFinding(e.finding_id);
      else if (e.diff_file_id) {
        if (e.line) pendingScroll.current = { fileId: e.diff_file_id, line: e.line };
        setParams({ file: e.diff_file_id, finding: null });
      }
    },
    [selectFinding, setParams],
  );

  const hotkeys = useMemo(
    () => ({
      n: () => {
        if (!occList.length) return;
        const i = occList.findIndex((o) => o.finding_id === findingParam);
        selectFinding(occList[(i + 1) % occList.length]!.finding_id);
      },
      p: () => {
        if (!occList.length) return;
        const i = occList.findIndex((o) => o.finding_id === findingParam);
        selectFinding(occList[(i - 1 + occList.length) % occList.length]!.finding_id);
      },
      "]": () => {
        if (!fileList.length || !currentFile) return;
        const i = fileList.findIndex((f) => f.id === currentFile.id);
        setParams({ file: fileList[(i + 1) % fileList.length]!.id, finding: null });
      },
      "[": () => {
        if (!fileList.length || !currentFile) return;
        const i = fileList.findIndex((f) => f.id === currentFile.id);
        setParams({ file: fileList[(i - 1 + fileList.length) % fileList.length]!.id, finding: null });
      },
      u: () => setViewPref("unified"),
      s: () => setViewPref("split"),
      Escape: () => setParams({ finding: null }),
    }),
    [occList, findingParam, selectFinding, fileList, currentFile, setParams],
  );
  useHotkeys(hotkeys, !!pr);

  if (pull.isPending) {
    return (
      <main className="main" id="main">
        <Loading label="Loading pull request" />
      </main>
    );
  }
  if (pull.isError || !pr) {
    return (
      <main className="main" id="main">
        <ErrorState error={pull.error} onRetry={() => pull.refetch()} />
      </main>
    );
  }

  const analysed = !!pr.run;
  const inProgress = pr.analysis_status === "queued" || pr.analysis_status === "running";
  const selectedOcc = occList.find((o) => o.finding_id === findingParam) ?? null;
  const findingInCurrentDiff =
    !!selectedOcc &&
    !!fileDetail.data &&
    fileDetail.data.path === selectedOcc.path &&
    fileDetail.data.rows.some(
      (r) => r.t !== "del" && r.n !== null && r.n >= selectedOcc.start_line && r.n <= selectedOcc.end_line,
    );

  return (
    <main className="main flush" id="main">
      <div className="pr-page">
        <header className="pr-head">
          <div className="row" style={{ alignItems: "flex-start", justifyContent: "space-between" }}>
            <div style={{ minWidth: 0 }}>
              <Link href={`/r/${repo.id}/pulls`} className="xsmall muted">
                <ArrowLeft size={12} aria-hidden style={{ verticalAlign: -1 }} /> Pull requests
              </Link>
              <h1 style={{ marginTop: 4 }}>
                <span className="num">#{pr.number}</span> {pr.title}
              </h1>
              <div className="meta">
                <PullStatus pull={pr} />
                <span>{pr.author}</span>
                <span className="branches">
                  {pr.head_branch} @ <Sha sha={pr.head_sha} /> into {pr.base_branch} @{" "}
                  <Sha sha={pr.base_sha} />
                </span>
                {pr.changed_files === 0 && !pr.run ? null : (
                  <span className="mono xsmall">
                    <span className="stat-add">+{num(pr.additions)}</span>{" "}
                    <span className="stat-del">−{num(pr.deletions)}</span> · {pr.changed_files} files
                  </span>
                )}
                {pr.run ? (
                  <Link href={`/r/${repo.id}/runs/${pr.run.id}`} className="xsmall">
                    Run #{pr.run.number}, <Time iso={pr.run.finished_at} />
                  </Link>
                ) : null}
              </div>
            </div>
            <div className="page-actions">
              <ExportMenu pull={pr} />
              <RunButton
                pullNumber={pr.number}
                label={analysed ? "Re-run" : "Analyse PR"}
                primary={!analysed}
              />
            </div>
          </div>
          {pr.analysis_status === "outdated" ? (
            <div style={{ marginTop: 10 }}>
              <Callout tone="warn" title="New commits since the last run.">
                The head moved to <Sha sha={pr.head_sha} />. Findings below are from run #{pr.run?.number} at{" "}
                <Sha sha={pr.run?.commit_sha} />. Re-run to analyse the current head.
              </Callout>
            </div>
          ) : null}
          {inProgress ? (
            <div style={{ marginTop: 10 }} role="status">
              <Callout tone="info" title={pr.analysis_status === "queued" ? "Run queued." : "Analysing."}>
                The diff and findings appear when the run completes. This page refreshes on its own.
              </Callout>
            </div>
          ) : null}
        </header>

        {!analysed ? (
          <div style={{ padding: "var(--s-6)" }}>
            <section className="panel">
              <Empty
                title={inProgress ? "Waiting for the run" : "Not analysed yet"}
                actions={
                  !inProgress ? <RunButton pullNumber={pr.number} label="Analyse this pull request" /> : null
                }
              >
                CodePilot computes the diff, parses changed files, and runs the rules against head{" "}
                <code>{pr.head_sha.slice(0, 7)}</code>. Nothing from the repository is executed.
              </Empty>
            </section>
          </div>
        ) : (
          <div className="workbench" data-tree={treeHidden ? "hidden" : "shown"}>
            <nav className="wb-tree" aria-label="Changed files">
              <div className="tree-head">
                <span>
                  {fileList.length} changed files
                  {occList.length ? ` · ${occList.length} findings` : ""}
                </span>
                <button
                  className="btn btn-ghost btn-sm btn-icon"
                  onClick={() => setTreeHidden(true)}
                  aria-label="Hide file list"
                  title="Hide file list"
                >
                  <PanelLeftClose size={14} aria-hidden />
                </button>
              </div>
              <FileTree
                files={fileList}
                currentId={currentFile?.id ?? null}
                onSelect={(id) => setParams({ file: id, finding: null })}
              />
            </nav>

            <section className="wb-diff" aria-label="Diff">
              {currentFile ? (
                <>
                  <div className="file-head">
                    {treeHidden ? (
                      <button
                        className="btn btn-ghost btn-sm btn-icon"
                        onClick={() => setTreeHidden(false)}
                        aria-label="Show file list"
                        title="Show file list"
                      >
                        <PanelLeftOpen size={14} aria-hidden />
                      </button>
                    ) : null}
                    <span className="path">
                      {currentFile.old_path && currentFile.old_path !== currentFile.path ? (
                        <>
                          <span className="muted">{currentFile.old_path} → </span>
                        </>
                      ) : null}
                      {currentFile.path}
                    </span>
                    <span className="stat">
                      <span className="stat-add">+{currentFile.additions}</span>{" "}
                      <span className="stat-del">−{currentFile.deletions}</span>
                    </span>
                    <FileBadges file={currentFile} />
                    <span className="spacer" />
                    <div className="segmented" role="group" aria-label="Diff layout">
                      <button aria-pressed={view === "unified"} onClick={() => setViewPref("unified")}>
                        <Rows3 size={12} aria-hidden /> Unified
                      </button>
                      <button
                        aria-pressed={view === "split"}
                        onClick={() => setViewPref("split")}
                        disabled={narrow}
                        title={narrow ? "Side-by-side needs a wider screen" : undefined}
                      >
                        <Columns2 size={12} aria-hidden /> Split
                      </button>
                    </div>
                  </div>
                  {fileDetail.isPending ? (
                    <div style={{ padding: 14 }}>
                      <Loading label="Loading diff" lines={10} />
                    </div>
                  ) : fileDetail.isError ? (
                    <ErrorState error={fileDetail.error} onRetry={() => fileDetail.refetch()} />
                  ) : (
                    <>
                      {fileDetail.data.status === "truncated" ? (
                        <div className="diff-banner" role="note">
                          <FileText size={14} aria-hidden />
                          <span>
                            Showing the first {num(fileDetail.data.rows_shown)} of{" "}
                            {num(fileDetail.data.total_rows)} diff rows. The rest is over the{" "}
                            {SKIP_REASON_LABEL[fileDetail.data.skip_reason ?? ""] ?? "diff size limit"}.
                            Findings on hidden lines are listed above the diff.
                          </span>
                        </div>
                      ) : null}
                      {!fileDetail.data.analysed && fileDetail.data.status === "ok" ? (
                        <div
                          className="diff-banner"
                          style={{ background: "var(--surface-panel)" }}
                          role="note"
                        >
                          <FileText size={14} aria-hidden />
                          <span>Rendered, not analysed: no parser runs for this file type.</span>
                        </div>
                      ) : null}
                      <OutsideFindings
                        file={fileDetail.data}
                        selectedId={findingParam}
                        onSelect={selectFinding}
                      />
                      <FileState file={fileDetail.data} />
                      {fileDetail.data.rows.length ? (
                        <DiffTable
                          file={fileDetail.data}
                          view={view}
                          selectedId={findingParam}
                          onSelect={selectFinding}
                        />
                      ) : null}
                    </>
                  )}
                </>
              ) : files.isPending ? (
                <div style={{ padding: 14 }}>
                  <Loading />
                </div>
              ) : (
                <Empty title="No file changes stored">The run recorded no diff for the current head.</Empty>
              )}
            </section>

            <aside className="wb-inspector" aria-label="Inspector">
              {findingParam ? (
                <FindingDetailView
                  key={findingParam}
                  id={findingParam}
                  showSnippet={!findingInCurrentDiff}
                  onJump={(f) => {
                    const file = pathToFile.get(f.path);
                    if (file) {
                      pendingScroll.current = { fileId: file.id, line: f.start_line };
                      setParams({ file: file.id });
                      const el = document.getElementById(rowId(file.id, f.start_line));
                      if (el) centreInScroller(el);
                    }
                  }}
                  header={
                    <button
                      className="link-button xsmall"
                      style={{ marginBottom: 8 }}
                      onClick={() => setParams({ finding: null })}
                    >
                      <ArrowLeft size={12} aria-hidden style={{ verticalAlign: -1 }} /> All findings in this
                      pull request
                    </button>
                  }
                />
              ) : (
                <>
                  <PullSummary pull={pr} onCite={onCite} />
                  <FindingList
                    list={occList}
                    loading={occurrences.isPending}
                    onSelect={selectFinding}
                    changedPaths={new Set(fileList.map((f) => f.path))}
                  />
                </>
              )}
              <div className="inspector-section xsmall muted">
                Keys: <Kbd>n</Kbd> <Kbd>p</Kbd> next and previous finding, <Kbd>]</Kbd> <Kbd>[</Kbd> files,{" "}
                <Kbd>u</Kbd> <Kbd>s</Kbd> unified or split, <Kbd>Esc</Kbd> back to the list.
              </div>
            </aside>
          </div>
        )}
      </div>
    </main>
  );
}

function FileBadges({ file }: { file: DiffFile }) {
  if (file.status !== "ok") {
    return (
      <span
        className={`badge ${file.status === "truncated" || file.status === "too_large" ? "run-outdated" : "outline"}`}
      >
        {DIFF_STATUS_LABEL[file.status]}
      </span>
    );
  }
  if (!file.analysed) return <span className="badge outline">Not analysed</span>;
  return null;
}

const CT_LETTER: Record<string, string> = { added: "A", modified: "M", deleted: "D", renamed: "R" };

function FileTree({
  files,
  currentId,
  onSelect,
}: {
  files: DiffFile[];
  currentId: string | null;
  onSelect: (id: string) => void;
}) {
  const groups = useMemo(() => {
    const m = new Map<string, DiffFile[]>();
    for (const f of files) {
      const d = dirOf(f.path);
      m.set(d, [...(m.get(d) ?? []), f]);
    }
    return [...m.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [files]);
  return (
    <ul className="tree">
      {groups.map(([dir, list]) => (
        <li key={dir}>
          <div className="tree-dir">{dir ? `${dir}/` : "(root)"}</div>
          <ul className="tree" style={{ padding: 0 }}>
            {list.map((f) => (
              <li key={f.id}>
                <button
                  className="tree-file"
                  aria-current={f.id === currentId ? "true" : undefined}
                  onClick={() => onSelect(f.id)}
                  title={`${f.path} · ${f.change_type} · ${DIFF_STATUS_LABEL[f.status]}${f.skip_reason ? ` (${SKIP_REASON_LABEL[f.skip_reason] ?? f.skip_reason})` : ""}`}
                >
                  <span className={`ct ct-${f.change_type}`} aria-label={f.change_type}>
                    {CT_LETTER[f.change_type] ?? "?"}
                  </span>
                  <span className="fname" style={f.status !== "ok" ? { color: "var(--ink-3)" } : undefined}>
                    {baseName(f.path)}
                    {f.status !== "ok" ? (
                      <span className="visually-hidden">, {DIFF_STATUS_LABEL[f.status]}</span>
                    ) : null}
                  </span>
                  <span className="fstat">
                    {f.status === "binary"
                      ? "bin"
                      : f.status === "skipped"
                        ? "skip"
                        : f.status === "truncated"
                          ? "trunc"
                          : null}
                    {f.finding_count ? (
                      <span className="fcount" aria-label={`${f.finding_count} findings`}>
                        {f.finding_count}
                      </span>
                    ) : null}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  );
}

function FindingList({
  list,
  loading,
  onSelect,
  changedPaths,
}: {
  list: Occurrence[];
  loading: boolean;
  onSelect: (id: string) => void;
  changedPaths: Set<string>;
}) {
  const onChanged = list.filter((o) => o.in_changed_lines);
  const inFiles = list.filter((o) => !o.in_changed_lines && changedPaths.has(o.path));
  const elsewhere = list.filter((o) => !o.in_changed_lines && !changedPaths.has(o.path));
  const group = (title: string, note: string, items: Occurrence[]) =>
    items.length ? (
      <div style={{ marginTop: 10 }}>
        <h4 className="xsmall" style={{ fontWeight: 600 }}>
          {title}{" "}
          <span className="muted" style={{ fontWeight: 400 }}>
            · {items.length}
          </span>
        </h4>
        <p className="xsmall muted" style={{ marginBottom: 6 }}>
          {note}
        </p>
        <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 4 }}>
          {items.map((o) => (
            <li key={o.finding_id}>
              <button
                className="anno-chip"
                style={{ flexWrap: "wrap" }}
                onClick={() => onSelect(o.finding_id)}
              >
                <SeverityBadge severity={o.severity} />
                <span className="rule">{o.rule_id}</span>
                {o.is_new ? <span className="badge outline">new</span> : null}
                {o.status !== "open" ? <span className={`badge st-${o.status}`}>{o.status}</span> : null}
                <span className="msg" style={{ flexBasis: "100%", whiteSpace: "normal" }}>
                  <RuleMessage text={o.message} />
                </span>
                <span className="loc">
                  {o.path}:{o.start_line}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    ) : null;
  return (
    <section className="inspector-section" aria-labelledby="pr-findings-title">
      <h3 id="pr-findings-title" style={{ margin: 0 }}>
        Findings
      </h3>
      {loading ? (
        <Loading lines={4} />
      ) : list.length === 0 ? (
        <p className="small muted" style={{ marginTop: 6 }}>
          No findings at this head. That means no rule matched, not that the change is safe.
        </p>
      ) : (
        <>
          {group("On changed lines", "Evidence overlaps lines this pull request adds.", onChanged)}
          {group(
            "In changed files",
            "In files this pull request touches, on lines it does not change.",
            inFiles,
          )}
          {group(
            "Elsewhere",
            "Repository-wide findings at this head, such as dependency or cycle rules.",
            elsewhere,
          )}
        </>
      )}
    </section>
  );
}

function ExportMenu({ pull }: { pull: PullDetail }) {
  const repo = useRepo();
  const allowed = can(repo.role, "reviewer");
  const [commentOpen, setCommentOpen] = useState(false);
  const [comment, setComment] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const disabled = !allowed || !pull.run;
  const why = !allowed ? roleNeeded("reviewer") : !pull.run ? "Export needs a completed run." : undefined;
  async function openComment() {
    setCommentOpen(true);
    setCopied(false);
    setComment(null);
    const res = await fetch(downloadUrl(`/pulls/${pull.id}/report`, { format: "comment" }), {
      credentials: "same-origin",
    });
    setComment(res.ok ? await res.text() : "Could not load the draft.");
  }
  return (
    <>
      <details className="export-menu" style={{ position: "relative" }}>
        <summary
          className={`btn${disabled ? " is-disabled" : ""}`}
          aria-disabled={disabled}
          title={why}
          onClick={(e) => disabled && e.preventDefault()}
        >
          <Download size={13} aria-hidden /> Export
        </summary>
        <div className="menu" role="menu">
          <a role="menuitem" href={downloadUrl(`/pulls/${pull.id}/report`, { format: "md" })} download>
            Review report (Markdown)
            <span>Findings with evidence links, limitations</span>
          </a>
          <a role="menuitem" href={downloadUrl(`/pulls/${pull.id}/report`, { format: "json" })} download>
            Review report (JSON)
            <span>Same content, machine-readable</span>
          </a>
          <button role="menuitem" onClick={openComment}>
            Comment draft
            <span>Text to paste into a review yourself</span>
          </button>
        </div>
      </details>
      <Dialog
        open={commentOpen}
        onClose={() => setCommentOpen(false)}
        title="Review comment draft"
        description="CodePilot never posts to GitHub. Copy this and post it yourself if you want to."
        footer={
          <>
            <button className="btn" onClick={() => setCommentOpen(false)}>
              Close
            </button>
            <button
              className="btn btn-primary"
              disabled={!comment}
              onClick={async () => {
                if (comment) await navigator.clipboard.writeText(comment);
                setCopied(true);
              }}
            >
              {copied ? "Copied" : "Copy to clipboard"}
            </button>
          </>
        }
      >
        {comment === null ? (
          <Loading lines={6} />
        ) : (
          <textarea
            className="textarea mono"
            readOnly
            value={comment}
            rows={14}
            aria-label="Comment draft"
            style={{ fontSize: "var(--text-xs)" }}
          />
        )}
      </Dialog>
    </>
  );
}

/**
 * Centre a diff row inside its own scrolling pane. scrollIntoView would also scroll the
 * document and every other ancestor, pushing the page header out of view.
 */
function centreInScroller(el: HTMLElement) {
  let box: HTMLElement | null = el.parentElement;
  while (box) {
    const oy = getComputedStyle(box).overflowY;
    if ((oy === "auto" || oy === "scroll") && box.scrollHeight > box.clientHeight) break;
    box = box.parentElement;
  }
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!box) {
    // Small screens: the document itself scrolls.
    el.scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
    return;
  }
  const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
  box.scrollTo({
    top: Math.max(0, top - box.clientHeight / 2 + el.clientHeight / 2),
    behavior: reduce ? "auto" : "smooth",
  });
}
