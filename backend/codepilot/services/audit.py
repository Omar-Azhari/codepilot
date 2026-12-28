"""Audit trail helper. Audit rows are append-only; the API exposes no update or delete."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from codepilot.models import AuditEvent, User


def record_audit(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    actor: User | None,
    action: str,
    target_type: str,
    target_id: str | None = None,
    repository_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> None:
    db.add(
        AuditEvent(
            workspace_id=workspace_id,
            repository_id=repository_id,
            actor_id=actor.id if actor else None,
            actor_label=actor.display_name if actor else "system",
            action=action,
            target_type=target_type,
            target_id=target_id,
            detail=detail or {},
            request_id=request_id,
        )
    )
