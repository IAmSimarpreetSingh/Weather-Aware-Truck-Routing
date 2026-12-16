import { lazy, Suspense, useEffect, useState } from "react";
import { CheckpointTable } from "./components/CheckpointTable";
import { HeatmapSlider } from "./components/HeatmapSlider";
import { RouteList } from "./components/RouteList";
import { TripForm } from "./components/TripForm";
import { UsageDashboard } from "./components/UsageDashboard";
import { useAnalyzeTrip } from "./hooks/useAnalyzeTrip";
import { useHeatmap } from "./hooks/useHeatmap";
import "./App.css";

const LazyMapView = lazy(() => import("./components/MapView"));

export function App() {
  const {
    analysis,
    lastRequest,
    isLoading,
    error,
    cancelledNotice,
    submit,
    reanalyze,
    cancel,
  } = useAnalyzeTrip();
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [hoveredRouteId, setHoveredRouteId] = useState<string | null>(null);
  const [heatmapHour, setHeatmapHour] = useState<number>(0);
  const [showUsage, setShowUsage] = useState<boolean>(false);

  useEffect(() => {
    if (!analysis) {
      setSelectedRouteId(null);
      setHoveredRouteId(null);
      return;
    }
    setSelectedRouteId(
      analysis.recommended_route_id ?? analysis.routes[0]?.route_id ?? null
    );
    setHoveredRouteId(null);
    setHeatmapHour(0);
  }, [analysis]);

  const heatmapQuery = useHeatmap(analysis?.analysis_id, reanalyze);

  const selectedRoute =
    analysis?.routes.find((r) => r.route_id === selectedRouteId) ??
    analysis?.routes[0] ??
    null;

  const highlightedRouteId = hoveredRouteId ?? selectedRoute?.route_id ?? null;
  const errorMessage = error instanceof Error ? error.message : null;
  const heatmapErrorMessage =
    heatmapQuery.isError && heatmapQuery.error instanceof Error
      ? heatmapQuery.error.message
      : null;

  return (
    <div className="app-shell">
      <header className="app-header">
        <div>
          <h1>Weather-Aware Truck Routing</h1>
          <p>
            Compare up to 3 truck routes using arrival-time checkpoint weather, adjusted for your load weight.
          </p>
        </div>
        <button
          type="button"
          className="header-usage-btn"
          onClick={() => setShowUsage((prev) => !prev)}
          aria-expanded={showUsage}
        >
          {showUsage ? "Hide API Usage" : "API Usage"}
        </button>
      </header>

      <main className="app-layout">
        {showUsage && <UsageDashboard onClose={() => setShowUsage(false)} />}
        <div className="workspace-top">
          <aside className="sidebar">
            <TripForm isSubmitting={isLoading} onSubmit={submit} />
            <RouteList
              analysis={analysis}
              selectedRouteId={selectedRoute?.route_id ?? null}
              isLoading={isLoading}
              errorMessage={errorMessage}
              canRetry={Boolean(lastRequest)}
              cancelledNotice={cancelledNotice}
              onSelectRoute={setSelectedRouteId}
              onHoverRoute={setHoveredRouteId}
              onCancel={cancel}
              onRetry={reanalyze}
            />
          </aside>

          <section className="main-content">
            <div className="map-stage">
              <Suspense
                fallback={
                  <div className="panel map-loading-fallback">
                    Loading interactive map…
                  </div>
                }
              >
                <LazyMapView
                  analysis={analysis}
                  selectedRouteId={selectedRoute?.route_id ?? null}
                  highlightedRouteId={highlightedRouteId}
                  heatmap={heatmapQuery.data ?? null}
                  heatmapHour={heatmapHour}
                  onSelectRoute={setSelectedRouteId}
                />
              </Suspense>

              {analysis && (
                <div className="map-slider-overlay">
                  <HeatmapSlider
                    heatmap={heatmapQuery.data ?? null}
                    hour={heatmapHour}
                    originTimezone={analysis.origin_timezone}
                    isLoading={heatmapQuery.isPending}
                    isExpired={heatmapQuery.isExpired}
                    errorMessage={heatmapErrorMessage}
                    onChangeHour={setHeatmapHour}
                    onRefreshExpired={heatmapQuery.refreshAnalysis}
                  />
                </div>
              )}
            </div>
          </section>
        </div>

        <section className="checkpoint-section">
          <CheckpointTable
            route={selectedRoute}
            destinationTimezone={
              analysis?.destination_timezone ?? analysis?.origin_timezone
            }
            windBasis={analysis?.wind_basis ?? "gust_max"}
          />
        </section>
      </main>
    </div>
  );
}

export default App;
