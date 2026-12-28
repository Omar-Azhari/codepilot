"use client";

import { num } from "@/lib/format";
import type { Pull } from "@/lib/types";

import { RunBadge } from "./ui";

const HINT: Record<string, string> = {
  not_analysed: "No run for the current head commit.",
  outdated: "The pull request has new commits since the last run.",
  failed: "The latest run failed. Open Runs for the error.",
  cancelled: "The latest run was cancelled.",
  queued: "Waiting for a worker.",
  running: "A worker is analysing it now.",
  completed: "Analysed at the current head commit.",
};

export function PullStatus({ pull }: { pull: Pull }) {
  return (
    <span title={HINT[pull.analysis_status]}>
      <RunBadge status={pull.analysis_status} />
    </span>
  );
}

/** Size bucket from changed lines: labels, not a quality score. */
export function sizeLabel(p: Pull): string {
  const n = p.additions + p.deletions;
  if (n < 50) return "Small";
  if (n < 400) return "Medium";
  if (n < 1500) return "Large";
  return "Very large";
}

/** Line counts are only known once a run has computed the diff. */
export function PullSize({ pull }: { pull: Pull }) {
  if (pull.changed_files === 0 && pull.analysis_status === "not_analysed") {
    return (
      <span className="muted" title="Computed when the pull request is analysed">
        not computed
      </span>
    );
  }
  return (
    <>
      <span className="stat-add">+{num(pull.additions)}</span>{" "}
      <span className="stat-del">−{num(pull.deletions)}</span>
      <div className="cell-sub">
        {sizeLabel(pull)} · {pull.changed_files} files
      </div>
    </>
  );
}
