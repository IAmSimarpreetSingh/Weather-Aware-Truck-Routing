from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Sequence

from .checkpoints import Checkpoint
from .risk import select_wind_mph


@dataclass(frozen=True, slots=True)
class WeatherSample:
    wind_mph: float | None
    wind_speed_mph: float | None
    wind_gusts_mph: float | None
    rain_in_hr: float | None
    snow_in_hr: float | None
    beyond_horizon: bool = False


def compute_checkpoint_etas(
    departure_utc: datetime,
    checkpoints: Sequence[Checkpoint],
    total_distance_miles: float,
    total_duration_seconds: float,
    distance_duration_profile: Sequence[tuple[float, float]] | None = None,
) -> list[datetime]:
    """Compute ETA in UTC for every checkpoint along the route."""
    if departure_utc.tzinfo is None:
        departure_utc = departure_utc.replace(tzinfo=timezone.utc)
    else:
        departure_utc = departure_utc.astimezone(timezone.utc)

    if total_distance_miles <= 1e-9 or total_duration_seconds <= 0.0:
        return [departure_utc for _ in checkpoints]

    if distance_duration_profile and len(distance_duration_profile) >= 2:
        profile_miles = [pt[0] for pt in distance_duration_profile]
        profile_secs = [pt[1] for pt in distance_duration_profile]
        max_prof_mile = profile_miles[-1]
        etas: list[datetime] = []
        for cp in checkpoints:
            target = (
                cp.mile * (max_prof_mile / total_distance_miles)
                if max_prof_mile > 0
                else 0.0
            )
            if target <= profile_miles[0]:
                elapsed = profile_secs[0]
            elif target >= max_prof_mile:
                elapsed = profile_secs[-1]
            else:
                idx = bisect_right(profile_miles, target) - 1
                idx = max(0, min(idx, len(profile_miles) - 2))
                d0, d1 = profile_miles[idx], profile_miles[idx + 1]
                s0, s1 = profile_secs[idx], profile_secs[idx + 1]
                frac = (target - d0) / (d1 - d0) if d1 > d0 else 0.0
                elapsed = s0 + frac * (s1 - s0)
            etas.append(departure_utc + timedelta(seconds=elapsed))
        return etas

    return [
        departure_utc
        + timedelta(
            seconds=total_duration_seconds * min(1.0, max(0.0, cp.mile / total_distance_miles))
        )
        for cp in checkpoints
    ]


def _interp_wind(
    v0: float | None, v1: float | None, frac: float
) -> float | None:
    if v0 is None:
        return None
    if frac <= 1e-9:
        return float(v0)
    if v1 is None:
        return None
    return float(v0) + frac * (float(v1) - float(v0))


def interpolate_weather_at_eta(
    eta_utc: datetime,
    hourly_times_utc: Sequence[datetime],
    wind_speed: Sequence[float | None],
    wind_gusts: Sequence[float | None],
    rain: Sequence[float | None],
    snowfall: Sequence[float | None],
    wind_basis: str = "gust_max",
    horizon_end_utc: datetime | None = None,
) -> WeatherSample:
    """Read weather at checkpoint ETA: linear interp for wind, containing hour for precip."""
    if eta_utc.tzinfo is None:
        eta_utc = eta_utc.replace(tzinfo=timezone.utc)
    else:
        eta_utc = eta_utc.astimezone(timezone.utc)

    if horizon_end_utc is not None and eta_utc > horizon_end_utc:
        return WeatherSample(
            wind_mph=None,
            wind_speed_mph=None,
            wind_gusts_mph=None,
            rain_in_hr=None,
            snow_in_hr=None,
            beyond_horizon=True,
        )

    if not hourly_times_utc:
        return WeatherSample(None, None, None, None, None, beyond_horizon=True)

    if eta_utc < hourly_times_utc[0] or eta_utc > hourly_times_utc[-1]:
        return WeatherSample(None, None, None, None, None, beyond_horizon=True)

    idx = bisect_right(hourly_times_utc, eta_utc) - 1
    idx = max(0, min(idx, len(hourly_times_utc) - 1))

    t0 = hourly_times_utc[idx]
    if idx + 1 < len(hourly_times_utc):
        t1 = hourly_times_utc[idx + 1]
        step_sec = (t1 - t0).total_seconds()
        frac = (eta_utc - t0).total_seconds() / step_sec if step_sec > 0 else 0.0
        next_idx = idx + 1
    else:
        frac = 0.0
        next_idx = idx

    # If interpolating into an hour past horizon_end_utc, treat as beyond horizon
    if frac > 1e-9 and horizon_end_utc is not None and hourly_times_utc[next_idx] > horizon_end_utc:
        return WeatherSample(None, None, None, None, None, beyond_horizon=True)

    w_speed = _interp_wind(wind_speed[idx], wind_speed[next_idx], frac)
    w_gusts = _interp_wind(wind_gusts[idx], wind_gusts[next_idx], frac)
    effective_wind = select_wind_mph(w_speed, w_gusts, wind_basis=wind_basis)

    rain_val = float(rain[idx]) if rain[idx] is not None else None
    snow_val = float(snowfall[idx]) if snowfall[idx] is not None else None

    return WeatherSample(
        wind_mph=effective_wind,
        wind_speed_mph=w_speed,
        wind_gusts_mph=w_gusts,
        rain_in_hr=rain_val,
        snow_in_hr=snow_val,
        beyond_horizon=False,
    )
