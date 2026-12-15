import type { Feature } from "geojson";
import type { RouteOption } from "../api/types";

const EARTH_RADIUS_MILES = 3958.7613;

function haversineMiles(
  lon1: number,
  lat1: number,
  lon2: number,
  lat2: number
): number {
  const toRad = Math.PI / 180;
  const dLat = (lat2 - lat1) * toRad;
  const dLon = (lon2 - lon1) * toRad;
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1 * toRad) * Math.cos(lat2 * toRad) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_MILES * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function interpolateCoord(
  p0: [number, number],
  p1: [number, number],
  t: number
): [number, number] {
  const clamped = Math.max(0, Math.min(1, t));
  return [
    p0[0] + (p1[0] - p0[0]) * clamped,
    p0[1] + (p1[1] - p0[1]) * clamped,
  ];
}

function slicePolylineByMiles(
  coords: Array<[number, number]>,
  cumMiles: number[],
  startMile: number,
  endMile: number
): Array<[number, number]> {
  const n = coords.length;
  if (n < 2) {
    return coords;
  }
  const s = Math.max(0, Math.min(startMile, cumMiles[n - 1]));
  const e = Math.max(s, Math.min(endMile, cumMiles[n - 1]));

  const out: Array<[number, number]> = [];
  for (let i = 0; i < n - 1; i += 1) {
    const d0 = cumMiles[i];
    const d1 = cumMiles[i + 1];
    if (d1 < s - 1e-9 || d0 > e + 1e-9) {
      continue;
    }
    const segLen = d1 - d0;
    const p0 = coords[i];
    const p1 = coords[i + 1];

    const startPt =
      s > d0 + 1e-9 && segLen > 0
        ? interpolateCoord(p0, p1, (s - d0) / segLen)
        : p0;
    const endPt =
      e < d1 - 1e-9 && segLen > 0
        ? interpolateCoord(p0, p1, (e - d0) / segLen)
        : p1;

    if (out.length === 0) {
      out.push(startPt);
    } else {
      const prev = out[out.length - 1];
      if (prev[0] !== startPt[0] || prev[1] !== startPt[1]) {
        out.push(startPt);
      }
    }
    const last = out[out.length - 1];
    if (last[0] !== endPt[0] || last[1] !== endPt[1]) {
      out.push(endPt);
    }
  }

  if (out.length === 1) {
    out.push(out[0]);
  }
  return out;
}

export interface RouteStretchFlags {
  routeColor: string;
  isRecommended: boolean;
  isSelected: boolean;
  isHighlighted: boolean;
}

/**
 * Split a route polyline into per-checkpoint half-way stretches so MapLibre
 * can color each stretch by checkpoint risk level (grey -999 for unknown).
 */
export function buildRiskStretchFeatures(
  route: RouteOption,
  flags: RouteStretchFlags
): Feature[] {
  const coords = route.geometry.coordinates;
  if (coords.length < 2) {
    return [];
  }

  const cps = route.checkpoints;
  if (cps.length === 0) {
    return [
      {
        type: "Feature",
        properties: {
          route_id: route.route_id,
          route_color: flags.routeColor,
          is_recommended: flags.isRecommended,
          is_selected: flags.isSelected,
          is_highlighted: flags.isHighlighted,
          risk_level: route.max_risk === null ? -999 : route.max_risk,
          risk_label: route.max_risk_label,
        },
        geometry: route.geometry,
      },
    ];
  }

  const cumMiles: number[] = [0];
  for (let i = 1; i < coords.length; i += 1) {
    const prev = coords[i - 1];
    const curr = coords[i];
    cumMiles.push(
      cumMiles[i - 1] + haversineMiles(prev[0], prev[1], curr[0], curr[1])
    );
  }
  const polyTotal = cumMiles[cumMiles.length - 1];
  const cpMaxMile = Math.max(
    route.distance_miles || 0,
    cps[cps.length - 1].mile || 0,
    1e-6
  );
  const scale = polyTotal > 0 ? polyTotal / cpMaxMile : 1;

  const features: Feature[] = [];
  for (let i = 0; i < cps.length; i += 1) {
    const cp = cps[i];
    const rawStart = i === 0 ? 0 : (cps[i - 1].mile + cp.mile) / 2;
    const rawEnd =
      i === cps.length - 1 ? cpMaxMile : (cp.mile + cps[i + 1].mile) / 2;

    const segCoords = slicePolylineByMiles(
      coords,
      cumMiles,
      rawStart * scale,
      rawEnd * scale
    );
    if (segCoords.length < 2) {
      continue;
    }

    features.push({
      type: "Feature",
      properties: {
        route_id: route.route_id,
        checkpoint_index: cp.index,
        route_color: flags.routeColor,
        is_recommended: flags.isRecommended,
        is_selected: flags.isSelected,
        is_highlighted: flags.isHighlighted,
        risk_level: cp.risk_level === null ? -999 : cp.risk_level,
        risk_label: cp.risk_label,
      },
      geometry: {
        type: "LineString",
        coordinates: segCoords,
      },
    });
  }

  return features;
}
