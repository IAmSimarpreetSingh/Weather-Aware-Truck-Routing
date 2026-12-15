import type { RouteOption } from "../api/types";
import { formatDuration, formatEta, formatMiles } from "../lib/format";
import { getRiskMeta } from "../lib/riskColors";

interface RouteCardProps {
  route: RouteOption;
  routeColor: string;
  destinationTimezone?: string;
  isSelected: boolean;
  isRecommended: boolean;
  recommendationReason?: string;
  onSelect: (routeId: string) => void;
  onHoverRoute?: (routeId: string | null) => void;
}

export function RouteCard({
  route,
  routeColor,
  destinationTimezone,
  isSelected,
  isRecommended,
  recommendationReason,
  onSelect,
  onHoverRoute,
}: RouteCardProps) {
  const maxMeta = getRiskMeta(route.max_risk, route.max_risk_label);
  const lastCheckpoint = route.checkpoints[route.checkpoints.length - 1];

  return (
    <article
      className={`route-card ${isSelected ? "route-card--selected" : ""} ${
        isRecommended ? "route-card--recommended" : ""
      }`}
      style={{ borderLeft: `5px solid ${routeColor}` }}
      onMouseEnter={() => onHoverRoute?.(route.route_id)}
      onMouseLeave={() => onHoverRoute?.(null)}
    >
      <button
        type="button"
        className="route-card__trigger"
        onClick={() => onSelect(route.route_id)}
        onFocus={() => onHoverRoute?.(route.route_id)}
        onBlur={() => onHoverRoute?.(null)}
        aria-pressed={isSelected}
      >
        <div className="route-card__header">
          <div className="route-card__title-row">
            <span
              className="route-color-dot"
              style={{ backgroundColor: routeColor }}
              aria-hidden="true"
            />
            <div>
              <h3>{route.summary}</h3>
              <p className="route-card__meta">
                {formatMiles(route.distance_miles)} · {formatDuration(route.duration_seconds)}
                {lastCheckpoint &&
                  ` · ETA ${formatEta(
                    lastCheckpoint.eta_destination_local ??
                      lastCheckpoint.eta_utc ??
                      lastCheckpoint.eta_local,
                    destinationTimezone
                  )}`}
              </p>
            </div>
          </div>
          <div className="route-card__badges">
            {isRecommended && (
              <span className="badge badge-recommended">Recommended</span>
            )}
            {route.has_no_travel && (
              <span className="badge badge-blocked">Blocked</span>
            )}
            <span
              className="badge"
              style={{ backgroundColor: maxMeta.bgHex, color: maxMeta.textHex }}
            >
              Max: {maxMeta.label}
            </span>
          </div>
        </div>

        {isRecommended && recommendationReason && (
          <p className="route-card__reason">{recommendationReason}</p>
        )}

        <div className="route-card__miles-grid">
          <div>
            <span className="label">No Travel</span>
            <strong>{formatMiles(route.no_travel_miles)}</strong>
          </div>
          <div>
            <span className="label">Severe</span>
            <strong>{formatMiles(route.severe_miles)}</strong>
          </div>
          <div>
            <span className="label">High</span>
            <strong>{formatMiles(route.high_miles)}</strong>
          </div>
          <div>
            <span className="label">Moderate</span>
            <strong>{formatMiles(route.moderate_miles)}</strong>
          </div>
          <div>
            <span className="label">Low</span>
            <strong>{formatMiles(route.low_miles)}</strong>
          </div>
          <div>
            <span className="label">Unknown</span>
            <strong>{formatMiles(route.unknown_miles)}</strong>
          </div>
          <div>
            <span className="label">Avg Risk</span>
            <strong>{route.avg_risk.toFixed(2)}</strong>
          </div>
        </div>

        {route.warnings.length > 0 && (
          <ul className="route-card__warnings">
            {route.warnings.map((warning, idx) => (
              <li key={idx}>{warning}</li>
            ))}
          </ul>
        )}
      </button>
    </article>
  );
}
