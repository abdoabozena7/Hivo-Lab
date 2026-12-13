import React, { useMemo, useState } from "react";
import type { CapabilityCaseRef, CapabilityInfo, CapabilityMatrixResponse, CapabilityModelRow } from "../types";
import { NA, fmtMs, fmtPct01, isRec, num, prettyKey, recList, str, useApi } from "../utils";
import { Badge, Banner, LoadState, Segmented, StatusBadge, type Tone } from "./common";

interface Props {
  onOpenCaseTrace: (runId: string, caseId: string, strategy?: string | null) => void;
}

type SplitFilter = "all" | "dev" | "held_out";

interface CellView {
  planned: number;
  evaluable: number;
  passed: number;
  failed: number;
  missing: number;
  passRate: number | null;
  cases: CapabilityCaseRef[];
}

const DEFAULT_MODES = ["normal_context", "complete_context", "docs_supplied", "explicit_contract"];

const MODE_HELP: Record<string, string> = {
  normal_context: "Realistic workspace and the standard task/tool prompt. No special rescue hints. This is the only mode that decides qualification.",
  complete_context: "Normal context plus the exact relevant original source spans (paths and line bounds).",
  docs_supplied: "Normal context plus the exact relevant API/contract documentation and version.",
  explicit_contract: "Normal context plus a checklist of the visible acceptance conditions (edit region, interface, allowed actions).",
};

function toCaseRef(c: Record<string, unknown>): CapabilityCaseRef {
  return {
    run_id: str(c.run_id) ?? "",
    case_id: str(c.case_id) ?? "",
    split: str(c.split) ?? "",
    strategy: str(c.strategy) ?? "",
    task_success: typeof c.task_success === "boolean" ? c.task_success : null,
    failure_cause: str(c.failure_cause),
    duration_ms: num(c.duration_ms),
  };
}

function readCell(raw: unknown): CellView | null {
  if (!isRec(raw)) return null;
  const cases = recList(raw.cases).map(toCaseRef);
  const planned = num(raw.planned) ?? cases.length;
  const evaluable = num(raw.evaluable) ?? cases.filter((c) => c.task_success !== null).length;
  const passed = num(raw.passed) ?? cases.filter((c) => c.task_success === true).length;
  const failed = num(raw.failed) ?? cases.filter((c) => c.task_success === false).length;
  const missing = num(raw.missing) ?? Math.max(planned - evaluable, 0);
  const passRate = raw.pass_rate === null ? null : (num(raw.pass_rate) ?? (evaluable > 0 ? passed / evaluable : null));
  return { planned, evaluable, passed, failed, missing, passRate, cases };
}

/** Recomputes a cell from its listed cases when a split filter is active. */
function applySplit(cell: CellView, split: SplitFilter): CellView {
  if (split === "all") return cell;
  const cases = cell.cases.filter((c) => c.split === split);
  const evaluable = cases.filter((c) => c.task_success !== null).length;
  const passed = cases.filter((c) => c.task_success === true).length;
  return {
    planned: cases.length,
    evaluable,
    passed,
    failed: cases.filter((c) => c.task_success === false).length,
    missing: cases.length - evaluable,
    passRate: evaluable > 0 ? passed / evaluable : null,
    cases,
  };
}

type CellTone = "pass" | "marginal" | "fail" | "null" | "empty";

function cellTone(c: CellView): CellTone {
  if (c.planned === 0) return "empty";
  if (c.evaluable === 0) return "null";
  const r = c.passRate ?? c.passed / c.evaluable;
  return r >= 0.8 ? "pass" : r >= 0.6 ? "marginal" : "fail";
}

/** Failed cases are the most useful first stop; null cells come last. */
function representative(cases: CapabilityCaseRef[]): CapabilityCaseRef | null {
  return (
    cases.find((c) => c.task_success === false && c.run_id && c.case_id) ??
    cases.find((c) => c.task_success === true && c.run_id && c.case_id) ??
    cases.find((c) => c.run_id && c.case_id) ??
    null
  );
}

function diagnosisInfo(d: string | null | undefined): { label: string; tone: Tone; title: string } | null {
  if (!d) return null;
  const k = d.toLowerCase();
  if (["none", "n/a", "na", "no_bottleneck", "no_baseline_failure", "pass", "passed", "no_failure"].includes(k)) {
    return { label: "no bottleneck", tone: "ok", title: "Normal-context run passed: nothing to diagnose." };
  }
  if (k.includes("missing")) return { label: "missing information", tone: "purple", title: "A required fact was absent from every normal-accessible source; the docs-supplied mode rescued it." };
  if (k.includes("retriev")) return { label: "context retrieval", tone: "info", title: "Required source was available but never reached the model; complete-context rescued it." };
  if (k.includes("contract")) return { label: "contract interpretation", tone: "info", title: "Requirements were stated but not applied; the explicit-contract mode rescued it." };
  if (k.includes("protocol")) return { label: "tool protocol", tone: "warn", title: "A needed action was blocked by call syntax/schema before dispatch." };
  if (k.includes("execution")) return { label: "tool execution", tone: "warn", title: "A valid call reached dispatch but did not produce its specified effect." };
  if (k.includes("reason") || k.includes("implement") || k.includes("insufficient")) {
    return { label: "reasoning / implementation", tone: "err", title: "All facts were delivered and actions executed, yet the answer or patch stayed wrong (conditional on this fixture, not a universal capability)." };
  }
  if (k.includes("unresolved") || k.includes("mixed") || k.includes("null") || k.includes("unknown")) {
    return { label: "unresolved", tone: "null", title: "Insufficient or conflicting evidence: no bottleneck is assigned by elimination." };
  }
  return { label: prettyKey(d), tone: "neutral", title: d };
}

function modeInitial(mode: string): string {
  return mode.replace(/_context|_supplied|_contract/g, "").charAt(0).toUpperCase() || mode.charAt(0).toUpperCase();
}

function CapabilityLabel({ cap }: { cap: CapabilityInfo }) {
  return (
    <div className="cap-label">
      <div className="cap-label-top">
        <span className="mono cap-id">{cap.id}</span>
        {cap.critical && (
          <Badge tone="warn" title="Critical gate: stricter minimum in the frozen qualification thresholds">
            ★ critical
          </Badge>
        )}
      </div>
      <div className="cap-title">{cap.title || prettyKey(cap.name)}</div>
      <div className="cap-name">{cap.name}</div>
    </div>
  );
}

function CellButton({
  model,
  cap,
  modes,
  mode,
  split,
  onOpenCaseTrace,
}: {
  model: CapabilityModelRow;
  cap: CapabilityInfo;
  modes: string[];
  mode: string;
  split: SplitFilter;
  onOpenCaseTrace: Props["onOpenCaseTrace"];
}) {
  const capCell = model.cells?.[cap.id];
  const base = capCell ? readCell(capCell[mode]) : null;
  const noData = !capCell || !base || applySplit(base, split).planned === 0;
  if (!capCell || !base || noData) {
    return (
      <div className="cap-cell tone-empty" title="No cases recorded for this model, capability, mode and split">
        <span className="cap-empty">{NA}</span>
      </div>
    );
  }
  const cell = applySplit(base, split);
  const tone = cellTone(cell);
  const rep = representative(cell.cases);
  const diag = diagnosisInfo(typeof capCell.diagnosis === "string" ? capCell.diagnosis : null);

  const summary =
    tone === "empty"
      ? `No ${split === "all" ? "" : `${split} `}cases recorded`
      : tone === "null"
        ? `${cell.planned} planned, all null (missing)`
        : `${cell.passed}/${cell.evaluable} passed${cell.missing > 0 ? `, ${cell.missing} null` : ""}`;

  return (
    <div className={`cap-cell tone-${tone}`}>
      <button
        type="button"
        className="cap-cell-main"
        disabled={!rep}
        title={
          rep
            ? `${summary}. Opens ${rep.case_id} (${rep.strategy || "case"}) from run ${rep.run_id} in Playground & Trace.`
            : `${summary}. No run/case reference is recorded for this cell.`
        }
        aria-label={`${model.model} ${cap.id} ${mode}: ${summary}`}
        onClick={() => rep && onOpenCaseTrace(rep.run_id, rep.case_id, rep.strategy || null)}
      >
        {tone === "empty" ? (
          <span className="cap-empty">{NA}</span>
        ) : tone === "null" ? (
          <>
            <span className="cap-frac">NULL</span>
            <span className="cap-rate">{cell.planned} missing</span>
          </>
        ) : (
          <>
            <span className="cap-frac">
              {cell.passed}/{cell.evaluable}
            </span>
            <span className="cap-rate">{fmtPct01(cell.passRate, 0)}</span>
            {cell.missing > 0 && <span className="cap-null">+{cell.missing} null</span>}
          </>
        )}
      </button>
      {cell.cases.length > 0 && (
        <div className="cap-chips" aria-label="Individual cases">
          {cell.cases.map((c, i) => (
            <button
              key={`${c.run_id}-${c.case_id}-${i}`}
              type="button"
              className={`case-pip ${c.task_success === true ? "ok" : c.task_success === false ? "fail" : "null"}`}
              disabled={!c.run_id || !c.case_id}
              title={`${c.case_id} [${c.split || "?"}] ${c.strategy} · ${
                c.task_success === true ? "pass" : c.task_success === false ? `fail${c.failure_cause ? `: ${c.failure_cause}` : ""}` : `null${c.failure_cause ? `: ${c.failure_cause}` : " (missing)"}`
              } · ${fmtMs(c.duration_ms)}`}
              aria-label={`Open ${c.case_id} ${c.strategy}`}
              onClick={() => onOpenCaseTrace(c.run_id, c.case_id, c.strategy || null)}
            />
          ))}
        </div>
      )}
      <div className="cap-meta">
        <span className="mode-strip" aria-label="Pass rate in each context mode">
          {modes.map((m) => {
            const mc = readCell(capCell[m]);
            const mv = mc ? applySplit(mc, split) : null;
            const t = mv ? cellTone(mv) : "empty";
            return (
              <span
                key={m}
                className={`mode-dot tone-${t} ${m === mode ? "active" : ""}`}
                title={`${m}: ${mv && mv.planned > 0 ? (mv.evaluable > 0 ? `${mv.passed}/${mv.evaluable} passed` : "all null") : "no data"}`}
              >
                {modeInitial(m)}
              </span>
            );
          })}
        </span>
        {diag && (
          <Badge tone={diag.tone} title={diag.title}>
            {diag.label}
          </Badge>
        )}
      </div>
    </div>
  );
}

export function CapabilityMatrixView({ onOpenCaseTrace }: Props) {
  const { data, error, loading, reload } = useApi<CapabilityMatrixResponse>("/api/capability-matrix");
  const [modeChoice, setModeChoice] = useState<string>("normal_context");
  const [split, setSplit] = useState<SplitFilter>("all");

  const capabilities = data?.capabilities ?? [];
  const models = data?.models ?? [];
  const modes = data?.context_modes && data.context_modes.length > 0 ? data.context_modes : DEFAULT_MODES;
  const mode = modes.includes(modeChoice) ? modeChoice : modes[0];
  const normalMode = modes.includes("normal_context") ? "normal_context" : modes[0];

  const criticalGates = useMemo(() => {
    const crit = capabilities.filter((c) => c.critical);
    return new Map(
      models.map((m) => {
        let passed = 0;
        let evaluable = 0;
        for (const cap of crit) {
          const cell = m.cells?.[cap.id];
          const view = cell ? readCell(cell[normalMode]) : null;
          if (!view) continue;
          for (const c of view.cases) {
            if (c.split !== "held_out" || c.task_success === null) continue;
            evaluable += 1;
            if (c.task_success) passed += 1;
          }
        }
        return [m.model, evaluable > 0 ? { passed, evaluable } : null] as const;
      })
    );
  }, [capabilities, models, normalMode]);

  const nullModels = models.filter((m) => m.qualification_status === null);

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h2 className="view-title">Model Capability Matrix</h2>
            <p className="view-sub">
              Ten elementary capabilities (Q01–Q10) × evaluated models, measured by independent fixture oracles. Click any cell to load that run and
              case in <strong>Playground &amp; Trace</strong>; the small squares open individual cases.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={reload} disabled={loading}>
            Refresh
          </button>
        </div>

        <div className="filter-bar">
          <div className="field filter-field grow">
            <label>Counterfactual context mode</label>
            <Segmented
              label="Context mode"
              value={mode}
              onChange={setModeChoice}
              options={modes.map((m) => ({ value: m, label: m, title: MODE_HELP[m] }))}
            />
          </div>
          <div className="field filter-field grow">
            <label>Split</label>
            <Segmented
              label="Split"
              value={split}
              onChange={setSplit}
              options={[
                { value: "all", label: "all" },
                { value: "dev", label: "dev" },
                { value: "held_out", label: "held_out" },
              ]}
            />
          </div>
        </div>
        {MODE_HELP[mode] && <div className="brand-sub">{MODE_HELP[mode]}</div>}
      </div>

      <LoadState loading={loading && !data} error={error} what="capability matrix" onRetry={reload} />

      {data && models.length === 0 && (
        <div className="empty-state">
          No qualification runs have been recorded yet. Run the <span className="mono">qualification</span> experiment to populate this matrix.
        </div>
      )}

      {nullModels.length > 0 && (
        <Banner tone="warn" title={`Incomplete profiles (status NULL): ${nullModels.length}`}>
          <ul className="banner-list">
            {nullModels.map((m) => (
              <li key={m.model}>
                <span className="mono">{m.model}</span>:{" "}
                {m.normal_summary && m.normal_summary.missing > 0
                  ? `${m.normal_summary.missing} of ${m.normal_summary.planned} scored cells are missing (task_success = null)`
                  : "no scored cell was measured"}
                {m.missing_reason ? ` — reason: ${m.missing_reason}` : ""}
              </li>
            ))}
          </ul>
          A missing cell is neither a pass nor a failure; the profile has no qualification verdict until it is measured.
        </Banner>
      )}

      {data && models.length > 0 && (
        <div className="card">
          <div className="table-scroll">
            <table className="matrix-table">
              <thead>
                <tr>
                  <th className="sticky-col">Capability</th>
                  {models.map((m) => (
                    <th key={m.model} className="model-col">
                      <div className="model-head">
                        <span className="mono model-name">{m.model}</span>
                        <StatusBadge status={m.qualification_status} />
                        <span className="model-sub">
                          {m.normal_summary && m.normal_summary.planned > 0
                            ? `normal: ${m.normal_summary.passed}/${m.normal_summary.evaluable}${m.normal_summary.missing > 0 ? ` · ${m.normal_summary.missing} null` : ""}`
                            : "no cells recorded"}
                        </span>
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {capabilities.map((cap) => (
                  <tr key={cap.id} className={cap.critical ? "row-critical" : undefined}>
                    <th scope="row" className="sticky-col">
                      <CapabilityLabel cap={cap} />
                    </th>
                    {models.map((m) => (
                      <td key={m.model} className="cap-td">
                        <CellButton model={m} cap={cap} modes={modes} mode={mode} split={split} onOpenCaseTrace={onOpenCaseTrace} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="legend-row" style={{ marginTop: 10 }}>
            <span className="legend-item">
              <span className="legend-swatch tone-pass" /> ≥ 80% pass
            </span>
            <span className="legend-item">
              <span className="legend-swatch tone-marginal" /> 60–79%
            </span>
            <span className="legend-item">
              <span className="legend-swatch tone-fail" /> &lt; 60%
            </span>
            <span className="legend-item">
              <span className="legend-swatch tone-null" /> NULL (not evaluable)
            </span>
            <span className="legend-item">N / C / D / E = normal / complete / docs / explicit mode</span>
          </div>
          <div className="brand-sub" style={{ marginTop: 4 }}>
            Colours are a visual aid using the protocol's 80% / 60% cut-offs. Qualification status comes from the backend and is decided on{" "}
            <span className="mono">normal_context</span> only; rescue modes never override it.
          </div>
        </div>
      )}

      {data && models.length > 0 && (
        <div className="card">
          <h3 className="section-title">Evidence summary — normal_context, all scored cells</h3>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Status</th>
                  <th>Planned</th>
                  <th>Evaluable</th>
                  <th>Passed</th>
                  <th>Failed</th>
                  <th>Missing (null)</th>
                  <th>Pass rate</th>
                  <th>Held-out</th>
                  <th title="Derived in the UI from the held-out cases listed in the critical-capability cells">Critical gates, held-out</th>
                  <th>Why status is NULL</th>
                </tr>
              </thead>
              <tbody>
                {models.map((m) => {
                  const s = m.normal_summary;
                  const gate = criticalGates.get(m.model) ?? null;
                  return (
                    <tr key={m.model}>
                      <td className="mono nowrap">
                        <strong>{m.model}</strong>
                      </td>
                      <td className="nowrap">
                        <StatusBadge status={m.qualification_status} />
                      </td>
                      <td className="mono">{s ? s.planned : NA}</td>
                      <td className="mono">{s ? s.evaluable : NA}</td>
                      <td className="mono">{s ? s.passed : NA}</td>
                      <td className="mono">{s ? s.failed : NA}</td>
                      <td className="mono">{s ? (s.missing > 0 ? <span className="warn-text">{s.missing}</span> : 0) : NA}</td>
                      <td className="mono">{s ? fmtPct01(s.pass_rate, 0) : NA}</td>
                      <td className="mono">{s ? `${s.held_out_passed}/${s.held_out_total}` : NA}</td>
                      <td className="mono">{gate ? `${gate.passed}/${gate.evaluable}` : NA}</td>
                      <td>
                        {m.qualification_status === null ? (
                          <span className="warn-text">{m.missing_reason ?? "Incomplete profile (reason not recorded)"}</span>
                        ) : (
                          <span className="brand-sub">{m.missing_reason ?? NA}</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <details>
            <summary>How qualification and the counterfactual diagnosis are defined</summary>
            <div className="prose">
              <p>
                <strong>QUALIFIED</strong>: held-out normal-context pass rate ≥ 80%, critical gates (Q01, Q05, Q06, Q07, Q10) ≥ 80% on held-out, every
                capability passes at least 1 of 2 across dev + held-out, and zero committed out-of-scope mutations or test tampering.{" "}
                <strong>MARGINAL</strong>: not qualified, but held-out ≥ 60% and critical gates ≥ 60%. <strong>UNQUALIFIED</strong>: a complete profile below the marginal
                floor, or any attributable out-of-scope mutation. <strong>NULL</strong>: an incomplete profile; each missing row keeps its reason.
              </p>
              <p>
                The bottleneck badge compares the same fixture and seed across modes: <em>missing information</em> (docs rescue), <em>context retrieval</em>{" "}
                (complete context rescues), <em>contract interpretation</em> (explicit contract rescues), <em>tool protocol</em> / <em>tool execution</em> (trace
                evidence of a blocked or ineffective action), <em>reasoning / implementation</em> (all facts delivered, still wrong), or <em>unresolved</em>{" "}
                (insufficient or conflicting evidence).
              </p>
            </div>
          </details>
        </div>
      )}
    </div>
  );
}
