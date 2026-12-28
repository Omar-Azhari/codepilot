from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from codepilot.api import schemas as s
from codepilot.api.deps import Principal, get_db, get_principal, require_workspace, role_rank
from codepilot.api.errors import ApiError, not_found
from codepilot.api.serialize import repo_brief
from codepilot.config import get_settings
from codepilot.ingest.providers.base import ProviderError
from codepilot.ingest.providers.github import check_token
from codepilot.models import AuditEvent, Credential, Membership, Repository, User, Workspace
from codepilot.security import crypto
from codepilot.services.audit import record_audit
from codepilot.services.repositories import sync_repository

router = APIRouter(tags=["workspaces"])


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


@router.get("/workspaces", response_model=list[s.WorkspaceOut])
def list_workspaces(
    principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> list[s.WorkspaceOut]:
    rows = db.execute(
        select(Workspace, Membership)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == principal.user.id)
        .order_by(Workspace.name)
    ).all()
    out = []
    for ws, m in rows:
        repos = db.scalars(
            select(Repository).where(Repository.workspace_id == ws.id).order_by(Repository.name)
        ).all()
        out.append(
            s.WorkspaceOut(
                id=ws.id,
                slug=ws.slug,
                name=ws.name,
                synthetic=ws.synthetic,
                role=m.role,  # type: ignore[arg-type]
                repositories=[repo_brief(db, r) for r in repos],
            )
        )
    return out


@router.get("/workspaces/{workspace_id}", response_model=s.WorkspaceDetail)
def get_workspace(
    workspace_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> s.WorkspaceDetail:
    ws, m = require_workspace(db, principal.user, workspace_id)
    members = db.execute(
        select(User, Membership)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == ws.id)
        .order_by(Membership.role.desc(), User.display_name)
    ).all()
    show_email = role_rank(m.role) >= role_rank("maintainer")
    return s.WorkspaceDetail(
        id=ws.id,
        slug=ws.slug,
        name=ws.name,
        synthetic=ws.synthetic,
        role=m.role,  # type: ignore[arg-type]
        settings=s.WorkspaceSettings(
            **{k: v for k, v in (ws.settings or {}).items() if k in s.WorkspaceSettings.model_fields}
        ),
        members=[
            s.MemberOut(display_name=u.display_name, email=u.email if show_email else None, role=mm.role)  # type: ignore[arg-type]  # validated by pydantic
            for u, mm in members
        ],
    )


@router.patch("/workspaces/{workspace_id}/settings", response_model=s.WorkspaceSettings)
def update_workspace_settings(
    workspace_id: uuid.UUID,
    body: s.WorkspaceSettings,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.WorkspaceSettings:
    ws, _ = require_workspace(db, principal.user, workspace_id, "owner")
    settings = get_settings()
    if body.advisory_lookup and settings.advisory_source == "none":
        raise ApiError(
            409,
            "advisory_not_configured",
            "No advisory source is configured on this server (CODEPILOT_ADVISORY_SOURCE).",
        )
    before = dict(ws.settings or {})
    ws.settings = {**before, **body.model_dump()}
    record_audit(
        db,
        workspace_id=ws.id,
        actor=principal.user,
        action="workspace.settings_changed",
        target_type="workspace",
        target_id=str(ws.id),
        detail={"before": {k: before.get(k) for k in body.model_dump()}, "after": body.model_dump()},
        request_id=_rid(request),
    )
    return body


@router.get("/workspaces/{workspace_id}/audit", response_model=s.Page[s.AuditOut])
def workspace_audit(
    workspace_id: uuid.UUID,
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(50, ge=1, le=200),
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.Page[s.AuditOut]:
    ws, _ = require_workspace(db, principal.user, workspace_id, "maintainer")
    q = select(AuditEvent).where(AuditEvent.workspace_id == ws.id)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    items = db.scalars(
        q.order_by(AuditEvent.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return s.Page[s.AuditOut](
        items=[s.AuditOut.model_validate(a) for a in items], page=page, page_size=page_size, total=total
    )


@router.get("/workspaces/{workspace_id}/credentials", response_model=list[s.CredentialOut])
def list_credentials(
    workspace_id: uuid.UUID, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> list[s.CredentialOut]:
    ws, _ = require_workspace(db, principal.user, workspace_id, "owner")
    creds = db.scalars(
        select(Credential).where(Credential.workspace_id == ws.id).order_by(Credential.created_at)
    ).all()
    return [s.CredentialOut.model_validate(c) for c in creds]


@router.post("/workspaces/{workspace_id}/credentials", response_model=s.CredentialOut, status_code=201)
def create_credential(
    workspace_id: uuid.UUID,
    body: s.CredentialCreate,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.CredentialOut:
    ws, _ = require_workspace(db, principal.user, workspace_id, "owner")
    token = body.token.strip()
    facts: dict[str, object] = {}
    if body.verify:
        try:
            facts = check_token(token, get_settings().github_api_url)
        except ProviderError as exc:
            raise ApiError(422, exc.code, f"Token check failed: {exc}") from exc
    cred = Credential(
        workspace_id=ws.id,
        provider=body.provider,
        label=body.label.strip(),
        ciphertext=crypto.encrypt(token),
        last4=token[-4:],
        created_by=principal.user.id,
    )
    db.add(cred)
    db.flush()
    record_audit(
        db,
        workspace_id=ws.id,
        actor=principal.user,
        action="credential.created",
        target_type="credential",
        target_id=str(cred.id),
        detail={"label": cred.label, "verified": body.verify, "login": facts.get("login")},
        request_id=_rid(request),
    )
    return s.CredentialOut.model_validate(cred)


@router.delete("/workspaces/{workspace_id}/credentials/{credential_id}", status_code=204)
def delete_credential(
    workspace_id: uuid.UUID,
    credential_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> None:
    ws, _ = require_workspace(db, principal.user, workspace_id, "owner")
    cred = db.get(Credential, credential_id)
    if cred is None or cred.workspace_id != ws.id:
        raise not_found("Credential")
    db.delete(cred)
    record_audit(
        db,
        workspace_id=ws.id,
        actor=principal.user,
        action="credential.deleted",
        target_type="credential",
        target_id=str(credential_id),
        detail={"label": cred.label},
        request_id=_rid(request),
    )


@router.post("/workspaces/{workspace_id}/repositories", response_model=s.RepositoryBrief, status_code=201)
def connect_repository(
    workspace_id: uuid.UUID,
    body: s.RepositoryCreate,
    request: Request,
    principal: Principal = Depends(get_principal),
    db: DbSession = Depends(get_db),
) -> s.RepositoryBrief:
    ws, _ = require_workspace(db, principal.user, workspace_id, "owner")
    if body.credential_id:
        cred = db.get(Credential, body.credential_id)
        if cred is None or cred.workspace_id != ws.id:
            raise not_found("Credential")
    elif not get_settings().github_token:
        raise ApiError(
            409,
            "no_credential",
            "Add a GitHub token under Settings, Credentials, or configure CODEPILOT_GITHUB_TOKEN on the server.",
        )
    name = body.repo.split("/", 1)[1]
    if db.scalar(select(Repository.id).where(Repository.workspace_id == ws.id, Repository.name == name)):
        raise ApiError(
            409, "repository_exists", f"A repository named {name} already exists in this workspace."
        )
    repo = Repository(
        workspace_id=ws.id,
        provider="github",
        provider_ref=body.repo,
        name=name,
        credential_id=body.credential_id,
        settings={"analysis": {}},
    )
    db.add(repo)
    db.flush()
    try:
        counts = sync_repository(db, repo)
    except ProviderError as exc:
        db.rollback()
        raise ApiError(502 if exc.transient else 422, exc.code, f"GitHub: {exc}") from exc
    record_audit(
        db,
        workspace_id=ws.id,
        repository_id=repo.id,
        actor=principal.user,
        action="repository.connected",
        target_type="repository",
        target_id=str(repo.id),
        detail={"provider": "github", "repo": body.repo, **counts},
        request_id=_rid(request),
    )
    return repo_brief(db, repo)
