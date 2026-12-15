from __future__ import annotations

import math
from dataclasses import dataclass

LEVEL_UNKNOWN = -1
LEVEL_LOW = 0
LEVEL_MODERATE = 1
LEVEL_HIGH = 2
LEVEL_SEVERE = 3
LEVEL_NO_TRAVEL = 4

LEVEL_LABELS: dict[int, str] = {
    LEVEL_UNKNOWN: "Unknown",
    LEVEL_LOW: "Low",
    LEVEL_MODERATE: "Moderate",
    LEVEL_HIGH: "High",
    LEVEL_SEVERE: "Severe",
    LEVEL_NO_TRAVEL: "No Travel",
}

VALID_WIND_BASES = {"gust_max", "sustained"}


@dataclass(frozen=True, slots=True)
class RiskResult:
    level: int
    drivers: tuple[str, ...]
    load_escalated: bool

    @property
    def label(self) -> str:
        return LEVEL_LABELS[self.level]


def _is_missing(value: float | None) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def select_wind_mph(
    wind_speed_mph: float | None,
    wind_gusts_mph: float | None,
    wind_basis: str = "gust_max",
) -> float | None:
    """Pick effective wind input for classify() based on configured WIND_BASIS."""
    if wind_basis not in VALID_WIND_BASES:
        raise ValueError(f"Unsupported wind_basis: {wind_basis!r}")
    if _is_missing(wind_speed_mph):
        return None
    if wind_basis == "sustained":
        return float(wind_speed_mph)  # type: ignore[arg-type]
    if _is_missing(wind_gusts_mph):
        return float(wind_speed_mph)  # type: ignore[arg-type]
    return float(max(wind_speed_mph, wind_gusts_mph))  # type: ignore[arg-type]


def _wind_level(wind_mph: float) -> int:
    if wind_mph < 25.0:
        return LEVEL_LOW
    if wind_mph < 35.0:
        return LEVEL_MODERATE
    if wind_mph < 45.0:
        return LEVEL_HIGH
    if wind_mph < 55.0:
        return LEVEL_SEVERE
    return LEVEL_NO_TRAVEL


def _rain_level(rain_in_hr: float) -> int:
    if rain_in_hr < 0.10:
        return LEVEL_LOW
    if rain_in_hr < 0.25:
        return LEVEL_MODERATE
    if rain_in_hr < 0.50:
        return LEVEL_HIGH
    if rain_in_hr <= 1.00:
        return LEVEL_SEVERE
    return LEVEL_NO_TRAVEL


def _snow_level(snow_in_hr: float) -> int:
    if snow_in_hr < 0.5:
        return LEVEL_LOW
    if snow_in_hr < 1.0:
        return LEVEL_MODERATE
    if snow_in_hr < 2.0:
        return LEVEL_HIGH
    if snow_in_hr <= 3.0:
        return LEVEL_SEVERE
    return LEVEL_NO_TRAVEL


def classify(
    wind: float | None,
    rain: float | None,
    snow: float | None,
    load_lb: float,
) -> RiskResult:
    """Classify truck travel risk from weather metrics and gross/load weight.

    Lower bounds are inclusive and upper bounds exclusive, except rain == 1.00
    and snow == 3.0 remain Severe. Missing forecasts return Unknown (-1).
    """
    if _is_missing(wind) or _is_missing(rain) or _is_missing(snow):
        return RiskResult(level=LEVEL_UNKNOWN, drivers=(), load_escalated=False)

    w = float(wind)  # type: ignore[arg-type]
    r = float(rain)  # type: ignore[arg-type]
    s = float(snow)  # type: ignore[arg-type]

    w_lvl = _wind_level(w)
    r_lvl = _rain_level(r)
    s_lvl = _snow_level(s)

    base_level = max(w_lvl, r_lvl, s_lvl)
    final_level = base_level

    # Load escalation rules (can only raise the level)
    if w >= 55.0:
        final_level = max(final_level, LEVEL_NO_TRAVEL)
    elif 45.0 <= w < 55.0 and load_lb > 30_000.0:
        final_level = max(final_level, LEVEL_NO_TRAVEL)
    elif 35.0 <= w < 45.0 and load_lb > 40_000.0:
        final_level = max(final_level, LEVEL_SEVERE)

    load_escalated = final_level > base_level

    hazard_pairs = [
        ("wind", w_lvl),
        ("rain", r_lvl),
        ("snow", s_lvl),
    ]
    drivers = [
        name
        for name, lvl in sorted(hazard_pairs, key=lambda item: (-item[1], item[0]))
        if lvl > LEVEL_LOW
    ]
    if load_escalated:
        drivers.append("load")

    return RiskResult(
        level=final_level,
        drivers=tuple(drivers),
        load_escalated=load_escalated,
    )
