from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import redis
from django.conf import settings
from django.core.cache import cache

from .base import ProviderTimeoutError, RateLimitError

logger = logging.getLogger(__name__)

_LOCAL_LOCK = threading.Lock()
_ORS_HTTP_SEMAPHORE = threading.BoundedSemaphore(3)
_LOCAL_WINDOWS: dict[str, deque[float]] = {
    "directions": deque(),
    "geocode": deque(),
}
_LOCAL_COOLDOWNS: dict[str, float] = {}


@contextmanager
def acquire_ors_concurrency_slot() -> Iterator[None]:
    """Limit concurrent outgoing ORS HTTP calls across threads to 3."""
    _ORS_HTTP_SEMAPHORE.acquire()
    try:
        yield
    finally:
        _ORS_HTTP_SEMAPHORE.release()

_REDIS_LOCK = threading.Lock()
_REDIS_POOL_URL: str | None = None
_REDIS_CLIENT: redis.Redis | None = None

_INCR_WITH_EXPIRE_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return current
"""

_RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


@dataclass(frozen=True, slots=True)
class RateLimitCheckResult:
    allowed: bool
    mode: str  # "redis_global" | "process_local_not_global" | "redis_error_fallback"
    redis_limiter_status: str  # "redis_global" | "process_local_not_global" | "redis_error"
    redis_cooldown_status: str  # "active" | "inactive" | "unavailable"
    current_count: int
    limit: int
    retry_after_seconds: int = 0
    error_category: str = ""
    rate_limit_source: str = "NONE"


def emit_ors_failure_diagnostic(
    *,
    request_id: str,
    endpoint: str,
    variant: str,
    http_status: int | None,
    reached_heigit: bool,
    rate_limit_source: str,
    redis_limiter_status: str,
    redis_cooldown_status: str,
    app_request_count: int | None,
    retry_after: int | None,
    rate_limit_limit: int | None,
    rate_limit_remaining: int | None,
    rate_limit_reset: int | None,
    attempt: int,
    exception_class: str,
    duration_ms: float,
    error_category: str,
) -> None:
    """Emit a structured diagnostic log for failed ORS requests (never logs keys/secrets)."""
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "request_id": request_id,
        "endpoint": endpoint,
        "variant": variant,
        "http_status": http_status,
        "reached_heigit": reached_heigit,
        "rate_limit_source": rate_limit_source,
        "redis_limiter_status": redis_limiter_status,
        "redis_cooldown_status": redis_cooldown_status,
        "app_request_count": app_request_count,
        "retry_after": retry_after,
        "x_ratelimit_limit": rate_limit_limit,
        "x_ratelimit_remaining": rate_limit_remaining,
        "x_ratelimit_reset": rate_limit_reset,
        "attempt": attempt,
        "exception_class": exception_class,
        "duration_ms": round(float(duration_ms), 2),
        "error_category": error_category,
    }
    logger.warning("ORS_DIAGNOSTIC %s", json.dumps(payload, sort_keys=True))


def get_redis_client() -> redis.Redis | None:
    """Return a shared Redis client when REDIS_URL is configured and reachable."""
    global _REDIS_POOL_URL, _REDIS_CLIENT

    url = getattr(settings, "REDIS_URL", "") or ""
    if not url or getattr(settings, "IS_TESTING", False):
        return None

    with _REDIS_LOCK:
        if _REDIS_CLIENT is None or _REDIS_POOL_URL != url:
            try:
                _REDIS_CLIENT = redis.from_url(
                    url,
                    socket_connect_timeout=2.0,
                    socket_timeout=2.0,
                    decode_responses=True,
                )
                _REDIS_POOL_URL = url
            except Exception as exc:  # noqa: BLE001
                logger.warning("Redis client initialization failed: %s", type(exc).__name__)
                _REDIS_CLIENT = None
                return None
        return _REDIS_CLIENT


def _rpm_for_endpoint(endpoint: str) -> int:
    if endpoint == "directions":
        return int(getattr(settings, "ORS_DIRECTIONS_RPM", 35))
    return int(getattr(settings, "ORS_GEOCODE_RPM", 90))


def check_and_consume_ors_rate_limit(
    endpoint: str,
    *,
    redis_client: Any | None = None,
    now_ts: float | None = None,
) -> RateLimitCheckResult:
    """Enforce per-endpoint ORS RPM limits globally via Redis when available.

    Explicitly separates REDIS_COOLDOWN, REDIS_RATE_LIMIT, and APP_RATE_LIMIT.
    """
    limit = _rpm_for_endpoint(endpoint)
    now = time.time() if now_ts is None else now_ts
    client = redis_client if redis_client is not None else get_redis_client()
    had_redis_error = False

    if client is not None:
        try:
            cooldown_key = f"ors:cooldown:{endpoint}"
            cd_val = client.get(cooldown_key)
            cd_active = False
            if cd_val is not None:
                try:
                    cd_until = min(float(cd_val), now + 60.0)
                    if cd_until > now:
                        cd_active = True
                        wait_s = max(1, min(60, int(cd_until - now + 0.999)))
                        return RateLimitCheckResult(
                            allowed=False,
                            mode="redis_global",
                            redis_limiter_status="redis_global",
                            redis_cooldown_status="active",
                            current_count=limit,
                            limit=limit,
                            retry_after_seconds=wait_s,
                            error_category="REDIS_COOLDOWN",
                            rate_limit_source="REDIS_COOLDOWN",
                        )
                except (TypeError, ValueError):
                    pass

            minute_bucket = int(now // 60)
            bucket_key = f"ors:rl:{endpoint}:{minute_bucket}"
            count = int(client.eval(_INCR_WITH_EXPIRE_LUA, 1, bucket_key, 90))
            if count > limit:
                retry_s = max(1, 60 - int(now % 60))
                return RateLimitCheckResult(
                    allowed=False,
                    mode="redis_global",
                    redis_limiter_status="redis_global",
                    redis_cooldown_status="active" if cd_active else "inactive",
                    current_count=count,
                    limit=limit,
                    retry_after_seconds=retry_s,
                    error_category="REDIS_RATE_LIMIT",
                    rate_limit_source="REDIS_RATE_LIMIT",
                )
            return RateLimitCheckResult(
                allowed=True,
                mode="redis_global",
                redis_limiter_status="redis_global",
                redis_cooldown_status="inactive",
                current_count=count,
                limit=limit,
            )
        except Exception as exc:  # noqa: BLE001
            had_redis_error = True
            logger.warning(
                "Redis rate limit check failed (%s); falling back to process-local guard.",
                type(exc).__name__,
            )

    limiter_status = "redis_error" if had_redis_error else "process_local_not_global"
    cutoff = now - 60.0
    with _LOCAL_LOCK:
        cd_until = min(_LOCAL_COOLDOWNS.get(endpoint, 0.0), now + 60.0)
        if cd_until > now:
            return RateLimitCheckResult(
                allowed=False,
                mode="process_local_not_global",
                redis_limiter_status=limiter_status,
                redis_cooldown_status="unavailable",
                current_count=len(_LOCAL_WINDOWS.get(endpoint, ())),
                limit=limit,
                retry_after_seconds=max(1, min(60, int(cd_until - now + 0.999))),
                error_category="APP_RATE_LIMIT",
                rate_limit_source="APP_RATE_LIMIT",
            )
        window = _LOCAL_WINDOWS.setdefault(endpoint, deque())
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= limit:
            oldest = window[0]
            retry_s = max(1, int((oldest + 60.0) - now + 0.999))
            return RateLimitCheckResult(
                allowed=False,
                mode="process_local_not_global",
                redis_limiter_status=limiter_status,
                redis_cooldown_status="unavailable",
                current_count=len(window),
                limit=limit,
                retry_after_seconds=retry_s,
                error_category="APP_RATE_LIMIT",
                rate_limit_source="APP_RATE_LIMIT",
            )
        window.append(now)
        return RateLimitCheckResult(
            allowed=True,
            mode="process_local_not_global",
            redis_limiter_status=limiter_status,
            redis_cooldown_status="unavailable",
            current_count=len(window),
            limit=limit,
        )


def acquire_ors_rate_limit_or_raise(
    endpoint: str,
    *,
    redis_client: Any | None = None,
    now_ts: float | None = None,
) -> RateLimitCheckResult:
    result = check_and_consume_ors_rate_limit(
        endpoint, redis_client=redis_client, now_ts=now_ts
    )
    if not result.allowed:
        label = "Directions" if endpoint == "directions" else "Geocoding"
        if result.error_category == "REDIS_COOLDOWN":
            msg = (
                f"ORS {label} cooldown active across workers after upstream 429; "
                f"try again in {result.retry_after_seconds} s."
            )
        else:
            msg = (
                f"Application ORS {label} rate limit ({result.limit}/min) "
                f"reached ({result.error_category}). Try again in {result.retry_after_seconds} s."
            )
        raise RateLimitError(
            msg,
            status_code=429,
            provider_label="OpenRouteService",
            retry_after_seconds=result.retry_after_seconds,
            error_category=result.error_category or "APP_RATE_LIMIT",
            rate_limit_source=result.rate_limit_source or "APP_RATE_LIMIT",
            reached_heigit=False,
        )
    return result


def set_ors_cooldown(
    endpoint: str,
    seconds: float,
    *,
    redis_client: Any | None = None,
    now_ts: float | None = None,
) -> None:
    """Propagate an upstream 429 cooldown across workers when Redis is available (max 60s)."""
    bounded = max(1.0, min(60.0, float(seconds)))
    now = time.time() if now_ts is None else now_ts
    until = now + bounded

    client = redis_client if redis_client is not None else get_redis_client()
    if client is not None:
        try:
            client.set(f"ors:cooldown:{endpoint}", f"{until:.3f}", ex=min(60, int(bounded)))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis cooldown write failed: %s", type(exc).__name__)

    with _LOCAL_LOCK:
        _LOCAL_COOLDOWNS[endpoint] = min(now + 60.0, max(_LOCAL_COOLDOWNS.get(endpoint, 0.0), until))


def clear_ors_cooldowns(*, redis_client: Any | None = None) -> dict[str, Any]:
    """Clear stored ORS cooldowns in-memory and in Redis (never waits on stale blocks)."""
    with _LOCAL_LOCK:
        cleared_local = len(_LOCAL_COOLDOWNS)
        _LOCAL_COOLDOWNS.clear()

    cleared_redis = 0
    client = redis_client if redis_client is not None else get_redis_client()
    if client is not None:
        for ep in ("directions", "geocode"):
            try:
                deleted = client.delete(f"ors:cooldown:{ep}")
                cleared_redis += int(deleted or 0)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Redis cooldown clear failed for %s: %s", ep, type(exc).__name__)

    return {"cleared_local": cleared_local, "cleared_redis": cleared_redis}


def get_rate_limit_status() -> dict[str, Any]:
    """Return current minute counters, cooldown state, and whether Redis global limiting is active."""
    url = getattr(settings, "REDIS_URL", "") or ""
    now = time.time()
    minute_bucket = int(now // 60)
    client = get_redis_client()
    if client is not None:
        try:
            dir_count = int(client.get(f"ors:rl:directions:{minute_bucket}") or 0)
            geo_count = int(client.get(f"ors:rl:geocode:{minute_bucket}") or 0)
            cd_dir = client.get("ors:cooldown:directions")
            cd_active = bool(cd_dir and float(cd_dir) > now)
            return {
                "redis_configured": bool(url),
                "redis_healthy": True,
                "global_rate_limit_enforced": True,
                "mode": "redis_global",
                "redis_cooldown_status": "active" if cd_active else "inactive",
                "current_minute_directions_count": dir_count,
                "current_minute_geocode_count": geo_count,
            }
        except Exception:  # noqa: BLE001
            pass

    cutoff = now - 60.0
    with _LOCAL_LOCK:
        dir_win = _LOCAL_WINDOWS.get("directions", deque())
        geo_win = _LOCAL_WINDOWS.get("geocode", deque())
        dir_count = sum(1 for ts in dir_win if ts > cutoff)
        geo_count = sum(1 for ts in geo_win if ts > cutoff)

    return {
        "redis_configured": bool(url),
        "redis_healthy": False if url else None,
        "global_rate_limit_enforced": False,
        "mode": "process_local_not_global",
        "redis_cooldown_status": "unavailable",
        "current_minute_directions_count": dir_count,
        "current_minute_geocode_count": geo_count,
    }


def reset_local_rate_limits() -> None:
    """Test helper to clear process-local sliding windows and cooldowns."""
    with _LOCAL_LOCK:
        for dq in _LOCAL_WINDOWS.values():
            dq.clear()
        _LOCAL_COOLDOWNS.clear()


class _InFlightSlot:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.has_value = False
        self.value: Any = None
        self.error: BaseException | None = None


_SINGLEFLIGHT_MUTEX = threading.Lock()
_INFLIGHT: dict[str, _InFlightSlot] = {}


@contextmanager
def _redis_distributed_lock(
    lock_key: str,
    *,
    ttl_seconds: int,
    wait_seconds: float,
    poll_cache_fn: Callable[[], Any | None],
    redis_client: Any | None = None,
) -> Iterator[tuple[bool, Any | None, bool]]:
    """Acquire a Redis NX lock, or wait safely for the holder to populate cache.

    Yields (have_lock, cached_value, timed_out).
    """
    client = redis_client if redis_client is not None else get_redis_client()
    if client is None:
        yield (True, None, False)
        return

    token = uuid.uuid4().hex
    acquired = False
    try:
        try:
            acquired = bool(client.set(lock_key, token, nx=True, ex=ttl_seconds))
        except Exception:  # noqa: BLE001
            yield (True, None, False)
            return

        if acquired:
            yield (True, None, False)
            return

        deadline = time.monotonic() + wait_seconds
        sleep_s = 0.15
        while time.monotonic() < deadline:
            cached = poll_cache_fn()
            if cached is not None:
                yield (False, cached, False)
                return
            try:
                if not client.exists(lock_key):
                    acquired = bool(client.set(lock_key, token, nx=True, ex=ttl_seconds))
                    if acquired:
                        yield (True, None, False)
                        return
            except Exception:  # noqa: BLE001
                yield (True, None, False)
                return
            time.sleep(min(sleep_s, max(0.05, deadline - time.monotonic())))
            sleep_s = min(0.5, sleep_s * 1.4)

        cached = poll_cache_fn()
        if cached is not None:
            yield (False, cached, False)
            return
        yield (False, None, True)
    finally:
        if acquired and client is not None:
            try:
                client.eval(_RELEASE_LOCK_LUA, 1, lock_key, token)
            except Exception:  # noqa: BLE001
                pass


def execute_singleflight(
    key: str,
    compute_fn: Callable[[], Any],
    *,
    cache_lookup_fn: Callable[[], Any | None] | None = None,
    use_redis_lock: bool = True,
    redis_client: Any | None = None,
    telemetry_endpoint: str = "directions",
    url_path: str = "",
) -> tuple[Any, bool]:
    """Coalesce concurrent identical calls in-process and across workers via Redis.

    Bounded wait guarantees SINGLEFLIGHT_TIMEOUT on stale locks instead of hanging.
    """
    poll_fn = cache_lookup_fn or (lambda: cache.get(key))
    wait_budget = float(getattr(settings, "ORS_SINGLEFLIGHT_WAIT_SECONDS", 25.0))
    deadline = time.monotonic() + wait_budget
    request_id = uuid.uuid4().hex[:12]

    while True:
        with _SINGLEFLIGHT_MUTEX:
            existing = _INFLIGHT.get(key)
            if existing is None:
                slot = _InFlightSlot()
                _INFLIGHT[key] = slot
                is_leader = True
            else:
                slot = existing
                is_leader = False

        if not is_leader:
            rem = deadline - time.monotonic()
            signaled = slot.event.wait(timeout=max(0.01, rem))
            if slot.has_value:
                return slot.value, True
            if slot.error is not None:
                raise slot.error
            cached = poll_fn()
            if cached is not None:
                return cached, True
            if not signaled or time.monotonic() >= deadline:
                elapsed_ms = wait_budget * 1000.0
                emit_ors_failure_diagnostic(
                    request_id=request_id,
                    endpoint=telemetry_endpoint,
                    variant="singleflight",
                    http_status=504,
                    reached_heigit=False,
                    rate_limit_source="NONE",
                    redis_limiter_status=get_rate_limit_status()["mode"],
                    redis_cooldown_status=get_rate_limit_status()["redis_cooldown_status"],
                    app_request_count=None,
                    retry_after=None,
                    rate_limit_limit=None,
                    rate_limit_remaining=None,
                    rate_limit_reset=None,
                    attempt=0,
                    exception_class="ProviderTimeoutError",
                    duration_ms=elapsed_ms,
                    error_category="SINGLEFLIGHT_TIMEOUT",
                )
                record_ors_telemetry(
                    request_id=request_id,
                    endpoint=telemetry_endpoint,
                    url_path=url_path,
                    http_method="POST" if telemetry_endpoint == "directions" else "GET",
                    variant="singleflight",
                    status_code=504,
                    duration_ms=elapsed_ms,
                    attempt=0,
                    reached_heigit=False,
                    is_cache_hit=False,
                    is_rate_limited=False,
                    success=False,
                    error_category="SINGLEFLIGHT_TIMEOUT",
                )
                raise ProviderTimeoutError(
                    "Timed out waiting for an in-flight route calculation.",
                    status_code=504,
                    provider_label="OpenRouteService",
                    error_category="SINGLEFLIGHT_TIMEOUT",
                )
            continue

        try:
            cached_first = poll_fn()
            if cached_first is not None:
                slot.value = cached_first
                slot.has_value = True
                return cached_first, True

            if use_redis_lock:
                lock_ttl = int(getattr(settings, "ORS_SINGLEFLIGHT_LOCK_SECONDS", 35))
                with _redis_distributed_lock(
                    f"ors:lock:{key}",
                    ttl_seconds=lock_ttl,
                    wait_seconds=wait_budget,
                    poll_cache_fn=poll_fn,
                    redis_client=redis_client,
                ) as (have_lock, shared_val, timed_out):
                    if timed_out:
                        emit_ors_failure_diagnostic(
                            request_id=request_id,
                            endpoint=telemetry_endpoint,
                            variant="singleflight_redis",
                            http_status=504,
                            reached_heigit=False,
                            rate_limit_source="NONE",
                            redis_limiter_status="redis_global",
                            redis_cooldown_status="inactive",
                            app_request_count=None,
                            retry_after=None,
                            rate_limit_limit=None,
                            rate_limit_remaining=None,
                            rate_limit_reset=None,
                            attempt=0,
                            exception_class="ProviderTimeoutError",
                            duration_ms=wait_budget * 1000.0,
                            error_category="SINGLEFLIGHT_TIMEOUT",
                        )
                        record_ors_telemetry(
                            request_id=request_id,
                            endpoint=telemetry_endpoint,
                            url_path=url_path,
                            http_method="POST" if telemetry_endpoint == "directions" else "GET",
                            variant="singleflight_redis",
                            status_code=504,
                            duration_ms=wait_budget * 1000.0,
                            attempt=0,
                            reached_heigit=False,
                            is_cache_hit=False,
                            is_rate_limited=False,
                            success=False,
                            error_category="SINGLEFLIGHT_TIMEOUT",
                        )
                        raise ProviderTimeoutError(
                            "Timed out waiting for distributed route lock.",
                            status_code=504,
                            provider_label="OpenRouteService",
                            error_category="SINGLEFLIGHT_TIMEOUT",
                        )
                    if not have_lock and shared_val is not None:
                        slot.value = shared_val
                        slot.has_value = True
                        return shared_val, True
                    result = compute_fn()
            else:
                result = compute_fn()

            slot.value = result
            slot.has_value = True
            return result, False
        except BaseException as exc:
            slot.error = exc
            raise
        finally:
            slot.event.set()
            with _SINGLEFLIGHT_MUTEX:
                if _INFLIGHT.get(key) is slot:
                    _INFLIGHT.pop(key, None)


def record_ors_telemetry(
    *,
    request_id: str = "",
    endpoint: str,
    url_path: str,
    http_method: str,
    variant: str = "",
    status_code: int | None = None,
    duration_ms: float = 0.0,
    attempt: int = 1,
    reached_heigit: bool = False,
    is_cache_hit: bool = False,
    is_rate_limited: bool = False,
    success: bool = False,
    error_category: str = "",
    rate_limit_source: str = "",
    retry_after_seconds: int | None = None,
    rate_limit_limit: int | None = None,
    rate_limit_remaining: int | None = None,
    rate_limit_reset: int | None = None,
) -> None:
    """Persist one ORS usage/cache telemetry record without failing callers."""
    try:
        from ..models import OrsApiCallLog

        OrsApiCallLog.objects.create(
            request_id=request_id[:64],
            endpoint=endpoint[:32],
            url_path=url_path[:160],
            http_method=http_method[:8],
            variant=variant[:48],
            status_code=status_code,
            duration_ms=round(float(duration_ms), 2),
            attempt=int(attempt),
            reached_heigit=bool(reached_heigit),
            is_cache_hit=bool(is_cache_hit),
            is_rate_limited=bool(is_rate_limited),
            success=bool(success),
            error_category=error_category[:48],
            rate_limit_source=rate_limit_source[:48],
            retry_after_seconds=retry_after_seconds,
            rate_limit_limit=rate_limit_limit,
            rate_limit_remaining=rate_limit_remaining,
            rate_limit_reset=rate_limit_reset,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("ORS telemetry write skipped: %s", type(exc).__name__)
