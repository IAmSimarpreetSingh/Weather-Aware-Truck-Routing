import { useCallback, useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiRequestError, fetchHeatmap } from "../api/client";
import type { HeatmapResponse } from "../api/types";

export function useHeatmap(
  analysisId: string | null | undefined,
  onRegenerateAnalysis?: () => void
) {
  const refreshedIdsRef = useRef<Set<string>>(new Set());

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

  const isExpired =
    Boolean(analysisId) &&
    query.error instanceof ApiRequestError &&
    query.error.status === 410;

  // Keep existing routes visible on 410 instead of looping automatic route re-runs;
  // allow a guarded explicit refresh only once per expired analysisId.
  useEffect(() => {
    if (!analysisId) {
      return;
    }
    if (query.isSuccess) {
      refreshedIdsRef.current.delete(analysisId);
    }
  }, [analysisId, query.isSuccess]);

  const refreshAnalysis = useCallback(() => {
    if (!analysisId || !onRegenerateAnalysis) {
      return;
    }
    if (refreshedIdsRef.current.has(analysisId)) {
      return;
    }
    refreshedIdsRef.current.add(analysisId);
    onRegenerateAnalysis();
  }, [analysisId, onRegenerateAnalysis]);

  return {
    ...query,
    isExpired,
    refreshAnalysis,
  };
}
