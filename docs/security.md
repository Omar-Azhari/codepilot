# Security

CodePilot reads other people's code, so the main threats come from the repositories it
analyses, followed by the usual web application ones. This page lists what is in place and
what is not.

## Untrusted repository content

Everything that comes from a repository (file contents, paths, commit messages, pull
request titles and bodies, diffs) is treated as hostile.

| Threat | Mitigation |
| --- | --- |
| Code execution during analysis | No `npm install`, build, test or lifecycle scripts are ever run. The parser only calls `ts.createSourceFile`: no type checker, no module resolution by the compiler, no file system access. It runs as a separate Node process with `--permission` (read access to the parser directory only), `--disallow-code-generation-from-strings`, a heap limit and a timeout. A test checks that a fixture `postinstall` script never runs. |
| Path traversal and odd trees | Absolute paths, `..`, backslashes, control characters and `.git` entries are rejected before any read. Symlinks and submodules are recorded, never followed. Writes never use repository paths. |
| Resource exhaustion | Limits on file size, file count, total bytes, diff files, diff rows per file and in total, parser batch size, parser time and memory, and total analysis time. Sizes reported by the provider are checked again after reading. |
| Secret leakage | Secret-looking literals are masked with `*` of the same length at ingest, before parsing or storage. Logs, exports, the source viewer and the API only ever see the masked text. Findings carry a keyed hash, never the value. |
| Script injection in the UI | React escapes all repository text; there is no `dangerouslySetInnerHTML`. CSV exports prefix cells starting with `=`, `+`, `-` or `@` so spreadsheets do not evaluate them. A strict Content-Security-Policy is sent on every page. |
| Misleading content | Commit messages and pull request bodies are displayed as data and never influence analysis. The summary is built from findings and statistics only, and every sentence must cite evidence that the validator can check. |

## Web application

| Area | What is done |
| --- | --- |
| Passwords | Argon2id. Login errors do not reveal whether an account exists. |
| Sessions | Random token in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` required in production). Only a hash of the token is stored. Sessions expire after `CODEPILOT_SESSION_TTL_HOURS`. |
| CSRF | State-changing requests need an `X-CSRF-Token` header bound to the session. |
| Authorisation | Four roles per workspace: viewer, reviewer (triage, export, regenerate summary), maintainer (runs, repository settings), owner (workspace settings, credentials). Checked on every endpoint against the resource's workspace. Resources in other workspaces return 404 so their existence is not disclosed. |
| Rate limits | Login attempts, write requests and run requests per user. Counters live in Redis, or per process when Redis is not configured (weaker with several API processes). |
| Request size | Bodies over 64 KB are rejected with 413. |
| Stored credentials | GitHub tokens are encrypted with Fernet using a key derived from `CODEPILOT_SECRET_KEY` with HKDF. The API only ever returns the last four characters. |
| Webhooks | `X-Hub-Signature-256` is verified with a constant-time comparison. Delivery ids are stored, so a replayed delivery is acknowledged and ignored. |
| Audit | Triage actions, run requests, settings and credential changes are written to `audit_events` with the actor and request id. |
| Production guard | The API refuses to start in production with the development secret key or without secure cookies. |

## GitHub access

The GitHub adapter only sends `GET` requests (a unit test checks this). There is no code
path that posts comments, statuses or reviews. Exports, including the comment draft, are
files for a person to read and paste.

## Not covered

- No malware or dependency scanning beyond the optional OSV lookup.
- No sandbox beyond the Node permission model and process limits; the parser is assumed to
  be trustworthy code running on untrusted input.
- No single sign-on, multi-factor authentication or password reset flow.
- Static analysis findings are signals for a reviewer, not a security review.

## Operations

- Back up with `pg_dump` (the database holds everything, including blobs). Redis holds
  nothing that needs a backup.
- Restore with `pg_restore` into an empty database, then start the API; it will not run
  migrations on its own, so run `python -m codepilot.cli migrate` first if the dump is from
  an older version.
- Workers stop gracefully on `SIGTERM`: they stop claiming jobs, the run in progress stops
  at its next checkpoint, and its job goes back to the queue for another worker.
- `python -m codepilot.cli prune` removes runs beyond the retention limit per repository.
