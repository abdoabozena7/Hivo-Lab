import React from "react";
import type { CaseResult, FailureAttribution, TraceEvent } from "../types";
import {
  LINK_LABELS,
  PHASES,
  findEventByRef,
  isFailedEvent,
  phaseInfo,
  pytestVerdict,
  type EventSpan,
  type FailureAnalysis,
  type PhaseId,
} from "../traceUtils";
import { NA, fmtInt, fmtMB, fmtMiB, fmtMs, isRec, num, recList, str, strList, useElementWidth } from "../utils";
import { Badge, DiffViewer, KV, LazyDetails } from "./common";
import { ModelCallTable } from "./ModelCallTable";

function cssVars(vars: Record<string, string>): React.CSSProperties {
  return vars as unknown as React.CSSProperties;
}

/* ------------------------------------------------------------------ */
/* Outcome + case header                                               */
/* ------------------------------------------------------------------ */

export function OutcomePill({ c }: { c: CaseResult }) {
  if (c.task_success === true) return <span className="pill ok">PASS</span>;
  if (c.task_success === false) {
    return <span className="pill err">FAIL: {c.failure_category || c.failure_attribution?.primary_cause || "failed"}</span>;
  }
  return (
    <span className="pill warn" title="Non-evaluable cell. null is not a failed attempt and is never counted as one.">
      NOT EVALUABLE (null){c.missing_reason ? ` · ${c.missing_reason}` : ""}
    </span>
  );
}

function sumNumbers(values: unknown[]): number | null {
  const nums = values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  return nums.length ? nums.reduce((a, b) => a + b, 0) : null;
}

function pair(a: number | null | undefined, b: number | null | undefined): string {
  if ((a === null || a === undefined) && (b === null || b === undefined)) return NA;
  return `${fmtInt(a ?? null)} / ${fmtInt(b ?? null)}`;
}

export function CaseHeaderCard({
  activeCase,
  eventCount,
  onOpenHardware,
}: {
  activeCase: CaseResult;
  eventCount: number;
  onOpenHardware?: () => void;
}) {
  const c = activeCase;
  const mm = c.model_metrics;
  const om = c.orchestration_metrics;
  const hw = c.hardware_telemetry;
  const calls = Array.isArray(mm?.calls) ? mm.calls : null;
  const roleCalls = sumNumbers([om?.worker_model_calls, om?.orchestrator_model_calls, om?.verifier_model_calls]);
  const modelCalls = num(mm?.total_model_calls) ?? (calls ? calls.length : null) ?? roleCalls;
  const reasoning = calls ? sumNumbers(calls.map((x) => x.reasoning_tokens)) : null;
  const hasTelemetry = isRec(hw) && Object.keys(hw).length > 0;

  return (
    <div className="card">
      <div className="exp-card-head" style={{ marginBottom: 10 }}>
        <div>
          <h3 style={{ margin: 0, fontSize: 15 }}>
            Execution trace — <span className="mono">{c.case_id}</span>
          </h3>
          <div className="brand-sub">{c.extra?.title ?? "Recorded case execution"}</div>
        </div>
        <OutcomePill c={c} />
      </div>
      <div className="tag-row" style={{ marginBottom: 12 }}>
        <span className="tag">strategy: {c.strategy}</span>
        <span className="tag">trial: {c.trial}</span>
        <span className="tag">split: {c.split}</span>
        <span className="tag">retries: {c.retries}</span>
        {c.failure_attribution?.false_claim_detected && <span className="badge badge-err">false success claim</span>}
      </div>
      <div className="kv-grid">
        <KV label="Duration" value={fmtMs(c.duration_ms)} title="null = no trustworthy duration was measured" />
        <KV label="Events recorded" value={fmtInt(eventCount)} />
        <KV label="Model calls" value={fmtInt(modelCalls)} />
        <KV label="Worker tokens (in / out)" value={pair(c.input_tokens, c.output_tokens)} />
        {(c.orchestrator_input_tokens !== null || c.orchestrator_output_tokens !== null) && (
          <KV label="Orchestrator tokens (in / out)" value={pair(c.orchestrator_input_tokens, c.orchestrator_output_tokens)} />
        )}
        {(om?.verifier_input_tokens != null || om?.verifier_output_tokens != null) && (
          <KV label="Verifier tokens (in / out)" value={pair(om?.verifier_input_tokens, om?.verifier_output_tokens)} />
        )}
        {reasoning !== null && <KV label="Reasoning tokens (within output)" value={fmtInt(reasoning)} />}
        <KV label="Peak VRAM" value={hasTelemetry ? fmtMiB(hw?.peak_vram_mib ?? null) : NA} />
        <KV label="Peak system RAM" value={hasTelemetry ? fmtMB(hw?.peak_system_ram_mb ?? null) : NA} />
      </div>
      {onOpenHardware && (
        <div className="action-row" style={{ marginTop: 10 }}>
          <button type="button" className="btn btn-sm" onClick={onOpenHardware}>
            Open Hardware Monitor for this case →
          </button>
          {!hasTelemetry && <span className="brand-sub">No periodic telemetry on this record (legacy run).</span>}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Phase timeline                                                      */
/* ------------------------------------------------------------------ */

interface PhaseTimelineProps {
  events: TraceEvent[];
  phases: PhaseId[];
  spans: EventSpan[];
  selectedStep: number | null;
  originStep: number | null;
  phaseFilter: PhaseId | null;
  onPhase: (p: PhaseId | null) => void;
  onSelect: (step: number) => void;
}

function Ribbon({
  events,
  phases,
  spans,
  selectedStep,
  originStep,
  phaseFilter,
  onSelect,
}: Omit<PhaseTimelineProps, "onPhase">) {
  const [wrapRef, width] = useElementWidth<HTMLDivElement>(560);
  const padX = 6;
  const plotW = Math.max(width - padX * 2, 40);
  let total = 0;
  for (const s of spans) total = Math.max(total, s.end);
  const indexLayout = total <= 0 || spans.every((s) => s.dur === 0);
  const n = Math.max(events.length, 1);
  const H = 66;
  const rectY = 14;
  const rectH = 24;

  const geom = events.map((_, i) => {
    if (indexLayout) {
      const w = plotW / n;
      return { x: padX + i * w, w: Math.max(w - 1, 2) };
    }
    const x0 = padX + (spans[i].start / total) * plotW;
    const x1 = padX + (spans[i].end / total) * plotW;
    return { x: x0, w: Math.max(x1 - x0, 3) };
  });

  const ticks = indexLayout
    ? [0, Math.floor((n - 1) / 2), n - 1].filter((v, i, arr) => arr.indexOf(v) === i)
    : [0, 0.25, 0.5, 0.75, 1];

  return (
    <div className="ribbon-box" ref={wrapRef}>
      <svg width="100%" height={H} viewBox={`0 0 ${width} ${H}`} role="group" aria-label="Execution timeline ribbon">
        <line x1={padX} x2={padX + plotW} y1={rectY + rectH + 6} y2={rectY + rectH + 6} stroke="#c3cbc2" />
        {ticks.map((t, i) => {
          const x = indexLayout ? padX + (t / n) * plotW : padX + t * plotW;
          const anchor = i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle";
          return (
            <text key={i} x={x} y={H - 6} fontSize={10} fontFamily="monospace" fill="#525e55" textAnchor={anchor}>
              {indexLayout ? `#${events[t]?.step ?? t + 1}` : fmtMs(total * t)}
            </text>
          );
        })}
        {events.map((ev, i) => {
          const info = phaseInfo(phases[i]);
          const failed = isFailedEvent(ev);
          const selected = ev.step === selectedStep;
          const dim = phaseFilter !== null && phases[i] !== phaseFilter;
          return (
            <g
              key={ev.step}
              role="button"
              tabIndex={0}
              aria-label={`Event ${ev.step} ${ev.kind}: ${ev.label}`}
              style={{ cursor: "pointer", outline: "none" }}
              onClick={() => onSelect(ev.step)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelect(ev.step);
                }
              }}
            >
              <title>{`#${ev.step} ${ev.kind} · ${ev.label} · ${fmtMs(spans[i].dur)} (${info.label})${failed ? " · FAILED" : ""}`}</title>
              <rect
                x={geom[i].x}
                y={rectY}
                width={geom[i].w}
                height={rectH}
                rx={2}
                fill={info.color}
                opacity={dim ? 0.2 : 1}
                stroke={selected ? "#161b17" : failed ? "#b83227" : "#ffffff"}
                strokeWidth={selected ? 2.4 : failed ? 2 : 0.6}
              />
            </g>
          );
        })}
        {originStep !== null &&
          events.map((ev, i) =>
            ev.step === originStep ? (
              <g key={`origin-${ev.step}`}>
                <title>Failure origin: first failing event</title>
                <path
                  d={`M${geom[i].x + geom[i].w / 2 - 5},${rectY - 11} L${geom[i].x + geom[i].w / 2 + 5},${rectY - 11} L${geom[i].x + geom[i].w / 2},${rectY - 2} Z`}
                  fill="#b83227"
                />
              </g>
            ) : null
          )}
      </svg>
    </div>
  );
}

export function PhaseTimeline(props: PhaseTimelineProps) {
  const { events, phases, spans, phaseFilter, onPhase, onSelect } = props;
  const stats = PHASES.map((p) => {
    let count = 0;
    let ms = 0;
    let failed = false;
    let firstStep: number | null = null;
    for (let i = 0; i < events.length; i++) {
      if (phases[i] !== p.id) continue;
      count += 1;
      ms += spans[i].dur;
      if (isFailedEvent(events[i])) failed = true;
      if (firstStep === null) firstStep = events[i].step;
    }
    return { ...p, count, ms, failed, firstStep };
  });

  return (
    <div className="card">
      <div className="exp-card-head" style={{ marginBottom: 10 }}>
        <div>
          <h3 style={{ margin: 0, fontSize: 14 }}>Execution phases</h3>
          <div className="brand-sub">
            Task → Planning → Decomposition → Agent execution → Tool calls → File changes → Testing → Verification. Click a
            phase to filter the event list; click a block in the ribbon to inspect that event.
          </div>
        </div>
        {phaseFilter && (
          <button type="button" className="btn btn-sm" onClick={() => onPhase(null)}>
            Show all phases
          </button>
        )}
      </div>
      <div className="phase-bar" role="group" aria-label="Execution phases">
        {stats.map((p, i) => (
          <button
            key={p.id}
            type="button"
            className={`phase-chip ${p.count === 0 ? "empty" : ""} ${phaseFilter === p.id ? "active" : ""} ${p.failed ? "failed" : ""}`}
            style={cssVars({ "--phase-color": p.color })}
            disabled={p.count === 0}
            title={`${p.hint}${p.failed ? " — contains a failing event" : ""}`}
            aria-pressed={phaseFilter === p.id}
            onClick={() => {
              if (phaseFilter === p.id) {
                onPhase(null);
              } else {
                onPhase(p.id);
                if (p.firstStep !== null) onSelect(p.firstStep);
              }
            }}
          >
            <span className="phase-chip-top">
              <span className="phase-chip-idx">{i + 1}</span>
              {p.failed && <span className="phase-chip-fail" aria-label="contains a failing event" />}
            </span>
            <span className="phase-chip-label">{p.label}</span>
            <span className="phase-chip-meta">
              {p.count} ev · {p.count ? fmtMs(p.ms) : NA}
            </span>
          </button>
        ))}
      </div>
      {events.length > 0 && <Ribbon {...props} />}
      <div className="legend-row" style={{ marginTop: 6 }}>
        <span className="legend-item">
          <span className="legend-swatch outline-err" /> failing event
        </span>
        <span className="legend-item">
          <span className="legend-flag" /> failure origin (first failing event)
        </span>
        <span className="legend-item">block width = time since the previous event (or measured duration_ms)</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Failure analysis: observed dependencies vs attribution               */
/* ------------------------------------------------------------------ */

function TriState({ label, value, hint }: { label: string; value: boolean | null | undefined; hint: string }) {
  const tone = value === true ? "ok" : value === false ? "err" : "null";
  const text = value === true ? "true" : value === false ? "false" : "null";
  return (
    <div className="tri-state" title={hint}>
      <div className="kv-k">{label}</div>
      <Badge tone={tone}>{text}</Badge>
      <div className="stat-sub">{hint}</div>
    </div>
  );
}

export function FailureAnalysisCard({
  activeCase,
  events,
  analysis,
  onSelect,
}: {
  activeCase: CaseResult | null;
  events: TraceEvent[];
  analysis: FailureAnalysis;
  onSelect: (step: number) => void;
}) {
  const attribution: FailureAttribution | undefined = activeCase?.failure_attribution;
  const hasAttribution = attribution !== undefined && attribution !== null && Object.keys(attribution).length > 0;
  const origin = analysis.origin;
  if (!origin && !hasAttribution) return null;

  const claimed = attribution?.claimed_success ?? null;
  const verified = attribution?.verified_success ?? null;
  const falseClaim = attribution?.false_claim_detected === true || (claimed === true && verified === false);
  const passed = activeCase?.task_success === true;
  const shown = analysis.downstream.slice(0, 14);

  return (
    <div className="card">
      <h3 style={{ margin: "0 0 4px", fontSize: 14 }}>Failure analysis</h3>
      <div className="brand-sub" style={{ marginBottom: 12 }}>
        Two separate things: what the trace <em>recorded</em>, and what a classifier <em>attributed</em> from independent evidence.
      </div>
      <div className="analysis-grid">
        <section className="analysis-panel observed" aria-label="Observed dependencies">
          <div className="analysis-head">
            <Badge tone="info">OBSERVED DEPENDENCIES</Badge>
          </div>
          <p className="analysis-note">
            Recorded structure only: <code>parent_event_id</code>, <code>depends_on</code>, or a recorded tool error.
          </p>
          {origin ? (
            <>
              <div className="kv-k">{passed ? "Recovered failure (case ultimately passed)" : "Failure originated at"}</div>
              <button type="button" className="origin-chip" onClick={() => onSelect(origin.step)}>
                <span className="origin-flag">ORIGIN</span>
                <span className="mono">
                  #{origin.step} {origin.kind}
                </span>
                <span>{origin.label}</span>
              </button>
              <div className="kv-k" style={{ marginTop: 10 }}>
                Downstream events ({analysis.downstream.length}){analysis.failedCount > 1 ? ` · ${analysis.failedCount} failing events in total` : ""}
              </div>
              {analysis.downstream.length === 0 ? (
                <div className="brand-sub">No later event is linked to the origin by recorded evidence.</div>
              ) : (
                <ul className="downstream-list">
                  {shown.map((ev) => (
                    <li key={ev.step}>
                      <button type="button" className="downstream-btn" onClick={() => onSelect(ev.step)}>
                        <span className="mono">
                          #{ev.step} {ev.kind}
                        </span>
                        <span className="downstream-label">{ev.label}</span>
                      </button>
                      <span className="downstream-badges">
                        {(analysis.links.get(ev.step) ?? []).map((t) => (
                          <Badge key={t} tone={t === "recorded_order" ? "neutral" : "info"} title={LINK_LABELS[t]}>
                            {LINK_LABELS[t]}
                          </Badge>
                        ))}
                      </span>
                    </li>
                  ))}
                  {analysis.downstream.length > shown.length && (
                    <li className="brand-sub">+ {analysis.downstream.length - shown.length} more downstream events</li>
                  )}
                </ul>
              )}
              {!analysis.hasExplicitLinks && (
                <div className="analysis-caveat">
                  No <code>parent_event_id</code> or <code>depends_on</code> links were recorded in this trace (legacy payload). Events
                  listed are only <em>later in recorded order</em>; temporal order is not a causal claim.
                </div>
              )}
            </>
          ) : (
            <div className="brand-sub">No failing event was recorded in this trace.</div>
          )}
        </section>

        <section className="analysis-panel attribution" aria-label="Failure attribution">
          <div className="analysis-head">
            <Badge tone="purple">FAILURE ATTRIBUTION</Badge>
          </div>
          <p className="analysis-note">
            Classifier output (<code>failure_attribution</code>) from caller-supplied evidence. It is not inferred from event order.
          </p>
          {hasAttribution ? (
            <>
              <div className="kv-k">Primary cause</div>
              <div className="tag-row" style={{ marginBottom: 8 }}>
                <span className={`badge ${falseClaim ? "badge-err" : "badge-purple"}`}>{str(attribution?.primary_cause) ?? "unknown"}</span>
              </div>
              <div className="kv-k">Contributing causes</div>
              <div className="tag-row" style={{ marginBottom: 8 }}>
                {strList(attribution?.contributing_causes).length === 0 ? (
                  <span className="brand-sub">none recorded</span>
                ) : (
                  strList(attribution?.contributing_causes).map((cause) => (
                    <span key={cause} className={`badge ${cause === "false_success_claim" ? "badge-err" : "badge-neutral"}`}>
                      {cause}
                    </span>
                  ))
                )}
              </div>
              <div className="tri-row">
                <TriState label="Claimed success" value={claimed} hint="the agent/model's own statement; null = no claim recorded" />
                <TriState label="Verified success" value={verified} hint="independent check; null = verification did not run" />
              </div>
              {falseClaim && (
                <div className="banner banner-err" role="alert" style={{ marginTop: 10 }}>
                  <span className="banner-icon" aria-hidden="true">
                    !
                  </span>
                  <div className="banner-body">
                    <strong>False success claim detected</strong>
                    <div>The agent claimed success but independent verification failed.</div>
                  </div>
                </div>
              )}
              {str(attribution?.explanation) && <p className="analysis-explain">{attribution?.explanation}</p>}
              {strList(attribution?.evidence_refs).length > 0 && (
                <>
                  <div className="kv-k" style={{ marginTop: 8 }}>
                    Evidence refs
                  </div>
                  <div className="tag-row">
                    {strList(attribution?.evidence_refs).map((ref) => {
                      const ev = findEventByRef(events, ref);
                      return ev ? (
                        <button key={ref} type="button" className="tag tag-link" onClick={() => onSelect(ev.step)} title={`Select event #${ev.step}`}>
                          {ref} → #{ev.step}
                        </button>
                      ) : (
                        <span key={ref} className="tag" title="Caller-managed evidence key/path (not a recorded event)">
                          {ref}
                        </span>
                      );
                    })}
                  </div>
                </>
              )}
            </>
          ) : (
            <div className="brand-sub">Not assessed for this case (legacy run, passing case, or attribution not requested).</div>
          )}
        </section>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Independent validation + workspace artifacts                         */
/* ------------------------------------------------------------------ */

export function PytestCard({ title, caption, evidence }: { title: string; caption: string; evidence: unknown }) {
  const verdict = pytestVerdict(evidence);
  const p = isRec(evidence) ? evidence : {};
  const output = str(p.output) ?? str(p.stdout) ?? str(p.output_excerpt) ?? str(p.summary);
  return (
    <div className="pytest-card">
      <div className="exp-card-head" style={{ marginBottom: 6 }}>
        <div>
          <div className="kv-k" style={{ fontWeight: 700 }}>
            {title}
          </div>
          <div className="stat-sub">{caption}</div>
        </div>
        <Badge tone={verdict.tone} title={verdict.detail}>
          {verdict.label}
        </Badge>
      </div>
      {verdict.label === "NOT RECORDED" ? (
        <div className="brand-sub">{verdict.detail}</div>
      ) : (
        <>
          <div className="mini-grid">
            <KV label="exit code" value={num(p.exit_code) === null ? "null" : String(p.exit_code)} />
            <KV label="authoritative" value={p.authoritative === true ? "yes" : p.authoritative === false ? "no" : NA} />
            <KV label="passed" value={fmtInt(num(p.passed_count))} />
            <KV label="failed" value={fmtInt(num(p.failed_count))} />
            <KV label="errors" value={fmtInt(num(p.error_count))} />
            <KV label="skipped" value={fmtInt(num(p.skipped_count))} />
          </div>
          {isRec(p.unverified_counts) && (
            <div className="analysis-caveat">Counts above are unverified (no exit code): {JSON.stringify(p.unverified_counts)}</div>
          )}
          {output && (
            <LazyDetails summary="pytest output excerpt">{() => <pre className="code-block">{output}</pre>}</LazyDetails>
          )}
        </>
      )}
    </div>
  );
}

function FileList({ label, files }: { label: string; files: string[] }) {
  return (
    <div className="kv-item">
      <div className="kv-k">
        {label} ({files.length})
      </div>
      <div className="kv-v">{files.length ? files.join(", ") : "none"}</div>
    </div>
  );
}

function inventoryHash(v: unknown): string | null {
  return isRec(v) ? str(v.inventory_hash) : null;
}

export function ValidationCard({ activeCase }: { activeCase: CaseResult }) {
  const art = activeCase.artifact_metrics;
  const hasArtifacts = isRec(art) && Object.keys(art).length > 0;
  const checks = isRec(activeCase.validation?.checks) ? (activeCase.validation.checks as Record<string, unknown>) : null;
  if (!hasArtifacts && !checks) return null;

  const pub = art?.public_pytest;
  const hidden = art?.hidden_pytest;
  const plain = art?.pytest;
  const hasLabelled = isRec(pub) || isRec(hidden);
  const initial = str(art?.initial_hash);
  const final = str(art?.final_hash);
  const changed = initial !== null && final !== null ? initial !== final : null;
  const diffs = isRec(art?.diffs) ? Object.entries(art?.diffs as Record<string, unknown>).filter(([, v]) => typeof v === "string") : [];
  const initInv = inventoryHash(art?.initial_inventory);
  const finInv = inventoryHash(art?.final_inventory);

  return (
    <div className="card">
      <h3 style={{ margin: "0 0 4px", fontSize: 14 }}>Independent validation &amp; workspace artifacts</h3>
      <div className="brand-sub" style={{ marginBottom: 12 }}>
        Public tests are visible to the agent; hidden tests run only in an evaluator-owned clean copy. A model's own success claim is not
        evidence.
      </div>

      {hasArtifacts && (
        <div className="pytest-grid">
          {hasLabelled ? (
            <>
              <PytestCard title="public_pytest" caption="agent-visible smoke tests" evidence={pub} />
              <PytestCard title="hidden_pytest" caption="evaluator-only oracle (clean copy)" evidence={hidden} />
            </>
          ) : (
            <PytestCard title="pytest" caption="unlabelled test evidence" evidence={plain} />
          )}
        </div>
      )}

      {checks && (
        <div style={{ marginTop: 12 }}>
          <div className="kv-k">Validation checks (case record)</div>
          <div className="tag-row" style={{ marginTop: 6 }}>
            {Object.entries(checks).map(([k, v]) => (
              <span key={k} className={`pill ${v ? "ok" : "err"}`}>
                {k}: {String(v)}
              </span>
            ))}
          </div>
        </div>
      )}

      {hasArtifacts && (initial || final || initInv || finInv) && (
        <div style={{ marginTop: 12 }}>
          <div className="kv-k">Workspace hashes (SHA-256)</div>
          <div className="hash-grid">
            <div className="kv-item">
              <div className="kv-k">initial_hash</div>
              <div className="kv-v hash">{initial ?? NA}</div>
            </div>
            <div className="kv-item">
              <div className="kv-k">final_hash</div>
              <div className="kv-v hash">{final ?? NA}</div>
            </div>
            <div className="kv-item">
              <div className="kv-k">tree changed?</div>
              <div className="kv-v">
                {changed === null ? NA : changed ? <Badge tone="info">changed</Badge> : <Badge tone="neutral">identical</Badge>}
              </div>
            </div>
            {(initInv || finInv) && (
              <>
                <div className="kv-item">
                  <div className="kv-k">initial inventory_hash</div>
                  <div className="kv-v hash">{initInv ?? NA}</div>
                </div>
                <div className="kv-item">
                  <div className="kv-k">final inventory_hash</div>
                  <div className="kv-v hash">{finInv ?? NA}</div>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {hasArtifacts && (
        <div className="kv-grid" style={{ marginTop: 12 }}>
          <FileList label="modified" files={strList(art?.modified_files)} />
          <FileList label="created" files={strList(art?.created_files)} />
          <FileList label="deleted" files={strList(art?.deleted_files)} />
        </div>
      )}

      {diffs.map(([file, diff]) => (
        <LazyDetails key={file} summary={`Diff: ${file}`}>
          {() => <DiffViewer diff={String(diff)} />}
        </LazyDetails>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Orchestration + provider metrics                                     */
/* ------------------------------------------------------------------ */

export function MetricsCard({ activeCase }: { activeCase: CaseResult }) {
  const om = activeCase.orchestration_metrics;
  const hasOm = isRec(om) && Object.keys(om).length > 0;
  const calls = recList(activeCase.model_metrics?.calls);
  if (!hasOm && calls.length === 0) return null;

  const roles: { id: string; label: string }[] = [
    { id: "worker", label: "Worker" },
    { id: "orchestrator", label: "Orchestrator" },
    { id: "verifier", label: "Verifier" },
  ];
  const val = (k: string): number | null => (hasOm ? num(om?.[k]) : null);

  return (
    <div className="card">
      <h3 style={{ margin: "0 0 10px", fontSize: 14 }}>Orchestration &amp; provider metrics</h3>
      {hasOm && (
        <>
          <div className="table-scroll">
            <table className="dense">
              <thead>
                <tr>
                  <th>Role</th>
                  <th>Model calls</th>
                  <th>Input tokens</th>
                  <th>Output tokens</th>
                </tr>
              </thead>
              <tbody>
                {roles.map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.label}</td>
                    <td className="mono">{fmtInt(val(`${r.id}_model_calls`))}</td>
                    <td className="mono">{fmtInt(val(`${r.id}_input_tokens`))}</td>
                    <td className="mono">{fmtInt(val(`${r.id}_output_tokens`))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="kv-grid" style={{ marginTop: 12 }}>
            <KV label="Decomposition" value={fmtMs(val("decomposition_ms"))} />
            <KV label="Subtasks" value={fmtInt(val("subtask_count"))} />
            <KV label="Verification" value={fmtMs(val("verification_ms"))} />
            <KV label="Scope violations" value={fmtInt(val("scope_violations"))} />
          </div>
        </>
      )}
      {calls.length > 0 && (
        <LazyDetails summary={`Provider calls (${calls.length})`}>{() => <ModelCallTable calls={calls} />}</LazyDetails>
      )}
    </div>
  );
}
