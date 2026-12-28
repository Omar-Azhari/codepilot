"""Build the provider for a repository row."""

from __future__ import annotations

from sqlalchemy.orm import Session

from codepilot.config import get_settings
from codepilot.ingest.providers.base import ProviderAuthError, SnapshotProvider
from codepilot.ingest.providers.fixture import FixtureProvider
from codepilot.ingest.providers.github import GitHubProvider
from codepilot.models import Credential, Repository
from codepilot.security import crypto


def provider_for(db: Session, repo: Repository, attempt: int = 1) -> SnapshotProvider:
    settings = get_settings()
    if repo.provider == "fixture":
        fault = None
        if (
            settings.env == "test"
            and settings.fault_injection == "provider_unavailable_once"
            and attempt == 1
        ):
            fault = "provider_unavailable"
        return FixtureProvider(repo.provider_ref, fault=fault)
    if repo.provider == "github":
        token = settings.github_token
        if repo.credential_id:
            cred = db.get(Credential, repo.credential_id)
            if cred is None or cred.workspace_id != repo.workspace_id:
                raise ProviderAuthError("The credential linked to this repository is missing.")
            try:
                token = crypto.decrypt(cred.ciphertext)
            except ValueError as exc:
                raise ProviderAuthError(str(exc)) from exc
        return GitHubProvider(repo.provider_ref, token, api_url=settings.github_api_url)
    raise ProviderAuthError(f"unknown provider {repo.provider}")
