# CodePilot

[![CI](https://github.com/Omar-Azhari/codepilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Omar-Azhari/codepilot/actions/workflows/ci.yml)

CodePilot is a review workbench for TypeScript and JavaScript repositories. It takes a
read-only snapshot of an exact commit, parses it with the TypeScript compiler API, runs a
small set of documented static-analysis rules and builds the real import graph. Reviewers
then read pull requests with every finding pinned to the lines it came from, and triage
decisions (acknowledge, dismiss with a reason, resolve) follow a finding across commits.

![Pull request view with a finding selected](docs/screenshots/pull-request.png)

It ships with a synthetic repository (`quayside-dock`, a loading-dock scheduler) and three
pull requests seeded with known issues, so everything can be tried without connecting a
real repository.

## Features

- **Runs pinned to a commit.** Each analysis has a queue state, per-stage timings, a cancel
  button, a timeout and retries with backoff. Identical requests are deduplicated.
- **Pull request review.** File tree, unified or split diff with line numbers, inline
  finding markers and an inspector with evidence, rationale and identity. Binary, skipped,
  generated and truncated files are labelled as such instead of silently dropped.
- **Findings triage.** Filterable table (severity, rule, basis, branch, status) with
  keyboard navigation (`j`/`k`, `a`, `d`, `r`, `o`). Dismissals need a reason and survive
  the finding disappearing and coming back.
- **Architecture view.** Interactive import graph (layered or force layout, zoom, filter)
  plus a table view. Only edges parsed from real import statements are drawn; unresolved
  imports are shown as unresolved.
- **Dependencies.** `package.json` and `package-lock.json` are parsed to compare declared
  ranges with resolved versions. Without an advisory feed the advisory status is
  "Unknown", never "safe". OSV lookups can be turned on per workspace.
- **Evidence-linked summary and exports.** Each pull request gets a short summary built
  from its findings and diff statistics, where every sentence cites the evidence behind it.
  Reports export as Markdown, JSON or a comment draft. Nothing is ever posted to GitHub.
- **Workspaces and roles.** Viewer, reviewer, maintainer and owner, enforced on every
  endpoint. Other workspaces' data returns 404.

| Overview | Findings |
| --- | --- |
| ![Overview](docs/screenshots/overview.png) | ![Findings triage](docs/screenshots/findings.png) |
| **Architecture** | **Truncated diff** |
| ![Import graph](docs/screenshots/architecture.png) | ![Truncated and binary files](docs/screenshots/truncated-diff.png) |

## Running it

### Docker Compose

```sh
docker compose up --build
```

Open http://localhost:3000. The `migrate` service applies migrations and seeds the demo
data on first start.

### Without Docker

Needs Python 3.13+ and Node 22+. PostgreSQL comes from the `embedded-postgres` npm package
and a Redis-protocol server from `fakeredis`, so nothing else has to be installed.

```sh
npm ci
npm run setup     # backend venv + pinned packages, parser and frontend dependencies
npm run dev       # PostgreSQL, Redis, migrations, seed, API, worker and web app
```

Open http://127.0.0.1:3040. `npm run reset` drops the demo data and seeds it again.

### Demo accounts

All use the password `codepilot-demo` (set `CODEPILOT_DEMO_PASSWORD` to change it).

| Email | Role |
| --- | --- |
| maya.chen@quayside.test | Owner |
| devon.price@quayside.test | Maintainer |
| ines.duarte@quayside.test | Reviewer |
| theo.walsh@quayside.test | Viewer |
| kofi.mensah@northwind.test | Owner of a separate workspace |

### A short walkthrough

1. Sign in as Maya, open `quayside-dock` and look at the Architecture tab. There is one
   import cycle and one unresolved import.
2. Open pull request #41. Click the `CP-SEC-002` citation in the summary to jump to the
   `new Function(...)` call on line 26.
3. In Findings, search for `tokens.ts` and dismiss it as a false positive (it is a test
   signing key).
4. On the Overview, run analysis on the head of `main`. Commit c3 replaced `eval` in the
   carrier rules, so that finding is marked resolved, and the dismissal is still there.
5. Export the pull request report, then open #42 to see a binary file, a skipped generated
   file and a diff truncated at 1,200 rows.

## How it works

```
browser ── Next.js ──/api──> FastAPI ──> PostgreSQL (data + job queue)
                               │            ▲
                               ▼            │ claim with FOR UPDATE SKIP LOCKED
                             Redis <────── worker ──stdin/stdout──> Node parser
                        (wake-ups, rate limits)                (TypeScript compiler API)
```

A run goes through nine stages: resolve the commit, ingest a snapshot, compute the pull
request diff, parse, build the import graph, read dependency manifests, run the rules,
persist findings and apply the lifecycle, and write the summary.

Some decisions worth knowing about:

- **Repository code is never executed.** The parser only calls `ts.createSourceFile` and
  runs in a Node subprocess with the permission model (`--permission`, read access to its
  own directory only), a heap cap and a timeout. No `npm install`, build or test scripts
  are run for analysed repositories.
- **Snapshots, not live API calls.** Rules work on an immutable, content-addressed snapshot
  of one commit. Providers (the fixture adapter and a read-only GitHub adapter) only
  produce snapshots.
- **Secrets are masked at ingest.** Secret-looking literals are replaced with `*` of the same
  length before anything is stored or parsed, so line and column positions still match and
  the raw value never reaches the database, the UI or an export.
- **Stable finding identity.** A fingerprint is a hash of the rule, the path, a normalised
  evidence key and an occurrence index. Line numbers are left out, so adding code above a
  finding does not turn it into a new one.
- **PostgreSQL is the queue.** Jobs are rows claimed with a lease and a heartbeat. Redis only
  carries wake-up messages and rate-limit counters; if it is down, workers poll.

More detail in [docs/architecture.md](docs/architecture.md), [docs/rules.md](docs/rules.md)
and [docs/security.md](docs/security.md).

## Project layout

```
backend/    FastAPI app, worker, analysis pipeline, Alembic migrations, pytest suite
parser/     Node subprocess that extracts imports, calls, complexity and comments
frontend/   Next.js app (App Router, TanStack Query)
fixtures/   Synthetic repository layers and the labelled expectations used by the evaluation
e2e/        Playwright tests
scripts/    Local stack without Docker, README screenshots
```

## Tests

```sh
npm run test:backend            # pytest against a real local PostgreSQL
npm test --prefix parser        # parser unit tests (node:test)
npm run e2e                     # Playwright, against a running stack
```

The backend suite has 143 tests (one symlink test is skipped on Windows without the
privilege to create symlinks). Integration tests run the real pipeline, parser subprocess
and worker against PostgreSQL and cover the walkthrough above, duplicate and cancelled
runs, retries after a provider failure, timeouts, hostile file trees (path traversal,
symlinks, oversized and binary files, a `postinstall` script that must never run), role
checks, workspace isolation, CSRF, payload and rate limits. The Playwright suite covers the
walkthrough, permission denial and recovery from server and network errors, on desktop and
a phone-sized viewport.

CI runs linting, formatting, type checks, all three test suites, dependency audits and a
Docker Compose smoke test.

## Evaluation

`npm run eval` runs the pipeline over five snapshots of the fixture repository and scores
the findings against hand-written labels in `fixtures/expected/`:

| True positives | False positives | False negatives | Precision | Recall |
| --- | --- | --- | --- | --- |
| 56 | 5 | 5 | 91.8% | 91.8% |

All misses and false positives come from the secret heuristic: a password built from string
fragments at runtime (no literal to match) and a deterministic test signing key. These
numbers describe a small synthetic corpus I labelled myself, not accuracy on real code. See
[docs/evaluation.md](docs/evaluation.md).

## Limitations

- TypeScript and JavaScript only. No type checking or taint analysis; `CP-SEC-002` flags
  every `eval` regardless of where its input comes from.
- The GitHub adapter is read-only and is tested against canned API responses; it has not
  been run against private repositories.
- Advisory data depends on OSV and is off by default.
- Writing back to GitHub (comments, statuses) is deliberately not implemented.
- Static analysis is not a security review.

## License

MIT. See [LICENSE](LICENSE).
