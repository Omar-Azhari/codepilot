"""Run lifecycle: cancel, transient failure with retry, timeout and manual retry."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import update

from codepilot.config import get_settings
from codepilot.db import session_scope
from codepilot.models import Job, utcnow

from .conftest import drain_worker, repo_id

pytestmark = pytest.mark.db


def _with_env(**values: str):
    class _Env:
        def __enter__(self):
            self.old = {k: os.environ.get(k) for k in values}
            os.environ.update(values)
            get_settings.cache_clear()

        def __exit__(self, *exc):
            for k, v in self.old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            get_settings.cache_clear()

    return _Env()


def _make_jobs_available_now() -> None:
    with session_scope() as db:
        db.execute(update(Job).where(Job.status == "queued").values(available_at=utcnow()))


def test_cancel_queued_run(login) -> None:
    m = login("maintainer")
    rid = repo_id()
    run = m.post(f"/api/repositories/{rid}/runs", json={"pull_number": 44}).json()["run"]
    r = m.post(f"/api/runs/{run['id']}/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    drain_worker()
    assert m.get(f"/api/runs/{run['id']}").json()["status"] == "cancelled"


def test_transient_provider_failure_is_retried(login) -> None:
    m = login("maintainer")
    rid = repo_id()
    with _with_env(CODEPILOT_FAULT_INJECTION="provider_unavailable_once"):
        run = m.post(f"/api/repositories/{rid}/runs", json={"pull_number": 41}).json()["run"]
        drain_worker()
        mid = m.get(f"/api/runs/{run['id']}").json()
        assert mid["status"] == "queued"
        assert mid["error_code"] == "provider_unavailable"
        assert "Retrying" in mid["error_message"]
        _make_jobs_available_now()
        drain_worker()
    done = m.get(f"/api/runs/{run['id']}").json()
    assert done["status"] == "completed", done
    assert [a["outcome"] for a in done["attempts"]] == ["retry", "succeeded"]


def test_timeout_then_manual_retry(login) -> None:
    m = login("maintainer")
    rid = repo_id()
    with _with_env(CODEPILOT_ANALYSIS_TIMEOUT_SECONDS="0.001"):
        run = m.post(f"/api/repositories/{rid}/runs", json={"commit": "main"}).json()["run"]
        drain_worker()
    failed = m.get(f"/api/runs/{run['id']}").json()
    assert failed["status"] == "failed"
    assert failed["error_code"] == "timeout"
    r = m.post(f"/api/runs/{run['id']}/retry")
    assert r.status_code == 202, r.text
    retried = r.json()["run"]
    assert retried["retried_from_id"] == run["id"]
    drain_worker()
    assert m.get(f"/api/runs/{retried['id']}").json()["status"] == "completed"


def test_cannot_retry_a_completed_run(login) -> None:
    m = login("maintainer")
    rid = repo_id()
    first = m.get(f"/api/repositories/{rid}/runs", params={"status": "completed"}).json()["items"][0]
    r = m.post(f"/api/runs/{first['id']}/retry")
    assert r.status_code == 409
    assert r.json()["error"]["code"]
