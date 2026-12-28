"""Per-repository analysis configuration (validated, bounded) and analyzer versioning."""

from __future__ import annotations

import fnmatch
import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field, field_validator

from codepilot.analysis.rules import RULES, RULESET_VERSION

ANALYZER_VERSION = f"codepilot-analyzer/1.0.0 rules/{RULESET_VERSION}"


class AnalysisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disabled_rules: list[str] = Field(default_factory=list, max_length=len(RULES))
    complexity_threshold: int = Field(default=10, ge=5, le=50)
    exclude_paths: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("disabled_rules")
    @classmethod
    def _known_rules(cls, v: list[str]) -> list[str]:
        unknown = [r for r in v if r not in RULES]
        if unknown:
            raise ValueError(f"unknown rule ids: {', '.join(unknown)}")
        return sorted(set(v))

    @field_validator("exclude_paths")
    @classmethod
    def _globs(cls, v: list[str]) -> list[str]:
        out = []
        for g in v:
            g = g.strip()
            if not g or len(g) > 200 or ".." in g or g.startswith("/") or "\\" in g:
                raise ValueError(f"invalid exclude pattern: {g!r}")
            out.append(g)
        return sorted(set(out))

    def is_excluded(self, path: str) -> bool:
        return any(
            fnmatch.fnmatchcase(path, g) or fnmatch.fnmatchcase(path, g.rstrip("/") + "/*")
            for g in self.exclude_paths
        )

    def rule_enabled(self, rule_id: str) -> bool:
        return rule_id not in self.disabled_rules

    def digest(self) -> str:
        canonical = json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(f"{ANALYZER_VERSION}\n{canonical}".encode()).hexdigest()
