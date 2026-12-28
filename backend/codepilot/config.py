"""Runtime configuration. Every value comes from the environment (see `.env.example`)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CODEPILOT_", env_file=None, extra="ignore")

    env: str = Field(default="development", description="development | test | production")
    database_url: str = "postgresql+psycopg://codepilot:codepilot@127.0.0.1:55442/codepilot"
    redis_url: str | None = None  # unset: in-process rate limiter + DB polling for wake-ups

    # Used to derive the credential-encryption key and the secret-fingerprint pepper.
    # The development default is refused when env=production.
    secret_key: str = "dev-only-secret-key-change-me-0123456789abcdef"  # noqa: S105 - refused in production

    # Demo mode exposes fixture repositories and demo accounts.
    demo_mode: bool = True
    fixtures_dir: Path = REPO_ROOT / "fixtures" / "repos"

    # Parser subprocess
    node_binary: str = "node"
    parser_dir: Path = REPO_ROOT / "parser"
    parser_timeout_seconds: float = 30.0
    parser_heap_mb: int = 256
    parser_batch_files: int = 150

    # Ingestion bounds (hard ceilings; per-repository settings may only lower them)
    max_file_bytes: int = 200 * 1024
    max_files: int = 2_000
    max_total_bytes: int = 20 * 1024 * 1024
    max_diff_files: int = 300
    max_diff_rows_per_file: int = 1_200
    max_diff_rows_total: int = 20_000
    analysis_timeout_seconds: float = 120.0

    # Worker
    worker_poll_seconds: float = 1.0
    job_lease_seconds: float = 60.0
    job_max_attempts: int = 3
    job_backoff_base_seconds: float = 2.0

    # HTTP
    session_ttl_hours: int = 12
    cookie_secure: bool = False
    max_request_bytes: int = 64 * 1024
    cors_origins: list[str] = []
    login_rate_per_minute: int = 8
    write_rate_per_minute: int = 60
    run_rate_per_minute: int = 12

    # Integrations (all optional; absent means "not configured", never "safe")
    github_api_url: str = "https://api.github.com"
    github_token: str | None = None
    github_webhook_secret: str | None = None
    advisory_source: str = "none"  # none | osv
    osv_api_url: str = "https://api.osv.dev"

    # Retention
    retention_runs_per_repository: int = 25

    # Test-only fault injection, ignored unless env == test
    fault_injection: str | None = None

    @field_validator("env")
    @classmethod
    def _env(cls, v: str) -> str:
        if v not in {"development", "test", "production"}:
            raise ValueError("CODEPILOT_ENV must be development, test or production")
        return v

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def validate_for_startup(self) -> None:
        if self.is_production:
            if self.secret_key.startswith("dev-only"):
                raise RuntimeError("CODEPILOT_SECRET_KEY must be set in production")
            if not self.cookie_secure:
                raise RuntimeError("CODEPILOT_COOKIE_SECURE must be true in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
