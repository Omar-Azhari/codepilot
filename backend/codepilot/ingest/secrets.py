"""Secret-looking literal detection and same-length masking.

Runs on raw text during ingestion, before anything is persisted, parsed or displayed.
Matches are replaced with `*` of identical length so line and column positions are
preserved for evidence links and AST parsing. Only an HMAC digest of each value is kept
(for stable finding identity); the value itself is discarded.

This is a pattern + entropy heuristic, not proof that a string is a live credential.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from codepilot.config import get_settings

# Provider formats with a recognisable shape. Kept deliberately small and documented.
PROVIDER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,255}\b")),
    ("github-fine-grained-token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,255}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,200}\b")),
    ("stripe-key", re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,200}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
]

# `<identifier containing a sensitive word> = | : "<literal>"`
_SENSITIVE_WORD = (
    r"(?:secret|token|passw(?:or)?d|passwd|api[_-]?key|apikey|private[_-]?key"
    r"|signing[_-]?key|credential|auth[_-]?key)"
)
ASSIGNMENT_PATTERN = re.compile(
    r"(?P<ident>(?<![\w$])[A-Za-z_$][\w$]*"
    + _SENSITIVE_WORD
    + r"[\w$]*|(?<![\w$])"
    + _SENSITIVE_WORD
    + r"[\w$]*)"
    r"[\"']?\s*(?::|=|:=|=>)\s*(?P<q>[\"'`])(?P<value>[^\"'`\r\n]{12,512})(?P=q)",
    re.IGNORECASE,
)

PLACEHOLDER_HINTS = (
    "example",
    "changeme",
    "change-me",
    "placeholder",
    "your_",
    "your-",
    "<",
    ">",
    "${",
    "{{",
    "xxxx",
    "dummy",
    "redacted",
    "****",
    "sample-",
    "todo",
    "replace",
)

MIN_ENTROPY_BITS_PER_CHAR = 3.5


@dataclass(frozen=True)
class SecretMatch:
    start: int  # character offsets into the text
    end: int
    line: int
    kind: str  # provider pattern name or "generic-assignment"
    identifier: str | None
    length: int
    digest: str  # HMAC-SHA256 of the value, hex, truncated
    entropy: float


def shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = Counter(value)
    n = len(value)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


@lru_cache
def _pepper() -> bytes:
    return hashlib.sha256(b"codepilot-secret-digest:" + get_settings().secret_key.encode()).digest()


def digest_value(value: str) -> str:
    return hmac.new(_pepper(), value.encode("utf-8"), hashlib.sha256).hexdigest()[:24]


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def _line_of(starts: list[int], offset: int) -> int:
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


def find_secrets(text: str) -> list[SecretMatch]:
    starts = _line_starts(text)
    found: dict[tuple[int, int], SecretMatch] = {}
    for kind, pattern in PROVIDER_PATTERNS:
        for m in pattern.finditer(text):
            value = m.group(0)
            found[(m.start(), m.end())] = SecretMatch(
                m.start(),
                m.end(),
                _line_of(starts, m.start()),
                kind,
                None,
                len(value),
                digest_value(value),
                shannon_entropy(value),
            )
    for m in ASSIGNMENT_PATTERN.finditer(text):
        value = m.group("value")
        lowered = value.lower()
        if any(hint in lowered for hint in PLACEHOLDER_HINTS):
            continue
        if " " in value.strip() and len(value.split()) > 2:
            continue  # prose, not a token
        entropy = shannon_entropy(value)
        if entropy < MIN_ENTROPY_BITS_PER_CHAR:
            continue
        s, e = m.start("value"), m.end("value")
        if any(s < fe and fs < e for (fs, fe) in found):
            continue  # already covered by a provider pattern
        found[(s, e)] = SecretMatch(
            s,
            e,
            _line_of(starts, s),
            "generic-assignment",
            m.group("ident"),
            len(value),
            digest_value(value),
            entropy,
        )
    return sorted(found.values(), key=lambda x: x.start)


def mask(text: str, matches: list[SecretMatch]) -> str:
    if not matches:
        return text
    out: list[str] = []
    cursor = 0
    for m in matches:
        if m.start < cursor:
            continue
        out.append(text[cursor : m.start])
        out.append("*" * (m.end - m.start))
        cursor = m.end
    out.append(text[cursor:])
    return "".join(out)


def scan_and_mask(text: str) -> tuple[str, list[SecretMatch]]:
    matches = find_secrets(text)
    return mask(text, matches), matches
