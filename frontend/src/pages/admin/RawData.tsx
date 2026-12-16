import { useState } from "react";
import { query } from "../../api";
import { Card, ErrorBox, Pager } from "../../components/ui";
import { when } from "../../format";
import { useApi } from "../../hooks";

interface RawPage {
  kind: string;
  items: Record<string, unknown>[];
  page: number;
  limit: number;
  total: number;
}

// The columns shown for each kind; the full record opens below each row.
const COLUMNS: Record<string, string[]> = {
  airports: ["iata", "icao", "name", "size", "passengers", "fetched_at"],
  routes: ["origin", "dest", "distance_km", "flight_time_min", "fetched_at"],
  metar: ["icao", "obs_time", "flight_category", "wind_speed_kt", "wind_gust_kt", "visibility_m", "raw"],
  taf: ["icao", "issue_time", "valid_from", "valid_to", "raw"],
  sigmet: ["fir_id", "series_id", "hazard", "valid_from", "valid_to", "raw"],
};
const TIME_FIELDS = new Set(["fetched_at", "obs_time", "issue_time", "valid_from", "valid_to"]);

function cell(field: string, value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (TIME_FIELDS.has(field)) return when(String(value));
  const text = typeof value === "object" ? JSON.stringify(value) : String(value);
  return text.length > 90 ? `${text.slice(0, 90)}…` : text;
}

export function RawDataPage() {
  const [kind, setKind] = useState("metar");
  const [page, setPage] = useState(1);
  const { data, error, reload } = useApi<RawPage>(`/admin/data/${kind}${query({ page, limit: 20 })}`);
  const columns = COLUMNS[kind];

  return (
    <Card
      title="Raw data as stored by the ETL"
      actions={
        <>
          <select value={kind} onChange={(e) => { setKind(e.target.value); setPage(1); }} aria-label="Kind">
            {Object.keys(COLUMNS).map((k) => <option key={k}>{k}</option>)}
          </select>
          <button className="secondary small" onClick={reload}>Refresh</button>
        </>
      }
    >
      <ErrorBox error={error} />
      {data && (
        <>
          <div className="table-wrap">
            <table>
              <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}<th /></tr></thead>
              <tbody>
                {data.items.map((item, i) => (
                  <tr key={i}>
                    {columns.map((c) => <td key={c} className={c === "raw" ? "small" : ""}>{cell(c, item[c])}</td>)}
                    <td><details><summary>all</summary><pre>{JSON.stringify(item, null, 2)}</pre></details></td>
                  </tr>
                ))}
                {data.items.length === 0 && <tr><td colSpan={columns.length + 1} className="muted">Nothing stored yet.</td></tr>}
              </tbody>
            </table>
          </div>
          <Pager page={page} limit={data.limit} total={data.total} onPage={setPage} />
        </>
      )}
    </Card>
  );
}
