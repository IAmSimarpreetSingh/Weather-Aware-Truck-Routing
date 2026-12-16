import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { geocodeLocations } from "../api/client";
import type { GeocodeCandidate } from "../api/types";

export const GEOCODE_DEBOUNCE_MS = 450;
export const GEOCODE_MIN_CHARS = 3;

export function normalizeGeocodeQuery(value: string): string {
  return value.trim().replace(/\s+/g, " ");
}

export function useDebouncedValue<T>(
  value: T,
  delayMs = GEOCODE_DEBOUNCE_MS
): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

export function useGeocode(query: string, enabled = true) {
  const normalized = normalizeGeocodeQuery(query);
  const debounced = useDebouncedValue(normalized, GEOCODE_DEBOUNCE_MS);

  return useQuery<GeocodeCandidate[]>({
    queryKey: ["geocode", debounced.toLowerCase()],
    queryFn: ({ signal }) => geocodeLocations(debounced, signal),
    enabled: enabled && debounced.length >= GEOCODE_MIN_CHARS,
    staleTime: 30 * 60 * 1000,
    retry: false,
  });
}
