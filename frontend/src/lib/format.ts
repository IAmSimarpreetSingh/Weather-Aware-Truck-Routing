export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) {
    return "—";
  }
  const totalMinutes = Math.round(seconds / 60);
  const hours = Math.floor(totalMinutes / 60);
  const mins = totalMinutes % 60;
  if (hours === 0) {
    return `${mins}m`;
  }
  return `${hours}h ${String(mins).padStart(2, "0")}m`;
}

export function formatMiles(miles: number): string {
  if (!Number.isFinite(miles)) {
    return "—";
  }
  return `${miles.toFixed(1)} mi`;
}

export function formatEta(isoString: string, timeZone?: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  const baseOptions: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZoneName: "short",
  };
  if (timeZone) {
    try {
      return new Intl.DateTimeFormat("en-US", {
        ...baseOptions,
        timeZone,
      }).format(date);
    } catch {
      // Fall back to default formatting if an invalid TZ string is passed
    }
  }
  return new Intl.DateTimeFormat("en-US", baseOptions).format(date);
}

export function formatHourInTimezone(
  startTimeIso: string,
  hourOffset: number,
  timeZone?: string
): string {
  const base = new Date(startTimeIso);
  if (Number.isNaN(base.getTime())) {
    return `+${hourOffset}h`;
  }
  const target = new Date(base.getTime() + hourOffset * 3_600_000);
  const baseOptions: Intl.DateTimeFormatOptions = {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZoneName: "short",
  };
  if (timeZone) {
    try {
      return new Intl.DateTimeFormat("en-US", {
        ...baseOptions,
        timeZone,
      }).format(target);
    } catch {
      // Fallback below
    }
  }
  return new Intl.DateTimeFormat("en-US", baseOptions).format(target);
}

export function formatWeatherNumber(
  value: number | null | undefined,
  unit: string,
  decimals = 1
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return `${value.toFixed(decimals)} ${unit}`;
}

export interface WindComparisonDisplay {
  activeMetric: "gust" | "sustained" | null;
  gustText: string;
  sustainedText: string;
  fullText: string;
}

export function formatWindComparison(
  windSpeedMph: number | null | undefined,
  windGustsMph: number | null | undefined,
  windBasis: "gust_max" | "sustained" = "gust_max"
): WindComparisonDisplay {
  const hasSust =
    windSpeedMph !== null &&
    windSpeedMph !== undefined &&
    Number.isFinite(windSpeedMph);
  const hasGust =
    windGustsMph !== null &&
    windGustsMph !== undefined &&
    Number.isFinite(windGustsMph);

  if (!hasSust && !hasGust) {
    return {
      activeMetric: null,
      gustText: "—",
      sustainedText: "—",
      fullText: "—",
    };
  }

  let activeMetric: "gust" | "sustained";
  if (windBasis === "sustained") {
    activeMetric = "sustained";
  } else if (hasGust && hasSust) {
    activeMetric = windGustsMph! >= windSpeedMph! ? "gust" : "sustained";
  } else {
    activeMetric = hasGust ? "gust" : "sustained";
  }

  const sustVal = hasSust ? `${Math.round(windSpeedMph!)} mph` : "—";
  const gustVal = hasGust ? `${Math.round(windGustsMph!)} mph` : "—";

  const gustText =
    activeMetric === "gust" ? `${gustVal} (gust, used)` : `${gustVal} (gust)`;
  const sustainedText =
    activeMetric === "sustained"
      ? `${sustVal} (sustained, used)`
      : `${sustVal} (sustained)`;

  const fullText =
    activeMetric === "gust"
      ? `${gustText} / ${sustainedText}`
      : `${sustainedText} / ${gustText}`;

  return {
    activeMetric,
    gustText,
    sustainedText,
    fullText,
  };
}

export function defaultDepartureInputValue(now: Date = new Date()): string {
  const target = new Date(now.getTime());
  target.setMinutes(0, 0, 0);
  target.setHours(target.getHours() + 1);
  const yyyy = target.getFullYear();
  const mm = String(target.getMonth() + 1).padStart(2, "0");
  const dd = String(target.getDate()).padStart(2, "0");
  const hh = String(target.getHours()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}T${hh}:00`;
}
