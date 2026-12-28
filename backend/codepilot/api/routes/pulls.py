"""Pull request review endpoints: diff files, per-line findings, summaries and exports.

Nothing here writes to GitHub. The comment draft is returned as text for a person to copy.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from codepilot.analysis.summary import build_summary, evidence_for, persist_summary, validate
from codepilot.api import schemas as s
from codepilot.api.deps import Principal, get_db, get_principal, require_pull, require_repo
from codepilot.api.errors import ApiError, not_found
from codepilot.api.serialize import run_out
from codepilot.models import (
    AnalysisRun,
    DiffFile,
    Finding,
    FindingOccurrence,
    PullRequest,
    Repository,
    Summary,
    SummaryCitation,
)
from codepilot.services.audit import record_audit

router = APIRouter(tags=["pull requests"])
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}


def latest_run(db: DbSession, pr: PullRequest, completed: bool = False) -> AnalysisRun | None:
    q = select(AnalysisRun).where(AnalysisRun.pull_request_id == pr.id)
    if completed:
        q = q.where(AnalysisRun.status == "completed", AnalysisRun.commit_sha == pr.head_sha)
    return db.scalars(q.order_by(AnalysisRun.created_at.desc())).first()


def pull_out(db: DbSession, pr: PullRequest) -> s.PullOut:
    last = latest_run(db, pr)
    done = latest_run(db, pr, completed=True)
    if last is None:
        status = "not_analysed"
    elif last.status in ("queued", "running", "failed", "cancelled"):
        status = last.status
    elif last.commit_sha != pr.head_sha:
        status = "outdated"
    else:
        status = "completed"
    in_changes = total = None
    if done is not None:
        total = (
            db.scalar(select(func.count(FindingOccurrence.id)).where(FindingOccurrence.run_id == done.id))
            or 0
        )
        in_changes = (
            db.scalar(
                select(func.count(FindingOccurrence.id)).where(
                    FindingOccurrence.run_id == done.id, FindingOccurrence.in_changed_lines.is_(True)
                )
            )
            or 0
        )
    return s.PullOut(
        id=pr.id,
        number=pr.number,
        title=pr.title,
        author=pr.author,
        state=pr.state,
        base_branch=pr.base_branch,
        head_branch=pr.head_branch,
        base_sha=pr.base_sha,
        head_sha=pr.head_sha,
        additions=pr.additions,
        deletions=pr.deletions,
        changed_files=pr.changed_files,
        created_at=pr.created_at,
        analysis_status=status,  # type: ignore[arg-type]
        latest_run_id=done.id if done else None,
        findings_in_changes=in_changes,
        findings_total=total,
    )


def summary_out(db: DbSession, summary: Summary, pr: PullRequest, run: AnalysisRun) -> s.SummaryOut:
    items = {i.id: i for i in evidence_for(db, pr, run)}
    cited = list(dict.fromkeys(c for p in summary.paragraphs for c in p.get("citations", [])))
    evidence = []
    for cid in cited:
        item = items.get(cid)
        if item is None:  # evidence ids are stable per run; tolerate a stale summary rather than fail
            row = db.scalar(
                select(SummaryCitation).where(
                    SummaryCitation.summary_id == summary.id, SummaryCitation.evidence_id == cid
                )
            )
            if row:
                evidence.append(
                    s.EvidenceRef(id=cid, type=row.evidence_type, path=row.path, line=row.line, label=cid)
                )
            continue
        evidence.append(
            s.EvidenceRef(
                id=cid,
                type=item.type,
                path=item.path,
                line=item.line,
                label=item.label,
                finding_id=item.data.get("finding_id"),
                diff_file_id=item.data.get("diff_file_id"),
            )
        )
    return s.SummaryOut(
        id=summary.id,
        created_at=summary.created_at,
        paragraphs=[s.SummaryParagraph(**p) for p in summary.paragraphs],
        rejected_claims=summary.rejected_claims or [],
        evidence=evidence,
    )


def _occurrences(db: DbSession, run: AnalysisRun, path: str | None = None) -> list[s.OccurrenceOut]:
    q = (
        select(FindingOccurrence, Finding)
        .join(Finding, Finding.id == FindingOccurrence.finding_id)
        .where(FindingOccurrence.run_id == run.id)
    )
    if path is not None:
        q = q.where(FindingOccurrence.path == path)
    rows = db.execute(q).all()
    out = [
        s.OccurrenceOut(
            finding_id=f.id,
            rule_id=f.rule_id,
            title=f.title,
            severity=f.severity,  # type: ignore[arg-type]  # validated by pydantic
            category=f.category,
            source=f.source,
            status=f.status,  # type: ignore[arg-type]  # validated by pydantic
            path=o.path,
            start_line=o.start_line,
            end_line=o.end_line,
            message=o.message,
            is_new=o.is_new,
            in_changed_lines=o.in_changed_lines,
        )
        for o, f in rows
    ]
    out.sort(
        key=lambda x: (not bool(x.in_changed_lines), SEVERITY_RANK.get(x.severity, 9), x.path, x.start_line)
    )
    return out


def _require_completed(db: DbSession, pr: PullRequest) -> AnalysisRun:
    run = latest_run(db, pr, completed=True)
    if run is None:
        raise ApiError(
            409,
            "not_analysed",
            f"Pull request #{pr.number} has no completed analysis for its head commit yet.",
        )
    return run


@router.get("/repositories/{repo_id}/pulls", response_model=s.Page[s.PullOut])
def list_pulls(
    repo_id: uuid.UUID,
    state: Literal["open", "closed", "merged", "all"] = "open",
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(50, ge=1, le=100),
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.Page[s.PullOut]:
    repo, _ = require_repo(db, principal.user, repo_id)
    q = select(PullRequest).where(PullRequest.repository_id == repo.id)
    if state != "all":
        q = q.where(PullRequest.state == state)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    prs = db.scalars(
        q.order_by(PullRequest.number.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return s.Page[s.PullOut](
        items=[pull_out(db, p) for p in prs], page=page, page_size=page_size, total=total
    )


@router.get("/repositories/{repo_id}/pulls/{number}", response_model=s.PullDetail)
def get_pull_by_number(
    repo_id: uuid.UUID,
    number: int,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.PullDetail:
    repo, _ = require_repo(db, principal.user, repo_id)
    pr = db.scalar(
        select(PullRequest).where(PullRequest.repository_id == repo.id, PullRequest.number == number)
    )
    if pr is None:
        raise not_found("Pull request")
    return _pull_detail(db, pr)


def _pull_detail(db: DbSession, pr: PullRequest) -> s.PullDetail:
    base = pull_out(db, pr)
    run = latest_run(db, pr, completed=True)
    summary = None
    if run is not None:
        row = db.scalars(
            select(Summary)
            .where(Summary.pull_request_id == pr.id, Summary.run_id == run.id)
            .order_by(Summary.created_at.desc())
        ).first()
        if row is not None:
            summary = summary_out(db, row, pr, run)
    return s.PullDetail(
        **base.model_dump(), body=pr.body or "", summary=summary, run=run_out(db, run) if run else None
    )


@router.get("/pulls/{pr_id}", response_model=s.PullDetail)
def get_pull(
    pr_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.PullDetail:
    pr, _, _ = require_pull(db, principal.user, pr_id)
    return _pull_detail(db, pr)


@router.get("/pulls/{pr_id}/files", response_model=list[s.DiffFileOut])
def list_files(
    pr_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> list[s.DiffFileOut]:
    pr, _, _ = require_pull(db, principal.user, pr_id)
    run = latest_run(db, pr, completed=True)
    counts: dict[str, int] = {}
    if run is not None:
        for path, n in db.execute(
            select(FindingOccurrence.path, func.count())
            .where(FindingOccurrence.run_id == run.id)
            .group_by(FindingOccurrence.path)
        ):
            counts[path] = n
    files = db.scalars(
        select(DiffFile)
        .where(DiffFile.pull_request_id == pr.id, DiffFile.head_sha == pr.head_sha)
        .order_by(DiffFile.path)
    ).all()
    return [
        s.DiffFileOut(
            id=f.id,
            path=f.path,
            old_path=f.old_path,
            change_type=f.change_type,
            status=f.status,  # type: ignore[arg-type]
            skip_reason=f.skip_reason,
            language=f.language,
            additions=f.additions,
            deletions=f.deletions,
            total_rows=f.total_rows,
            analysed=f.language is not None and f.status in ("ok", "truncated"),
            finding_count=counts.get(f.path, 0),
        )
        for f in files
    ]


@router.get("/pulls/{pr_id}/files/{file_id}", response_model=s.DiffFileDetail)
def get_file(
    pr_id: uuid.UUID,
    file_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.DiffFileDetail:
    pr, _, _ = require_pull(db, principal.user, pr_id)
    f = db.get(DiffFile, file_id)
    if f is None or f.pull_request_id != pr.id:
        raise not_found("Diff file")
    run = latest_run(db, pr, completed=True)
    findings = _occurrences(db, run, f.path) if run is not None and f.head_sha == run.commit_sha else []
    rows = [s.DiffRow(**r) for r in (f.rows or [])]
    return s.DiffFileDetail(
        id=f.id,
        path=f.path,
        old_path=f.old_path,
        change_type=f.change_type,
        status=f.status,  # type: ignore[arg-type]
        skip_reason=f.skip_reason,
        language=f.language,
        additions=f.additions,
        deletions=f.deletions,
        total_rows=f.total_rows,
        analysed=f.language is not None and f.status in ("ok", "truncated"),
        finding_count=len(findings),
        rows=rows,
        rows_shown=len(rows),
        findings=findings,
    )


@router.get("/pulls/{pr_id}/findings", response_model=list[s.OccurrenceOut])
def pull_findings(
    pr_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> list[s.OccurrenceOut]:
    pr, _, _ = require_pull(db, principal.user, pr_id)
    run = latest_run(db, pr, completed=True)
    return _occurrences(db, run) if run is not None else []


@router.post("/pulls/{pr_id}/summary", response_model=s.SummaryOut, status_code=201)
def create_summary(
    pr_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.SummaryOut:
    pr, repo, _ = require_pull(db, principal.user, pr_id, "reviewer")
    run = _require_completed(db, pr)
    items = evidence_for(db, pr, run)
    accepted, rejected = validate(build_summary(items), items)
    summary = persist_summary(
        db,
        pr=pr,
        run=run,
        items=items,
        accepted=accepted,
        rejected=rejected,
        created_by=principal.user.id,
    )
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=principal.user,
        action="summary.created",
        target_type="pull_request",
        target_id=str(pr.id),
        detail={"accepted": len(accepted), "rejected": len(rejected)},
        request_id=getattr(request.state, "request_id", None),
    )
    db.flush()
    return summary_out(db, summary, pr, run)


def _report(db: DbSession, pr: PullRequest, repo: Repository, run: AnalysisRun) -> dict:
    occ = _occurrences(db, run)
    files = db.scalars(
        select(DiffFile)
        .where(DiffFile.pull_request_id == pr.id, DiffFile.head_sha == run.commit_sha)
        .order_by(DiffFile.path)
    ).all()
    summary = db.scalars(
        select(Summary)
        .where(Summary.pull_request_id == pr.id, Summary.run_id == run.id)
        .order_by(Summary.created_at.desc())
    ).first()
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "tool": run.analyzer_version,
        "repository": repo.provider_ref,
        "synthetic_fixture": repo.synthetic,
        "pull_request": {
            "number": pr.number,
            "title": pr.title,
            "author": pr.author,
            "base": pr.base_branch,
            "head": pr.head_branch,
            "base_sha": pr.base_sha,
            "head_sha": pr.head_sha,
        },
        "run": {
            "number": run.number,
            "commit_sha": run.commit_sha,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "config_hash": run.config_hash,
        },
        "files": [
            {
                "path": f.path,
                "change_type": f.change_type,
                "status": f.status,
                "skip_reason": f.skip_reason,
                "additions": f.additions,
                "deletions": f.deletions,
            }
            for f in files
        ],
        "findings": [
            {
                "rule_id": o.rule_id,
                "title": o.title,
                "severity": o.severity,
                "source": o.source,
                "status": o.status,
                "location": f"{o.path}:{o.start_line}",
                "in_changed_lines": o.in_changed_lines,
                "is_new": o.is_new,
                "message": o.message,
                "finding_id": str(o.finding_id),
            }
            for o in occ
        ],
        "summary": (
            {"paragraphs": summary.paragraphs, "created_at": summary.created_at.isoformat()}
            if summary
            else None
        ),
        "limitations": [
            "Static analysis of a read-only snapshot. It is not a security review.",
            "Secret-looking values are masked; their raw values are not stored or exported.",
            "CP-TST-001 is a heuristic, not a coverage measurement.",
        ],
    }


def _markdown(rep: dict, comment: bool) -> str:
    pr = rep["pull_request"]
    lines: list[str] = []
    if comment:
        lines += [
            f"**CodePilot static review** for `{pr['head_sha'][:10]}` (draft; copy manually, nothing was posted)",
            "",
        ]
    else:
        lines += [
            f"# CodePilot review report: #{pr['number']} {pr['title']}",
            "",
            f"- Repository: {rep['repository']}"
            + (" (synthetic fixture)" if rep["synthetic_fixture"] else ""),
            f"- Head: `{pr['head']}` at `{pr['head_sha'][:12]}`; base `{pr['base']}` at `{pr['base_sha'][:12]}`",
            f"- Run #{rep['run']['number']}, finished {rep['run']['finished_at']}, {rep['tool']}",
            f"- Generated {rep['generated_at']}",
            "",
        ]
    if rep["summary"] and not comment:
        lines += (
            ["## Summary", ""]
            + [f"{p['text']} [{', '.join(p['citations'])}]" for p in rep["summary"]["paragraphs"]]
            + [""]
        )
    changed = [f for f in rep["findings"] if f["in_changed_lines"]]
    other = [f for f in rep["findings"] if not f["in_changed_lines"]]
    lines += [("### " if comment else "## ") + f"Findings on changed lines ({len(changed)})", ""]
    if changed:
        lines += ["| Severity | Rule | Location | Status | Message |", "|---|---|---|---|---|"]
        lines += [
            f"| {f['severity']} | {f['rule_id']}{' (heuristic)' if f['source'] == 'heuristic' else ''} | `{f['location']}` | "
            f"{f['status']} | {f['message'].replace('|', '/')} |"
            for f in changed
        ]
    else:
        lines.append("No rule fired on lines this pull request adds.")
    lines.append("")
    if not comment:
        lines += [f"## Other findings in this snapshot ({len(other)})", ""]
        lines += [
            f"- {f['severity']} {f['rule_id']} `{f['location']}` ({f['status']}): {f['message']}"
            for f in other
        ] or ["None."]
        lines += ["", "## Files", "", "| File | Change | Diff state | +/- |", "|---|---|---|---|"]
        lines += [
            f"| `{f['path']}` | {f['change_type']} | {f['status']}{' (' + f['skip_reason'] + ')' if f['skip_reason'] else ''} | "
            f"+{f['additions']}/-{f['deletions']} |"
            for f in rep["files"]
        ]
        lines += [""]
    lines += [("_" if comment else "") + " ".join(rep["limitations"]) + ("_" if comment else "")]
    return "\n".join(lines) + "\n"


@router.get("/pulls/{pr_id}/report")
def export_report(
    pr_id: uuid.UUID,
    request: Request,
    format: Literal["md", "json", "comment"] = "md",
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> Response:
    pr, repo, _ = require_pull(db, principal.user, pr_id, "reviewer")
    run = _require_completed(db, pr)
    rep = _report(db, pr, repo, run)
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=principal.user,
        action="report.exported",
        target_type="pull_request",
        target_id=str(pr.id),
        detail={"format": format, "run": run.number},
        request_id=getattr(request.state, "request_id", None),
    )
    name = f"codepilot-{repo.name}-pr{pr.number}-{run.commit_sha[:8]}"
    if format == "json":
        return Response(
            json.dumps(rep, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}.json"'},
        )
    if format == "comment":
        return PlainTextResponse(_markdown(rep, comment=True))
    return Response(
        _markdown(rep, comment=False),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.md"'},
    )
