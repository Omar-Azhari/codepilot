"""Stable finding identity.

fingerprint = sha256(rule_id, path, normalised evidence key, occurrence index)

Line numbers are deliberately excluded, so inserting code above a finding does not create
a "new" finding and does not lose its triage history. The occurrence index distinguishes
identical evidence repeated in one file (two identical `eval(x)` calls), ordered by line.
Consequences (see docs/architecture.md): renaming a file or editing the flagged expression
itself produces a new identity; the old one is resolved by the next run that re-analyses
the old path.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict

from codepilot.analysis.rules import Candidate


def normalise(evidence_key: str) -> str:
    return re.sub(r"\s+", " ", evidence_key).strip()


def fingerprint(rule_id: str, path: str, evidence_key: str, occurrence: int) -> str:
    raw = "\x1f".join([rule_id, path, normalise(evidence_key), str(occurrence)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def assign_fingerprints(candidates: list[Candidate]) -> list[tuple[str, Candidate]]:
    groups: dict[tuple[str, str, str], list[Candidate]] = defaultdict(list)
    for c in candidates:
        path = "" if c.path_independent else c.path
        groups[(c.rule_id, path, normalise(c.evidence_key))].append(c)
    out: list[tuple[str, Candidate]] = []
    for (rule_id, path, key), items in groups.items():
        for i, c in enumerate(sorted(items, key=lambda x: (x.start_line, x.end_line))):
            out.append((fingerprint(rule_id, path, key, i), c))
    return sorted(out, key=lambda x: (x[1].path, x[1].start_line, x[1].rule_id))
