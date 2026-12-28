"""Durable job queue on PostgreSQL.

claim():   one UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING
           picks a due queued job, or a running job whose lease expired (worker crash).
lease:     the worker extends `locked_until` from a heartbeat thread while it works.
retry:     transient failures are re-queued with exponential backoff and jitter until
           `max_attempts`; permanent failures and exhausted attempts fail the job.
"""

from __future__ import annotations

import random
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from codepilot.config import get_settings
from codepilot.models import Job, JobAttempt, utcnow

CLAIM_SQL = text(
    """
    UPDATE jobs SET
        status = 'running',
        attempts = attempts + 1,
        locked_by = :worker,
        locked_until = now() + make_interval(secs => :lease),
        updated_at = now()
    WHERE id = (
        SELECT id FROM jobs
        WHERE (status = 'queued' AND available_at <= now())
           OR (status = 'running' AND locked_until < now())
        ORDER BY available_at, created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING id
    """
)


def enqueue(db: Session, kind: str, payload: dict[str, Any], max_attempts: int | None = None) -> Job:
    job = Job(
        kind=kind,
        payload=payload,
        status="queued",
        max_attempts=max_attempts or get_settings().job_max_attempts,
    )
    db.add(job)
    db.flush()
    return job


def claim(db: Session, worker_id: str) -> Job | None:
    lease = get_settings().job_lease_seconds
    row = db.execute(CLAIM_SQL, {"worker": worker_id, "lease": lease}).first()
    if row is None:
        return None
    job = db.get(Job, row[0], populate_existing=True)
    assert job is not None
    # An unfinished previous attempt means its worker died holding the lease.
    for attempt in db.query(JobAttempt).filter(JobAttempt.job_id == job.id, JobAttempt.finished_at.is_(None)):
        attempt.finished_at = utcnow()
        attempt.outcome = "lost"
        attempt.error = "worker lease expired before the attempt finished"
    db.add(JobAttempt(job_id=job.id, attempt_no=job.attempts, worker_id=worker_id))
    db.flush()
    return job


def heartbeat(db: Session, job_id: uuid.UUID, worker_id: str) -> bool:
    """Extend the lease. Returns False if this worker no longer owns the job."""
    lease = get_settings().job_lease_seconds
    res = db.execute(
        text(
            "UPDATE jobs SET locked_until = now() + make_interval(secs => :lease), updated_at = now() "
            "WHERE id = :id AND locked_by = :worker AND status = 'running'"
        ),
        {"lease": lease, "id": job_id, "worker": worker_id},
    )
    return bool(res.rowcount)  # type: ignore[attr-defined]


def _finish_attempt(db: Session, job: Job, outcome: str, error: str | None = None) -> None:
    attempt = (
        db.query(JobAttempt)
        .filter(JobAttempt.job_id == job.id, JobAttempt.attempt_no == job.attempts)
        .one_or_none()
    )
    if attempt is not None:
        attempt.finished_at = utcnow()
        attempt.outcome = outcome
        attempt.error = error[:2000] if error else None


def complete(db: Session, job: Job) -> None:
    job.status = "succeeded"
    job.locked_by = job.locked_until = None
    job.updated_at = utcnow()
    _finish_attempt(db, job, "succeeded")


def cancel(db: Session, job: Job, reason: str = "cancelled") -> None:
    job.status = "cancelled"
    job.locked_by = job.locked_until = None
    job.updated_at = utcnow()
    _finish_attempt(db, job, "cancelled", reason)


def backoff_seconds(attempt: int, retry_after: float | None = None) -> float:
    base = get_settings().job_backoff_base_seconds
    delay = base * (2 ** max(0, attempt - 1))
    delay = delay * (0.8 + 0.4 * random.random())
    if retry_after:
        delay = max(delay, min(retry_after, 900.0))
    return round(delay, 2)


def fail_or_retry(
    db: Session, job: Job, error: str, transient: bool, retry_after: float | None = None
) -> float | None:
    """Returns the retry delay if re-queued, None if the job failed permanently."""
    job.last_error = error[:2000]
    job.locked_by = job.locked_until = None
    job.updated_at = utcnow()
    if transient and job.attempts < job.max_attempts:
        delay = backoff_seconds(job.attempts, retry_after)
        job.status = "queued"
        job.available_at = utcnow() + timedelta(seconds=delay)
        _finish_attempt(db, job, "retry", error)
        return delay
    job.status = "failed"
    _finish_attempt(db, job, "failed", error)
    return None


def release(db: Session, job: Job, reason: str) -> None:
    """Give the job back after a graceful worker shutdown. The interrupted attempt is
    recorded but does not consume the retry budget (max_attempts grows by one)."""
    _finish_attempt(db, job, "interrupted", reason)
    job.status = "queued"
    job.max_attempts += 1
    job.locked_by = job.locked_until = None
    job.available_at = utcnow()
    job.updated_at = utcnow()
