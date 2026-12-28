"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { api, ApiError } from "@/lib/api";
import { relativeTime, shortSha } from "@/lib/format";
import type { Commit, Page, Pull, Run } from "@/lib/types";

import { useRepo } from "./shell";
import { useToast } from "./toast";
import { Callout, can, Dialog, roleNeeded } from "./ui";

/** Button + dialog to request an analysis run for an exact commit or an open pull request. */
export function RunButton({
  pullNumber,
  label = "Run analysis",
  primary = true,
  size,
}: {
  pullNumber?: number;
  label?: string;
  primary?: boolean;
  size?: "sm";
}) {
  const repo = useRepo();
  const [open, setOpen] = useState(false);
  const allowed = can(repo.role, "maintainer");
  return (
    <>
      <button
        className={`btn ${primary ? "btn-primary" : ""} ${size === "sm" ? "btn-sm" : ""}`}
        onClick={() => setOpen(true)}
        disabled={!allowed}
        title={allowed ? undefined : roleNeeded("maintainer")}
      >
        <Play size={13} aria-hidden />
        {label}
      </button>
      {!allowed ? <span className="visually-hidden">{roleNeeded("maintainer")}</span> : null}
      <RunDialog open={open} onClose={() => setOpen(false)} pullNumber={pullNumber} />
    </>
  );
}

function RunDialog({
  open,
  onClose,
  pullNumber,
}: {
  open: boolean;
  onClose: () => void;
  pullNumber?: number;
}) {
  const repo = useRepo();
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const [target, setTarget] = useState<string>(pullNumber ? `pr:${pullNumber}` : "head");
  const commits = useQuery({
    queryKey: ["commits", repo.id],
    queryFn: () => api.get<Commit[]>(`/repositories/${repo.id}/commits`),
    enabled: open,
  });
  const pulls = useQuery({
    queryKey: ["pulls", repo.id, "open", 1],
    queryFn: () => api.get<Page<Pull>>(`/repositories/${repo.id}/pulls`, { state: "open" }),
    enabled: open,
  });
  const create = useMutation({
    mutationFn: () => {
      const body =
        target === "head"
          ? {}
          : target.startsWith("pr:")
            ? { pull_number: Number(target.slice(3)) }
            : { commit: target.slice(7) };
      return api.post<{ run: Run; deduplicated: boolean }>(`/repositories/${repo.id}/runs`, body);
    },
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["runs", repo.id] });
      qc.invalidateQueries({ queryKey: ["repo", repo.id] });
      qc.invalidateQueries({ queryKey: ["overview", repo.id] });
      qc.invalidateQueries({ queryKey: ["pulls", repo.id] });
      toast.show(
        res.deduplicated
          ? `Run #${res.run.number} is already ${res.run.status} for that commit, showing it.`
          : `Run #${res.run.number} queued for ${shortSha(res.run.commit_sha)}.`,
      );
      onClose();
      router.push(`/r/${repo.id}/runs/${res.run.id}`);
    },
  });
  const err = create.error instanceof ApiError ? create.error : null;
  const headSha = repo.branches[repo.default_branch];

  return (
    <Dialog
      open={open}
      onClose={() => {
        create.reset();
        onClose();
      }}
      title="Run analysis"
      description="Analyses one exact commit. Repository code is parsed but never installed or executed."
      footer={
        <>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-primary" onClick={() => create.mutate()} disabled={create.isPending}>
            {create.isPending ? "Queuing…" : "Queue run"}
          </button>
        </>
      }
    >
      <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="field-label" style={{ marginBottom: 6 }}>
          What to analyse
        </legend>
        <div className="radio-cards" style={{ maxHeight: 320, overflowY: "auto" }}>
          <label className="radio-card">
            <input
              type="radio"
              name="target"
              checked={target === "head"}
              onChange={() => setTarget("head")}
            />
            <span>
              Head of <code>{repo.default_branch}</code>
              <span className="muted"> · {shortSha(headSha)}</span>
              <br />
              <span className="muted xsmall">The commit the branch points at now.</span>
            </span>
          </label>
          {(pulls.data?.items ?? []).map((p) => (
            <label className="radio-card" key={p.id}>
              <input
                type="radio"
                name="target"
                checked={target === `pr:${p.number}`}
                onChange={() => setTarget(`pr:${p.number}`)}
              />
              <span>
                Pull request #{p.number} <span className="muted">· {p.title}</span>
                <br />
                <span className="muted xsmall mono">
                  {p.head_branch} @ {shortSha(p.head_sha)} against {p.base_branch}
                </span>
              </span>
            </label>
          ))}
          {(commits.data ?? []).map((c) => (
            <label className="radio-card" key={c.sha}>
              <input
                type="radio"
                name="target"
                checked={target === `commit:${c.sha}`}
                onChange={() => setTarget(`commit:${c.sha}`)}
              />
              <span>
                <code>{shortSha(c.sha)}</code>{" "}
                <span className="muted">{c.branch ? `on ${c.branch}` : ""}</span> · {c.message}
                <br />
                <span className="muted xsmall">
                  {c.author_name} · {relativeTime(c.committed_at)} ·{" "}
                  {c.analysed ? "analysed before" : "not analysed"}
                </span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      {err ? (
        <Callout tone="danger">
          {err.status === 429 ? "Too many run requests. Wait a minute and try again." : err.message}
        </Callout>
      ) : null}
    </Dialog>
  );
}
