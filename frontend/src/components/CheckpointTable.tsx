import type { RouteOption } from "../api/types";
import {
  formatEta,
  formatMiles,
  formatWeatherNumber,
  formatWindComparison,
} from "../lib/format";
import { getRiskMeta } from "../lib/riskColors";

interface CheckpointTableProps {
  route: RouteOption | null;
  destinationTimezone?: string;
  windBasis?: "gust_max" | "sustained";
}

export function CheckpointTable({
  route,
  destinationTimezone,
  windBasis = "gust_max",
}: CheckpointTableProps) {
  if (!route) {
    return null;
  }

  return (
    <section className="panel checkpoint-table-panel">
      <div className="panel-header">
        <div>
          <h2>Checkpoints — {route.summary}</h2>
          <span className="table-subtitle">
            ETA shown in destination local time
            {destinationTimezone ? ` (${destinationTimezone})` : ""}
          </span>
        </div>
        <span>{route.checkpoints.length} points</span>
      </div>

      <div className="table-wrap">
        <table className="checkpoint-table">
          <thead>
            <tr>
              <th>Mile</th>
              <th>Segment length</th>
              <th>ETA</th>
              <th>Wind</th>
              <th>Rain</th>
              <th>Snow</th>
              <th>Risk</th>
              <th>Drivers</th>
            </tr>
          </thead>
          <tbody>
            {route.checkpoints.map((cp) => {
              const riskMeta = getRiskMeta(cp.risk_level, cp.risk_label);
              const wind = formatWindComparison(
                cp.wind_speed_mph,
                cp.wind_gusts_mph,
                windBasis
              );
              const etaSource =
                cp.eta_destination_local ?? cp.eta_utc ?? cp.eta_local;

              return (
                <tr key={cp.index}>
                  <td>{cp.mile.toFixed(1)}</td>
                  <td>{formatMiles(cp.cell_miles)}</td>
                  <td>{formatEta(etaSource, destinationTimezone)}</td>
                  <td className="wind-cell">
                    {wind.activeMetric === null ? (
                      "—"
                    ) : wind.activeMetric === "gust" ? (
                      <>
                        <strong>{wind.gustText}</strong> / {wind.sustainedText}
                      </>
                    ) : (
                      <>
                        <strong>{wind.sustainedText}</strong> / {wind.gustText}
                      </>
                    )}
                  </td>
                  <td>{formatWeatherNumber(cp.rain_in_hr, "in/hr", 2)}</td>
                  <td>{formatWeatherNumber(cp.snow_in_hr, "in/hr", 2)}</td>
                  <td>
                    <span
                      className="badge"
                      style={{
                        backgroundColor: riskMeta.bgHex,
                        color: riskMeta.textHex,
                      }}
                    >
                      {riskMeta.label}
                    </span>
                  </td>
                  <td>
                    {cp.drivers.length > 0 ? cp.drivers.join(", ") : "—"}
                    {cp.load_escalated && (
                      <span
                        className="load-flag"
                        title="Escalated by load weight"
                      >
                        {" "}
                        (load+)
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
