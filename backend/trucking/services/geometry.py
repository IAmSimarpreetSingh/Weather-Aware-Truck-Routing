from __future__ import annotations

import math
from typing import Sequence

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344
METERS_PER_DEG_LAT = 111_320.0

LatLon = tuple[float, float]


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in miles between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_MILES * c


def cumulative_distances_miles(coords: Sequence[LatLon]) -> list[float]:
    """Return cumulative distance in miles for each vertex in a polyline."""
    if not coords:
        return []
    cum = [0.0]
    total = 0.0
    for i in range(1, len(coords)):
        total += haversine_miles(
            coords[i - 1][0], coords[i - 1][1], coords[i][0], coords[i][1]
        )
        cum.append(total)
    return cum


def interpolate_point_at_distance(
    coords: Sequence[LatLon], cum_dists: Sequence[float], target_mile: float
) -> LatLon:
    """Linearly interpolate a (lat, lon) coordinate at target_mile along a polyline."""
    if not coords:
        raise ValueError("Cannot interpolate along an empty coordinate sequence.")
    if len(coords) == 1 or target_mile <= 0.0:
        return coords[0]
    if target_mile >= cum_dists[-1]:
        return coords[-1]

    # Binary search for the segment containing target_mile
    lo = 0
    hi = len(cum_dists) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if cum_dists[mid] <= target_mile:
            lo = mid
        else:
            hi = mid

    seg_start = cum_dists[lo]
    seg_end = cum_dists[hi]
    seg_len = seg_end - seg_start
    if seg_len <= 1e-12:
        return coords[lo]
    t = (target_mile - seg_start) / seg_len
    lat = coords[lo][0] + t * (coords[hi][0] - coords[lo][0])
    lon = coords[lo][1] + t * (coords[hi][1] - coords[lo][1])
    return (lat, lon)


def _to_local_meters(
    lat: float, lon: float, ref_lat: float, ref_lon: float
) -> tuple[float, float]:
    cos_lat = max(0.01, math.cos(math.radians(ref_lat)))
    x = (lon - ref_lon) * METERS_PER_DEG_LAT * cos_lat
    y = (lat - ref_lat) * METERS_PER_DEG_LAT
    return (x, y)


def _perpendicular_distance_sq(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return (px - proj_x) ** 2 + (py - proj_y) ** 2


def simplify_route(
    coords: Sequence[LatLon], tolerance_meters: float = 50.0, decimals: int = 5
) -> list[LatLon]:
    """Simplify polyline with iterative Douglas-Peucker (~50 m) and round coords."""
    if not coords:
        return []
    if len(coords) <= 2:
        return [(round(lat, decimals), round(lon, decimals)) for lat, lon in coords]

    ref_lat, ref_lon = coords[0]
    projected = [_to_local_meters(lat, lon, ref_lat, ref_lon) for lat, lon in coords]
    tol_sq = tolerance_meters * tolerance_meters

    keep = [False] * len(coords)
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, len(coords) - 1)]

    while stack:
        start_idx, end_idx = stack.pop()
        if end_idx <= start_idx + 1:
            continue
        ax, ay = projected[start_idx]
        bx, by = projected[end_idx]
        max_dist_sq = -1.0
        farthest_idx = -1
        for i in range(start_idx + 1, end_idx):
            px, py = projected[i]
            dist_sq = _perpendicular_distance_sq(px, py, ax, ay, bx, by)
            if dist_sq > max_dist_sq:
                max_dist_sq = dist_sq
                farthest_idx = i
        if max_dist_sq > tol_sq and farthest_idx != -1:
            keep[farthest_idx] = True
            stack.append((start_idx, farthest_idx))
            stack.append((farthest_idx, end_idx))

    return [
        (round(coords[i][0], decimals), round(coords[i][1], decimals))
        for i in range(len(coords))
        if keep[i]
    ]


def point_to_polyline_distance_miles(
    lat: float, lon: float, polyline: Sequence[LatLon]
) -> float:
    """Return minimum approximate distance in miles from a point to a polyline."""
    if not polyline:
        return float("inf")
    if len(polyline) == 1:
        return haversine_miles(lat, lon, polyline[0][0], polyline[0][1])

    px, py = _to_local_meters(lat, lon, lat, lon)
    min_dist_sq = float("inf")
    prev_x, prev_y = _to_local_meters(polyline[0][0], polyline[0][1], lat, lon)
    for idx in range(1, len(polyline)):
        cur_x, cur_y = _to_local_meters(polyline[idx][0], polyline[idx][1], lat, lon)
        dist_sq = _perpendicular_distance_sq(px, py, prev_x, prev_y, cur_x, cur_y)
        if dist_sq < min_dist_sq:
            min_dist_sq = dist_sq
        prev_x, prev_y = cur_x, cur_y
    return math.sqrt(min_dist_sq) / METERS_PER_MILE
