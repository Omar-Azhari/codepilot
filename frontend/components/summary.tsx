"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { EvidenceRef, PullDetail, Summary } from "@/lib/types";

import { useRepo } from "./shell";
import { useToast } from "./toast";
import { can, roleNeeded, Time } from "./ui";

export function PullSummary({ pull, onCite }: { pull: PullDetail; onCite: (e: EvidenceRef) => void }) {
  const repo = useRepo();
  const qc = useQueryClient();
  const toast = useToast();
  const [showRejected, setShowRejected] = useState(false);
  const gen = useMutation({
    mutationFn: () => api.post<Summary>(`/pulls/${pull.id}/summary`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["pull", repo.id, pull.number] });
      toast.show("Summary regenerated.");
    },
    onError: (e) => toast.show(e instanceof ApiError ? e.message : "Summary failed.", { tone: "error" }),
  });

  const canSummarise = can(repo.role, "reviewer");
  const s = pull.summary;
  const byId = new Map((s?.evidence ?? []).map((e) => [e.id, e]));

  return (
    <section className="inspector-section" aria-labelledby="summary-title">
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
        <h3 id="summary-title" style={{ margin: 0 }}>
          Summary
        </h3>
        {s ? <span className="badge outline">From rules</span> : null}
      </div>
      {!s ? (
        <p className="small muted">No summary for the latest run yet.</p>
      ) : (
        <>
          <div>
            {s.paragraphs.map((p, i) => (
              <p key={i} className="summary-para">
                {p.text}{" "}
                {p.citations.map((c) => {
                  const ev = byId.get(c);
                  if (!ev) return null;
                  const clickable = !!(ev.finding_id || ev.diff_file_id);
                  return clickable ? (
                    <button
                      key={c}
                      className="cite"
                      onClick={() => onCite(ev)}
                      title={ev.label}
                      aria-label={`Evidence ${c}: ${ev.label}`}
                    >
                      {c}
                    </button>
                  ) : (
                    <span key={c} className="cite" title={ev.label}>
                      {c}
                    </span>
                  );
                })}
              </p>
            ))}
          </div>
          <p className="xsmall muted" style={{ marginTop: 8 }}>
            Built from this run&apos;s findings and diff statistics. <Time iso={s.created_at} />.
          </p>
          {s.rejected_claims.length ? (
            <div style={{ marginTop: 6 }}>
              <button
                className="link-button xsmall"
                aria-expanded={showRejected}
                onClick={() => setShowRejected((v) => !v)}
              >
                {s.rejected_claims.length} sentence{s.rejected_claims.length === 1 ? "" : "s"} dropped by the
                citation check
              </button>
              {showRejected ? (
                <ul className="xsmall muted" style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                  {s.rejected_claims.map((r, i) => (
                    <li key={i}>
                      {r.reason}: <q>{r.text}</q>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </>
      )}
      <div className="row" style={{ marginTop: 10 }}>
        <button
          className="btn btn-sm"
          disabled={!canSummarise || gen.isPending}
          title={canSummarise ? undefined : roleNeeded("reviewer")}
          onClick={() => gen.mutate()}
        >
          {s ? "Regenerate" : "Generate summary"}
        </button>
      </div>
    </section>
  );
}
