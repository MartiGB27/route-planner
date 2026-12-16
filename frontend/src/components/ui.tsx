import { useState, type ReactNode } from "react";
import type { ApiError } from "../api";
import { age, when } from "../format";
import type { DataQuality, Level } from "../types";

const LEVEL_TEXT: Record<Level, string> = {
  ok: "OK",
  caution: "Caution",
  severe: "Severe",
  unknown: "No data",
};

export function RiskBadge({ level }: { level: Level }) {
  return <span className={`badge level-${level}`}>{LEVEL_TEXT[level]}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  const tone =
    ["ok", "success", "closed"].includes(status) ? "ok"
    : ["degraded", "partial", "running", "queued", "half_open"].includes(status) ? "caution"
    : ["down", "failed", "open"].includes(status) ? "severe"
    : "unknown";
  return <span className={`badge level-${tone}`}>{status}</span>;
}

export function ErrorBox({ error }: { error: ApiError | null }) {
  if (!error) return null;
  return (
    <div className="error" role="alert">
      <strong>{error.message}</strong>
      <span className="muted">
        {" "}({error.code}{error.requestId ? `, request ${error.requestId}` : ""})
      </span>
      {Array.isArray(error.details) && (
        <ul>
          {(error.details as { field?: string; message?: string }[]).map((d, i) => (
            <li key={i}>{d.field ? `${d.field}: ` : ""}{d.message}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function Card({ title, actions, children }: { title?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function Loading({ when: show }: { when: boolean }) {
  return show ? <p className="muted">Loading…</p> : null;
}

/** Freshness of the data behind an answer, from the API's data_quality block. */
export function Freshness({ quality }: { quality: DataQuality }) {
  const [open, setOpen] = useState(false);
  const label = quality.stale ? "Some data is stale" : !quality.complete ? "Some data is missing" : "Data is fresh";
  const tone = quality.stale || !quality.complete ? "caution" : "ok";
  return (
    <div className="freshness">
      <button className="link" onClick={() => setOpen(!open)}>
        <span className={`dot level-${tone}`} /> {label} {open ? "▴" : "▾"}
      </button>
      {open && (
        <div className="freshness-detail">
          <table>
            <tbody>
              {quality.items.map((item, i) => (
                <tr key={i} className={item.stale ? "stale" : ""}>
                  <td>{item.about}</td>
                  <td>{when(item.time)}</td>
                  <td>{age(item.age_minutes)} old{item.stale ? " (stale)" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {quality.missing.length > 0 && (
            <ul className="muted">{quality.missing.map((m) => <li key={m}>{m}</li>)}</ul>
          )}
        </div>
      )}
    </div>
  );
}

export function Pager({ page, limit, total, onPage }: { page: number; limit: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <div className="pager">
      <button disabled={page <= 1} onClick={() => onPage(page - 1)}>← Previous</button>
      <span className="muted">Page {page} of {pages} · {total} in total</span>
      <button disabled={page >= pages} onClick={() => onPage(page + 1)}>Next →</button>
    </div>
  );
}

/** A button that asks for a second click before doing something destructive. */
export function ConfirmButton({ label, confirmLabel = "Click again to confirm", onConfirm, disabled }: {
  label: string;
  confirmLabel?: string;
  onConfirm: () => void;
  disabled?: boolean;
}) {
  const [armed, setArmed] = useState(false);
  return (
    <button
      className={armed ? "danger" : "secondary"}
      disabled={disabled}
      onBlur={() => setArmed(false)}
      onClick={() => {
        if (armed) {
          setArmed(false);
          onConfirm();
        } else setArmed(true);
      }}
    >
      {armed ? confirmLabel : label}
    </button>
  );
}
