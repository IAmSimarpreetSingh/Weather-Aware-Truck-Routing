from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

from django.conf import settings
from django.core.cache import cache
from timezonefinder import TimezoneFinder

from ..providers.base import (
    GeocodeCandidate,
    GeocodingProvider,
    NoRouteFoundError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitError,
    RoutingProvider,
    WeatherProvider,
)
from ..providers.openmeteo import (
    OpenMeteoWeatherProvider,
    round_weather_coord,
)
from ..providers.ors import OrsGeocodingProvider, OrsRoutingProvider
from .checkpoints import build_checkpoints
from .eta import compute_checkpoint_etas, interpolate_weather_at_eta
from .geometry import cumulative_distances_miles, simplify_route
from .heatmap import build_heatmap_grid, compute_heatmap_payload
from .ranking import CheckpointRiskRecord, rank_routes, summarize_route_risk
from .risk import LEVEL_LABELS, LEVEL_UNKNOWN, classify

ANALYSIS_CACHE_TTL_SECONDS = 3600  # 1 hour
_TF = TimezoneFinder(in_memory=True)


class TripValidationError(Exception):
    """Raised when trip input validation fails (HTTP 400)."""


@dataclass(frozen=True, slots=True)
class PlaceInput:
    label: str
    lat: float | None = None
    lon: float | None = None


def _resolve_place(
    place: PlaceInput, geocoder: GeocodingProvider, role: str
) -> GeocodeCandidate:
    if place.lat is not None and place.lon is not None:
        return GeocodeCandidate(
            label=place.label or f"{place.lat:.4f}, {place.lon:.4f}",
            lat=float(place.lat),
            lon=float(place.lon),
        )
    candidates = geocoder.geocode(place.label, limit=1)
    if not candidates:
        raise TripValidationError(f"Could not geocode {role}: {place.label!r}.")
    return candidates[0]


def _resolve_timezone(lat: float, lon: float) -> str:
    tz_name = _TF.timezone_at(lat=lat, lng=lon)
    return tz_name or "UTC"


def _resolve_origin_timezone(lat: float, lon: float) -> str:
    return _resolve_timezone(lat, lon)


def _parse_departure_in_origin_tz(
    raw_departure: str, origin_tz_name: str
) -> tuple[datetime, datetime]:
    """Read departure in origin's local time (if naive) and convert to UTC."""
    text = raw_departure.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise TripValidationError(f"Invalid departure_time format: {raw_departure!r}") from exc

    origin_tz = ZoneInfo(origin_tz_name)
    if parsed.tzinfo is None:
        local_dt = parsed.replace(tzinfo=origin_tz)
    else:
        local_dt = parsed.astimezone(origin_tz)
    utc_dt = local_dt.astimezone(timezone.utc)
    return local_dt, utc_dt


def _serialize_risk_label(level: int | None) -> str:
    if level is None or level == LEVEL_UNKNOWN:
        return "unknown"
    return LEVEL_LABELS[level]


def analyze_trip(
    *,
    origin_input: PlaceInput,
    destination_input: PlaceInput,
    departure_time_raw: str,
    load_lb: float,
    now_utc: datetime | None = None,
    geocoder: GeocodingProvider | None = None,
    router: RoutingProvider | None = None,
    weather_provider: WeatherProvider | None = None,
) -> dict[str, Any]:
    """Execute the full weather-aware truck routing pipeline and cache the heatmap."""
    if load_lb < 0:
        raise TripValidationError("load_lb must be non-negative.")

    t_total0 = time.perf_counter()
    geocoder_inst = geocoder or OrsGeocodingProvider()
    router_inst = router or OrsRoutingProvider()

    t_geo0 = time.perf_counter()
    origin = _resolve_place(origin_input, geocoder_inst, "origin")
    destination = _resolve_place(destination_input, geocoder_inst, "destination")
    geocode_ms = (time.perf_counter() - t_geo0) * 1000.0

    origin_tz_name = _resolve_timezone(origin.lat, origin.lon)
    destination_tz_name = _resolve_timezone(destination.lat, destination.lon)
    departure_local, departure_utc = _parse_departure_in_origin_tz(
        departure_time_raw, origin_tz_name
    )

    ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    horizon_days = settings.FORECAST_HORIZON_DAYS
    horizon_end_utc = ref_now.replace(minute=0, second=0, microsecond=0) + timedelta(
        days=horizon_days
    )

    grace_cutoff = ref_now - timedelta(minutes=5)
    if departure_utc < grace_cutoff:
        raise TripValidationError("Departure time cannot be in the past.")
    if departure_utc < ref_now:
        departure_utc = ref_now
        departure_local = departure_utc.astimezone(ZoneInfo(origin_tz_name))
    if departure_utc > horizon_end_utc:
        raise TripValidationError(
            f"Departure time exceeds the {horizon_days}-day weather forecast horizon."
        )

    t_route0 = time.perf_counter()
    raw_routes = router_inst.fetch_routes(
        origin=(origin.lat, origin.lon),
        destination=(destination.lat, destination.lon),
        load_lb=load_lb,
        departure_utc=departure_utc,
        alternatives=2,
    )
    route_warnings: list[str] = []
    partial_w = getattr(router_inst, "last_partial_warning", None)
    if partial_w:
        route_warnings.append(partial_w)
    ors_request_timings = list(getattr(router_inst, "last_request_timings", ()) or ())
    routing_ms = (time.perf_counter() - t_route0) * 1000.0
    if not raw_routes:
        raise NoRouteFoundError("No routes available between origin and destination.")

    routes_to_evaluate = raw_routes[:3]
    simplified_routes: list[dict[str, Any]] = []
    all_weather_points: list[tuple[float, float]] = []

    raw_vertex_count = 0
    simplified_vertex_count = 0

    for idx, raw_route in enumerate(routes_to_evaluate):
        raw_vertex_count += len(raw_route.coordinates)
        simplified = simplify_route(
            raw_route.coordinates, tolerance_meters=50.0, decimals=5
        )
        simplified_vertex_count += len(simplified)

        checkpoints = build_checkpoints(simplified)
        poly_miles = cumulative_distances_miles(simplified)[-1]
        distance_miles = raw_route.distance_miles or poly_miles
        if poly_miles > 0 and checkpoints:
            # Align checkpoint miles/cells cleanly with provider distance if slightly different
            scale = distance_miles / poly_miles
            if abs(scale - 1.0) > 1e-4:
                from .checkpoints import Checkpoint

                checkpoints = [
                    Checkpoint(
                        index=cp.index,
                        lat=cp.lat,
                        lon=cp.lon,
                        mile=round(cp.mile * scale, 3),
                        cell_miles=cp.cell_miles * scale,
                    )
                    for cp in checkpoints
                ]

        etas = compute_checkpoint_etas(
            departure_utc=departure_utc,
            checkpoints=checkpoints,
            total_distance_miles=distance_miles,
            total_duration_seconds=raw_route.duration_seconds,
            distance_duration_profile=raw_route.distance_duration_profile,
        )
        for cp in checkpoints:
            all_weather_points.append((cp.lat, cp.lon))

        simplified_routes.append(
            {
                "route_id": raw_route.route_id or f"route-{idx + 1}",
                "summary": raw_route.summary,
                "distance_miles": distance_miles,
                "duration_seconds": raw_route.duration_seconds,
                "coordinates": simplified,
                "checkpoints": checkpoints,
                "etas": etas,
                "provider_warnings": list(raw_route.warnings),
                "provider_name": raw_route.provider_name,
            }
        )

    grid_points = build_heatmap_grid(
        [r["coordinates"] for r in simplified_routes],
        buffer_miles=25.0,
        spacing_miles=10.0,
        max_points=250,
    )
    all_weather_points.extend(grid_points)

    weather_inst = weather_provider or OpenMeteoWeatherProvider()

    max_eta_utc = max(
        (eta for r in simplified_routes for eta in r["etas"]),
        default=departure_utc,
    )
    max_needed_utc = max(
        max_eta_utc,
        departure_utc.replace(minute=0, second=0, microsecond=0)
        + timedelta(hours=settings.HEATMAP_HORIZON_HOURS),
    )
    needed_days = min(
        horizon_days,
        max(
            3,
            int(-(-(max_needed_utc - ref_now).total_seconds() // 86400)) + 1,
        ),
    )

    t_weather0 = time.perf_counter()
    weather_unavailable = False
    weather_warning: str | None = None
    try:
        forecasts_by_coord = weather_inst.fetch_hourly(
            all_weather_points, forecast_days=needed_days
        )
    except (RateLimitError, ProviderTimeoutError, ProviderError) as exc:
        weather_unavailable = True
        forecasts_by_coord = {}
        weather_warning = (
            f"Weather forecasts temporarily unavailable ({exc}); "
            "showing routes without weather risk scoring."
        )
        logger.warning(
            "Weather fetch failed cleanly; continuing without weather scoring: %s",
            exc,
        )
    weather_ms = (time.perf_counter() - t_weather0) * 1000.0

    t_score0 = time.perf_counter()
    wind_basis = settings.WIND_BASIS
    origin_tz = ZoneInfo(origin_tz_name)
    destination_tz = ZoneInfo(destination_tz_name)
    evaluated_metrics = []
    serialized_routes_by_id: dict[str, dict[str, Any]] = {}
    any_beyond_horizon = False

    for r in simplified_routes:
        cp_records: list[CheckpointRiskRecord] = []
        serialized_checkpoints: list[dict[str, Any]] = []
        for cp, eta_utc in zip(r["checkpoints"], r["etas"]):
            forecast = forecasts_by_coord.get(round_weather_coord(cp.lat, cp.lon))
            if forecast is None:
                sample_wind = None
                sample_ws = None
                sample_wg = None
                sample_rain = None
                sample_snow = None
                beyond = False if weather_unavailable else (eta_utc > horizon_end_utc)
            else:
                sample = interpolate_weather_at_eta(
                    eta_utc=eta_utc,
                    hourly_times_utc=forecast.times_utc,
                    wind_speed=forecast.wind_speed_mph,
                    wind_gusts=forecast.wind_gusts_mph,
                    rain=forecast.rain_in_hr,
                    snowfall=forecast.snowfall_in_hr,
                    wind_basis=wind_basis,
                    horizon_end_utc=horizon_end_utc,
                )
                sample_wind = sample.wind_mph
                sample_ws = sample.wind_speed_mph
                sample_wg = sample.wind_gusts_mph
                sample_rain = sample.rain_in_hr
                sample_snow = sample.snow_in_hr
                beyond = sample.beyond_horizon

            if beyond:
                any_beyond_horizon = True

            risk = classify(
                wind=sample_wind,
                rain=sample_rain,
                snow=sample_snow,
                load_lb=load_lb,
            )
            cp_records.append(CheckpointRiskRecord(cell_miles=cp.cell_miles, level=risk.level))

            api_level = None if risk.level == LEVEL_UNKNOWN else risk.level
            serialized_checkpoints.append(
                {
                    "index": cp.index,
                    "lat": cp.lat,
                    "lon": cp.lon,
                    "mile": round(cp.mile, 1),
                    "cell_miles": round(cp.cell_miles, 2),
                    "eta_utc": eta_utc.isoformat().replace("+00:00", "Z"),
                    "eta_local": eta_utc.astimezone(origin_tz).isoformat(),
                    "eta_destination_local": eta_utc.astimezone(destination_tz).isoformat(),
                    "wind_mph": round(sample_wind, 1) if sample_wind is not None else None,
                    "wind_speed_mph": round(sample_ws, 1) if sample_ws is not None else None,
                    "wind_gusts_mph": round(sample_wg, 1) if sample_wg is not None else None,
                    "rain_in_hr": round(sample_rain, 2) if sample_rain is not None else None,
                    "snow_in_hr": round(sample_snow, 2) if sample_snow is not None else None,
                    "risk_level": api_level,
                    "risk_label": _serialize_risk_label(risk.level),
                    "drivers": list(risk.drivers),
                    "load_escalated": risk.load_escalated,
                }
            )

        metrics = summarize_route_risk(
            route_id=r["route_id"],
            summary=r["summary"],
            distance_miles=r["distance_miles"],
            duration_seconds=r["duration_seconds"],
            checkpoints=cp_records,
        )
        evaluated_metrics.append(metrics)

        combined_warnings = list(metrics.warnings) + list(r.get("provider_warnings") or [])
        serialized_routes_by_id[r["route_id"]] = {
            "route_id": metrics.route_id,
            "summary": metrics.summary,
            "distance_miles": round(metrics.distance_miles, 1),
            "duration_seconds": int(round(metrics.duration_seconds)),
            "has_no_travel": metrics.has_no_travel,
            "no_travel_miles": round(metrics.no_travel_miles, 1),
            "severe_miles": round(metrics.severe_miles, 1),
            "high_miles": round(metrics.high_miles, 1),
            "moderate_miles": round(metrics.moderate_miles, 1),
            "low_miles": round(metrics.low_miles, 1),
            "unknown_miles": round(metrics.unknown_miles, 1),
            "unknown_count": metrics.unknown_count,
            "avg_risk": round(metrics.avg_risk, 2),
            "max_risk": metrics.max_risk,
            "max_risk_label": _serialize_risk_label(metrics.max_risk),
            "warnings": combined_warnings,
            # GeoJSON [lon, lat] order for direct MapLibre consumption
            "geometry": {
                "type": "LineString",
                "coordinates": [[lon, lat] for lat, lon in r["coordinates"]],
            },
            "checkpoints": serialized_checkpoints,
        }

    ranking = rank_routes(evaluated_metrics)
    ordered_serialized_routes = [
        serialized_routes_by_id[m.route_id] for m in ranking.ordered_routes
    ]

    routing_provider = "openrouteservice"

    trip_warnings: list[str] = list(route_warnings)
    if weather_warning:
        trip_warnings.append(weather_warning)
    if len(routes_to_evaluate) == 1:
        trip_warnings.append(
            "Only 1 distinct route found from OpenRouteService."
        )
    if any_beyond_horizon and not weather_unavailable:
        trip_warnings.append(
            f"Some later checkpoints arrive beyond the {horizon_days}-day forecast horizon "
            "and are marked unknown."
        )

    analysis_id = uuid.uuid4().hex
    heatmap_payload = compute_heatmap_payload(
        grid_points=grid_points,
        forecasts_by_coord=forecasts_by_coord,
        start_time_utc=departure_utc,
        load_lb=load_lb,
        wind_basis=wind_basis,
        horizon_end_utc=horizon_end_utc,
        hours=settings.HEATMAP_HORIZON_HOURS,
    )
    scoring_ms = (time.perf_counter() - t_score0) * 1000.0
    total_ms = (time.perf_counter() - t_total0) * 1000.0

    logger.info(
        "Analyze timing total=%.1fms geocode=%.1fms routing=%.1fms weather=%.1fms scoring=%.1fms provider=%s ors_reqs=%d",
        total_ms,
        geocode_ms,
        routing_ms,
        weather_ms,
        scoring_ms,
        routing_provider,
        len(ors_request_timings),
    )

    response_payload: dict[str, Any] = {
        "analysis_id": analysis_id,
        "routing_provider": routing_provider,
        "origin": {"label": origin.label, "lat": origin.lat, "lon": origin.lon},
        "destination": {
            "label": destination.label,
            "lat": destination.lat,
            "lon": destination.lon,
        },
        "origin_timezone": origin_tz_name,
        "destination_timezone": destination_tz_name,
        "departure_local": departure_local.isoformat(),
        "departure_utc": departure_utc.isoformat().replace("+00:00", "Z"),
        "forecast_horizon_utc": horizon_end_utc.isoformat().replace("+00:00", "Z"),
        "load_lb": load_lb,
        "wind_basis": wind_basis,
        "recommended_route_id": ranking.recommended_route_id,
        "no_safe_route": ranking.no_safe_route,
        "weather_unavailable": weather_unavailable,
        "recommendation_reason": ranking.reason,
        "warnings": trip_warnings,
        "meta": {
            "raw_vertices": raw_vertex_count,
            "simplified_vertices": simplified_vertex_count,
            "heatmap_points": len(grid_points),
            "timings_ms": {
                "geocode": round(geocode_ms, 1),
                "routing": round(routing_ms, 1),
                "weather": round(weather_ms, 1),
                "scoring": round(scoring_ms, 1),
                "total": round(total_ms, 1),
            },
            "ors_requests": ors_request_timings,
        },
        "routes": ordered_serialized_routes,
    }

    cache.set(
        f"analysis:{analysis_id}",
        {
            "inputs": {
                "origin": response_payload["origin"],
                "destination": response_payload["destination"],
                "departure_utc": response_payload["departure_utc"],
                "load_lb": load_lb,
            },
            "heatmap": heatmap_payload,
            "result": response_payload,
        },
        timeout=ANALYSIS_CACHE_TTL_SECONDS,
    )

    return response_payload
