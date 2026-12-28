"use client";

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { ToastProvider } from "@/components/toast";
import { ApiError } from "@/lib/api";

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        queryCache: new QueryCache({
          onError: (e) => {
            // An expired session anywhere sends the user back to sign in.
            if (e instanceof ApiError && e.status === 401 && !location.pathname.startsWith("/login")) {
              // Outside React: a hard navigation also drops every cached query from the expired session.
              // eslint-disable-next-line @next/next/no-location-assign-relative-destination
              location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
            }
          },
        }),
        mutationCache: new MutationCache(),
        defaultOptions: {
          queries: {
            staleTime: 15_000,
            refetchOnWindowFocus: false,
            retry: (count, e) => !(e instanceof ApiError && e.status > 0 && e.status < 500) && count < 2,
          },
        },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <ToastProvider>{children}</ToastProvider>
    </QueryClientProvider>
  );
}
