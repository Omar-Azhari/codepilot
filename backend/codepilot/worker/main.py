"""Analysis worker process: `python -m codepilot.worker.main`.

One job at a time per process; run more processes to scale. SIGINT/SIGTERM stop claiming
new jobs; the job in progress is interrupted at its next checkpoint and handed back to the
queue without consuming a retry.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from typing import Any

from sqlalchemy.exc import DBAPIError

from codepilot.analysis.pipeline import (
    PipelineError,
    RunCancelled,
    RunContext,
    RunTimedOut,
    WorkerShutdown,
    execute_run,
)
from codepilot.config import get_settings
from codepilot.coordination import JobWaiter
from codepilot.db import session_scope
from codepilot.logging_setup import configure_logging
from codepilot.models import AnalysisRun, Job, utcnow
from codepilot.worker import queue

log = logging.getLogger("codepilot.worker")


class _Heartbeat(threading.Thread):
    """Extends the job lease and watches the run's cancel flag."""

    def __init__(self, job_id: Any, run_id: Any, worker_id: str) -> None:
        super().__init__(daemon=True, name="heartbeat")
        self.job_id, self.run_id, self.worker_id = job_id, run_id, worker_id
        self.cancelled = threading.Event()
        self.lost_lease = threading.Event()
        self._stop = threading.Event()

    def run(self) -> None:
        interval = max(1.0, get_settings().job_lease_seconds / 3)
        last_beat = 0.0
        while not self._stop.wait(0.5):
            try:
                with session_scope() as db:
                    run = db.get(AnalysisRun, self.run_id)
                    if run is not None and run.cancel_requested_at is not None:
                        self.cancelled.set()
                    if time.monotonic() - last_beat >= interval:
                        if not queue.heartbeat(db, self.job_id, self.worker_id):
                            self.lost_lease.set()
                        last_beat = time.monotonic()
            except DBAPIError:
                log.warning("heartbeat could not reach the database")

    def stop(self) -> None:
        self._stop.set()


def _set_run(run_id: Any, **values: Any) -> None:
    with session_scope() as db:
        run = db.get(AnalysisRun, run_id, with_for_update=True)
        if run is None:
            return
        for k, v in values.items():
            setattr(run, k, v)


def process_one(worker_id: str, stop: threading.Event) -> bool:
    with session_scope() as db:
        job = queue.claim(db, worker_id)
        if job is None:
            return False
        job_id, attempt, payload = job.id, job.attempts, dict(job.payload)
        run_id = payload.get("run_id")
        run = db.get(AnalysisRun, run_id, with_for_update=True) if run_id else None
        if run is None:
            queue.fail_or_retry(db, job, "run not found", transient=False)
            return True
        if run.cancel_requested_at is not None or run.status == "cancelled":
            run.status = "cancelled"
            run.finished_at = run.finished_at or utcnow()
            queue.cancel(db, job)
            return True
        if attempt > job.max_attempts:
            # Reclaimed after repeated worker crashes: stop instead of looping forever.
            queue.fail_or_retry(db, job, "attempts exhausted after lost leases", transient=False)
            run.status = "failed"
            run.finished_at = utcnow()
            run.error_code = "attempts_exhausted"
            run.error_message = (
                f"The worker stopped responding during {attempt - 1} attempt(s). "
                "Retry the run; if it happens again, check the worker logs."
            )
            log.warning(
                "run failed: attempts exhausted", extra={"run_id": str(run_id), "attempts": attempt - 1}
            )
            return True
        run.status = "running"
        run.started_at = run.started_at or utcnow()
        run.error_code = run.error_message = None
    log.info("run started", extra={"run_id": str(run_id), "job_id": str(job_id), "attempt": attempt})

    hb = _Heartbeat(job_id, run_id, worker_id)
    hb.start()
    ctx = RunContext(
        run_id=run_id,
        attempt=attempt,
        is_cancelled=hb.cancelled.is_set,
        is_shutting_down=lambda: stop.is_set() or hb.lost_lease.is_set(),
    )
    started = time.monotonic()
    try:
        execute_run(ctx)
    except RunCancelled:
        _finish(job_id, run_id, "cancelled", None, None)
        log.info("run cancelled", extra={"run_id": str(run_id)})
    except WorkerShutdown:
        with session_scope() as db:
            j = db.get(Job, job_id)
            if j is not None:
                queue.release(db, j, "worker shutting down")
            run = db.get(AnalysisRun, run_id)
            if run is not None:
                run.status = "queued"
                run.error_message = "Interrupted by a worker restart; it will resume automatically."
        log.info("run released on shutdown", extra={"run_id": str(run_id)})
    except RunTimedOut:
        limit = get_settings().analysis_timeout_seconds
        _finish(job_id, run_id, "failed", "timeout", f"Analysis exceeded the {limit:.0f}s time limit.")
    except PipelineError as exc:
        with session_scope() as db:
            j = db.get(Job, job_id)
            assert j is not None
            delay = queue.fail_or_retry(db, j, f"{exc.code}: {exc}", exc.transient, exc.retry_after)
            run = db.get(AnalysisRun, run_id)
            assert run is not None
            if delay is not None:
                run.status = "queued"
                run.error_code = exc.code
                run.error_message = (
                    f"Attempt {attempt} of {j.max_attempts} failed: {exc}. Retrying in {delay:.0f}s."
                )
            else:
                run.status = "failed"
                run.finished_at = utcnow()
                run.error_code = exc.code
                suffix = f" (after {attempt} attempts)" if exc.transient else ""
                run.error_message = f"{exc}{suffix}"
        log.warning(
            "run attempt failed", extra={"run_id": str(run_id), "code": exc.code, "transient": exc.transient}
        )
    except Exception:
        log.exception("unexpected error in analysis run", extra={"run_id": str(run_id)})
        _finish(
            job_id,
            run_id,
            "failed",
            "internal_error",
            "Unexpected analysis error. The worker log has details.",
        )
    else:
        _finish(job_id, run_id, "completed", None, None)
        log.info(
            "run completed",
            extra={"run_id": str(run_id), "duration_ms": int((time.monotonic() - started) * 1000)},
        )
    finally:
        hb.stop()
    return True


def _finish(job_id: Any, run_id: Any, status: str, code: str | None, message: str | None) -> None:
    with session_scope() as db:
        j = db.get(Job, job_id)
        run = db.get(AnalysisRun, run_id)
        if j is not None:
            if status == "completed":
                queue.complete(db, j)
            elif status == "cancelled":
                queue.cancel(db, j)
            else:
                queue.fail_or_retry(db, j, message or status, transient=False)
        if run is not None:
            run.status = status
            run.finished_at = utcnow()
            run.error_code = code
            run.error_message = message


def main() -> None:
    configure_logging()
    settings = get_settings()
    settings.validate_for_startup()
    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    stop = threading.Event()

    def _handle(signum: int, _frame: object) -> None:
        log.info("shutdown requested", extra={"signal": signum})
        stop.set()

    signal.signal(signal.SIGINT, _handle)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle)
    waiter = JobWaiter()
    log.info("worker started", extra={"worker_id": worker_id})
    failures = 0
    while not stop.is_set():
        try:
            worked = process_one(worker_id, stop)
            failures = 0
        except DBAPIError as exc:
            # Database restarting, unreachable, or mid-migration (tables briefly missing).
            # Back off and keep the process alive; jobs are only claimed inside a transaction.
            failures += 1
            delay = min(30.0, 2.0 * failures)
            log.warning(
                "database error while claiming work; retrying",
                extra={
                    "error": type(exc.orig).__name__ if exc.orig else type(exc).__name__,
                    "retry_in_s": delay,
                },
            )
            stop.wait(delay)
            continue
        if not worked:
            waiter.wait(settings.worker_poll_seconds)
    log.info("worker stopped", extra={"worker_id": worker_id})


if __name__ == "__main__":
    main()
