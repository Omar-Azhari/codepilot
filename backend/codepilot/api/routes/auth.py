from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from codepilot.api import schemas as s
from codepilot.api.deps import (
    SESSION_COOKIE,
    Principal,
    client_ip,
    get_db,
    get_principal,
    rate_limit,
    token_hash,
)
from codepilot.api.errors import ApiError
from codepilot.config import get_settings
from codepilot.models import Membership, Session, User, Workspace, utcnow
from codepilot.security.passwords import hash_password, needs_rehash, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


def _me(db: DbSession, user: User, csrf: str) -> s.MeOut:
    rows = db.execute(
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user.id)
        .order_by(Workspace.name)
    ).all()
    return s.MeOut(
        user=s.UserOut.model_validate(user),
        csrf_token=csrf,
        memberships=[
            s.MembershipOut(workspace_id=w.id, workspace_slug=w.slug, workspace_name=w.name, role=m.role)  # type: ignore[arg-type]  # validated by pydantic
            for m, w in rows
        ],
    )


@router.post("/login", response_model=s.MeOut)
def login(
    body: s.LoginRequest, request: Request, response: Response, db: DbSession = Depends(get_db)
) -> s.MeOut:
    settings = get_settings()
    email = body.email.strip().lower()
    rate_limit("login-ip", client_ip(request), settings.login_rate_per_minute * 3)
    rate_limit("login-account", email, settings.login_rate_per_minute)
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if (
        not verify_password(user.password_hash if user else None, body.password)
        or user is None
        or not user.is_active
    ):
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    db.add(
        Session(
            user_id=user.id,
            token_hash=token_hash(token),
            csrf_token=csrf,
            expires_at=utcnow() + timedelta(hours=settings.session_ttl_hours),
            ip=client_ip(request)[:64],
            user_agent=(request.headers.get("user-agent") or "")[:300],
        )
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )
    return _me(db, user, csrf)


@router.post("/logout", status_code=204)
def logout(
    response: Response, principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)
) -> Response:
    db.delete(db.merge(principal.session))
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=s.MeOut)
def me(principal: Principal = Depends(get_principal), db: DbSession = Depends(get_db)) -> s.MeOut:
    return _me(db, principal.user, principal.session.csrf_token)


@router.get("/demo-accounts")
def demo_accounts(db: DbSession = Depends(get_db)) -> dict[str, object]:
    """Synthetic seed accounts, listed only in demo mode so the login page can offer them."""
    settings = get_settings()
    if not settings.demo_mode or settings.is_production:
        return {"demo_mode": False, "accounts": []}
    from codepilot.seed import DEMO_USERS, WORKSPACES

    names = {slug: name for slug, name, _ in WORKSPACES}
    existing = {e.lower() for e in db.scalars(select(User.email))}
    return {
        "demo_mode": True,
        "password_hint": "Seed password from CODEPILOT_DEMO_PASSWORD (default: codepilot-demo)",
        "accounts": [
            {"email": e, "name": n, "role": r, "workspace": names.get(w, w)}
            for e, n, w, r in DEMO_USERS
            if e in existing
        ],
    }
