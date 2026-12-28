# Rules

Each rule has an id, a version, a category, a default severity and a basis:

- **Rule**: a deterministic check over parsed source or manifests. Same input, same output.
- **Heuristic**: a signal that needs judgement. Shown with a dashed badge in the UI.

Rule definitions live in `backend/codepilot/analysis/rules.py`. The rationale and
confidence basis shown in the finding inspector come from the same definitions, so this
page and the UI cannot drift apart. Findings in files whose path looks like a test or
fixture have their severity lowered one level where noted.

## CP-SEC-001 Secret-looking literal in source

Heuristic, secret hygiene. High for a known provider format, medium for the entropy check.

Matches either a known credential format (AWS access key id, GitHub tokens, Slack tokens,
Stripe keys, private key blocks, JWTs) or a string literal of 12 to 512 characters with
Shannon entropy of 3.5 bits per character or more, assigned to an identifier whose name
contains a word like `secret`, `token`, `password`, `api_key` or `credential`. Obvious
placeholders (`example`, `changeme`, `${...}`, `xxxx` and similar) are ignored.

The value is masked during ingestion, before parsing or storage. The finding records the
pattern kind, length and entropy, never the value. It cannot tell whether a credential is
live, and it misses secrets assembled at runtime from fragments.

## CP-SEC-002 Dynamic code execution

Rule, code safety, high.

AST match on calls to `eval`, `new Function(...)` or `Function(...)`, and `setTimeout` or
`setInterval` with a string literal as the first argument, including calls through
`window.`, `globalThis.`, `self.` and `global.`. There is no data-flow analysis: every call
is flagged regardless of where its input comes from.

## CP-MNT-001 High cyclomatic complexity

Rule, maintainability, low (medium at twice the threshold).

Complexity is 1 plus the number of `if`, `?:`, `case`, `for`, `for-in`, `for-of`, `while`,
`do-while`, `catch`, `&&`, `||` and `??` (including assignment forms) inside a function,
not counting nested functions. The threshold defaults to 10 and is configurable per
repository.

## CP-MNT-002 TODO without a ticket reference

Rule, maintainability, info.

Comments (from the parser's comment ranges, never string contents) containing `TODO`,
`FIXME`, `HACK` or `XXX` with no ticket key (`ABC-123`), issue number (`#123`) or URL in the
same comment.

## CP-ARC-001 Runtime import cycle

Rule, architecture, low.

A strongly connected component of more than one module, or a module importing itself, over
resolved local import edges. Type-only imports (`import type`, `export type`) are ignored
because they are erased at compile time. The finding is anchored on the first module of the
cycle and its identity does not depend on that path.

## CP-ARC-002 Local import does not resolve

Rule, correctness, medium.

A relative or path-alias import that does not match any file in the snapshot after
extension and index probing, NodeNext `.js` to `.ts` mapping and `tsconfig` `paths`. A
missing generated file or a resolution feature CodePilot does not support can cause a false positive; the reason is shown on the
finding.

## CP-DEP-001 Manifest and lockfile disagree

Rule, dependencies, medium.

The version in `package-lock.json` does not satisfy the range declared in `package.json`
(checked with node-semver), or a declared dependency is missing from the lockfile.

## CP-DEP-002 Unbounded dependency version

Rule, dependencies, low.

The declared specifier is `*`, `x`, empty, or not a valid semver range (for example a
dist-tag such as `latest`).

## CP-DEP-003 Install lifecycle script

Rule, dependencies, info.

`package.json` defines `preinstall`, `install`, `postinstall` or `prepare`. CodePilot never
runs these; the finding is there so reviewers know they exist.

## CP-TST-001 Source changed without test changes

Heuristic, testing, info. Pull request runs only.

The pull request adds at least 10 lines to non-test source files and changes no file whose
path looks like a test (`tests/`, `__tests__/`, `*.test.*`, `*.spec.*`).

## Configuration

Per repository, maintainers can disable rules, exclude paths (glob patterns) and change the
complexity threshold. The configuration is hashed into each run, so a run always records
the exact settings it used, and two runs with different settings are never deduplicated.
