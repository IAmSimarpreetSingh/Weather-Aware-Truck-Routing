import { useEffect, useState } from "react";
import type { AnalyzeResponse } from "../api/types";
import { getRouteColor } from "../lib/riskColors";
import { RouteCard } from "./RouteCard";

interface RouteListProps {
  analysis: AnalyzeResponse | null;
  selectedRouteId: string | null;
  isLoading: boolean;
  errorMessage: string | null;
  canRetry?: boolean;
  cancelledNotice?: boolean;
  onSelectRoute: (routeId: string) => void;
  onHoverRoute?: (routeId: string | null) => void;
  onCancel?: () => void;
  onRetry?: () => void;
}

function formatProviderName(provider?: string): string | null {
  if (!provider) {
    return null;
  }
  if (provider.toLowerCase() === "openrouteservice") {
    return "OpenRouteService";
  }
  return provider;
}

export function RouteList({
  analysis,
  selectedRouteId,
  isLoading,
  errorMessage,
  canRetry = false,
  cancelledNotice = false,
  onSelectRoute,
  onHoverRoute,
  onCancel,
  onRetry,
}: RouteListProps) {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  useEffect(() => {
    if (!isLoading) {
      setElapsedSeconds(0);
      return;
    }
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - startedAt) / 1000));
    }, 500);
    return () => window.clearInterval(timer);
  }, [isLoading]);

  if (isLoading) {
    const showSlowProgress = elapsedSeconds >= 3;
    return (
      <section className="panel route-list-panel" aria-live="polite" aria-busy="true">
        <div className="panel-header">
          <h2>Route Options</h2>
          {onCancel && (
            <button
              type="button"
              className="secondary-btn"
              onClick={onCancel}
            >
              Cancel
            </button>
          )}
        </div>
        {showSlowProgress && (
          <div className="loading-status-banner" role="status">
            <span className="spinner" aria-hidden="true" />
            <span>
              Fetching routes and forecasts... ({elapsedSeconds}s)
            </span>
          </div>
        )}
        <div className="skeleton-card" />
        <div className="skeleton-card" />
        <div className="skeleton-card" />
      </section>
    );
  }

  if (errorMessage) {
    return (
      <section className="panel route-list-panel">
        <h2>Route Options</h2>
        <div className="alert alert-error error-with-actions" role="alert">
          <span>{errorMessage}</span>
          {canRetry && onRetry && (
            <button
              type="button"
              className="secondary-btn retry-btn"
              onClick={onRetry}
            >
              Retry
            </button>
          )}
        </div>
      </section>
    );
  }

  if (!analysis) {
    return (
      <section className="panel route-list-panel empty-state">
        <h2>Route Options</h2>
        {cancelledNotice && (
          <div className="alert alert-info" role="status">
            Request cancelled.
          </div>
        )}
        <p>
          Enter an origin, destination, departure time, and load weight to compare up
          to three truck routes with checkpoint weather risk scoring.
        </p>
      </section>
    );
  }

  const providerLabel = formatProviderName(analysis.routing_provider);
  const destTz = analysis.destination_timezone ?? analysis.origin_timezone;
  const recommendedRoute = analysis.routes.find(
    (r) => r.route_id === analysis.recommended_route_id
  );

  return (
    <section className="panel route-list-panel">
      <div className="panel-header">
        <h2>Route Options ({analysis.routes.length})</h2>
        <span className="tz-pill">
          {analysis.origin_timezone === destTz
            ? `TZ: ${analysis.origin_timezone}`
            : `Origin: ${analysis.origin_timezone} · Dest: ${destTz}`}
        </span>
      </div>

      {analysis.no_safe_route ? (
        <div className="alert alert-danger" role="alert">
          <strong>No Safe Route:</strong> {analysis.recommendation_reason}
        </div>
      ) : (
        <div className="alert alert-success">
          <strong>Recommended route:</strong>{" "}
          {recommendedRoute ? `${recommendedRoute.summary} — ` : ""}
          {analysis.recommendation_reason}
        </div>
      )}

      {analysis.weather_unavailable && (
        <div className="alert alert-warning" role="status">
          <strong>Weather unavailable:</strong> Live weather forecast could not be loaded right now; routes are shown without weather risk scoring.
        </div>
      )}

      {(providerLabel || analysis.warnings.length > 0) && (
        <div
          className={`alert ${
            analysis.warnings.length > 0 ? "alert-warning" : "alert-info"
          }`}
          role="status"
        >
          {providerLabel && (
            <div className="provider-banner-title">
              Routes from {providerLabel}
            </div>
          )}
          {analysis.warnings.map((w, idx) => (
            <div key={idx}>{w}</div>
          ))}
        </div>
      )}

      <div className="route-list">
        {analysis.routes.map((route, idx) => (
          <RouteCard
            key={route.route_id}
            route={route}
            routeColor={getRouteColor(idx)}
            destinationTimezone={destTz}
            isSelected={route.route_id === selectedRouteId}
            isRecommended={route.route_id === analysis.recommended_route_id}
            recommendationReason={
              route.route_id === analysis.recommended_route_id
                ? analysis.recommendation_reason
                : undefined
            }
            onSelect={onSelectRoute}
            onHoverRoute={onHoverRoute}
          />
        ))}
      </div>
    </section>
  );
}
