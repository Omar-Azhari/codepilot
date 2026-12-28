"""Integration fixtures: a real PostgreSQL database, migrations, the demo seed and the worker."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.db


def _reachable(url: str) -> str | None:
    import psycopg

    u = make_url(url)
    try:
        with psycopg.connect(
            f"host={u.host} port={u.port or 5432} user={u.username} password={u.password} dbname=postgres",
            connect_timeout=3,
        ):
            return None
    except psycopg.Error as exc:
        return str(exc).splitlines()[0]


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    url = os.environ["CODEPILOT_DATABASE_URL"]
    if make_url(url).database in ("codepilot", None):
        pytest.exit("refusing to run integration tests against the application database", returncode=2)
    problem = _reachable(url)
    if problem:
        pytest.skip(f"PostgreSQL not reachable for integration tests: {problem}")
    from codepilot.cli import cmd_ensure_databases

    cmd_ensure_databases([make_url(url).database])
    yield url


def reset_and_seed() -> None:
    from codepilot.cli import cmd_migrate
    from codepilot.config import get_settings
    from codepilot.coordination import reset_memory_limits
    from codepilot.db import get_engine
    from codepilot.seed import seed_demo

    get_settings.cache_clear()
    with get_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    cmd_migrate()
    seed_demo()
    reset_memory_limits()


@pytest.fixture(scope="module")
def seeded(database: str) -> None:
    reset_and_seed()


@pytest.fixture
def app(seeded: None) -> Any:
    from codepilot.api.app import create_app
    from codepilot.coordination import reset_memory_limits

    reset_memory_limits()
    return create_app()


@pytest.fixture
def anon(app: Any) -> Iterator[TestClient]:
    with TestClient(app, base_url="https://testserver") as client:
        yield client


class Api:
    """A logged-in client (own cookie jar) that sends the CSRF header on writes."""

    def __init__(self, app: Any, email: str) -> None:
        self.client = TestClient(app, base_url="https://testserver")
        r = self.client.post("/api/auth/login", json={"email": email, "password": "codepilot-demo"})
        assert r.status_code == 200, r.text
        self.me = r.json()
        self.csrf = self.me["csrf_token"]

    def get(self, path: str, **kw: Any):
        return self.client.get(path, **kw)

    def post(self, path: str, json: Any = None, csrf: bool = True, **kw: Any):
        headers = {"X-CSRF-Token": self.csrf} if csrf else {}
        return self.client.post(path, json=json, headers=headers, **kw)

    def patch(self, path: str, json: Any = None, **kw: Any):
        return self.client.patch(path, json=json, headers={"X-CSRF-Token": self.csrf}, **kw)


EMAILS = {
    "owner": "maya.chen@quayside.test",
    "maintainer": "devon.price@quayside.test",
    "reviewer": "ines.duarte@quayside.test",
    "viewer": "theo.walsh@quayside.test",
    "other": "kofi.mensah@northwind.test",
}


@pytest.fixture
def login(app: Any):
    clients: list[Api] = []

    def _login(who: str) -> Api:
        api = Api(app, EMAILS[who])
        clients.append(api)
        return api

    yield _login
    for c in clients:
        c.client.close()


def drain_worker() -> int:
    """Process queued jobs inline until none are available now."""
    from codepilot.worker.main import process_one

    n = 0
    while process_one("pytest", threading.Event()):
        n += 1
    return n


def repo_id(name: str = "quayside-dock") -> str:
    from sqlalchemy import select

    from codepilot.db import session_scope
    from codepilot.models import Repository

    with session_scope() as db:
        return str(db.scalars(select(Repository.id).where(Repository.name == name)).one())
