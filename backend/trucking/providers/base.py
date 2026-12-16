from __future__ import annotations

import logging
import random
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Protocol, Sequence
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Raised when an upstream provider fails after timeout/retry."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        upstream_detail: str = "",
        provider_label: str = "",
        error_category: str = "ORS_UPSTREAM_ERROR",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.upstream_detail = upstream_detail
        self.provider_label = provider_label
        self.error_category = error_category


class ProviderAuthError(ProviderError):
    """Raised when a routing/geocoding provider returns HTTP 401 or 403."""


class ProviderTimeoutError(ProviderError):
    """Raised when an upstream provider or singleflight wait times out (HTTP 504)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = 504,
        upstream_detail: str = "",
        provider_label: str = "",
        error_category: str = "ORS_TIMEOUT",
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            upstream_detail=upstream_detail,
            provider_label=provider_label,
            error_category=error_category,
        )


class RateLimitError(ProviderError):
    """Raised when an upstream provider or app rate limiter returns HTTP 429."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = 429,
        upstream_detail: str = "",
        provider_label: str = "",
        retry_after_seconds: int | None = None,
        error_category: str = "HEIGIT_UPSTREAM_429",
        rate_limit_source: str = "HEIGIT_UPSTREAM_429",
        reached_heigit: bool = True,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            upstream_detail=upstream_detail,
            provider_label=provider_label,
            error_category=error_category,
        )
        self.retry_after_seconds = retry_after_seconds
        self.rate_limit_source = rate_limit_source
        self.reached_heigit = reached_heigit


class NoRouteFoundError(Exception):
    """Raised when routing providers return no viable routes (HTTP 422)."""


@dataclass(frozen=True, slots=True)
class GeocodeCandidate:
    label: str
    lat: float
    lon: float
    country: str = ""


@dataclass(frozen=True, slots=True)
class RawRoute:
    route_id: str
    summary: str
    distance_miles: float
    duration_seconds: float
    coordinates: list[tuple[float, float]]  # (lat, lon)
    distance_duration_profile: list[tuple[float, float]] | None = None
    provider_name: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HourlyForecast:
    lat: float
    lon: float
    times_utc: list[datetime]
    wind_speed_mph: list[float | None]
    wind_gusts_mph: list[float | None]
    rain_in_hr: list[float | None]
    snowfall_in_hr: list[float | None]


class GeocodingProvider(Protocol):
    def geocode(self, query: str, limit: int = 5) -> list[GeocodeCandidate]:
        ...


class RoutingProvider(Protocol):
    def fetch_routes(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        load_lb: float,
        departure_utc: datetime,
        alternatives: int = 2,
    ) -> list[RawRoute]:
        ...


class WeatherProvider(Protocol):
    def fetch_hourly(
        self,
        locations: Sequence[tuple[float, float]],
        forecast_days: int = 16,
    ) -> dict[tuple[float, float], HourlyForecast]:
        ...


def _looks_like_html(response: httpx.Response) -> bool:
    ctype = (response.headers.get("content-type") or "").lower()
    if "text/html" in ctype or "application/xhtml" in ctype:
        return True
    snippet = response.text.lstrip()[:64].lower()
    return (
        snippet.startswith("<!doctype html")
        or snippet.startswith("<html")
        or snippet.startswith("<")
    )


def _perf_counter() -> float:
    return time.perf_counter()


def _timeout_message(provider_label: str, operation: str, read_timeout: float) -> str:
    secs = f"{read_timeout:g}"
    return f"{provider_label} {operation} timed out after {secs} s"


def _parse_int_header(headers: httpx.Headers, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(float(raw.strip()))
    except (TypeError, ValueError):
        return None


def _parse_rate_limit_headers(
    headers: httpx.Headers,
) -> tuple[int | None, int | None, int | None]:
    return (
        _parse_int_header(headers, "x-ratelimit-limit"),
        _parse_int_header(headers, "x-ratelimit-remaining"),
        _parse_int_header(headers, "x-ratelimit-reset"),
    )


def _parse_retry_after_seconds(
    headers: httpx.Headers, *, now_ts: float | None = None
) -> int | None:
    raw = headers.get("retry-after")
    if raw:
        cleaned = raw.strip()
        try:
            return max(1, int(float(cleaned)))
        except ValueError:
            try:
                dt = parsedate_to_datetime(cleaned)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                now = time.time() if now_ts is None else now_ts
                return max(1, int(dt.timestamp() - now + 0.999))
            except (TypeError, ValueError):
                pass

    reset_val = _parse_int_header(headers, "x-ratelimit-reset")
    if reset_val is not None:
        now = time.time() if now_ts is None else now_ts
        if reset_val > now:
            return max(1, min(60, int(reset_val - now + 0.999)))
        if 0 < reset_val <= 60:
            return reset_val
    return None


def _classify_rate_limit_429(
    response: httpx.Response,
    rl_remaining: int | None,
    retry_after: int | None,
    *,
    is_ors: bool = True,
) -> str:
    snippet = response.text[:300].lower()
    is_quota = any(
        tok in snippet for tok in ("quota", "daily limit", "quota exceeded", "daily api")
    ) or (rl_remaining is not None and rl_remaining <= 0 and (retry_after or 0) > 120)
    if is_ors:
        return "HEIGIT_API_QUOTA_EXCEEDED" if is_quota else "HEIGIT_UPSTREAM_429"
    return "PROVIDER_QUOTA_EXCEEDED" if is_quota else "PROVIDER_UPSTREAM_429"


def request_json_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json: dict[str, Any] | None = None,
    timeout: float = 15.0,
    connect_timeout: float = 5.0,
    retries: int = 1,
    rate_limit_retries: int | None = None,
    backoff_base: float = 1.0,
    provider_label: str = "Provider",
    operation: str = "request",
    telemetry_endpoint: str | None = None,
    telemetry_variant: str = "",
    rate_limit_endpoint: str | None = None,
) -> Any:
    """Perform an HTTP JSON request with timeout control, rate-limit diagnostics, and telemetry."""
    max_429 = retries if rate_limit_retries is None else rate_limit_retries
    max_attempts = max(retries, max_429) + 1
    read_timeout = float(timeout)
    httpx_timeout = httpx.Timeout(read_timeout, connect=min(connect_timeout, read_timeout))
    parsed = urlparse(url)
    url_path = f"{parsed.netloc}{parsed.path}" or parsed.path or "/"
    track_endpoint = telemetry_endpoint or rate_limit_endpoint
    request_id = uuid.uuid4().hex[:12]
    last_exc: Exception | None = None

    if track_endpoint:
        from .ors_guard import (
            acquire_ors_concurrency_slot,
            acquire_ors_rate_limit_or_raise,
            emit_ors_failure_diagnostic,
            get_rate_limit_status,
            record_ors_telemetry,
            set_ors_cooldown,
        )
    else:
        acquire_ors_concurrency_slot = None
        acquire_ors_rate_limit_or_raise = None
        emit_ors_failure_diagnostic = None
        get_rate_limit_status = None
        record_ors_telemetry = None
        set_ors_cooldown = None

    for attempt in range(max_attempts):
        attempt_num = attempt + 1
        rl_limiter_status = "disabled"
        rl_cooldown_status = "unavailable"
        app_req_count: int | None = None

        if rate_limit_endpoint and acquire_ors_rate_limit_or_raise is not None:
            try:
                rl_res = acquire_ors_rate_limit_or_raise(rate_limit_endpoint)
                rl_limiter_status = rl_res.redis_limiter_status
                rl_cooldown_status = rl_res.redis_cooldown_status
                app_req_count = rl_res.current_count
            except RateLimitError as exc:
                if get_rate_limit_status is not None:
                    st = get_rate_limit_status()
                    rl_limiter_status = st["mode"]
                    rl_cooldown_status = st["redis_cooldown_status"]
                    app_req_count = (
                        st["current_minute_directions_count"]
                        if rate_limit_endpoint == "directions"
                        else st["current_minute_geocode_count"]
                    )
                if emit_ors_failure_diagnostic is not None:
                    emit_ors_failure_diagnostic(
                        request_id=request_id,
                        endpoint=rate_limit_endpoint,
                        variant=telemetry_variant,
                        http_status=429,
                        reached_heigit=False,
                        rate_limit_source=exc.rate_limit_source,
                        redis_limiter_status=rl_limiter_status,
                        redis_cooldown_status="active"
                        if exc.error_category == "REDIS_COOLDOWN"
                        else rl_cooldown_status,
                        app_request_count=app_req_count,
                        retry_after=exc.retry_after_seconds,
                        rate_limit_limit=None,
                        rate_limit_remaining=None,
                        rate_limit_reset=None,
                        attempt=0,
                        exception_class="RateLimitError",
                        duration_ms=0.0,
                        error_category=exc.error_category,
                    )
                if record_ors_telemetry is not None:
                    record_ors_telemetry(
                        request_id=request_id,
                        endpoint=rate_limit_endpoint,
                        url_path=url_path,
                        http_method=method,
                        variant=telemetry_variant,
                        status_code=429,
                        duration_ms=0.0,
                        attempt=0,
                        reached_heigit=False,
                        is_cache_hit=False,
                        is_rate_limited=True,
                        success=False,
                        error_category=exc.error_category,
                        rate_limit_source=exc.rate_limit_source,
                        retry_after_seconds=exc.retry_after_seconds,
                    )
                raise

        t0 = _perf_counter()
        slot_ctx = (
            acquire_ors_concurrency_slot()
            if acquire_ors_concurrency_slot is not None
            else nullcontext()
        )
        try:
            with slot_ctx:
                response = client.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    json=json,
                    timeout=httpx_timeout,
                )
            elapsed_s = _perf_counter() - t0
            elapsed_ms = elapsed_s * 1000.0
            rl_limit, rl_remaining, rl_reset = _parse_rate_limit_headers(response.headers)

            logger.info(
                "HTTP provider=%s op=%s path=%s status=%d elapsed=%.3fs attempt=%d/%d",
                provider_label,
                operation,
                url_path,
                response.status_code,
                elapsed_s,
                attempt_num,
                max_attempts,
            )

            def _emit_telemetry(
                *,
                ok: bool,
                limited: bool = False,
                err_cat: str = "",
                rl_source: str = "",
                retry_after_val: int | None = None,
            ) -> None:
                if track_endpoint and record_ors_telemetry is not None:
                    record_ors_telemetry(
                        request_id=request_id,
                        endpoint=track_endpoint,
                        url_path=url_path,
                        http_method=method,
                        variant=telemetry_variant,
                        status_code=response.status_code,
                        duration_ms=elapsed_ms,
                        attempt=attempt_num,
                        reached_heigit=True,
                        is_cache_hit=False,
                        is_rate_limited=limited,
                        success=ok,
                        error_category=err_cat,
                        rate_limit_source=rl_source,
                        retry_after_seconds=retry_after_val,
                        rate_limit_limit=rl_limit,
                        rate_limit_remaining=rl_remaining,
                        rate_limit_reset=rl_reset,
                    )

            def _emit_diag(
                *,
                err_cat: str,
                exc_cls: str,
                rl_source: str = "NONE",
                retry_after_val: int | None = None,
            ) -> None:
                if track_endpoint and emit_ors_failure_diagnostic is not None:
                    emit_ors_failure_diagnostic(
                        request_id=request_id,
                        endpoint=track_endpoint,
                        variant=telemetry_variant,
                        http_status=response.status_code,
                        reached_heigit=True,
                        rate_limit_source=rl_source,
                        redis_limiter_status=rl_limiter_status,
                        redis_cooldown_status=rl_cooldown_status,
                        app_request_count=app_req_count,
                        retry_after=retry_after_val,
                        rate_limit_limit=rl_limit,
                        rate_limit_remaining=rl_remaining,
                        rate_limit_reset=rl_reset,
                        attempt=attempt_num,
                        exception_class=exc_cls,
                        duration_ms=elapsed_ms,
                        error_category=err_cat,
                    )

            if response.status_code in {401, 403}:
                _emit_telemetry(ok=False, err_cat="ORS_UPSTREAM_ERROR")
                _emit_diag(err_cat="ORS_UPSTREAM_ERROR", exc_cls="ProviderAuthError")
                logger.error(
                    "Provider %s returned HTTP %s (key rejected) path=%s elapsed=%.3fs attempt=%d",
                    provider_label,
                    response.status_code,
                    url_path,
                    elapsed_s,
                    attempt_num,
                )
                raise ProviderAuthError(
                    "Routing provider rejected the API key (check ORS_API_KEY).",
                    status_code=response.status_code,
                    provider_label=provider_label,
                    error_category="ORS_UPSTREAM_ERROR",
                )

            if response.status_code == 429:
                retry_after = _parse_retry_after_seconds(response.headers)
                is_ors = bool(
                    rate_limit_endpoint is not None
                    or "openrouteservice" in provider_label.lower()
                    or "heigit" in provider_label.lower()
                )
                err_cat = _classify_rate_limit_429(
                    response, rl_remaining, retry_after, is_ors=is_ors
                )
                _emit_telemetry(
                    ok=False,
                    limited=True,
                    err_cat=err_cat,
                    rl_source=err_cat,
                    retry_after_val=retry_after,
                )
                _emit_diag(
                    err_cat=err_cat,
                    exc_cls="RateLimitError",
                    rl_source=err_cat,
                    retry_after_val=retry_after,
                )

                can_retry_429 = (
                    err_cat not in {"HEIGIT_API_QUOTA_EXCEEDED", "PROVIDER_QUOTA_EXCEEDED"}
                    and attempt < max_429
                    and elapsed_s <= 0.5 * read_timeout
                    and (retry_after is None or retry_after <= 10)
                )
                if can_retry_429:
                    base_wait = max(backoff_base * (2**attempt), float(retry_after or 0))
                    delay = min(10.0, base_wait + random.uniform(0.0, 0.25))
                    time.sleep(delay)
                    last_exc = RateLimitError(
                        f"{provider_label} returned HTTP 429 rate limit.",
                        status_code=429,
                        provider_label=provider_label,
                        retry_after_seconds=retry_after,
                        error_category=err_cat,
                        rate_limit_source=err_cat,
                        reached_heigit=is_ors,
                    )
                    continue

                if rate_limit_endpoint and set_ors_cooldown is not None:
                    cooldown_s = min(60.0, float(retry_after)) if retry_after else 5.0
                    set_ors_cooldown(rate_limit_endpoint, cooldown_s)

                if not is_ors:
                    if err_cat == "PROVIDER_QUOTA_EXCEEDED":
                        msg = f"{provider_label} {operation} API quota exceeded."
                    elif retry_after:
                        msg = f"{provider_label} {operation} rate limit reached, try again in {retry_after} s."
                    else:
                        msg = f"{provider_label} {operation} rate limit reached, try again in a minute."
                elif err_cat == "HEIGIT_API_QUOTA_EXCEEDED":
                    msg = "OpenRouteService API quota exceeded."
                elif retry_after:
                    msg = f"Routing provider (HeiGIT) rate limit reached, try again in {retry_after} s."
                else:
                    msg = "Routing provider (HeiGIT) rate limit reached, try again in a minute."
                raise RateLimitError(
                    msg,
                    status_code=429,
                    provider_label=provider_label,
                    retry_after_seconds=retry_after,
                    error_category=err_cat,
                    rate_limit_source=err_cat,
                    reached_heigit=is_ors,
                )

            if response.status_code == 410 or _looks_like_html(response):
                _emit_telemetry(ok=False, err_cat="ORS_UPSTREAM_ERROR")
                _emit_diag(err_cat="ORS_UPSTREAM_ERROR", exc_cls="ProviderError")
                logger.error(
                    "Provider %s path=%s returned HTTP %s (deprecated/HTML response).",
                    provider_label,
                    url_path,
                    response.status_code,
                )
                raise ProviderError(
                    "Routing provider endpoint is deprecated or unavailable.",
                    status_code=response.status_code,
                    provider_label=provider_label,
                    error_category="ORS_UPSTREAM_ERROR",
                )

            if response.status_code >= 500:
                _emit_telemetry(ok=False, err_cat="ORS_UPSTREAM_ERROR")
                _emit_diag(err_cat="ORS_UPSTREAM_ERROR", exc_cls="ProviderError")
                if attempt < retries and elapsed_s <= 0.5 * read_timeout:
                    last_exc = ProviderError(
                        f"{provider_label} {operation} returned HTTP {response.status_code}.",
                        status_code=response.status_code,
                        provider_label=provider_label,
                        error_category="ORS_UPSTREAM_ERROR",
                    )
                    continue
                raise ProviderError(
                    f"{provider_label} {operation} returned HTTP {response.status_code}.",
                    status_code=response.status_code,
                    provider_label=provider_label,
                    error_category="ORS_UPSTREAM_ERROR",
                )

            if response.status_code >= 400:
                _emit_telemetry(ok=False, err_cat="ORS_UPSTREAM_ERROR")
                _emit_diag(err_cat="ORS_UPSTREAM_ERROR", exc_cls="ProviderError")
                logger.warning(
                    "Provider %s path=%s returned HTTP %s: %s",
                    provider_label,
                    url_path,
                    response.status_code,
                    response.text[:300],
                )
                raise ProviderError(
                    f"{provider_label} {operation} returned HTTP {response.status_code}.",
                    status_code=response.status_code,
                    upstream_detail=response.text[:300],
                    provider_label=provider_label,
                    error_category="ORS_UPSTREAM_ERROR",
                )

            _emit_telemetry(ok=True)
            return response.json()
        except (ProviderAuthError, RateLimitError):
            raise
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            elapsed_s = _perf_counter() - t0
            elapsed_ms = elapsed_s * 1000.0
            if track_endpoint and record_ors_telemetry is not None:
                record_ors_telemetry(
                    request_id=request_id,
                    endpoint=track_endpoint,
                    url_path=url_path,
                    http_method=method,
                    variant=telemetry_variant,
                    status_code=504,
                    duration_ms=elapsed_ms,
                    attempt=attempt_num,
                    reached_heigit=True,
                    is_cache_hit=False,
                    is_rate_limited=False,
                    success=False,
                    error_category="ORS_TIMEOUT",
                )
            if track_endpoint and emit_ors_failure_diagnostic is not None:
                emit_ors_failure_diagnostic(
                    request_id=request_id,
                    endpoint=track_endpoint,
                    variant=telemetry_variant,
                    http_status=504,
                    reached_heigit=True,
                    rate_limit_source="NONE",
                    redis_limiter_status=rl_limiter_status,
                    redis_cooldown_status=rl_cooldown_status,
                    app_request_count=app_req_count,
                    retry_after=None,
                    rate_limit_limit=None,
                    rate_limit_remaining=None,
                    rate_limit_reset=None,
                    attempt=attempt_num,
                    exception_class=type(exc).__name__,
                    duration_ms=elapsed_ms,
                    error_category="ORS_TIMEOUT",
                )
            logger.warning(
                "Timeout provider=%s op=%s path=%s elapsed=%.3fs timeout=%.1fs attempt=%d/%d (%s)",
                provider_label,
                operation,
                url_path,
                elapsed_s,
                read_timeout,
                attempt_num,
                max_attempts,
                type(exc).__name__,
            )
            last_exc = exc
            if attempt < retries and elapsed_s <= 0.5 * read_timeout:
                continue
            raise ProviderTimeoutError(
                _timeout_message(provider_label, operation, read_timeout),
                status_code=504,
                provider_label=provider_label,
                error_category="ORS_TIMEOUT",
            ) from exc
        except (httpx.TransportError, ValueError) as exc:
            elapsed_s = _perf_counter() - t0
            elapsed_ms = elapsed_s * 1000.0
            if track_endpoint and record_ors_telemetry is not None:
                record_ors_telemetry(
                    request_id=request_id,
                    endpoint=track_endpoint,
                    url_path=url_path,
                    http_method=method,
                    variant=telemetry_variant,
                    status_code=None,
                    duration_ms=elapsed_ms,
                    attempt=attempt_num,
                    reached_heigit=False,
                    is_cache_hit=False,
                    is_rate_limited=False,
                    success=False,
                    error_category="ORS_UPSTREAM_ERROR",
                )
            if track_endpoint and emit_ors_failure_diagnostic is not None:
                emit_ors_failure_diagnostic(
                    request_id=request_id,
                    endpoint=track_endpoint,
                    variant=telemetry_variant,
                    http_status=None,
                    reached_heigit=False,
                    rate_limit_source="NONE",
                    redis_limiter_status=rl_limiter_status,
                    redis_cooldown_status=rl_cooldown_status,
                    app_request_count=app_req_count,
                    retry_after=None,
                    rate_limit_limit=None,
                    rate_limit_remaining=None,
                    rate_limit_reset=None,
                    attempt=attempt_num,
                    exception_class=type(exc).__name__,
                    duration_ms=elapsed_ms,
                    error_category="ORS_UPSTREAM_ERROR",
                )
            logger.warning(
                "Transport/parse error provider=%s op=%s path=%s elapsed=%.3fs attempt=%d/%d: %s",
                provider_label,
                operation,
                url_path,
                elapsed_s,
                attempt_num,
                max_attempts,
                exc,
            )
            last_exc = exc
            if attempt < retries and elapsed_s <= 0.5 * read_timeout:
                continue
            raise ProviderError(
                f"{provider_label} {operation} failed: {type(exc).__name__}.",
                provider_label=provider_label,
                error_category="ORS_UPSTREAM_ERROR",
            ) from exc

    raise ProviderError(
        f"{provider_label} {operation} failed: {last_exc}",
        provider_label=provider_label,
        error_category="ORS_UPSTREAM_ERROR",
    )
