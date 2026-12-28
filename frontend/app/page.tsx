"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { RequireSession } from "@/components/session";
import { ErrorState, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type { Workspace } from "@/lib/types";

function Landing() {
  const router = useRouter();
  const ws = useQuery({ queryKey: ["workspaces"], queryFn: () => api.get<Workspace[]>("/workspaces") });
  useEffect(() => {
    const first = ws.data?.[0];
    if (first) router.replace(`/w/${first.slug}`);
  }, [ws.data, router]);
  if (ws.isError) return <ErrorState error={ws.error} onRetry={() => ws.refetch()} />;
  if (ws.data && ws.data.length === 0) {
    return (
      <div style={{ padding: 40 }}>
        <h1>No workspaces yet</h1>
        <p className="muted" style={{ marginTop: 8 }}>
          Your account is not a member of any workspace. Ask an owner to add you.
        </p>
      </div>
    );
  }
  return (
    <div style={{ padding: 40, maxWidth: 640 }}>
      <Loading label="Opening your workspace" lines={3} />
    </div>
  );
}

export default function Home() {
  return (
    <RequireSession>
      <Landing />
    </RequireSession>
  );
}
