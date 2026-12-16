import { useCallback, useEffect, useState } from "react";
import { api, ApiError, query } from "../../api";
import { Card, ErrorBox, Pager, StatusBadge } from "../../components/ui";
import { when } from "../../format";
import { useApi } from "../../hooks";
import type { EtlRun, Page } from "../../types";

const SOURCES = [
  { id: "airports", label: "Airports and routes", api: "AirportMiles" },
  { id: "metar", label: "METAR observations", api: "AviationWeather" },
  { id: "taf", label: "TAF forecasts", api: "AviationWeather" },
  { id: "sigmet", label: "SIGMET warnings", api: "AviationWeather" },
];

export function EtlPage() {
  const [selected, setSelected] = useState("metar");
  const [version, setVersion] = useState(0); // bumped after a run, to refresh the history
  const finished = useCallback(() => setVersion((v) => v + 1), []);
  return (
    <>
      <div className="grid">
        {SOURCES.map((s) => (
          <SourceCard key={s.id} source={s} selected={s.id === selected}
                      onSelect={() => setSelected(s.id)} onFinished={finished} />
        ))}
      </div>
      <HistoryCard source={selected} version={version} />
    </>
  );
}

function SourceCard({ source, selected, onSelect, onFinished }: {
  source: (typeof SOURCES)[number]; selected: boolean; onSelect: () => void; onFinished: () => void;
}) {
  const [run, setRun] = useState<EtlRun | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const active = run?.status === "queued" || run?.status === "running";

  async function load() {
    try {
      setRun(await api.get<EtlRun>(`/etl/${source.id}/results`));
      setError(null);
    } catch (e) {
      if ((e as ApiError).code !== "no_runs") setError(e as ApiError);
    }
  }

  useEffect(() => { void load(); }, []); // load once; the interval below follows active runs

  // While a run is active, check on it every two seconds.
  useEffect(() => {
    if (!active) return;
    const id = setInterval(async () => {
      const latest = await api.get<EtlRun>(`/etl/${source.id}/results`).catch(() => null);
      if (latest) {
        setRun(latest);
        if (latest.status !== "queued" && latest.status !== "running") onFinished();
      }
    }, 2000);
    return () => clearInterval(id);
  }, [active, source.id, onFinished]);

  async function start() {
    setError(null);
    try {
      await api.post(`/etl/${source.id}/run`);
      await load();
    } catch (e) {
      setError(e as ApiError);
    }
  }

  return (
    <section className={`card ${selected ? "risk-card level-unknown" : ""}`}>
      <header className="card-head tight">
        <div>
          <h2>{source.label}</h2>
          <div className="muted small">{source.api} · <code>{source.id}</code></div>
        </div>
        {run && <StatusBadge status={run.status} />}
      </header>
      {run ? (
        <div className="small">
          <div>Last run: {when(run.started_at ?? run.created_at)} by {run.triggered_by === "scheduler" ? "scheduler" : "an admin"}</div>
          <div>Fetched {run.fetched} · stored {run.stored} new or changed</div>
          {run.errors.length > 0 && <div className="muted">{run.errors.length} error(s): {run.errors[run.errors.length - 1]}</div>}
        </div>
      ) : <p className="muted small">Never run.</p>}
      <ErrorBox error={error} />
      <div className="actions" style={{ marginTop: "0.75rem" }}>
        <button onClick={start} disabled={active}>{active ? "Running…" : "Run now"}</button>
        <button className="secondary" onClick={onSelect}>History</button>
      </div>
    </section>
  );
}

function HistoryCard({ source, version }: { source: string; version: number }) {
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [source]);
  const { data, error, reload } = useApi<Page<EtlRun>>(`/etl/${source}/history${query({ page, limit: 10 })}`);
  useEffect(reload, [version, reload]);
  return (
    <Card title={`Run history · ${source}`} actions={<button className="secondary small" onClick={reload}>Refresh</button>}>
      <ErrorBox error={error} />
      {data && (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>Started</th><th>Status</th><th>By</th><th className="num">Fetched</th><th className="num">Stored</th><th>Duration</th><th>Errors</th></tr>
              </thead>
              <tbody>
                {data.items.map((r) => (
                  <tr key={r.run_id}>
                    <td>{when(r.started_at ?? r.created_at)}</td>
                    <td><StatusBadge status={r.status} /></td>
                    <td>{r.triggered_by === "scheduler" ? "scheduler" : "admin"}</td>
                    <td className="num">{r.fetched}</td>
                    <td className="num">{r.stored}</td>
                    <td>{r.started_at && r.finished_at ? `${((+new Date(r.finished_at) - +new Date(r.started_at)) / 1000).toFixed(1)} s` : "—"}</td>
                    <td className="small">
                      {r.errors.length === 0 ? "—" : (
                        <details><summary>{r.errors.length}</summary><ul>{r.errors.map((e, i) => <li key={i}>{e}</li>)}</ul></details>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} limit={data.limit} total={data.total} onPage={setPage} />
        </>
      )}
    </Card>
  );
}
