from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from django.conf import settings
from django.db.models import Avg, Count, Q

from ..models import OrsApiCallLog
from ..providers.ors_guard import get_rate_limit_status

_WINDOW_SECONDS = {
    "1h": 3600,
    "24h": 24 * 3600,
    "7d": 7 * 24 * 3600,
}

_BUCKET_SECONDS = {
    "1h": 300,
    "24h": 3600,
    "7d": 86400,
}

_LOCAL_RL_CATEGORIES = ("APP_RATE_LIMIT", "REDIS_RATE_LIMIT", "REDIS_COOLDOWN")
_UPSTREAM_429_CATEGORIES = ("HEIGIT_UPSTREAM_429", "HEIGIT_API_QUOTA_EXCEEDED")


def compute_usage_report(
    window: str = "24h", *, now_utc: datetime | None = None
) -> dict[str, Any]:
    """Aggregate persisted ORS telemetry logs, distinguishing upstream calls vs local rejections."""
    if window not in _WINDOW_SECONDS:
        raise ValueError("window must be one of: 1h, 24h, 7d.")

    ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    seconds = _WINDOW_SECONDS[window]
    since = ref_now - timedelta(seconds=seconds)
    window_minutes = seconds / 60.0

    qs = OrsApiCallLog.objects.filter(created_at__gte=since, created_at__lte=ref_now)

    # Strictly count only real upstream HTTP attempts (attempt >= 1, not cache hits, not local rejects)
    upstream_filter = Q(is_cache_hit=False, attempt__gte=1)
    agg = qs.aggregate(
        total_actual=Count("id", filter=upstream_filter),
        directions_actual=Count("id", filter=upstream_filter & Q(endpoint="directions")),
        geocode_actual=Count("id", filter=upstream_filter & Q(endpoint="geocode")),
        successful=Count("id", filter=upstream_filter & Q(success=True)),
        failed=Count("id", filter=upstream_filter & Q(success=False)),
        http_429_upstream=Count(
            "id",
            filter=upstream_filter & Q(is_rate_limited=True),
        ),
        locally_rejected=Count("id", filter=Q(attempt=0, is_rate_limited=True)),
        app_rate_limit_count=Count("id", filter=Q(error_category="APP_RATE_LIMIT")),
        redis_rate_limit_count=Count("id", filter=Q(error_category="REDIS_RATE_LIMIT")),
        redis_cooldown_rejections=Count("id", filter=Q(error_category="REDIS_COOLDOWN")),
        retries=Count("id", filter=upstream_filter & Q(attempt__gt=1)),
        cache_hits=Count("id", filter=Q(is_cache_hit=True)),
        cache_misses=Count("id", filter=Q(is_cache_hit=False, attempt=1)),
        avg_ms=Avg("duration_ms", filter=upstream_filter),
    )

    total_actual = int(agg["total_actual"] or 0)
    directions_actual = int(agg["directions_actual"] or 0)
    geocode_actual = int(agg["geocode_actual"] or 0)
    successful = int(agg["successful"] or 0)
    failed = int(agg["failed"] or 0)
    http_429_upstream = int(agg["http_429_upstream"] or 0)
    locally_rejected = int(agg["locally_rejected"] or 0)
    app_rate_limit_count = int(agg["app_rate_limit_count"] or 0)
    redis_rate_limit_count = int(agg["redis_rate_limit_count"] or 0)
    redis_cooldown_rejections = int(agg["redis_cooldown_rejections"] or 0)
    retries = int(agg["retries"] or 0)
    cache_hits = int(agg["cache_hits"] or 0)
    cache_misses = int(agg["cache_misses"] or 0)
    logical_requests = cache_hits + cache_misses
    avg_ms = round(float(agg["avg_ms"] or 0.0), 1)
    cache_hit_ratio = (
        round(cache_hits / logical_requests, 4) if logical_requests > 0 else 0.0
    )

    dir_rpm_app = int(getattr(settings, "ORS_DIRECTIONS_RPM", 35))
    dir_rpm_provider = int(getattr(settings, "ORS_PROVIDER_DIRECTIONS_RPM", 40))
    dir_quota_provider = int(getattr(settings, "ORS_PROVIDER_DIRECTIONS_QUOTA", 2000))
    geo_rpm_app = int(getattr(settings, "ORS_GEOCODE_RPM", 90))
    geo_rpm_provider = int(getattr(settings, "ORS_PROVIDER_GEOCODE_RPM", 100))
    geo_quota_provider = int(getattr(settings, "ORS_PROVIDER_GEOCODE_QUOTA", 3000))

    by_endpoint_rows = []
    for ep, app_rpm, prov_rpm, prov_quota in (
        ("directions", dir_rpm_app, dir_rpm_provider, dir_quota_provider),
        ("geocode", geo_rpm_app, geo_rpm_provider, geo_quota_provider),
    ):
        ep_agg = qs.filter(endpoint=ep).aggregate(
            actual=Count("id", filter=upstream_filter),
            ok=Count("id", filter=upstream_filter & Q(success=True)),
            err=Count("id", filter=upstream_filter & Q(success=False)),
            upstream_429=Count("id", filter=upstream_filter & Q(is_rate_limited=True)),
            local_reject=Count("id", filter=Q(attempt=0, is_rate_limited=True)),
            ret=Count("id", filter=upstream_filter & Q(attempt__gt=1)),
            hits=Count("id", filter=Q(is_cache_hit=True)),
            misses=Count("id", filter=Q(is_cache_hit=False, attempt=1)),
            avg_ms=Avg("duration_ms", filter=upstream_filter),
        )
        ep_hits = int(ep_agg["hits"] or 0)
        ep_misses = int(ep_agg["misses"] or 0)
        ep_denom = ep_hits + ep_misses
        by_endpoint_rows.append(
            {
                "endpoint": ep,
                "actual_requests": int(ep_agg["actual"] or 0),
                "successful_requests": int(ep_agg["ok"] or 0),
                "failed_requests": int(ep_agg["err"] or 0),
                "upstream_429_count": int(ep_agg["upstream_429"] or 0),
                "locally_rejected_count": int(ep_agg["local_reject"] or 0),
                "rate_limited_count": int(ep_agg["upstream_429"] or 0)
                + int(ep_agg["local_reject"] or 0),
                "retry_count": int(ep_agg["ret"] or 0),
                "cache_hits": ep_hits,
                "cache_hit_ratio": round(ep_hits / ep_denom, 4) if ep_denom > 0 else 0.0,
                "avg_response_ms": round(float(ep_agg["avg_ms"] or 0.0), 1),
                "app_rpm_limit": app_rpm,
                "provider_rpm_limit": prov_rpm,
                "provider_quota_limit": prov_quota,
            }
        )

    observed_quota: dict[str, Any] = {}
    for ep in ("directions", "geocode"):
        latest_rl = (
            OrsApiCallLog.objects.filter(
                endpoint=ep,
                is_cache_hit=False,
                attempt__gte=1,
                rate_limit_remaining__isnull=False,
            )
            .order_by("-created_at")
            .first()
        )
        if latest_rl is not None:
            observed_quota[ep] = {
                "limit": latest_rl.rate_limit_limit,
                "remaining": latest_rl.rate_limit_remaining,
                "reset_epoch": latest_rl.rate_limit_reset,
                "observed_at_utc": latest_rl.created_at.astimezone(timezone.utc)
                .isoformat()
                .replace("+00:00", "Z"),
            }
        else:
            observed_quota[ep] = None

    latest_any_remaining = (
        observed_quota["directions"]["remaining"]
        if observed_quota["directions"] is not None
        else (
            observed_quota["geocode"]["remaining"]
            if observed_quota["geocode"] is not None
            else None
        )
    )

    last_rl_row = (
        OrsApiCallLog.objects.filter(is_rate_limited=True)
        .order_by("-created_at")
        .first()
    )
    last_rate_limit_error = (
        {
            "timestamp_utc": last_rl_row.created_at.astimezone(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "request_id": last_rl_row.request_id,
            "endpoint": last_rl_row.endpoint,
            "variant": last_rl_row.variant,
            "error_category": last_rl_row.error_category,
            "rate_limit_source": last_rl_row.rate_limit_source
            or last_rl_row.error_category,
            "status_code": last_rl_row.status_code,
            "reached_heigit": last_rl_row.reached_heigit,
            "retry_after_seconds": last_rl_row.retry_after_seconds,
        }
        if last_rl_row is not None
        else None
    )

    bucket_secs = _BUCKET_SECONDS[window]
    num_buckets = seconds // bucket_secs
    start_epoch = (int(since.timestamp()) // bucket_secs) * bucket_secs
    buckets: dict[int, dict[str, Any]] = {}
    for idx in range(num_buckets + 1):
        b_ts = start_epoch + idx * bucket_secs
        buckets[b_ts] = {
            "bucket_utc": datetime.fromtimestamp(b_ts, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "directions": 0,
            "geocode": 0,
            "cache_hits": 0,
            "rate_limited": 0,
            "locally_rejected": 0,
        }

    for row in qs.values("created_at", "endpoint", "is_cache_hit", "is_rate_limited", "attempt"):
        ts = int(row["created_at"].astimezone(timezone.utc).timestamp())
        b_ts = (ts // bucket_secs) * bucket_secs
        entry = buckets.get(b_ts)
        if entry is None:
            continue
        if row["is_cache_hit"]:
            entry["cache_hits"] += 1
        elif row["attempt"] >= 1:
            if row["endpoint"] == "directions":
                entry["directions"] += 1
            elif row["endpoint"] == "geocode":
                entry["geocode"] += 1
        if row["is_rate_limited"]:
            entry["rate_limited"] += 1
            if row["attempt"] == 0:
                entry["locally_rejected"] += 1

    rl_status = get_rate_limit_status()

    return {
        "window": window,
        "window_minutes": int(window_minutes),
        "generated_at_utc": ref_now.isoformat().replace("+00:00", "Z"),
        "rate_limiter": rl_status,
        "limits": {
            "directions": {
                "app_rpm": dir_rpm_app,
                "provider_rpm": dir_rpm_provider,
                "provider_quota": dir_quota_provider,
            },
            "geocode": {
                "app_rpm": geo_rpm_app,
                "provider_rpm": geo_rpm_provider,
                "provider_quota": geo_quota_provider,
            },
        },
        "summary": {
            "total_actual_ors_requests": total_actual,
            "logical_requests": logical_requests,
            "directions_requests": directions_actual,
            "geocode_requests": geocode_actual,
            "successful_requests": successful,
            "failed_requests": failed,
            "http_429_count": http_429_upstream,
            "locally_rejected_count": locally_rejected,
            "app_throttled_count": locally_rejected,
            "app_rate_limit_count": app_rate_limit_count,
            "redis_rate_limit_count": redis_rate_limit_count,
            "redis_cooldown_rejections": redis_cooldown_rejections,
            "retry_count": retries,
            "avg_response_ms": avg_ms,
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "cache_hit_ratio": cache_hit_ratio,
            "latest_observed_remaining_quota": latest_any_remaining,
            "requests_per_minute": round(total_actual / window_minutes, 3),
        },
        "last_rate_limit_error": last_rate_limit_error,
        "provider_observed_quota": observed_quota,
        "by_endpoint": by_endpoint_rows,
        "timeline": [buckets[k] for k in sorted(buckets.keys())],
    }
