"""Finding lifecycle: create / update / resolve / reappear, with evidence-scope checks.

Rules of the lifecycle (also described in docs/architecture.md):

1. Identity is the fingerprint, unique per repository.
2. A finding has a *home ref*: the ref it was first seen on, promoted to the default
   branch once a default-branch run sees it. Only runs on the home ref can resolve it.
3. A run resolves an absent finding only if the run's evidence scope covers it: the rule
   was enabled, and the file was fully re-analysed (indexed, not excluded and, for AST
   rules, parsed without syntax errors) or no longer exists. Otherwise the finding is
   counted as "not re-evaluated" and keeps its status.
4. Lifecycle transitions apply only for the newest analysed commit on a ref. Analysing an
   older commit records occurrences but changes no statuses.
5. Triage survives resolution: a dismissed finding that disappears and comes back is
   dismissed again, not silently reopened.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from codepilot.analysis.rules import RULES, Candidate
from codepilot.models import AnalysisRun, Commit, Finding, FindingDisposition, FindingOccurrence, utcnow

AST_RULES = {"CP-SEC-002", "CP-MNT-001", "CP-MNT-002", "CP-ARC-002"}
SYSTEM_ACTOR = "CodePilot (automatic)"


@dataclass
class EvidenceScope:
    tree_paths: set[str]
    text_complete: set[str]
    ast_complete: set[str]
    manifest_complete: set[str]
    enabled_rules: set[str]
    is_pr_run: bool


@dataclass
class LifecycleStats:
    new: int = 0
    unchanged: int = 0
    resolved: int = 0
    reappeared: int = 0
    not_reevaluated: int = 0
    not_reevaluated_reasons: list[dict[str, str]] = field(default_factory=list)
    lifecycle_applied: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "new": self.new,
            "unchanged": self.unchanged,
            "resolved": self.resolved,
            "reappeared": self.reappeared,
            "not_reevaluated": self.not_reevaluated,
            "not_reevaluated_reasons": self.not_reevaluated_reasons[:25],
            "lifecycle_applied": self.lifecycle_applied,
        }


def can_resolve(f: Finding, scope: EvidenceScope) -> tuple[bool, str]:
    if f.rule_id not in scope.enabled_rules:
        return False, "rule disabled for this run"
    if f.rule_id == "CP-TST-001":
        return (
            scope.is_pr_run,
            "heuristic re-evaluated on the pull request head"
            if scope.is_pr_run
            else "pull-request heuristic",
        )
    if f.rule_id == "CP-ARC-001":
        members = list((f.evidence or {}).get("members", []))
        missing = [m for m in members if m in scope.tree_paths and m not in scope.ast_complete]
        if missing:
            return False, f"{missing[0]} was not fully parsed"
        return True, "all cycle members re-analysed"
    if f.path not in scope.tree_paths:
        return True, "file no longer exists in the snapshot"
    if f.rule_id.startswith("CP-DEP"):
        return (
            f.path in scope.manifest_complete,
            "manifest re-parsed" if f.path in scope.manifest_complete else "manifest not parsed",
        )
    if f.rule_id == "CP-SEC-001":
        return (
            f.path in scope.text_complete,
            "file re-scanned" if f.path in scope.text_complete else "file not indexed or excluded",
        )
    if f.path in scope.ast_complete:
        return True, "file re-parsed without syntax errors"
    return False, "file skipped, excluded or parsed with errors"


def is_latest_on_ref(db: Session, run: AnalysisRun) -> bool:
    """True unless a completed run on the same ref analysed a strictly newer commit."""
    this = db.scalar(
        select(Commit.committed_at).where(
            Commit.repository_id == run.repository_id, Commit.sha == run.commit_sha
        )
    )
    if this is None:
        return True
    newer = db.scalar(
        select(AnalysisRun.id)
        .join(
            Commit,
            (Commit.repository_id == AnalysisRun.repository_id) & (Commit.sha == AnalysisRun.commit_sha),
        )
        .where(
            AnalysisRun.repository_id == run.repository_id,
            AnalysisRun.ref == run.ref,
            AnalysisRun.status == "completed",
            AnalysisRun.id != run.id,
            Commit.committed_at > this,
        )
        .limit(1)
    )
    return newer is None


def apply_findings(
    db: Session,
    run: AnalysisRun,
    default_branch: str,
    fingerprinted: list[tuple[str, Candidate]],
    scope: EvidenceScope,
    changed_lines: dict[str, set[int]] | None,
) -> LifecycleStats:
    stats = LifecycleStats(lifecycle_applied=is_latest_on_ref(db, run))
    now = utcnow()
    existing = {
        f.fingerprint: f
        for f in db.scalars(
            select(Finding).where(Finding.repository_id == run.repository_id).with_for_update()
        )
    }
    seen: set[str] = set()
    for fp, c in fingerprinted:
        rule = RULES[c.rule_id]
        in_changed = None
        if changed_lines is not None:
            lines = changed_lines.get(c.path, set())
            in_changed = bool(lines.intersection(range(c.start_line, c.end_line + 1)))
        f = existing.get(fp)
        is_new = f is None
        if f is None:
            f = Finding(
                repository_id=run.repository_id,
                fingerprint=fp,
                rule_id=c.rule_id,
                rule_version=rule.version,
                category=rule.category,
                severity=c.severity,
                source=rule.source,
                confidence_basis=rule.confidence_basis,
                title=rule.title,
                message=c.message,
                path=c.path,
                start_line=c.start_line,
                end_line=c.end_line,
                evidence=c.evidence,
                status="open",
                first_seen_run_id=run.id,
                first_seen_sha=run.commit_sha,
                first_seen_ref=run.ref,
                home_ref=run.ref,
                first_seen_at=now,
                last_seen_run_id=run.id,
                last_seen_sha=run.commit_sha,
                last_seen_ref=run.ref,
                last_seen_at=now,
            )
            db.add(f)
            db.flush()
            existing[fp] = f
            stats.new += 1
        else:
            if stats.lifecycle_applied:
                f.path, f.start_line, f.end_line = c.path, c.start_line, c.end_line
                f.message, f.severity, f.evidence = c.message, c.severity, c.evidence
                f.rule_version, f.title, f.confidence_basis = rule.version, rule.title, rule.confidence_basis
                f.last_seen_run_id, f.last_seen_sha, f.last_seen_ref, f.last_seen_at = (
                    run.id,
                    run.commit_sha,
                    run.ref,
                    now,
                )
            if run.ref == default_branch and f.home_ref != default_branch:
                f.home_ref = default_branch
            if f.status == "resolved" and stats.lifecycle_applied and f.home_ref == run.ref:
                restore = (
                    f.status_before_resolution
                    if f.status_before_resolution in ("acknowledged", "dismissed")
                    else "open"
                )
                db.add(
                    FindingDisposition(
                        finding_id=f.id,
                        actor_id=None,
                        actor_label=SYSTEM_ACTOR,
                        action="reappeared",
                        from_status="resolved",
                        to_status=restore,
                        run_id=run.id,
                        reason=f"Seen again at {run.commit_sha[:10]} on {run.ref}.",
                    )
                )
                f.status = restore
                f.resolved_run_id = f.resolved_sha = f.resolved_at = None
                f.status_before_resolution = None
                stats.reappeared += 1
            else:
                stats.unchanged += 1
        seen.add(fp)
        db.add(
            FindingOccurrence(
                finding_id=f.id,
                run_id=run.id,
                sha=run.commit_sha,
                path=c.path,
                start_line=c.start_line,
                end_line=c.end_line,
                message=c.message,
                is_new=is_new,
                in_changed_lines=in_changed,
            )
        )

    if stats.lifecycle_applied:
        for fp, f in existing.items():
            if fp in seen or f.status == "resolved" or f.home_ref != run.ref:
                continue
            ok, reason = can_resolve(f, scope)
            if ok:
                db.add(
                    FindingDisposition(
                        finding_id=f.id,
                        actor_id=None,
                        actor_label=SYSTEM_ACTOR,
                        action="auto_resolved",
                        from_status=f.status,
                        to_status="resolved",
                        run_id=run.id,
                        reason=f"Not present at {run.commit_sha[:10]} on {run.ref}: {reason}.",
                    )
                )
                f.status_before_resolution = f.status
                f.status = "resolved"
                f.resolved_run_id, f.resolved_sha, f.resolved_at = run.id, run.commit_sha, now
                stats.resolved += 1
            else:
                stats.not_reevaluated += 1
                stats.not_reevaluated_reasons.append(
                    {"finding_id": str(f.id), "path": f.path, "reason": reason}
                )
    db.flush()
    return stats
