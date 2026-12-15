from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime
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
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.upstream_detail = upstream_detail
        self.provider_label = provider_label


class ProviderAuthError(ProviderError):
    """Raised when a routing/geocoding provider returns HTTP 401 or 403."""


class ProviderTimeoutError(ProviderError):
    """Raised when an upstream provider times out (mapped to HTTP 504)."""


class RateLimitError(ProviderError):
    """Raised when an upstream provider persistently returns HTTP 429."""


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
    backoff_base: float = 0.6,
    provider_label: str = "Provider",
    operation: str = "request",
) -> Any:
    """Perform an HTTP JSON request with separate connect/read timeout and smart retry.

    Never retries a request that already consumed > 50% of its read timeout budget.
    Logs provider, URL path (no query/key), elapsed time, and attempt number.
    """
    max_429 = retries if rate_limit_retries is None else rate_limit_retries
    max_attempts = max(retries, max_429) + 1
    read_timeout = float(timeout)
    httpx_timeout = httpx.Timeout(read_timeout, connect=min(connect_timeout, read_timeout))
    parsed = urlparse(url)
    url_path = f"{parsed.netloc}{parsed.path}" or parsed.path or "/"
    last_exc: Exception | None = None

    for attempt in range(max_attempts):
        attempt_num = attempt + 1
        t0 = _perf_counter()
        try:
            response = client.request(
                method,
                url,
                params=params,
                headers=headers,
                json=json,
                timeout=httpx_timeout,
            )
            elapsed_s = _perf_counter() - t0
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

            if response.status_code in {401, 403}:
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
                )

            if response.status_code == 429:
                if attempt < max_429 and elapsed_s <= 0.5 * read_timeout:
                    delay = backoff_base * (2**attempt) + random.uniform(0.0, 0.25)
                    time.sleep(delay)
                    last_exc = RateLimitError(
                        "Routing provider rate limit reached, try again in a minute.",
                        status_code=429,
                        provider_label=provider_label,
                    )
                    continue
                raise RateLimitError(
                    "Routing provider rate limit reached, try again in a minute.",
                    status_code=429,
                    provider_label=provider_label,
                )

            if response.status_code == 410 or _looks_like_html(response):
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
                )

            if response.status_code >= 500:
                if attempt < retries and elapsed_s <= 0.5 * read_timeout:
                    last_exc = ProviderError(
                        f"{provider_label} {operation} returned HTTP {response.status_code}.",
                        status_code=response.status_code,
                        provider_label=provider_label,
                    )
                    continue
                raise ProviderError(
                    f"{provider_label} {operation} returned HTTP {response.status_code}.",
                    status_code=response.status_code,
                    provider_label=provider_label,
                )

            if response.status_code >= 400:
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
                )
            return response.json()
        except (ProviderAuthError, RateLimitError):
            raise
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            elapsed_s = _perf_counter() - t0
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
            ) from exc
        except (httpx.TransportError, ValueError) as exc:
            elapsed_s = _perf_counter() - t0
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
            ) from exc

    raise ProviderError(
        f"{provider_label} {operation} failed: {last_exc}",
        provider_label=provider_label,
    )
