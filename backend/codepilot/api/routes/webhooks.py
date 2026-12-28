"""GitHub webhook receiver: signed, replay-safe, read-only.

Accepted only when CODEPILOT_GITHUB_WEBHOOK_SECRET is set. The X-Hub-Signature-256 header
must be an HMAC-SHA256 of the exact request body. Each X-GitHub-Delivery id is stored once;
a repeated delivery id is acknowledged and ignored, so replays never start extra runs.
Matching repositories are synced (read-only GET calls) and an analysis run is requested.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from codepilot.api.deps import get_db
from codepilot.api.errors import ApiError
from codepilot.config import get_settings
from codepilot.coordination import notify_jobs
from codepilot.ingest.providers.base import ProviderError
from codepilot.models import Repository, WebhookDelivery
from codepilot.services.repositories import sync_repository
from codepilot.services.runs import RunRequestError, request_run

router = APIRouter(tags=["webhooks"])
log = logging.getLogger("codepilot.webhooks")
MAX_WEBHOOK_BYTES = 2 * 1024 * 1024
DELIVERY_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


@router.post("/webhooks/github", status_code=202)
async def github_webhook(request: Request, db: DbSession = Depends(get_db)) -> dict[str, object]:
    secret = get_settings().github_webhook_secret
    if not secret:
        raise ApiError(
            503, "webhooks_disabled", "Webhooks are disabled: CODEPILOT_GITHUB_WEBHOOK_SECRET is not set."
        )
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BYTES:
        raise ApiError(413, "payload_too_large", "Webhook payload exceeds 2 MiB.")
    if not verify_signature(secret, body, request.headers.get("x-hub-signature-256")):
        raise ApiError(401, "bad_signature", "Signature check failed.")
    delivery = request.headers.get("x-github-delivery") or ""
    event = (request.headers.get("x-github-event") or "")[:64]
    if not DELIVERY_ID.match(delivery):
        raise ApiError(400, "bad_delivery_id", "Missing or malformed X-GitHub-Delivery header.")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise ApiError(400, "bad_json", "Body is not JSON.") from exc

    record = WebhookDelivery(delivery_id=delivery, event=event, outcome="received")
    db.add(record)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {"accepted": False, "duplicate": True}

    full_name = str((payload.get("repository") or {}).get("full_name") or "")
    repos = (
        db.scalars(
            select(Repository).where(Repository.provider == "github", Repository.provider_ref == full_name)
        ).all()
        if full_name
        else []
    )
    started: list[int] = []
    if event == "ping":
        record.outcome = "ping"
    elif not repos:
        record.outcome = "no_matching_repository"
    elif event not in ("push", "pull_request"):
        record.outcome = "ignored_event"
    else:
        action = payload.get("action")
        for repo in repos:
            record.repository_id = repo.id
            if event == "pull_request" and action not in ("opened", "synchronize", "reopened"):
                record.outcome = "ignored_action"
                continue
            if event == "push" and payload.get("ref") != f"refs/heads/{repo.default_branch}":
                record.outcome = "ignored_branch"
                continue
            try:
                sync_repository(db, repo)
                result = request_run(
                    db,
                    repo,
                    trigger="webhook",
                    actor=None,
                    commit=None if event == "pull_request" else repo.default_branch,
                    pull_number=int(payload["pull_request"]["number"]) if event == "pull_request" else None,
                )
                started.append(result.run.number)
                record.outcome = "run_requested"
            except (ProviderError, RunRequestError) as exc:
                log.warning("webhook processing failed", extra={"delivery": delivery, "error": str(exc)})
                record.outcome = "sync_failed"
    db.commit()
    if started:
        notify_jobs()
    return {"accepted": True, "outcome": record.outcome, "runs": started}
