import React, { useState } from "react";
import { NA, isRec, prettyKey, safeJson } from "../utils";

export type Tone = "neutral" | "ok" | "err" | "warn" | "info" | "purple" | "measured" | "unvalidated" | "null";

export function DiffViewer({ diff }: { diff: string }) {
  const lines = diff.split("\n");
  return (
    <div className="diff-block">
      {lines.map((line, i) => {
        let cls = "diff-ctx";
        if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) cls = "diff-hdr";
        else if (line.startsWith("+")) cls = "diff-add";
        else if (line.startsWith("-")) cls = "diff-del";
        return (
          <div key={i} className={`diff-line ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </div>
  );
}

export function Badge({
  tone = "neutral",
  children,
  title,
  wrap = false,
}: {
  tone?: Tone;
  children: React.ReactNode;
  title?: string;
  wrap?: boolean;
}) {
  return (
    <span className={`badge badge-${tone}${wrap ? " wrap" : ""}`} title={title}>
      {children}
    </span>
  );
}

export function Banner({
  tone,
  title,
  children,
}: {
  tone: "warn" | "err" | "info";
  title?: string;
  children?: React.ReactNode;
}) {
  const icon = tone === "info" ? "i" : "!";
  return (
    <div className={`banner banner-${tone}`} role={tone === "info" ? "status" : "alert"}>
      <span className="banner-icon" aria-hidden="true">
        {icon}
      </span>
      <div className="banner-body">
        {title && <strong>{title}</strong>}
        {children && <div>{children}</div>}
      </div>
    </div>
  );
}

export function LoadState({
  loading,
  error,
  what,
  onRetry,
}: {
  loading: boolean;
  error: string | null;
  what: string;
  onRetry?: () => void;
}) {
  if (loading) {
    return (
      <div className="empty-state" role="status">
        Loading {what}…
      </div>
    );
  }
  if (error) {
    return (
      <div className="banner banner-err" role="alert">
        <span className="banner-icon" aria-hidden="true">
          !
        </span>
        <div className="banner-body">
          <strong>Could not load {what}</strong>
          <div className="mono-wrap">{error}</div>
          {onRetry && (
            <button type="button" className="btn btn-sm" onClick={onRetry} style={{ marginTop: 8 }}>
              Retry
            </button>
          )}
        </div>
      </div>
    );
  }
  return null;
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: string; title?: string }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={`seg-btn ${o.value === value ? "active" : ""}`}
          aria-pressed={o.value === value}
          title={o.title}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function FilterSelect({
  id,
  label,
  value,
  options,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (v: string) => void;
}) {
  return (
    <div className="field filter-field">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  );
}

export function Stat({
  label,
  value,
  sub,
  tone = "neutral",
  title,
}: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  tone?: Tone;
  title?: string;
}) {
  return (
    <div className={`stat stat-${tone}`} title={title}>
      <div className="stat-label">{label}</div>
      <div className={`stat-value ${typeof value === "string" && value.length > 14 ? "long" : ""}`}>{value}</div>
      {sub !== undefined && sub !== null && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

export function KV({
  label,
  value,
  title,
  wide,
}: {
  label: string;
  value: React.ReactNode;
  title?: string;
  wide?: boolean;
}) {
  return (
    <div className={`kv-item ${wide ? "kv-wide" : ""}`} title={title}>
      <div className="kv-k">{label}</div>
      <div className="kv-v">{value === null || value === undefined || value === "" ? NA : value}</div>
    </div>
  );
}

/** `<details>` that only mounts its body once opened (keeps large JSON payloads out of the DOM). */
export function LazyDetails({
  summary,
  children,
}: {
  summary: React.ReactNode;
  children: () => React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>{summary}</summary>
      {open && children()}
    </details>
  );
}

export function JsonBlock({ value }: { value: unknown }) {
  return <pre className="code-block">{safeJson(value)}</pre>;
}

/** Long free-text notes collapse to a one-line preview; the full text opens in place. */
export function Note({ text, limit = 140 }: { text: string | null | undefined; limit?: number }) {
  if (!text) return <>{NA}</>;
  if (text.length <= limit) return <>{text}</>;
  return (
    <details className="note">
      <summary>{text.slice(0, limit).trimEnd()}…</summary>
      <div className="note-full">{text}</div>
    </details>
  );
}

function renderScalar(v: unknown): React.ReactNode {
  if (v === null || v === undefined) return NA;
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-US") : String(Number(v.toFixed(4)));
  return String(v);
}

/** Last-resort renderer for loosely-typed records: scalars as key/value tiles, objects as JSON. */
export function GenericKV({ record, skip = [] }: { record: Record<string, unknown>; skip?: string[] }) {
  const entries = Object.entries(record).filter(([k]) => !skip.includes(k));
  const scalars = entries.filter(([, v]) => !Array.isArray(v) && !isRec(v));
  const nested = entries.filter(([, v]) => Array.isArray(v) || isRec(v));
  return (
    <div>
      {scalars.length > 0 && (
        <div className="kv-grid">
          {scalars.map(([k, v]) => (
            <KV key={k} label={prettyKey(k)} value={renderScalar(v)} wide={typeof v === "string" && v.length > 48} />
          ))}
        </div>
      )}
      {nested.map(([k, v]) => (
        <LazyDetails key={k} summary={prettyKey(k)}>
          {() => <JsonBlock value={v} />}
        </LazyDetails>
      ))}
    </div>
  );
}

export function TierBadge({ tier }: { tier: string | null | undefined }) {
  const t = (tier ?? "").toUpperCase();
  if (t === "MEASURED") return <Badge tone="measured">MEASURED</Badge>;
  if (t === "UNVALIDATED") return <Badge tone="unvalidated">UNVALIDATED</Badge>;
  return <Badge tone="null">NULL</Badge>;
}

export function StatusBadge({ status, nullTitle }: { status: string | null | undefined; nullTitle?: string }) {
  switch ((status ?? "").toUpperCase()) {
    case "QUALIFIED":
      return <Badge tone="ok">QUALIFIED</Badge>;
    case "MARGINAL":
      return <Badge tone="warn">MARGINAL</Badge>;
    case "UNQUALIFIED":
      return <Badge tone="err">UNQUALIFIED</Badge>;
    default:
      return (
        <Badge tone="null" title={nullTitle ?? "No qualification verdict: the profile is incomplete or has not been measured."}>
          NULL
        </Badge>
      );
  }
}
