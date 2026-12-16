import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import type { HeatmapResponse } from "../api/types";
import { formatHourInTimezone } from "../lib/format";

interface HeatmapSliderProps {
  heatmap: HeatmapResponse | null;
  hour: number;
  originTimezone: string;
  isLoading: boolean;
  isExpired?: boolean;
  errorMessage: string | null;
  onChangeHour: (hour: number) => void;
  onRefreshExpired?: () => void;
}

export function computeAvailableHours(heatmap: HeatmapResponse | null): boolean[] {
  const flags = new Array<boolean>(48).fill(false);
  if (!heatmap || heatmap.points.length === 0) {
    return flags;
  }
  for (let h = 0; h < 48; h += 1) {
    flags[h] = heatmap.points.some(([, , levels]) => levels[h] !== null && levels[h] !== undefined);
  }
  return flags;
}

function findNearestEnabledHour(
  target: number,
  available: boolean[],
  direction: 1 | -1 = 1
): number {
  const clamped = Math.max(0, Math.min(47, target));
  if (available[clamped]) {
    return clamped;
  }
  for (let offset = 1; offset < 48; offset += 1) {
    const primary = clamped + direction * offset;
    if (primary >= 0 && primary < 48 && available[primary]) {
      return primary;
    }
    const secondary = clamped - direction * offset;
    if (secondary >= 0 && secondary < 48 && available[secondary]) {
      return secondary;
    }
  }
  return clamped;
}

export function HeatmapSlider({
  heatmap,
  hour,
  originTimezone,
  isLoading,
  isExpired = false,
  errorMessage,
  onChangeHour,
  onRefreshExpired,
}: HeatmapSliderProps) {
  const [isPlaying, setIsPlaying] = useState(false);
  const availableHours = useMemo(() => computeAvailableHours(heatmap), [heatmap]);
  const enabledList = useMemo(
    () =>
      availableHours
        .map((ok, idx) => (ok ? idx : -1))
        .filter((idx) => idx !== -1),
    [availableHours]
  );

  const hasAnyData = enabledList.length > 0;

  useEffect(() => {
    if (!hasAnyData) {
      setIsPlaying(false);
      return;
    }
    if (!availableHours[hour]) {
      onChangeHour(enabledList[0]);
    }
  }, [hasAnyData, availableHours, hour, enabledList, onChangeHour]);

  useEffect(() => {
    if (!isPlaying || !hasAnyData) {
      return;
    }
    const timer = window.setInterval(() => {
      const currentPos = enabledList.indexOf(hour);
      const nextPos = currentPos === -1 ? 0 : (currentPos + 1) % enabledList.length;
      onChangeHour(enabledList[nextPos]);
    }, 300);
    return () => window.clearInterval(timer);
  }, [isPlaying, hasAnyData, enabledList, hour, onChangeHour]);

  const handleRangeChange = (nextRaw: number) => {
    if (!hasAnyData) {
      return;
    }
    const dir: 1 | -1 = nextRaw >= hour ? 1 : -1;
    onChangeHour(findNearestEnabledHour(nextRaw, availableHours, dir));
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (!hasAnyData) {
      return;
    }
    if (e.key === "ArrowRight" || e.key === "ArrowUp") {
      e.preventDefault();
      const idx = enabledList.indexOf(hour);
      if (idx !== -1 && idx + 1 < enabledList.length) {
        onChangeHour(enabledList[idx + 1]);
      }
    } else if (e.key === "ArrowLeft" || e.key === "ArrowDown") {
      e.preventDefault();
      const idx = enabledList.indexOf(hour);
      if (idx > 0) {
        onChangeHour(enabledList[idx - 1]);
      }
    }
  };

  return (
    <section className="panel heatmap-slider-panel" aria-label="48-hour weather heatmap timeline">
      <div className="heatmap-slider-header">
        <div>
          <strong>0–48h Weather Risk Heatmap</strong>
          <span className="heatmap-time-label">
            {heatmap
              ? ` · +${hour}h (${formatHourInTimezone(heatmap.start_time, hour, originTimezone)})`
              : isLoading
                ? " · Loading 48h grid…"
                : ""}
          </span>
        </div>

        <div className="heatmap-slider-controls">
          {isExpired ? (
            <span className="heatmap-error-pill" role="status">
              Weather heatmap expired. Existing routes remain valid.
              {onRefreshExpired && (
                <>
                  {" "}
                  <button
                    type="button"
                    className="link-btn"
                    onClick={onRefreshExpired}
                  >
                    Refresh weather
                  </button>
                </>
              )}
            </span>
          ) : (
            errorMessage && (
              <span className="heatmap-error-pill" role="status">
                Heatmap unavailable: {errorMessage}
              </span>
            )
          )}
          <button
            type="button"
            className="secondary-btn"
            disabled={!hasAnyData || enabledList.length <= 1}
            onClick={() => setIsPlaying((p) => !p)}
          >
            {isPlaying ? "Pause" : "Play"}
          </button>
        </div>
      </div>

      <div className="heatmap-range-row">
        <input
          id="heatmap-hour-slider"
          type="range"
          min={0}
          max={47}
          step={1}
          value={hour}
          disabled={!hasAnyData}
          aria-label="Forecast hour offset"
          onChange={(e) => handleRangeChange(Number(e.target.value))}
          onKeyDown={handleKeyDown}
        />
        <div className="heatmap-ticks" aria-hidden="true">
          {availableHours.map((enabled, idx) => (
            <button
              key={idx}
              type="button"
              tabIndex={-1}
              disabled={!enabled}
              className={`heatmap-tick ${idx === hour ? "is-active" : ""} ${
                enabled ? "" : "is-disabled"
              }`}
              title={enabled ? `Hour +${idx}` : `Hour +${idx} (beyond forecast horizon)`}
              onClick={() => enabled && onChangeHour(idx)}
            />
          ))}
        </div>
      </div>
    </section>
  );
}
