import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, ErrorBox, Loading, StatusBadge } from "../../components/ui";
import { age, percent, when } from "../../format";
import { useApi } from "../../hooks";
import type { Health, Page, Usage, User } from "../../types";

export function MonitorPage() {
  return (
    <>
      <HealthCard />
      <UsageCard />
    </>
  );
}

function HealthCard() {
  const { data, error, loading, reload } = useApi<Health>("/health", 15_000);
  return (
    <Card
      title={<>Health of the platform {data && <StatusBadge status={data.status} />}</>}
      actions={<><span className="muted small">refreshes every 15 s</span><button className="secondary small" onClick={reload}>Refresh</button></>}
    >
      <Loading when={loading && !data} />
      <ErrorBox error={error} />
      {data && (
        <div className="grid-2">
          <div className="table-wrap">
            <h3>Data sources</h3>
            <table>
              <thead><tr><th>Source</th><th>Status</th><th>Last success</th><th>Data age</th><th>Last error</th></tr></thead>
              <tbody>
                <tr><td>database</td><td><StatusBadge status={data.database.status} /></td><td colSpan={3} /></tr>
                {Object.entries(data.sources).map(([name, s]) => (
                  <tr key={name}>
                    <td>{name}</td>
                    <td><StatusBadge status={s.status} /></td>
                    <td>{when(s.last_success_at)}</td>
                    <td>{age(s.data_age_minutes)}</td>
                    <td className="small">{s.last_error ? <>{when(s.last_error_at)}: {s.last_error}</> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.providers && (
            <div className="table-wrap">
              <h3>External APIs (circuit breaker)</h3>
              <table>
                <thead><tr><th>API</th><th>Circuit</th><th className="num">Failures in a row</th><th>Retry in</th></tr></thead>
                <tbody>
                  {Object.entries(data.providers).map(([name, p]) => (
                    <tr key={name}>
                      <td>{name}</td>
                      <td><StatusBadge status={p.circuit} /></td>
                      <td className="num">{p.consecutive_failures}</td>
                      <td>{p.retry_in_seconds !== null ? `${p.retry_in_seconds} s` : "—"}</td>
                    </tr>
                  ))}
                  {Object.keys(data.providers).length === 0 && <tr><td colSpan={4} className="muted">No calls made yet.</td></tr>}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function UsageCard() {
  const { data, error, loading, reload } = useApi<Usage>("/admin/usage", 30_000);
  const users = useApi<Page<User>>("/users?limit=100");
  const emails = new Map((users.data?.items ?? []).map((u) => [u.id, u.email]));
  const endpoints = (data?.by_endpoint ?? []).slice(0, 12).map((e) => ({
    endpoint: e.endpoint,
    ok: e.requests - e.errors,
    errors: e.errors,
  }));
  return (
    <Card title="Usage since the API started" actions={<button className="secondary small" onClick={reload}>Refresh</button>}>
      <Loading when={loading && !data} />
      <ErrorBox error={error} />
      {data && (
        <>
          <div className="stats">
            <Stat label={`requests since ${when(data.since)}`} value={String(data.total.requests)} />
            <Stat label="error rate" value={percent(data.total.error_rate, 1)} />
            <Stat label="average response" value={`${data.total.avg_ms} ms`} />
            <Stat label="by status" value={Object.entries(data.by_status).map(([k, v]) => `${k}: ${v}`).join(" · ")} />
          </div>
          <div className="grid-2">
            <div className="chart" style={{ height: Math.max(220, endpoints.length * 30 + 60) }}>
              <ResponsiveContainer>
                <BarChart data={endpoints} layout="vertical" margin={{ left: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                  <XAxis type="number" allowDecimals={false} />
                  <YAxis type="category" dataKey="endpoint" width={330} interval={0} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Legend />
                  <Bar dataKey="ok" name="Successful" stackId="r" fill="#1f6feb" />
                  <Bar dataKey="errors" name="Errors (4xx/5xx)" stackId="r" fill="#b42318" />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="table-wrap">
              <h3>By user</h3>
              <table>
                <thead><tr><th>User</th><th className="num">Requests</th><th className="num">Errors</th><th className="num">Avg</th></tr></thead>
                <tbody>
                  {data.by_user.map((u) => (
                    <tr key={u.user_id}>
                      <td className="small">{emails.get(u.user_id) ?? <code>{u.user_id}</code>}</td>
                      <td className="num">{u.requests}</td>
                      <td className="num">{u.errors} ({percent(u.error_rate)})</td>
                      <td className="num">{u.avg_ms} ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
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
