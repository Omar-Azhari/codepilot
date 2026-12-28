"use client";

import type { ReactNode } from "react";

import { RepoShell } from "@/components/shell";

export default function RepoLayout({ children }: { children: ReactNode }) {
  return <RepoShell>{children}</RepoShell>;
}
