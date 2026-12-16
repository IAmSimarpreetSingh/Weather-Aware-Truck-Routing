from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .geometry import (
    LatLon,
    cumulative_distances_miles,
    interpolate_point_at_distance,
)


@dataclass(frozen=True, slots=True)
class Checkpoint:
    index: int
    lat: float
    lon: float
    mile: float
    cell_miles: float


def default_interval_miles(total_miles: float) -> float:
    """Return default checkpoint spacing N based on total route length."""
    if total_miles < 150.0:
        return 10.0
    if total_miles <= 500.0:
        return 25.0
    return 50.0


def build_checkpoints(
    coords: Sequence[LatLon],
    interval_miles: float | None = None,
    max_checkpoints: int | None = 12,
) -> list[Checkpoint]:
    """Place checkpoints at origin, every N miles, and destination with cell lengths."""
    if not coords:
        raise ValueError("Route coordinates cannot be empty.")

    cum_dists = cumulative_distances_miles(coords)
    total_miles = cum_dists[-1]

    if interval_miles is not None and interval_miles <= 0:
        raise ValueError("interval_miles must be strictly positive.")

    step = float(interval_miles) if interval_miles is not None else default_interval_miles(total_miles)

    if total_miles <= 1e-6:
        lat, lon = coords[0]
        return [
            Checkpoint(
                index=0,
                lat=round(lat, 5),
                lon=round(lon, 5),
                mile=0.0,
                cell_miles=0.0,
            )
        ]

    sample_miles: list[float] = [0.0]
    next_mile = step
    while next_mile < total_miles - 1e-6:
        sample_miles.append(next_mile)
        next_mile += step
    sample_miles.append(total_miles)

    if interval_miles is None and max_checkpoints is not None and max_checkpoints >= 2:
        if len(sample_miles) > max_checkpoints:
            capped_step = total_miles / (max_checkpoints - 1)
            sample_miles = [i * capped_step for i in range(max_checkpoints - 1)] + [
                total_miles
            ]

    n = len(sample_miles)
    checkpoints: list[Checkpoint] = []
    for i, mile in enumerate(sample_miles):
        if i == 0:
            cell_miles = (sample_miles[1] - sample_miles[0]) / 2.0
        elif i == n - 1:
            cell_miles = (sample_miles[-1] - sample_miles[-2]) / 2.0
        else:
            cell_miles = (sample_miles[i + 1] - sample_miles[i - 1]) / 2.0

        lat, lon = interpolate_point_at_distance(coords, cum_dists, mile)
        checkpoints.append(
            Checkpoint(
                index=i,
                lat=round(lat, 5),
                lon=round(lon, 5),
                mile=round(mile, 3),
                cell_miles=cell_miles,
            )
        )

    return checkpoints
