from __future__ import annotations

import hashlib
import logging
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from typing import Any, Sequence

import httpx
from django.conf import settings
from django.core.cache import cache

from ..services.geometry import (
    METERS_PER_MILE,
    haversine_miles,
    point_to_polyline_distance_miles,
)
from .base import (
    GeocodeCandidate,
    NoRouteFoundError,
    ProviderAuthError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitError,
    RawRoute,
    request_json_with_retry,
)

logger = logging.getLogger(__name__)

_METERS_TO_MILES = 1.0 / METERS_PER_MILE
_LB_TO_METRIC_TONNES = 0.000453592
_SHORT_ROUTE_ALTERNATIVES_MAX_MILES = 60.0
_DUPLICATE_DISTANCE_MILES = 200.0 / METERS_PER_MILE
_DUPLICATE_RATIO_THRESHOLD = 0.90
GEOCODE_CACHE_TTL_SECONDS = 30 * 24 * 3600
ROUTE_CACHE_TTL_SECONDS = 3600


def _sample_points(
    coords: Sequence[tuple[float, float]], max_samples: int = 80
) -> list[tuple[float, float]]:
    if len(coords) <= max_samples:
        return list(coords)
    step = (len(coords) - 1) / (max_samples - 1)
    return [coords[int(round(i * step))] for i in range(max_samples)]


def is_duplicate_route(
    candidate_coords: Sequence[tuple[float, float]],
    existing_coords: Sequence[tuple[float, float]],
    *,
    ratio_threshold: float = _DUPLICATE_RATIO_THRESHOLD,
    tolerance_miles: float = _DUPLICATE_DISTANCE_MILES,
) -> bool:
    """Return True if >90% of one route's sampled points lie within ~200 m of the other."""
    if not candidate_coords or not existing_coords:
        return False

    def _fraction_within(a: Sequence[tuple[float, float]], b: Sequence[tuple[float, float]]) -> float:
        sampled = _sample_points(a)
        hits = sum(
            1
            for lat, lon in sampled
            if point_to_polyline_distance_miles(lat, lon, b) <= tolerance_miles
        )
        return hits / len(sampled)

    return (
        _fraction_within(candidate_coords, existing_coords) > ratio_threshold
        or _fraction_within(existing_coords, candidate_coords) > ratio_threshold
    )


def _is_no_route_or_restriction_error(exc: ProviderError) -> bool:
    if exc.status_code in {401, 403, 410, 504}:
        return False
    msg = f"{exc} {exc.upstream_detail}".lower()
    return (
        exc.status_code in {400, 404, 422}
        or "2009" in msg
        or "2010" in msg
        or "route could not be found" in msg
        or "restriction" in msg
        or "weight" in msg
    )


def _build_profile_from_segments(
    feature: dict[str, Any],
    coords: Sequence[tuple[float, float]],
) -> tuple[float, float, list[tuple[float, float]] | None]:
    """Extract total distance (mi), duration (s), and cumulative (mi, s) profile."""
    props = feature.get("properties") or {}
    summary = props.get("summary") or {}
    segments = props.get("segments") or []

    profile: list[tuple[float, float]] = [(0.0, 0.0)]
    cum_miles = 0.0
    cum_seconds = 0.0
    max_wp_idx = len(coords) - 1
    has_steps = False

    for seg in segments:
        steps = seg.get("steps") or []
        if steps:
            has_steps = True
            for step in steps:
                dist_m = float(step.get("distance", 0.0))
                dur_s = float(step.get("duration", 0.0))
                way_pts = step.get("way_points") or []
                cum_miles += dist_m * _METERS_TO_MILES
                cum_seconds += dur_s
                if len(way_pts) == 2 and 0 <= int(way_pts[1]) <= max_wp_idx:
                    profile.append((cum_miles, cum_seconds))
                else:
                    profile.append((cum_miles, cum_seconds))
        else:
            cum_miles += float(seg.get("distance", 0.0)) * _METERS_TO_MILES
            cum_seconds += float(seg.get("duration", 0.0))
            profile.append((cum_miles, cum_seconds))

    total_miles = (
        float(summary["distance"]) * _METERS_TO_MILES
        if summary.get("distance") is not None
        else cum_miles
    )
    total_seconds = (
        float(summary["duration"])
        if summary.get("duration") is not None
        else cum_seconds
    )

    if has_steps and len(profile) >= 2 and profile[-1][0] > 0:
        return total_miles, total_seconds, profile
    if len(segments) >= 2 and len(profile) >= 2 and profile[-1][0] > 0:
        return total_miles, total_seconds, profile
    return total_miles, total_seconds, None


class OrsGeocodingProvider:
    """OpenRouteService Pelias geocoding adapter with 30-day cache."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        client: httpx.Client | None = None,
        timeout: float | None = None,
        connect_timeout: float | None = None,
        use_cache: bool = True,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.ORS_API_KEY
        raw_base = base_url if base_url is not None else settings.ORS_GEOCODE_BASE_URL
        self.base_url = raw_base.rstrip("/")
        self._client = client
        self.timeout = timeout if timeout is not None else settings.ORS_TIMEOUT_SECONDS
        self.connect_timeout = (
            connect_timeout
            if connect_timeout is not None
            else settings.CONNECT_TIMEOUT_SECONDS
        )
        self.use_cache = use_cache

    def geocode(self, query: str, limit: int = 5) -> list[GeocodeCandidate]:
        cleaned = " ".join(query.strip().split())
        if not cleaned:
            return []
        if not self.api_key:
            raise ProviderError("ORS_API_KEY is not configured in backend/.env.")

        digest = hashlib.sha256(f"{cleaned.lower()}:{limit}".encode("utf-8")).hexdigest()[:24]
        cache_key = f"geocode:ors:v1:{digest}"
        if self.use_cache:
            cached = cache.get(cache_key)
            if cached is not None:
                return [GeocodeCandidate(**item) for item in cached]

        url = f"{self.base_url}/search"
        params = {"api_key": self.api_key, "text": cleaned, "size": limit}
        if self._client is not None:
            data = request_json_with_retry(
                self._client,
                "GET",
                url,
                params=params,
                timeout=self.timeout,
                connect_timeout=self.connect_timeout,
                provider_label="OpenRouteService",
                operation="geocoding",
            )
        else:
            with httpx.Client() as client:
                data = request_json_with_retry(
                    client,
                    "GET",
                    url,
                    params=params,
                    timeout=self.timeout,
                    connect_timeout=self.connect_timeout,
                    provider_label="OpenRouteService",
                    operation="geocoding",
                )
        results = self.parse_response(data)
        if self.use_cache:
            cache.set(
                cache_key,
                [
                    {"label": c.label, "lat": c.lat, "lon": c.lon, "country": c.country}
                    for c in results
                ],
                timeout=GEOCODE_CACHE_TTL_SECONDS,
            )
        return results

    @staticmethod
    def parse_response(data: dict[str, Any]) -> list[GeocodeCandidate]:
        features = data.get("features") or []
        results: list[GeocodeCandidate] = []
        for feat in features:
            coords = (feat.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            props = feat.get("properties") or {}
            label = str(props.get("label") or props.get("name") or f"{lat:.4f}, {lon:.4f}")
            country = str(props.get("country_a") or props.get("country") or "")
            results.append(GeocodeCandidate(label=label, lat=lat, lon=lon, country=country))
        return results


class OrsRoutingProvider:
    """OpenRouteService driving-hgv GeoJSON routing adapter."""

    PROVIDER_NAME = "openrouteservice"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        client: httpx.Client | None = None,
        timeout: float | None = None,
        connect_timeout: float | None = None,
        total_budget_seconds: float | None = None,
        max_workers: int = 2,
        use_cache: bool = True,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.ORS_API_KEY
        raw_base = base_url if base_url is not None else settings.ORS_BASE_URL
        self.base_url = raw_base.rstrip("/")
        self._client = client
        self.timeout = timeout if timeout is not None else settings.ORS_TIMEOUT_SECONDS
        self.connect_timeout = (
            connect_timeout
            if connect_timeout is not None
            else settings.CONNECT_TIMEOUT_SECONDS
        )
        self.total_budget_seconds = (
            total_budget_seconds
            if total_budget_seconds is not None
            else settings.ORS_TOTAL_BUDGET_SECONDS
        )
        self.max_workers = max(1, min(2, max_workers))
        self.use_cache = use_cache
        self.last_request_timings: list[dict[str, Any]] = []
        self.last_partial_warning: str | None = None

    @staticmethod
    def _route_cache_key(
        origin: tuple[float, float],
        destination: tuple[float, float],
        load_lb: float,
        alternatives: int,
    ) -> str:
        load_bucket_lb = int(round(load_lb / 1000.0)) * 1000
        key_raw = (
            f"ors:{origin[0]:.4f},{origin[1]:.4f}->"
            f"{destination[0]:.4f},{destination[1]:.4f}:{load_bucket_lb}:{alternatives}"
        )
        digest = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:24]
        return f"routes:v2:openrouteservice:{digest}"

    @property
    def directions_url(self) -> str:
        return f"{self.base_url}/v2/directions/driving-hgv/geojson"

    def _build_body(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        preference: str,
        weight_tonnes: float | None,
        avoid_features: list[str] | None = None,
        alternative_routes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # Omit turn-by-turn text instructions & extra_info to keep long-haul ORS responses fast/small;
        # geometry, summary, and segments remain intact.
        body: dict[str, Any] = {
            "coordinates": [
                [origin[1], origin[0]],
                [destination[1], destination[0]],
            ],
            "preference": preference,
            "instructions": False,
        }
        if alternative_routes is not None:
            body["alternative_routes"] = alternative_routes

        options: dict[str, Any] = {"vehicle_type": "hgv"}
        if weight_tonnes is not None and weight_tonnes > 0:
            options["profile_params"] = {
                "restrictions": {"weight": round(weight_tonnes, 2)}
            }
        if avoid_features:
            options["avoid_features"] = avoid_features
        body["options"] = options
        return body

    def _post(self, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        headers = {
            "Authorization": self.api_key,
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json, application/geo+json",
        }
        if self._client is not None:
            return request_json_with_retry(
                self._client,
                "POST",
                self.directions_url,
                headers=headers,
                json=body,
                timeout=timeout_s,
                connect_timeout=self.connect_timeout,
                retries=1,
                rate_limit_retries=2,
                provider_label="OpenRouteService",
                operation="routing",
            )
        with httpx.Client() as client:
            return request_json_with_retry(
                client,
                "POST",
                self.directions_url,
                headers=headers,
                json=body,
                timeout=timeout_s,
                connect_timeout=self.connect_timeout,
                retries=1,
                rate_limit_retries=2,
                provider_label="OpenRouteService",
                operation="routing",
            )

    def _parse_geojson(
        self,
        data: dict[str, Any],
        label_prefix: str,
        warnings: tuple[str, ...] = (),
    ) -> list[RawRoute]:
        features = data.get("features") or []
        routes: list[RawRoute] = []
        for idx, feat in enumerate(features):
            geom = feat.get("geometry") or {}
            raw_coords = geom.get("coordinates") or []
            coords = [(float(c[1]), float(c[0])) for c in raw_coords if len(c) >= 2]
            if len(coords) < 2:
                continue
            dist_miles, dur_seconds, profile = _build_profile_from_segments(feat, coords)
            suffix = f" #{idx + 1}" if len(features) > 1 else ""
            routes.append(
                RawRoute(
                    route_id=f"ors-{len(routes) + 1}",
                    summary=f"{label_prefix}{suffix} ({dist_miles:.0f} mi)",
                    distance_miles=dist_miles,
                    duration_seconds=dur_seconds,
                    coordinates=coords,
                    distance_duration_profile=profile,
                    provider_name=self.PROVIDER_NAME,
                    warnings=warnings,
                )
            )
        return routes

    def _fetch_variant(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        preference: str,
        label_prefix: str,
        weight_tonnes: float | None,
        deadline: float,
        timings_sink: list[dict[str, Any]],
        avoid_features: list[str] | None = None,
        alternative_routes: dict[str, Any] | None = None,
    ) -> list[RawRoute]:
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            raise ProviderTimeoutError(
                f"OpenRouteService routing exceeded total budget of {self.total_budget_seconds:g} s",
                status_code=504,
                provider_label="OpenRouteService",
            )
        req_timeout = min(self.timeout, remaining)
        tag = f"{preference}+no_hwy" if avoid_features else (
            "alternative_routes" if alternative_routes else preference
        )
        t0 = time.perf_counter()
        body = self._build_body(
            origin,
            destination,
            preference=preference,
            weight_tonnes=weight_tonnes,
            avoid_features=avoid_features,
            alternative_routes=alternative_routes,
        )
        try:
            data = self._post(body, timeout_s=req_timeout)
            parsed = self._parse_geojson(data, label_prefix)
            if parsed:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                timings_sink.append({"variant": tag, "elapsed_ms": elapsed_ms, "status": "ok", "routes": len(parsed)})
                logger.info("ORS variant=%s elapsed=%.1fms routes=%d", tag, elapsed_ms, len(parsed))
                return parsed
            if weight_tonnes is not None and weight_tonnes > 0:
                rem2 = deadline - time.monotonic()
                if rem2 > 0.5:
                    no_weight_body = self._build_body(
                        origin,
                        destination,
                        preference=preference,
                        weight_tonnes=None,
                        avoid_features=avoid_features,
                        alternative_routes=alternative_routes,
                    )
                    data_retry = self._post(no_weight_body, timeout_s=min(self.timeout, rem2))
                    warn = (
                        f"Truck weight restriction ({weight_tonnes:.1f} t) could not be "
                        "satisfied; route computed without weight restriction.",
                    )
                    res = self._parse_geojson(data_retry, label_prefix, warnings=warn)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    timings_sink.append({"variant": f"{tag}:no_weight", "elapsed_ms": elapsed_ms, "status": "ok", "routes": len(res)})
                    return res
            return []
        except (RateLimitError, ProviderAuthError, ProviderTimeoutError) as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            timings_sink.append({"variant": tag, "elapsed_ms": elapsed_ms, "status": type(exc).__name__})
            raise
        except ProviderError as exc:
            if (
                weight_tonnes is not None
                and weight_tonnes > 0
                and _is_no_route_or_restriction_error(exc)
            ):
                rem2 = deadline - time.monotonic()
                if rem2 <= 0.5:
                    raise ProviderTimeoutError(
                        f"OpenRouteService routing exceeded total budget of {self.total_budget_seconds:g} s",
                        status_code=504,
                        provider_label="OpenRouteService",
                    ) from exc
                logger.info(
                    "ORS rejected weight=%.2f t (%s); retrying once without weight restriction.",
                    weight_tonnes,
                    exc,
                )
                no_weight_body = self._build_body(
                    origin,
                    destination,
                    preference=preference,
                    weight_tonnes=None,
                    avoid_features=avoid_features,
                    alternative_routes=alternative_routes,
                )
                try:
                    data_retry = self._post(no_weight_body, timeout_s=min(self.timeout, rem2))
                    warn = (
                        f"Truck weight restriction ({weight_tonnes:.1f} t) was not "
                        "applied because no compliant route was found.",
                    )
                    res = self._parse_geojson(data_retry, label_prefix, warnings=warn)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    timings_sink.append({"variant": f"{tag}:no_weight", "elapsed_ms": elapsed_ms, "status": "ok", "routes": len(res)})
                    return res
                except (RateLimitError, ProviderAuthError, ProviderTimeoutError):
                    raise
                except ProviderError as retry_exc:
                    if _is_no_route_or_restriction_error(retry_exc):
                        return []
                    raise
            if alternative_routes is not None and _is_no_route_or_restriction_error(exc):
                return []
            if _is_no_route_or_restriction_error(exc):
                return []
            raise

    @staticmethod
    def _deduplicate_append(
        distinct: list[RawRoute], incoming: Sequence[RawRoute], target: int
    ) -> None:
        for route in incoming:
            if len(distinct) >= target:
                break
            if any(is_duplicate_route(route.coordinates, ex.coordinates) for ex in distinct):
                continue
            distinct.append(
                RawRoute(
                    route_id=f"route-{len(distinct) + 1}",
                    summary=route.summary,
                    distance_miles=route.distance_miles,
                    duration_seconds=route.duration_seconds,
                    coordinates=route.coordinates,
                    distance_duration_profile=route.distance_duration_profile,
                    provider_name=route.provider_name or OrsRoutingProvider.PROVIDER_NAME,
                    warnings=route.warnings,
                )
            )

    def fetch_routes(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        load_lb: float,
        departure_utc: datetime,
        alternatives: int = 2,
    ) -> list[RawRoute]:
        if not self.api_key:
            raise ProviderAuthError("ORS_API_KEY is not configured in backend/.env.")

        cache_key = self._route_cache_key(origin, destination, load_lb, alternatives)
        if self.use_cache:
            cached = cache.get(cache_key)
            if cached is not None:
                self.last_request_timings = []
                self.last_partial_warning = None
                return [
                    RawRoute(
                        route_id=item["route_id"],
                        summary=item["summary"],
                        distance_miles=item["distance_miles"],
                        duration_seconds=item["duration_seconds"],
                        coordinates=[tuple(pt) for pt in item["coordinates"]],
                        distance_duration_profile=(
                            [tuple(pt) for pt in item["distance_duration_profile"]]
                            if item.get("distance_duration_profile")
                            else None
                        ),
                        provider_name=item.get("provider_name") or self.PROVIDER_NAME,
                        warnings=tuple(item.get("warnings") or ()),
                    )
                    for item in cached
                ]

        target_count = max(1, min(3, alternatives + 1))
        weight_tonnes = load_lb * _LB_TO_METRIC_TONNES if load_lb > 0 else None
        straight_miles = haversine_miles(origin[0], origin[1], destination[0], destination[1])

        deadline = time.monotonic() + self.total_budget_seconds
        timings: list[dict[str, Any]] = []
        distinct: list[RawRoute] = []
        partial_warning: str | None = None
        first_error: Exception | None = None

        # 1. On short corridors (<60 mi straight-line), try ORS alternative_routes first
        if straight_miles < _SHORT_ROUTE_ALTERNATIVES_MAX_MILES and target_count > 1:
            try:
                alt_routes = self._fetch_variant(
                    origin,
                    destination,
                    preference="recommended",
                    label_prefix="HGV Recommended",
                    weight_tonnes=weight_tonnes,
                    deadline=deadline,
                    timings_sink=timings,
                    alternative_routes={
                        "target_count": target_count,
                        "weight_factor": 1.6,
                        "share_factor": 0.6,
                    },
                )
                self._deduplicate_append(distinct, alt_routes, target_count)
            except (ProviderTimeoutError, RateLimitError, ProviderAuthError, ProviderError) as exc:
                first_error = first_error or exc
                if isinstance(exc, ProviderAuthError):
                    raise

        # 2. Query fast HGV preference variants first (recommended + shortest concurrently at <= 2)
        saw_timeout = False
        if len(distinct) < target_count:
            pref_specs = [
                ("recommended", "HGV Recommended"),
                ("shortest", "HGV Shortest"),
            ]
            first_batch = pref_specs[: min(2, target_count)]
            if self.max_workers > 1 and self._client is None and len(first_batch) > 1:
                pool = ThreadPoolExecutor(max_workers=self.max_workers)
                try:
                    futures = {
                        pool.submit(
                            self._fetch_variant,
                            origin,
                            destination,
                            preference=spec[0],
                            label_prefix=spec[1],
                            weight_tonnes=weight_tonnes,
                            deadline=deadline,
                            timings_sink=timings,
                        ): spec[0]
                        for spec in first_batch
                    }
                    pending = set(futures.keys())
                    while pending:
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            saw_timeout = True
                            break
                        done, pending = wait(pending, timeout=rem, return_when=FIRST_COMPLETED)
                        if not done:
                            saw_timeout = True
                            break
                        for fut in done:
                            try:
                                res = fut.result()
                                self._deduplicate_append(distinct, res, target_count)
                            except Exception as exc:  # noqa: BLE001
                                first_error = first_error or exc
                                if isinstance(exc, ProviderTimeoutError):
                                    saw_timeout = True
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
            else:
                for spec in first_batch:
                    if time.monotonic() >= deadline:
                        saw_timeout = True
                        break
                    try:
                        res = self._fetch_variant(
                            origin,
                            destination,
                            preference=spec[0],
                            label_prefix=spec[1],
                            weight_tonnes=weight_tonnes,
                            deadline=deadline,
                            timings_sink=timings,
                        )
                        self._deduplicate_append(distinct, res, target_count)
                    except (ProviderTimeoutError, RateLimitError, ProviderAuthError, ProviderError) as exc:
                        first_error = first_error or exc
                        if isinstance(exc, ProviderAuthError):
                            raise
                        if isinstance(exc, ProviderTimeoutError):
                            saw_timeout = True

        # 3. Avoid highways before trying 'fastest' (public HGV 'fastest' often times out on long routes)
        if len(distinct) < target_count and target_count > 1:
            if time.monotonic() + 1.0 < deadline:
                try:
                    no_hwy = self._fetch_variant(
                        origin,
                        destination,
                        preference="recommended",
                        label_prefix="HGV Non-Highway",
                        weight_tonnes=weight_tonnes,
                        deadline=deadline,
                        timings_sink=timings,
                        avoid_features=["highways"],
                    )
                    self._deduplicate_append(distinct, no_hwy, target_count)
                except (ProviderTimeoutError, RateLimitError, ProviderAuthError, ProviderError) as exc:
                    first_error = first_error or exc
                    if isinstance(exc, ProviderAuthError):
                        raise
                    if isinstance(exc, ProviderTimeoutError):
                        saw_timeout = True
            elif distinct:
                saw_timeout = True

        # 4. Last fallback variant: 'fastest' only if we still need more distinct routes and have budget
        if len(distinct) < target_count and target_count > 2:
            if time.monotonic() + 1.0 < deadline:
                try:
                    fastest_routes = self._fetch_variant(
                        origin,
                        destination,
                        preference="fastest",
                        label_prefix="HGV Fastest",
                        weight_tonnes=weight_tonnes,
                        deadline=deadline,
                        timings_sink=timings,
                    )
                    self._deduplicate_append(distinct, fastest_routes, target_count)
                except (ProviderTimeoutError, RateLimitError, ProviderAuthError, ProviderError) as exc:
                    first_error = first_error or exc
                    if isinstance(exc, ProviderAuthError):
                        raise
                    if isinstance(exc, ProviderTimeoutError):
                        saw_timeout = True
            elif distinct:
                saw_timeout = True

        if saw_timeout and distinct and len(distinct) < target_count:
            partial_warning = (
                "Timed out waiting for all OpenRouteService variants; "
                "showing partial routes obtained within budget."
            )

        self.last_request_timings = timings
        self.last_partial_warning = partial_warning if distinct else None

        if not distinct:
            if first_error is not None:
                raise first_error
            raise NoRouteFoundError("No truck routes returned by OpenRouteService.")

        if self.use_cache and not partial_warning:
            cache.set(
                cache_key,
                [
                    {
                        "route_id": r.route_id,
                        "summary": r.summary,
                        "distance_miles": r.distance_miles,
                        "duration_seconds": r.duration_seconds,
                        "coordinates": r.coordinates,
                        "distance_duration_profile": r.distance_duration_profile,
                        "provider_name": r.provider_name,
                        "warnings": list(r.warnings),
                    }
                    for r in distinct
                ],
                timeout=ROUTE_CACHE_TTL_SECONDS,
            )

        return distinct
