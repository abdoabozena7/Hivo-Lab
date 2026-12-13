import React, { useMemo, useState } from "react";
import type { OrchestrationComparisonResponse, OrchestrationRow } from "../types";
import {
  NA,
  fmtFixed,
  fmtInt,
  fmtMB,
  fmtMiB,
  fmtMs,
  fmtPct01,
  fmtSigned,
  isRec,
  num,
  pickNum,
  pickStr,
  recList,
  shortId,
  useApi,
  type Rec,
} from "../utils";
import { Badge, Banner, FilterSelect, LoadState, Stat } from "./common";
import { DivergingBars, DualBars } from "./charts";

interface Props {
  onOpenRun: (runId: string) => void;
}

const CATEGORIES = ["atomic", "multi_file", "integration_testing"];
const BUDGETS = ["equal_budget", "practical"];
const SPLITS = ["dev", "held_out"];

interface ViewRow {
  row: OrchestrationRow;
  key: string;
  label: string;
  sub: string;
  single: number | null;
  hivo: number | null;
  deltaPp: number | null;
  relPct: number | null;
  mixedModel: boolean;
}

function withAll(values: string[], extra: string[] = []): { value: string; label: string }[] {
  // "all" is the no-filter sentinel; a literal "all" value (e.g. a split covering every case) would duplicate it.
  const merged = Array.from(new Set([...extra, ...values])).filter((v) => Boolean(v) && v !== "all");
  return [{ value: "all", label: "all" }, ...merged.map((v) => ({ value: v, label: v }))];
}

function overheadTone(v: number | null, lowerIsBetter = true): "ok" | "err" | "neutral" {
  if (v === null || Math.abs(v) < 0.05) return "neutral";
  return (v < 0) === lowerIsBetter ? "ok" : "err";
}

interface RunInfo {
  key: string;
  runId: string;
  strategy: string;
  model: string | null;
  orchestrator: string | null;
  budget: string | null;
  split: string | null;
  manifest: string | null;
  experiment: string | null;
  rate: number | null;
  passed: number | null;
  evaluable: number | null;
  avgMs: number | null;
  tokens: number | null;
  perMin: number | null;
  ram: number | null;
  vram: number | null;
}

export function OrchestrationComparisonView({ onOpenRun }: Props) {
  const { data, error, loading, reload } = useApi<OrchestrationComparisonResponse>("/api/orchestration-comparison");
  const [model, setModel] = useState("all");
  const [strategy, setStrategy] = useState("all");
  const [category, setCategory] = useState("all");
  const [budget, setBudget] = useState("all");
  const [split, setSplit] = useState("all");
  const [runA, setRunA] = useState("");
  const [runB, setRunB] = useState("");

  const rows = data?.rows ?? [];

  // Rates normally arrive as fractions (0..1); tolerate a percent-scaled payload.
  const ratesArePercent = useMemo(
    () => rows.some((r) => (r.single_success_rate ?? 0) > 1 || (r.hivo_success_rate ?? 0) > 1),
    [rows]
  );
  const frac = (v: number | null | undefined): number | null => {
    const n = num(v);
    return n === null ? null : ratesArePercent ? n / 100 : n;
  };

  const categoryOptions = useMemo(() => {
    const found = rows.flatMap((r) => Object.keys(r.category_breakdown ?? {}));
    return withAll(found, CATEGORIES);
  }, [rows]);

  const viewRows: ViewRow[] = useMemo(() => {
    const out: ViewRow[] = [];
    for (const r of rows) {
      if (model !== "all" && r.model !== model) continue;
      if (strategy !== "all" && r.single_strategy !== strategy && r.hivo_strategy !== strategy) continue;
      if (budget !== "all" && r.budget_mode !== budget) continue;
      if (split !== "all" && r.split !== split) continue;

      let single = frac(r.single_success_rate);
      let hivo = frac(r.hivo_success_rate);
      let delta = num(r.delta_pp);
      let rel = num(r.relative_improvement_pct);
      if (category !== "all") {
        const cb = r.category_breakdown?.[category];
        if (!cb) continue;
        single = frac(cb.single_rate);
        hivo = frac(cb.hivo_rate);
        delta = num(cb.delta_pp) ?? (single !== null && hivo !== null ? (hivo - single) * 100 : null);
        rel = single !== null && single > 0 && hivo !== null ? ((hivo - single) / single) * 100 : null;
      } else if (delta === null && single !== null && hivo !== null) {
        delta = (hivo - single) * 100;
      }
      const mixed = r.orchestrator_model !== null && r.orchestrator_model !== undefined && r.orchestrator_model !== r.model;
      out.push({
        row: r,
        key: r.group_key,
        label: mixed ? `${r.orchestrator_model} ⇢ ${r.model}` : r.model,
        sub: `${mixed ? "planner ⇢ worker · " : ""}${r.budget_mode} · ${r.split === "all" ? "all splits" : r.split} · ${r.hivo_strategy}`,
        single,
        hivo,
        deltaPp: delta,
        relPct: rel,
        mixedModel: mixed,
      });
    }
    return out;
  }, [rows, model, strategy, budget, split, category, ratesArePercent]);

  const modelOptions = withAll(Array.from(new Set(rows.map((r) => r.model))));
  const strategyOptions = withAll(Array.from(new Set(rows.flatMap((r) => [r.single_strategy, r.hivo_strategy]))));
  const budgetOptions = withAll(
    rows.map((r) => r.budget_mode),
    BUDGETS
  );
  const splitOptions = withAll(
    rows.map((r) => r.split),
    SPLITS
  );

  const categoryActive = category !== "all";
  const deltas = viewRows.map((v) => v.deltaPp).filter((d): d is number => d !== null);
  const meanDelta = deltas.length ? deltas.reduce((a, b) => a + b, 0) / deltas.length : null;
  const better = deltas.filter((d) => d > 0.0001).length;
  const worse = deltas.filter((d) => d < -0.0001).length;
  const tied = deltas.length - better - worse;
  const tokenOverheads = viewRows.map((v) => num(v.row.token_overhead_pct)).filter((d): d is number => d !== null);
  const meanTokens = tokenOverheads.length ? tokenOverheads.reduce((a, b) => a + b, 0) / tokenOverheads.length : null;

  // Backend-supplied comparability warnings (always prominent) grouped by message.
  const warningMap = new Map<string, string[]>();
  for (const v of viewRows) {
    for (const w of v.row.comparability_warnings ?? []) {
      const list = warningMap.get(w) ?? [];
      list.push(`${v.label} (${v.row.budget_mode}, ${v.row.split})`);
      warningMap.set(w, list);
    }
  }
  const mixedRows = viewRows.filter((v) => v.mixedModel);
  const budgetsShown = Array.from(new Set(viewRows.map((v) => v.row.budget_mode)));
  const splitsShown = Array.from(new Set(viewRows.map((v) => v.row.split)));

  /* --------- custom run pairing --------- */
  const runInfos: RunInfo[] = useMemo(() => {
    const out: RunInfo[] = [];
    for (const raw of recList(data?.strategy_runs)) {
      const summary: Rec = isRec(raw.summary) ? raw.summary : raw;
      const runId = pickStr(raw, "run_id", "id");
      const strat = pickStr(raw, "strategy", "strategy_id");
      if (!runId || !strat) continue;
      const rate = pickNum(summary, "task_success_rate", "success_rate", "pass_rate") ?? pickNum(raw, "task_success_rate", "success_rate", "pass_rate");
      out.push({
        key: `${runId}::${strat}`,
        runId,
        strategy: strat,
        model: pickStr(raw, "model", "worker_model", "model_id"),
        orchestrator: pickStr(raw, "orchestrator_model", "planner_model"),
        budget: pickStr(raw, "budget_mode", "budget"),
        split: pickStr(raw, "split"),
        manifest: pickStr(raw, "manifest_hash", "manifest"),
        experiment: pickStr(raw, "experiment"),
        rate: rate === null ? null : ratesArePercent ? rate / 100 : rate,
        passed: pickNum(summary, "passed_cases", "passed"),
        evaluable: pickNum(summary, "evaluable_cases", "evaluable"),
        avgMs: pickNum(summary, "avg_duration_ms", "avg_latency_ms"),
        tokens: pickNum(summary, "total_tokens", "observed_tokens_subtotal"),
        perMin: pickNum(summary, "success_per_minute", "success_per_min"),
        ram: pickNum(summary, "peak_system_ram_mb", "peak_ram_mb"),
        vram: pickNum(summary, "peak_vram_mib"),
      });
    }
    return out;
  }, [data, ratesArePercent]);

  const infoA = runInfos.find((r) => r.key === runA) ?? null;
  const infoB = runInfos.find((r) => r.key === runB) ?? null;
  const pairWarnings: string[] = [];
  if (infoA && infoB) {
    if (infoA.key === infoB.key) pairWarnings.push("Both selections are the same run and strategy.");
    if (infoA.experiment && infoB.experiment && infoA.experiment !== infoB.experiment) {
      pairWarnings.push(`Different experiments (${infoA.experiment} vs ${infoB.experiment}): the tasks are not the same.`);
    }
    if (infoA.budget !== infoB.budget) {
      pairWarnings.push(
        `Budget modes differ (${infoA.budget ?? "not recorded"} vs ${infoB.budget ?? "not recorded"}): token and time ceilings are not equal, so success rates are not like-for-like.`
      );
    }
    if (infoA.split !== infoB.split) {
      pairWarnings.push(`Splits differ (${infoA.split ?? "not recorded"} vs ${infoB.split ?? "not recorded"}): they cover different task sets.`);
    }
    if (infoA.manifest && infoB.manifest && infoA.manifest !== infoB.manifest) {
      pairWarnings.push("Manifest hashes differ: the runs used different frozen task manifests.");
    }
    if (infoA.model !== infoB.model) {
      pairWarnings.push(`Worker models differ (${infoA.model ?? "unknown"} vs ${infoB.model ?? "unknown"}): this is a model comparison, not an orchestration effect.`);
    }
    const mixedA = infoA.orchestrator !== null && infoA.orchestrator !== infoA.model;
    const mixedB = infoB.orchestrator !== null && infoB.orchestrator !== infoB.model;
    if (mixedA || mixedB || infoA.orchestrator !== infoB.orchestrator) {
      pairWarnings.push(
        `Orchestrator / planner models differ or are mixed-model (A: ${infoA.orchestrator ?? "none"}, B: ${infoB.orchestrator ?? "none"}): any gain is not a same-model gain.`
      );
    }
  }

  const rateDisplay = (v: number | null) => fmtPct01(v, 1);

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h2 className="view-title">Model vs Orchestration</h2>
            <p className="view-sub">
              Paired comparison of the same model run as <span className="mono">single_agent</span> versus Hivo-orchestrated on identical tasks. Compare only within a
              row: each row fixes model, budget mode and split.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={reload} disabled={loading}>
            Refresh
          </button>
        </div>
        <div className="filter-bar">
          <FilterSelect id="ob-model" label="Model" value={model} onChange={setModel} options={modelOptions} />
          <FilterSelect id="ob-strategy" label="Strategy" value={strategy} onChange={setStrategy} options={strategyOptions} />
          <FilterSelect id="ob-category" label="Task category" value={category} onChange={setCategory} options={categoryOptions} />
          <FilterSelect id="ob-budget" label="Budget mode" value={budget} onChange={setBudget} options={budgetOptions} />
          <FilterSelect id="ob-split" label="Split" value={split} onChange={setSplit} options={splitOptions} />
        </div>
      </div>

      <LoadState loading={loading && !data} error={error} what="orchestration comparison" onRetry={reload} />

      {warningMap.size > 0 && (
        <Banner tone="warn" title={`Comparability warning — ${warningMap.size} issue${warningMap.size === 1 ? "" : "s"}: these comparisons may not be like-for-like`}>
          <ul className="banner-list">
            {Array.from(warningMap.entries()).map(([w, labels]) => (
              <li key={w}>
                {w} <span className="banner-where">({labels.slice(0, 3).join("; ")}{labels.length > 3 ? `; +${labels.length - 3} more` : ""})</span>
              </li>
            ))}
          </ul>
        </Banner>
      )}
      {mixedRows.length > 0 && (
        <Banner tone="warn" title="Mixed-model orchestration in the current selection">
          {mixedRows.length} row{mixedRows.length === 1 ? "" : "s"} use a planner/orchestrator model different from the worker (
          {Array.from(new Set(mixedRows.map((v) => v.label))).slice(0, 3).join(", ")}). That is a bundle of two models, never a same-model gain; swap time is part of its cost.
        </Banner>
      )}
      {(budgetsShown.length > 1 || splitsShown.length > 1) && (
        <Banner tone="info" title="The visible rows mix budget modes or splits">
          Rows differ in {[budgetsShown.length > 1 ? `budget mode (${budgetsShown.join(", ")})` : "", splitsShown.length > 1 ? `split (${splitsShown.join(", ")})` : ""].filter(Boolean).join(" and ")}. Compare only
          within a row, or filter to a single budget mode and split.
        </Banner>
      )}

      {data && (
        <div className="stat-grid">
          <Stat label="Comparison groups" value={viewRows.length} sub={`${rows.length} in total`} />
          <Stat
            label={categoryActive ? `Mean Δ · ${category}` : "Mean Δ (pp)"}
            value={fmtSigned(meanDelta, 1, " pp")}
            tone={meanDelta === null ? "neutral" : meanDelta > 0 ? "ok" : meanDelta < 0 ? "err" : "neutral"}
            sub="Hivo − single agent, unweighted"
          />
          <Stat label="Hivo better / worse / tied" value={`${better} / ${worse} / ${tied}`} sub="by absolute Δ" />
          <Stat label="Mean token overhead" value={categoryActive ? NA : fmtSigned(meanTokens, 1, "%")} sub={categoryActive ? "group-level only" : "Hivo vs single"} />
        </div>
      )}

      {data && viewRows.length === 0 && !loading && (
        <div className="empty-state">
          {rows.length === 0
            ? "No paired single-agent / Hivo-orchestrated runs have been recorded yet. Run the coding_benchmark experiment with both strategies."
            : "No comparison group matches the current filters."}
        </div>
      )}

      {viewRows.length > 0 && (
        <div className="charts-grid wide">
          <div className="chart-card">
            <h3>Verified success rate{categoryActive ? ` · ${category}` : ""}</h3>
            <DualBars
              ariaLabel="Success rate, single agent versus Hivo-orchestrated"
              aLabel="single agent"
              bLabel="Hivo-orchestrated"
              max={1}
              rows={viewRows.map((v) => ({
                id: v.key,
                label: v.label,
                sub: v.sub,
                a: v.single,
                b: v.hivo,
                aDisplay: rateDisplay(v.single),
                bDisplay: rateDisplay(v.hivo),
                note: v.deltaPp === null ? undefined : `Δ ${fmtSigned(v.deltaPp, 1, " pp")}${v.relPct !== null ? ` (${fmtSigned(v.relPct, 0, "% rel.")})` : ""}`,
                noteTone: v.deltaPp === null ? "neutral" : v.deltaPp > 0 ? "ok" : v.deltaPp < 0 ? "err" : "neutral",
              }))}
            />
          </div>
          <div className="chart-card">
            <h3>Absolute Δ (percentage points)</h3>
            <DivergingBars
              ariaLabel="Absolute difference in success rate in percentage points"
              rows={viewRows.map((v) => ({
                id: v.key,
                label: v.label,
                sub: v.sub,
                values: [{ id: "delta", value: v.deltaPp, display: fmtSigned(v.deltaPp, 1, " pp") }],
              }))}
            />
          </div>
          {!categoryActive && (
            <>
              <div className="chart-card">
                <h3>Overhead of orchestration (%)</h3>
                <DivergingBars
                  ariaLabel="Latency and token overhead of Hivo versus single agent"
                  positiveIsGood={false}
                  seriesLegend={[
                    { id: "lat", label: "latency", color: "#2b5f8a" },
                    { id: "tok", label: "tokens", color: "#a8567a" },
                  ]}
                  rows={viewRows.map((v) => ({
                    id: v.key,
                    label: v.label,
                    sub: v.sub,
                    values: [
                      { id: "lat", value: num(v.row.latency_overhead_pct), display: `lat ${fmtSigned(num(v.row.latency_overhead_pct), 1, "%")}`, color: "#2b5f8a" },
                      { id: "tok", value: num(v.row.token_overhead_pct), display: `tok ${fmtSigned(num(v.row.token_overhead_pct), 1, "%")}`, color: "#a8567a" },
                    ],
                  }))}
                />
              </div>
              <div className="chart-card">
                <h3>Verified successes per minute</h3>
                <DualBars
                  ariaLabel="Verified successes per minute of measured execution time"
                  aLabel="single agent"
                  bLabel="Hivo-orchestrated"
                  rows={viewRows.map((v) => ({
                    id: v.key,
                    label: v.label,
                    sub: v.sub,
                    a: num(v.row.single_success_per_min),
                    b: num(v.row.hivo_success_per_min),
                    aDisplay: fmtFixed(num(v.row.single_success_per_min), 2),
                    bDisplay: fmtFixed(num(v.row.hivo_success_per_min), 2),
                  }))}
                />
              </div>
            </>
          )}
        </div>
      )}

      {viewRows.length > 0 && (
        <div className="card">
          <h3 className="section-title">Comparison table</h3>
          {categoryActive && (
            <div className="brand-sub" style={{ marginBottom: 8 }}>
              Category filter active: success rates and Δ show <strong>{category}</strong> only. Latency, token, successes-per-minute and RAM/VRAM are group-level
              measurements and are not available per category, so they are hidden.
            </div>
          )}
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Budget</th>
                  <th>Split</th>
                  <th>Single agent</th>
                  <th>Hivo</th>
                  <th>Δ pp</th>
                  <th>Δ relative</th>
                  {!categoryActive && (
                    <>
                      <th>Latency (single → Hivo)</th>
                      <th>Tokens (single → Hivo)</th>
                      <th>Successes / min</th>
                      <th>Peak RAM</th>
                      <th>Peak VRAM</th>
                    </>
                  )}
                  <th>Runs</th>
                  <th>Warn</th>
                </tr>
              </thead>
              <tbody>
                {viewRows.map((v) => {
                  const r = v.row;
                  const lat = num(r.latency_overhead_pct);
                  const tok = num(r.token_overhead_pct);
                  return (
                    <tr key={v.key}>
                      <td className="mono nowrap">
                        <strong>{r.model}</strong>
                        {v.mixedModel && (
                          <div>
                            <Badge tone="warn" title="Planner differs from worker: a mixed-model bundle, never a same-model gain">
                              mixed-model
                            </Badge>
                            <div className="cell-sub">planner {r.orchestrator_model}</div>
                          </div>
                        )}
                      </td>
                      <td className="mono nowrap">{r.budget_mode}</td>
                      <td className="mono nowrap">{r.split === "all" ? "all splits" : r.split}</td>
                      <td className="mono nowrap">
                        {fmtPct01(v.single, 1)}
                        <div className="cell-sub">{r.single_strategy}</div>
                      </td>
                      <td className="mono nowrap">
                        {fmtPct01(v.hivo, 1)}
                        <div className="cell-sub">{r.hivo_strategy}</div>
                      </td>
                      <td className={`mono nowrap ${v.deltaPp === null ? "" : v.deltaPp > 0 ? "ok-text" : v.deltaPp < 0 ? "err-text" : ""}`}>
                        <strong>{fmtSigned(v.deltaPp, 1)}</strong>
                      </td>
                      <td className="mono nowrap">{fmtSigned(v.relPct, 0, "%")}</td>
                      {!categoryActive && (
                        <>
                          <td className="mono nowrap">
                            {fmtMs(num(r.single_avg_duration_ms))} → {fmtMs(num(r.hivo_avg_duration_ms))}
                            <div className={`cell-sub ${overheadTone(lat)}-text`}>{fmtSigned(lat, 1, "%")} overhead</div>
                          </td>
                          <td className="mono nowrap">
                            {fmtInt(num(r.single_total_tokens))} → {fmtInt(num(r.hivo_total_tokens))}
                            <div className={`cell-sub ${overheadTone(tok)}-text`}>{fmtSigned(tok, 1, "%")} overhead</div>
                          </td>
                          <td className="mono nowrap">
                            {fmtFixed(num(r.single_success_per_min), 2)} → {fmtFixed(num(r.hivo_success_per_min), 2)}
                          </td>
                          <td className="mono nowrap">{fmtMB(num(r.peak_ram_mb))}</td>
                          <td className="mono nowrap">{fmtMiB(num(r.peak_vram_mib))}</td>
                        </>
                      )}
                      <td>
                        <div className="action-row">
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={!r.single_run_id}
                            title={r.single_run_id ? `Open ${r.single_run_id} in Strategy Compare` : "No single-agent run recorded"}
                            onClick={() => r.single_run_id && onOpenRun(r.single_run_id)}
                          >
                            Single {shortId(r.single_run_id, 6)}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={!r.hivo_run_id}
                            title={r.hivo_run_id ? `Open ${r.hivo_run_id} in Strategy Compare` : "No Hivo run recorded"}
                            onClick={() => r.hivo_run_id && onOpenRun(r.hivo_run_id)}
                          >
                            Hivo {shortId(r.hivo_run_id, 6)}
                          </button>
                        </div>
                      </td>
                      <td>
                        {(r.comparability_warnings ?? []).length > 0 ? (
                          <Badge tone="warn" title={(r.comparability_warnings ?? []).join("\n")}>
                            ⚠ {(r.comparability_warnings ?? []).length}
                          </Badge>
                        ) : (
                          NA
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {viewRows.length > 0 && !categoryActive && viewRows.some((v) => Object.keys(v.row.category_breakdown ?? {}).length > 0) && (
        <div className="card">
          <h3 className="section-title">Category breakdown (single → Hivo)</h3>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Group</th>
                  {categoryOptions
                    .filter((o) => o.value !== "all")
                    .map((o) => (
                      <th key={o.value}>{o.label}</th>
                    ))}
                </tr>
              </thead>
              <tbody>
                {viewRows.map((v) => (
                  <tr key={v.key}>
                    <td className="mono">
                      <strong>{v.label}</strong>
                      <div className="cell-sub">{v.sub}</div>
                    </td>
                    {categoryOptions
                      .filter((o) => o.value !== "all")
                      .map((o) => {
                        const cb = v.row.category_breakdown?.[o.value];
                        if (!cb) return <td key={o.value}>{NA}</td>;
                        const d = num(cb.delta_pp);
                        return (
                          <td key={o.value} className="mono">
                            {fmtPct01(frac(cb.single_rate), 0)} → {fmtPct01(frac(cb.hivo_rate), 0)}
                            <div className={`cell-sub ${d === null ? "" : d > 0 ? "ok-text" : d < 0 ? "err-text" : ""}`}>{fmtSigned(d, 1, " pp")}</div>
                          </td>
                        );
                      })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {runInfos.length > 1 && (
        <div className="card">
          <h3 className="section-title">Compare two specific runs</h3>
          <p className="view-sub">
            Pick any two recorded strategy runs. The page warns whenever their budgets, splits, manifests, models or orchestrators differ.
          </p>
          <div className="filter-bar">
            <div className="field filter-field grow">
              <label htmlFor="pair-a">Run A (baseline)</label>
              <select id="pair-a" value={runA} onChange={(e) => setRunA(e.target.value)}>
                <option value="">Select a run…</option>
                {runInfos.map((r) => (
                  <option key={r.key} value={r.key}>
                    {shortId(r.runId, 8)} · {r.strategy} · {r.model ?? "model ?"} · {r.budget ?? "budget ?"} · {r.split ?? "split ?"}
                  </option>
                ))}
              </select>
            </div>
            <div className="field filter-field grow">
              <label htmlFor="pair-b">Run B (treatment)</label>
              <select id="pair-b" value={runB} onChange={(e) => setRunB(e.target.value)}>
                <option value="">Select a run…</option>
                {runInfos.map((r) => (
                  <option key={r.key} value={r.key}>
                    {shortId(r.runId, 8)} · {r.strategy} · {r.model ?? "model ?"} · {r.budget ?? "budget ?"} · {r.split ?? "split ?"}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {pairWarnings.length > 0 && (
            <Banner tone="warn" title="These two runs are not directly comparable">
              <ul className="banner-list">
                {pairWarnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </Banner>
          )}
          {infoA && infoB && pairWarnings.length === 0 && (
            <Banner tone="info" title="Same model, budget mode, split and manifest">
              The two selections are metadata-compatible. Check coverage (evaluable cases) before reading the difference.
            </Banner>
          )}
          {infoA && infoB && (
            <div className="table-scroll" style={{ marginTop: 10 }}>
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>A · {infoA.strategy}</th>
                    <th>B · {infoB.strategy}</th>
                    <th>B vs A</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Verified success rate</td>
                    <td className="mono">{fmtPct01(infoA.rate, 1)}</td>
                    <td className="mono">{fmtPct01(infoB.rate, 1)}</td>
                    <td className="mono">{infoA.rate !== null && infoB.rate !== null ? fmtSigned((infoB.rate - infoA.rate) * 100, 1, " pp") : NA}</td>
                  </tr>
                  <tr>
                    <td>Passed / evaluable</td>
                    <td className="mono">{infoA.passed !== null || infoA.evaluable !== null ? `${fmtInt(infoA.passed)} / ${fmtInt(infoA.evaluable)}` : NA}</td>
                    <td className="mono">{infoB.passed !== null || infoB.evaluable !== null ? `${fmtInt(infoB.passed)} / ${fmtInt(infoB.evaluable)}` : NA}</td>
                    <td className="mono">{NA}</td>
                  </tr>
                  <tr>
                    <td>Average latency</td>
                    <td className="mono">{fmtMs(infoA.avgMs)}</td>
                    <td className="mono">{fmtMs(infoB.avgMs)}</td>
                    <td className="mono">{infoA.avgMs && infoB.avgMs !== null ? fmtSigned(((infoB.avgMs - infoA.avgMs) / infoA.avgMs) * 100, 1, "%") : NA}</td>
                  </tr>
                  <tr>
                    <td>Total tokens</td>
                    <td className="mono">{fmtInt(infoA.tokens)}</td>
                    <td className="mono">{fmtInt(infoB.tokens)}</td>
                    <td className="mono">{infoA.tokens && infoB.tokens !== null ? fmtSigned(((infoB.tokens - infoA.tokens) / infoA.tokens) * 100, 1, "%") : NA}</td>
                  </tr>
                  <tr>
                    <td>Verified successes / min</td>
                    <td className="mono">{fmtFixed(infoA.perMin, 2)}</td>
                    <td className="mono">{fmtFixed(infoB.perMin, 2)}</td>
                    <td className="mono">{infoA.perMin !== null && infoB.perMin !== null ? fmtSigned(infoB.perMin - infoA.perMin, 2) : NA}</td>
                  </tr>
                  <tr>
                    <td>Peak RAM / VRAM</td>
                    <td className="mono">
                      {fmtMB(infoA.ram)} / {fmtMiB(infoA.vram)}
                    </td>
                    <td className="mono">
                      {fmtMB(infoB.ram)} / {fmtMiB(infoB.vram)}
                    </td>
                    <td className="mono">{NA}</td>
                  </tr>
                </tbody>
              </table>
              <div className="action-row" style={{ marginTop: 8 }}>
                <button type="button" className="btn btn-sm" onClick={() => onOpenRun(infoA.runId)}>
                  Open run A in Strategy Compare
                </button>
                <button type="button" className="btn btn-sm" onClick={() => onOpenRun(infoB.runId)}>
                  Open run B in Strategy Compare
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
