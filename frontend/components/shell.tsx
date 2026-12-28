"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Boxes,
  FileWarning,
  GitPullRequest,
  LayoutList,
  ListChecks,
  LogOut,
  Network,
  Settings,
} from "lucide-react";
import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { createContext, useContext, type ReactNode } from "react";

import { api } from "@/lib/api";
import type { RepositoryDetail, Workspace } from "@/lib/types";

import { RequireSession, useMe, useSignOut } from "./session";
import { ErrorState, Loading, Sha, Time } from "./ui";

const RepoCtx = createContext<RepositoryDetail | null>(null);

export function useRepo(): RepositoryDetail {
  const r = useContext(RepoCtx);
  if (!r) throw new Error("useRepo outside RepoShell");
  return r;
}

export function useRepoQuery(repoId: string) {
  return useQuery({
    queryKey: ["repo", repoId],
    queryFn: () => api.get<RepositoryDetail>(`/repositories/${repoId}`),
    refetchInterval: (q) => (q.state.data?.freshness.state === "analysing" ? 4000 : 30_000),
  });
}

function TopBar({
  workspace,
  repo,
}: {
  workspace?: { slug: string; name: string };
  repo?: RepositoryDetail;
}) {
  const me = useMe();
  const signOut = useSignOut();
  const role = repo?.role ?? me.memberships.find((m) => m.workspace_slug === workspace?.slug)?.role;
  return (
    <header className="topbar">
      <Link className="wordmark" href="/" aria-label="CodePilot, all workspaces">
        <span className="wordmark-mark" aria-hidden />
        <span className="hide-sm">CodePilot</span>
      </Link>
      <nav className="crumbs" aria-label="Breadcrumb">
        {workspace ? (
          <>
            <span className="sep" aria-hidden>
              /
            </span>
            <Link href={`/w/${workspace.slug}`} className="hide-sm">
              {workspace.name}
            </Link>
          </>
        ) : null}
        {repo ? (
          <>
            <span className="sep hide-sm" aria-hidden>
              /
            </span>
            <Link href={`/r/${repo.id}`} className="here" aria-current="page">
              {repo.name}
            </Link>
          </>
        ) : null}
      </nav>
      <div className="topbar-meta">
        {repo ? (
          <>
            <span
              className="ref-chip"
              title={`Default branch ${repo.default_branch}, last analysed commit ${repo.last_indexed_sha ?? "none"}`}
            >
              {repo.default_branch}
              <span className="sha">
                @ {repo.last_indexed_sha ? <Sha sha={repo.last_indexed_sha} /> : "not analysed"}
              </span>
            </span>
            <span className="hide-sm">
              Indexed <Time iso={repo.last_indexed_at} />
            </span>
          </>
        ) : null}
        <span className="hide-sm" title={me.user.email}>
          {me.user.display_name}
          {role ? <span className="muted"> · {role}</span> : null}
        </span>
        <button className="btn btn-ghost btn-sm" onClick={signOut} aria-label="Sign out">
          <LogOut size={14} aria-hidden />
          <span className="hide-sm">Sign out</span>
        </button>
      </div>
    </header>
  );
}

const NAV = [
  { href: "", label: "Overview", icon: LayoutList },
  { href: "/pulls", label: "Pull requests", icon: GitPullRequest, count: "prs" },
  { href: "/findings", label: "Findings", icon: FileWarning, count: "findings" },
  { href: "/architecture", label: "Architecture", icon: Network },
  { href: "/dependencies", label: "Dependencies", icon: Boxes },
  { href: "/runs", label: "Runs", icon: ListChecks },
  { href: "/settings", label: "Settings", icon: Settings },
] as const;

function SideNav({ repo }: { repo: RepositoryDetail }) {
  const pathname = usePathname();
  const base = `/r/${repo.id}`;
  return (
    <nav className="sidenav" aria-label="Repository">
      <div className="sidenav-section">Repository</div>
      <ul>
        {NAV.map((item) => {
          const href = base + item.href;
          const active = item.href === "" ? pathname === base : pathname.startsWith(href);
          const Icon = item.icon;
          const count =
            "count" in item
              ? item.count === "prs"
                ? repo.open_pull_requests
                : repo.open_findings
              : undefined;
          return (
            <li key={item.label}>
              <Link href={href} aria-current={active ? "page" : undefined} title={item.label}>
                <Icon size={15} aria-hidden />
                <span className="nav-label">{item.label}</span>
                {count !== undefined ? (
                  <span className="count" aria-label={`${count} open`}>
                    {count}
                  </span>
                ) : null}
              </Link>
            </li>
          );
        })}
      </ul>
      <div className="sidenav-foot">
        {repo.synthetic ? (
          <p>
            <strong style={{ color: "var(--ink-2)", fontWeight: 500 }}>Synthetic fixture.</strong> Fictional
            code and people, served from the fixture adapter.
          </p>
        ) : (
          <p>
            GitHub, read-only. <span className="mono">{repo.provider_ref}</span>
          </p>
        )}
      </div>
    </nav>
  );
}

export function RepoShell({ children }: { children: ReactNode }) {
  return (
    <RequireSession>
      <RepoShellInner>{children}</RepoShellInner>
    </RequireSession>
  );
}

function RepoShellInner({ children }: { children: ReactNode }) {
  const { repoId } = useParams<{ repoId: string }>();
  const me = useMe();
  const q = useRepoQuery(repoId);
  if (q.isPending) {
    return (
      <div className="shell">
        <header className="topbar">
          <span className="wordmark">
            <span className="wordmark-mark" aria-hidden />
            CodePilot
          </span>
        </header>
        <nav className="sidenav" aria-label="Repository" />
        <main className="main" id="main">
          <Loading label="Loading repository" />
        </main>
      </div>
    );
  }
  if (q.isError) {
    return (
      <div className="shell">
        <TopBar />
        <nav className="sidenav" aria-label="Repository" />
        <main className="main" id="main">
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        </main>
      </div>
    );
  }
  const repo = q.data;
  const wsName =
    me.memberships.find((m) => m.workspace_id === repo.workspace_id)?.workspace_name ?? repo.workspace_slug;
  return (
    <RepoCtx.Provider value={repo}>
      <div className="shell">
        <TopBar workspace={{ slug: repo.workspace_slug, name: wsName }} repo={repo} />
        <SideNav repo={repo} />
        {children}
      </div>
    </RepoCtx.Provider>
  );
}

export function WorkspaceShell({ slug, children }: { slug: string; children: (ws: Workspace) => ReactNode }) {
  return (
    <RequireSession>
      <WorkspaceShellInner slug={slug}>{children}</WorkspaceShellInner>
    </RequireSession>
  );
}

function WorkspaceShellInner({ slug, children }: { slug: string; children: (ws: Workspace) => ReactNode }) {
  const q = useQuery({ queryKey: ["workspaces"], queryFn: () => api.get<Workspace[]>("/workspaces") });
  const ws = q.data?.find((w) => w.slug === slug);
  return (
    <div className="shell" style={{ gridTemplateColumns: "minmax(0,1fr)" }}>
      <TopBar workspace={ws ? { slug: ws.slug, name: ws.name } : undefined} />
      <main className="main" id="main" style={{ maxWidth: 1200, width: "100%", margin: "0 auto" }}>
        {q.isPending ? (
          <Loading />
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : !ws ? (
          <ErrorState error={{ status: 404 }} />
        ) : (
          children(ws)
        )}
      </main>
    </div>
  );
}
