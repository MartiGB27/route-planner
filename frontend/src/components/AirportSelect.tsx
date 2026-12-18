import { useApi } from "../hooks";
import type { AirportList } from "../types";

/** Airports the weather ETLs follow, for the Planner and Insights. */
export function useWeatherAirports() {
  return useApi<AirportList>("/analytics/airports?country=ES&weather_only=true");
}

export function AirportSelect({ label, value, onChange, airports }: {
  label: string;
  value: string;
  onChange: (iata: string) => void;
  airports: AirportList | null;
}) {
  // Before the first ETL run there is no list yet: a code can still be typed.
  if (!airports || airports.items.length === 0) {
    return (
      <label>
        {label}
        <input value={value} required pattern="[A-Za-z]{3}" maxLength={3} size={6}
               onChange={(e) => onChange(e.target.value.toUpperCase())} />
      </label>
    );
  }
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {!airports.items.some((a) => a.iata === value) && <option value={value}>{value}</option>}
        {airports.items.map((a) => (
          <option key={a.iata} value={a.iata}>
            {a.iata} · {a.city ?? a.name}
          </option>
        ))}
      </select>
    </label>
  );
}
