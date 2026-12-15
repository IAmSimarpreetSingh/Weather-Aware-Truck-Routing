import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { geocodeLocations } from "../api/client";
import type { GeocodeCandidate } from "../api/types";

export function useDebouncedValue<T>(value: T, delayMs = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

export function useGeocode(query: string, enabled = true) {
  const trimmed = query.trim();
  const debounced = useDebouncedValue(trimmed, 300);

  return useQuery<GeocodeCandidate[]>({
    queryKey: ["geocode", debounced],
    queryFn: ({ signal }) => geocodeLocations(debounced, signal),
    enabled: enabled && debounced.length >= 2,
    staleTime: 30 * 60 * 1000,
    retry: false,
  });
}
