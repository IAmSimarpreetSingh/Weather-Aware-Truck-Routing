import { useState } from "react";
import { RISK_COLOR_SCALE, UNKNOWN_RISK_COLOR } from "../lib/riskColors";

const LEGEND_ITEMS = [
  RISK_COLOR_SCALE[0],
  RISK_COLOR_SCALE[1],
  RISK_COLOR_SCALE[2],
  RISK_COLOR_SCALE[3],
  RISK_COLOR_SCALE[4],
  UNKNOWN_RISK_COLOR,
];

export function MapLegend() {
  const [open, setOpen] = useState(false);

  return (
    <div className="map-legend-wrap">
      {open && (
        <div
          className="legend-popover"
          role="dialog"
          aria-label="Risk threshold table and load rules"
        >
          <div className="legend-popover__header">
            <strong>Risk Thresholds & Load Rules</strong>
            <button
              type="button"
              className="legend-close-btn"
              onClick={() => setOpen(false)}
              aria-label="Close risk rules"
            >
              ×
            </button>
          </div>
          <table className="legend-table">
            <thead>
              <tr>
                <th>Level</th>
                <th>Wind (mph)</th>
                <th>Rain (in/hr)</th>
                <th>Snow (in/hr)</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Low</td>
                <td>&lt; 25</td>
                <td>&lt; 0.10</td>
                <td>&lt; 0.5</td>
              </tr>
              <tr>
                <td>Moderate</td>
                <td>25 – &lt;35</td>
                <td>0.10 – &lt;0.25</td>
                <td>0.5 – &lt;1.0</td>
              </tr>
              <tr>
                <td>High</td>
                <td>35 – &lt;45</td>
                <td>0.25 – &lt;0.50</td>
                <td>1.0 – &lt;2.0</td>
              </tr>
              <tr>
                <td>Severe</td>
                <td>45 – &lt;55</td>
                <td>0.50 – 1.00</td>
                <td>2.0 – 3.0</td>
              </tr>
              <tr>
                <td>No Travel</td>
                <td>55+</td>
                <td>&gt; 1.00</td>
                <td>&gt; 3.0</td>
              </tr>
            </tbody>
          </table>
          <div className="legend-load-rules">
            <strong>Load Weight Rules (only raise risk):</strong>
            <ul>
              <li>Wind 55+ mph: No Travel for any load</li>
              <li>Wind 45–54 mph &amp; load over 30,000 lb: No Travel</li>
              <li>Wind 35–44 mph &amp; load over 40,000 lb: Severe</li>
            </ul>
          </div>
        </div>
      )}

      <div className="map-legend" aria-label="Risk color legend">
        <div className="map-legend__items">
          {LEGEND_ITEMS.map((item) => (
            <span key={item.label} className="map-legend__item">
              <span
                className="map-legend__swatch"
                style={{ backgroundColor: item.hex }}
              />
              <span>{item.label === "unknown" ? "Unknown" : item.label}</span>
            </span>
          ))}
        </div>
        <button
          type="button"
          className="legend-info-btn"
          aria-label="Risk thresholds and load rules"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          title="Risk thresholds and load rules"
        >
          i
        </button>
      </div>
    </div>
  );
}
