import React from "react";
import type { TraceEvent } from "../types";
import { eventValue } from "../traceUtils";
import { NA, fmtFixed, fmtInt, isRec, num, recList, str, strList } from "../utils";
import { Badge, DiffViewer, JsonBlock, KV, LazyDetails } from "./common";
import { PytestCard } from "./TracePanels";

const TIMING_FIELDS: { key: string; label: string; kind: "ms" | "tps" | "text" | "bool" }[] = [
  { key: "load_duration_ms", label: "load_duration_ms", kind: "ms" },
  { key: "prompt_eval_duration_ms", label: "prompt_eval_duration_ms", kind: "ms" },
  { key: "eval_duration_ms", label: "eval_duration_ms", kind: "ms" },
  { key: "provider_total_duration_ms", label: "provider_total_duration_ms", kind: "ms" },
  { key: "ttft_ms", label: "ttft_ms", kind: "ms" },
  { key: "prompt_tps", label: "prompt_tps", kind: "tps" },
  { key: "eval_tps", label: "eval_tps", kind: "tps" },
  { key: "stop_reason", label: "stop_reason", kind: "text" },
  { key: "is_cold_load", label: "is_cold_load", kind: "bool" },
];

function Section({ title, tone, children }: { title: string; tone?: "info" | "warn"; children: React.ReactNode }) {
  return (
    <div className={`inspector-section ${tone ?? ""}`}>
      <div className="kv-k inspector-section-title">{title}</div>
      {children}
    </div>
  );
}

function timingValue(raw: unknown, kind: "ms" | "tps" | "text" | "bool"): string {
  if (raw === undefined || raw === null) return NA;
  if (kind === "text") return typeof raw === "string" && raw ? raw : NA;
  if (kind === "bool") return typeof raw === "boolean" ? (raw ? "true" : "false") : NA;
  const n = num(raw);
  if (n === null) return NA;
  return kind === "tps" ? `${fmtFixed(n, 2)} tok/s` : `${fmtFixed(n, n < 100 ? 2 : 0)} ms`;
}

function ContextBar({ used, budget, pct }: { used: number | null; budget: number | null; pct: number | null }) {
  const clamp = pct === null ? 0 : Math.min(100, Math.max(0, pct));
  const over = pct !== null && pct > 100;
  return (
    <div className="ctx-box">
      <div className="ctx-line">
        <span className="mono">
          {fmtInt(used)} / {fmtInt(budget)} tokens
        </span>
        <span className={`mono ${over ? "ctx-over" : ""}`}>{pct === null ? NA : `${fmtFixed(pct, 1)}%`}</span>
      </div>
      <div className="hbar-track">
        <div className="hbar-fill" style={{ width: `${clamp}%`, background: over ? "#b83227" : pct !== null && pct > 85 ? "#c98a1b" : "#0f6e56" }} />
      </div>
    </div>
  );
}

/** Roles + contents of a recorded request, exactly as sent. */
function Messages({ messages }: { messages: unknown[] }) {
  return (
    <div className="messages">
      {messages.map((m, i) => {
        const role = isRec(m) && typeof m.role === "string" ? m.role : "message";
        const content = isRec(m) ? m.content : m;
        return (
          <div key={i} className="message">
            <span className={`badge badge-${role === "system" ? "purple" : role === "assistant" ? "ok" : "neutral"}`}>{role}</span>
            <pre className="code-block">{typeof content === "string" ? content : JSON.stringify(content, null, 2)}</pre>
          </div>
        );
      })}
    </div>
  );
}

export function EventExtras({
  event,
  events,
  onSelect,
}: {
  event: TraceEvent;
  events: TraceEvent[];
  onSelect: (step: number) => void;
}) {
  const data = isRec(event.data) ? event.data : {};
  const get = (k: string) => eventValue(event, k);
  const kind = (event.kind ?? "").toLowerCase();
  const isModel = kind.includes("model");
  const isTool = kind.includes("tool");

  const hasAnyTiming = TIMING_FIELDS.some((f) => get(f.key) !== undefined);
  // Timings, tokens and context belong to the provider's response, not to the request that preceded it.
  const isModelCall = isModel && (kind.includes("response") || hasAnyTiming);
  const reasoning = get("reasoning_tokens");
  const used = num(get("context_used_tokens"));
  const budget = num(get("context_budget_tokens"));
  const pctRaw = num(get("context_occupancy_pct"));
  const pct = pctRaw ?? (used !== null && budget ? (used / budget) * 100 : null);
  const truncated = get("context_truncated");
  const thinking = str(get("thinking_content"));
  const messages = Array.isArray(data.messages) ? (data.messages as unknown[]) : null;
  const inputText = typeof data.input === "string" && data.input ? data.input : null;
  const diffs = isRec(data.diffs) ? Object.entries(data.diffs).filter(([, v]) => typeof v === "string") : [];
  const modified = strList(data.modified_files);

  const parent = event.parent_event_id ? (events.find((e) => e.event_id === event.parent_event_id) ?? null) : null;
  const children = event.event_id ? events.filter((e) => e.parent_event_id === event.event_id) : [];
  const dependsRaw = data.depends_on ?? data.dependencies;
  const depends = Array.isArray(dependsRaw) ? dependsRaw.map(String) : typeof dependsRaw === "string" ? [dependsRaw] : [];
  const hasIdentity = Boolean(
    event.event_id || event.parent_event_id || event.timestamp || event.model_id || event.agent_id || event.evidence_ref || depends.length
  );

  const evidence = isRec(data.evidence) ? data.evidence : null;
  const errorType = str(get("error_type"));
  const httpStatus = num(get("http_status"));
  const malformed = get("malformed_response");

  return (
    <>
      <Section title="Recorded identity &amp; links (observed)" tone="info">
        {hasIdentity ? (
          <div className="kv-grid">
            <KV label="event_id" value={<span className="hash">{event.event_id ?? NA}</span>} />
            <KV
              label="parent_event_id"
              value={
                event.parent_event_id ? (
                  parent ? (
                    <button type="button" className="tag tag-link" onClick={() => onSelect(parent.step)}>
                      #{parent.step} {parent.kind}
                    </button>
                  ) : (
                    <span className="hash">{event.parent_event_id}</span>
                  )
                ) : (
                  NA
                )
              }
            />
            <KV
              label="child events"
              value={
                children.length ? (
                  <span className="tag-row">
                    {children.slice(0, 8).map((c) => (
                      <button key={c.step} type="button" className="tag tag-link" onClick={() => onSelect(c.step)}>
                        #{c.step}
                      </button>
                    ))}
                    {children.length > 8 ? `+${children.length - 8}` : ""}
                  </span>
                ) : (
                  NA
                )
              }
            />
            {depends.length > 0 && <KV label="depends_on" value={depends.join(", ")} />}
            <KV label="timestamp" value={event.timestamp ?? NA} />
            <KV label="duration_ms (measured)" value={event.duration_ms == null ? NA : `${fmtFixed(event.duration_ms, 2)} ms`} />
            <KV label="event_type / outcome" value={`${event.event_type ?? NA} / ${event.outcome ?? NA}`} />
            <KV label="model_id" value={event.model_id ?? NA} />
            <KV label="agent_id" value={event.agent_id ?? NA} />
            <KV label="evidence_ref" value={event.evidence_ref ?? NA} />
          </div>
        ) : (
          <div className="brand-sub">No correlation IDs recorded on this event (legacy payload).</div>
        )}
      </Section>

      {(messages || inputText) && (
        <Section title="Request input (as sent)">
          {messages ? <Messages messages={messages} /> : <pre className="code-block">{inputText}</pre>}
        </Section>
      )}

      {(isModelCall || hasAnyTiming) && (
        <Section title="Provider timings">
          <div className="kv-grid">
            {TIMING_FIELDS.map((f) => (
              <KV
                key={f.key}
                label={f.label}
                value={timingValue(get(f.key), f.kind)}
                title={get(f.key) == null ? "null / absent: not reported by the provider" : undefined}
              />
            ))}
          </div>
          {!hasAnyTiming && (
            <div className="brand-sub">
              The provider reported no timing fields for this call (legacy run or backend without timings). Client wall latency is never
              substituted for provider timings.
            </div>
          )}
        </Section>
      )}

      {(isModelCall || reasoning !== undefined || used !== null || budget !== null) && (
        <Section title="Reasoning tokens &amp; context occupancy">
          <div className="kv-grid">
            <KV
              label="reasoning_tokens"
              value={reasoning === undefined || reasoning === null ? NA : fmtInt(num(reasoning))}
              title="Reasoning tokens are included in output tokens; they are not additional."
            />
            <KV label="context_truncated" value={typeof truncated === "boolean" ? (truncated ? "true (input ≥ budget)" : "false") : NA} />
          </div>
          {(used !== null || budget !== null) && <ContextBar used={used} budget={budget} pct={pct} />}
          {used === null && budget === null && (
            <div className="brand-sub">Context usage was not reported for this call (null = unmeasured).</div>
          )}
        </Section>
      )}

      {thinking && (
        <Section title="Thinking content (exposed by provider)">
          <LazyDetails summary={`${thinking.length.toLocaleString("en-US")} characters`}>
            {() => <pre className="code-block">{thinking}</pre>}
          </LazyDetails>
        </Section>
      )}

      {isTool && (
        <Section title="Tool execution evidence">
          <div className="kv-grid">
            <KV label="outcome" value={<Badge tone={event.ok ? "ok" : "err"}>{event.ok ? "ok" : "failed"}</Badge>} />
            <KV label="error_code" value={str(data.error_code) ?? NA} />
            <KV label="exit_code" value={data.exit_code === undefined || data.exit_code === null ? NA : String(data.exit_code)} />
          </div>
          {evidence && (
            <LazyDetails summary="Recorded evidence object">{() => <JsonBlock value={evidence} />}</LazyDetails>
          )}
        </Section>
      )}

      {(errorType || httpStatus !== null || malformed === true) && (
        <Section title="Provider / protocol errors">
          <div className="kv-grid">
            <KV label="error_type" value={errorType ?? NA} />
            <KV label="http_status" value={httpStatus === null ? NA : String(httpStatus)} />
            <KV label="malformed_response" value={typeof malformed === "boolean" ? String(malformed) : NA} />
          </div>
        </Section>
      )}

      {(modified.length > 0 || diffs.length > 0) && (
        <Section title="Files changed">
          {modified.length > 0 && <div className="tag-row">{modified.map((f) => <span key={f} className="tag">{f}</span>)}</div>}
          {diffs.map(([file, diff]) => (
            <LazyDetails key={file} summary={`Diff: ${file}`}>
              {() => <DiffViewer diff={String(diff)} />}
            </LazyDetails>
          ))}
        </Section>
      )}

      {(isRec(data.public_pytest) || isRec(data.hidden_pytest) || isRec(data.pytest) || data.initial_hash || data.final_hash) && (
        <Section title="Independent validation evidence">
          <div className="pytest-grid">
            {isRec(data.public_pytest) && <PytestCard title="public_pytest" caption="agent-visible" evidence={data.public_pytest} />}
            {isRec(data.hidden_pytest) && <PytestCard title="hidden_pytest" caption="evaluator-only" evidence={data.hidden_pytest} />}
            {isRec(data.pytest) && !isRec(data.public_pytest) && <PytestCard title="pytest" caption="unlabelled" evidence={data.pytest} />}
          </div>
          {(typeof data.initial_hash === "string" || typeof data.final_hash === "string") && (
            <div className="hash-grid" style={{ marginTop: 8 }}>
              <KV label="initial_hash" value={<span className="hash">{String(data.initial_hash ?? NA)}</span>} />
              <KV label="final_hash" value={<span className="hash">{String(data.final_hash ?? NA)}</span>} />
            </div>
          )}
        </Section>
      )}

      {recList(data.tool_calls).length > 0 && (
        <Section title="Returned tool calls">
          <JsonBlock value={data.tool_calls} />
        </Section>
      )}
    </>
  );
}
