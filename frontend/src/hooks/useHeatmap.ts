import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiRequestError, fetchHeatmap } from "../api/client";
import type { HeatmapResponse } from "../api/types";

export function useHeatmap(
  analysisId: string | null | undefined,
  onExpired?: () => void
) {
  const retriedIdsRef = useRef<Set<string>>(new Set());

  const query = useQuery<HeatmapResponse, ApiRequestError | Error>({
    queryKey: ["heatmap", analysisId],
    queryFn: ({ signal }) => fetchHeatmap(analysisId!, signal),
    enabled: Boolean(analysisId),
    staleTime: 30 * 60 * 1000,
    retry: (failureCount, error) => {
      if (error instanceof ApiRequestError && error.status === 410) {
        return false;
      }
      return failureCount < 1;
    },
  });

  useEffect(() => {
    if (
      analysisId &&
      query.error instanceof ApiRequestError &&
      query.error.status === 410 &&
      onExpired &&
      !retriedIdsRef.current.has(analysisId)
    ) {
      retriedIdsRef.current.add(analysisId);
      onExpired();
    }
  }, [analysisId, query.error, onExpired]);

  return query;
}
