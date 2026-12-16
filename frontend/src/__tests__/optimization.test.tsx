import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AnalyzeResponse, UsageReport } from "../api/types";
import App from "../App";
import { HeatmapSlider } from "../components/HeatmapSlider";
import { TripForm } from "../components/TripForm";
import { UsageDashboard } from "../components/UsageDashboard";

vi.mock("../components/MapView", () => ({
  default: ({ analysis }: { analysis: AnalyzeResponse | null }) => (
    <div data-testid="mock-map-view">
      {analysis ? `Map rendered (${analysis.routes.length} routes)` : "Empty map"}
    </div>
  ),
}));

function makeSampleAnalysis(): AnalyzeResponse {
  return {
    analysis_id: "ana-opt-1",
    routing_provider: "openrouteservice",
    origin: { label: "Dallas, TX", lat: 32.7767, lon: -96.797 },
    destination: { label: "Denver, CO", lat: 39.7392, lon: -104.9903 },
    origin_timezone: "America/Chicago",
    destination_timezone: "America/Denver",
    departure_local: "2026-12-16T10:00:00-06:00",
    departure_utc: "2026-12-16T16:00:00Z",
    forecast_horizon_utc: "2027-01-01T12:00:00Z",
    load_lb: 42000,
    wind_basis: "gust_max",
    recommended_route_id: "route-1",
    no_safe_route: false,
    recommendation_reason: "Lowest average risk score (0.20 vs 0.45 on next route).",
    warnings: [],
    meta: { raw_vertices: 100, simplified_vertices: 20, heatmap_points: 40 },
    routes: [
      {
        route_id: "route-1",
        summary: "HGV Recommended (783 mi)",
        distance_miles: 783,
        duration_seconds: 57600,
        has_no_travel: false,
        no_travel_miles: 0,
        severe_miles: 0,
        high_miles: 0,
        moderate_miles: 25,
        low_miles: 758,
        unknown_miles: 0,
        unknown_count: 0,
        avg_risk: 0.2,
        max_risk: 1,
        max_risk_label: "Moderate",
        warnings: [],
        geometry: {
          type: "LineString",
          coordinates: [
            [-96.797, 32.7767],
            [-104.9903, 39.7392],
          ],
        },
        checkpoints: [
          {
            index: 0,
            lat: 32.7767,
            lon: -96.797,
            mile: 0,
            cell_miles: 25,
            eta_utc: "2026-12-16T16:00:00Z",
            eta_local: "2026-12-16T10:00:00-06:00",
            eta_destination_local: "2026-12-16T09:00:00-07:00",
            wind_mph: 18,
            wind_speed_mph: 12,
            wind_gusts_mph: 18,
            rain_in_hr: 0,
            snow_in_hr: 0,
            risk_level: 0,
            risk_label: "Low",
            drivers: [],
            load_escalated: false,
          },
        ],
      },
    ],
  };
}

function makeSampleUsage(): UsageReport {
  return {
    window: "24h",
    window_minutes: 1440,
    generated_at_utc: "2026-12-16T12:00:00Z",
    rate_limiter: {
      redis_configured: true,
      redis_healthy: true,
      global_rate_limit_enforced: true,
      mode: "redis_global",
      current_minute_directions_count: 2,
      current_minute_geocode_count: 1,
    },
    limits: {
      directions: { app_rpm: 35, provider_rpm: 40, provider_quota: 2000 },
      geocode: { app_rpm: 90, provider_rpm: 100, provider_quota: 3000 },
    },
    summary: {
      total_actual_ors_requests: 5,
      logical_requests: 14,
      directions_requests: 3,
      geocode_requests: 2,
      successful_requests: 5,
      failed_requests: 0,
      http_429_count: 1,
      locally_rejected_count: 2,
      app_throttled_count: 2,
      redis_cooldown_rejections: 1,
      retry_count: 0,
      avg_response_ms: 412.5,
      cache_hits: 9,
      cache_misses: 5,
      cache_hit_ratio: 0.6429,
      latest_observed_remaining_quota: 1997,
      requests_per_minute: 0.003,
    },
    last_rate_limit_error: {
      timestamp_utc: "2026-12-16T11:59:30Z",
      request_id: "req123",
      endpoint: "directions",
      variant: "recommended",
      error_category: "HEIGIT_UPSTREAM_429",
      rate_limit_source: "HEIGIT_UPSTREAM_429",
      status_code: 429,
      reached_heigit: true,
      retry_after_seconds: 15,
    },
    provider_observed_quota: {
      directions: {
        limit: 2000,
        remaining: 1997,
        reset_epoch: 1797414475,
        observed_at_utc: "2026-12-16T11:59:00Z",
      },
      geocode: {
        limit: 3000,
        remaining: 2998,
        reset_epoch: 1797414475,
        observed_at_utc: "2026-12-16T11:58:00Z",
      },
    },
    by_endpoint: [
      {
        endpoint: "directions",
        actual_requests: 3,
        successful_requests: 3,
        failed_requests: 0,
        rate_limited_count: 0,
        retry_count: 0,
        cache_hits: 6,
        cache_hit_ratio: 0.6667,
        avg_response_ms: 520.0,
        app_rpm_limit: 35,
        provider_rpm_limit: 40,
        provider_quota_limit: 2000,
      },
      {
        endpoint: "geocode",
        actual_requests: 2,
        successful_requests: 2,
        failed_requests: 0,
        rate_limited_count: 0,
        retry_count: 0,
        cache_hits: 3,
        cache_hit_ratio: 0.6,
        avg_response_ms: 251.0,
        app_rpm_limit: 90,
        provider_rpm_limit: 100,
        provider_quota_limit: 3000,
      },
    ],
    timeline: [
      {
        bucket_utc: "2026-12-16T11:00:00Z",
        directions: 3,
        geocode: 2,
        cache_hits: 9,
        rate_limited: 0,
      },
    ],
  };
}

describe("ORS Optimization Frontend Behaviors", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("enforces 3-char minimum length, query normalization, and 450ms debounce for geocoding", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) => {
      return new Response(
        JSON.stringify({
          results: [{ label: "Dallas, TX, USA", lat: 32.7767, lon: -96.797, country: "USA" }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <TripForm isSubmitting={false} onSubmit={vi.fn()} />
      </QueryClientProvider>
    );

    const originInput = screen.getByLabelText("Origin");
    fireEvent.focus(originInput);

    // 2 chars must NOT call /api/geocode/ even after 500ms
    fireEvent.change(originInput, { target: { value: "Da" } });
    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    expect(fetchMock).not.toHaveBeenCalled();

    // 3+ chars with extra spaces must NOT fire at 300ms, only after 450ms normalized
    fireEvent.change(originInput, { target: { value: "  Dallas   TX " } });
    await act(async () => {
      vi.advanceTimersByTime(350);
    });
    expect(fetchMock).not.toHaveBeenCalled();

    await act(async () => {
      vi.advanceTimersByTime(150);
    });
    vi.useRealTimers();

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });
    expect(String(fetchMock.mock.calls[0][0])).toContain("q=Dallas%20TX");
  });

  it("does NOT auto-reanalyze on heatmap 410 and keeps existing routes visible", async () => {
    let analyzeCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/analyze/")) {
        analyzeCalls += 1;
        return new Response(JSON.stringify(makeSampleAnalysis()), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/api/heatmap/")) {
        return new Response(JSON.stringify({ detail: "Analysis expired" }), {
          status: 410,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: /load example trip/i }));
    fireEvent.click(screen.getByRole("button", { name: /analyze routes/i }));

    expect(
      await screen.findByText(/Weather heatmap expired\. Existing routes remain valid\./i)
    ).toBeInTheDocument();
    // Existing route card stays visible and analyze was only called once (no automatic loop!)
    expect(screen.getByText("HGV Recommended (783 mi)")).toBeInTheDocument();
    expect(analyzeCalls).toBe(1);

    // Explicit click refreshes once
    fireEvent.click(screen.getByRole("button", { name: /refresh weather/i }));
    await waitFor(() => {
      expect(analyzeCalls).toBe(2);
    });
  });

  it("renders UsageDashboard metrics, provider limits, and window switching", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(JSON.stringify(makeSampleUsage()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <UsageDashboard />
      </QueryClientProvider>
    );

    expect(await screen.findByText(/Redis global limit active/i)).toBeInTheDocument();
    expect(screen.getByText(/Last rate-limit source:/i)).toBeInTheDocument();
    expect(screen.getByText("HEIGIT_UPSTREAM_429")).toBeInTheDocument();
    expect(screen.getByText("64.3%")).toBeInTheDocument();
    expect(screen.getByText("1997 / 2000")).toBeInTheDocument();
    expect(screen.getByText("35/min vs 40/min")).toBeInTheDocument();
    expect(screen.getByText("90/min vs 100/min")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "1h" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/usage/?window=1h"),
        expect.anything()
      );
    });

    // HeatmapSlider expired prop renders cleanly standalone too
    render(
      <HeatmapSlider
        heatmap={null}
        hour={0}
        originTimezone="America/Chicago"
        isLoading={false}
        isExpired={true}
        errorMessage="Expired"
        onChangeHour={vi.fn()}
      />
    );
    expect(
      screen.getByText(/Weather heatmap expired\. Existing routes remain valid\./i)
    ).toBeInTheDocument();
  });
});
