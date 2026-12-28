"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { WorkspaceShell } from "@/components/shell";
import { useToast } from "@/components/toast";
import { Callout, can, Empty, Panel, roleNeeded, Sha, Time } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { num } from "@/lib/format";
import { useSystemStatus } from "@/lib/hooks";
import type { Credential, RepositoryBrief, Role } from "@/lib/types";

export default function WorkspacePage() {
  const { slug } = useParams<{ slug: string }>();
  return (
    <WorkspaceShell slug={slug}>
      {(ws) => (
        <>
          <header className="page-header">
            <div>
              <div className="eyebrow">
                {ws.synthetic ? "Synthetic demo workspace" : "Workspace"} · your role: {ws.role}
              </div>
              <h1>{ws.name}</h1>
              <p className="lede">
                Repositories connected to this workspace. Each one is indexed read-only at exact commits.
              </p>
            </div>
          </header>
          {ws.repositories.length === 0 ? (
            <section className="panel">
              <Empty title="No repositories yet">
                An owner can connect a GitHub repository from a repository&apos;s settings, or seed the
                fixture repositories with the demo reset command.
              </Empty>
            </section>
          ) : (
            <section className="panel" aria-label="Repositories">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Repository</th>
                    <th scope="col">Source</th>
                    <th scope="col">Last indexed</th>
                    <th scope="col" className="num">
                      Open PRs
                    </th>
                    <th scope="col" className="num">
                      Open findings
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {ws.repositories.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <Link className="cell-title mono" href={`/r/${r.id}`}>
                          {r.name}
                        </Link>
                        {r.description ? <div className="cell-sub">{r.description}</div> : null}
                      </td>
                      <td className="xsmall">
                        {r.provider === "fixture" ? "Fixture (synthetic)" : "GitHub, read-only"}
                        <div className="cell-sub mono">{r.provider_ref}</div>
                      </td>
                      <td className="xsmall">
                        {r.last_indexed_sha ? (
                          <>
                            <span className="mono">{r.default_branch}</span> @{" "}
                            <Sha sha={r.last_indexed_sha} />
                            <div className="cell-sub">
                              <Time iso={r.last_indexed_at} />
                            </div>
                          </>
                        ) : (
                          <span className="muted">Not analysed</span>
                        )}
                      </td>
                      <td className="num">{num(r.open_pull_requests)}</td>
                      <td className="num">{num(r.open_findings)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
          <div style={{ marginTop: 20, maxWidth: 760 }}>
            <ConnectRepo workspaceId={ws.id} role={ws.role} />
          </div>
        </>
      )}
    </WorkspaceShell>
  );
}

function ConnectRepo({ workspaceId, role }: { workspaceId: string; role: Role }) {
  const owner = can(role, "owner");
  const status = useSystemStatus();
  const qc = useQueryClient();
  const toast = useToast();
  const creds = useQuery({
    queryKey: ["credentials", workspaceId],
    queryFn: () => api.get<Credential[]>(`/workspaces/${workspaceId}/credentials`),
    enabled: owner,
  });
  const [repo, setRepo] = useState("");
  const [cred, setCred] = useState("");
  const effectiveCred = cred || (!status.data?.github_token_configured ? (creds.data?.[0]?.id ?? "") : "");
  const [err, setErr] = useState<string | null>(null);
  const connect = useMutation({
    mutationFn: () =>
      api.post<RepositoryBrief>(`/workspaces/${workspaceId}/repositories`, {
        repo: repo.trim(),
        credential_id: effectiveCred || undefined,
      }),
    onSuccess: (r) => {
      setRepo("");
      setErr(null);
      qc.invalidateQueries({ queryKey: ["workspaces"] });
      toast.show(`Connected ${r.provider_ref}. Run an analysis from its overview.`);
    },
    onError: (e) => setErr(e instanceof ApiError ? e.message : "Could not connect the repository."),
  });
  const valid = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$/.test(repo.trim());
  const hasToken = !!status.data?.github_token_configured || (creds.data?.length ?? 0) > 0;
  return (
    <Panel
      id="connect"
      title="Connect a GitHub repository"
      note="Read-only: CodePilot fetches commits, trees and pull requests through the REST API and never writes to GitHub."
    >
      {!owner ? (
        <p className="small muted">{roleNeeded("owner")}</p>
      ) : (
        <form
          className="stack-sm"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid) return setErr("Use the form owner/name, for example octo-org/billing-api.");
            connect.mutate();
          }}
        >
          <Callout tone="warn">
            Only connect repositories you are authorised to analyse. Private repositories need a token with
            read access; their code is stored in this server&apos;s database.
          </Callout>
          <div className="row" style={{ alignItems: "flex-end" }}>
            <div className="field" style={{ flex: "2 1 240px" }}>
              <label htmlFor="gh-repo">Repository</label>
              <input
                id="gh-repo"
                className="input mono"
                placeholder="owner/name"
                value={repo}
                onChange={(e) => setRepo(e.target.value)}
                aria-invalid={!!err && !valid}
              />
            </div>
            <div className="field" style={{ flex: "1 1 180px" }}>
              <label htmlFor="gh-cred">Token</label>
              <select
                id="gh-cred"
                className="select"
                value={effectiveCred}
                onChange={(e) => setCred(e.target.value)}
              >
                {status.data?.github_token_configured ? <option value="">Server token</option> : null}
                {(creds.data ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label} (••••{c.last4})
                  </option>
                ))}
              </select>
            </div>
            <button
              className="btn btn-primary"
              type="submit"
              disabled={connect.isPending || !hasToken}
              title={hasToken ? undefined : "Needs a GitHub token first"}
            >
              {connect.isPending ? "Connecting…" : "Connect"}
            </button>
          </div>
          {!hasToken ? (
            <p className="xsmall muted">
              Connecting needs a read-only GitHub token: none is configured on the server or stored in this
              workspace. Add one under a repository&apos;s Settings, Credentials.
            </p>
          ) : null}
          {err ? <Callout tone="danger">{err}</Callout> : null}
        </form>
      )}
    </Panel>
  );
}
