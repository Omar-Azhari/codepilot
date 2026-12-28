"""Request dependencies: DB session, authentication, CSRF, rate limits, authorisation.

Authorisation is resource-based: every handler loads the resource, walks to its
repository and workspace, and checks the caller's membership role there. A resource in a
workspace the caller does not belong to is reported as 404, so its existence is not
revealed.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from codepilot.api.errors import ApiError, forbidden, not_found
from codepilot.config import get_settings
from codepilot.coordination import rate_limit_hit
from codepilot.db import get_sessionmaker
from codepilot.models import (
    ROLES,
    AnalysisRun,
    Finding,
    Membership,
    PullRequest,
    Repository,
    Session,
    User,
    Workspace,
    utcnow,
)

SESSION_COOKIE = "cp_session"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def role_rank(role: str) -> int:
    return ROLES.index(role)


def get_db() -> Iterator[DbSession]:
    db = get_sessionmaker()()
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class Principal:
    user: User
    session: Session


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def get_principal(request: Request, db: DbSession = Depends(get_db)) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise ApiError(401, "unauthenticated", "Sign in to continue.")
    sess = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
    now = utcnow()
    if sess is None or sess.expires_at <= now:
        raise ApiError(401, "session_expired", "Your session has ended. Sign in again.")
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise ApiError(401, "unauthenticated", "Sign in to continue.")
    if request.method in UNSAFE_METHODS:
        header = request.headers.get("x-csrf-token", "")
        if not header or not hmac.compare_digest(header, sess.csrf_token):
            raise ApiError(
                403, "csrf_failed", "Missing or invalid CSRF token. Reload the page and try again."
            )
        allowed, retry = rate_limit_hit("write", str(user.id), get_settings().write_rate_per_minute)
        if not allowed:
            raise ApiError(
                429,
                "rate_limited",
                "Too many changes in a short time. Wait a moment.",
                headers={"Retry-After": str(retry)},
            )
    if now - sess.last_seen_at > timedelta(minutes=5):
        sess.last_seen_at = now
    return Principal(user=user, session=sess)


def membership(db: DbSession, user: User, workspace_id: uuid.UUID) -> Membership | None:
    return db.scalar(
        select(Membership).where(Membership.workspace_id == workspace_id, Membership.user_id == user.id)
    )


def require_workspace(
    db: DbSession, user: User, workspace_id: uuid.UUID, min_role: str = "viewer"
) -> tuple[Workspace, Membership]:
    m = membership(db, user, workspace_id)
    ws = db.get(Workspace, workspace_id) if m else None
    if m is None or ws is None:
        raise not_found("Workspace")
    if role_rank(m.role) < role_rank(min_role):
        raise forbidden(f"This action needs the {min_role} role; you are a {m.role} in {ws.name}.")
    return ws, m


def require_repo(
    db: DbSession, user: User, repo_id: uuid.UUID, min_role: str = "viewer"
) -> tuple[Repository, Membership]:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise not_found("Repository")
    m = membership(db, user, repo.workspace_id)
    if m is None:
        raise not_found("Repository")
    if role_rank(m.role) < role_rank(min_role):
        raise forbidden(f"This action needs the {min_role} role; you are a {m.role}.")
    return repo, m


def require_run(
    db: DbSession, user: User, run_id: uuid.UUID, min_role: str = "viewer"
) -> tuple[AnalysisRun, Repository, Membership]:
    run = db.get(AnalysisRun, run_id)
    if run is None:
        raise not_found("Run")
    try:
        repo, m = require_repo(db, user, run.repository_id, min_role)
    except ApiError as exc:
        if exc.status == 404:
            raise not_found("Run") from None
        raise
    return run, repo, m


def require_pull(
    db: DbSession, user: User, pr_id: uuid.UUID, min_role: str = "viewer"
) -> tuple[PullRequest, Repository, Membership]:
    pr = db.get(PullRequest, pr_id)
    if pr is None:
        raise not_found("Pull request")
    try:
        repo, m = require_repo(db, user, pr.repository_id, min_role)
    except ApiError as exc:
        if exc.status == 404:
            raise not_found("Pull request") from None
        raise
    return pr, repo, m


def require_finding(
    db: DbSession, user: User, finding_id: uuid.UUID, min_role: str = "viewer"
) -> tuple[Finding, Repository, Membership]:
    f = db.get(Finding, finding_id)
    if f is None:
        raise not_found("Finding")
    try:
        repo, m = require_repo(db, user, f.repository_id, min_role)
    except ApiError as exc:
        if exc.status == 404:
            raise not_found("Finding") from None
        raise
    return f, repo, m


def rate_limit(bucket: str, identity: str, limit: int) -> None:
    allowed, retry = rate_limit_hit(bucket, identity, limit)
    if not allowed:
        raise ApiError(
            429, "rate_limited", "Too many requests. Try again shortly.", headers={"Retry-After": str(retry)}
        )
