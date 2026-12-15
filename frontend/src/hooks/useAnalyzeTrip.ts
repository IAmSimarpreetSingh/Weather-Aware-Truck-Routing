import { useCallback, useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { analyzeTrip } from "../api/client";
import type { AnalyzeRequest, AnalyzeResponse } from "../api/types";

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useAnalyzeTrip() {
  const [lastRequest, setLastRequest] = useState<AnalyzeRequest | null>(null);
  const [analysis, setAnalysis] = useState<AnalyzeResponse | null>(null);
  const [cancelledNotice, setCancelledNotice] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const mutation = useMutation({
    mutationFn: async (request: AnalyzeRequest) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setCancelledNotice(false);
      return analyzeTrip(request, controller.signal);
    },
    onSuccess: (data) => {
      setCancelledNotice(false);
      setAnalysis(data);
    },
  });

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const submit = useCallback(
    (request: AnalyzeRequest) => {
      setLastRequest(request);
      mutation.mutate(request);
    },
    [mutation]
  );

  const reanalyze = useCallback(() => {
    if (lastRequest) {
      mutation.mutate(lastRequest);
    }
  }, [lastRequest, mutation]);

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setCancelledNotice(true);
    mutation.reset();
  }, [mutation]);

  const visibleError =
    mutation.error && !isAbortError(mutation.error) ? mutation.error : null;

  return {
    analysis,
    lastRequest,
    isLoading: mutation.isPending,
    error: visibleError,
    cancelledNotice,
    submit,
    reanalyze,
    cancel,
  };
}
