from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from codepilot.api import schemas as s
from codepilot.api.deps import Principal, get_db, get_principal, rate_limit, require_repo, require_run
from codepilot.api.errors import ApiError
from codepilot.api.serialize import run_out
from codepilot.config import get_settings
from codepilot.coordination import notify_jobs
from codepilot.models import AnalysisRun, JobAttempt, RunStage
from codepilot.services.runs import RunRequestError, cancel_run, request_run, retry_run

router = APIRouter(tags=["runs"])


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def run_detail(db: DbSession, run: AnalysisRun) -> s.RunDetail:
    stages = db.scalars(select(RunStage).where(RunStage.run_id == run.id).order_by(RunStage.position)).all()
    attempts = (
        db.scalars(
            select(JobAttempt).where(JobAttempt.job_id == run.job_id).order_by(JobAttempt.attempt_no)
        ).all()
        if run.job_id
        else []
    )
    base = run_out(db, run)
    return s.RunDetail(
        **base.model_dump(),
        config=run.config or {},
        config_hash=run.config_hash,
        stages=[s.StageOut.model_validate(st) for st in stages],
        attempts=[s.AttemptOut.model_validate(a) for a in attempts],
    )


@router.post("/repositories/{repo_id}/runs", response_model=s.RunCreated, status_code=202)
def create_run(
    repo_id: uuid.UUID,
    body: s.RunCreate,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.RunCreated:
    repo, _ = require_repo(db, principal.user, repo_id, "maintainer")
    rate_limit("run-request", str(principal.user.id), get_settings().run_rate_per_minute)
    if body.commit and body.pull_number:
        raise ApiError(
            422, "validation_error", "Give either a commit/branch or a pull request number, not both."
        )
    try:
        result = request_run(
            db,
            repo,
            commit=body.commit,
            pull_number=body.pull_number,
            actor=principal.user,
            request_id=_rid(request),
        )
    except RunRequestError as exc:
        raise ApiError(
            404 if exc.code in ("commit_not_found", "pull_request_not_found") else 409, exc.code, str(exc)
        ) from exc
    out = s.RunCreated(run=run_out(db, result.run), deduplicated=result.deduplicated)
    db.commit()
    if not result.deduplicated:
        notify_jobs()
    else:
        response.status_code = 200
    return out


@router.get("/repositories/{repo_id}/runs", response_model=s.Page[s.RunOut])
def list_runs(
    repo_id: uuid.UUID,
    status: Literal["queued", "running", "completed", "failed", "cancelled"] | None = None,
    kind: Literal["branch", "pull_request"] | None = None,
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(25, ge=1, le=100),
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.Page[s.RunOut]:
    repo, _ = require_repo(db, principal.user, repo_id)
    q = select(AnalysisRun).where(AnalysisRun.repository_id == repo.id)
    if status:
        q = q.where(AnalysisRun.status == status)
    if kind:
        q = q.where(AnalysisRun.kind == kind)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    runs = db.scalars(
        q.order_by(AnalysisRun.number.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return s.Page[s.RunOut](items=[run_out(db, r) for r in runs], page=page, page_size=page_size, total=total)


@router.get("/runs/{run_id}", response_model=s.RunDetail)
def get_run(
    run_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.RunDetail:
    run, _, _ = require_run(db, principal.user, run_id)
    return run_detail(db, run)


@router.post("/runs/{run_id}/cancel", response_model=s.RunDetail)
def cancel(
    run_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.RunDetail:
    run, _, _ = require_run(db, principal.user, run_id, "maintainer")
    try:
        cancel_run(db, run, principal.user, request_id=_rid(request))
    except RunRequestError as exc:
        raise ApiError(409, exc.code, str(exc)) from exc
    return run_detail(db, run)


@router.post("/runs/{run_id}/retry", response_model=s.RunCreated, status_code=202)
def retry(
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.RunCreated:
    run, _, _ = require_run(db, principal.user, run_id, "maintainer")
    rate_limit("run-request", str(principal.user.id), get_settings().run_rate_per_minute)
    try:
        result = retry_run(db, run, principal.user, request_id=_rid(request))
    except RunRequestError as exc:
        raise ApiError(409, exc.code, str(exc)) from exc
    out = s.RunCreated(run=run_out(db, result.run), deduplicated=result.deduplicated)
    db.commit()
    if not result.deduplicated:
        notify_jobs()
    else:
        response.status_code = 200
    return out
