"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";

import { Callout } from "@/components/ui";
import { api, ApiError, setCsrfToken } from "@/lib/api";
import type { Me } from "@/lib/types";

interface DemoAccounts {
  demo_mode: boolean;
  password_hint?: string;
  accounts: { email: string; name: string; role: string; workspace: string }[];
}

function safeNext(next: string | null): string {
  // Only same-site relative paths: never redirect to another origin.
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/login")) return "/";
  return next;
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const demo = useQuery({
    queryKey: ["demo-accounts"],
    queryFn: () => api.get<DemoAccounts>("/auth/demo-accounts"),
  });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    setBusy(true);
    try {
      const me = await api.post<Me>("/auth/login", { email: email.trim(), password });
      setCsrfToken(me.csrf_token);
      qc.setQueryData(["me"], me);
      router.replace(safeNext(params.get("next")));
    } catch (err) {
      if (err instanceof ApiError && err.status === 429)
        setError("Too many attempts. Wait a minute and try again.");
      else if (err instanceof ApiError) setError(err.message);
      else setError("Sign-in failed.");
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <section className="login-intro" aria-labelledby="intro-title">
        <span className="wordmark">
          <span className="wordmark-mark" aria-hidden />
          CodePilot
        </span>
        <div>
          <h1 id="intro-title">Static analysis for pull request review</h1>
          <p className="lede" style={{ marginTop: 14 }}>
            CodePilot snapshots an exact commit, parses TypeScript and JavaScript with the compiler API and
            runs a small set of documented rules. Each finding links to its source lines, keeps a stable
            identity across commits and remembers how it was triaged.
          </p>
        </div>
        <ul className="login-points">
          <li>
            <span>snapshots</span>
            <span>Read-only. Repository code is parsed, never installed or run.</span>
          </li>
          <li>
            <span>graph</span>
            <span>
              Built from parsed import statements. Imports that do not resolve are shown, not guessed.
            </span>
          </li>
          <li>
            <span>triage</span>
            <span>Dismissals and acknowledgements carry over when a finding moves or comes back.</span>
          </li>
        </ul>
        <p className="muted small" style={{ marginTop: "auto" }}>
          Static analysis is not a security review. Findings are signals for a person to judge.
        </p>
      </section>
      <section className="login-form" aria-labelledby="signin-title">
        <main id="main">
          <h2 id="signin-title" style={{ marginBottom: 16 }}>
            Sign in
          </h2>
          <form
            onSubmit={submit}
            noValidate
            className="stack-sm"
            aria-describedby={error ? "login-error" : undefined}
          >
            <div className="field">
              <label htmlFor="email">Work email</label>
              <input
                id="email"
                className="input"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-invalid={!!error}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="password">Password</label>
              <input
                id="password"
                className="input"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={!!error}
                required
              />
            </div>
            {error ? (
              <div id="login-error">
                <Callout tone="danger">{error}</Callout>
              </div>
            ) : null}
            <button className="btn btn-primary" type="submit" disabled={busy} style={{ height: 34 }}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
          {demo.data?.demo_mode && demo.data.accounts.length ? (
            <div className="stack-sm" style={{ marginTop: 28 }}>
              <div>
                <h3 style={{ fontSize: "var(--text-sm)" }}>Demo accounts</h3>
                <p className="muted xsmall" style={{ marginTop: 2 }}>
                  Synthetic users on fictional fixture repositories. {demo.data.password_hint}.
                </p>
              </div>
              <div className="demo-accounts">
                {demo.data.accounts.map((a) => (
                  <button
                    key={a.email}
                    type="button"
                    className="demo-account"
                    onClick={() => {
                      setEmail(a.email);
                      document.getElementById("password")?.focus();
                    }}
                  >
                    <span>
                      <span className="who">{a.name}</span>{" "}
                      <span className="muted xsmall">· {a.workspace}</span>
                      <br />
                      <span className="em">{a.email}</span>
                    </span>
                    <span className="badge outline">{a.role}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </main>
      </section>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
