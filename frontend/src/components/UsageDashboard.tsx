import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchUsageReport } from "../api/client";
import type { UsageWindow } from "../api/types";

interface UsageDashboardProps {
  onClose?: () => void;
}

export function UsageDashboard({ onClose }: UsageDashboardProps) {
  const [windowRange, setWindowRange] = useState<UsageWindow>("24h");

  const { data, isFetching, error, refetch } = useQuery({
    queryKey: ["ors-usage", windowRange],
    queryFn: ({ signal }) => fetchUsageReport(windowRange, signal),
    staleTime: 15_000,
    retry: false,
  });

  const maxTimelineTotal = Math.max(
    1,
    ...(data?.timeline ?? []).map(
      (b) => b.directions + b.geocode + b.cache_hits
    )
  );

  return (
    <section
      className="panel usage-dashboard"
      aria-label="OpenRouteService API usage dashboard"
    >
      <div className="usage-dashboard__header">
        <div>
          <h2>OpenRouteService API Usage</h2>
          <p className="usage-subtitle">
            Upstream HTTP attempts vs cached hits · App caps: Directions{" "}
            {data?.limits.directions.app_rpm ?? 35}/min (provider{" "}
            {data?.limits.directions.provider_rpm ?? 40}/min) · Geocoding{" "}
            {data?.limits.geocode.app_rpm ?? 90}/min (provider{" "}
            {data?.limits.geocode.provider_rpm ?? 100}/min)
          </p>
        </div>

        <div className="usage-dashboard__actions">
          <div className="usage-window-group" role="group" aria-label="Time window">
            {(["1h", "24h", "7d"] as UsageWindow[]).map((w) => (
              <button
                key={w}
                type="button"
                className={`secondary-btn ${windowRange === w ? "is-active-tab" : ""}`}
                onClick={() => setWindowRange(w)}
              >
                {w}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="secondary-btn"
            onClick={() => refetch()}
            disabled={isFetching}
          >
            {isFetching ? "Refreshing…" : "Refresh"}
          </button>
          {onClose && (
            <button
              type="button"
              className="secondary-btn"
              onClick={onClose}
              aria-label="Close usage dashboard"
            >
              Close
            </button>
          )}
        </div>
      </div>

      {error instanceof Error && (
        <div className="alert alert-error" role="alert">
          Could not load API usage: {error.message}
        </div>
      )}

      {data && (
        <>
          <div
            className={`alert ${
              data.rate_limiter.global_rate_limit_enforced
                ? "alert-info"
                : "alert-warning"
            }`}
          >
            {data.rate_limiter.global_rate_limit_enforced ? (
              <>
                <strong>Rate limiter:</strong> Redis global limit active across workers (
                <code>{data.rate_limiter.mode}</code>). Current minute: Directions{" "}
                <strong>
                  {data.rate_limiter.current_minute_directions_count}/
                  {data.limits.directions.app_rpm}
                </strong>{" "}
                · Geocoding{" "}
                <strong>
                  {data.rate_limiter.current_minute_geocode_count}/
                  {data.limits.geocode.app_rpm}
                </strong>
                .
              </>
            ) : (
              <>
                <strong>Rate limiter:</strong> Process-local guard only (
                <code>{data.rate_limiter.mode}</code>). Set <code>REDIS_URL</code> for
                cross-worker rate limits and distributed caching.
              </>
            )}
          </div>

          {data.last_rate_limit_error && (
            <div className="alert alert-danger" role="status">
              <strong>Last rate-limit source:</strong>{" "}
              <code>{data.last_rate_limit_error.rate_limit_source}</code> (
              {data.last_rate_limit_error.endpoint}
              {data.last_rate_limit_error.variant
                ? ` / ${data.last_rate_limit_error.variant}`
                : ""}
              , reached HeiGIT:{" "}
              {data.last_rate_limit_error.reached_heigit ? "yes" : "no (blocked locally)"}
              {data.last_rate_limit_error.retry_after_seconds !== null
                ? `, retry after ${data.last_rate_limit_error.retry_after_seconds}s`
                : ""}
              )
            </div>
          )}

          <div className="usage-kpi-grid">
            <div className="usage-kpi">
              <span className="label">Upstream ORS Calls ({data.window})</span>
              <strong>{data.summary.total_actual_ors_requests}</strong>
              <small>
                {data.summary.directions_requests} directions ·{" "}
                {data.summary.geocode_requests} geocode (
                {data.summary.logical_requests ??
                  data.summary.cache_hits + data.summary.cache_misses}{" "}
                logical)
              </small>
            </div>
            <div className="usage-kpi">
              <span className="label">Cache Hit Ratio</span>
              <strong>{(data.summary.cache_hit_ratio * 100).toFixed(1)}%</strong>
              <small>
                {data.summary.cache_hits} hits · {data.summary.cache_misses} misses
              </small>
            </div>
            <div className="usage-kpi">
              <span className="label">Upstream 429 / Local Blocks</span>
              <strong>
                {data.summary.http_429_count} /{" "}
                {data.summary.locally_rejected_count ??
                  data.summary.app_throttled_count}
              </strong>
              <small>
                {data.summary.retry_count} retries ·{" "}
                {data.summary.redis_cooldown_rejections ?? 0} cooldowns
              </small>
            </div>
            <div className="usage-kpi">
              <span className="label">Avg Upstream Latency</span>
              <strong>{data.summary.avg_response_ms.toFixed(0)} ms</strong>
              <small>{data.summary.requests_per_minute.toFixed(2)} req/min avg</small>
            </div>
            <div className="usage-kpi">
              <span className="label">Observed Provider Quota (ORS Header)</span>
              <strong>
                {data.provider_observed_quota.directions?.remaining ?? "—"} /{" "}
                {data.provider_observed_quota.directions?.limit ??
                  data.limits.directions.provider_quota}
              </strong>
              <small>
                {data.provider_observed_quota.directions
                  ? "Directions remaining from ORS headers"
                  : "No live ORS header recorded yet"}
              </small>
            </div>
          </div>

          <div className="table-wrap">
            <table className="checkpoint-table">
              <thead>
                <tr>
                  <th>Endpoint</th>
                  <th>App / Provider RPM</th>
                  <th>Actual Calls</th>
                  <th>Success / Fail</th>
                  <th>429s</th>
                  <th>Retries</th>
                  <th>Cache Hits</th>
                  <th>Avg ms</th>
                </tr>
              </thead>
              <tbody>
                {data.by_endpoint.map((row) => (
                  <tr key={row.endpoint}>
                    <td>
                      <strong>{row.endpoint}</strong>
                    </td>
                    <td>
                      {row.app_rpm_limit}/min vs {row.provider_rpm_limit}/min
                    </td>
                    <td>{row.actual_requests}</td>
                    <td>
                      {row.successful_requests} / {row.failed_requests}
                    </td>
                    <td>{row.rate_limited_count}</td>
                    <td>{row.retry_count}</td>
                    <td>
                      {row.cache_hits} ({(row.cache_hit_ratio * 100).toFixed(0)}%)
                    </td>
                    <td>{row.avg_response_ms.toFixed(0)} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="usage-timeline">
            <div className="usage-timeline__title">
              Request &amp; Cache Timeline ({data.window})
            </div>
            <div className="usage-timeline__bars">
              {data.timeline.map((bucket) => {
                const upstreamCount = bucket.directions + bucket.geocode;
                const upPct = Math.round((upstreamCount / maxTimelineTotal) * 100);
                const hitPct = Math.round((bucket.cache_hits / maxTimelineTotal) * 100);
                return (
                  <div
                    key={bucket.bucket_utc}
                    className="usage-bar-col"
                    title={`${bucket.bucket_utc}: ${bucket.directions} directions, ${bucket.geocode} geocode, ${bucket.cache_hits} cache hits, ${bucket.rate_limited} rate-limited`}
                  >
                    <div className="usage-bar-stack">
                      {bucket.cache_hits > 0 && (
                        <div
                          className="usage-bar-hit"
                          style={{ height: `${Math.max(4, hitPct)}%` }}
                        />
                      )}
                      {upstreamCount > 0 && (
                        <div
                          className={`usage-bar-upstream ${
                            bucket.rate_limited > 0 ? "has-429" : ""
                          }`}
                          style={{ height: `${Math.max(6, upPct)}%` }}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="usage-timeline__legend">
              <span>
                <i className="swatch swatch-upstream" /> Upstream ORS requests
              </span>
              <span>
                <i className="swatch swatch-hit" /> Cache hits (0 ORS calls)
              </span>
              <span>
                <i className="swatch swatch-429" /> Bucket includes 429
              </span>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
