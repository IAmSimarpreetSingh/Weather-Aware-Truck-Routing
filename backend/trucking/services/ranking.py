from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .risk import (
    LEVEL_HIGH,
    LEVEL_LOW,
    LEVEL_MODERATE,
    LEVEL_NO_TRAVEL,
    LEVEL_SEVERE,
    LEVEL_UNKNOWN,
)


@dataclass(frozen=True, slots=True)
class CheckpointRiskRecord:
    cell_miles: float
    level: int


@dataclass(frozen=True, slots=True)
class RouteMetrics:
    route_id: str
    summary: str
    distance_miles: float
    duration_seconds: float
    has_no_travel: bool
    no_travel_miles: float
    severe_miles: float
    high_miles: float
    moderate_miles: float
    low_miles: float
    unknown_miles: float
    unknown_count: int
    avg_risk: float
    max_risk: int | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RankingResult:
    ordered_routes: list[RouteMetrics]
    recommended_route_id: str | None
    no_safe_route: bool
    reason: str


def summarize_route_risk(
    route_id: str,
    summary: str,
    distance_miles: float,
    duration_seconds: float,
    checkpoints: Sequence[CheckpointRiskRecord],
) -> RouteMetrics:
    """Aggregate checkpoint levels and cell lengths into route risk metrics.

    Note: severe_miles counts ONLY level 3 (Severe) stretches and does NOT
    include No Travel (level 4) miles, which are tracked separately in
    no_travel_miles. Unknown (-1) checkpoints are never passed into max(),
    averages, or sorting; they are excluded from risk metrics and recorded in
    unknown_miles / unknown_count with a per-route warning.
    """
    has_no_travel = False
    no_travel_miles = 0.0
    severe_miles = 0.0
    high_miles = 0.0
    moderate_miles = 0.0
    low_miles = 0.0
    unknown_miles = 0.0
    unknown_count = 0
    known_miles = 0.0
    weighted_sum = 0.0
    max_risk: int | None = None

    for cp in checkpoints:
        if cp.level == LEVEL_UNKNOWN:
            unknown_miles += cp.cell_miles
            unknown_count += 1
            continue

        max_risk = cp.level if max_risk is None else max(max_risk, cp.level)
        known_miles += cp.cell_miles
        weighted_sum += cp.level * cp.cell_miles

        if cp.level == LEVEL_NO_TRAVEL:
            has_no_travel = True
            no_travel_miles += cp.cell_miles
        elif cp.level == LEVEL_SEVERE:
            severe_miles += cp.cell_miles
        elif cp.level == LEVEL_HIGH:
            high_miles += cp.cell_miles
        elif cp.level == LEVEL_MODERATE:
            moderate_miles += cp.cell_miles
        elif cp.level == LEVEL_LOW:
            low_miles += cp.cell_miles

    avg_risk = (weighted_sum / known_miles) if known_miles > 0.0 else 0.0
    warnings: list[str] = []
    if unknown_miles > 0.0 or unknown_count > 0:
        warnings.append(
            f"{unknown_miles:.1f} miles ({unknown_count} checkpoint"
            f"{'' if unknown_count == 1 else 's'}) have an unknown weather forecast "
            "and are excluded from risk metrics."
        )

    return RouteMetrics(
        route_id=route_id,
        summary=summary,
        distance_miles=distance_miles,
        duration_seconds=duration_seconds,
        has_no_travel=has_no_travel,
        no_travel_miles=no_travel_miles,
        severe_miles=severe_miles,
        high_miles=high_miles,
        moderate_miles=moderate_miles,
        low_miles=low_miles,
        unknown_miles=unknown_miles,
        unknown_count=unknown_count,
        avg_risk=avg_risk,
        max_risk=max_risk,
        warnings=tuple(warnings),
    )


def sort_key(metrics: RouteMetrics) -> tuple[int, float, float, float, float, float, float]:
    """Lexicographic ranking key.

    Order:
      1. has_no_travel (False before True)
      2. no_travel_miles rounded to 0.1 (least-blocked route first when blocked)
      3. severe_miles rounded to 0.1 (excludes No Travel miles)
      4. high_miles rounded to 0.1
      5. avg_risk rounded to 0.01
      6. duration_seconds
      7. unknown_miles rounded to 0.1 (prefer fewer unknown miles on exact ties)
    """
    return (
        1 if metrics.has_no_travel else 0,
        round(metrics.no_travel_miles, 1),
        round(metrics.severe_miles, 1),
        round(metrics.high_miles, 1),
        round(metrics.avg_risk, 2),
        metrics.duration_seconds,
        round(metrics.unknown_miles, 1),
    )


def _format_duration(seconds: float) -> str:
    total_mins = int(round(seconds / 60.0))
    hours, mins = divmod(total_mins, 60)
    if hours == 0:
        return f"{mins}m"
    return f"{hours}h {mins:02d}m"


def _comparison_reason(winner: RouteMetrics, runner_up: RouteMetrics) -> str:
    wk = sort_key(winner)
    rk = sort_key(runner_up)

    if wk[0] != rk[0]:
        return "Avoids No Travel conditions present on alternative routes."
    if wk[1] != rk[1]:
        return f"Fewest No Travel miles ({wk[1]:.1f} mi vs {rk[1]:.1f} mi on next route)."
    if wk[2] != rk[2]:
        return f"Fewest Severe miles ({wk[2]:.1f} mi vs {rk[2]:.1f} mi on next route)."
    if wk[3] != rk[3]:
        return f"Fewest High-risk miles ({wk[3]:.1f} mi vs {rk[3]:.1f} mi on next route)."
    if wk[4] != rk[4]:
        return f"Lowest average risk score ({wk[4]:.2f} vs {rk[4]:.2f} on next route)."
    if wk[5] != rk[5]:
        return (
            f"Shortest travel time ({_format_duration(wk[5])} vs "
            f"{_format_duration(rk[5])} on next route) after equal risk."
        )
    if wk[6] != rk[6]:
        return (
            f"Fewer unknown-forecast miles ({wk[6]:.1f} mi vs {rk[6]:.1f} mi "
            "on next route) after equal risk and travel time."
        )
    return "Tied on all risk and travel-time metrics with the next route."


def rank_routes(routes: Sequence[RouteMetrics]) -> RankingResult:
    """Sort routes lexicographically and pick the safest recommended route."""
    if not routes:
        return RankingResult(
            ordered_routes=[],
            recommended_route_id=None,
            no_safe_route=True,
            reason="No routes available to evaluate.",
        )

    ordered = sorted(routes, key=sort_key)

    if all(r.has_no_travel for r in ordered):
        return RankingResult(
            ordered_routes=ordered,
            recommended_route_id=None,
            no_safe_route=True,
            reason="No safe route: every route encounters No Travel conditions.",
        )

    winner = ordered[0]
    if len(ordered) == 1:
        reason = "Only available route"
    else:
        reason = _comparison_reason(winner, ordered[1])

    return RankingResult(
        ordered_routes=ordered,
        recommended_route_id=winner.route_id,
        no_safe_route=False,
        reason=reason,
    )
