"""Advisory lookup adapters.

Without a configured, reachable source the answer is always `unknown`. CodePilot never
reports a dependency as safe; `none_reported` means "the named source returned no
advisory for this exact version at the recorded time".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from codepilot.models import AdvisorySnapshot

CACHE_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class AdvisoryResult:
    status: str  # unknown | none_reported | affected
    ids: tuple[str, ...]
    source: str | None
    fetched_at: datetime | None
    note: str | None


class AdvisoryProvider(Protocol):
    name: str

    def lookup(
        self, db: Session, packages: list[tuple[str, str]]
    ) -> dict[tuple[str, str], AdvisoryResult]: ...


class NoAdvisorySource:
    name = "none"

    def lookup(self, db: Session, packages: list[tuple[str, str]]) -> dict[tuple[str, str], AdvisoryResult]:
        note = "No advisory source configured. Status is unknown, not safe."
        return {p: AdvisoryResult("unknown", (), None, None, note) for p in packages}


class OsvAdvisorySource:
    """Queries the public OSV API (POST /v1/querybatch) and caches answers for 24 hours."""

    name = "osv"

    def __init__(
        self, api_url: str = "https://api.osv.dev", transport: httpx.BaseTransport | None = None
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.transport = transport

    def lookup(self, db: Session, packages: list[tuple[str, str]]) -> dict[tuple[str, str], AdvisoryResult]:
        out: dict[tuple[str, str], AdvisoryResult] = {}
        now = datetime.now(UTC)
        missing: list[tuple[str, str]] = []
        for name, version in packages:
            cached = db.scalar(
                select(AdvisorySnapshot).where(
                    AdvisorySnapshot.source == self.name,
                    AdvisorySnapshot.ecosystem == "npm",
                    AdvisorySnapshot.package == name,
                    AdvisorySnapshot.version == version,
                )
            )
            if cached and now - cached.fetched_at < CACHE_TTL:
                ids = tuple(cached.advisory_ids)
                out[(name, version)] = AdvisoryResult(
                    "affected" if ids else "none_reported", ids, "osv (cached)", cached.fetched_at, None
                )
            else:
                missing.append((name, version))
        if not missing:
            return out
        try:
            with httpx.Client(timeout=10.0, transport=self.transport) as client:
                resp = client.post(
                    f"{self.api_url}/v1/querybatch",
                    json={
                        "queries": [
                            {"package": {"name": n, "ecosystem": "npm"}, "version": v} for n, v in missing
                        ]
                    },
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
        except (httpx.HTTPError, ValueError) as exc:
            note = f"OSV lookup failed ({type(exc).__name__}); status unknown."
            for p in missing:
                out[p] = AdvisoryResult("unknown", (), "osv", None, note)
            return out
        for (name, version), res in zip(missing, results, strict=False):
            ids = tuple(sorted(v["id"] for v in (res or {}).get("vulns", []) if "id" in v))
            existing = db.scalar(
                select(AdvisorySnapshot).where(
                    AdvisorySnapshot.source == self.name,
                    AdvisorySnapshot.ecosystem == "npm",
                    AdvisorySnapshot.package == name,
                    AdvisorySnapshot.version == version,
                )
            )
            if existing:
                existing.advisory_ids = list(ids)
                existing.fetched_at = now
            else:
                db.add(
                    AdvisorySnapshot(
                        source=self.name,
                        ecosystem="npm",
                        package=name,
                        version=version,
                        advisory_ids=list(ids),
                        fetched_at=now,
                    )
                )
            out[(name, version)] = AdvisoryResult(
                "affected" if ids else "none_reported", ids, "osv", now, None
            )
        for p in missing:
            out.setdefault(
                p, AdvisoryResult("unknown", (), "osv", None, "OSV returned no result for this query.")
            )
        return out


def provider_for(source: str, api_url: str) -> AdvisoryProvider:
    if source == "osv":
        return OsvAdvisorySource(api_url)
    return NoAdvisorySource()
