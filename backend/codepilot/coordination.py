"""Redis-backed coordination with safe local fallbacks.

Redis carries (a) worker wake-up notifications and (b) rate-limit counters. It never holds
state that matters for correctness: jobs live in PostgreSQL. If Redis is not configured or
is down, workers fall back to polling and rate limits fall back to a per-process counter
(which is weaker across multiple API processes; see docs/security.md).
"""

from __future__ import annotations

import logging
import threading
import time
from functools import lru_cache

import redis

from codepilot.config import get_settings

log = logging.getLogger("codepilot.coordination")
JOBS_CHANNEL = "codepilot:jobs"


@lru_cache
def _client() -> redis.Redis | None:
    url = get_settings().redis_url
    if not url:
        return None
    return redis.Redis.from_url(url, socket_timeout=1.0, socket_connect_timeout=1.0, health_check_interval=30)


def redis_client() -> redis.Redis | None:
    return _client()


def redis_status() -> str:
    client = _client()
    if client is None:
        return "not_configured"
    try:
        client.ping()
        return "ok"
    except redis.RedisError:
        return "unreachable"


def notify_jobs() -> None:
    client = _client()
    if client is None:
        return
    try:
        client.publish(JOBS_CHANNEL, "1")
    except redis.RedisError:
        log.warning("redis publish failed; workers will pick the job up by polling")


class JobWaiter:
    """Blocks until a wake-up arrives or the poll interval elapses."""

    def __init__(self) -> None:
        self._pubsub = None
        client = _client()
        if client is not None:
            try:
                self._pubsub = client.pubsub(ignore_subscribe_messages=True)
                self._pubsub.subscribe(JOBS_CHANNEL)
            except redis.RedisError:
                self._pubsub = None

    def wait(self, timeout: float) -> None:
        if self._pubsub is None:
            time.sleep(timeout)
            return
        try:
            self._pubsub.get_message(timeout=timeout)
        except redis.RedisError:
            self._pubsub = None
            time.sleep(timeout)


class _MemoryCounter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, tuple[int, float]] = {}

    def hit(self, key: str, window: int) -> int:
        now = time.time()
        with self._lock:
            count, expires = self._counts.get(key, (0, now + window))
            if now > expires:
                count, expires = 0, now + window
            count += 1
            self._counts[key] = (count, expires)
            if len(self._counts) > 50_000:
                self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            return count

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()


_memory = _MemoryCounter()


def rate_limit_hit(bucket: str, identity: str, limit: int, window: int = 60) -> tuple[bool, int]:
    """Fixed-window counter. Returns (allowed, retry_after_seconds)."""
    slot = int(time.time() // window)
    key = f"codepilot:rl:{bucket}:{identity}:{slot}"
    retry_after = window - int(time.time() % window)
    client = _client()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(key)
            pipe.expire(key, window + 1)
            count = int(pipe.execute()[0])
            return count <= limit, retry_after
        except redis.RedisError:
            log.warning("redis rate limiter unavailable; using in-process counter")
    count = _memory.hit(key, window)
    return count <= limit, retry_after


def reset_memory_limits() -> None:
    _memory.reset()
