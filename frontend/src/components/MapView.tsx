import "maplibre-gl/dist/maplibre-gl.css";
import type { Feature, FeatureCollection } from "geojson";
import {
  LngLatBounds,
  Map as MapLibreMap,
  NavigationControl,
  Popup,
  type GeoJSONSource,
  type MapGeoJSONFeature,
  type MapMouseEvent,
} from "maplibre-gl";
import { useEffect, useRef } from "react";
import type { AnalyzeResponse, HeatmapResponse } from "../api/types";
import { formatEta, formatWindComparison } from "../lib/format";
import {
  getRouteColor,
  RISK_COLOR_SCALE,
  UNKNOWN_RISK_COLOR,
} from "../lib/riskColors";
import { buildRiskStretchFeatures } from "../lib/routeSegments";
import { MapLegend } from "./MapLegend";

export interface MapViewProps {
  analysis: AnalyzeResponse | null;
  selectedRouteId: string | null;
  highlightedRouteId: string | null;
  heatmap: HeatmapResponse | null;
  heatmapHour: number;
  onSelectRoute: (routeId: string) => void;
}

const DEFAULT_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";
const HEATMAP_SOURCE_ID = "weather-heatmap";
const HEATMAP_LAYER_ID = "weather-heatmap-layer";
const ROUTES_BASE_SOURCE_ID = "routes-base-source";
const ROUTES_SEGMENTS_SOURCE_ID = "routes-segments-source";
const ROUTES_REC_HALO_LAYER_ID = "routes-recommended-halo-layer";
const ROUTES_CASING_OTHER_LAYER_ID = "routes-casing-other-layer";
const ROUTES_CASING_REC_LAYER_ID = "routes-casing-recommended-layer";
const ROUTES_OTHER_LAYER_ID = "routes-other-layer";
const ROUTES_REC_LAYER_ID = "routes-recommended-layer";
const CHECKPOINTS_SOURCE_ID = "checkpoints-source";
const CHECKPOINTS_LAYER_ID = "checkpoints-layer";

const EMPTY_FC: FeatureCollection = {
  type: "FeatureCollection",
  features: [],
};

function riskColorMatchExpression(): any {
  return [
    "match",
    ["get", "risk_level"],
    0,
    RISK_COLOR_SCALE[0].hex,
    1,
    RISK_COLOR_SCALE[1].hex,
    2,
    RISK_COLOR_SCALE[2].hex,
    3,
    RISK_COLOR_SCALE[3].hex,
    4,
    RISK_COLOR_SCALE[4].hex,
    UNKNOWN_RISK_COLOR.hex,
  ];
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildBaseRoutesGeoJson(
  analysis: AnalyzeResponse | null,
  selectedRouteId: string | null,
  highlightedRouteId: string | null
): FeatureCollection {
  if (!analysis) {
    return EMPTY_FC;
  }
  return {
    type: "FeatureCollection",
    features: analysis.routes.map((route, idx) => ({
      type: "Feature",
      properties: {
        route_id: route.route_id,
        route_color: getRouteColor(idx),
        is_recommended: route.route_id === analysis.recommended_route_id,
        is_selected: route.route_id === selectedRouteId,
        is_highlighted: route.route_id === highlightedRouteId,
        has_no_travel: route.has_no_travel,
      },
      geometry: route.geometry,
    })),
  };
}

function buildRiskSegmentRoutesGeoJson(
  analysis: AnalyzeResponse | null,
  selectedRouteId: string | null,
  highlightedRouteId: string | null
): FeatureCollection {
  if (!analysis) {
    return EMPTY_FC;
  }
  const features: Feature[] = [];
  analysis.routes.forEach((route, idx) => {
    features.push(
      ...buildRiskStretchFeatures(route, {
        routeColor: getRouteColor(idx),
        isRecommended: route.route_id === analysis.recommended_route_id,
        isSelected: route.route_id === selectedRouteId,
        isHighlighted: route.route_id === highlightedRouteId,
      })
    );
  });
  return { type: "FeatureCollection", features };
}

function buildCheckpointsGeoJson(
  analysis: AnalyzeResponse | null,
  selectedRouteId: string | null
): FeatureCollection {
  if (!analysis) {
    return EMPTY_FC;
  }
  const features: Feature[] = [];
  for (const route of analysis.routes) {
    const isSelected = route.route_id === selectedRouteId;
    for (const cp of route.checkpoints) {
      features.push({
        type: "Feature",
        properties: {
          route_id: route.route_id,
          is_selected: isSelected,
          mile: cp.mile,
          eta_utc: cp.eta_utc,
          eta_local: cp.eta_local,
          eta_destination_local: cp.eta_destination_local ?? cp.eta_utc ?? cp.eta_local,
          wind_speed_mph: cp.wind_speed_mph,
          wind_gusts_mph: cp.wind_gusts_mph,
          rain_in_hr: cp.rain_in_hr,
          snow_in_hr: cp.snow_in_hr,
          risk_level: cp.risk_level === null ? -999 : cp.risk_level,
          risk_label: cp.risk_label,
          drivers: cp.drivers.join(", "),
          load_escalated: cp.load_escalated,
        },
        geometry: {
          type: "Point",
          coordinates: [cp.lon, cp.lat],
        },
      });
    }
  }
  return { type: "FeatureCollection", features };
}

function buildHeatmapGeoJson(
  heatmap: HeatmapResponse | null
): FeatureCollection {
  if (!heatmap) {
    return EMPTY_FC;
  }
  return {
    type: "FeatureCollection",
    features: heatmap.points.map(([lat, lon, levels]) => {
      const properties: Record<string, number | null> = {};
      for (let h = 0; h < 48; h += 1) {
        const lvl = levels[h] ?? null;
        properties[`r${h}`] = lvl === null ? null : lvl / 4;
      }
      return {
        type: "Feature",
        properties,
        geometry: {
          type: "Point",
          coordinates: [lon, lat],
        },
      };
    }),
  };
}

export function MapView({
  analysis,
  selectedRouteId,
  highlightedRouteId,
  heatmap,
  heatmapHour,
  onSelectRoute,
}: MapViewProps) {
  const activeRouteId = highlightedRouteId ?? selectedRouteId;
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const mapLoadedRef = useRef(false);
  const popupRef = useRef<Popup | null>(null);
  const onSelectRouteRef = useRef(onSelectRoute);
  const latestAnalysisRef = useRef(analysis);
  const latestSelectedIdRef = useRef(selectedRouteId);
  const latestActiveIdRef = useRef(activeRouteId);
  const latestHeatmapRef = useRef(heatmap);
  const latestHourRef = useRef(heatmapHour);
  const lastFittedAnalysisIdRef = useRef<string | null>(null);
  const pendingRafRef = useRef<number | null>(null);

  onSelectRouteRef.current = onSelectRoute;
  latestAnalysisRef.current = analysis;
  latestSelectedIdRef.current = selectedRouteId;
  latestActiveIdRef.current = activeRouteId;
  latestHeatmapRef.current = heatmap;
  latestHourRef.current = heatmapHour;

  const fitRoutesToBounds = (map: MapLibreMap, currentAnalysis: AnalyzeResponse | null) => {
    if (!currentAnalysis || currentAnalysis.routes.length === 0) {
      return;
    }
    const bounds = new LngLatBounds();
    for (const route of currentAnalysis.routes) {
      for (const [lon, lat] of route.geometry.coordinates) {
        bounds.extend([lon, lat]);
      }
    }
    if (bounds.isEmpty()) {
      return;
    }
    const rect = containerRef.current?.getBoundingClientRect();
    const mapW = rect?.width || (typeof window !== "undefined" ? window.innerWidth : 900);
    const mapH = rect?.height || 520;
    const isMobile = typeof window !== "undefined" && window.innerWidth < 900;

    // Account for the bottom slider card, bottom-left legend, and sidebar/edge margins
    const padding = {
      top: Math.min(isMobile ? 64 : 48, Math.floor(mapH * 0.2)),
      bottom: Math.min(isMobile ? 128 : 148, Math.floor(mapH * 0.36)),
      left: Math.min(isMobile ? 32 : 56, Math.floor(mapW * 0.16)),
      right: Math.min(isMobile ? 32 : 48, Math.floor(mapW * 0.16)),
    };

    map.fitBounds(bounds, {
      padding,
      maxZoom: 10,
      duration: 750,
    });
  };

  const syncAllSources = () => {
    const map = mapRef.current;
    if (!map || !mapLoadedRef.current) {
      return;
    }
    const baseSrc = map.getSource(ROUTES_BASE_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (baseSrc) {
      baseSrc.setData(
        buildBaseRoutesGeoJson(
          latestAnalysisRef.current,
          latestSelectedIdRef.current,
          latestActiveIdRef.current
        )
      );
    }

    const segSrc = map.getSource(ROUTES_SEGMENTS_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (segSrc) {
      segSrc.setData(
        buildRiskSegmentRoutesGeoJson(
          latestAnalysisRef.current,
          latestSelectedIdRef.current,
          latestActiveIdRef.current
        )
      );
    }

    const cpSrc = map.getSource(CHECKPOINTS_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (cpSrc) {
      cpSrc.setData(
        buildCheckpointsGeoJson(
          latestAnalysisRef.current,
          latestActiveIdRef.current
        )
      );
    }

    const hmSrc = map.getSource(HEATMAP_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (hmSrc) {
      hmSrc.setData(buildHeatmapGeoJson(latestHeatmapRef.current));
    }
  };

  useEffect(() => {
    if (!containerRef.current || mapRef.current) {
      return;
    }

    const styleUrl = import.meta.env.VITE_MAP_STYLE_URL || DEFAULT_STYLE_URL;
    const map = new MapLibreMap({
      container: containerRef.current,
      style: styleUrl,
      center: [-98.5, 39.8],
      zoom: 3.8,
    });
    map.addControl(new NavigationControl(), "top-right");
    mapRef.current = map;

    const riskExpr = riskColorMatchExpression();

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined" && containerRef.current) {
      resizeObserver = new ResizeObserver(() => {
        if (typeof map.resize === "function") {
          map.resize();
        }
      });
      resizeObserver.observe(containerRef.current);
    }

    map.on("load", () => {
      mapLoadedRef.current = true;

      map.addSource(HEATMAP_SOURCE_ID, {
        type: "geojson",
        data: EMPTY_FC,
      });
      map.addSource(ROUTES_BASE_SOURCE_ID, {
        type: "geojson",
        data: EMPTY_FC,
      });
      map.addSource(ROUTES_SEGMENTS_SOURCE_ID, {
        type: "geojson",
        data: EMPTY_FC,
      });
      map.addSource(CHECKPOINTS_SOURCE_ID, {
        type: "geojson",
        data: EMPTY_FC,
      });

      // 1. Heatmap layer sits BELOW all route casing and colored stretch lines
      map.addLayer({
        id: HEATMAP_LAYER_ID,
        type: "heatmap",
        source: HEATMAP_SOURCE_ID,
        paint: {
          "heatmap-weight": ["coalesce", ["get", `r${latestHourRef.current}`], 0],
          "heatmap-intensity": 1.15,
          "heatmap-radius": [
            "interpolate",
            ["exponential", 2],
            ["zoom"],
            4,
            16,
            6,
            32,
            8,
            64,
            10,
            120,
            12,
            180,
          ],
          "heatmap-opacity": 0.78,
          "heatmap-color": [
            "interpolate",
            ["linear"],
            ["heatmap-density"],
            0,
            "rgba(0, 0, 0, 0)",
            0.12,
            "rgba(22, 163, 74, 0.35)",
            0.35,
            "rgba(202, 138, 4, 0.55)",
            0.6,
            "rgba(234, 88, 12, 0.72)",
            0.82,
            "rgba(220, 38, 38, 0.86)",
            1,
            "rgba(127, 29, 29, 0.94)",
          ],
        },
      });

      // 2. Recommended route outer distinct blue halo beneath white casing
      map.addLayer({
        id: ROUTES_REC_HALO_LAYER_ID,
        type: "line",
        source: ROUTES_BASE_SOURCE_ID,
        filter: ["==", ["get", "is_recommended"], true],
        layout: {
          "line-join": "round",
          "line-cap": "round",
        },
        paint: {
          "line-color": "#1d4ed8",
          "line-width": [
            "case",
            ["any", ["get", "is_selected"], ["get", "is_highlighted"]],
            14,
            11.5,
          ],
          "line-opacity": 0.88,
        },
      });

      // 3. White casing for non-recommended routes
      map.addLayer({
        id: ROUTES_CASING_OTHER_LAYER_ID,
        type: "line",
        source: ROUTES_BASE_SOURCE_ID,
        filter: ["==", ["get", "is_recommended"], false],
        layout: {
          "line-join": "round",
          "line-cap": "round",
        },
        paint: {
          "line-color": "#ffffff",
          "line-width": [
            "case",
            ["any", ["get", "is_selected"], ["get", "is_highlighted"]],
            10,
            6.5,
          ],
          "line-opacity": 0.95,
        },
      });

      // 4. White casing for recommended route
      map.addLayer({
        id: ROUTES_CASING_REC_LAYER_ID,
        type: "line",
        source: ROUTES_BASE_SOURCE_ID,
        filter: ["==", ["get", "is_recommended"], true],
        layout: {
          "line-join": "round",
          "line-cap": "round",
        },
        paint: {
          "line-color": "#ffffff",
          "line-width": [
            "case",
            ["any", ["get", "is_selected"], ["get", "is_highlighted"]],
            11,
            8.5,
          ],
          "line-opacity": 0.98,
        },
      });

      // 5. Non-recommended routes colored by checkpoint risk stretch
      map.addLayer({
        id: ROUTES_OTHER_LAYER_ID,
        type: "line",
        source: ROUTES_SEGMENTS_SOURCE_ID,
        filter: ["==", ["get", "is_recommended"], false],
        layout: {
          "line-join": "round",
          "line-cap": "round",
        },
        paint: {
          "line-color": riskExpr,
          "line-width": [
            "case",
            ["==", ["get", "is_selected"], true],
            6.5,
            ["==", ["get", "is_highlighted"], true],
            5.5,
            3.5,
          ],
          "line-opacity": [
            "case",
            ["any", ["get", "is_selected"], ["get", "is_highlighted"]],
            0.98,
            0.78,
          ],
        },
      });

      // 6. Recommended route colored by checkpoint risk stretch, drawn thicker & on top
      map.addLayer({
        id: ROUTES_REC_LAYER_ID,
        type: "line",
        source: ROUTES_SEGMENTS_SOURCE_ID,
        filter: ["==", ["get", "is_recommended"], true],
        layout: {
          "line-join": "round",
          "line-cap": "round",
        },
        paint: {
          "line-color": riskExpr,
          "line-width": [
            "case",
            ["==", ["get", "is_selected"], true],
            7.5,
            ["==", ["get", "is_highlighted"], true],
            7,
            5,
          ],
          "line-opacity": 1.0,
        },
      });

      // 7. Single circle layer for checkpoints, smaller at low zoom
      map.addLayer({
        id: CHECKPOINTS_LAYER_ID,
        type: "circle",
        source: CHECKPOINTS_SOURCE_ID,
        paint: {
          "circle-radius": [
            "interpolate",
            ["linear"],
            ["zoom"],
            4,
            ["case", ["==", ["get", "is_selected"], true], 3.4, 2.2],
            7,
            ["case", ["==", ["get", "is_selected"], true], 5.5, 3.8],
            10,
            ["case", ["==", ["get", "is_selected"], true], 7.5, 5.2],
          ],
          "circle-opacity": [
            "case",
            ["==", ["get", "is_selected"], true],
            0.98,
            0.7,
          ],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": [
            "interpolate",
            ["linear"],
            ["zoom"],
            4,
            0.9,
            8,
            1.5,
          ],
          "circle-color": riskExpr,
        },
      });

      const handleRouteClick = (
        e: MapMouseEvent & { features?: MapGeoJSONFeature[] }
      ) => {
        const routeId = e.features?.[0]?.properties?.route_id;
        if (typeof routeId === "string") {
          onSelectRouteRef.current(routeId);
        }
      };
      map.on("click", ROUTES_OTHER_LAYER_ID, handleRouteClick);
      map.on("click", ROUTES_REC_LAYER_ID, handleRouteClick);

      map.on("click", CHECKPOINTS_LAYER_ID, (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const feat = e.features?.[0];
        if (!feat || feat.geometry.type !== "Point") {
          return;
        }
        const props = feat.properties ?? {};
        const coords = feat.geometry.coordinates as [number, number];
        const currentAnalysis = latestAnalysisRef.current;
        const destTz =
          currentAnalysis?.destination_timezone ??
          currentAnalysis?.origin_timezone;
        const windBasis = currentAnalysis?.wind_basis ?? "gust_max";

        const windSpeed =
          props.wind_speed_mph !== null && props.wind_speed_mph !== undefined
            ? Number(props.wind_speed_mph)
            : null;
        const windGusts =
          props.wind_gusts_mph !== null && props.wind_gusts_mph !== undefined
            ? Number(props.wind_gusts_mph)
            : null;
        const windDisplay = formatWindComparison(windSpeed, windGusts, windBasis);

        const etaRaw = String(
          props.eta_destination_local ?? props.eta_utc ?? props.eta_local ?? ""
        );
        const rain =
          props.rain_in_hr !== null && props.rain_in_hr !== undefined
            ? `${Number(props.rain_in_hr).toFixed(2)} in/hr`
            : "—";
        const snow =
          props.snow_in_hr !== null && props.snow_in_hr !== undefined
            ? `${Number(props.snow_in_hr).toFixed(2)} in/hr`
            : "—";
        const drivers = props.drivers ? escapeHtml(String(props.drivers)) : "None";
        const escalated = props.load_escalated ? "Yes" : "No";

        const windHtml =
          windDisplay.activeMetric === null
            ? "—"
            : windDisplay.activeMetric === "gust"
              ? `<strong>${escapeHtml(windDisplay.gustText)}</strong> / ${escapeHtml(windDisplay.sustainedText)}`
              : `<strong>${escapeHtml(windDisplay.sustainedText)}</strong> / ${escapeHtml(windDisplay.gustText)}`;

        const html = `
          <div class="cp-popup">
            <div><strong>Mile ${Number(props.mile).toFixed(1)}</strong> · ${escapeHtml(String(props.risk_label ?? "unknown"))}</div>
            <div>ETA: ${escapeHtml(formatEta(etaRaw, destTz))}</div>
            <div>Wind: ${windHtml}</div>
            <div>Rain: ${rain} · Snow: ${snow}</div>
            <div>Drivers: ${drivers}</div>
            <div>Load escalated: ${escalated}</div>
          </div>
        `;

        popupRef.current?.remove();
        popupRef.current = new Popup({ offset: 10 })
          .setLngLat(coords)
          .setHTML(html)
          .addTo(map);
      });

      for (const layerId of [
        ROUTES_OTHER_LAYER_ID,
        ROUTES_REC_LAYER_ID,
        CHECKPOINTS_LAYER_ID,
      ]) {
        map.on("mouseenter", layerId, () => {
          map.getCanvas().style.cursor = "pointer";
        });
        map.on("mouseleave", layerId, () => {
          map.getCanvas().style.cursor = "";
        });
      }

      syncAllSources();
      if (
        latestAnalysisRef.current &&
        latestAnalysisRef.current.analysis_id !== lastFittedAnalysisIdRef.current &&
        latestAnalysisRef.current.routes.length > 0
      ) {
        fitRoutesToBounds(map, latestAnalysisRef.current);
        lastFittedAnalysisIdRef.current = latestAnalysisRef.current.analysis_id;
      }
    });

    return () => {
      if (pendingRafRef.current !== null) {
        window.cancelAnimationFrame(pendingRafRef.current);
      }
      resizeObserver?.disconnect();
      popupRef.current?.remove();
      map.remove();
      mapRef.current = null;
      mapLoadedRef.current = false;
    };
  }, []);

  // Update routes & checkpoints when analysis, selected, or hovered route changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoadedRef.current) {
      return;
    }

    const baseSrc = map.getSource(ROUTES_BASE_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (baseSrc) {
      baseSrc.setData(
        buildBaseRoutesGeoJson(analysis, selectedRouteId, activeRouteId)
      );
    }

    const segSrc = map.getSource(ROUTES_SEGMENTS_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (segSrc) {
      segSrc.setData(
        buildRiskSegmentRoutesGeoJson(analysis, selectedRouteId, activeRouteId)
      );
    }

    const cpSrc = map.getSource(CHECKPOINTS_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (cpSrc) {
      cpSrc.setData(buildCheckpointsGeoJson(analysis, activeRouteId));
    }

    if (
      analysis &&
      analysis.analysis_id !== lastFittedAnalysisIdRef.current &&
      analysis.routes.length > 0
    ) {
      fitRoutesToBounds(map, analysis);
      lastFittedAnalysisIdRef.current = analysis.analysis_id;
    }
  }, [analysis, selectedRouteId, activeRouteId]);

  // Update heatmap GeoJSON source only when heatmap payload arrives
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoadedRef.current) {
      return;
    }
    const hmSrc = map.getSource(HEATMAP_SOURCE_ID) as
      | GeoJSONSource
      | undefined;
    if (hmSrc) {
      hmSrc.setData(buildHeatmapGeoJson(heatmap));
    }
  }, [heatmap]);

  // Coalesce slider hour changes to one setPaintProperty call per animation frame
  useEffect(() => {
    latestHourRef.current = heatmapHour;
    const map = mapRef.current;
    if (!map || !mapLoadedRef.current || !map.getLayer(HEATMAP_LAYER_ID)) {
      return;
    }

    if (pendingRafRef.current !== null) {
      return;
    }

    pendingRafRef.current = window.requestAnimationFrame(() => {
      pendingRafRef.current = null;
      const activeHour = latestHourRef.current;
      map.setPaintProperty(HEATMAP_LAYER_ID, "heatmap-weight", [
        "coalesce",
        ["get", `r${activeHour}`],
        0,
      ]);
    });
  }, [heatmapHour]);

  return (
    <div className="map-wrapper">
      <div
        ref={containerRef}
        className="map-canvas"
        data-testid="map-container"
        aria-label="Route and weather risk map"
      />
      <MapLegend />
    </div>
  );
}

export default MapView;
