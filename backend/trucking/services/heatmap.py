from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from ..providers.base import HourlyForecast
from ..providers.openmeteo import round_weather_coord
from .eta import interpolate_weather_at_eta
from .geometry import LatLon, point_to_polyline_distance_miles
from .risk import LEVEL_UNKNOWN, classify

MILES_PER_DEG_LAT = 69.0


def build_heatmap_grid(
    route_polylines: Sequence[Sequence[LatLon]],
    buffer_miles: float = 25.0,
    spacing_miles: float = 10.0,
    max_points: int = 250,
) -> list[tuple[float, float]]:
    """Build a grid ~10 miles apart inside a ~25-mile buffer of all routes, capped near 250 pts."""
    all_pts = [pt for poly in route_polylines for pt in poly]
    if not all_pts:
        return []

    min_lat = min(p[0] for p in all_pts)
    max_lat = max(p[0] for p in all_pts)
    min_lon = min(p[1] for p in all_pts)
    max_lon = max(p[1] for p in all_pts)

    mid_lat = 0.5 * (min_lat + max_lat)
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
    pad_lat = buffer_miles / MILES_PER_DEG_LAT
    pad_lon = buffer_miles / (MILES_PER_DEG_LAT * cos_lat)

    lat_lo = max(-85.0, min_lat - pad_lat)
    lat_hi = min(85.0, max_lat + pad_lat)
    lon_lo = max(-180.0, min_lon - pad_lon)
    lon_hi = min(180.0, max_lon + pad_lon)

    def _sample(step_mi: float) -> list[tuple[float, float]]:
        d_lat = step_mi / MILES_PER_DEG_LAT
        d_lon = step_mi / (MILES_PER_DEG_LAT * cos_lat)
        pts: list[tuple[float, float]] = []
        lat = lat_lo
        while lat <= lat_hi + 1e-9:
            lon = lon_lo
            while lon <= lon_hi + 1e-9:
                min_dist = min(
                    point_to_polyline_distance_miles(lat, lon, poly)
                    for poly in route_polylines
                    if poly
                )
                if min_dist <= buffer_miles:
                    pts.append((round(lat, 5), round(lon, 5)))
                lon += d_lon
            lat += d_lat
        return pts

    step = float(spacing_miles)
    selected = _sample(step)
    while len(selected) > max_points:
        scale = max(1.12, math.sqrt(len(selected) / max_points) * 1.05)
        step *= scale
        selected = _sample(step)

    return selected


def compute_heatmap_payload(
    grid_points: Sequence[tuple[float, float]],
    forecasts_by_coord: dict[tuple[float, float], HourlyForecast],
    start_time_utc: datetime,
    load_lb: float,
    wind_basis: str,
    horizon_end_utc: datetime,
    hours: int = 48,
) -> dict[str, Any]:
    """Evaluate classify() across 48 hours for every grid point.

    Hours beyond horizon_end_utc or with missing forecasts serialize as None (JSON null),
    never -1 and never 0 (Low).
    """
    if start_time_utc.tzinfo is None:
        start_time_utc = start_time_utc.replace(tzinfo=timezone.utc)
    else:
        start_time_utc = start_time_utc.astimezone(timezone.utc)

    start_hour = start_time_utc.replace(minute=0, second=0, microsecond=0)
    compact_points: list[list[Any]] = []

    for lat, lon in grid_points:
        key = round_weather_coord(lat, lon)
        forecast = forecasts_by_coord.get(key)
        levels: list[int | None] = []
        for h in range(hours):
            t_utc = start_hour + timedelta(hours=h)
            if forecast is None or t_utc > horizon_end_utc:
                levels.append(None)
                continue
            sample = interpolate_weather_at_eta(
                eta_utc=t_utc,
                hourly_times_utc=forecast.times_utc,
                wind_speed=forecast.wind_speed_mph,
                wind_gusts=forecast.wind_gusts_mph,
                rain=forecast.rain_in_hr,
                snowfall=forecast.snowfall_in_hr,
                wind_basis=wind_basis,
                horizon_end_utc=horizon_end_utc,
            )
            res = classify(
                wind=sample.wind_mph,
                rain=sample.rain_in_hr,
                snow=sample.snow_in_hr,
                load_lb=load_lb,
            )
            levels.append(None if res.level == LEVEL_UNKNOWN else res.level)
        compact_points.append([lat, lon, levels])

    return {
        "start_time": start_hour.isoformat().replace("+00:00", "Z"),
        "step_hours": 1,
        "points": compact_points,
    }
