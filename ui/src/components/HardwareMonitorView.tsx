import React, { useEffect, useMemo, useState } from "react";
import type {
  CaseResult,
  HardwareTelemetry,
  ModelCallRecord,
  ResidentModel,
  ResourceSample,
  RunListItem,
  RunRecord,
  RuntimeQualificationResponse,
  TraceEvent,
} from "../types";
import { eventValue } from "../traceUtils";
import {
  NA,
  fmtBytesGiB,
  fmtFixed,
  fmtInt,
  fmtMB,
  fmtMiB,
  fmtMs,
  fmtPct,
  isRec,
  num,
  pickNum,
  recList,
  str,
  useApi,
} from "../utils";
import { Badge, Banner, KV, LoadState, Segmented, Stat } from "./common";
import { PhaseLegend, SAMPLE_PHASES, XYChart, phaseColor, type XYBand } from "./charts";
import { ModelCallTable } from "./ModelCallTable";
import { OffloadCurves } from "./OffloadCurves";

interface Props {
  runs: RunListItem[];
  loadedRun: RunRecord | null;
  selectedCase: CaseResult | null;
  liveEvents: TraceEvent[];
  isRunning: boolean;
}

const LOADED = "__loaded__";
const LIVE = "__live__";

type TpsMode = "decode" | "prefill" | "both";

function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

function cleanSamples(raw: unknown): ResourceSample[] {
  return recList(raw)
    .filter((s) => num(s.elapsed_ms) !== null)
    .map((s) => s as unknown as ResourceSample)
    .sort((a, b) => a.elapsed_ms - b.elapsed_ms);
}

/** Contiguous runs of samples that share a phase label, drawn as bands behind every chart. */
function phaseBands(samples: ResourceSample[]): XYBand[] {
  if (samples.length === 0) return [];
  const dts = samples.slice(1).map((s, i) => s.elapsed_ms - samples[i].elapsed_ms).filter((d) => d > 0);
  const tail = median(dts) ?? 500;
  const bands: XYBand[] = [];
  samples.forEach((s, i) => {
    const phase = typeof s.phase === "string" && s.phase ? s.phase : "idle";
    const start = s.elapsed_ms / 1000;
    const end = (i + 1 < samples.length ? samples[i + 1].elapsed_ms : s.elapsed_ms + tail) / 1000;
    const last = bands[bands.length - 1];
    if (last && last.label === phase) last.x1 = end;
    else bands.push({ x0: start, x1: end, color: phaseColor(phase), label: phase });
  });
  return bands;
}

function callsFromEvents(events: TraceEvent[]): ModelCallRecord[] {
  return events
    .filter((e) => e.kind === "model_response")
    .map((e) => {
      const pick = (k: string) => num(eventValue(e, k));
      return {
        role: str(e.data.role),
        model: str(e.data.model) ?? e.model_id ?? null,
        ok: e.ok,
        input_tokens: pick("input_tokens"),
        output_tokens: pick("output_tokens"),
        reasoning_tokens: pick("reasoning_tokens"),
        latency_ms: pick("latency_ms"),
        load_duration_ms: pick("load_duration_ms"),
        prompt_eval_duration_ms: pick("prompt_eval_duration_ms"),
        eval_duration_ms: pick("eval_duration_ms"),
        ttft_ms: pick("ttft_ms"),
        prompt_tps: pick("prompt_tps"),
        eval_tps: pick("eval_tps"),
        context_used_tokens: pick("context_used_tokens"),
        context_budget_tokens: pick("context_budget_tokens"),
        stop_reason: str(eventValue(e, "stop_reason")),
      } as ModelCallRecord;
    });
}

function maxOf(values: (number | null | undefined)[]): number | null {
  const nums = values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  return nums.length ? Math.max(...nums) : null;
}

function caseLabel(c: CaseResult, hasSamples: boolean): string {
  return `${c.strategy} · ${c.case_id}${c.trial > 1 ? ` · trial ${c.trial}` : ""}${hasSamples ? " · telemetry" : ""}`;
}

function Residency({ models }: { models: ResidentModel[] | null | undefined }) {
  if (models === null || models === undefined) {
    return <div className="brand-sub">Not probed: no Ollama /api/ps reading was recorded (null ≠ nothing resident).</div>;
  }
  if (models.length === 0) {
    return <div className="brand-sub">An /api/ps reading was taken and showed no resident model.</div>;
  }
  return (
    <div className="residency">
      {models.map((m, i) => {
        const total = m.size_bytes ?? 0;
        const vram = m.size_vram_bytes ?? 0;
        const cpu = m.cpu_offload_bytes ?? Math.max(total - vram, 0);
        const known = m.size_bytes !== null && m.size_vram_bytes !== null && total > 0;
        const vramPct = known ? (vram / total) * 100 : 0;
        return (
          <div key={`${m.name}-${i}`} className="residency-row">
            <div className="residency-head">
              <span className="mono">{m.name}</span>
              <span className="mono">
                {m.gpu_residency_pct === null || m.gpu_residency_pct === undefined ? NA : `${fmtFixed(m.gpu_residency_pct, 1)}% on GPU`}
              </span>
            </div>
            <div className="split-bar" role="img" aria-label={`${m.name}: ${fmtBytesGiB(vram)} in VRAM, ${fmtBytesGiB(cpu)} offloaded to CPU`}>
              {known ? (
                <>
                  <div className="split-vram" style={{ width: `${vramPct}%` }} />
                  <div className="split-cpu" style={{ width: `${100 - vramPct}%` }} />
                </>
              ) : (
                <div className="split-unknown" />
              )}
            </div>
            <div className="legend-row">
              <span className="legend-item">
                <span className="legend-swatch" style={{ background: "#0f6e56" }} />
                size_vram {fmtBytesGiB(m.size_vram_bytes)}
              </span>
              <span className="legend-item">
                <span className="legend-swatch" style={{ background: "#c98a1b" }} />
                cpu_offload {fmtBytesGiB(m.cpu_offload_bytes)}
              </span>
              <span className="legend-item">size {fmtBytesGiB(m.size_bytes)}</span>
            </div>
          </div>
        );
      })}
      <div className="brand-sub">Ollama-reported sizes at the last available reading, not necessarily end-of-run residency and not measured CPU RSS.</div>
    </div>
  );
}

export function HardwareMonitorView({ runs, loadedRun, selectedCase, liveEvents, isRunning }: Props) {
  const [source, setSource] = useState<string>("");
  const [fetched, setFetched] = useState<RunRecord | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [fetching, setFetching] = useState<boolean>(false);
  const [caseChoice, setCaseChoice] = useState<number | null>(null);
  const [tpsMode, setTpsMode] = useState<TpsMode>("decode");
  const runtime = useApi<RuntimeQualificationResponse>("/api/runtime-qualification");

  const effectiveSource = source || (loadedRun ? LOADED : liveEvents.length > 0 ? LIVE : "");

  useEffect(() => {
    setCaseChoice(null);
  }, [effectiveSource]);

  useEffect(() => {
    if (effectiveSource === "" || effectiveSource === LOADED || effectiveSource === LIVE) {
      setFetched(null);
      setFetchError(null);
      return;
    }
    const controller = new AbortController();
    setFetching(true);
    setFetchError(null);
    fetch(`/api/runs/${effectiveSource}`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status} loading run ${effectiveSource}`);
        const json = (await res.json()) as RunRecord;
        if (!Array.isArray(json.cases)) throw new Error(`Run ${effectiveSource} has no recorded cases yet.`);
        setFetched(json);
        setFetching(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setFetched(null);
        setFetchError(err instanceof Error ? err.message : String(err));
        setFetching(false);
      });
    return () => controller.abort();
  }, [effectiveSource]);

  const run: RunRecord | null = effectiveSource === LOADED ? loadedRun : effectiveSource === LIVE || effectiveSource === "" ? null : fetched;
  const cases = run?.cases ?? [];
  const isLive = effectiveSource === LIVE;

  const defaultIdx = useMemo(() => {
    if (cases.length === 0) return -1;
    const preferred = effectiveSource === LOADED && selectedCase ? cases.indexOf(selectedCase) : -1;
    if (preferred >= 0) return preferred;
    const withSamples = cases.findIndex((c) => cleanSamples(c.hardware_telemetry?.samples).length > 0);
    return withSamples >= 0 ? withSamples : 0;
  }, [cases, effectiveSource, selectedCase]);
  const caseIdx = caseChoice !== null && caseChoice < cases.length ? caseChoice : defaultIdx;
  const activeCase: CaseResult | null = caseIdx >= 0 ? cases[caseIdx] : null;

  const hw: HardwareTelemetry | null = isRec(activeCase?.hardware_telemetry) ? (activeCase?.hardware_telemetry as HardwareTelemetry) : null;
  const hasTelemetry = hw !== null && Object.keys(hw).length > 0;
  // A run where some other case carries telemetry was recorded by Phase 5 code; one where none does is legacy.
  const runHasTelemetry = cases.some((c) => isRec(c.hardware_telemetry) && Object.keys(c.hardware_telemetry).length > 0);
  const samples = useMemo(() => cleanSamples(hw?.samples), [hw]);
  const hasSamples = samples.length > 0;
  const bands = useMemo(() => phaseBands(samples), [samples]);

  const recordedCalls = recList(activeCase?.model_metrics?.calls) as ModelCallRecord[];
  const liveCalls = useMemo(() => (isLive ? callsFromEvents(liveEvents) : []), [isLive, liveEvents]);
  const eventCalls = useMemo(() => (activeCase && recordedCalls.length === 0 ? callsFromEvents(activeCase.events ?? []) : []), [activeCase, recordedCalls.length]);
  const calls: ModelCallRecord[] = isLive ? liveCalls : recordedCalls.length > 0 ? recordedCalls : eventCalls;
  const callsFromTelemetry = recordedCalls.length > 0;
  const hasAnyTps = calls.some((c) => num(c.eval_tps) !== null || num(c.prompt_tps) !== null);

  const vramTotal = maxOf(samples.map((s) => s.vram_total_mib));
  const series = (label: string, color: string, pick: (s: ResourceSample) => unknown, extra: Partial<{ area: boolean; dashed: boolean }> = {}) => ({
    id: label,
    label,
    color,
    points: samples.map((s) => ({ x: s.elapsed_ms / 1000, y: num(pick(s)) })),
    ...extra,
  });
  const anyValue = (pick: (s: ResourceSample) => unknown) => samples.some((s) => num(pick(s)) !== null);

  const phaseTotals = useMemo(() => {
    const totals = new Map<string, number>();
    bands.forEach((b) => totals.set(b.label, (totals.get(b.label) ?? 0) + (b.x1 - b.x0)));
    const sum = Array.from(totals.values()).reduce((a, b) => a + b, 0);
    return { totals: Array.from(totals.entries()), sum };
  }, [bands]);

  const tpsSeries = [
    ...(tpsMode !== "prefill"
      ? [{ id: "decode", label: "decode (eval tok/s)", color: "#0f6e56", points: calls.map((c, i) => ({ x: i + 1, y: num(c.eval_tps) })), markers: true }]
      : []),
    ...(tpsMode !== "decode"
      ? [{ id: "prefill", label: "prefill (prompt tok/s)", color: "#2b5f8a", points: calls.map((c, i) => ({ x: i + 1, y: num(c.prompt_tps) })), markers: true }]
      : []),
  ];

  const energy = num(hw?.integrated_gpu_energy_joules);
  const overheadMs = num(hw?.sampler_overhead_ms);
  const resAfter = run?.resources?.after;
  const resBefore = run?.resources?.before;
  const hostVram = isRec(runtime.data?.host?.gpu) ? pickNum(runtime.data?.host?.gpu, "vram_total_mib") : null;

  const sourceOptions: { value: string; label: string }[] = [
    ...(loadedRun ? [{ value: LOADED, label: `Loaded in Playground · ${loadedRun.run_id}` }] : []),
    ...(liveEvents.length > 0 ? [{ value: LIVE, label: isRunning ? "Live run (streaming now)" : "Last live run (streamed events)" }] : []),
    ...runs.map((r) => ({
      value: r.run_id,
      label: `${r.run_id} · ${r.experiment} · ${r.model ?? "model ?"} · ${r.strategies.join("/")}`,
    })),
  ];

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h2 className="view-title">Hardware Monitor</h2>
            <p className="view-sub">
              Periodic VRAM, RAM, GPU and CPU samples with phase bands, plus model throughput per call. Peaks are sample maxima over the retained window; short
              spikes between samples can be missed.
            </p>
          </div>
        </div>
        <div className="filter-bar">
          <div className="field filter-field grow">
            <label htmlFor="hw-run">Run</label>
            <select id="hw-run" value={effectiveSource} onChange={(e) => setSource(e.target.value)}>
              {sourceOptions.length === 0 && <option value="">No runs available</option>}
              {effectiveSource === "" && sourceOptions.length > 0 && <option value="">Select a run…</option>}
              {sourceOptions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          {!isLive && (
            <div className="field filter-field grow">
              <label htmlFor="hw-case">Case</label>
              <select id="hw-case" value={caseIdx >= 0 ? caseIdx : ""} onChange={(e) => setCaseChoice(Number(e.target.value))} disabled={cases.length === 0}>
                {cases.length === 0 && <option value="">No cases</option>}
                {cases.map((c, i) => (
                  <option key={`${c.strategy}-${c.case_id}-${c.trial}-${i}`} value={i}>
                    {caseLabel(c, cleanSamples(c.hardware_telemetry?.samples).length > 0)}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
        {fetching && <div className="brand-sub">Loading run…</div>}
        {fetchError && <div className="warn-text">{fetchError}</div>}
      </div>

      {effectiveSource === "" && !fetching && (
        <div className="empty-state">Pick a run above (or open one from Home or Playground) to inspect its hardware telemetry and model throughput.</div>
      )}

      {isLive && (
        <Banner tone="info" title={isRunning ? "Live run in progress" : "Showing the last live run"}>
          Periodic hardware samples are attached to each case record when the run completes. Until then only throughput reported by streamed model
          events is available.
        </Banner>
      )}

      {activeCase && !hasTelemetry && !isLive && !runHasTelemetry && (
        <Banner tone="info" title="Unavailable / Legacy run without periodic telemetry">
          This case has no <span className="mono">hardware_telemetry</span> record (runs saved before Phase 5 only kept before/after snapshots). Time series, peaks, residency and
          energy are unavailable rather than zero.
        </Banner>
      )}
      {activeCase && !hasTelemetry && !isLive && runHasTelemetry && (
        <Banner tone="info" title="Unavailable: no telemetry was recorded for this case">
          Other cases in this run carry periodic telemetry, but this one does not
          {activeCase.task_success === null ? ` (non-evaluable cell${activeCase.missing_reason ? `: ${activeCase.missing_reason}` : ""})` : ""}. Nothing is shown rather than a
          made-up zero.
        </Banner>
      )}
      {activeCase && hasTelemetry && !hasSamples && (
        <Banner tone="warn" title="Peaks recorded, but no periodic samples">
          The sampling window is empty for this case, so no time series can be drawn.
        </Banner>
      )}

      {activeCase && hasTelemetry && (
        <>
          <div className="stat-grid">
            <Stat label="Peak VRAM" value={fmtMiB(hw?.peak_vram_mib ?? null)} sub={vramTotal ? `of ${fmtInt(vramTotal)} MiB` : "sample maximum"} />
            <Stat label="Peak system RAM" value={fmtMB(hw?.peak_system_ram_mb ?? null)} sub="host-wide used" />
            <Stat label="Peak server RSS" value={fmtMB(hw?.peak_server_rss_mb ?? null)} sub="ollama / llama-server" />
            <Stat label="Peak Lab RSS" value={fmtMB(hw?.peak_lab_rss_mb ?? null)} sub="Hivo Lab process" />
            <Stat label="Peak GPU util" value={fmtPct(num(hw?.peak_gpu_util_pct), 0)} />
            <Stat label="Peak CPU (host)" value={fmtPct(num(hw?.peak_cpu_pct), 0)} />
            <Stat label="Peak GPU temp" value={num(hw?.peak_gpu_temp_c) === null ? NA : `${fmtFixed(num(hw?.peak_gpu_temp_c), 0)} °C`} />
            <Stat label="Peak GPU power" value={num(hw?.peak_gpu_power_w) === null ? NA : `${fmtFixed(num(hw?.peak_gpu_power_w), 0)} W`} />
          </div>

          {hw?.oom_detected === true && (
            <Banner tone="err" title="Out-of-memory detected">
              The caller recorded OOM evidence for this case (for example a provider allocator error).
            </Banner>
          )}
        </>
      )}

      {activeCase && hasSamples && (
        <div className="card">
          <div className="exp-card-head" style={{ marginBottom: 6 }}>
            <div>
              <h3 className="section-title" style={{ margin: 0 }}>
                Time series — {activeCase.strategy} · {activeCase.case_id}
              </h3>
              <div className="brand-sub">
                {samples.length.toLocaleString("en-US")} samples over {fmtMs(samples[samples.length - 1].elapsed_ms)}
                {samples.length >= 1200 ? " (hit the 1,200-sample cap: later activity is not sampled)" : ""}. Bands show the recorded phase.
              </div>
            </div>
          </div>
          <PhaseLegend phases={Array.from(new Set(bands.map((b) => b.label)))} />
          {phaseTotals.sum > 0 && (
            <div className="phase-split" aria-label="Time spent per phase">
              {phaseTotals.totals.map(([phase, secs]) => (
                <div
                  key={phase}
                  className="phase-split-seg"
                  style={{ width: `${(secs / phaseTotals.sum) * 100}%`, background: phaseColor(phase) }}
                  title={`${SAMPLE_PHASES.find((p) => p.id === phase)?.label ?? phase}: ${fmtFixed(secs, 1)} s (${fmtFixed((secs / phaseTotals.sum) * 100, 0)}%)`}
                />
              ))}
            </div>
          )}
          <div className="charts-grid wide" style={{ marginTop: 12 }}>
            <XYChart
              title="VRAM usage (MiB)"
              series={[series("VRAM used", "#2b5f8a", (s) => s.vram_used_mib, { area: true })]}
              bands={bands}
              refs={vramTotal ? [{ y: vramTotal, label: `${fmtInt(vramTotal)} MiB total`, color: "#b83227" }] : []}
              xFormat={(v) => `${fmtFixed(v, 1)}s`}
              yUnit="MiB"
              emptyText="No VRAM readings (no NVIDIA GPU or nvidia-smi unavailable)."
            />
            <XYChart
              title="RAM usage (MB)"
              series={[
                series("System used", "#c98a1b", (s) => s.system_ram_used_mb),
                series("Server RSS", "#0f6e56", (s) => s.server_rss_mb),
                series("Lab RSS", "#7a4fa3", (s) => s.lab_rss_mb),
              ]}
              bands={bands}
              xFormat={(v) => `${fmtFixed(v, 1)}s`}
              yUnit="MB"
              emptyText="No RAM readings recorded."
            />
            <XYChart
              title="GPU utilization (%)"
              series={[series("GPU util", "#0f6e56", (s) => s.gpu_util_pct, { area: true })]}
              bands={bands}
              yMax={100}
              xFormat={(v) => `${fmtFixed(v, 1)}s`}
              yUnit="%"
              emptyText="No GPU utilization readings."
            />
            <XYChart
              title="CPU utilization (%)"
              series={[
                series("Host CPU", "#2b5f8a", (s) => s.system_cpu_pct),
                ...(anyValue((s) => s.server_cpu_pct) ? [series("Server CPU (can exceed 100%)", "#c98a1b", (s) => s.server_cpu_pct, { dashed: true })] : []),
                ...(anyValue((s) => s.lab_cpu_pct) ? [series("Lab CPU (can exceed 100%)", "#7a4fa3", (s) => s.lab_cpu_pct, { dashed: true })] : []),
              ]}
              bands={bands}
              yMax={100}
              xFormat={(v) => `${fmtFixed(v, 1)}s`}
              yUnit="%"
              emptyText="No CPU readings recorded."
            />
            {(anyValue((s) => s.gpu_temp_c) || anyValue((s) => s.gpu_power_w)) && (
              <XYChart
                title="GPU temperature (°C) and power (W)"
                series={[series("Temperature °C", "#b83227", (s) => s.gpu_temp_c), series("Power W", "#a66300", (s) => s.gpu_power_w, { dashed: true })]}
                bands={bands}
                xFormat={(v) => `${fmtFixed(v, 1)}s`}
              />
            )}
          </div>
        </div>
      )}

      {activeCase && (hasAnyTps || isLive) && (
        <div className="card">
          <div className="exp-card-head" style={{ marginBottom: 6 }}>
            <div>
              <h3 className="section-title" style={{ margin: 0 }}>
                Inference throughput across model calls
              </h3>
              <div className="brand-sub">
                {calls.length} call{calls.length === 1 ? "" : "s"}
                {callsFromTelemetry ? " recorded in model_metrics" : " read from trace events"}. Rates are provider-derived (tokens ÷ provider duration), never end-to-end latency.
              </div>
            </div>
            <Segmented
              label="Throughput series"
              value={tpsMode}
              onChange={setTpsMode}
              options={[
                { value: "decode", label: "decode" },
                { value: "prefill", label: "prefill" },
                { value: "both", label: "both" },
              ]}
            />
          </div>
          <XYChart
            title="Tokens per second per call"
            series={tpsSeries}
            xLabel="model call # (recorded order)"
            yUnit="tok/s"
            xFormat={(v) => `#${Math.round(v)}`}
            xInteger
            xPad={0.4}
            emptyText="Calls were recorded but the provider reported no tok/s values."
            height={210}
          />
          {calls.length > 0 && (
            <details>
              <summary>Per-call provider evidence ({calls.length})</summary>
              <ModelCallTable calls={calls} />
            </details>
          )}
        </div>
      )}

      {activeCase && !isLive && calls.length === 0 && hasSamples && (
        <div className="brand-sub">No provider calls were recorded for this case, so no throughput series is available.</div>
      )}
      {activeCase && !isLive && calls.length > 0 && !hasAnyTps && (
        <div className="brand-sub">
          {calls.length} model call{calls.length === 1 ? " was" : "s were"} recorded, but none reported tok/s (legacy provider payloads carry no timing fields).
        </div>
      )}

      {activeCase && hasTelemetry && (
        <div className="card">
          <h3 className="section-title">GPU residency, energy and sampler overhead</h3>
          <div className="two-col">
            <div>
              <div className="kv-k" style={{ marginBottom: 6 }}>
                Resident models (Ollama /api/ps)
              </div>
              <Residency models={hw?.resident_models} />
            </div>
            <div>
              <div className="kv-grid">
                <KV
                  label="Integrated GPU energy"
                  value={energy === null ? NA : `${fmtFixed(energy, 1)} J · ${fmtFixed(energy / 3600, 3)} Wh`}
                  title="Trapezoid integral of adjacent usable nvidia-smi power readings"
                />
                <KV label="Sampler overhead" value={overheadMs === null ? NA : fmtMs(overheadMs)} title="Total wall time spent collecting retained samples" />
                <KV label="Overhead of monitor window" value={fmtPct(num(hw?.overhead_pct), 2)} title="Sampling wall time ÷ monitor wall time" />
                <KV
                  label="OOM evidence"
                  value={
                    hw?.oom_detected === true ? <Badge tone="err">detected</Badge> : hw?.oom_detected === false ? "none (false)" : "none recorded (null ≠ proof of absence)"
                  }
                />
                <KV
                  label="Sampler stop"
                  value={hw?.sampler_stop_timed_out === true ? <Badge tone="warn">timed out (summary frozen early)</Badge> : hw?.sampler_stop_timed_out === false ? "clean" : NA}
                />
              </div>
              <div className="banner banner-info" role="note">
                <span className="banner-icon" aria-hidden="true">
                  i
                </span>
                <div className="banner-body">
                  <strong>Energy caveat</strong>
                  <div>
                    {str(hw?.energy_caveat) ??
                      "Sampled whole-GPU energy only: not power attributed to a model, process or run, and not total-system energy. (The record carried no caveat text.)"}
                  </div>
                </div>
              </div>
              <div className="brand-sub" style={{ marginTop: 6 }}>
                Sampler overhead is instrumentation cost, not latency added to model calls.
              </div>
            </div>
          </div>
        </div>
      )}

      {activeCase && !hasTelemetry && !isLive && (resAfter || resBefore) && (
        <div className="card">
          <h3 className="section-title">Run-level snapshots (not a time series)</h3>
          <div className="table-scroll">
            <table className="dense">
              <thead>
                <tr>
                  <th>Moment</th>
                  <th>GPU</th>
                  <th>VRAM used / total</th>
                  <th>Process RAM</th>
                  <th>System RAM used / total</th>
                </tr>
              </thead>
              <tbody>
                {[
                  ["before run", resBefore],
                  ["after run", resAfter],
                ].map(([label, snap]) => {
                  const s = snap as RunRecord["resources"]["after"] | undefined;
                  return (
                    <tr key={String(label)}>
                      <td>{String(label)}</td>
                      <td className="mono">{s?.gpu_name ?? NA}</td>
                      <td className="mono">
                        {s?.vram_used_mib != null && s?.vram_total_mib != null ? `${fmtInt(s.vram_used_mib)} / ${fmtInt(s.vram_total_mib)} MiB` : NA}
                      </td>
                      <td className="mono">{s?.process_ram_mb != null ? fmtMB(s.process_ram_mb) : NA}</td>
                      <td className="mono">
                        {s?.system_ram_used_mb != null && s?.system_ram_total_mb != null ? `${fmtInt(s.system_ram_used_mb)} / ${fmtInt(s.system_ram_total_mb)} MB` : NA}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <div className="exp-card-head" style={{ marginBottom: 6 }}>
          <div>
            <h3 className="section-title" style={{ margin: 0 }}>
              Host offload curves (llama.cpp, measured)
            </h3>
            <div className="brand-sub">
              What the machine can do independent of any run: how decode speed and dedicated VRAM change as layers move between CPU and GPU.
            </div>
          </div>
          <Badge tone="measured" wrap>
            MEASURED · RTX 3060 6 GiB / 15.25 GiB RAM
          </Badge>
        </div>
        <LoadState loading={runtime.loading && !runtime.data} error={runtime.error} what="runtime qualification" onRetry={runtime.reload} />
        {runtime.data && <OffloadCurves data={runtime.data.offload_sweeps} vramLimitMiB={hostVram ?? 6144} />}
      </div>
    </div>
  );
}
