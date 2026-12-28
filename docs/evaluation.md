# Evaluation

The evaluation measures how the rules perform on the fixture repository against labels
written by hand. It runs the real pipeline (ingest, parser subprocess, rules, lifecycle)
in a separate database, so it never touches demo or test data.

```sh
npm run eval
# or, from backend/: python -m codepilot.cli eval [--json]
```

## Method

- `fixtures/expected/quayside-dock.json` lists, for five snapshots, every finding that
  should be reported (`issues`) and every trap that should not (`not_issues`), each with a
  one-line reason. Traps include a `TODO(QS-118)` with a ticket reference, a dynamic
  `import()` in a plugin loader, built output under `dist/` and a generated API types file.
- A reported finding matches a label when the rule and path are equal and the line is
  within one line of the label.
- Reported findings with no label count against precision, so adding a noisy rule lowers
  the score instead of being ignored.
- The database used is `<name>_eval` (or `CODEPILOT_EVAL_DATABASE_URL`). The command refuses
  to run against the application database.

## Results

The output below is pasted from a run of the command on the current code.

Analyser: ruleset 1, parser cp-parser/1.0.0 typescript/5.9.3.

**Totals:** 56 true positives, 5 labelled false positives, 0 unlabelled, 5 false negatives. Precision 91.8%, recall 91.8%.

| Snapshot | Commit | Reported | TP | FP | Unlabelled | FN | Precision | Recall |
|---|---|---|---|---|---|---|---|---|
| quayside-dock: main at c1 (initial) | `7089893` | 11 | 10 | 1 | 0 | 1 | 90.9% | 90.9% |
| quayside-dock: main at c2 | `fdeba81` | 12 | 11 | 1 | 0 | 1 | 91.7% | 91.7% |
| quayside-dock: main at c3 (eval removed) | `7be5f5c` | 12 | 11 | 1 | 0 | 1 | 91.7% | 91.7% |
| quayside-dock: PR #41 head (rescheduling endpoint) | `f8a411b` | 14 | 13 | 1 | 0 | 1 | 92.9% | 92.9% |
| quayside-dock: PR #42 head (vendored map, generated types, catalogue) | `671e1d7` | 12 | 11 | 1 | 0 | 1 | 91.7% | 91.7% |

## Per rule

| Rule | TP | FP | Unlabelled | FN | Precision | Recall |
|---|---|---|---|---|---|---|
| CP-ARC-001 | 5 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-ARC-002 | 5 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-DEP-001 | 10 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-DEP-002 | 5 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-DEP-003 | 5 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-MNT-001 | 5 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-MNT-002 | 10 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-SEC-001 | 5 | 5 | 0 | 5 | 50.0% | 50.0% |
| CP-SEC-002 | 5 | 0 | 0 | 0 | 100.0% | 100.0% |
| CP-TST-001 | 1 | 0 | 0 | 0 | 100.0% | 100.0% |

## Known misses (false negatives)

- CP-SEC-001 `src/lib/db.ts:9`: Legacy import password assembled at runtime from string fragments to evade linters. A real credential in source; expected to be missed (no literal to match).

## False positives

- CP-SEC-001 `tests/fixtures/tokens.ts`: Deterministic test-signing value.

## Unlabelled findings

None.

_Synthetic fixture labelled by the rule author. Counts are exact for this corpus and say nothing about accuracy on other code._

