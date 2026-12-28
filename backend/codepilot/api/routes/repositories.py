from __future__ import annotations

import posixpath
import uuid
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from codepilot.analysis.config import AnalysisConfig
from codepilot.analysis.rules import RULES
from codepilot.api import schemas as s
from codepilot.api.deps import Principal, get_db, get_principal, require_repo
from codepilot.api.errors import ApiError, not_found
from codepilot.api.routes.pulls import pull_out
from codepilot.api.serialize import repo_detail, run_out
from codepilot.config import get_settings
from codepilot.ingest.paths import UnsafePathError, normalize_repo_path
from codepilot.ingest.providers.base import ProviderError
from codepilot.models import (
    AnalysisRun,
    Blob,
    Commit,
    DependencyRecord,
    DiffFile,
    Finding,
    ImportEdge,
    ModuleNode,
    PullRequest,
    SnapshotFile,
)
from codepilot.services.audit import record_audit
from codepilot.services.repositories import sync_repository

router = APIRouter(tags=["repositories"])
SEVERITY_ORDER = ["high", "medium", "low", "info"]


def latest_branch_run(db: DbSession, repo_id: uuid.UUID, ref: str) -> AnalysisRun | None:
    return db.scalars(
        select(AnalysisRun)
        .where(
            AnalysisRun.repository_id == repo_id,
            AnalysisRun.kind == "branch",
            AnalysisRun.ref == ref,
            AnalysisRun.status == "completed",
        )
        .order_by(AnalysisRun.finished_at.desc())
    ).first()


def run_for_view(
    db: DbSession, repo_id: uuid.UUID, default_branch: str, run_id: uuid.UUID | None
) -> AnalysisRun | None:
    if run_id is None:
        return latest_branch_run(db, repo_id, default_branch)
    run = db.get(AnalysisRun, run_id)
    if run is None or run.repository_id != repo_id:
        raise not_found("Run")
    if run.status != "completed":
        raise ApiError(
            409,
            "run_not_completed",
            f"Run #{run.number} is {run.status}; results exist only for completed runs.",
        )
    return run


@router.get("/repositories/{repo_id}", response_model=s.RepositoryDetail)
def get_repository(
    repo_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.RepositoryDetail:
    repo, m = require_repo(db, principal.user, repo_id)
    return repo_detail(db, repo, m.role)


@router.get("/repositories/{repo_id}/overview", response_model=s.OverviewOut)
def overview(
    repo_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.OverviewOut:
    repo, m = require_repo(db, principal.user, repo_id)
    latest = latest_branch_run(db, repo.id, repo.default_branch)
    sev: Counter[str] = Counter()
    cat: Counter[str] = Counter()
    for f in db.scalars(
        select(Finding).where(
            Finding.repository_id == repo.id,
            Finding.home_ref == repo.default_branch,
            Finding.status.in_(("open", "acknowledged")),
        )
    ):
        sev[f.severity] += 1
        cat[f.category] += 1
    pulls = db.scalars(
        select(PullRequest)
        .where(PullRequest.repository_id == repo.id, PullRequest.state == "open")
        .order_by(PullRequest.created_at.desc())
    ).all()
    # Top changed areas: directories ranked by lines changed across open PRs' rendered diffs.
    areas: dict[str, dict[str, int]] = defaultdict(lambda: {"lines": 0, "files": 0, "pulls": 0})
    for pr in pulls:
        seen_dirs = set()
        for df in db.scalars(
            select(DiffFile).where(DiffFile.pull_request_id == pr.id, DiffFile.head_sha == pr.head_sha)
        ):
            d = posixpath.dirname(df.path) or "(root)"
            areas[d]["lines"] += df.additions + df.deletions
            areas[d]["files"] += 1
            seen_dirs.add(d)
        for d in seen_dirs:
            areas[d]["pulls"] += 1
    ranked = sorted(areas.items(), key=lambda kv: (-kv[1]["lines"], kv[0]))
    top = [{"directory": k, **v} for k, v in ranked][:6]
    recent = db.scalars(
        select(AnalysisRun)
        .where(AnalysisRun.repository_id == repo.id)
        .order_by(AnalysisRun.created_at.desc())
        .limit(5)
    ).all()
    basis = (
        f"Open and acknowledged findings whose home is {repo.default_branch}, as of run #{latest.number} at {latest.commit_sha[:10]}."
        if latest
        else "No completed analysis of the default branch yet."
    )
    return s.OverviewOut(
        repository=repo_detail(db, repo, m.role),
        latest_run=run_out(db, latest) if latest else None,
        findings_by_severity=[s.CountRow(key=k, count=sev.get(k, 0)) for k in SEVERITY_ORDER],
        findings_by_category=[
            s.CountRow(key=k, count=v) for k, v in sorted(cat.items(), key=lambda x: (-x[1], x[0]))
        ],
        findings_basis=basis,
        review_queue=[pull_out(db, p) for p in pulls],
        top_changed_areas=top,
        recent_runs=[run_out(db, r) for r in recent],
    )


@router.get("/repositories/{repo_id}/commits", response_model=list[s.CommitOut])
def list_commits(
    repo_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> list[s.CommitOut]:
    repo, _ = require_repo(db, principal.user, repo_id)
    analysed = set(
        db.scalars(
            select(AnalysisRun.commit_sha).where(
                AnalysisRun.repository_id == repo.id, AnalysisRun.status == "completed"
            )
        )
    )
    commits = db.scalars(
        select(Commit)
        .where(Commit.repository_id == repo.id)
        .order_by(Commit.committed_at.desc().nulls_last())
        .limit(100)
    ).all()
    return [
        s.CommitOut(
            sha=c.sha,
            branch=c.branch,
            message=c.message.splitlines()[0] if c.message else "",
            author_name=c.author_name,
            committed_at=c.committed_at,
            indexed_at=c.indexed_at,
            analysed=c.sha in analysed,
        )
        for c in commits
    ]


@router.post("/repositories/{repo_id}/sync")
def sync(
    repo_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> dict[str, int]:
    repo, _ = require_repo(db, principal.user, repo_id, "maintainer")
    try:
        counts = sync_repository(db, repo)
    except ProviderError as exc:
        raise ApiError(502 if exc.transient else 422, exc.code, f"Sync failed: {exc}") from exc
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=principal.user,
        action="repository.synced",
        target_type="repository",
        target_id=str(repo.id),
        detail=counts,
        request_id=getattr(request.state, "request_id", None),
    )
    return counts


def _settings_out(repo_settings: dict) -> s.RepositorySettingsOut:
    cfg = AnalysisConfig(**(repo_settings or {}).get("analysis", {}))
    st = get_settings()
    return s.RepositorySettingsOut(
        analysis=s.AnalysisSettings(**cfg.model_dump()),
        rules=[
            s.RuleOut(
                id=r.id,
                version=r.version,
                title=r.title,
                category=r.category,
                default_severity=r.default_severity,  # type: ignore[arg-type]
                source=r.source,  # type: ignore[arg-type]  # validated by pydantic
                rationale=r.rationale,
                confidence_basis=r.confidence_basis,
                scope=r.scope,
                enabled=cfg.rule_enabled(r.id),
            )
            for r in RULES.values()
        ],
        limits={
            "max_file_bytes": st.max_file_bytes,
            "max_files": st.max_files,
            "max_total_bytes": st.max_total_bytes,
            "max_diff_files": st.max_diff_files,
            "max_diff_rows_per_file": st.max_diff_rows_per_file,
            "max_diff_rows_total": st.max_diff_rows_total,
            "analysis_timeout_seconds": st.analysis_timeout_seconds,
            "parser_timeout_seconds": st.parser_timeout_seconds,
            "job_max_attempts": st.job_max_attempts,
        },
    )


@router.get("/repositories/{repo_id}/settings", response_model=s.RepositorySettingsOut)
def get_repo_settings(
    repo_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.RepositorySettingsOut:
    repo, _ = require_repo(db, principal.user, repo_id)
    return _settings_out(repo.settings)


@router.patch("/repositories/{repo_id}/settings", response_model=s.RepositorySettingsOut)
def update_repo_settings(
    repo_id: uuid.UUID,
    body: s.AnalysisSettings,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.RepositorySettingsOut:
    repo, _ = require_repo(db, principal.user, repo_id, "maintainer")
    try:
        cfg = AnalysisConfig(**body.model_dump())
    except ValidationError as exc:
        raise ApiError(
            422,
            "validation_error",
            "Some fields are invalid.",
            [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()],
        ) from exc
    before = (repo.settings or {}).get("analysis", {})
    repo.settings = {**(repo.settings or {}), "analysis": cfg.model_dump()}
    record_audit(
        db,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        actor=principal.user,
        action="repository.settings_changed",
        target_type="repository",
        target_id=str(repo.id),
        detail={"before": before, "after": cfg.model_dump()},
        request_id=getattr(request.state, "request_id", None),
    )
    return _settings_out(repo.settings)


@router.get("/repositories/{repo_id}/source", response_model=list[s.SourceLine])
def source_lines(
    repo_id: uuid.UUID,
    path: str = Query(..., max_length=1024),
    commit: str = Query(..., min_length=7, max_length=64),
    start: int = Query(1, ge=1),
    end: int | None = Query(None, ge=1),
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> list[s.SourceLine]:
    repo, _ = require_repo(db, principal.user, repo_id)
    try:
        path = normalize_repo_path(path)
    except UnsafePathError as exc:
        raise ApiError(422, "invalid_path", "That path is not a valid repository path.") from exc
    row = db.execute(
        select(SnapshotFile, Blob.content)
        .join(Commit, Commit.id == SnapshotFile.commit_id)
        .outerjoin(Blob, Blob.id == SnapshotFile.blob_id)
        .where(Commit.repository_id == repo.id, Commit.sha == commit, SnapshotFile.path == path)
    ).first()
    if row is None:
        raise not_found("File at that commit")
    sf, content = row
    if content is None:
        raise ApiError(
            409, "not_indexed", f"This file was not indexed ({sf.skip_reason}), so its content is not stored."
        )
    lines = content.splitlines()
    last = min(len(lines), end or len(lines), start + 1999)
    return [s.SourceLine(n=i, s=lines[i - 1], in_evidence=False) for i in range(start, last + 1)]


@router.get("/repositories/{repo_id}/graph", response_model=s.GraphOut)
def graph(
    repo_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.GraphOut:
    repo, _ = require_repo(db, principal.user, repo_id)
    run = run_for_view(db, repo.id, repo.default_branch, run_id)
    if run is None:
        return s.GraphOut(
            run=None,
            nodes=[],
            edges=[],
            cycles=[],
            notes=["No completed analysis yet. Run an analysis to build the graph."],
        )
    nodes = db.scalars(select(ModuleNode).where(ModuleNode.run_id == run.id)).all()
    edges = db.scalars(select(ImportEdge).where(ImportEdge.run_id == run.id)).all()
    inbound: Counter[uuid.UUID] = Counter(e.target_id for e in edges if e.target_id)
    outbound: Counter[uuid.UUID] = Counter(e.source_id for e in edges)
    by_id = {n.id: n for n in nodes}
    cycles: dict[str, list[str]] = {}
    for f in db.scalars(
        select(Finding).where(
            Finding.repository_id == repo.id,
            Finding.rule_id == "CP-ARC-001",
            Finding.last_seen_run_id == run.id,
        )
    ):
        members = list((f.evidence or {}).get("members", []))
        cycles["|".join(members)] = members
    if not cycles:  # older run: recompute from flags
        flagged = sorted(n.key for n in nodes if n.in_cycle)
        if flagged:
            cycles["|".join(flagged)] = flagged
    return s.GraphOut(
        run=run_out(db, run),
        nodes=[
            s.GraphNode(
                id=n.id,
                key=n.key,
                kind=n.kind,  # type: ignore[arg-type]  # validated by pydantic
                path=n.path,
                language=n.language,
                parse_status=n.parse_status,
                limitations=n.limitations,
                in_cycle=n.in_cycle,
                inbound=inbound.get(n.id, 0),
                outbound=outbound.get(n.id, 0),
                directory=posixpath.dirname(n.path) if n.path else None,
            )
            for n in nodes
        ],
        edges=[
            s.GraphEdge(
                id=e.id,
                source=e.source_id,
                target=e.target_id,
                specifier=e.specifier,
                resolution=e.resolution,  # type: ignore[arg-type]
                import_kind=e.import_kind,
                line=e.line,
                reason=e.reason,
            )
            for e in edges
            if e.source_id in by_id
        ],
        cycles=list(cycles.values()),
        notes=[
            "Edges come only from parsed import/require/export statements; nothing is inferred.",
            "Type-only imports are shown but excluded from cycle detection.",
            "Dynamic imports with non-literal specifiers cannot be resolved and are listed as limitations.",
        ],
    )


@router.get("/repositories/{repo_id}/dependencies", response_model=s.DependenciesOut)
def dependencies(
    repo_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.DependenciesOut:
    repo, _ = require_repo(db, principal.user, repo_id)
    run = run_for_view(db, repo.id, repo.default_branch, run_id)
    st = get_settings()
    from codepilot.models import Workspace

    ws = db.get(Workspace, repo.workspace_id)
    configured = st.advisory_source != "none" and bool((ws.settings if ws else {}).get("advisory_lookup"))
    if run is None:
        return s.DependenciesOut(
            run=None,
            items=[],
            advisory_source=st.advisory_source,
            advisory_configured=configured,
            transitive=0,
            notes=["No completed analysis yet."],
        )
    items = db.scalars(
        select(DependencyRecord)
        .where(DependencyRecord.run_id == run.id)
        .order_by(DependencyRecord.manifest_path, DependencyRecord.dependency_type, DependencyRecord.name)
    ).all()
    notes = [
        "Declared ranges come from package.json; resolved versions only from the adjacent package-lock.json.",
        "Nothing was installed and no install scripts were run.",
    ]
    if not configured:
        notes.append(
            "No advisory source is enabled, so advisory status is unknown for every package. Unknown is not safe."
        )
    return s.DependenciesOut(
        run=run_out(db, run),
        items=[s.DependencyOut.model_validate(i) for i in items],
        advisory_source=st.advisory_source if configured else "none",
        advisory_configured=configured,
        transitive=int((run.stats or {}).get("dependencies", {}).get("transitive", 0)),
        notes=notes,
    )
