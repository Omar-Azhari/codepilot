"""Pull request summaries built from measured data, with validated citations.

Every sentence is derived from diff statistics and findings. Before a summary is stored it
goes through a validator that rejects any paragraph whose citations are unknown or which
names a file or line that its cited evidence does not contain, so a template bug cannot
produce an unsupported claim.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from codepilot.models import (
    AnalysisRun,
    DiffFile,
    Finding,
    FindingOccurrence,
    PullRequest,
    Summary,
    SummaryCitation,
)

PATH_TOKEN = re.compile(r"\b[\w@.-]+(?:/[\w@.-]+)*\.(?:tsx?|jsx?|mjs|cjs|json|md|png|css|ya?ml)\b")
LINE_TOKEN = re.compile(r"\b(?:line|L)\s?(\d{1,6})\b", re.IGNORECASE)


@dataclass
class EvidenceItem:
    id: str
    type: str  # finding | file | stat
    path: str | None
    line: int | None
    label: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Paragraph:
    text: str
    citations: list[str]


def build_evidence(db: Session, pr: PullRequest, run: AnalysisRun) -> list[EvidenceItem]:
    items: list[EvidenceItem] = []
    files = db.scalars(
        select(DiffFile)
        .where(DiffFile.pull_request_id == pr.id, DiffFile.head_sha == run.commit_sha)
        .order_by(DiffFile.path)
    ).all()
    for i, f in enumerate(files, start=1):
        items.append(
            EvidenceItem(
                f"F{i}",
                "file",
                f.path,
                None,
                f"{f.path} ({f.change_type}, +{f.additions}/-{f.deletions}, {f.status})",
                {
                    "diff_file_id": str(f.id),
                    "status": f.status,
                    "additions": f.additions,
                    "deletions": f.deletions,
                    "change_type": f.change_type,
                    "skip_reason": f.skip_reason,
                },
            )
        )
    rows = db.execute(
        select(Finding, FindingOccurrence)
        .join(FindingOccurrence, FindingOccurrence.finding_id == Finding.id)
        .where(FindingOccurrence.run_id == run.id)
        .order_by(Finding.severity.desc(), FindingOccurrence.path, FindingOccurrence.start_line)
    ).all()
    for i, (fnd, occ) in enumerate(rows, start=1):
        items.append(
            EvidenceItem(
                f"R{i}",
                "finding",
                occ.path,
                occ.start_line,
                f"{fnd.rule_id} {fnd.title} at {occ.path}:{occ.start_line}",
                {
                    "finding_id": str(fnd.id),
                    "rule_id": fnd.rule_id,
                    "severity": fnd.severity,
                    "status": fnd.status,
                    "in_changed_lines": bool(occ.in_changed_lines),
                    "message": occ.message,
                    "source": fnd.source,
                },
            )
        )
    return items


def evidence_digest(items: list[EvidenceItem]) -> str:
    payload = json.dumps([(i.id, i.type, i.path, i.line, i.label) for i in items], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def validate(
    paragraphs: list[Paragraph], items: list[EvidenceItem]
) -> tuple[list[Paragraph], list[dict[str, Any]]]:
    """Keep paragraphs whose every reference is backed by cited evidence."""
    by_id = {i.id: i for i in items}
    accepted: list[Paragraph] = []
    rejected: list[dict[str, Any]] = []
    for p in paragraphs:
        text = (p.text or "").strip()
        if not text:
            continue
        if not p.citations:
            rejected.append({"text": text[:500], "reason": "no citations"})
            continue
        unknown = [c for c in p.citations if c not in by_id]
        if unknown:
            rejected.append({"text": text[:500], "reason": f"unknown evidence ids: {', '.join(unknown[:5])}"})
            continue
        cited = [by_id[c] for c in p.citations]
        cited_paths = {i.path for i in cited if i.path}
        cited_lines = {i.line for i in cited if i.line}
        bad_paths = [m for m in PATH_TOKEN.findall(text) if not any(cp.endswith(m) for cp in cited_paths)]
        if bad_paths:
            rejected.append(
                {
                    "text": text[:500],
                    "reason": f"names files not in its citations: {', '.join(bad_paths[:3])}",
                }
            )
            continue
        bad_lines = [int(n) for n in LINE_TOKEN.findall(text) if int(n) not in cited_lines]
        if bad_lines:
            rejected.append(
                {"text": text[:500], "reason": f"names lines not in its citations: {bad_lines[:3]}"}
            )
            continue
        accepted.append(Paragraph(text, list(dict.fromkeys(p.citations))))
    return accepted, rejected


def build_summary(items: list[EvidenceItem]) -> list[Paragraph]:
    files = [i for i in items if i.type == "file"]
    findings = [i for i in items if i.type == "finding"]
    paragraphs: list[Paragraph] = []
    if files:
        adds = sum(int(i.data["additions"]) for i in files)
        dels = sum(int(i.data["deletions"]) for i in files)
        # Weight directories by changed lines, not file count, so a binary asset does not
        # outrank a 1,600-line source change.
        weight: Counter[str] = Counter()
        count: Counter[str] = Counter()
        for i in files:
            d = (i.path or "").rsplit("/", 1)[0] if "/" in (i.path or "") else ""
            weight[d] += int(i.data["additions"]) + int(i.data["deletions"])
            count[d] += 1
        top_dir = sorted(weight, key=lambda k: (-weight[k], -count[k], k))[0]
        where = f"under {top_dir}/" if top_dir else "at the repository root"
        paragraphs.append(
            Paragraph(
                f"Changes {_n(len(files), 'file')}, +{adds}/-{dels} lines in rendered diffs; "
                f"the most changed lines are {where} ({_n(weight[top_dir], 'line')} in {_n(count[top_dir], 'file')}).",
                [i.id for i in files],
            )
        )
        unrendered = [i for i in files if i.data["status"] != "ok"]
        if unrendered:
            reasons = Counter(str(i.data["status"]) for i in unrendered)
            desc = ", ".join(f"{n} {s}" for s, n in sorted(reasons.items()))
            paragraphs.append(
                Paragraph(
                    f"{_n(len(unrendered), 'file is', 'files are')} not fully rendered ({desc}); "
                    f"{'its' if len(unrendered) == 1 else 'their'} line counts may be incomplete.",
                    [i.id for i in unrendered],
                )
            )
    introduced = [i for i in findings if i.data["in_changed_lines"] and i.data["source"] == "deterministic"]
    heuristics = [i for i in findings if i.data["source"] == "heuristic" and i.data["in_changed_lines"]]
    pre_existing = [i for i in findings if not i.data["in_changed_lines"]]
    if introduced:
        parts = [f"{i.data['rule_id']} at {i.path} line {i.line}" for i in introduced[:4]]
        more = f" and {len(introduced) - 4} more" if len(introduced) > 4 else ""
        paragraphs.append(
            Paragraph(
                f"{_n(len(introduced), 'deterministic finding sits', 'deterministic findings sit')} on lines this pull request "
                f"adds: {'; '.join(parts)}{more}.",
                [i.id for i in introduced],
            )
        )
    else:
        paragraphs.append(
            Paragraph(
                "No deterministic rule fired on lines this pull request adds.",
                [i.id for i in files] or ["S0"],
            )
        )
    if heuristics:
        paragraphs.append(
            Paragraph(
                f"{_n(len(heuristics), 'heuristic finding')} on changed lines "
                f"{'needs' if len(heuristics) == 1 else 'need'} a reviewer's judgement: "
                + "; ".join(f"{i.data['rule_id']} at {i.path} line {i.line}" for i in heuristics[:3])
                + ".",
                [i.id for i in heuristics],
            )
        )
    if pre_existing:
        paths = sorted({i.path for i in pre_existing if i.path})
        paragraphs.append(
            Paragraph(
                f"{_n(len(pre_existing), 'pre-existing finding is', 'pre-existing findings are')} in this snapshot outside "
                f"the changed lines, across {_n(len(paths), 'file')}; context, not introduced here.",
                [i.id for i in pre_existing],
            )
        )
    return paragraphs


def _n(n: int, one: str, many: str | None = None) -> str:
    """'1 file', '3 files'; `many` overrides the plural form for phrases."""
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def stat_item() -> EvidenceItem:
    return EvidenceItem("S0", "stat", None, None, "empty pull request", {})


def persist_summary(
    db: Session,
    *,
    pr: PullRequest,
    run: AnalysisRun,
    items: list[EvidenceItem],
    accepted: list[Paragraph],
    rejected: list[dict[str, Any]],
    created_by: Any = None,
) -> Summary:
    """Store a validated summary and one citation row per (paragraph, evidence id)."""
    summary = Summary(
        pull_request_id=pr.id,
        run_id=run.id,
        paragraphs=[{"text": p.text, "citations": p.citations} for p in accepted],
        rejected_claims=rejected,
        evidence_digest=evidence_digest(items),
        created_by=created_by,
    )
    db.add(summary)
    db.flush()
    by_id = {i.id: i for i in items}
    for idx, p in enumerate(accepted):
        for cid in p.citations:
            item = by_id[cid]
            db.add(
                SummaryCitation(
                    summary_id=summary.id,
                    paragraph_index=idx,
                    evidence_id=cid,
                    evidence_type=item.type,
                    path=item.path,
                    line=item.line,
                )
            )
    return summary


def evidence_for(db: Session, pr: PullRequest, run: AnalysisRun) -> list[EvidenceItem]:
    items = build_evidence(db, pr, run)
    items.append(stat_item())
    return items
