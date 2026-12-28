"""Synthetic demo data. Every organisation, person and repository here is fictional.

Accounts (password: CODEPILOT_DEMO_PASSWORD, default "codepilot-demo"):

  maya.chen@quayside.test     owner       Quayside Logistics
  devon.price@quayside.test   maintainer  Quayside Logistics
  ines.duarte@quayside.test   reviewer    Quayside Logistics
  theo.walsh@quayside.test    viewer      Quayside Logistics
  kofi.mensah@northwind.test  owner       Northwind Labs (separate tenant)
"""

from __future__ import annotations

import os
import threading

from sqlalchemy import func, select

from codepilot.config import get_settings
from codepilot.db import session_scope
from codepilot.models import Membership, Repository, User, Workspace
from codepilot.security.passwords import hash_password
from codepilot.services.repositories import sync_repository
from codepilot.services.runs import request_run

DEMO_USERS = [
    ("maya.chen@quayside.test", "Maya Chen", "quayside", "owner"),
    ("devon.price@quayside.test", "Devon Price", "quayside", "maintainer"),
    ("ines.duarte@quayside.test", "Inès Duarte", "quayside", "reviewer"),
    ("theo.walsh@quayside.test", "Theo Walsh", "quayside", "viewer"),
    ("kofi.mensah@northwind.test", "Kofi Mensah", "northwind", "owner"),
]
WORKSPACES = [
    ("quayside", "Quayside Logistics", [("quayside-dock", "quayside-dock")]),
    ("northwind", "Northwind Labs", [("invoice-portal", "invoice-portal")]),
]


def demo_password() -> str:
    return os.environ.get("CODEPILOT_DEMO_PASSWORD", "codepilot-demo")


def seed_demo(only_if_empty: bool = False) -> bool:
    settings = get_settings()
    if settings.is_production and not settings.demo_mode:
        raise SystemExit("refusing to seed demo accounts in production without CODEPILOT_DEMO_MODE=true")
    with session_scope() as db:
        if only_if_empty and db.scalar(select(func.count(User.id))):
            return False
        pw = hash_password(demo_password())
        workspaces: dict[str, Workspace] = {}
        for slug, name, _repos in WORKSPACES:
            ws = Workspace(
                slug=slug,
                name=name,
                synthetic=True,
                settings={"advisory_lookup": False},
            )
            db.add(ws)
            workspaces[slug] = ws
        db.flush()
        for email, display, ws_slug, role in DEMO_USERS:
            user = User(email=email, display_name=display, password_hash=pw)
            db.add(user)
            db.flush()
            db.add(Membership(workspace_id=workspaces[ws_slug].id, user_id=user.id, role=role))
        for slug, _name, repos in WORKSPACES:
            for repo_name, fixture_key in repos:
                repo = Repository(
                    workspace_id=workspaces[slug].id,
                    provider="fixture",
                    provider_ref=fixture_key,
                    name=repo_name,
                    synthetic=True,
                    settings={"analysis": {}},
                )
                db.add(repo)
                db.flush()
                sync_repository(db, repo)

    # Historical analysis so the workbench has something to show before the demo starts:
    # main at its first commit, and the large mechanical PR (#42).
    from codepilot.ingest.providers.fixture import FixtureProvider

    quayside = FixtureProvider("quayside-dock")
    first_commit = quayside.resolve("c1").sha
    northwind = FixtureProvider("invoice-portal")
    _run_inline("quayside-dock", commit=first_commit, pull=None)
    _run_inline("quayside-dock", commit=None, pull=42)
    _run_inline("invoice-portal", commit=northwind.resolve("main").sha, pull=None)
    return True


def _run_inline(repo_name: str, commit: str | None, pull: int | None) -> None:
    from codepilot.worker.main import process_one

    with session_scope() as db:
        repo = db.scalars(select(Repository).where(Repository.name == repo_name)).one()
        request_run(db, repo, commit=commit, pull_number=pull, actor=None, trigger="seed")
    process_one("seed-inline", threading.Event())
