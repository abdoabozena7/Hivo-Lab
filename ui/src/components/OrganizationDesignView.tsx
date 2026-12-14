import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OrgBenchmarkComparison, OrgPairSummary, OrgPlanningRun, OrgTaskArm, OrgTaskOrganization, OrganizationDesignResponse } from "../types";
import {
  NA,
  fmtFixed,
  fmtInt,
  fmtMs,
  fmtPct01,
  fmtSigned,
  isRec,
  num,
  pickNum,
  prettyKey,
  shortId,
  str,
  strList,
  useApi,
  useElementWidth,
  type Rec,
} from "../utils";
import { Badge, Banner, FilterSelect, GenericKV, KV, LazyDetails, LoadState, Segmented, Stat } from "./common";
import { DivergingBars, HBars, type HBarRow } from "./charts";
import { ArmDot, DirectBadge, ExploratoryBadge, OrgGraphPanel, OrgLegend, OutcomeBadge } from "./OrgGraphPanel";
import { OrgInspector } from "./OrgInspector";
import {
  armInfo,
  armInfoOf,
  armInfoOfRow,
  armKey,
  buildGraphModel,
  caseIdFromPairKey,
  defaultNodeId,
  emptyGraph,
  modelLabel,
  pairArms,
  rateScale,
  restructureState,
  seedFromPairKey,
  toFrac,
  uniqueSeeds,
  type ArmInfo,
  type PairedOutcome,
} from "./orgModel";

interface Props {
  onOpenCaseTrace: (runId: string, caseId: string, strategy?: string | null, trial?: number | null) => void;
  onOpenRun: (runId: string) => void;
}

type Side = "left" | "right";
interface ArmPref {
  key: string;
  strategy: string;
  runId?: string;
  /** E and E′ share a strategy id: a fallback by strategy must not silently swap one for the other. */
  exploratory?: boolean;
}

/** Selection survives leaving for the raw trace and coming back (the tab unmounts while away). */
const memory: { category: string; split: string; caseId: string | null; left: ArmPref | null; right: ArmPref | null; side: Side; nodeId: string | null } = {
  category: "all",
  split: "all",
  caseId: null,
  left: null,
  right: null,
  side: "right",
  nodeId: null,
};

const FLOORS = { syntax: 0.9, executable: 0.8, semantic: 0.7, over: 0.2, coverage: 0.8 };
/** The protocol freezes seeds 42, 43 and 44 for the held-out end-to-end block and its sensitivity / probe comparisons. */
const PREREGISTERED_E2E_SEEDS = [42, 43, 44];
/** Planning-only qualification and the Gate 1 harness panel are frozen at seeds 42 and 43. */
const PREREGISTERED_PLANNING_SEEDS = [42, 43];
/** Display order for task categories; the API's names vary (`ambiguous_debug` / `ambiguous_debugging`), so match by prefix. */
const CATEGORY_ORDER = ["atomic", "multi_file", "ambig", "public_green", "interface", "regression", "integration"];

function categoryRank(category: string): number {
  const i = CATEGORY_ORDER.findIndex((p) => category.toLowerCase().startsWith(p));
  return i < 0 ? CATEGORY_ORDER.length : i;
}

/** Pre-selects a case and arm so the view opens on it (used when jumping in from the raw trace). */
export function focusOrgDesignCase(target: { runId: string | null; caseId: string; strategy: string }): void {
  const pref: ArmPref = { key: target.runId ? `${target.runId}::${target.strategy}` : target.strategy, strategy: target.strategy, runId: target.runId ?? undefined };
  memory.category = "all";
  memory.split = "all";
  memory.caseId = target.caseId;
  memory.nodeId = null;
  if (armInfo(target.strategy).baseline) {
    memory.left = pref;
    memory.side = "left";
  } else {
    memory.right = pref;
    memory.side = "right";
  }
}

function unique<T>(items: T[]): T[] {
  return Array.from(new Set(items));
}

function scrollToId(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  el.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
}

function deltaTone(v: number | null): string {
  if (v === null || Math.abs(v) < 0.05) return "";
  return v > 0 ? "ok-text" : "err-text";
}

/** `gpt-oss:20b` → `20b`; keeps per-model tags short where several model blocks share a letter. */
function shortModel(model: string): string {
  return model.split(/[:\s]/).filter(Boolean).pop() ?? model;
}

/* ------------------------------------------------------------------ */
/* Section 1: five-arm comparison                                      */
/* ------------------------------------------------------------------ */

/** Direct-choice counts with explicit denominators: ADMITTED plans first, planned cells second. */
interface DirectCounts {
  admitted: number;
  directAdmitted: number;
  planned: number;
  /** Share of admitted plans that chose direct; `null` when nothing was admitted (never a 0%). */
  rate: number | null;
}

function directCounts(r: OrgBenchmarkComparison, direct: number | null): DirectCounts {
  const admitted = r.admitted ?? (direct !== null ? r.evaluable : 0);
  const directAdmitted = r.direct_admitted ?? (admitted > 0 && direct !== null ? Math.round(direct * admitted) : 0);
  return { admitted, directAdmitted, planned: r.planned, rate: admitted > 0 ? (direct ?? directAdmitted / admitted) : null };
}

function directFraction(dc: DirectCounts): string {
  return dc.admitted > 0 ? `${dc.directAdmitted}/${dc.admitted} admitted · ${dc.directAdmitted}/${dc.planned} planned` : `0/${dc.planned} admitted`;
}

interface ArmRow {
  key: string;
  r: OrgBenchmarkComparison;
  info: ArmInfo;
  pass: number | null;
  direct: number | null;
  plannedYield: number | null;
  dc: DirectCounts;
}

function ArmPassChart({ rows }: { rows: ArmRow[] }) {
  const [wrapRef, width] = useElementWidth<HTMLDivElement>(560);
  const height = 252;
  const m = { l: 40, r: 12, t: 26, b: 48 };
  const plotW = Math.max(width - m.l - m.r, 60);
  const plotH = height - m.t - m.b;
  const band = plotW / Math.max(rows.length, 1);
  const barW = Math.max(14, Math.min(56, band * 0.62));
  const y = (v: number) => m.t + plotH * (1 - Math.min(1, Math.max(0, v)));
  const baselines = rows.filter((r) => !r.info.mixed && (r.info.letter === "A" || r.info.letter === "B") && r.pass !== null);

  return (
    <div className="chart-box" ref={wrapRef}>
      <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Verified pass rate by arm">
        <title>Verified pass rate by arm</title>
        <defs>
          <pattern id="org-hatch" patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="#f6f7f5" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="#b9c1ba" strokeWidth="2" />
          </pattern>
        </defs>
        <rect x={m.l} y={m.t} width={plotW} height={plotH} fill="#fbfcfb" stroke="#e4e8e3" />
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line x1={m.l} x2={m.l + plotW} y1={y(t)} y2={y(t)} stroke="#e4e8e3" strokeWidth={1} />
            <text x={m.l - 6} y={y(t) + 3.5} fontSize={10} fontFamily="monospace" fill="#525e55" textAnchor="end">
              {Math.round(t * 100)}%
            </text>
          </g>
        ))}
        {baselines.map((b) => (
          <line key={b.key} x1={m.l} x2={m.l + plotW} y1={y(b.pass ?? 0)} y2={y(b.pass ?? 0)} stroke={b.info.color} strokeWidth={1.4} strokeDasharray="5 4" />
        ))}
        {rows.map((row, i) => {
          const cx = m.l + band * i + band / 2;
          const x = cx - barW / 2;
          const evaluable = row.r.evaluable;
          const tip = `${row.info.letter} · ${row.info.displayArm} · ${row.r.model}\nverified pass ${fmtPct01(row.pass, 1)} (${row.r.passed}/${evaluable} evaluable, ${row.r.planned} planned)`;
          return (
            <g key={row.key}>
              <title>{tip}</title>
              {row.pass === null ? (
                <>
                  <rect x={x} y={y(0) - 18} width={barW} height={18} fill="url(#org-hatch)" stroke="#a3ada5" strokeDasharray="3 3" />
                  <text x={cx} y={y(0) - 24} fontSize={11} fontFamily="monospace" fill="#6b756d" textAnchor="middle">
                    n/a
                  </text>
                </>
              ) : (
                <>
                  <rect
                    x={x}
                    y={y(row.pass)}
                    width={barW}
                    height={Math.max(plotH * row.pass, 1)}
                    rx={3}
                    fill={row.info.color}
                    stroke={row.info.mixed ? "#7a4300" : "none"}
                    strokeDasharray={row.info.mixed ? "4 3" : undefined}
                  />
                  <text x={cx} y={y(row.pass) - 6} fontSize={11.5} fontWeight={700} fontFamily="monospace" fill="#161b17" textAnchor="middle">
                    {fmtPct01(row.pass, 0)}
                  </text>
                </>
              )}
              <text x={cx} y={m.t + plotH + 16} fontSize={12.5} fontWeight={800} fontFamily="monospace" fill={row.info.color} textAnchor="middle">
                {row.info.letter}
              </text>
              <text x={cx} y={m.t + plotH + 30} fontSize={10} fontFamily="monospace" fill="#525e55" textAnchor="middle">
                {row.r.passed}/{evaluable}
              </text>
              <text x={cx} y={m.t + plotH + 42} fontSize={9.5} fontFamily="monospace" fill="#8a948c" textAnchor="middle">
                of {row.r.planned}
              </text>
            </g>
          );
        })}
      </svg>
      <div className="legend-row" aria-label="Arm colours">
        {baselines.map((b) => (
          <span key={`base-${b.key}`} className="legend-item">
            <span className="legend-swatch dashed" style={{ borderColor: b.info.color }} />
            {b.info.letter} baseline {fmtPct01(b.pass, 0)}
          </span>
        ))}
        {rows.map((r) => (
          <span key={r.key} className="legend-item">
            <span className="legend-swatch" style={{ background: r.info.color }} />
            {r.info.letter} {r.info.displayArm}
            {r.info.mixed ? " (mixed probe)" : ""}
          </span>
        ))}
      </div>
    </div>
  );
}

function TransitionBar({ segs, label }: { segs: { key: string; label: string; value: number; cls: string }[]; label: string }) {
  const total = segs.reduce((a, s) => a + s.value, 0);
  if (total <= 0) return <div className="cell-sub">No matched pairs.</div>;
  return (
    <div className="org-tbar" role="img" aria-label={`${label}: ${segs.map((s) => `${s.label} ${s.value}`).join(", ")}`}>
      {segs
        .filter((s) => s.value > 0)
        .map((s) => (
          <span key={s.key} className={`org-tseg ${s.cls}`} style={{ flexGrow: s.value }} title={`${s.label}: ${s.value}`}>
            {s.value}
          </span>
        ))}
    </div>
  );
}

function TaskBadgeList({
  ids,
  tone,
  known,
  onPick,
}: {
  ids: string[];
  tone: "ok" | "err";
  known: Set<string>;
  onPick: (caseId: string) => void;
}) {
  if (ids.length === 0) return <span className="cell-sub">none</span>;
  return (
    <span className="org-task-badges">
      {ids.map((id) => {
        const caseId = caseIdFromPairKey(id);
        const clickable = known.has(caseId);
        return clickable ? (
          <button key={id} type="button" className={`badge badge-${tone} org-badge-btn`} onClick={() => onPick(caseId)} title={`Open ${caseId} in the graph inspector`}>
            {tone === "ok" ? "↑" : "↓"} {id}
          </button>
        ) : (
          <span key={id} className={`badge badge-${tone}`} title="No organization trace for this task">
            {tone === "ok" ? "↑" : "↓"} {id}
          </span>
        );
      })}
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* H7: mixed-model probe vs same-model D                               */
/* ------------------------------------------------------------------ */

interface PairView {
  /** Where the numbers come from: the API's `vs_high` summary, or a derivation from the per-task arms. */
  source: "api" | "derived";
  matched: number;
  planned: number;
  coverage: number | null;
  basePassed: number | null;
  armPassed: number | null;
  basePassRate: number | null;
  armPassRate: number | null;
  deltaPp: number | null;
  boundsPp: number[] | null;
  bothPass: number;
  bothFail: number;
  rescued: string[];
  regressed: string[];
  missing: string[];
}

interface MixedItem {
  m: ArmRow;
  /** Same-model D row; `null` when the comparator is not in this view (the API's `vs_high` can still describe it). */
  same: { r: OrgBenchmarkComparison; info: ArmInfo } | null;
  view: PairView | null;
  derived: PairedOutcome | null;
  /** The mixed arm's per-task cells (used for the facts behind the verdict, never for the pass counts when the API supplies them). */
  cells: OrgTaskArm[];
  modelLabel: string;
}

function asFraction(v: number | null | undefined): number | null {
  return typeof v === "number" && Number.isFinite(v) ? (v > 1.0000001 ? v / 100 : v) : null;
}

function pairViewFromApi(p: OrgPairSummary): PairView {
  const base = asFraction(p.base_pass_rate);
  const arm = asFraction(p.arm_pass_rate);
  const n = p.matched_pairs;
  return {
    source: "api",
    matched: n,
    planned: p.planned_pairs,
    coverage: asFraction(p.matched_coverage),
    basePassed: base !== null && n > 0 ? Math.round(base * n) : null,
    armPassed: arm !== null && n > 0 ? Math.round(arm * n) : null,
    basePassRate: base,
    armPassRate: arm,
    deltaPp: num(p.delta_pp),
    boundsPp: Array.isArray(p.planned_delta_bounds_pp) ? p.planned_delta_bounds_pp : null,
    bothPass: p.both_pass,
    bothFail: p.both_fail,
    rescued: p.rescued_cases ?? [],
    regressed: p.regressed_cases ?? [],
    missing: p.missing_cases ?? [],
  };
}

function pairViewFromDerived(po: PairedOutcome, planned: number): PairView {
  const n = po.pairs;
  return {
    source: "derived",
    matched: n,
    planned,
    coverage: planned > 0 ? n / planned : null,
    basePassed: n > 0 ? po.aPassed : null,
    armPassed: n > 0 ? po.bPassed : null,
    basePassRate: n > 0 ? po.aPassed / n : null,
    armPassRate: n > 0 ? po.bPassed / n : null,
    deltaPp: po.deltaPp,
    boundsPp: null,
    bothPass: po.bothPass,
    bothFail: po.bothFail,
    rescued: po.rescued,
    regressed: po.regressed,
    missing: [],
  };
}

/** Verified successes per minute over a matched workload; only when EVERY matched cell has a measured duration. */
function perMinute(passed: number | null, totalMs: number | null, timed: number, pairs: number): number | null {
  return passed !== null && totalMs !== null && totalMs > 0 && timed === pairs ? passed / (totalMs / 60000) : null;
}

function rateText(passed: number | null, n: number): string {
  return passed === null || n <= 0 ? NA : `${passed}/${n} (${fmtPct01(passed / n, 0)})`;
}

function MixedProbeItem({ it, knownCases, onPickTask }: { it: MixedItem; knownCases: Set<string>; onPickTask: (caseId: string) => void }) {
  const { m, same, view, derived, cells } = it;
  if (!view) return null;
  const swapNull = num(m.r.model_switch_overhead_ms) === null;
  const bothZero = view.matched > 0 && view.basePassRate === 0 && view.armPassRate === 0;
  const notMet = bothZero || swapNull;
  const traceOf = (pick: (c: OrgTaskArm) => string | null | undefined) => cells.map(pick).find((v): v is string => Boolean(v));
  const designer = traceOf((c) => c.organization_trace?.designer_model) ?? "the designer";
  const worker = traceOf((c) => c.organization_trace?.worker_model) ?? "the worker";
  const noWorker = cells.filter((c) => c.nodes_count === 0).length;
  const timedOut = cells.filter((c) => (c.organization_trace?.rejected_organizations ?? []).some((rj) => (rj.error_codes ?? []).some((code) => /timeout/i.test(code)))).length;
  const evictions = cells.flatMap((c) => c.organization_trace?.model_switches ?? []).map((s) => num(s.eviction_duration_ms)).filter((v): v is number => v !== null);
  const evictionTotal = evictions.reduce((a, b) => a + b, 0);
  // Both throughputs are exactly 0 when neither arm passed anything; otherwise derive them from the matched cells' wall time.
  const dPerMin = bothZero ? 0 : derived ? perMinute(derived.aPassed, derived.aTotalMs, derived.aTimed, derived.pairs) : null;
  const mPerMin = bothZero ? 0 : derived ? perMinute(derived.bPassed, derived.bTotalMs, derived.bTimed, derived.pairs) : null;
  const dMeanMs = derived && derived.aTimed > 0 && derived.aTotalMs !== null ? derived.aTotalMs / derived.aTimed : null;
  const mMeanMs = derived && derived.bTimed > 0 && derived.bTotalMs !== null ? derived.bTotalMs / derived.bTimed : null;
  // Achieved throughput over the recorded attempt wall times; null when some matched cell has no measured duration.
  const achievedThroughput =
    dPerMin === null || mPerMin === null ? null : dPerMin === 0 && mPerMin === 0 ? "0 vs 0" : `mixed ${fmtFixed(mPerMin, 2)} vs D ${fmtFixed(dPerMin, 2)}`;

  return (
    <div className="org-trans-card org-h7-card">
      <div className="org-trans-head">
        <ArmDot info={m.info} />
        <strong className="mono-wrap">{m.info.displayArm}</strong>
        <Badge tone="warn">mixed probe</Badge>
      </div>
      <div className="cell-sub mono-wrap">{it.modelLabel}</div>
      <div className="cell-sub">
        vs same-model D
        {same ? (
          <>
            {" "}
            · <span className="mono">{same.info.displayArm}</span> · {same.r.model} · run {shortId(same.r.run_id, 8)}
          </>
        ) : (
          " (comparator row is not in this view)"
        )}
      </div>
      {view.matched === 0 ? (
        <div className="cell-sub warn">No task is evaluable in both arms, so no paired effect can be computed (null, not zero).</div>
      ) : (
        <>
          <div className="kv-grid">
            <KV label="Matched pairs" value={`${view.matched} / ${view.planned} planned`} title={view.coverage !== null ? `${fmtPct01(view.coverage, 0)} matched coverage` : undefined} />
            <KV label="Same-model D" value={rateText(view.basePassed, view.matched)} />
            <KV label="Mixed" value={rateText(view.armPassed, view.matched)} />
            <KV label="Δ mixed − D (pp)" value={<span className={deltaTone(view.deltaPp)}>{fmtSigned(view.deltaPp, 1)}</span>} title="Protocol noninferiority margin: −5 percentage points" />
            {view.boundsPp && view.boundsPp.length === 2 && (
              <KV
                label="Planned-pair bounds (pp)"
                value={`${fmtSigned(view.boundsPp[0], 1)} … ${fmtSigned(view.boundsPp[1], 1)}`}
                title="Δ if every missing planned pair were scored against (lower) or for (upper) the mixed arm"
              />
            )}
            <KV
              label="Verified successes / min"
              value={`D ${dPerMin === null ? NA : fmtFixed(dPerMin, 2)} · mixed ${mPerMin === null ? NA : fmtFixed(mPerMin, 2)}`}
              title="Successes over the matched workload's total wall time, failures and timeouts included"
            />
            <KV label="Mean time, matched tasks" value={`D ${fmtMs(dMeanMs)} · mixed ${fmtMs(mMeanMs)}`} />
            <KV label="Swap overhead" value={swapNull ? NA : fmtMs(num(m.r.model_switch_overhead_ms))} title="— = the 20B↔7B weight load / round trip was not measured (null), never zero" />
          </div>
          <TransitionBar
            label="Mixed versus same-model D"
            segs={[
              { key: "pp", label: "both pass", value: view.bothPass, cls: "pp" },
              { key: "rescued", label: "rescued F→P", value: view.rescued.length, cls: "rescued" },
              { key: "regressed", label: "regressed P→F", value: view.regressed.length, cls: "regressed" },
              { key: "ff", label: "both fail", value: view.bothFail, cls: "ff" },
            ]}
          />
          <div className="org-trans-lists">
            <TaskBadgeList ids={view.rescued} tone="ok" known={knownCases} onPick={onPickTask} />
            <TaskBadgeList ids={view.regressed} tone="err" known={knownCases} onPick={onPickTask} />
          </div>
          {view.missing.length > 0 && <div className="cell-sub">Missing planned pairs retained as null: {view.missing.join(", ")}</div>}
        </>
      )}
      {notMet && (
        <Banner tone="warn" title="H7 not met: the conjunctive test cannot pass on these data">
          <ul className="banner-list">
            {bothZero && (
              <li>
                Both arms passed {view.armPassed}/{view.matched} (0%), so verified successes per minute are 0 for each and mixed − 1.10 × D is 0, not positive. A 0 pp difference between two arms that never succeeded is not evidence that the
                worker is equivalent.
              </li>
            )}
            {swapNull && (
              <li>
                {achievedThroughput !== null
                  ? `Achieved throughput over the recorded attempt wall times (including evictions and timeouts) was ${achievedThroughput} verified successes/min; swap overhead remains null because`
                  : "Achieved throughput could not be computed because not every matched attempt has a measured wall time; swap overhead remains null because"}{" "}
                the {designer} load duration, {designer} → {worker} return switch, and throughput of a run that actually reaches {worker} workers were not measured.
              </li>
            )}
            {noWorker > 0 && (
              <li>
                {noWorker}/{cells.length} mixed cells executed no worker node
                {timedOut > 0 ? `: the ${designer} designer timed out (a timeout code on ${timedOut} cell${timedOut === 1 ? "" : "s"}) before any ${worker} worker call.` : " because the designer's proposal was rejected."}
                {evictions.length > 0 ? ` ${evictions.length} eviction${evictions.length === 1 ? " was" : "s were"} measured (${fmtMs(evictionTotal)} in total), but no model load or round trip.` : ""}
              </li>
            )}
          </ul>
        </Banner>
      )}
      <div className="cell-sub">Paired summary: {view.source === "api" ? "API vs_high (same-model D as the comparator)" : "derived in the browser from the per-task arms (no vs_high in the response)"}.</div>
    </div>
  );
}

function MixedProbeCard({ items, knownCases, onPickTask }: { items: MixedItem[]; knownCases: Set<string>; onPickTask: (caseId: string) => void }) {
  return (
    <div className="card" id="org-h7">
      <h3 className="section-title">Mixed-model probe vs same-model D (H7)</h3>
      <p className="view-sub" style={{ marginBottom: 10 }}>
        H7 pairs the mixed bundle (designer and workers on different models) with same-model D on identical tasks and needs <strong>both</strong> noninferiority within 5 pp <strong>and</strong> more than 10% higher verified
        successes per minute, counting every swap and failed attempt. The paired summary is descriptive, not the H7 test, which also needs task-clustered intervals.
      </p>
      <div className="org-trans-grid">
        {items.map((it) => (
          <MixedProbeItem key={it.m.key} it={it} knownCases={knownCases} onPickTask={onPickTask} />
        ))}
      </div>
    </div>
  );
}

function ArmComparisonSection({
  rows,
  tasks,
  knownCases,
  onPickTask,
  onOpenRun,
}: {
  rows: OrgBenchmarkComparison[];
  tasks: OrgTaskOrganization[];
  knownCases: Set<string>;
  onPickTask: (caseId: string) => void;
  onOpenRun: (runId: string) => void;
}) {
  const budgets = unique(rows.map((r) => r.budget_mode));
  const [budgetSel, setBudgetSel] = useState("");
  const [splitSel, setSplitSel] = useState("");
  const [blockSel, setBlockSel] = useState("");

  const budget = budgets.includes(budgetSel) ? budgetSel : budgets.includes("equal_budget") ? "equal_budget" : budgets[0] ?? "";
  const splits = unique(rows.filter((r) => r.budget_mode === budget).map((r) => r.split));
  const split = splits.includes(splitSel) ? splitSel : splits.includes("held_out") ? "held_out" : splits[0] ?? "";
  const inScope = useMemo(() => rows.filter((r) => r.budget_mode === budget && r.split === split), [rows, budget, split]);
  const blocks = unique(inScope.map((r) => r.model));
  // Several model blocks share the letters A–C; open on the one that carries the preregistered high-effort arms (D, E).
  const primaryBlock = useMemo(() => {
    const tally = new Map<string, { high: number; all: number }>();
    for (const r of inScope) {
      const info = armInfoOfRow(r);
      const t = tally.get(r.model) ?? { high: 0, all: 0 };
      t.all += 1;
      if ((info.letter === "D" || info.letter === "E") && !info.exploratory) t.high += 1;
      tally.set(r.model, t);
    }
    return Array.from(tally.entries()).sort((a, b) => b[1].high - a[1].high || b[1].all - a[1].all)[0]?.[0] ?? "all";
  }, [inScope]);
  const block = blockSel === "all" || blocks.includes(blockSel) ? blockSel : primaryBlock;
  const modelTags = block === "all" && blocks.length > 1;

  const scale = useMemo(() => rateScale(rows.flatMap((r) => [r.pass_rate, r.direct_choice_rate])), [rows]);
  const shown: ArmRow[] = useMemo(
    () =>
      inScope
        .filter((r) => block === "all" || r.model === block)
        .map((r) => {
          const direct = toFrac(r.direct_choice_rate, scale);
          return {
            key: `${r.run_id}::${r.arm}::${r.model}`,
            r,
            info: armInfoOfRow(r),
            pass: toFrac(r.pass_rate, scale),
            direct,
            plannedYield: r.planned > 0 ? r.passed / r.planned : null,
            dc: directCounts(r, direct),
          };
        })
        .sort((a, b) => a.info.order - b.info.order || a.r.model.localeCompare(b.r.model)),
    [inScope, block, scale]
  );

  // The mixed row's `model` is the base model; the arm label with the swap (`designer → worker`) lives on its per-task arms.
  const armModelLabels = useMemo(() => {
    const labels = new Map<string, string>();
    for (const t of tasks) for (const a of t.arms) if (!labels.has(`${a.run_id}::${a.strategy}`)) labels.set(`${a.run_id}::${a.strategy}`, a.model);
    return labels;
  }, [tasks]);
  const modelOfRow = (s: ArmRow) => (s.info.mixed ? armModelLabels.get(`${s.r.run_id}::${s.r.arm}`) ?? s.r.model : s.r.model);

  // Seeds that were actually executed for what is on screen; the protocol freezes 42, 43 and 44 for held-out cells.
  const observedSeeds = useMemo(() => {
    const fromRows = uniqueSeeds(...shown.map((s) => s.r.seeds));
    if (fromRows.length > 0) return fromRows;
    const runs = new Set(shown.map((s) => s.r.run_id));
    return uniqueSeeds(tasks.flatMap((t) => t.arms.filter((a) => runs.has(a.run_id)).map((a) => a.seed)));
  }, [shown, tasks]);
  const missingSeeds = split === "held_out" ? PREREGISTERED_E2E_SEEDS.filter((s) => !observedSeeds.includes(s)) : [];
  const seedsTitle = (() => {
    if (observedSeeds.length === 0) return null;
    const notes: string[] = [];
    if (observedSeeds.length === 1) notes.push("single-seed cohort");
    if (missingSeeds.length > 0) notes.push(`preregistered multi-seed replications ${missingSeeds.join("/")} not executed`);
    else if (split === "held_out" && observedSeeds.length > 1) notes.push("preregistered seed schedule complete");
    return `Observed seed(s): ${observedSeeds.join(", ")}${notes.length > 0 ? ` (${notes.join("; ")})` : ""}`;
  })();
  const seedText = (s: ArmRow) => {
    const own = uniqueSeeds(s.r.seeds);
    const list = own.length > 0 ? own : observedSeeds;
    return list.length > 0 ? list.join(", ") : "not recorded";
  };

  const primary = shown.filter((s) => !s.info.mixed);
  const best = primary.filter((s) => s.pass !== null).sort((a, b) => (b.pass ?? 0) - (a.pass ?? 0))[0] ?? null;
  const bestTies = best ? primary.filter((s) => s.pass !== null && Math.abs((s.pass ?? 0) - (best.pass ?? 0)) < 1e-9).map((s) => s.info.letter) : [];
  // The headline is the PREREGISTERED adaptive arm (E, designer high). The exploratory low-effort E′ is shown beside it, never instead of it.
  const armE = primary.find((s) => s.info.letter === "E" && !s.info.exploratory) ?? null;
  const armEPrime = primary.find((s) => s.info.letter === "E′" || s.info.exploratory) ?? null;
  const primeNote = (kind: "single" | "fixed") =>
    armEPrime ? ` · E′ ${armEPrime.info.effort ?? "low"} exploratory: ${fmtSigned(num(kind === "single" ? armEPrime.r.delta_vs_single_pp : armEPrime.r.delta_vs_fixed_pp), 1, " pp")}` : "";
  const mixedRows = shown.filter((s) => s.info.mixed);

  // Direct choice is reported over ADMITTED designer plans of the preregistered dynamic arms (C, D, E); exploratory E′ stays out of the headline.
  const directPool = primary.filter((s) => s.info.dynamic && !s.info.exploratory);
  const poolAdmitted = directPool.reduce((acc, s) => acc + s.dc.admitted, 0);
  const poolDirect = directPool.reduce((acc, s) => acc + (s.dc.admitted > 0 ? s.dc.directAdmitted : 0), 0);
  const directBreakdown = (() => {
    const tag = (s: ArmRow) => (modelTags ? `${s.info.letter}·${shortModel(s.r.model)}` : s.info.letter);
    const parts = directPool.filter((s) => s.dc.admitted > 0).map((s) => `${tag(s)}: ${s.dc.directAdmitted}/${s.dc.admitted} admitted, ${s.dc.directAdmitted}/${s.dc.planned} planned`);
    const none = new Map<number, string[]>();
    for (const s of directPool.filter((x) => x.dc.admitted === 0)) none.set(s.dc.planned, [...(none.get(s.dc.planned) ?? []), tag(s)]);
    none.forEach((tags, planned) => parts.push(`${tags.join("/")}: 0/${planned} admitted`));
    return parts.join("; ");
  })();

  // H7 pairs the mixed probe with same-model D (`dynamic_org_high`) on identical tasks; prefer the API's `vs_high`, else derive it from the per-task arms.
  const mixedItems: MixedItem[] = mixedRows
    .map((m) => {
      const candidates = inScope.filter((r) => {
        const i = armInfoOfRow(r);
        return !i.mixed && i.letter === "D" && r.run_id !== m.r.run_id;
      });
      const sameRow = candidates.find((r) => r.model === m.r.model) ?? candidates[0] ?? null;
      const same = sameRow ? { r: sameRow, info: armInfoOfRow(sameRow) } : null;
      const derived = same ? pairArms(tasks, { runId: same.r.run_id, strategy: same.r.arm }, { runId: m.r.run_id, strategy: m.r.arm }) : null;
      const view = m.r.vs_high ? pairViewFromApi(m.r.vs_high) : derived ? pairViewFromDerived(derived, m.r.planned) : null;
      const cells = tasks.flatMap((t) => t.arms).filter((a) => a.run_id === m.r.run_id && a.strategy === m.r.arm);
      return { m, same, view, derived, cells, modelLabel: modelOfRow(m) };
    })
    .filter((it) => it.view !== null);

  const dynamicRows = shown.filter((s) => s.info.dynamic);
  const directBars: HBarRow[] = dynamicRows.map((s) => ({
    id: s.key,
    label: `${s.info.letter} ${s.info.displayArm}`,
    sub: `${directFraction(s.dc)}${modelTags ? ` · ${s.r.model}` : ""}`,
    value: s.dc.rate,
    display: s.dc.admitted > 0 ? fmtPct01(s.dc.rate, 0) : "n/a",
    color: s.info.color,
  }));

  const categories = unique(shown.flatMap((s) => Object.keys(s.r.category_breakdown ?? {})));

  if (rows.length === 0) {
    return (
      <div className="empty-state">
        No five-arm comparison has been recorded yet. Run the <span className="mono">organization_design</span> experiment with arms A–E; the comparison fills in as soon as matched evaluable cells exist.
      </div>
    );
  }

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h3 className="section-title" style={{ marginBottom: 4 }}>
              Section 1 · Five-arm controlled comparison &amp; matched-pair transitions
            </h3>
            <p className="view-sub">
              A <span className="mono">single_agent_v2</span> · B <span className="mono">fixed_hivo_v2</span> · C <span className="mono">dynamic_org_low</span> · D <span className="mono">dynamic_org_high</span> · E{" "}
              <span className="mono">adaptive_org</span> (designer high, preregistered) · E′ <span className="mono">adaptive_org</span> (designer low, exploratory) · M mixed-model probe. Same public input, v2 harness, model profile
              and sealed scoring; only the organization differs.
            </p>
          </div>
        </div>
        <div className="filter-bar">
          <div className="field filter-field grow">
            <label>Budget mode</label>
            <Segmented
              label="Budget mode"
              value={budget}
              onChange={(v) => {
                setBudgetSel(v);
                setSplitSel("");
                setBlockSel("");
              }}
              options={budgets.map((b) => ({ value: b, label: b }))}
            />
          </div>
          <div className="field filter-field grow">
            <label>Split</label>
            <Segmented
              label="Split"
              value={split}
              onChange={(v) => {
                setSplitSel(v);
                setBlockSel("");
              }}
              options={splits.map((s) => ({ value: s, label: s }))}
            />
          </div>
          {blocks.length > 1 && (
            <FilterSelect
              id="org-block"
              label="Model block"
              value={block}
              onChange={setBlockSel}
              options={[{ value: "all", label: "all models (letters repeat)" }, ...blocks.map((b) => ({ value: b, label: b === primaryBlock ? `${b} (primary)` : b }))]}
            />
          )}
        </div>
      </div>

      {seedsTitle && (
        <Banner tone="info" title={seedsTitle}>
          Every rate, Δ and transition on this page describes the observed schedule only, not the full preregistered replication{split === "held_out" ? ` (held-out cells are frozen at seeds ${PREREGISTERED_E2E_SEEDS.join(", ")})` : ""}.
        </Banner>
      )}
      {budgets.length > 1 && (
        <Banner tone="info" title={`Showing ${budget} · ${split} only`}>
          Equal-Budget and Practical cells are never pooled: Practical drops the token cap, so its pass rate answers a different question. Switch the budget mode above to view the other block.
        </Banner>
      )}
      {mixedRows.length > 0 && (
        <Banner tone="warn" title="Mixed-model probe included">
          {mixedRows.map((s) => `${s.info.letter} ${modelOfRow(s)}`).join("; ")} runs on a smaller frozen task subset ({mixedRows.map((s) => `${s.r.planned} planned`).join(", ")}). It is a bundle of two models, never a same-model
          gain; every model swap and failed attempt is charged to its latency.
        </Banner>
      )}

      <div className="stat-grid">
        <Stat
          label="Best verified pass rate"
          value={best ? fmtPct01(best.pass, 1) : NA}
          sub={best ? `${bestTies.join(" = ")} · ${best.r.passed}/${best.r.evaluable} evaluable` : "no evaluable arm"}
        />
        <Stat
          label="Adaptive (E, high) Δ vs Single (A)"
          value={armE ? fmtSigned(num(armE.r.delta_vs_single_pp), 1, " pp") : NA}
          tone={armE ? (num(armE.r.delta_vs_single_pp) ?? 0) > 0 ? "ok" : (num(armE.r.delta_vs_single_pp) ?? 0) < 0 ? "err" : "neutral" : "neutral"}
          sub={armE ? `${armE.r.matched_pairs_vs_single} matched pairs · seed ${seedText(armE)}${primeNote("single")}` : `no preregistered E (high) in this view${primeNote("single")}`}
          title="Preregistered adaptive arm: adaptive_org with designer thinking high. The exploratory low-effort E′ is listed separately."
        />
        <Stat
          label="Adaptive (E, high) Δ vs Fixed (B)"
          value={armE ? fmtSigned(num(armE.r.delta_vs_fixed_pp), 1, " pp") : NA}
          tone={armE ? (num(armE.r.delta_vs_fixed_pp) ?? 0) > 0 ? "ok" : (num(armE.r.delta_vs_fixed_pp) ?? 0) < 0 ? "err" : "neutral" : "neutral"}
          sub={armE ? `${armE.r.matched_pairs_vs_fixed} matched pairs · seed ${seedText(armE)}${primeNote("fixed")}` : `no preregistered E (high) in this view${primeNote("fixed")}`}
          title="Preregistered adaptive arm: adaptive_org with designer thinking high. The exploratory low-effort E′ is listed separately."
        />
        <Stat
          label="Direct choice (admitted dynamic)"
          value={poolAdmitted > 0 ? fmtPct01(poolDirect / poolAdmitted, 0) : "n/a"}
          sub={directPool.length > 0 ? `admitted plans only (${directBreakdown})` : "no dynamic arm in this view"}
          title="Share of ADMITTED designer plans (preregistered dynamic arms C, D, E) that were one-node direct. Cells without an admitted plan are not counted here; the planned denominator is shown beside each arm."
        />
      </div>

      {shown.length === 0 ? (
        <div className="empty-state">No arm matches the current filters.</div>
      ) : (
        <>
          <div className="charts-grid wide">
            <div className="chart-card">
              <h3>Verified pass rate by arm</h3>
              <div className="chart-sub">Evaluable cells only; dashed lines mark the A and B baselines. Planned count shown under each bar.</div>
              <ArmPassChart rows={shown} />
            </div>
            <div className="chart-card">
              <h3>Matched-pair Δ (percentage points)</h3>
              <div className="chart-sub">Arm minus baseline over matched evaluable pairs, not over all planned cells.</div>
              <DivergingBars
                ariaLabel="Matched-pair difference versus single agent and fixed Hivo in percentage points"
                seriesLegend={[
                  { id: "s", label: "vs Single (A)", color: "#2b5f8a" },
                  { id: "f", label: "vs Fixed Hivo (B)", color: "#a8567a" },
                ]}
                rows={shown
                  .filter((s) => s.info.letter !== "A")
                  .map((s) => {
                    const ds = num(s.r.delta_vs_single_pp);
                    const df = s.info.letter === "B" ? null : num(s.r.delta_vs_fixed_pp);
                    return {
                      id: s.key,
                      label: `${s.info.letter} ${s.info.displayArm}`,
                      sub: `n=${s.r.matched_pairs_vs_single} vs A${s.info.letter === "B" ? "" : ` · n=${s.r.matched_pairs_vs_fixed} vs B`}${modelTags ? ` · ${s.r.model}` : ""}`,
                      values: [
                        { id: "s", value: ds, display: `vs A ${fmtSigned(ds, 1, " pp")}`, color: "#2b5f8a" },
                        ...(s.info.letter === "B" ? [] : [{ id: "f", value: df, display: `vs B ${fmtSigned(df, 1, " pp")}`, color: "#a8567a" }]),
                      ],
                    };
                  })}
              />
            </div>
            <div className="chart-card org-direct-card">
              <h3>Direct choice rate</h3>
              <div className="chart-sub">
                Share of ADMITTED designer plans that were the one-node direct organization. Each bar states its denominators: <span className="mono">n/a</span> means no plan was admitted (null, not 0%).
              </div>
              {directBars.length > 0 ? <HBars rows={directBars} max={1} ariaLabel="Direct choice rate by dynamic arm, over admitted plans" stacked /> : <div className="cell-sub">No dynamic arm in this view.</div>}
              <div className="org-callout">
                <DirectBadge />
                <p>
                  Picking <strong>direct</strong> is a legitimate, intelligent outcome: when the task is small and fully specified, one node with the ordinary public tool loop avoids coordination overhead. Over-orchestration is
                  the failure mode here, not under-orchestration of an easy task. Judge the rate against task category, not in isolation, and read it with its denominators: 100% of 8 admitted plans is not 100% of 12 planned cells.
                </p>
              </div>
            </div>
            <div className="chart-card">
              <h3>Cost per arm</h3>
              <div className="chart-sub">Average latency per cell and total tokens, including planning, failures and model swaps.</div>
              <div className="org-cost-groups">
                <div>
                  <span className="kv-k">Average latency</span>
                  <HBars
                    ariaLabel="Average latency per arm"
                    stacked
                    rows={shown.map((s) => ({ id: s.key, label: `${s.info.letter} ${s.info.displayArm}`, value: num(s.r.avg_latency_ms), display: fmtMs(num(s.r.avg_latency_ms)), color: s.info.color }))}
                  />
                </div>
                <div>
                  <span className="kv-k">Total tokens</span>
                  <HBars
                    ariaLabel="Total tokens per arm"
                    stacked
                    rows={shown.map((s) => ({ id: s.key, label: `${s.info.letter} ${s.info.displayArm}`, value: num(s.r.total_tokens), display: fmtInt(num(s.r.total_tokens)), color: s.info.color }))}
                  />
                </div>
                {shown.some((s) => num(s.r.model_switch_overhead_ms) !== null) && (
                  <div>
                    <span className="kv-k">Model-switch overhead</span>
                    <HBars
                      ariaLabel="Model switch overhead per arm"
                      stacked
                      rows={shown
                        .filter((s) => num(s.r.model_switch_overhead_ms) !== null)
                        .map((s) => ({ id: s.key, label: `${s.info.letter} ${s.info.displayArm}`, value: num(s.r.model_switch_overhead_ms), display: fmtMs(num(s.r.model_switch_overhead_ms)), color: s.info.color }))}
                    />
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="card">
            <h3 className="section-title">Arm comparison table</h3>
            <div className="table-scroll">
              <table className="dense org-table">
                <thead>
                  <tr>
                    <th>Arm</th>
                    <th title="Verified pass rate over evaluable cells">Verified pass</th>
                    <th title="Arm minus single agent over matched evaluable pairs">Δ vs Single (pp)</th>
                    <th title="Arm minus fixed Hivo over matched evaluable pairs">Δ vs Fixed (pp)</th>
                    <th title="Share of ADMITTED designer plans that were one-node direct, with admitted and planned denominators">Direct %</th>
                    <th title="Average executed nodes per cell">Avg nodes</th>
                    <th title="Admitted restructurings, and how many of them rescued a failing cell. Redesign attempts the host did not admit are listed separately.">Restructure</th>
                    <th>Avg latency</th>
                    <th>Tokens</th>
                    <th>Swap overhead</th>
                    <th>Missing</th>
                    <th>Run</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((s) => {
                    const r = s.r;
                    const dS = num(r.delta_vs_single_pp);
                    const dF = num(r.delta_vs_fixed_pp);
                    const covS = r.planned > 0 ? r.matched_pairs_vs_single / r.planned : null;
                    const covF = r.planned > 0 ? r.matched_pairs_vs_fixed / r.planned : null;
                    const attempts = r.restructuring_attempts ?? 0;
                    const seeds = uniqueSeeds(r.seeds);
                    return (
                      <tr key={s.key} className={s.info.mixed ? "org-row-mixed" : ""}>
                        <td className="mono">
                          <div className="org-arm-cell">
                            <ArmDot info={s.info} />
                            <strong>{s.info.displayArm}</strong>
                          </div>
                          <div className="cell-sub">
                            {modelOfRow(s)}
                            {seeds.length > 0 ? ` · seed ${seeds.join(", ")}` : ""}
                          </div>
                          <ExploratoryBadge info={s.info} />
                          {s.info.mixed && <Badge tone="warn">mixed-model probe</Badge>}
                        </td>
                        <td className="mono">
                          <strong>{fmtPct01(s.pass, 1)}</strong>
                          <div className="cell-sub">
                            {r.passed}/{r.evaluable} eval · {r.planned} planned
                          </div>
                          <div className="cell-sub">yield {fmtPct01(s.plannedYield, 0)} of planned</div>
                        </td>
                        <td className={`mono ${deltaTone(dS)}`}>
                          {s.info.letter === "A" ? (
                            <span className="neutral-text">baseline</span>
                          ) : (
                            <>
                              <strong>{fmtSigned(dS, 1)}</strong>
                              <div className={`cell-sub ${covS !== null && covS < 0.8 ? "warn" : ""}`} title="Matched pairs / planned cells; the protocol asks for at least 80%">
                                n={r.matched_pairs_vs_single}/{r.planned}
                              </div>
                              <div className="cell-sub">
                                <span className="ok-text">↑{r.rescued_vs_single.length}</span> <span className="err-text">↓{r.regressed_vs_single.length}</span>
                              </div>
                            </>
                          )}
                        </td>
                        <td className={`mono ${deltaTone(dF)}`}>
                          {s.info.letter === "B" ? (
                            <span className="neutral-text">baseline</span>
                          ) : (
                            <>
                              <strong>{fmtSigned(dF, 1)}</strong>
                              <div className={`cell-sub ${covF !== null && covF < 0.8 ? "warn" : ""}`} title="Matched pairs / planned cells; the protocol asks for at least 80%">
                                n={r.matched_pairs_vs_fixed}/{r.planned}
                              </div>
                              <div className="cell-sub">
                                <span className="ok-text">↑{r.rescued_vs_fixed.length}</span> <span className="err-text">↓{r.regressed_vs_fixed.length}</span>
                              </div>
                            </>
                          )}
                        </td>
                        <td className="mono">
                          {s.info.dynamic ? (
                            s.dc.admitted > 0 ? (
                              <>
                                <strong>{fmtPct01(s.dc.rate, 0)}</strong>
                                <div className="cell-sub">{directFraction(s.dc)}</div>
                              </>
                            ) : (
                              <>
                                <span className="na" title="No designer plan was admitted, so the direct share is undefined (null), not 0%">
                                  n/a
                                </span>
                                <div className="cell-sub">{directFraction(s.dc)}</div>
                              </>
                            )
                          ) : (
                            <span className="na" title="No designer in this arm">
                              n/a
                            </span>
                          )}
                        </td>
                        <td className="mono">{fmtFixed(num(r.avg_nodes_executed), 1)}</td>
                        <td className="mono">
                          {fmtInt(r.restructuring_count)}
                          <div className="cell-sub">{fmtInt(r.restructuring_rescues)} rescue{r.restructuring_rescues === 1 ? "" : "s"}</div>
                          {attempts > r.restructuring_count && (
                            <div className="cell-sub warn">
                              {attempts} attempted ({attempts - r.restructuring_count} not admitted)
                            </div>
                          )}
                        </td>
                        <td className="mono">{fmtMs(num(r.avg_latency_ms))}</td>
                        <td className="mono">{fmtInt(num(r.total_tokens))}</td>
                        <td className="mono">{fmtMs(num(r.model_switch_overhead_ms))}</td>
                        <td className="mono">{fmtInt(r.missing_cases)}</td>
                        <td>
                          <button type="button" className="btn btn-sm" onClick={() => onOpenRun(r.run_id)} title={`Open ${r.run_id} in Strategy Compare`}>
                            {shortId(r.run_id, 6)} ↗
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="field-hint" style={{ marginTop: 8 }}>
              Descriptive paired differences over matched evaluable (case, seed) pairs. The confirmatory H1 decision needs task-clustered bootstrap intervals and at least 80% matched coverage, which this view does not compute;
              amber <span className="mono">n=</span> marks coverage below 80%. Rates over evaluable cells and yield over planned cells are reported separately; <span className="mono">null</span> cells are never failures.
            </p>
          </div>

          <div className="card">
            <h3 className="section-title">Matched-pair transitions: rescued vs regressed tasks</h3>
            <p className="view-sub" style={{ marginBottom: 10 }}>
              Per arm and baseline: <span className="ok-text">↑ rescued</span> (baseline failed, arm passed) and <span className="err-text">↓ regressed</span> (baseline passed, arm failed). Click a task to inspect both organizations.
            </p>
            <div className="org-trans-grid">
              {shown
                .filter((s) => s.info.letter !== "A")
                .map((s) => {
                  const r = s.r;
                  const vsSingle = [
                    { key: "pp", label: "both pass", value: r.both_pass_vs_single, cls: "pp" },
                    { key: "rescued", label: "rescued F→P", value: r.rescued_vs_single.length, cls: "rescued" },
                    { key: "regressed", label: "regressed P→F", value: r.regressed_vs_single.length, cls: "regressed" },
                    { key: "ff", label: "both fail", value: r.both_fail_vs_single, cls: "ff" },
                  ];
                  const sumS = vsSingle.reduce((a, x) => a + x.value, 0);
                  const unchangedF = Math.max(0, r.matched_pairs_vs_fixed - r.rescued_vs_fixed.length - r.regressed_vs_fixed.length);
                  const vsFixed = [
                    { key: "same", label: "same outcome (P/P + F/F)", value: unchangedF, cls: "same" },
                    { key: "rescued", label: "rescued F→P", value: r.rescued_vs_fixed.length, cls: "rescued" },
                    { key: "regressed", label: "regressed P→F", value: r.regressed_vs_fixed.length, cls: "regressed" },
                  ];
                  return (
                    <div key={s.key} className="org-trans-card">
                      <div className="org-trans-head">
                        <ArmDot info={s.info} />
                        <strong className="mono-wrap">{s.info.displayArm}</strong>
                        <ExploratoryBadge info={s.info} />
                        <span className="cell-sub">
                          {modelOfRow(s)}
                          {uniqueSeeds(r.seeds).length > 0 ? ` · seed ${uniqueSeeds(r.seeds).join(", ")}` : ""}
                        </span>
                      </div>
                      <div className="org-trans-block">
                        <div className="kv-k">
                          vs Single (A) · {r.matched_pairs_vs_single} matched pairs · {fmtSigned(num(r.delta_vs_single_pp), 1, " pp")}
                        </div>
                        <TransitionBar label={`${s.info.displayArm} versus single agent`} segs={vsSingle} />
                        {sumS !== r.matched_pairs_vs_single && (
                          <div className="cell-sub warn">Transition counts ({sumS}) do not sum to matched pairs ({r.matched_pairs_vs_single}).</div>
                        )}
                        <div className="org-trans-lists">
                          <TaskBadgeList ids={r.rescued_vs_single} tone="ok" known={knownCases} onPick={onPickTask} />
                          <TaskBadgeList ids={r.regressed_vs_single} tone="err" known={knownCases} onPick={onPickTask} />
                        </div>
                      </div>
                      {s.info.letter !== "B" && (
                        <div className="org-trans-block">
                          <div className="kv-k">
                            vs Fixed Hivo (B) · {r.matched_pairs_vs_fixed} matched pairs · {fmtSigned(num(r.delta_vs_fixed_pp), 1, " pp")}
                          </div>
                          <TransitionBar label={`${s.info.displayArm} versus fixed Hivo`} segs={vsFixed} />
                          <div className="org-trans-lists">
                            <TaskBadgeList ids={r.rescued_vs_fixed} tone="ok" known={knownCases} onPick={onPickTask} />
                            <TaskBadgeList ids={r.regressed_vs_fixed} tone="err" known={knownCases} onPick={onPickTask} />
                          </div>
                        </div>
                      )}
                      <div className="cell-sub">
                        {r.missing_cases} unmatched / missing cell{r.missing_cases === 1 ? "" : "s"} retained as <span className="mono">null</span>.
                      </div>
                    </div>
                  );
                })}
            </div>
            <div className="legend-row">
              <span className="legend-item">
                <span className="legend-swatch org-tseg pp" /> both pass
              </span>
              <span className="legend-item">
                <span className="legend-swatch org-tseg ff" /> both fail
              </span>
              <span className="legend-item">
                <span className="legend-swatch org-tseg rescued" /> rescued
              </span>
              <span className="legend-item">
                <span className="legend-swatch org-tseg regressed" /> regressed
              </span>
            </div>
          </div>

          {mixedItems.length > 0 && <MixedProbeCard items={mixedItems} knownCases={knownCases} onPickTask={onPickTask} />}

          {categories.length > 0 && (
            <div className="card">
              <LazyDetails summary={`Category breakdown by arm (${categories.length} categories)`}>
                {() => (
                  <div className="table-scroll">
                    <table className="dense">
                      <thead>
                        <tr>
                          <th>Category</th>
                          {shown.map((s) => (
                            <th key={s.key}>
                              {s.info.letter} · {s.info.displayArm}
                              {modelTags ? ` · ${shortModel(s.r.model)}` : ""}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {categories
                          .slice()
                          .sort((a, b) => categoryRank(a) - categoryRank(b) || a.localeCompare(b))
                          .map((c) => (
                            <tr key={c}>
                              <td className="mono">{c}</td>
                              {shown.map((s) => {
                                const cb = s.r.category_breakdown?.[c];
                                if (!cb) return <td key={s.key}>{NA}</td>;
                                const rate = toFrac(pickNum(cb, "pass_rate", "rate", "success_rate"), scale);
                                const evaluable = pickNum(cb, "evaluable", "n", "planned");
                                const passed = pickNum(cb, "passed") ?? (rate !== null && evaluable !== null ? Math.round(rate * evaluable) : null);
                                const direct = toFrac(pickNum(cb, "direct_choice_rate", "direct_rate"), scale);
                                const known = rate !== null || passed !== null;
                                return (
                                  <td key={s.key} className="mono">
                                    {known ? (
                                      <>
                                        {passed !== null && evaluable !== null ? `${passed}/${evaluable}` : ""} {rate !== null ? `· ${fmtPct01(rate, 0)}` : ""}
                                      </>
                                    ) : (
                                      Object.entries(cb)
                                        .slice(0, 3)
                                        .map(([k, v]) => `${k}: ${String(v)}`)
                                        .join(" · ")
                                    )}
                                    {direct !== null && <div className="cell-sub">direct {fmtPct01(direct, 0)} of admitted</div>}
                                  </td>
                                );
                              })}
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </LazyDetails>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Pre-execution evidence: planning-only qualification + harness       */
/* ------------------------------------------------------------------ */

function floorTone(v: number | null, floor: number, lowerIsBetter = false): "ok" | "warn" | "err" | "null" {
  if (v === null) return "null";
  const margin = 0.1;
  if (lowerIsBetter) return v <= floor ? "ok" : v <= floor + margin ? "warn" : "err";
  return v >= floor ? "ok" : v >= floor - margin ? "warn" : "err";
}

function HeatCell({ v, floor, lowerIsBetter = false }: { v: number | null; floor: number; lowerIsBetter?: boolean }) {
  const tone = floorTone(v, floor, lowerIsBetter);
  return (
    <td className={`org-heat ${tone}`} title={`${lowerIsBetter ? "≤" : "≥"} ${Math.round(floor * 100)}% planning floor`}>
      <strong>{fmtPct01(v, 0)}</strong>
    </td>
  );
}

function cellText(v: unknown): React.ReactNode {
  if (v === null || v === undefined || v === "") return NA;
  if (typeof v === "boolean") return v ? <span className="ok-text">✓</span> : <span className="err-text">✗</span>;
  if (typeof v === "number") return Number.isInteger(v) ? fmtInt(v) : String(Number(v.toFixed(3)));
  if (Array.isArray(v)) return v.map(String).join(", ") || NA;
  const s = String(v);
  return s.length > 64 ? <span title={s}>{s.slice(0, 62)}…</span> : s;
}

function isScalarish(v: unknown): boolean {
  return v === null || ["string", "number", "boolean"].includes(typeof v) || (Array.isArray(v) && v.every((x) => ["string", "number"].includes(typeof x)));
}

/** Last-resort table for loosely typed per-case records: scalar columns only, preferred ones first. */
function GenericRecordTable({ rows, preferred = [], maxCols = 9 }: { rows: Rec[]; preferred?: string[]; maxCols?: number }) {
  const keys = useMemo(() => {
    const seen = new Set<string>();
    rows.forEach((r) => Object.entries(r).forEach(([k, v]) => isScalarish(v) && seen.add(k)));
    const first = preferred.filter((k) => seen.has(k));
    return [...first, ...Array.from(seen).filter((k) => !first.includes(k))].slice(0, maxCols);
  }, [rows, preferred, maxCols]);
  if (rows.length === 0 || keys.length === 0) return <div className="cell-sub">No per-case records were provided.</div>;
  return (
    <div className="table-scroll">
      <table className="dense">
        <thead>
          <tr>
            {keys.map((k) => (
              <th key={k}>{prettyKey(k)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {keys.map((k) => (
                <td key={k} className="mono">
                  {cellText(r[k])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PlanningMatrix({ runs }: { runs: OrgPlanningRun[] }) {
  const scale = useMemo(() => rateScale(runs.flatMap((r) => [r.syntax_valid_rate, r.executable_valid_rate, r.semantic_adequacy_rate, r.over_orchestration_rate, r.scorable_coverage])), [runs]);
  const data = useMemo(
    () =>
      runs.map((r) => {
        const syn = toFrac(r.syntax_valid_rate, scale);
        const exe = toFrac(r.executable_valid_rate, scale);
        const sem = toFrac(r.semantic_adequacy_rate, scale);
        const over = toFrac(r.over_orchestration_rate, scale);
        const met = [syn !== null && syn >= FLOORS.syntax, exe !== null && exe >= FLOORS.executable, sem !== null && sem >= FLOORS.semantic, over !== null && over <= FLOORS.over].filter(Boolean).length;
        // Scorable coverage (plans whose over-orchestration could be scored) is what the qualification floor needs; fall back to evaluable only for older payloads.
        const scorable = typeof r.scorable === "number" ? r.scorable : null;
        const scorableCoverage =
          r.scorable_coverage !== undefined ? toFrac(r.scorable_coverage, scale) : scorable !== null && r.planned > 0 ? scorable / r.planned : null;
        const hasScorable = r.scorable_coverage !== undefined || scorable !== null;
        return {
          r,
          key: `${r.run_id}-${r.strategy}-${r.model}`,
          syn,
          exe,
          sem,
          over,
          met,
          scorable,
          coverage: hasScorable ? scorableCoverage : r.planned > 0 ? r.evaluable / r.planned : null,
          coverageKind: hasScorable ? ("scorable" as const) : ("evaluable" as const),
          seeds: uniqueSeeds(r.seeds),
          extended: /extend/i.test(r.strategy),
          matched: /match/i.test(r.strategy),
        };
      }),
    [runs, scale]
  );
  const observedSeeds = useMemo(() => uniqueSeeds(...runs.map((r) => r.seeds)), [runs]);
  if (runs.length === 0) {
    return <div className="empty-state compact">No planning-only qualification run has been recorded yet (experiment planning_qualification).</div>;
  }
  const missingSeeds = PREREGISTERED_PLANNING_SEEDS.filter((s) => !observedSeeds.includes(s));
  const planningSeedsTitle =
    observedSeeds.length === 0
      ? null
      : `Observed seed(s): ${observedSeeds.join(", ")} (${[
          observedSeeds.length === 1 ? "single-seed cohort" : null,
          missingSeeds.length > 0 ? `preregistered seed${missingSeeds.length === 1 ? "" : "s"} ${missingSeeds.join("/")} not executed` : "preregistered seed schedule complete",
        ]
          .filter(Boolean)
          .join("; ")})`;
  const floorsTitle = "Descriptive: the label also needs ≥80% scorable coverage, matched-budget held-out cells and no unsafe admitted plan";
  const budgetBadges = (d: (typeof data)[number]) => (
    <>
      {d.extended && (
        <Badge tone="warn" title="Extended Reasoning Budget is a separate treatment and cannot qualify a profile at the matched budget">
          extended budget
        </Badge>
      )}
      {d.matched && <Badge tone="info">matched budget</Badge>}
    </>
  );
  /** The server's held-out verdict; falls back to the descriptive floor count only when the API does not report one. */
  const qualification = (d: (typeof data)[number]) => {
    const q = d.r.planning_qualified;
    if (q === true) {
      return (
        <Badge tone="ok" title="Meets every held-out matched-budget planning floor (≥90% syntax, ≥80% executable, ≥70% semantic, ≤20% over-orchestration, ≥80% scorable coverage)">
          qualified
        </Badge>
      );
    }
    if (q === false) {
      return (
        <Badge tone="err" title="Misses at least one held-out matched-budget planning floor">
          not qualified
        </Badge>
      );
    }
    if (q === null) {
      return (
        <Badge tone="null" title="Not assessable (null, not a failure): extended-budget treatments cannot qualify a profile at the matched budget, or the held-out cells are incomplete">
          n/a
        </Badge>
      );
    }
    return (
      <Badge tone={d.met === 4 ? "ok" : d.met >= 2 ? "warn" : "err"} title={floorsTitle}>
        {d.met}/4 floors
      </Badge>
    );
  };
  const coverageText = (d: (typeof data)[number]) => `${fmtPct01(d.coverage, 0)} ${d.coverageKind} coverage`;
  const subtitle = (d: (typeof data)[number]) => `run ${shortId(d.r.run_id, 12)}${d.seeds.length > 0 ? ` · seed ${d.seeds.join(", ")}` : ""}`;
  return (
    <div className="main-stack">
      {planningSeedsTitle && (
        <Banner tone="info" title={planningSeedsTitle}>
          Planning cells are frozen at seeds {PREREGISTERED_PLANNING_SEEDS.join(" and ")}; what is shown describes the observed schedule only.
        </Banner>
      )}
      <p className="view-sub">
        Four distinct dimensions, scored without a model judge: <strong>syntax_valid</strong> (one decoded JSON object), <strong>executable_valid</strong> (the validator admits the plan),{" "}
        <strong>semantic_adequacy</strong> (every fixture rubric check met) and <strong>over_orchestration_rate</strong> (unnecessary coordination; lower is better). Cell colour compares each rate with the prospective
        held-out floor: syntax ≥ {FLOORS.syntax * 100}%, executable ≥ {FLOORS.executable * 100}%, semantic ≥ {FLOORS.semantic * 100}%, over-orchestration ≤ {FLOORS.over * 100}%, scorable coverage ≥{" "}
        {FLOORS.coverage * 100}%. The rates are over all planned cells (dev and held-out); the <strong>Qualified</strong> verdict is computed by the server on held-out matched-budget cells only (<span className="mono">n/a</span> = not
        assessable, never a failure). These are planning floors, not worker or deployment qualification; extended-budget cells cannot qualify a profile at the matched budget.
      </p>
      <div className="table-scroll org-pq-table">
        <table className="dense org-table">
          <thead>
            <tr>
              <th>Profile</th>
              <th>Treatment / strategy</th>
              <th>Planned</th>
              <th>Evaluable</th>
              <th title="Plans whose over-orchestration could be scored; the qualification floor needs at least 80% of planned cells">Scorable</th>
              <th>syntax_valid</th>
              <th>executable_valid</th>
              <th>semantic_adequacy</th>
              <th>over_orchestration</th>
              <th>Avg time</th>
              <th>Tokens</th>
              <th title="Server-side verdict on held-out matched-budget cells">Qualified</th>
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.key}>
                <td className="mono">
                  <strong>{d.r.model}</strong>
                  <div className="cell-sub">{subtitle(d)}</div>
                </td>
                <td className="mono">
                  {d.r.strategy}
                  <div>{budgetBadges(d)}</div>
                </td>
                <td className="mono">{fmtInt(d.r.planned)}</td>
                <td className="mono">
                  {fmtInt(d.r.evaluable)}
                  <div className="cell-sub">{fmtPct01(d.r.planned > 0 ? d.r.evaluable / d.r.planned : null, 0)} of planned</div>
                </td>
                <td className={`mono ${d.coverage !== null && d.coverage < FLOORS.coverage ? "warn-text" : ""}`} title="Scorable coverage must reach 80% of planned cells">
                  {d.scorable !== null ? `${fmtInt(d.scorable)}/${fmtInt(d.r.planned)}` : NA}
                  <div className="cell-sub">{coverageText(d)}</div>
                </td>
                <HeatCell v={d.syn} floor={FLOORS.syntax} />
                <HeatCell v={d.exe} floor={FLOORS.executable} />
                <HeatCell v={d.sem} floor={FLOORS.semantic} />
                <HeatCell v={d.over} floor={FLOORS.over} lowerIsBetter />
                <td className="mono">{fmtMs(num(d.r.avg_duration_ms))}</td>
                <td className="mono">{fmtInt(num(d.r.total_tokens))}</td>
                <td>{qualification(d)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="org-pq-cards">
        {data.map((d) => (
          <div key={d.key} className="org-pq-card">
            <div className="org-handoff-top">
              <strong className="mono-wrap">{d.r.model}</strong>
              {budgetBadges(d)}
              {qualification(d)}
            </div>
            <div className="cell-sub mono-wrap">
              {d.r.strategy} · {subtitle(d)}
            </div>
            <div className="cell-sub">
              {fmtInt(d.r.planned)} planned · {fmtInt(d.r.evaluable)} evaluable · {d.scorable !== null ? `${fmtInt(d.scorable)} scorable (${fmtPct01(d.coverage, 0)})` : `${coverageText(d)}`} · {fmtMs(num(d.r.avg_duration_ms))} avg ·{" "}
              {fmtInt(num(d.r.total_tokens))} tokens
            </div>
            <div className="org-pq-tiles">
              {(
                [
                  ["syntax_valid", d.syn, FLOORS.syntax, false],
                  ["executable_valid", d.exe, FLOORS.executable, false],
                  ["semantic_adequacy", d.sem, FLOORS.semantic, false],
                  ["over_orchestration", d.over, FLOORS.over, true],
                ] as const
              ).map(([label, v, floor, lower]) => (
                <div key={label} className={`org-pq-tile org-heat ${floorTone(v, floor, lower)}`} title={`${lower ? "≤" : "≥"} ${Math.round(floor * 100)}% planning floor`}>
                  <span className="org-pq-label">{label}</span>
                  <strong>{fmtPct01(v, 0)}</strong>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="legend-row">
        <span className="legend-item">
          <span className="legend-swatch org-heat-sw ok" /> meets floor
        </span>
        <span className="legend-item">
          <span className="legend-swatch org-heat-sw warn" /> within 10 pp
        </span>
        <span className="legend-item">
          <span className="legend-swatch org-heat-sw err" /> misses floor
        </span>
        <span className="legend-item">
          <span className="legend-swatch org-heat-sw null" /> not measured (null)
        </span>
      </div>
      {runs.map((r) => (
        <LazyDetails key={`cases-${r.run_id}-${r.strategy}-${r.model}`} summary={`Per-case results · ${r.model} · ${r.strategy} (${r.cases?.length ?? 0})`}>
          {() => (
            <GenericRecordTable
              rows={r.cases ?? []}
              preferred={["case_id", "split", "selected_pattern", "pattern", "syntax_valid", "executable_valid", "semantic_adequacy", "semantic_adequate", "over_orchestration", "over_orchestrated", "error_codes", "gold_pattern"]}
            />
          )}
        </LazyDetails>
      ))}
    </div>
  );
}

const V1_KEYS = ["v1", "historical", "before"];
const V2_KEYS = ["v2", "corrected", "after"];

interface VersionMetric {
  metric: string;
  v1: unknown;
  v2: unknown;
}

function versionMetrics(rec: Rec): { metrics: VersionMetric[]; rest: Rec } {
  const v1: Rec = {};
  const v2: Rec = {};
  const used = new Set<string>();
  for (const [k, v] of Object.entries(rec)) {
    const kl = k.toLowerCase();
    if (isRec(v) && V1_KEYS.includes(kl)) {
      Object.assign(v1, v);
      used.add(k);
    } else if (isRec(v) && V2_KEYS.includes(kl)) {
      Object.assign(v2, v);
      used.add(k);
    }
  }
  const re = /^(?:(.+?)[_-](v1|v2|historical|corrected)|(v1|v2|historical|corrected)[_-](.+))$/i;
  for (const [k, v] of Object.entries(rec)) {
    const m = re.exec(k);
    if (!m) continue;
    const base = m[1] ?? m[4];
    const ver = (m[2] ?? m[3]).toLowerCase();
    if (!base) continue;
    (ver === "v1" || ver === "historical" ? v1 : v2)[base] = v;
    used.add(k);
  }
  const names = unique([...Object.keys(v1), ...Object.keys(v2)]);
  const rest: Rec = {};
  for (const [k, v] of Object.entries(rec)) if (!used.has(k)) rest[k] = v;
  return { metrics: names.map((metric) => ({ metric, v1: v1[metric], v2: v2[metric] })), rest };
}

function polarity(metric: string): -1 | 0 | 1 {
  if (/(fail|error|malformed|miss|unknown|not_found|timeout|reject|invalid|violation|latency|token)/i.test(metric)) return -1;
  if (/(pass|success|valid_rate|accepted|accept|resolved|green)/i.test(metric)) return 1;
  return 0;
}

/** Per-case failure events the server evidenced from a run's own trace events, keyed `case@seed`. */
type Exposure = Record<string, Record<string, number>>;

/** Events that are failures (lower is better); `repaired_anchors` is a neutral recovery count. */
const FAILURE_EVENTS = ["tool_protocol_failures", "exact_anchor_misses"];

function exposureOf(v: unknown): Exposure | null {
  if (!isRec(v)) return null;
  const out: Exposure = {};
  for (const [cell, counts] of Object.entries(v)) {
    out[cell] = {};
    if (isRec(counts)) for (const [name, n] of Object.entries(counts)) if (typeof n === "number" && Number.isFinite(n)) out[cell][name] = n;
  }
  return out;
}

function exposureTotals(e: Exposure): Record<string, number> {
  const totals: Record<string, number> = {};
  for (const counts of Object.values(e)) for (const [name, n] of Object.entries(counts)) totals[name] = (totals[name] ?? 0) + n;
  return totals;
}

function failingCells(e: Exposure): number {
  return Object.values(e).filter((counts) => FAILURE_EVENTS.some((name) => (counts[name] ?? 0) > 0)).length;
}

/** The seeds a Gate 1 record covers: its `seeds` list, or the `@seed` suffix of any case label it carries. */
function recordSeeds(rec: Rec): number[] {
  const labels = [
    ...Object.keys(isRec(rec.historical_exposure) ? rec.historical_exposure : {}),
    ...Object.keys(isRec(rec.corrected_exposure) ? rec.corrected_exposure : {}),
    ...strList(rec.rescued_cases),
    ...strList(rec.regressed_cases),
    ...strList(rec.missing_cases),
  ];
  return uniqueSeeds(Array.isArray(rec.seeds) ? rec.seeds : [], labels.map(seedFromPairKey));
}

function metricText(metric: string, v: unknown): React.ReactNode {
  const n = num(v);
  if (n !== null && /(rate|coverage|share)/i.test(metric) && n >= 0 && n <= 1) return fmtPct01(n, 0);
  return cellText(v);
}

/** Keys the Gate 1 card renders itself; anything else falls through to the generic key/value view. */
const HARNESS_HANDLED = new Set([
  "run_id",
  "model",
  "split",
  "budget_mode",
  "seeds",
  "matched_pairs",
  "planned_pairs",
  "matched_coverage",
  "base_pass_rate",
  "arm_pass_rate",
  "delta_pp",
  "planned_delta_bounds_pp",
  "both_pass",
  "both_fail",
  "rescued_cases",
  "regressed_cases",
  "missing_cases",
  "historical_strategy",
  "corrected_strategy",
  "historical_exposure",
  "corrected_exposure",
  "historical_pass_rate",
  "corrected_pass_rate",
]);

function HarnessCard({ rec, index, knownCases, onPickTask }: { rec: Rec; index: number; knownCases: Set<string>; onPickTask: (caseId: string) => void }) {
  const hist = str(rec.historical_strategy);
  const corr = str(rec.corrected_strategy);
  const labelKey = ["pair", "name", "arm", "label", "comparison", "strategy", "id"].find((k) => str(rec[k]) !== null);
  const label = hist && corr ? `${hist} → ${corr}` : ((labelKey ? str(rec[labelKey]) : null) ?? `pair ${index + 1}`);
  const seeds = recordSeeds(rec);
  const histExp = exposureOf(rec.historical_exposure);
  const corrExp = exposureOf(rec.corrected_exposure);
  const { metrics, rest } = versionMetrics(rec);

  interface Row {
    key: string;
    label: string;
    v1: React.ReactNode;
    v2: React.ReactNode;
    delta: React.ReactNode;
    tone: string;
  }
  const rows: Row[] = [];
  for (const m of metrics) {
    if (/^(strategy|exposure)$/i.test(m.metric) || isRec(m.v1) || isRec(m.v2)) continue;
    const a = num(m.v1);
    const b = num(m.v2);
    const d = a !== null && b !== null ? b - a : null;
    const pol = polarity(m.metric);
    const asRate = /(rate|coverage|share)/i.test(m.metric) && a !== null && b !== null && a >= 0 && a <= 1 && b >= 0 && b <= 1;
    rows.push({
      key: m.metric,
      label: prettyKey(m.metric),
      v1: metricText(m.metric, m.v1),
      v2: metricText(m.metric, m.v2),
      delta: d === null ? NA : asRate ? fmtSigned(d * 100, 1, " pp") : fmtSigned(d, Number.isInteger(d) ? 0 : 2),
      tone: d === null || d === 0 || pol === 0 ? "" : d * pol > 0 ? "ok-text" : "err-text",
    });
  }
  if (histExp && corrExp) {
    const t1 = exposureTotals(histExp);
    const t2 = exposureTotals(corrExp);
    for (const name of unique([...FAILURE_EVENTS, ...Object.keys(t1), ...Object.keys(t2)])) {
      const a = t1[name] ?? 0;
      const b = t2[name] ?? 0;
      const failure = FAILURE_EVENTS.includes(name);
      rows.push({
        key: `exposure-${name}`,
        label: `${prettyKey(name)} (events)`,
        v1: fmtInt(a),
        v2: fmtInt(b),
        delta: fmtSigned(b - a, 0),
        tone: b === a || !failure ? "" : b < a ? "ok-text" : "err-text",
      });
    }
    const f1 = failingCells(histExp);
    const f2 = failingCells(corrExp);
    rows.push({
      key: "exposure-cells",
      label: "Cells with ≥1 evidenced failure",
      v1: `${f1}/${Object.keys(histExp).length}`,
      v2: `${f2}/${Object.keys(corrExp).length}`,
      delta: fmtSigned(f2 - f1, 0),
      tone: f1 === f2 ? "" : f2 < f1 ? "ok-text" : "err-text",
    });
  }

  const matched = pickNum(rec, "matched_pairs");
  const planned = pickNum(rec, "planned_pairs");
  const bounds = Array.isArray(rec.planned_delta_bounds_pp) ? rec.planned_delta_bounds_pp.filter((x): x is number => typeof x === "number") : [];
  const rescued = strList(rec.rescued_cases);
  const regressed = strList(rec.regressed_cases);
  const missing = strList(rec.missing_cases);
  const bothPass = pickNum(rec, "both_pass");
  const bothFail = pickNum(rec, "both_fail");
  const restScalars: Rec = {};
  const restNested: Rec = {};
  for (const [k, v] of Object.entries(rest)) {
    if (k === labelKey || HARNESS_HANDLED.has(k)) continue;
    (isScalarish(v) ? restScalars : restNested)[k] = v;
  }
  const cells = unique([...Object.keys(histExp ?? {}), ...Object.keys(corrExp ?? {})]).sort();
  const countText = (counts: Record<string, number> | undefined) => {
    const parts = Object.entries(counts ?? {}).map(([k, n]) => `${prettyKey(k)} ${n}`);
    return parts.length > 0 ? parts.join(", ") : "none";
  };

  return (
    <div className="org-iso-card">
      <div className="org-handoff-top">
        <strong className="mono-wrap">{label}</strong>
        <Badge tone="info">v1 → v2</Badge>
        {seeds.length > 0 && (
          <Badge tone="neutral" title="Seeds that were actually executed for this pair">
            seed {seeds.join(", ")}
          </Badge>
        )}
        {str(rec.model) && <Badge tone="neutral">{str(rec.model)}</Badge>}
        {str(rec.split) && <Badge tone="neutral">{str(rec.split)}</Badge>}
        {str(rec.run_id) && (
          <Badge tone="neutral" title="Run id">
            run {shortId(str(rec.run_id), 12)}
          </Badge>
        )}
      </div>
      {rows.length > 0 && (
        <div className="table-scroll">
          <table className="dense">
            <thead>
              <tr>
                <th>Metric</th>
                <th title="v1: historical harness">v1</th>
                <th title="v2: corrected harness (role transport and exact source rendering)">v2</th>
                <th title="v2 minus v1">Δ</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.key}>
                  <td className="mono">{row.label}</td>
                  <td className="mono">{row.v1}</td>
                  <td className="mono">{row.v2}</td>
                  <td className={`mono ${row.tone}`}>{row.delta}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(matched !== null || planned !== null) && (
        <div className="kv-grid">
          <KV
            label="Matched pairs"
            value={matched !== null && planned !== null ? `${matched} / ${planned} planned` : fmtInt(matched ?? planned)}
            title={pickNum(rec, "matched_coverage") !== null ? `${fmtPct01(pickNum(rec, "matched_coverage"), 0)} matched coverage` : undefined}
          />
          <KV label="Δ on matched pairs (pp)" value={<span className={deltaTone(pickNum(rec, "delta_pp"))}>{fmtSigned(pickNum(rec, "delta_pp"), 1)}</span>} title="Corrected minus historical, over matched evaluable pairs only" />
          {bounds.length === 2 && <KV label="Planned-pair bounds (pp)" value={`${fmtSigned(bounds[0], 1)} … ${fmtSigned(bounds[1], 1)}`} title="Δ if every missing planned pair were scored against (lower) or for (upper) the corrected arm" />}
          {bothPass !== null && bothFail !== null && <KV label="Both pass / both fail" value={`${bothPass} / ${bothFail}`} />}
        </div>
      )}
      {(rescued.length > 0 || regressed.length > 0) && (
        <>
          <TransitionBar
            label="Corrected versus historical"
            segs={[
              { key: "pp", label: "both pass", value: bothPass ?? 0, cls: "pp" },
              { key: "rescued", label: "rescued F→P", value: rescued.length, cls: "rescued" },
              { key: "regressed", label: "regressed P→F", value: regressed.length, cls: "regressed" },
              { key: "ff", label: "both fail", value: bothFail ?? 0, cls: "ff" },
            ]}
          />
          <div className="org-trans-lists">
            <TaskBadgeList ids={rescued} tone="ok" known={knownCases} onPick={onPickTask} />
            <TaskBadgeList ids={regressed} tone="err" known={knownCases} onPick={onPickTask} />
          </div>
        </>
      )}
      {missing.length > 0 && (
        <div className="cell-sub">
          Planned pairs that were not evaluable (retained as <span className="mono">null</span>, not failures): <span className="mono">{missing.join(", ")}</span>
        </div>
      )}
      {cells.length > 0 && (
        <LazyDetails summary={`Per-task evidenced failure events (${cells.length} cells)`}>
          {() => (
            <div className="table-scroll">
              <table className="dense">
                <thead>
                  <tr>
                    <th>Cell</th>
                    <th>v1 (historical)</th>
                    <th>v2 (corrected)</th>
                  </tr>
                </thead>
                <tbody>
                  {cells.map((c) => (
                    <tr key={c}>
                      <td className="mono">{c}</td>
                      <td className="mono">{countText(histExp?.[c])}</td>
                      <td className="mono">{countText(corrExp?.[c])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </LazyDetails>
      )}
      {Object.keys(restScalars).length > 0 && <GenericKV record={restScalars} />}
      {Object.keys(restNested).length > 0 && <GenericKV record={restNested} />}
    </div>
  );
}

function HarnessIsolation({ records, knownCases, onPickTask }: { records: Rec[]; knownCases: Set<string>; onPickTask: (caseId: string) => void }) {
  if (records.length === 0) {
    return <div className="empty-state compact">No harness-isolation pair has been recorded yet (Gate 1: v1 versus v2 on the dev regression tasks).</div>;
  }
  // Everything the intro states is read from the records: pairs, tasks and, above all, the seeds that were actually executed.
  const observed = uniqueSeeds(...records.map(recordSeeds));
  const missingSeeds = PREREGISTERED_PLANNING_SEEDS.filter((s) => !observed.includes(s));
  const pairs = unique(records.map((r) => (str(r.historical_strategy) && str(r.corrected_strategy) ? `${str(r.historical_strategy)} → ${str(r.corrected_strategy)}` : null)).filter((p): p is string => p !== null));
  const tasks = unique(
    records.flatMap((r) => [...Object.keys(isRec(r.historical_exposure) ? r.historical_exposure : {}), ...Object.keys(isRec(r.corrected_exposure) ? r.corrected_exposure : {})]).map(caseIdFromPairKey)
  ).sort();
  const seedPhrase = observed.length === 0 ? "at the recorded seeds (the response lists none)" : `at observed seed${observed.length === 1 ? "" : "s"} ${observed.join(", ")}`;
  return (
    <div className="main-stack">
      <p className="view-sub">
        Gate 1 pairs historical (v1) with corrected (v2) harness variants
        {pairs.length > 0 && (
          <>
            {" "}
            (
            {pairs.map((p, i) => (
              <React.Fragment key={p}>
                {i > 0 && ", "}
                <span className="mono">{p}</span>
              </React.Fragment>
            ))}
            )
          </>
        )}{" "}
        on the dev regression tasks{tasks.length > 0 ? ` (${tasks.join(", ")})` : ""} {seedPhrase}
        {observed.length > 0 && missingSeeds.length > 0 ? `; preregistered seed${missingSeeds.length === 1 ? "" : "s"} ${missingSeeds.join("/")} not executed` : ""}. It estimates the v2 harness bundle (role transport and exact source
        rendering), not the organization treatment, and is neither Gate 3 nor confirmatory data.
      </p>
      <div className="org-card-list wide">
        {records.map((rec, i) => (
          <HarnessCard key={i} rec={rec} index={i} knownCases={knownCases} onPickTask={onPickTask} />
        ))}
      </div>
    </div>
  );
}

function PreExecutionPanel({
  planning,
  harness,
  knownCases,
  onPickTask,
}: {
  planning: OrgPlanningRun[];
  harness: Rec[];
  knownCases: Set<string>;
  onPickTask: (caseId: string) => void;
}) {
  const [tab, setTab] = useState<"planning" | "harness">("planning");
  const [open, setOpen] = useState(true);
  return (
    <div className="card" id="org-preexec">
      <div className="view-head">
        <div>
          <h3 className="section-title" style={{ marginBottom: 4 }}>
            Evidence before execution
          </h3>
          <p className="view-sub">Can models design a valid, adequate organization at all (Gate 3), and how much of the old fixed-Hivo failure was harness protocol rather than organization (Gate 1)?</p>
        </div>
        <button type="button" className="btn btn-sm" aria-expanded={open} aria-controls="org-preexec-body" onClick={() => setOpen((o) => !o)}>
          {open ? "Collapse ▲" : "Expand ▼"}
        </button>
      </div>
      {open && (
        <div id="org-preexec-body" className="main-stack" style={{ marginTop: 12 }}>
          <Segmented
            label="Evidence before execution"
            value={tab}
            onChange={setTab}
            options={[
              { value: "planning", label: `Planning-Only Qualification Matrix · ${planning.length}` },
              { value: "harness", label: `Gate 1 Harness Isolation (v1 vs v2) · ${harness.length}` },
            ]}
          />
          {tab === "planning" ? <PlanningMatrix runs={planning} /> : <HarnessIsolation records={harness} knownCases={knownCases} onPickTask={onPickTask} />}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Section 2: side-by-side fixed vs dynamic organization graphs        */
/* ------------------------------------------------------------------ */

interface ArmEntry {
  key: string;
  arm: OrgTaskArm;
  info: ArmInfo;
}

function resolveArm(entries: ArmEntry[], pref: ArmPref | null, fallback: ArmEntry | null): ArmEntry | null {
  if (pref) {
    const exact = entries.find((e) => e.key === pref.key);
    if (exact) return exact;
    const sameRun = pref.runId ? entries.find((e) => e.arm.run_id === pref.runId && e.arm.strategy === pref.strategy) : undefined;
    if (sameRun) return sameRun;
    // E and E′ share a strategy id: only fall back by strategy within the same treatment.
    const byStrategy = entries.find((e) => e.arm.strategy === pref.strategy && (pref.exploratory === undefined || e.info.exploratory === pref.exploratory));
    if (byStrategy) return byStrategy;
  }
  return fallback;
}

function pickLeft(entries: ArmEntry[]): ArmEntry | null {
  return (
    entries.find((e) => !e.info.mixed && e.arm.strategy.includes("fixed_hivo")) ??
    entries.find((e) => !e.info.mixed && e.arm.strategy.includes("single_agent")) ??
    entries[0] ??
    null
  );
}

/** Opens on the preregistered adaptive arm (E, high) before the exploratory E′ or the static dynamic arms. */
function pickRight(entries: ArmEntry[], left: ArmEntry | null): ArmEntry | null {
  const candidates = entries.filter((e) => !e.info.mixed && e !== left);
  const byLetter = (letter: string) => candidates.find((e) => e.info.letter === letter);
  return byLetter("E") ?? byLetter("E′") ?? byLetter("D") ?? byLetter("C") ?? entries.find((e) => e.info.dynamic && e !== left) ?? entries.find((e) => e !== left) ?? null;
}

function TaskArmsTable({
  entries,
  leftKey,
  rightKey,
  onLeft,
  onRight,
  onTrace,
}: {
  entries: ArmEntry[];
  leftKey: string | null;
  rightKey: string | null;
  onLeft: (e: ArmEntry) => void;
  onRight: (e: ArmEntry) => void;
  onTrace: (e: ArmEntry) => void;
}) {
  return (
    <div className="table-scroll">
      <table className="dense org-table">
        <thead>
          <tr>
            <th>Arm</th>
            <th>Verified</th>
            <th>Organization</th>
            <th>Nodes</th>
            <th>Rejected</th>
            <th title="An admitted restructuring, or a redesign attempt the host did not admit">Restructured</th>
            <th>Duration</th>
            <th>Tokens</th>
            <th>Show</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((e) => {
            const restructure = restructureState(e.arm);
            // A designer was called even when its proposal never became an organization.
            const hasDesigner = e.info.dynamic || Boolean(e.arm.organization_trace?.designer_model);
            const directChosen = (e.arm.chose_direct || e.arm.selected_pattern === "direct") && hasDesigner;
            return (
              <tr key={e.key} className={e.key === leftKey || e.key === rightKey ? "row-selected" : ""}>
                <td className="mono">
                  <div className="org-arm-cell">
                    <ArmDot info={e.info} />
                    <strong>{e.info.displayArm}</strong>
                  </div>
                  <div className="cell-sub">
                    {e.arm.model} · run {shortId(e.arm.run_id, 6)}
                    {e.arm.seed != null ? ` · seed ${e.arm.seed}` : ""}
                  </div>
                  <ExploratoryBadge info={e.info} />
                </td>
                <td>
                  <OutcomeBadge success={e.arm.task_success} reason={e.arm.missing_reason} />
                </td>
                <td>
                  {directChosen ? (
                    <DirectBadge />
                  ) : e.arm.selected_pattern ? (
                    <Badge tone="info">{e.arm.selected_pattern}</Badge>
                  ) : hasDesigner ? (
                    <Badge
                      tone={e.arm.rejected_count > 0 ? "err" : "warn"}
                      title={e.arm.rejected_count > 0 ? "The designer ran, but every proposal was rejected by the host: no organization was admitted." : "The designer ran, but no organization was admitted for this cell."}
                    >
                      {e.arm.rejected_count > 0 ? "proposal rejected" : "designer not admitted"}
                    </Badge>
                  ) : (
                    <span className="na">fixed procedure</span>
                  )}
                </td>
                <td className="mono">{fmtInt(e.arm.nodes_count)}</td>
                <td className="mono">{fmtInt(e.arm.rejected_count)}</td>
                <td>
                  {restructure.admitted ? (
                    <Badge tone="purple">↻ yes</Badge>
                  ) : restructure.attempted ? (
                    <Badge tone="warn" wrap title="A redesign was requested after a failure, but the host did not admit a new organization: the original execution output was retained.">
                      redesign attempted, not admitted
                    </Badge>
                  ) : (
                    <span className="na">—</span>
                  )}
                </td>
                <td className="mono">{fmtMs(e.arm.duration_ms)}</td>
                <td className="mono">{fmtInt(e.arm.total_tokens)}</td>
                <td>
                  <div className="action-row">
                    <button type="button" className={`btn btn-sm ${e.key === leftKey ? "btn-primary" : ""}`} aria-pressed={e.key === leftKey} onClick={() => onLeft(e)}>
                      Left
                    </button>
                    <button type="button" className={`btn btn-sm ${e.key === rightKey ? "btn-primary" : ""}`} aria-pressed={e.key === rightKey} onClick={() => onRight(e)}>
                      Right
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => onTrace(e)} title="Open the recorded step-by-step events in Playground & Trace">
                      Trace →
                    </button>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function TaskInspectorSection({
  tasks,
  request,
  onOpenCaseTrace,
}: {
  tasks: OrgTaskOrganization[];
  request: { caseId: string; n: number } | null;
  onOpenCaseTrace: Props["onOpenCaseTrace"];
}) {
  const [category, setCategory] = useState(memory.category);
  const [split, setSplit] = useState(memory.split);
  const [caseId, setCaseId] = useState<string | null>(memory.caseId);
  const [leftPref, setLeftPref] = useState<ArmPref | null>(memory.left);
  const [rightPref, setRightPref] = useState<ArmPref | null>(memory.right);
  const [sel, setSel] = useState<{ side: Side; nodeId: string | null }>({ side: memory.side, nodeId: memory.nodeId });
  const inspectorRef = useRef<HTMLElement>(null);

  const setCaseSel = useCallback((id: string | null) => {
    memory.caseId = id;
    setCaseId(id);
  }, []);

  // A badge elsewhere on the page can ask for a specific task; relax the filters so it is reachable.
  const handledRequest = useRef(0);
  useEffect(() => {
    if (!request || request.n === handledRequest.current) return;
    const wanted = tasks.find((t) => t.case_id === request.caseId);
    if (!wanted) return;
    handledRequest.current = request.n;
    memory.category = "all";
    memory.split = "all";
    setCategory("all");
    setSplit("all");
    setCaseSel(wanted.case_id);
  }, [request, tasks, setCaseSel]);

  const categories = useMemo(() => unique(tasks.map((t) => t.category).filter(Boolean)).sort((a, b) => categoryRank(a) - categoryRank(b) || a.localeCompare(b)), [tasks]);
  const splits = useMemo(() => unique(tasks.map((t) => t.split)), [tasks]);
  const visible = useMemo(() => tasks.filter((t) => (category === "all" || t.category === category) && (split === "all" || t.split === split)), [tasks, category, split]);
  const task = visible.find((t) => t.case_id === caseId) ?? visible[0] ?? null;
  const taskIndex = task ? visible.findIndex((t) => t.case_id === task.case_id) : -1;

  const entries: ArmEntry[] = useMemo(
    () =>
      (task?.arms ?? [])
        .map((arm) => ({ key: armKey(arm), arm, info: armInfoOf(arm) }))
        .sort((a, b) => a.info.order - b.info.order || a.arm.model.localeCompare(b.arm.model) || (a.arm.seed ?? 0) - (b.arm.seed ?? 0)),
    [task]
  );
  const defaultLeft = useMemo(() => pickLeft(entries), [entries]);
  const left = resolveArm(entries, leftPref, defaultLeft);
  const rightResolved = resolveArm(entries, rightPref, pickRight(entries, left));

  const leftModel = useMemo(() => (left ? buildGraphModel(left.arm) : emptyGraph()), [left]);
  const rightModel = useMemo(() => (rightResolved ? buildGraphModel(rightResolved.arm) : emptyGraph()), [rightResolved]);

  const hasGraph = (side: Side) => Boolean(side === "left" ? left && leftModel.nodes.length > 0 : rightResolved && rightModel.nodes.length > 0);
  const otherSide: Side = sel.side === "left" ? "right" : "left";
  // Fall back to the other graph when the chosen side has nothing to inspect.
  const sideWithArm: Side = hasGraph(sel.side) ? sel.side : hasGraph(otherSide) ? otherSide : sel.side === "right" && rightResolved ? "right" : left ? "left" : "right";
  const activeEntry = sideWithArm === "left" ? left : rightResolved;
  const activeModel = sideWithArm === "left" ? leftModel : rightModel;
  const activeNodeId = sel.nodeId && activeModel.byId.has(sel.nodeId) ? sel.nodeId : defaultNodeId(activeModel);

  const chooseArm = (side: Side, e: ArmEntry) => {
    const pref: ArmPref = { key: e.key, strategy: e.arm.strategy, runId: e.arm.run_id, exploratory: e.info.exploratory };
    if (side === "left") {
      memory.left = pref;
      setLeftPref(pref);
    } else {
      memory.right = pref;
      setRightPref(pref);
    }
  };

  const selectNode = (side: Side, nodeId: string) => {
    memory.side = side;
    memory.nodeId = nodeId;
    setSel({ side, nodeId });
    window.requestAnimationFrame(() => {
      const el = inspectorRef.current;
      if (!el) return;
      if (el.getBoundingClientRect().top > window.innerHeight * 0.82) {
        const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        el.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      }
    });
  };

  // A run's trials are 1-based positions in its seed list, so the seed of the selected cell identifies the raw trace to open.
  const seedsByRun = useMemo(() => {
    const byRun = new Map<string, number[]>();
    for (const t of tasks) for (const a of t.arms) if (a.seed != null) byRun.set(a.run_id, uniqueSeeds(byRun.get(a.run_id), [a.seed]));
    return byRun;
  }, [tasks]);
  const openTrace = (e: ArmEntry | null) => {
    if (!e || !task) return;
    const seeds = seedsByRun.get(e.arm.run_id) ?? [];
    const at = e.arm.seed != null ? seeds.indexOf(e.arm.seed) : -1;
    onOpenCaseTrace(e.arm.run_id, task.case_id, e.arm.strategy, at >= 0 ? at + 1 : null);
  };

  const modelsInPlay = useMemo(() => {
    const roles = new Map<string, Set<string>>();
    const add = (label: string, role: string) => roles.set(label, (roles.get(label) ?? new Set<string>()).add(role));
    for (const e of entries) {
      const t = e.arm.organization_trace;
      if (t?.designer_model) add(modelLabel(t.designer_model, t.designer_reasoning_effort), "designer");
      if (t?.worker_model) add(t.worker_model, "worker");
      else if (!t?.designer_model && e.arm.model) add(e.arm.model, "worker");
      for (const n of t?.executed_nodes ?? []) {
        const role = (n.role ?? "").toLowerCase();
        if (n.model && !["designer", "planner"].includes(role)) add(modelLabel(n.model, n.reasoning_effort), role || "worker");
      }
    }
    return Array.from(roles.entries())
      .map(([label, set]) => ({ label, roles: Array.from(set) }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [entries]);

  const step = (delta: number) => {
    if (taskIndex < 0) return;
    const next = visible[(taskIndex + delta + visible.length) % visible.length];
    if (next) setCaseSel(next.case_id);
  };

  if (tasks.length === 0) {
    return (
      <div className="empty-state">
        No per-task organization trace has been recorded yet. Run the <span className="mono">organization_design</span> experiment to inspect fixed and dynamic organization graphs side by side.
      </div>
    );
  }

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h3 className="section-title" style={{ marginBottom: 4 }}>
              Section 2 · Side-by-side fixed vs dynamic organization graphs, per task
            </h3>
            <p className="view-sub">
              Pick a task, then compare how two arms organized the exact same work. Click any node to inspect its prompt, scopes, model, effort, handoffs and cost.
            </p>
          </div>
        </div>
        <div className="filter-bar">
          <FilterSelect
            id="org-cat"
            label="Task category"
            value={category}
            onChange={(v) => {
              memory.category = v;
              setCategory(v);
            }}
            options={[{ value: "all", label: "all categories" }, ...categories.map((c) => ({ value: c, label: `${c} (${tasks.filter((t) => t.category === c).length})` }))]}
          />
          <FilterSelect
            id="org-split"
            label="Split"
            value={split}
            onChange={(v) => {
              memory.split = v;
              setSplit(v);
            }}
            options={[{ value: "all", label: "all splits" }, ...splits.map((s) => ({ value: s, label: s }))]}
          />
          <div className="field filter-field grow">
            <label htmlFor="org-task">Task ({visible.length})</label>
            <select id="org-task" value={task?.case_id ?? ""} onChange={(e) => setCaseSel(e.target.value)} disabled={visible.length === 0}>
              {visible.length === 0 && <option value="">No task matches</option>}
              {visible.map((t) => (
                <option key={t.case_id} value={t.case_id}>
                  [{t.split}] {t.case_id} — {t.title} ({t.category})
                </option>
              ))}
            </select>
          </div>
          <div className="filter-check action-row">
            <button type="button" className="btn btn-sm" onClick={() => step(-1)} disabled={visible.length < 2} aria-label="Previous task">
              ‹ Prev
            </button>
            <button type="button" className="btn btn-sm" onClick={() => step(1)} disabled={visible.length < 2} aria-label="Next task">
              Next ›
            </button>
          </div>
        </div>
      </div>

      {!task ? (
        <div className="empty-state">No task matches the current category and split filters.</div>
      ) : (
        <>
          <div className="card org-brief">
            <div className="org-brief-head">
              <span className="mono">{task.case_id}</span>
              <Badge tone="neutral">{task.split}</Badge>
              <Badge tone="info">{task.category}</Badge>
              <strong>{task.title}</strong>
            </div>
            <div className="org-rel">
              <span className="kv-k">Public task brief</span>
              {task.task ? <pre className="org-brief-pre">{task.task}</pre> : <div className="cell-sub">No public brief was recorded for this task.</div>}
            </div>
            <div className="org-rel">
              <span className="kv-k">Models &amp; reasoning profiles in play</span>
              <div className="tag-row">
                {modelsInPlay.length === 0 ? (
                  <span className="cell-sub">none recorded</span>
                ) : (
                  modelsInPlay.map((m) => (
                    <span key={m.label} className="tag org-model-tag" title={`Used by roles: ${m.roles.join(", ")}`}>
                      <strong>{m.label}</strong> <span className="neutral-text">· {m.roles.join(", ")}</span>
                    </span>
                  ))
                )}
              </div>
            </div>
            <TaskArmsTable
              entries={entries}
              leftKey={left?.key ?? null}
              rightKey={rightResolved?.key ?? null}
              onLeft={(e) => chooseArm("left", e)}
              onRight={(e) => chooseArm("right", e)}
              onTrace={(e) => openTrace(e)}
            />
          </div>

          <div className="card">
            <div className="filter-bar" style={{ margin: "0 0 10px" }}>
              <div className="field filter-field grow">
                <label htmlFor="org-left">Left arm</label>
                <select id="org-left" value={left?.key ?? ""} onChange={(e) => { const hit = entries.find((x) => x.key === e.target.value); if (hit) chooseArm("left", hit); }}>
                  {entries.map((e) => (
                    <option key={e.key} value={e.key}>
                      {e.info.letter} · {e.info.displayArm} · {e.arm.model}
                      {e.arm.seed != null ? ` · seed ${e.arm.seed}` : ""}
                    </option>
                  ))}
                </select>
              </div>
              <div className="filter-check">
                <button
                  type="button"
                  className="btn btn-sm"
                  title="Swap the two sides"
                  onClick={() => {
                    if (left && rightResolved) {
                      chooseArm("left", rightResolved);
                      chooseArm("right", left);
                    }
                  }}
                  disabled={!left || !rightResolved}
                >
                  ⇄ Swap
                </button>
              </div>
              <div className="field filter-field grow">
                <label htmlFor="org-right">Right arm</label>
                <select id="org-right" value={rightResolved?.key ?? ""} onChange={(e) => { const hit = entries.find((x) => x.key === e.target.value); if (hit) chooseArm("right", hit); }}>
                  {entries.map((e) => (
                    <option key={e.key} value={e.key}>
                      {e.info.letter} · {e.info.displayArm} · {e.arm.model}
                      {e.arm.seed != null ? ` · seed ${e.arm.seed}` : ""}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <OrgLegend />
          </div>

          <div className="org-compare" id="org-graphs">
            <OrgGraphPanel
              side="left"
              arm={left?.arm ?? null}
              model={leftModel}
              selectedId={sideWithArm === "left" ? activeNodeId : null}
              onSelectNode={(id) => selectNode("left", id)}
              onOpenTrace={() => openTrace(left)}
            />
            <OrgGraphPanel
              side="right"
              arm={rightResolved?.arm ?? null}
              model={rightModel}
              selectedId={sideWithArm === "right" ? activeNodeId : null}
              onSelectNode={(id) => selectNode("right", id)}
              onOpenTrace={() => openTrace(rightResolved)}
            />
          </div>

          {activeEntry && (
            <OrgInspector
              ref={inspectorRef}
              task={task}
              side={sideWithArm}
              arm={activeEntry.arm}
              model={activeModel}
              nodeId={activeNodeId}
              onSelectNode={(id) => selectNode(sideWithArm, id)}
              onOpenTrace={() => openTrace(activeEntry)}
              onBackToGraphs={() => scrollToId("org-graphs")}
            />
          )}
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* View                                                                */
/* ------------------------------------------------------------------ */

export function OrganizationDesignView({ onOpenCaseTrace, onOpenRun }: Props) {
  const { data, error, loading, reload } = useApi<OrganizationDesignResponse>("/api/organization-design");
  const [request, setRequest] = useState<{ caseId: string; n: number } | null>(null);

  const comparisons = data?.benchmark_comparisons ?? [];
  const planning = data?.planning_runs ?? [];
  const harness = (data?.harness_isolation ?? []).filter(isRec);
  const tasks = data?.task_organizations ?? [];
  const knownCases = useMemo(() => new Set(tasks.map((t) => t.case_id)), [tasks]);

  const pickTask = useCallback((caseId: string) => {
    setRequest((r) => ({ caseId, n: (r?.n ?? 0) + 1 }));
    window.setTimeout(() => scrollToId("org-section-2"), 30);
  }, []);

  return (
    <div className="main-stack org-view">
      <div className="card">
        <div className="view-head">
          <div>
            <h2 className="view-title">Organization Design · Experiment 6</h2>
            <p className="view-sub">
              Can task-adaptive organization design beat both a single agent and fixed Hivo on independently verified success at matched resources? The designer and its recovery are the treatments; the worker
              profile, public input, tools and sealed scoring are held fixed. Choosing a one-node <span className="mono">direct</span> plan counts as a good design, not as a failure to orchestrate.
            </p>
          </div>
          <div className="action-row">
            <button type="button" className="btn btn-sm" onClick={() => scrollToId("org-section-1")}>
              1 · Arm comparison
            </button>
            <button type="button" className="btn btn-sm" onClick={() => scrollToId("org-section-2")}>
              2 · Graph inspector
            </button>
            <button type="button" className="btn btn-sm" onClick={reload} disabled={loading}>
              Refresh
            </button>
          </div>
        </div>
      </div>

      <LoadState loading={loading && !data} error={error} what="organization design evidence" onRetry={reload} />

      {data && comparisons.length === 0 && planning.length === 0 && tasks.length === 0 && harness.length === 0 && (
        <div className="empty-state">
          No Experiment 6 evidence has been recorded yet. Run <span className="mono">planning_qualification</span> and the five-arm <span className="mono">organization_design</span> experiment, then refresh.
        </div>
      )}

      {data && (
        <>
          <div id="org-section-1">
            <ArmComparisonSection rows={comparisons} tasks={tasks} knownCases={knownCases} onPickTask={pickTask} onOpenRun={onOpenRun} />
          </div>
          <PreExecutionPanel planning={planning} harness={harness} knownCases={knownCases} onPickTask={pickTask} />
          <div id="org-section-2">
            <TaskInspectorSection tasks={tasks} request={request} onOpenCaseTrace={onOpenCaseTrace} />
          </div>
        </>
      )}
    </div>
  );
}
