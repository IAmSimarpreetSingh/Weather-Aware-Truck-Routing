from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient

from trucking.models import OrsApiCallLog
from trucking.providers.base import RateLimitError, request_json_with_retry
from trucking.providers.ors import OrsGeocodingProvider, OrsRoutingProvider
from trucking.providers.ors_guard import (
    acquire_ors_rate_limit_or_raise,
    check_and_consume_ors_rate_limit,
    reset_local_rate_limits,
)


def _ors_geojson(
    *,
    coords: list[list[float]] | None = None,
    distance_m: float = 160_934.0,
    duration_s: float = 5_400.0,
) -> dict:
    pts = coords or [
        [-96.797, 32.7767],
        [-100.8, 36.2],
        [-104.9903, 39.7392],
    ]
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": pts},
                "properties": {
                    "summary": {"distance": distance_m, "duration": duration_s},
                    "segments": [{"distance": distance_m, "duration": duration_s}],
                },
            }
        ],
    }


def _pelias_response(label: str = "Dallas, TX, USA") -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-96.797, 32.7767]},
                "properties": {"label": label, "country_a": "USA"},
            }
        ],
    }


class FakeRedis:
    """Thread-safe minimal Redis double supporting INCR/EXPIRE Lua, GET, SET NX EX, EXISTS, DEL Lua."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[str, float | None]] = {}

    def _purge_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item is not None and item[1] is not None and time.time() >= item[1]:
            self._store.pop(key, None)

    def get(self, key: str):
        with self._lock:
            self._purge_if_expired(key)
            item = self._store.get(key)
            return None if item is None else item[0]

    def set(self, key: str, value: str, nx: bool = False, ex: int | None = None):
        with self._lock:
            self._purge_if_expired(key)
            if nx and key in self._store:
                return False
            exp = time.time() + ex if ex is not None else None
            self._store[key] = (str(value), exp)
            return True

    def exists(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            return 1 if key in self._store else 0

    def delete(self, *keys: str) -> int:
        with self._lock:
            removed = 0
            for key in keys:
                if key in self._store:
                    self._store.pop(key, None)
                    removed += 1
            return removed

    def eval(self, script: str, numkeys: int, *args):
        key = args[0]
        with self._lock:
            self._purge_if_expired(key)
            if "INCR" in script:
                ttl = int(args[1])
                cur = int(self._store[key][0]) if key in self._store else 0
                cur += 1
                exp = time.time() + ttl if cur == 1 else (
                    self._store[key][1] if key in self._store else time.time() + ttl
                )
                self._store[key] = (str(cur), exp)
                return cur
            if "DEL" in script:
                token = args[1]
                if key in self._store and self._store[key][0] == token:
                    self._store.pop(key, None)
                    return 1
                return 0
        return 0


@pytest.fixture(autouse=True)
def _clean_state(db):
    cache.clear()
    reset_local_rate_limits()
    OrsApiCallLog.objects.all().delete()
    yield
    cache.clear()
    reset_local_rate_limits()
    OrsApiCallLog.objects.all().delete()


def test_route_cache_ttl_24h_hit_and_miss_no_fastest_request() -> None:
    calls: list[dict] = []
    rec = _ors_geojson(
        coords=[[-96.797, 32.7767], [-100.2, 36.1], [-104.9903, 39.7392]],
        distance_m=1_260_000.0,
        duration_s=57_000.0,
    )
    sho = _ors_geojson(
        coords=[[-96.797, 32.7767], [-101.9, 35.8], [-104.9903, 39.7392]],
        distance_m=1_246_000.0,
        duration_s=65_000.0,
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        calls.append(body)
        if body.get("preference") == "shortest":
            return httpx.Response(200, json=sho)
        return httpx.Response(200, json=rec)

    dep = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = OrsRoutingProvider(api_key="test-key", client=client)
        with patch.object(cache, "set", wraps=cache.set) as set_spy:
            routes1 = provider.fetch_routes(
                (32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, alternatives=2
            )
            assert any(kw.get("timeout") == 86_400 for _, kw in set_spy.call_args_list)

        # Must only make 2 calls (recommended + shortest), never 'fastest'
        assert len(calls) == 2
        assert {c["preference"] for c in calls} == {"recommended", "shortest"}
        assert len(routes1) == 2

        # Second call hits 24h cache with 0 extra HTTP requests
        routes2 = provider.fetch_routes(
            (32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, alternatives=2
        )
        assert len(calls) == 2
        assert len(routes2) == 2
        assert routes2[0].coordinates == routes1[0].coordinates

    # Telemetry counts 2 actual upstream calls and 1 cache hit
    assert OrsApiCallLog.objects.filter(endpoint="directions", is_cache_hit=False, attempt__gte=1).count() == 2
    assert OrsApiCallLog.objects.filter(endpoint="directions", is_cache_hit=True).count() == 1


def test_partial_route_cached_when_optional_variant_fails_and_empty_not_cached() -> None:
    calls: list[str] = []
    rec = _ors_geojson(distance_m=1_260_000.0, duration_s=57_000.0)

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        pref = body.get("preference", "")
        avoid = (body.get("options") or {}).get("avoid_features") or []
        tag = f"{pref}+no_hwy" if avoid else pref
        calls.append(tag)
        if tag == "recommended":
            return httpx.Response(200, json=rec)
        raise httpx.ReadTimeout("optional variant timed out", request=req)

    dep = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = OrsRoutingProvider(api_key="test-key", client=client, timeout=30.0)
        routes1 = provider.fetch_routes(
            (32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, alternatives=2
        )
        assert len(routes1) == 1
        assert provider.last_partial_warning is not None
        before_cache_count = len(calls)

        # Partial route MUST be cached: second call makes 0 upstream requests
        routes2 = provider.fetch_routes(
            (32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, alternatives=2
        )
        assert len(calls) == before_cache_count
        assert len(routes2) == 1

    # Invalid/empty route response must NEVER be cached
    cache.clear()
    empty_calls = 0

    def empty_handler(req: httpx.Request) -> httpx.Response:
        nonlocal empty_calls
        empty_calls += 1
        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})

    with httpx.Client(transport=httpx.MockTransport(empty_handler)) as client:
        provider = OrsRoutingProvider(api_key="test-key", client=client)
        with pytest.raises(Exception):
            provider.fetch_routes((32.7767, -96.797), (39.7392, -104.9903), 0, dep)
        first_empty_calls = empty_calls
        with pytest.raises(Exception):
            provider.fetch_routes((32.7767, -96.797), (39.7392, -104.9903), 0, dep)
        assert empty_calls > first_empty_calls


def test_truck_weight_restriction_retry_and_warning_preserved() -> None:
    seen_weights: list[float | None] = []
    rec = _ors_geojson(distance_m=160_934.0, duration_s=5_400.0)

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        weight = (
            ((body.get("options") or {}).get("profile_params") or {})
            .get("restrictions", {})
            .get("weight")
        )
        seen_weights.append(weight)
        if weight is not None:
            return httpx.Response(
                404, json={"error": {"code": 2009, "message": "Route could not be found"}}
            )
        return httpx.Response(200, json=rec)

    dep = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = OrsRoutingProvider(api_key="test-key", client=client)
        routes = provider.fetch_routes(
            (39.7392, -104.9903), (41.14, -104.8202), 80_000, dep, alternatives=0
        )
    assert len(routes) == 1
    assert seen_weights == [36.29, None]
    assert any("weight restriction" in w.lower() for w in routes[0].warnings)


def test_concurrent_identical_route_requests_deduplicated_and_failed_leader_does_not_deadlock() -> None:
    http_calls = 0
    counter_lock = threading.Lock()
    rec = _ors_geojson(coords=[[-96.797, 32.7767], [-100.2, 36.1], [-104.9903, 39.7392]])
    sho = _ors_geojson(coords=[[-96.797, 32.7767], [-101.9, 35.8], [-104.9903, 39.7392]])

    def slow_handler(req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        body = json.loads(req.content.decode("utf-8"))
        time.sleep(0.08)
        with counter_lock:
            http_calls += 1
        return httpx.Response(
            200, json=sho if body.get("preference") == "shortest" else rec
        )

    dep = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(slow_handler)) as client:
        provider = OrsRoutingProvider(api_key="test-key", client=client)
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [
                pool.submit(
                    provider.fetch_routes,
                    (32.7767, -96.797),
                    (39.7392, -104.9903),
                    42_000,
                    dep,
                    2,
                )
                for _ in range(6)
            ]
            results = [f.result() for f in futs]

    assert all(len(r) == 2 for r in results)
    # 6 concurrent callers must share 1 computation (2 ORS calls total, not 12)
    assert http_calls == 2

    # Failed leader must release singleflight slot so subsequent caller succeeds cleanly
    cache.clear()
    should_fail = True

    def flaky_handler(req: httpx.Request) -> httpx.Response:
        if should_fail:
            return httpx.Response(500, json={"error": "boom"})
        body = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200, json=sho if body.get("preference") == "shortest" else rec
        )

    with httpx.Client(transport=httpx.MockTransport(flaky_handler)) as client:
        provider = OrsRoutingProvider(api_key="test-key", client=client)
        with pytest.raises(Exception):
            provider.fetch_routes((32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, 0)
        should_fail = False
        recovered = provider.fetch_routes(
            (32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, 0
        )
        assert len(recovered) == 1


def test_redis_rate_limiting_shared_across_workers_and_graceful_fallback() -> None:
    fake_redis = FakeRedis()

    with override_settings(ORS_DIRECTIONS_RPM=3, ORS_GEOCODE_RPM=2):
        # Worker A + Worker B share the same Redis client
        r1 = check_and_consume_ors_rate_limit("directions", redis_client=fake_redis, now_ts=1200.0)
        r2 = check_and_consume_ors_rate_limit("directions", redis_client=fake_redis, now_ts=1205.0)
        r3 = check_and_consume_ors_rate_limit("directions", redis_client=fake_redis, now_ts=1210.0)
        r4 = check_and_consume_ors_rate_limit("directions", redis_client=fake_redis, now_ts=1215.0)
        assert (r1.allowed, r2.allowed, r3.allowed) == (True, True, True)
        assert r1.mode == "redis_global"
        assert r4.allowed is False
        assert r4.retry_after_seconds >= 1

        # Next minute bucket allows again
        r_next = check_and_consume_ors_rate_limit("directions", redis_client=fake_redis, now_ts=1260.0)
        assert r_next.allowed is True

        # Geocoding limit enforced independently (2/min)
        assert check_and_consume_ors_rate_limit("geocode", redis_client=fake_redis, now_ts=1200.0).allowed is True
        assert check_and_consume_ors_rate_limit("geocode", redis_client=fake_redis, now_ts=1200.0).allowed is True
        assert check_and_consume_ors_rate_limit("geocode", redis_client=fake_redis, now_ts=1200.0).allowed is False

        # Redis failure must fall back gracefully without pretending global enforcement
        class BrokenRedis:
            def get(self, *_a, **_kw):
                raise RuntimeError("redis down")

            def eval(self, *_a, **_kw):
                raise RuntimeError("redis down")

        fallback_res = check_and_consume_ors_rate_limit("directions", redis_client=BrokenRedis(), now_ts=1200.0)
        assert fallback_res.allowed is True
        assert fallback_res.mode == "process_local_not_global"

        with pytest.raises(RateLimitError) as exc_info:
            for _ in range(5):
                acquire_ors_rate_limit_or_raise("directions", redis_client=fake_redis, now_ts=1800.0)
        assert exc_info.value.status_code == 429
        assert "3/min" in str(exc_info.value)


def test_http_429_retry_after_backoff_headers_and_variant_short_circuit() -> None:
    attempts = 0
    seen_paths: list[str] = []

    def retry_then_ok(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        seen_paths.append(req.url.path)
        if attempts == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "1", "x-ratelimit-limit": "40", "x-ratelimit-remaining": "0"},
                json={"error": "rate limit"},
            )
        return httpx.Response(
            200,
            headers={"x-ratelimit-limit": "2000", "x-ratelimit-remaining": "1999"},
            json={"ok": True},
        )

    with (
        patch("trucking.providers.base.time.sleep") as sleep_spy,
        httpx.Client(transport=httpx.MockTransport(retry_then_ok)) as client,
    ):
        res = request_json_with_retry(
            client,
            "POST",
            "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
            rate_limit_retries=1,
            provider_label="OpenRouteService",
            operation="routing",
            telemetry_endpoint="directions",
            telemetry_variant="recommended",
        )
    assert res == {"ok": True}
    assert attempts == 2
    assert sleep_spy.call_count == 1
    assert sleep_spy.call_args[0][0] >= 1.0

    # When Retry-After > 5s, must NOT retry; must raise immediately with Retry-After and stop other variants
    OrsApiCallLog.objects.all().delete()
    long_429_calls = 0

    def hard_429(req: httpx.Request) -> httpx.Response:
        nonlocal long_429_calls
        long_429_calls += 1
        return httpx.Response(429, headers={"Retry-After": "30"}, json={"error": "rate limit"})

    dep = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(hard_429)) as client:
        provider = OrsRoutingProvider(api_key="super-secret-ors-key", client=client)
        with pytest.raises(RateLimitError) as rl_exc:
            provider.fetch_routes(
                (32.7767, -96.797), (39.7392, -104.9903), 42_000, dep, alternatives=2
            )
    assert rl_exc.value.retry_after_seconds == 30
    # Must stop after 1st variant instead of firing shortest/no_hwy after 429
    assert long_429_calls == 1

    # Secrets must never appear in telemetry logs
    for log_row in OrsApiCallLog.objects.all():
        assert "super-secret" not in log_row.url_path
        assert "super-secret" not in log_row.variant
        assert "super-secret" not in log_row.error_category


def test_usage_api_aggregation_and_optional_token_protection() -> None:
    geo_calls = 0

    def geo_handler(req: httpx.Request) -> httpx.Response:
        nonlocal geo_calls
        geo_calls += 1
        # Ensure API key param is present upstream but never stored in OrsApiCallLog.url_path
        assert "api_key=secret-key" in str(req.url)
        return httpx.Response(
            200,
            headers={"x-ratelimit-limit": "3000", "x-ratelimit-remaining": "2995"},
            json=_pelias_response(),
        )

    with httpx.Client(transport=httpx.MockTransport(geo_handler)) as client:
        geocoder = OrsGeocodingProvider(api_key="secret-key", client=client)
        c1 = geocoder.geocode("  Dallas,   TX  ", limit=5)
        c2 = geocoder.geocode("Dallas, TX", limit=5)  # Normalized duplicate hits 30d cache
        assert len(c1) == 1 and len(c2) == 1
        assert geo_calls == 1

    OrsApiCallLog.objects.create(
        endpoint="directions",
        url_path="api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
        http_method="POST",
        variant="recommended",
        status_code=200,
        duration_ms=420.0,
        attempt=1,
        is_cache_hit=False,
        is_rate_limited=False,
        success=True,
        rate_limit_limit=2000,
        rate_limit_remaining=1962,
        rate_limit_reset=1797414475,
    )

    api = APIClient()
    resp = api.get("/api/usage/?window=24h")
    assert resp.status_code == 200
    body = resp.json()
    assert body["window"] == "24h"
    assert body["limits"]["directions"]["app_rpm"] == 35
    assert body["limits"]["directions"]["provider_rpm"] == 40
    assert body["limits"]["geocode"]["app_rpm"] == 90
    assert body["limits"]["geocode"]["provider_rpm"] == 100
    assert body["summary"]["total_actual_ors_requests"] == 2
    assert body["summary"]["directions_requests"] == 1
    assert body["summary"]["geocode_requests"] == 1
    assert body["summary"]["cache_hits"] == 1
    assert body["summary"]["latest_observed_remaining_quota"] == 1962
    assert body["provider_observed_quota"]["directions"]["remaining"] == 1962
    assert body["provider_observed_quota"]["geocode"]["remaining"] == 2995

    # Invalid window returns 400
    assert api.get("/api/usage/?window=99d").status_code == 400

    # Optional token protection
    with override_settings(USAGE_DASHBOARD_TOKEN="dash-secret"):
        assert api.get("/api/usage/").status_code == 403
        ok = api.get("/api/usage/", HTTP_X_USAGE_TOKEN="dash-secret")
        assert ok.status_code == 200


def test_error_classification_and_diagnostic_logging(caplog) -> None:
    from trucking.providers.base import ProviderError, ProviderTimeoutError
    from trucking.providers.ors_guard import execute_singleflight, set_ors_cooldown

    caplog.set_level("WARNING")
    fake_redis = FakeRedis()

    # 1. REDIS_COOLDOWN vs REDIS_RATE_LIMIT vs APP_RATE_LIMIT
    set_ors_cooldown("directions", 20.0, redis_client=fake_redis, now_ts=1000.0)
    with pytest.raises(RateLimitError) as cd_exc:
        acquire_ors_rate_limit_or_raise("directions", redis_client=fake_redis, now_ts=1005.0)
    assert cd_exc.value.error_category == "REDIS_COOLDOWN"
    assert cd_exc.value.rate_limit_source == "REDIS_COOLDOWN"
    assert cd_exc.value.reached_heigit is False

    with override_settings(ORS_DIRECTIONS_RPM=1):
        # Clear cooldown by jumping past TTL / fresh minute
        assert acquire_ors_rate_limit_or_raise("directions", redis_client=fake_redis, now_ts=2000.0).allowed
        with pytest.raises(RateLimitError) as r_rl_exc:
            acquire_ors_rate_limit_or_raise("directions", redis_client=fake_redis, now_ts=2001.0)
        assert r_rl_exc.value.error_category == "REDIS_RATE_LIMIT"
        assert r_rl_exc.value.rate_limit_source == "REDIS_RATE_LIMIT"

        # Process-local APP_RATE_LIMIT when no Redis client is configured
        assert acquire_ors_rate_limit_or_raise("directions", redis_client=None, now_ts=3000.0).allowed
        with pytest.raises(RateLimitError) as app_rl_exc:
            acquire_ors_rate_limit_or_raise("directions", redis_client=None, now_ts=3001.0)
        assert app_rl_exc.value.error_category == "APP_RATE_LIMIT"
        assert app_rl_exc.value.rate_limit_source == "APP_RATE_LIMIT"

    # 2. HEIGIT_API_QUOTA_EXCEEDED vs HEIGIT_UPSTREAM_429 + structured diagnostic log
    def quota_429(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"x-ratelimit-limit": "2000", "x-ratelimit-remaining": "0"},
            json={"error": "Daily quota exceeded"},
        )

    with httpx.Client(transport=httpx.MockTransport(quota_429)) as client:
        with pytest.raises(RateLimitError) as q_exc:
            request_json_with_retry(
                client,
                "POST",
                "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
                rate_limit_retries=1,
                provider_label="OpenRouteService",
                operation="routing",
                telemetry_endpoint="directions",
                telemetry_variant="recommended",
            )
    assert q_exc.value.error_category == "HEIGIT_API_QUOTA_EXCEEDED"
    assert q_exc.value.reached_heigit is True
    assert "ORS_DIAGNOSTIC" in caplog.text
    assert '"error_category": "HEIGIT_API_QUOTA_EXCEEDED"' in caplog.text

    # 3. ORS_TIMEOUT and ORS_UPSTREAM_ERROR
    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    with (
        patch("trucking.providers.base._perf_counter", side_effect=[0.0, 20.0]),
        httpx.Client(transport=httpx.MockTransport(timeout_handler)) as client,
    ):
        with pytest.raises(ProviderTimeoutError) as t_exc:
            request_json_with_retry(
                client,
                "POST",
                "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
                timeout=30.0,
                retries=1,
                provider_label="OpenRouteService",
                operation="routing",
                telemetry_endpoint="directions",
                telemetry_variant="shortest",
            )
    assert t_exc.value.error_category == "ORS_TIMEOUT"

    def err_500(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server"})

    with httpx.Client(transport=httpx.MockTransport(err_500)) as client:
        with pytest.raises(ProviderError) as u_exc:
            request_json_with_retry(
                client,
                "POST",
                "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
                retries=0,
                provider_label="OpenRouteService",
                operation="routing",
                telemetry_endpoint="directions",
            )
    assert u_exc.value.error_category == "ORS_UPSTREAM_ERROR"

    # 4. SINGLEFLIGHT_TIMEOUT when distributed lock never clears within wait budget
    fake_redis.set("ors:lock:busy-key", "other-worker-token", ex=30)
    with override_settings(ORS_SINGLEFLIGHT_WAIT_SECONDS=0.25):
        with pytest.raises(ProviderTimeoutError) as sf_exc:
            execute_singleflight(
                "busy-key",
                lambda: "unused",
                cache_lookup_fn=lambda: None,
                use_redis_lock=True,
                redis_client=fake_redis,
                telemetry_endpoint="directions",
                url_path="api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
            )
    assert sf_exc.value.error_category == "SINGLEFLIGHT_TIMEOUT"

    # 5. Usage endpoint reports last_rate_limit_error and distinguishes local reject vs upstream 429
    OrsApiCallLog.objects.create(
        request_id="req1",
        endpoint="directions",
        url_path="api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
        http_method="POST",
        variant="recommended",
        status_code=429,
        attempt=0,
        reached_heigit=False,
        is_cache_hit=False,
        is_rate_limited=True,
        success=False,
        error_category="REDIS_COOLDOWN",
        rate_limit_source="REDIS_COOLDOWN",
        retry_after_seconds=12,
    )
    usage_resp = APIClient().get("/api/usage/?window=1h").json()
    assert usage_resp["summary"]["locally_rejected_count"] == 1
    assert usage_resp["summary"]["redis_cooldown_rejections"] == 1
    assert usage_resp["summary"]["http_429_count"] == 1  # only the upstream quota 429
    assert usage_resp["last_rate_limit_error"]["rate_limit_source"] == "REDIS_COOLDOWN"
    assert usage_resp["last_rate_limit_error"]["reached_heigit"] is False


def test_long_route_checkpoints_capped_and_429_three_retries_backoff() -> None:
    from trucking.services.checkpoints import build_checkpoints

    # 1. ~800-mile Dallas -> Denver polyline caps automatic checkpoints at 8 locally
    cps = build_checkpoints([(32.7767, -96.797), (39.7392, -104.9903)])
    assert len(cps) == 8
    assert cps[0].mile == 0.0
    assert abs(sum(cp.cell_miles for cp in cps) - cps[-1].mile) < 1e-2

    # 2. Transient 429 retries up to 3 times with 1s, 2s, 4s backoff then fails cleanly
    calls = 0

    def always_429(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "rate limit"})

    with (
        patch("trucking.providers.base.time.sleep") as sleep_spy,
        httpx.Client(transport=httpx.MockTransport(always_429)) as client,
    ):
        with pytest.raises(RateLimitError) as rl_exc:
            request_json_with_retry(
                client,
                "POST",
                "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
                rate_limit_retries=3,
                backoff_base=1.0,
                provider_label="OpenRouteService",
                operation="routing",
                telemetry_endpoint="directions",
            )
    assert calls == 4  # 1 initial + 3 retries
    waits = [c[0][0] for c in sleep_spy.call_args_list]
    assert len(waits) == 3
    assert waits[0] >= 1.0 and waits[1] >= 2.0 and waits[2] >= 4.0
    assert rl_exc.value.status_code == 429


def test_openmeteo_429_labeling_cache_6h_025_and_graceful_fallback() -> None:
    from django.core.management import call_command

    from trucking.providers.openmeteo import (
        WEATHER_CACHE_TTL_SECONDS,
        OpenMeteoWeatherProvider,
        round_weather_coord,
    )
    from trucking.providers.ors_guard import clear_ors_cooldowns, set_ors_cooldown
    from trucking.services.analyze import PlaceInput, analyze_trip

    # 1. Cooldowns capped <= 60s and cleared by clear_ors_cooldowns / clear_cooldown
    fake_redis = FakeRedis()
    set_ors_cooldown("directions", 999.0, redis_client=fake_redis, now_ts=1000.0)
    res_cd = check_and_consume_ors_rate_limit(
        "directions", redis_client=fake_redis, now_ts=1005.0
    )
    assert res_cd.allowed is False
    assert res_cd.retry_after_seconds <= 55
    cleared = clear_ors_cooldowns(redis_client=fake_redis)
    assert cleared["cleared_local"] >= 1 and cleared["cleared_redis"] >= 1
    assert (
        check_and_consume_ors_rate_limit(
            "directions", redis_client=fake_redis, now_ts=1005.0
        ).allowed
        is True
    )
    call_command("clear_cooldown")

    # 2. Weather dedupe at 0.25 degrees and 6h cache TTL
    assert WEATHER_CACHE_TTL_SECONDS == 6 * 3600
    assert round_weather_coord(32.7767, -96.797) == (32.75, -96.75)

    # 3. Open-Meteo 429 must never be mislabeled as OpenRouteService:
    #    - transient rate limit retries once (2 attempts)
    #    - daily quota limit fails fast without retrying and says Open-Meteo
    minutely_calls = 0

    def om_minutely_429(req: httpx.Request) -> httpx.Response:
        nonlocal minutely_calls
        minutely_calls += 1
        return httpx.Response(
            429,
            json={"error": True, "reason": "Minutely API request limit exceeded."},
        )

    with (
        patch("trucking.providers.base.time.sleep"),
        httpx.Client(transport=httpx.MockTransport(om_minutely_429)) as om_client,
    ):
        om = OpenMeteoWeatherProvider(client=om_client, use_cache=False)
        with pytest.raises(RateLimitError) as om_min_exc:
            om.fetch_hourly([(32.77, -96.79)], forecast_days=3)
    assert minutely_calls == 2  # initial + 1 retry
    assert "Open-Meteo" in str(om_min_exc.value)
    assert "OpenRouteService" not in str(om_min_exc.value)
    assert om_min_exc.value.error_category == "PROVIDER_UPSTREAM_429"
    assert om_min_exc.value.reached_heigit is False

    def om_429(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": True, "reason": "Daily API request limit exceeded."},
        )

    with (
        patch("trucking.providers.base.time.sleep"),
        httpx.Client(transport=httpx.MockTransport(om_429)) as om_client,
    ):
        om = OpenMeteoWeatherProvider(client=om_client, use_cache=False)
        with pytest.raises(RateLimitError) as om_exc:
            om.fetch_hourly([(32.77, -96.79)], forecast_days=3)
    assert "Open-Meteo" in str(om_exc.value)
    assert "OpenRouteService" not in str(om_exc.value)
    assert om_exc.value.error_category == "PROVIDER_QUOTA_EXCEEDED"
    assert om_exc.value.reached_heigit is False

    # 4. analyze_trip succeeds with weather_unavailable=True when Open-Meteo raises 429
    rec_json = _ors_geojson(coords=[[-96.797, 32.7767], [-100.5, 36.2], [-104.9903, 39.7392]])
    sho_json = _ors_geojson(coords=[[-96.797, 32.7767], [-102.0, 35.8], [-104.9903, 39.7392]])

    def ors_ok(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        return httpx.Response(200, json=sho_json if body.get("preference") == "shortest" else rec_json)

    dep_iso = (datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=2)).isoformat()
    with (
        patch("trucking.providers.base.time.sleep"),
        httpx.Client(transport=httpx.MockTransport(ors_ok)) as ors_client,
        httpx.Client(transport=httpx.MockTransport(om_429)) as om_client,
    ):
        router = OrsRoutingProvider(api_key="test-key", client=ors_client)
        weather = OpenMeteoWeatherProvider(client=om_client, use_cache=False)
        payload = analyze_trip(
            origin_input=PlaceInput(label="Dallas, TX", lat=32.7767, lon=-96.797),
            destination_input=PlaceInput(label="Denver, CO", lat=39.7392, lon=-104.9903),
            departure_time_raw=dep_iso,
            load_lb=42_000,
            router=router,
            weather_provider=weather,
        )

    assert payload["weather_unavailable"] is True
    assert len(payload["routes"]) == 2
    assert len(payload["routes"][0]["checkpoints"]) <= 8
    assert all(cp["risk_label"] == "unknown" for cp in payload["routes"][0]["checkpoints"])
    assert any("weather forecasts temporarily unavailable" in w.lower() for w in payload["warnings"])



