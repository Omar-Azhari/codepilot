"""Findings triage: filterable list, detail with masked snippet and history, dispositions, export."""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.orm import Session as DbSession

from codepilot.analysis.rules import RULES
from codepilot.api import schemas as s
from codepilot.api.deps import Principal, get_db, get_principal, require_finding, require_repo
from codepilot.api.errors import ApiError
from codepilot.models import (
    AnalysisRun,
    Blob,
    Commit,
    Finding,
    FindingDisposition,
    FindingOccurrence,
    SnapshotFile,
    utcnow,
)
from codepilot.services.audit import record_audit

router = APIRouter(tags=["findings"])

SEVERITY_ORDER = case({"high": 0, "medium": 1, "low": 2, "info": 3}, value=Finding.severity, else_=9)
SORTS = {
    "severity": (SEVERITY_ORDER, Finding.path, Finding.start_line),
    "first_seen": (Finding.first_seen_at.desc(), Finding.path),
    "last_seen": (Finding.last_seen_at.desc(), Finding.path),
    "path": (Finding.path, Finding.start_line),
    "rule": (Finding.rule_id, Finding.path, Finding.start_line),
}
UNDO_WINDOW = timedelta(minutes=15)


def _filtered(
    repo_id: uuid.UUID,
    status: list[str] | None,
    severity: list[str] | None,
    category: str | None,
    rule_id: str | None,
    source: str | None,
    ref: str | None,
    q: str | None,
) -> Select:
    stmt = select(Finding).where(Finding.repository_id == repo_id)
    if status:
        stmt = stmt.where(Finding.status.in_(status))
    if severity:
        stmt = stmt.where(Finding.severity.in_(severity))
    if category:
        stmt = stmt.where(Finding.category == category)
    if rule_id:
        stmt = stmt.where(Finding.rule_id == rule_id)
    if source:
        stmt = stmt.where(Finding.source == source)
    if ref:
        stmt = stmt.where(Finding.home_ref == ref)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(
            or_(
                Finding.path.ilike(like, escape="\\"),
                Finding.message.ilike(like, escape="\\"),
                Finding.rule_id.ilike(like, escape="\\"),
            )
        )
    return stmt


Statuses = list[Literal["open", "acknowledged", "dismissed", "resolved"]] | None
Severities = list[Literal["high", "medium", "low", "info"]] | None


@router.get("/repositories/{repo_id}/findings", response_model=s.Page[s.FindingOut])
def list_findings(
    repo_id: uuid.UUID,
    status: Statuses = Query(None),
    severity: Severities = Query(None),
    category: str | None = Query(None, max_length=32),
    rule_id: str | None = Query(None, max_length=32),
    source: Literal["deterministic", "heuristic"] | None = None,
    ref: str | None = Query(None, max_length=200),
    q: str | None = Query(None, max_length=200),
    sort: Literal["severity", "first_seen", "last_seen", "path", "rule"] = "severity",
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(50, ge=1, le=200),
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.Page[s.FindingOut]:
    repo, _ = require_repo(db, principal.user, repo_id)
    stmt = _filtered(repo.id, status, severity, category, rule_id, source, ref, q)  # type: ignore[arg-type]
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(*SORTS[sort], Finding.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return s.Page[s.FindingOut](
        items=[s.FindingOut.model_validate(f) for f in rows], page=page, page_size=page_size, total=total
    )


@router.get("/repositories/{repo_id}/findings/facets")
def finding_facets(
    repo_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> dict:
    repo, _ = require_repo(db, principal.user, repo_id)
    out: dict[str, dict[str, int]] = {}
    for col in ("status", "severity", "category", "rule_id", "source", "home_ref"):
        c = getattr(Finding, col)
        out[col] = {
            k: n
            for k, n in db.execute(
                select(c, func.count()).where(Finding.repository_id == repo.id).group_by(c)
            )
        }
    return out


def _snippet(db: DbSession, f: Finding) -> tuple[list[s.SourceLine], str | None, str | None]:
    row = db.execute(
        select(Blob.content, SnapshotFile.status, SnapshotFile.skip_reason)
        .select_from(SnapshotFile)
        .join(Commit, Commit.id == SnapshotFile.commit_id)
        .outerjoin(Blob, Blob.id == SnapshotFile.blob_id)
        .where(
            Commit.repository_id == f.repository_id,
            Commit.sha == f.last_seen_sha,
            SnapshotFile.path == f.path,
        )
    ).first()
    if row is None:
        return [], None, "The file is not in the stored snapshot."
    content, _, skip = row
    if content is None:
        return [], f.last_seen_sha, f"File content is not stored ({skip})."
    lines = content.splitlines()
    lo = max(1, f.start_line - 4)
    hi = min(len(lines), f.end_line + 4, lo + 80)
    note = "Secret-looking values are masked with * at ingest." if f.rule_id == "CP-SEC-001" else None
    return (
        [
            s.SourceLine(n=i, s=lines[i - 1][:400], in_evidence=f.start_line <= i <= f.end_line)
            for i in range(lo, hi + 1)
        ],
        f.last_seen_sha,
        note,
    )


def finding_detail(db: DbSession, f: Finding) -> s.FindingDetail:
    snippet, snippet_sha, note = _snippet(db, f)
    history = db.execute(
        select(FindingOccurrence, AnalysisRun)
        .join(AnalysisRun, AnalysisRun.id == FindingOccurrence.run_id)
        .where(FindingOccurrence.finding_id == f.id)
        .order_by(AnalysisRun.created_at.desc())
        .limit(50)
    ).all()
    disps = db.execute(
        select(FindingDisposition, AnalysisRun.number)
        .outerjoin(AnalysisRun, AnalysisRun.id == FindingDisposition.run_id)
        .where(FindingDisposition.finding_id == f.id)
        .order_by(FindingDisposition.created_at.desc())
    ).all()
    rule = RULES.get(f.rule_id)
    return s.FindingDetail(
        **s.FindingOut.model_validate(f).model_dump(),
        evidence=f.evidence or {},
        rationale=rule.rationale if rule else "",
        snippet=snippet,
        snippet_sha=snippet_sha,
        snippet_note=note,
        history=[
            s.FindingOccurrenceHistory(
                run_id=r.id,
                run_number=r.number,
                ref=r.ref,
                sha=o.sha,
                path=o.path,
                start_line=o.start_line,
                is_new=o.is_new,
                created_at=r.created_at,
            )
            for o, r in history
        ],
        dispositions=[
            s.DispositionOut(
                action=d.action,
                from_status=d.from_status,
                to_status=d.to_status,
                reason_code=d.reason_code,
                reason=d.reason,
                actor_label=d.actor_label,
                created_at=d.created_at,
                run_number=n,
            )
            for d, n in disps
        ],
    )


@router.get("/findings/{finding_id}", response_model=s.FindingDetail)
def get_finding(
    finding_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.FindingDetail:
    f, _, _ = require_finding(db, principal.user, finding_id)
    return finding_detail(db, f)


TRANSITIONS: dict[str, tuple[set[str], str]] = {
    "acknowledge": ({"open"}, "acknowledged"),
    "dismiss": ({"open", "acknowledged"}, "dismissed"),
    "reopen": ({"acknowledged", "dismissed", "resolved"}, "open"),
    "resolve": ({"open", "acknowledged"}, "resolved"),
}


@router.post("/findings/{finding_id}/dispositions", response_model=s.FindingDetail)
def add_disposition(
    finding_id: uuid.UUID,
    body: s.DispositionCreate,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.FindingDetail:
    f, repo, _ = require_finding(db, principal.user, finding_id, "reviewer")
    db.refresh(f, with_for_update=True)  # serialise concurrent triage of one finding
    user = principal.user
    if body.action == "undo":
        last = db.scalars(
            select(FindingDisposition)
            .where(FindingDisposition.finding_id == f.id)
            .order_by(FindingDisposition.created_at.desc())
        ).first()
        if (
            last is None
            or last.actor_id != user.id
            or last.action not in TRANSITIONS
            or last.to_status != f.status
        ):
            raise ApiError(
                409, "nothing_to_undo", "Only your own most recent change to this finding can be undone."
            )
        if utcnow() - last.created_at > UNDO_WINDOW:
            raise ApiError(
                409, "undo_expired", "Undo is available for 15 minutes; reopen the finding instead."
            )
        reason: str | None
        from_status, to_status, reason_code, reason = (
            f.status,
            last.from_status,
            None,
            f"Undid {last.action}.",
        )
    else:
        allowed_from, to_status = TRANSITIONS[body.action]
        if f.status not in allowed_from:
            raise ApiError(409, "invalid_transition", f"Cannot {body.action} a finding that is {f.status}.")
        reason_code, reason = body.reason_code, body.reason
        if body.action == "dismiss":
            if not reason_code or not reason or len(reason) < 3:
                raise ApiError(
                    422,
                    "reason_required",
                    "Dismissing needs a reason category and a short explanation.",
                    [{"field": "reason", "message": "required, at least 3 characters"}],
                )
        elif reason_code:
            raise ApiError(422, "validation_error", "reason_code applies only to dismissals.")
        if body.action == "resolve":
            latest = db.scalars(
                select(AnalysisRun)
                .where(
                    AnalysisRun.repository_id == repo.id,
                    AnalysisRun.ref == f.home_ref,
                    AnalysisRun.status == "completed",
                )
                .order_by(AnalysisRun.finished_at.desc())
            ).first()
            still_there = (
                latest is not None
                and (
                    db.scalar(
                        select(func.count(FindingOccurrence.id)).where(
                            FindingOccurrence.finding_id == f.id, FindingOccurrence.run_id == latest.id
                        )
                    )
                    or 0
                )
                > 0
            )
            if latest is None or still_there:
                raise ApiError(
                    409,
                    "evidence_present",
                    "The latest analysis of this branch still contains this finding. Fix the code and re-run; "
                    "CodePilot resolves findings when the evidence is gone.",
                )
        from_status = f.status
    f.status = to_status
    if to_status != "resolved":
        f.status_before_resolution = None
        f.resolved_at = f.resolved_sha = f.resolved_run_id = None
    else:
        f.resolved_at = utcnow()
    db.add(
        FindingDisposition(
            finding_id=f.id,
            actor_id=user.id,
            actor_label=user.display_name,
            action=body.action,
            from_status=from_status,
            to_status=to_status,
            reason_code=reason_code,
            reason=reason,
        )
    )
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=user,
        action=f"finding.{body.action}",
        target_type="finding",
        target_id=str(f.id),
        detail={"rule_id": f.rule_id, "from": from_status, "to": to_status, "reason_code": reason_code},
        request_id=getattr(request.state, "request_id", None),
    )
    db.flush()
    return finding_detail(db, f)


def _csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    return (
        "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
    )  # spreadsheet formula injection


@router.get("/repositories/{repo_id}/findings/export")
def export_findings(
    repo_id: uuid.UUID,
    request: Request,
    format: Literal["csv", "json"] = "csv",
    status: Statuses = Query(None),
    severity: Severities = Query(None),
    category: str | None = Query(None, max_length=32),
    rule_id: str | None = Query(None, max_length=32),
    source: Literal["deterministic", "heuristic"] | None = None,
    ref: str | None = Query(None, max_length=200),
    q: str | None = Query(None, max_length=200),
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> Response:
    repo, _ = require_repo(db, principal.user, repo_id, "reviewer")
    stmt = _filtered(repo.id, status, severity, category, rule_id, source, ref, q)  # type: ignore[arg-type]
    rows = db.scalars(stmt.order_by(*SORTS["severity"]).limit(10_000)).all()
    fields = [
        "rule_id",
        "severity",
        "source",
        "status",
        "path",
        "start_line",
        "end_line",
        "message",
        "home_ref",
        "first_seen_sha",
        "first_seen_at",
        "last_seen_sha",
        "fingerprint",
    ]
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=principal.user,
        action="findings.exported",
        target_type="repository",
        target_id=str(repo.id),
        detail={"format": format, "count": len(rows)},
        request_id=getattr(request.state, "request_id", None),
    )
    if format == "json":
        data = [
            {k: (getattr(f, k).isoformat() if k.endswith("_at") else getattr(f, k)) for k in fields}
            for f in rows
        ]
        return Response(
            json.dumps({"repository": repo.provider_ref, "findings": data}, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="codepilot-{repo.name}-findings.json"'},
        )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(fields)
    for f in rows:
        w.writerow(
            [_csv_cell(getattr(f, k).isoformat() if k.endswith("_at") else getattr(f, k)) for k in fields]
        )
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="codepilot-{repo.name}-findings.csv"'},
    )
