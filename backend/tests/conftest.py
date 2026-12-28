"""Shared test configuration.

Settings are pinned before any CodePilot module reads them: env=test, no Redis (the
in-process rate limiter and DB polling are used), and a dedicated test database that is
dropped and recreated by the integration fixtures. Unit tests never connect to it.
"""

from __future__ import annotations

import os

from sqlalchemy.engine import make_url

_base = os.environ.get(
    "CODEPILOT_DATABASE_URL", "postgresql+psycopg://codepilot:codepilot@127.0.0.1:55442/codepilot"
)
_default_test = make_url(_base).set(database="codepilot_test").render_as_string(hide_password=False)

os.environ["CODEPILOT_ENV"] = "test"
os.environ["CODEPILOT_DATABASE_URL"] = os.environ.get("CODEPILOT_TEST_DATABASE_URL", _default_test)
os.environ.pop("CODEPILOT_REDIS_URL", None)
os.environ.setdefault("CODEPILOT_SECRET_KEY", "test-only-secret-key-0123456789abcdef-0123456789")
os.environ.setdefault("CODEPILOT_GITHUB_WEBHOOK_SECRET", "test-webhook-secret")
os.environ["CODEPILOT_LLM_PROVIDER"] = "none"
