import { useState, type FormEvent } from "react";
import { api, ApiError, query } from "../api";
import { Card, ErrorBox, Freshness, RiskBadge } from "../components/ui";
import { localInputHoursFromNow, localInputToIso, utc, when } from "../format";
import { useApi } from "../hooks";
import type { Alternatives, Briefing, Overview, Risk } from "../types";

const DECISION_TONE: Record<string, string> = {
  propose_alternatives: "severe",
  expect_departure_delay: "severe",
  proceed_with_caution: "caution",
  proceed: "ok",
  insufficient_data: "unknown",
  beyond_forecast: "unknown",
};

// TAFs reach 24 to 30 hours ahead: later departures cannot be rated.
const MAX_HOURS_AHEAD = 30;

export function PlannerPage() {
  // Airports with weather data, as suggestions for the two fields.
  const overview = useApi<Overview>("/analytics/countries/ES/overview");
  const [origin, setOrigin] = useState("BCN");
  const [dest, setDest] = useState("MAD");
  const [departure, setDeparture] = useState("");
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const [alternatives, setAlternatives] = useState<Alternatives | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function plan(event?: FormEvent) {
    event?.preventDefault();
    setBusy(true);
    setError(null);
    setAlternatives(null);
    try {
      const params = query({ departure_at: localInputToIso(departure) });
      const result = await api.get<Briefing>(`/analytics/routes/${origin}/${dest}/briefing${params}`);
      setBriefing(result);
      if (result.decision === "propose_alternatives") await findAlternatives();
    } catch (e) {
      setBriefing(null);
      setError(e as ApiError);
    } finally {
      setBusy(false);
    }
  }

  async function findAlternatives() {
    try {
      const params = query({ departure_at: localInputToIso(departure), limit: 5, max_distance_km: 500 });
      setAlternatives(await api.get<Alternatives>(`/analytics/routes/${origin}/${dest}/alternatives${params}`));
    } catch (e) {
      setError(e as ApiError);
    }
  }

  return (
    <>
      <Card title="Plan a flight">
        <form className="inline" onSubmit={plan}>
          <label>
            From
            <input list="airports" value={origin} required pattern="[A-Za-z]{3}" maxLength={3} size={6}
                   onChange={(e) => setOrigin(e.target.value.toUpperCase())} />
          </label>
          <button type="button" className="secondary" title="Swap" onClick={() => { setOrigin(dest); setDest(origin); }}>⇄</button>
          <label>
            To
            <input list="airports" value={dest} required pattern="[A-Za-z]{3}" maxLength={3} size={6}
                   onChange={(e) => setDest(e.target.value.toUpperCase())} />
          </label>
          <label>
            Departure (your local time; empty = now)
            <input type="datetime-local" value={departure} onChange={(e) => setDeparture(e.target.value)}
                   min={localInputHoursFromNow(0)} max={localInputHoursFromNow(MAX_HOURS_AHEAD)} />
          </label>
          <button type="submit" disabled={busy}>{busy ? "Checking…" : "Get briefing"}</button>
          <datalist id="airports">
            {overview.data?.airports.map((a) => <option key={a.iata} value={a.iata}>{a.size ?? ""}</option>)}
          </datalist>
        </form>
        <p className="note">Weather forecasts (TAF) reach 24 to 30 hours ahead, so departures can be planned up to {MAX_HOURS_AHEAD} hours from now.</p>
        <ErrorBox error={error} />
      </Card>

      {briefing && <BriefingView briefing={briefing} onAlternatives={findAlternatives} />}
      {alternatives && <AlternativesView data={alternatives} destination={dest} />}
    </>
  );
}

function BriefingView({ briefing: b, onAlternatives }: { briefing: Briefing; onAlternatives: () => void }) {
  const tone = DECISION_TONE[b.decision] ?? "unknown";
  return (
    <>
      <div className={`decision level-${tone}`}>
        <div>
          <strong>{b.origin.iata} → {b.destination.iata}: {b.decision_text}</strong>
          <div className="small">
            {b.route.distance_km} km · {b.route.flight_time_min} min
            {b.route.source === "estimated" ? " (estimated)" : ""}
            {b.route.co2_kg_per_passenger ? ` · ${b.route.co2_kg_per_passenger} kg CO₂ per passenger` : ""}
            {" "}· departs {when(b.departure_at)} ({utc(b.departure_at)}), arrives {when(b.arrival_at)} ({utc(b.arrival_at)})
          </div>
          {b.decision === "beyond_forecast" && b.forecast_until && (
            <div className="small">The forecasts for these airports end at {when(b.forecast_until)} ({utc(b.forecast_until)}).</div>
          )}
        </div>
        {b.decision !== "propose_alternatives" && (
          <button className="secondary" onClick={onAlternatives}>Show alternative airports</button>
        )}
      </div>

      <div className="grid">
        {b.origin_at_departure.source === "observation" ? (
          <RiskCard title={`Origin now · ${b.origin.iata}`} subtitle={`${b.origin.name} · latest observation`}
                    risk={b.origin_at_departure.risk} raw={b.origin_at_departure.raw_metar} rawLabel="METAR" />
        ) : (
          <RiskCard title={`Origin at departure · ${b.origin.iata}`} subtitle={`${b.origin.name} · forecast for ${utc(b.departure_at)}`}
                    risk={b.origin_at_departure.risk} raw={b.origin_at_departure.raw_taf} rawLabel="TAF" />
        )}
        <RiskCard title={`Destination at arrival · ${b.destination.iata}`} subtitle={`${b.destination.name} · forecast for ${utc(b.arrival_at)}`}
                  risk={b.destination_at_arrival.risk} raw={b.destination_at_arrival.raw_taf} rawLabel="TAF" />
        <RiskCard title="En route" subtitle={`${b.en_route.sigmets} SIGMET(s) crossing the route`} risk={b.en_route.risk} />
      </div>
      <Freshness quality={b.data_quality} />
    </>
  );
}

function RiskCard({ title, subtitle, risk, raw, rawLabel }: {
  title: string; subtitle: string; risk: Risk; raw?: string | null; rawLabel?: string;
}) {
  return (
    <section className={`card risk-card level-${risk.level}`}>
      <header className="card-head tight">
        <div>
          <h2>{title}</h2>
          <div className="muted small">{subtitle}</div>
        </div>
        <RiskBadge level={risk.level} />
      </header>
      {risk.reasons.length > 0 ? <ul className="small">{risk.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
        : risk.level === "ok" ? <p className="small muted">No significant weather.</p> : null}
      {raw && (
        <details>
          <summary>{rawLabel}</summary>
          <pre>{raw}</pre>
        </details>
      )}
    </section>
  );
}

function AlternativesView({ data, destination }: { data: Alternatives; destination: string }) {
  return (
    <Card title={`Alternatives to ${destination}`}>
      {data.alternatives.length === 0 ? (
        <p className="muted">No usable airport within {data.max_distance_km} km with weather data.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Airport</th><th>Weather at arrival</th><th className="num">From {destination}</th>
                <th className="num">Flight</th><th>Arrives</th><th>Why</th>
              </tr>
            </thead>
            <tbody>
              {data.alternatives.map((a) => (
                <tr key={a.airport.iata}>
                  <td><strong>{a.airport.iata}</strong> <span className="muted">{a.airport.name}</span></td>
                  <td><RiskBadge level={a.risk.level} /></td>
                  <td className="num">{a.distance_to_destination_km} km</td>
                  <td className="num">{a.route_from_origin.flight_time_min} min</td>
                  <td>{when(a.arrival_at)}</td>
                  <td className="small">{a.risk.reasons.join("; ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data.rejected.length > 0 && (
        <p className="note">Left out: {data.rejected.map((r) => `${r.iata} (${r.level})`).join(", ")}</p>
      )}
      <Freshness quality={data.data_quality} />
    </Card>
  );
}
