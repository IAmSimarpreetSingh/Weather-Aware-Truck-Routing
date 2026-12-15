import type { RiskLabel, RiskLevel } from "../api/types";

export interface RiskColorMeta {
  level: RiskLevel | null;
  label: RiskLabel;
  hex: string;
  bgHex: string;
  textHex: string;
}

export const UNKNOWN_RISK_COLOR: RiskColorMeta = {
  level: null,
  label: "unknown",
  hex: "#64748b",
  bgHex: "#e2e8f0",
  textHex: "#334155",
};

export const RISK_COLOR_SCALE: Record<RiskLevel, RiskColorMeta> = {
  0: {
    level: 0,
    label: "Low",
    hex: "#16a34a",
    bgHex: "#dcfce7",
    textHex: "#166534",
  },
  1: {
    level: 1,
    label: "Moderate",
    hex: "#ca8a04",
    bgHex: "#fef9c3",
    textHex: "#854d0e",
  },
  2: {
    level: 2,
    label: "High",
    hex: "#ea580c",
    bgHex: "#ffedd5",
    textHex: "#9a3412",
  },
  3: {
    level: 3,
    label: "Severe",
    hex: "#dc2626",
    bgHex: "#fee2e2",
    textHex: "#991b1b",
  },
  4: {
    level: 4,
    label: "No Travel",
    hex: "#7f1d1d",
    bgHex: "#fecaca",
    textHex: "#450a0a",
  },
};

export function getRiskMeta(
  level: RiskLevel | number | null | undefined,
  label?: RiskLabel | string
): RiskColorMeta {
  if (label === "unknown" || level === null || level === undefined) {
    return UNKNOWN_RISK_COLOR;
  }
  if (level === 0 || level === 1 || level === 2 || level === 3 || level === 4) {
    return RISK_COLOR_SCALE[level];
  }
  return UNKNOWN_RISK_COLOR;
}

export function getRiskColor(
  level: RiskLevel | number | null | undefined,
  label?: RiskLabel | string
): string {
  return getRiskMeta(level, label).hex;
}

export const ROUTE_PALETTE = ["#2563eb", "#0891b2", "#7c3aed"] as const;

export function getRouteColor(index: number): string {
  return ROUTE_PALETTE[((index % ROUTE_PALETTE.length) + ROUTE_PALETTE.length) % ROUTE_PALETTE.length];
}
