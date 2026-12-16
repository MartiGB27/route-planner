import { useMemo, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, LineChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { query } from "../api";
import { Card, ErrorBox, Freshness, Loading, RiskBadge } from "../components/ui";
import { isoHoursAgo, percent, when } from "../format";
import { useApi } from "../hooks";
import type { Overview, Ranking, SigmetList, Trend } from "../types";

const CATEGORY_COLORS: Record<string, string> = {
  VFR: "#1a7f4b", MVFR: "#1f6feb", IFR: "#c27c0e", LIFR: "#b42318",
};
const PERIODS = [
  { label: "24 h", hours: 24 },
  { label: "3 days", hours: 72 },
  { label: "7 days", hours: 168 },
];

export function InsightsPage() {
  return (
    <>
      <OverviewCard />
      <RankingCard />
      <TrendCard />
      <SigmetsCard />
    </>
  );
}

function PeriodTabs({ hours, onChange }: { hours: number; onChange: (h: number) => void }) {
  return (
    <div className="tabs">
      {PERIODS.map((p) => (
        <button key={p.hours} className={p.hours === hours ? "active small" : "small"} onClick={() => onChange(p.hours)}>
          {p.label}
        </button>
      ))}
    </div>
  );
}

// --- both sources: airport size (AirportMiles) x flight category now (METAR) ---
function OverviewCard() {
  const { data, error, loading } = useApi<Overview>("/analytics/countries/ES/overview", 60_000);
  const rows = useMemo(
    () => Object.entries(data?.by_size ?? {}).map(([size, counts]) => ({ size, ...counts })),
    [data],
  );
  return (
    <Card title="Spain now: flight conditions by airport size">
      <Loading when={loading && !data} />
      <ErrorBox error={error} />
      {data && (
        <div className="grid-2">
          <div>
            <div className="stats">
              <Stat label="airports with fresh weather" value={`${data.airports_with_fresh_weather} / ${data.airports_stored}`} />
              <Stat label="IFR or worse now" value={percent(data.ifr_or_worse_share)} />
            </div>
            <div className="chart">
              <ResponsiveContainer>
                <BarChart data={rows}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="size" />
                  <YAxis allowDecimals={false} />
                  <Tooltip />
                  <Legend />
                  {Object.entries(CATEGORY_COLORS).map(([cat, color]) => (
                    <Bar key={cat} dataKey={cat} stackId="c" fill={color} />
                  ))}
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Airport</th><th>Size</th><th>Category</th><th>Risk</th><th>Observed</th></tr></thead>
              <tbody>
                {data.airports.map((a) => (
                  <tr key={a.iata} className={a.fresh ? "" : "stale"}>
                    <td><strong>{a.iata}</strong></td>
                    <td>{a.size ?? "—"}</td>
                    <td>{a.flight_category ?? "—"}</td>
                    <td><RiskBadge level={a.risk_level} /></td>
                    <td>{when(a.observed_at)}{a.fresh ? "" : " (old)"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {data && <Freshness quality={data.data_quality} />}
    </Card>
  );
}

// --- both sources overlaid: passengers (AirportMiles) and bad weather (METAR) ---
function RankingCard() {
  const [hours, setHours] = useState(72);
  const from = useMemo(() => isoHoursAgo(hours), [hours]);
  const { data, error, loading } = useApi<Ranking>(
    `/analytics/airports/ranking${query({ from, sort: "passengers", limit: 30 })}`,
  );
  const rows = (data?.items ?? []).map((r) => ({
    iata: r.iata,
    passengers: r.passengers ? +(r.passengers / 1_000_000).toFixed(2) : 0,
    badWeather: +(r.bad_weather_share * 100).toFixed(1),
    maxGust: r.max_gust_kt,
  }));
  const r = data?.correlation_passengers_bad_weather;
  return (
    <Card title="Traffic and bad weather by airport" actions={<PeriodTabs hours={hours} onChange={setHours} />}>
      <Loading when={loading && !data} />
      <ErrorBox error={error} />
      {data && rows.length === 0 && <p className="muted">Not enough METAR observations in this period yet.</p>}
      {rows.length > 0 && (
        <>
          <div className="chart" style={{ height: 340 }}>
            <ResponsiveContainer>
              <ComposedChart data={rows}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="iata" />
                <YAxis yAxisId="left" label={{ value: "passengers (M/year)", angle: -90, position: "insideLeft", style: { textAnchor: "middle" } }} />
                <YAxis yAxisId="right" orientation="right" unit="%" domain={[0, 100]}
                       label={{ value: "IFR or worse", angle: 90, position: "insideRight", style: { textAnchor: "middle" } }} />
                <Tooltip />
                <Legend />
                <Bar yAxisId="left" dataKey="passengers" name="Passengers (M/year) · AirportMiles" fill="#9fb8d9" />
                <Line yAxisId="right" dataKey="badWeather" name="Time IFR or worse (%) · METAR" stroke="#b42318" strokeWidth={2} dot />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <p className="note">
            Correlation between log(passengers) and time in bad weather:{" "}
            <strong>{r === null || r === undefined ? "not enough airports" : r.toFixed(2)}</strong>.
            {r !== null && r !== undefined &&
              (Math.abs(r) < 0.3 ? " Weak: traffic and fog/low cloud are mostly unrelated here."
                : r < 0 ? " Negative: smaller airports had bad weather more often in this period."
                : " Positive: busier airports had bad weather more often in this period.")}
          </p>
          <Freshness quality={data!.data_quality} />
        </>
      )}
    </Card>
  );
}

// --- METAR time series of one airport ---
function TrendCard() {
  const overview = useApi<Overview>("/analytics/countries/ES/overview");
  const [iata, setIata] = useState("BCN");
  const [hours, setHours] = useState(24);
  const from = useMemo(() => isoHoursAgo(hours), [hours]);
  const { data, error, loading } = useApi<Trend>(`/analytics/airports/${iata}/weather${query({ from })}`);
  const points = (data?.points ?? []).map((p) => ({
    time: when(p.time),
    wind: p.wind_speed_kt,
    gust: p.wind_gust_kt,
    temperature: p.temperature_c,
  }));
  return (
    <Card
      title="Weather at one airport"
      actions={
        <>
          <select value={iata} onChange={(e) => setIata(e.target.value)} aria-label="Airport">
            {(overview.data?.airports ?? [{ iata }]).map((a) => <option key={a.iata}>{a.iata}</option>)}
          </select>
          <PeriodTabs hours={hours} onChange={setHours} />
        </>
      }
    >
      <Loading when={loading && !data} />
      <ErrorBox error={error} />
      {data && (
        <>
          <div className="stats">
            <Stat label="observations" value={String(data.observations)} />
            <Stat label="average wind" value={data.summary.wind_speed_kt ? `${data.summary.wind_speed_kt.avg} kt` : "—"} />
            <Stat label="strongest gust" value={data.summary.wind_gust_kt ? `${data.summary.wind_gust_kt.max} kt` : "—"} />
            <Stat label="temperature" value={data.summary.temperature_c ? `${data.summary.temperature_c.min} to ${data.summary.temperature_c.max} °C` : "—"} />
            <Stat label="by category" value={Object.entries(data.summary.flight_categories).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"} />
          </div>
          {points.length > 0 && (
            <div className="chart">
              <ResponsiveContainer>
                <LineChart data={points}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="time" minTickGap={40} />
                  <YAxis yAxisId="wind" unit=" kt" />
                  <YAxis yAxisId="temp" orientation="right" unit=" °C" />
                  <Tooltip />
                  <Legend />
                  <Line yAxisId="wind" dataKey="wind" name="Wind (kt)" stroke="#1f6feb" dot={false} />
                  <Line yAxisId="wind" dataKey="gust" name="Gust (kt)" stroke="#b42318" dot connectNulls={false} />
                  <Line yAxisId="temp" dataKey="temperature" name="Temperature (°C)" stroke="#1a7f4b" dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
          {data.gaps.length > 0 && (
            <p className="note">Periods without data: {data.gaps.map((g) => `${when(g.from)} – ${when(g.to)}`).join("; ")}</p>
          )}
          <Freshness quality={data.data_quality} />
        </>
      )}
    </Card>
  );
}

function SigmetsCard() {
  const { data, error, loading } = useApi<SigmetList>("/analytics/sigmets", 120_000);
  return (
    <Card title={`Active SIGMETs${data ? ` (${data.firs.join(", ")})` : ""}`}>
      <Loading when={loading && !data} />
      <ErrorBox error={error} />
      {data && data.items.length === 0 && <p className="muted">No significant weather warnings in force.</p>}
      {data && data.items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>FIR</th><th>Hazard</th><th>Valid</th><th>Levels</th><th>Airports under it</th><th /></tr></thead>
            <tbody>
              {data.items.map((s) => (
                <tr key={`${s.fir_id}-${s.series_id}-${s.valid_from}`}>
                  <td>{s.fir_id} {s.series_id}</td>
                  <td><strong>{s.qualifier} {s.hazard}</strong>{s.movement ? <div className="muted small">moving {s.movement}</div> : null}</td>
                  <td className="small">{when(s.valid_from)} – {when(s.valid_to)}</td>
                  <td className="small">{s.base_ft ?? 0} – {s.top_ft ?? "?"} ft</td>
                  <td>{s.airports_under.join(", ") || "—"}</td>
                  <td><details><summary>text</summary><pre>{s.raw}</pre></details></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="stat">
      <span className="value">{value}</span>
      <span className="label">{label}</span>
    </div>
  );
}
