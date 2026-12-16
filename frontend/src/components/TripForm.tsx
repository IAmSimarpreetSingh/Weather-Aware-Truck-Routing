import { useState, type FormEvent } from "react";
import type { AnalyzeRequest, GeocodeCandidate, PlaceInput } from "../api/types";
import { useGeocode } from "../hooks/useGeocode";
import { defaultDepartureInputValue } from "../lib/format";

interface TripFormProps {
  isSubmitting: boolean;
  onSubmit: (request: AnalyzeRequest) => void;
}

interface PlaceFieldState {
  text: string;
  selected: GeocodeCandidate | null;
  dropdownOpen: boolean;
}

function LocationAutocompleteInput({
  id,
  label,
  placeholder,
  state,
  onChangeText,
  onSelectCandidate,
  onFocusOpen,
  onBlurClose,
}: {
  id: string;
  label: string;
  placeholder: string;
  state: PlaceFieldState;
  onChangeText: (text: string) => void;
  onSelectCandidate: (candidate: GeocodeCandidate) => void;
  onFocusOpen: () => void;
  onBlurClose: () => void;
}) {
  const { data: candidates = [], isFetching } = useGeocode(
    state.text,
    state.dropdownOpen && !state.selected
  );

  const showMenu =
    state.dropdownOpen &&
    !state.selected &&
    state.text.trim().length >= 3 &&
    (isFetching || candidates.length > 0);

  return (
    <div className="field autocomplete-field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="text"
        value={state.text}
        placeholder={placeholder}
        autoComplete="off"
        required
        onChange={(e) => onChangeText(e.target.value)}
        onFocus={onFocusOpen}
        onBlur={() => {
          window.setTimeout(onBlurClose, 150);
        }}
      />
      {showMenu && (
        <ul className="autocomplete-list" role="listbox" aria-label={`${label} suggestions`}>
          {isFetching && candidates.length === 0 && (
            <li className="autocomplete-status">Searching locations…</li>
          )}
          {candidates.map((cand, idx) => (
            <li key={`${cand.lat}-${cand.lon}-${idx}`}>
              <button
                type="button"
                className="autocomplete-option"
                onMouseDown={(e) => {
                  e.preventDefault();
                  onSelectCandidate(cand);
                }}
              >
                <span>{cand.label}</span>
                {cand.country && <small>{cand.country}</small>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function TripForm({ isSubmitting, onSubmit }: TripFormProps) {
  const [origin, setOrigin] = useState<PlaceFieldState>({
    text: "",
    selected: null,
    dropdownOpen: false,
  });
  const [destination, setDestination] = useState<PlaceFieldState>({
    text: "",
    selected: null,
    dropdownOpen: false,
  });
  const [departureTime, setDepartureTime] = useState<string>(() =>
    defaultDepartureInputValue()
  );
  const [loadLb, setLoadLb] = useState<string>("35000");
  const [formError, setFormError] = useState<string | null>(null);

  const buildPlace = (field: PlaceFieldState): PlaceInput => {
    if (field.selected) {
      return {
        label: field.selected.label,
        lat: field.selected.lat,
        lon: field.selected.lon,
      };
    }
    return { label: field.text.trim() };
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!origin.text.trim() || !destination.text.trim()) {
      setFormError("Enter both an origin and a destination.");
      return;
    }

    const parsedLoad = Number(loadLb);
    if (!Number.isFinite(parsedLoad) || parsedLoad < 0) {
      setFormError("Load weight must be a valid non-negative number in pounds.");
      return;
    }

    onSubmit({
      origin: buildPlace(origin),
      destination: buildPlace(destination),
      departure_time: departureTime,
      load_lb: parsedLoad,
    });
  };

  const handleLoadExampleTrip = () => {
    setFormError(null);
    setOrigin({
      text: "Dallas, TX",
      selected: {
        label: "Dallas, TX",
        lat: 32.7767,
        lon: -96.797,
        country: "US",
      },
      dropdownOpen: false,
    });
    setDestination({
      text: "Denver, CO",
      selected: {
        label: "Denver, CO",
        lat: 39.7392,
        lon: -104.9903,
        country: "US",
      },
      dropdownOpen: false,
    });
    setLoadLb("42000");
    setDepartureTime(defaultDepartureInputValue());
  };

  return (
    <form className="trip-form" onSubmit={handleSubmit}>
      <h2>Trip Parameters</h2>

      <LocationAutocompleteInput
        id="origin-input"
        label="Origin"
        placeholder="e.g. Denver, CO"
        state={origin}
        onChangeText={(text) =>
          setOrigin({ text, selected: null, dropdownOpen: true })
        }
        onSelectCandidate={(selected) =>
          setOrigin({
            text: selected.label,
            selected,
            dropdownOpen: false,
          })
        }
        onFocusOpen={() =>
          setOrigin((prev) => ({ ...prev, dropdownOpen: true }))
        }
        onBlurClose={() =>
          setOrigin((prev) => ({ ...prev, dropdownOpen: false }))
        }
      />

      <LocationAutocompleteInput
        id="destination-input"
        label="Destination"
        placeholder="e.g. Cheyenne, WY"
        state={destination}
        onChangeText={(text) =>
          setDestination({ text, selected: null, dropdownOpen: true })
        }
        onSelectCandidate={(selected) =>
          setDestination({
            text: selected.label,
            selected,
            dropdownOpen: false,
          })
        }
        onFocusOpen={() =>
          setDestination((prev) => ({ ...prev, dropdownOpen: true }))
        }
        onBlurClose={() =>
          setDestination((prev) => ({ ...prev, dropdownOpen: false }))
        }
      />

      <div className="field-row">
        <div className="field">
          <label htmlFor="departure-input">Departure (origin local time)</label>
          <input
            id="departure-input"
            type="datetime-local"
            value={departureTime}
            onChange={(e) => setDepartureTime(e.target.value)}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="load-input">Load Weight (lb)</label>
          <input
            id="load-input"
            type="number"
            min={0}
            max={200000}
            step={500}
            value={loadLb}
            onChange={(e) => setLoadLb(e.target.value)}
            required
          />
        </div>
      </div>

      {formError && (
        <div className="alert alert-error" role="alert">
          {formError}
        </div>
      )}

      <button type="submit" className="primary-btn" disabled={isSubmitting}>
        {isSubmitting ? "Analyzing Routes…" : "Analyze Routes & Weather"}
      </button>

      <div className="form-footer-actions">
        <button
          type="button"
          className="link-btn"
          onClick={handleLoadExampleTrip}
          disabled={isSubmitting}
        >
          Load example trip (Dallas, TX → Denver, CO, 42,000 lb)
        </button>
      </div>
    </form>
  );
}
