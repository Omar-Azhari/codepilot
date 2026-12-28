# Architecture

## Processes

| Process | Role |
| --- | --- |
| `web` | Next.js app. The browser only talks to this origin; `/api/*` is proxied to the API, so the session cookie stays first-party and no backend URL or token reaches the client. |
| `api` | FastAPI. Authentication, authorisation, reads, triage writes, exports, run requests. Never analyses code itself. |
| `worker` | Claims jobs from PostgreSQL and runs the analysis pipeline. Starts the parser subprocess. Any number can run side by side. |
| `parser` | Node script started per batch by the worker. Reads JSON on stdin, writes JSON on stdout. |
| PostgreSQL | All state, including the job queue. |
| Redis | Optional. Worker wake-ups (pub/sub) and rate-limit counters. |

## Why PostgreSQL is the queue

A run and its job are created in the same transaction, and a worker claims a job with
`UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1)`. The claim sets a lease
(`locked_until`) that a heartbeat thread extends while the run is in progress. If a worker
dies, the lease expires and another worker picks the job up as a new attempt, up to
`CODEPILOT_JOB_MAX_ATTEMPTS`.

Transient failures (provider unavailable, rate limited) put the job back in the queue with
exponential backoff. Permanent failures (commit not found, analysis timeout) fail the run
with an error code and message that the Runs page shows. Retrying a failed run creates a
new run linked to the old one with `retried_from_id`.

Requests for an analysis that is already queued or running for the same repository, commit
and configuration return the existing run instead of creating a second one.

Redis is never needed for correctness. Without it, workers poll every second and rate
limits are counted per API process.

## Pipeline

`backend/codepilot/analysis/pipeline.py` runs these stages in order. Each stage records its
status, duration and a small JSON detail object, which is what the run page displays.

1. **resolve**: turn the requested ref into an exact commit SHA through the provider.
2. **ingest**: build a snapshot of that commit (see below). Reuses the stored snapshot if the
   commit was ingested before.
3. **diff**: for pull request runs, compute the diff between base and head snapshots.
   Per-file and total row limits apply; files beyond them are marked truncated.
4. **parse**: send TypeScript and JavaScript files to the parser in batches. The parser
   returns imports, exports, dynamic-code calls, function complexity, comments and syntax
   diagnostics with exact line and column positions.
5. **graph**: resolve import specifiers against the snapshot file list (relative paths,
   extension and index probing, NodeNext `.js` to `.ts`, `tsconfig` `paths`). Each edge is
   local, external package, Node builtin or unresolved. Cycles are strongly connected
   components over runtime edges; type-only imports are ignored.
6. **dependencies**: parse `package.json` and `package-lock.json`, compare declared ranges
   with resolved versions, and optionally look up advisories.
7. **rules**: turn the facts above into finding candidates (see [rules.md](rules.md)).
8. **persist**: fingerprint candidates, write occurrences and apply the finding lifecycle.
9. **summarize**: for pull request runs, build the evidence-linked summary.

A run has a wall-clock budget (`CODEPILOT_ANALYSIS_TIMEOUT_SECONDS`) and checks for
cancellation between stages and between parser batches.

## Snapshots

Ingestion walks the provider's tree listing and decides for each entry whether to read it:

- Unsafe paths (absolute, `..`, backslashes, control characters, `.git`) are skipped.
- Symlinks and submodules are recorded but never followed.
- Ignored directories (`node_modules`, `dist`, `build`, `vendor`, `coverage` and similar)
  are skipped by path.
- Files over the size limit, binary files (by extension or NUL bytes), non-UTF-8 files,
  minified files and files marked `@generated` are recorded with a skip reason.
- Total file count and byte limits stop ingestion with the tree marked truncated.

Text that passes is scanned for secrets, masked, then stored as a content-addressed blob
(SHA-256 of the masked text), so identical files across commits are stored once. Snapshot
rows reference blobs, which makes a snapshot cheap and immutable.

## Finding identity

```
fingerprint = sha256(rule_id, path, normalised evidence key, occurrence index)
```

The evidence key depends on the rule: the call expression for dynamic code, the function
name for complexity, the pattern kind, identifier and a keyed hash of the value for secrets, the specifier for unresolved
imports, the sorted module list for cycles (which leaves the path out, because a cycle
belongs to several files). The occurrence index separates identical evidence repeated in
one file, ordered by line.

Line numbers are left out on purpose. Inserting code above a finding moves it but keeps its
identity and triage history. The trade-off is that renaming a file or editing the flagged
expression produces a new identity; the old one is resolved by the next run that
re-analyses the old path.

## Finding lifecycle

Implemented in `backend/codepilot/analysis/lifecycle.py`.

- **New** means first seen anywhere in the repository, not "new compared with the previous
  run".
- Each finding has a **home ref**: the branch where it was first seen, promoted to the
  default branch once a default-branch run sees it. Only runs on the home ref can resolve
  it, so analysing a pull request never resolves findings on `main`.
- A run resolves a missing finding only if its **evidence scope** covered it: the rule was
  enabled and the file was fully re-analysed (indexed, not excluded and, for AST rules,
  parsed without syntax errors) or no longer exists. Otherwise the finding is counted as
  "not re-evaluated" and keeps its status.
- Status changes only apply for the newest analysed commit on a ref. Analysing an older
  commit records occurrences but changes nothing.
- **Triage survives resolution.** A dismissed finding that disappears and comes back is
  dismissed again, with its original reason, instead of reopening.

Every status change, automatic or manual, is stored in `finding_dispositions` with the
actor, reason and run.

## Data model

All timestamps are `timestamptz` in UTC. The schema is managed by Alembic
(`backend/migrations`).

| Area | Tables |
| --- | --- |
| Identity | `users`, `sessions`, `workspaces`, `memberships`, `credentials` |
| Repositories | `repositories`, `commits`, `blobs`, `files`, `pull_requests`, `diff_files` |
| Execution | `analysis_runs`, `run_stages`, `jobs`, `job_attempts` |
| Results | `findings`, `finding_occurrences`, `finding_dispositions`, `module_nodes`, `import_edges`, `dependency_records`, `advisory_snapshots` |
| Summaries | `summaries`, `summary_citations` |
| Operations | `audit_events`, `webhook_deliveries` |

`findings` holds one row per fingerprint and repository with its current status;
`finding_occurrences` holds where it appeared in each run. Access control always goes
through `memberships`: every repository, run, pull request and finding query is scoped to a
workspace the user belongs to, and anything else returns 404.

## API

The OpenAPI document is served at `/api/openapi.json`. Conventions:

- Errors are `{"error": {"code", "message", "details", "request_id"}}`, and every response
  carries an `x-request-id` header that matches the structured logs.
- Lists take `page`, `page_size`, `sort` and filter parameters and return `total`.
- State-changing requests need the `X-CSRF-Token` header returned at sign-in.
- `/healthz` reports the process is up; `/readyz` checks that the database answers and migrations are applied.

## Summaries

The pull request summary is built from measured data only: diff statistics per directory,
files that were not fully rendered, findings on added lines and findings elsewhere. Every
sentence carries citations to evidence items (files or findings). Before a summary is
stored, a validator rejects any paragraph whose citations are unknown or which names a file
or line that its cited evidence does not contain.
