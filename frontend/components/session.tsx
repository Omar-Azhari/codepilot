"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, type ReactNode } from "react";

import { api, ApiError, setCsrfToken } from "@/lib/api";
import type { Me } from "@/lib/types";

import { Loading } from "./ui";

const SessionCtx = createContext<Me | null>(null);

export function useMe(): Me {
  const me = useContext(SessionCtx);
  if (!me) throw new Error("useMe outside RequireSession");
  return me;
}

export function useMeQuery() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      try {
        const me = await api.get<Me>("/auth/me");
        setCsrfToken(me.csrf_token);
        return me;
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return null;
        throw e;
      }
    },
    staleTime: 60_000,
    retry: (count, e) => !(e instanceof ApiError && e.status < 500) && count < 2,
  });
}

/** Gate for signed-in pages: redirects to /login with a return path when the session is missing. */
export function RequireSession({ children }: { children: ReactNode }) {
  const q = useMeQuery();
  const router = useRouter();
  const pathname = usePathname();
  useEffect(() => {
    if (q.isSuccess && q.data === null) {
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    }
  }, [q.isSuccess, q.data, router, pathname]);
  if (q.isPending || (q.isSuccess && q.data === null)) {
    return (
      <div style={{ padding: 40, maxWidth: 640 }}>
        <Loading label="Checking your session" lines={3} />
      </div>
    );
  }
  if (q.isError) {
    return (
      <div style={{ padding: 40 }} role="alert">
        Could not load your session.{" "}
        <button className="link-button" onClick={() => q.refetch()}>
          Try again
        </button>
      </div>
    );
  }
  return <SessionCtx.Provider value={q.data}>{children}</SessionCtx.Provider>;
}

export function useSignOut() {
  const qc = useQueryClient();
  const router = useRouter();
  return async () => {
    try {
      await api.post("/auth/logout");
    } finally {
      setCsrfToken(null);
      qc.clear();
      router.replace("/login");
    }
  };
}
