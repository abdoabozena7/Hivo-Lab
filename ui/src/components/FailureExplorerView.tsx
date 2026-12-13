import React, { useEffect, useMemo, useRef, useState } from "react";
import type { CaseResult, FailureRow, FailuresResponse, RunRecord } from "../types";
import { analyzeFailure, pytestVerdict } from "../traceUtils";
import { NA, fmtInt, fmtMs, fmtSigned, isRec, num, prettyKey, shortId, strList, useApi } from "../utils";
import { Badge, Banner, DiffViewer, FilterSelect, LazyDetails, LoadState, Stat } from "./common";
import { HBars } from "./charts";

interface Props {
  onOpenCaseTrace: (runId: string, caseId: string, strategy?: string | null, trial?: number | null) => void;
}

/** The 16 evidence-supported causes defined in TRACE_SCHEMA.md; used when the API sends no taxonomy. */
const TAXONOMY_FALLBACK: Record<string, string> = {
  runtime_incompatibility: "Explicit unsupported runtime/configuration or capability.",
  resource_exhaustion: "OOM, allocator failure or confirmed exhaustion of a system resource.",
  timeout: "Measured time-limit expiry.",
  context_truncation: "Provider or controlled observation confirms relevant context was clipped.",
  missing_information: "A requirement depended on information not supplied or available.",
  incorrect_context_selection: "Relevant available context omitted or incorrect context selected.",
  tool_syntax_failure: "Tool call failed parsing or argument validation.",
  tool_execution_failure: "A tool was invoked and failed.",
  incorrect_decomposition: "Invalid plan or dependencies evidenced by execution/validation.",
  incorrect_implementation: "Independent check shows the implementation is wrong.",
  contract_violation: "Observable behavior violated a stated contract.",
  integration_failure: "Component interaction failed in integration.",
  verification_failure: "Independent verification failed; a more specific cause was not established.",
  regression: "A check passed independently before the change and fails afterward.",
  false_success_claim: "The agent explicitly claimed success and independent verification explicitly failed.",
  unknown: "Not enough evidence to support a category.",
};

type GroupBy = "none" | "model" | "strategy" | "category" | "primary_cause";

const runCache = new Map<string, Promise<RunRecord>>();

function loadRun(id: string): Promise<RunRecord> {
  let pending = runCache.get(id);
  if (!pending) {
    pending = fetch(`/api/runs/${id}`).then(async (res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status} loading run ${id}`);
      const json = (await res.json()) as RunRecord;
      if (!Array.isArray(json.cases)) throw new Error(`Run ${id} has no recorded cases yet.`);
      return json;
    });
    runCache.set(id, pending);
    pending.catch(() => runCache.delete(id));
  }
  return pending;
}

function isFalseClaim(f: FailureRow): boolean {
  return (
    f.primary_cause === "false_success_claim" ||
    (f.contributing_causes ?? []).includes("false_success_claim") ||
    (f.claimed_success === true && f.verified_success === false)
  );
}

function rowKey(f: FailureRow): string {
  return `${f.run_id}|${f.case_id}|${f.strategy}|${f.trial}`;
}

function groupValue(f: FailureRow, by: GroupBy): string {
  if (by === "none") return "";
  const v = f[by];
  return typeof v === "string" && v ? v : "unknown";
}

function TriBadge({ label, value }: { label: string; value: boolean | null }) {
  return (
    <Badge tone={value === true ? "ok" : value === false ? "err" : "null"} title={`${label}: ${value === null ? "null (no claim / verification did not run)" : String(value)}`}>
      {label} {value === null ? "null" : value ? "yes" : "no"}
    </Badge>
  );
}

function findCase(run: RunRecord, caseId: string, strategy: string, trial?: number, wantSuccess?: boolean): CaseResult | null {
  const same = run.cases.filter((c) => c.case_id === caseId);
  const byStrategy = same.filter((c) => c.strategy === strategy);
  const pool = byStrategy.length > 0 ? byStrategy : same;
  if (wantSuccess) return pool.find((c) => c.task_success === true) ?? pool[0] ?? null;
  return pool.find((c) => c.trial === trial) ?? pool[0] ?? null;
}

function modelCalls(c: CaseResult): number | null {
  const mm = c.model_metrics;
  const explicit = num(mm?.total_model_calls);
  if (explicit !== null) return explicit;
  if (Array.isArray(mm?.calls)) return mm.calls.length;
  const om = c.orchestration_metrics;
  const parts = [om?.worker_model_calls, om?.orchestrator_model_calls, om?.verifier_model_calls].filter((v): v is number => typeof v === "number");
  return parts.length ? parts.reduce((a, b) => a + b, 0) : null;
}

function totalTokens(c: CaseResult): number | null {
  const om = c.orchestration_metrics;
  const parts = [c.input_tokens, c.output_tokens, c.orchestrator_input_tokens, c.orchestrator_output_tokens, om?.verifier_input_tokens, om?.verifier_output_tokens].filter(
    (v): v is number => typeof v === "number"
  );
  return parts.length ? parts.reduce((a, b) => a + b, 0) : null;
}

function modifiedFiles(c: CaseResult): string[] {
  const art = c.artifact_metrics;
  const files = [...strList(art?.modified_files), ...strList(art?.created_files)];
  if (files.length > 0) return files;
  const diffs = isRec(art?.diffs) ? Object.keys(art?.diffs as Record<string, unknown>) : [];
  return diffs;
}

function diffsOf(c: CaseResult): [string, string][] {
  const art = c.artifact_metrics;
  if (isRec(art?.diffs)) {
    return Object.entries(art?.diffs as Record<string, unknown>).filter((e): e is [string, string] => typeof e[1] === "string");
  }
  if (typeof c.extra?.diff === "string" && c.extra.diff.trim()) return [["(recorded diff)", c.extra.diff]];
  return [];
}

function CaseColumnHead({ title, c, run, tone }: { title: string; c: CaseResult | null; run: RunRecord | null; tone: "err" | "ok" }) {
  return (
    <th className={`cmp-head ${tone}`}>
      <div>{title}</div>
      <div className="cmp-sub mono">{c ? `${c.strategy} · ${shortId(run?.run_id, 8)}` : NA}</div>
    </th>
  );
}

function PairedComparison({
  failure,
  onOpenCaseTrace,
}: {
  failure: FailureRow;
  onOpenCaseTrace: Props["onOpenCaseTrace"];
}) {
  const [state, setState] = useState<{
    loading: boolean;
    error: string | null;
    failedRun: RunRecord | null;
    pairedRun: RunRecord | null;
  }>({ loading: true, error: null, failedRun: null, pairedRun: null });
  const paired = failure.paired_success;

  useEffect(() => {
    let cancelled = false;
    setState({ loading: true, error: null, failedRun: null, pairedRun: null });
    Promise.all([loadRun(failure.run_id), paired ? loadRun(paired.run_id) : Promise.resolve(null)])
      .then(([failedRun, pairedRun]) => {
        if (!cancelled) setState({ loading: false, error: null, failedRun, pairedRun });
      })
      .catch((err: unknown) => {
        if (!cancelled) setState({ loading: false, error: err instanceof Error ? err.message : String(err), failedRun: null, pairedRun: null });
      });
    return () => {
      cancelled = true;
    };
  }, [failure.run_id, paired?.run_id]);

  const failedCase = state.failedRun ? findCase(state.failedRun, failure.case_id, failure.strategy, failure.trial) : null;
  const pairedCase = state.pairedRun && paired ? findCase(state.pairedRun, failure.case_id, paired.strategy, undefined, true) : null;
  const failedFirst = failedCase ? analyzeFailure(failedCase.events ?? []).origin : null;
  const pairedFirst = pairedCase ? analyzeFailure(pairedCase.events ?? []).origin : null;

  const stat = (c: CaseResult | null, pick: (c: CaseResult) => number | null) => (c ? pick(c) : null);
  const numericRows: { label: string; pick: (c: CaseResult) => number | null; fmt: (v: number | null) => string; unit?: string }[] = [
    { label: "Duration", pick: (c) => num(c.duration_ms), fmt: fmtMs },
    { label: "Worker input tokens", pick: (c) => num(c.input_tokens), fmt: fmtInt },
    { label: "Worker output tokens", pick: (c) => num(c.output_tokens), fmt: fmtInt },
    { label: "Total tokens (all roles, observed)", pick: totalTokens, fmt: fmtInt },
    { label: "Model calls", pick: modelCalls, fmt: fmtInt },
    { label: "Retries", pick: (c) => num(c.retries), fmt: fmtInt },
    { label: "Events recorded", pick: (c) => (Array.isArray(c.events) ? c.events.length : null), fmt: fmtInt },
  ];

  return (
    <div className="card" id="fx-compare">
      <div className="exp-card-head" style={{ marginBottom: 8 }}>
        <div>
          <h3 className="section-title" style={{ margin: 0 }}>
            Failed vs paired success — <span className="mono">{failure.case_id}</span>
          </h3>
          <div className="brand-sub">
            Same task, {paired ? "two executions" : "no successful counterpart recorded"}. Differences below are observations, not causes.
          </div>
        </div>
      </div>

      {state.loading && <div className="empty-state compact">Loading both runs…</div>}
      {state.error && (
        <Banner tone="err" title="Could not load the run records">
          {state.error}
        </Banner>
      )}

      {!state.loading && !state.error && (
        <>
          {!paired && (
            <Banner tone="info" title="No paired successful execution">
              No other recorded execution of this exact task verified as a success, so only the failed execution is shown.
            </Banner>
          )}
          <div className="table-scroll">
            <table className="cmp-table">
              <thead>
                <tr>
                  <th>Observation</th>
                  <CaseColumnHead title="Failed execution" c={failedCase} run={state.failedRun} tone="err" />
                  {paired && <CaseColumnHead title="Paired success" c={pairedCase} run={state.pairedRun} tone="ok" />}
                  {paired && <th>Δ (success − failed)</th>}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Outcome</td>
                  <td>
                    <Badge tone="err">FAIL</Badge> <span className="mono">{failure.primary_cause}</span>
                  </td>
                  {paired && (
                    <td>
                      <Badge tone={pairedCase?.task_success === true ? "ok" : "null"}>{pairedCase?.task_success === true ? "PASS" : "not located"}</Badge>
                    </td>
                  )}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>Model / strategy</td>
                  <td className="mono">
                    {failure.model} · {failure.strategy}
                  </td>
                  {paired && (
                    <td className="mono">
                      {paired.model} · {paired.strategy}
                    </td>
                  )}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>Claimed vs verified</td>
                  <td>
                    <span className="tag-row">
                      <TriBadge label="claimed" value={failure.claimed_success} />
                      <TriBadge label="verified" value={failure.verified_success} />
                    </span>
                  </td>
                  {paired && (
                    <td>
                      <span className="tag-row">
                        <TriBadge label="claimed" value={pairedCase?.failure_attribution?.claimed_success ?? null} />
                        <TriBadge label="verified" value={pairedCase ? pairedCase.task_success : null} />
                      </span>
                    </td>
                  )}
                  {paired && <td>{NA}</td>}
                </tr>
                {numericRows.map((r) => {
                  const a = stat(failedCase, r.pick);
                  const b = stat(pairedCase, r.pick);
                  return (
                    <tr key={r.label}>
                      <td>{r.label}</td>
                      <td className="mono">{r.fmt(a)}</td>
                      {paired && <td className="mono">{r.fmt(b)}</td>}
                      {paired && <td className="mono">{a !== null && b !== null ? (r.label === "Duration" ? fmtSigned((b - a) / 1000, 2, " s") : fmtSigned(b - a, 0)) : NA}</td>}
                    </tr>
                  );
                })}
                <tr>
                  <td>First failing event</td>
                  <td className="mono">{failedFirst ? `#${failedFirst.step} ${failedFirst.kind} — ${failedFirst.label}` : failedCase ? "none recorded" : NA}</td>
                  {paired && <td className="mono">{pairedFirst ? `#${pairedFirst.step} ${pairedFirst.kind} — ${pairedFirst.label} (recovered)` : pairedCase ? "none recorded" : NA}</td>}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>public_pytest</td>
                  <td>{failedCase ? <Badge tone={pytestVerdict(failedCase.artifact_metrics?.public_pytest).tone}>{pytestVerdict(failedCase.artifact_metrics?.public_pytest).label}</Badge> : NA}</td>
                  {paired && <td>{pairedCase ? <Badge tone={pytestVerdict(pairedCase.artifact_metrics?.public_pytest).tone}>{pytestVerdict(pairedCase.artifact_metrics?.public_pytest).label}</Badge> : NA}</td>}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>hidden_pytest</td>
                  <td>{failedCase ? <Badge tone={pytestVerdict(failedCase.artifact_metrics?.hidden_pytest).tone}>{pytestVerdict(failedCase.artifact_metrics?.hidden_pytest).label}</Badge> : NA}</td>
                  {paired && <td>{pairedCase ? <Badge tone={pytestVerdict(pairedCase.artifact_metrics?.hidden_pytest).tone}>{pytestVerdict(pairedCase.artifact_metrics?.hidden_pytest).label}</Badge> : NA}</td>}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>Workspace hashes (initial → final)</td>
                  <td className="mono hash">
                    {failedCase?.artifact_metrics?.initial_hash ? `${String(failedCase.artifact_metrics.initial_hash).slice(0, 10)}… → ${String(failedCase.artifact_metrics.final_hash ?? "").slice(0, 10)}…` : NA}
                  </td>
                  {paired && (
                    <td className="mono hash">
                      {pairedCase?.artifact_metrics?.initial_hash ? `${String(pairedCase.artifact_metrics.initial_hash).slice(0, 10)}… → ${String(pairedCase.artifact_metrics.final_hash ?? "").slice(0, 10)}…` : NA}
                    </td>
                  )}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>Modified files</td>
                  <td className="mono">{failedCase ? (modifiedFiles(failedCase).join(", ") || "none recorded") : NA}</td>
                  {paired && <td className="mono">{pairedCase ? (modifiedFiles(pairedCase).join(", ") || "none recorded") : NA}</td>}
                  {paired && <td>{NA}</td>}
                </tr>
                <tr>
                  <td>Validation checks</td>
                  <td>
                    <ChecksList c={failedCase} />
                  </td>
                  {paired && (
                    <td>
                      <ChecksList c={pairedCase} />
                    </td>
                  )}
                  {paired && <td>{NA}</td>}
                </tr>
              </tbody>
            </table>
          </div>

          {failure.explanation && (
            <div className="analysis-explain" style={{ marginTop: 10 }}>
              <strong>Attribution for the failed execution:</strong> {failure.explanation}
            </div>
          )}

          <div className="diff-compare" style={{ marginTop: 12 }}>
            <div>
              <div className="kv-k">Failed execution · file diffs</div>
              {failedCase && diffsOf(failedCase).length > 0 ? (
                diffsOf(failedCase).map(([file, diff]) => (
                  <LazyDetails key={file} summary={file}>
                    {() => <DiffViewer diff={diff} />}
                  </LazyDetails>
                ))
              ) : (
                <div className="brand-sub">No diff recorded.</div>
              )}
            </div>
            {paired && (
              <div>
                <div className="kv-k">Paired success · file diffs</div>
                {pairedCase && diffsOf(pairedCase).length > 0 ? (
                  diffsOf(pairedCase).map(([file, diff]) => (
                    <LazyDetails key={file} summary={file}>
                      {() => <DiffViewer diff={diff} />}
                    </LazyDetails>
                  ))
                ) : (
                  <div className="brand-sub">No diff recorded.</div>
                )}
              </div>
            )}
          </div>

          <div className="action-row" style={{ marginTop: 12 }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => onOpenCaseTrace(failure.run_id, failure.case_id, failure.strategy, failure.trial)}
            >
              Open failed trace in Playground &amp; Trace →
            </button>
            {paired && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onOpenCaseTrace(paired.run_id, failure.case_id, paired.strategy, pairedCase?.trial ?? null)}
              >
                Open paired success trace →
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function ChecksList({ c }: { c: CaseResult | null }) {
  if (!c) return <>{NA}</>;
  const checks = isRec(c.validation?.checks) ? (c.validation.checks as Record<string, unknown>) : null;
  if (!checks || Object.keys(checks).length === 0) return <span className="brand-sub">none recorded</span>;
  return (
    <span className="tag-row">
      {Object.entries(checks).map(([k, v]) => (
        <span key={k} className={`pill ${v ? "ok" : "err"}`}>
          {k}: {String(v)}
        </span>
      ))}
    </span>
  );
}

export function FailureExplorerView({ onOpenCaseTrace }: Props) {
  const { data, error, loading, reload } = useApi<FailuresResponse>("/api/failures");
  const [model, setModel] = useState("all");
  const [strategy, setStrategy] = useState("all");
  const [category, setCategory] = useState("all");
  const [cause, setCause] = useState("all");
  const [falseOnly, setFalseOnly] = useState(false);
  const [groupBy, setGroupBy] = useState<GroupBy>("none");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const compareRef = useRef<HTMLDivElement>(null);

  const failures = data?.failures ?? [];
  const taxonomy: Record<string, string> = data && isRec(data.taxonomy) && Object.keys(data.taxonomy).length > 0 ? data.taxonomy : TAXONOMY_FALLBACK;

  const filtered = useMemo(
    () =>
      failures.filter(
        (f) =>
          (model === "all" || f.model === model) &&
          (strategy === "all" || f.strategy === strategy) &&
          (category === "all" || f.category === category) &&
          (cause === "all" || f.primary_cause === cause) &&
          (!falseOnly || isFalseClaim(f))
      ),
    [failures, model, strategy, category, cause, falseOnly]
  );

  const unique = (pick: (f: FailureRow) => string) => Array.from(new Set(failures.map(pick))).filter(Boolean).sort();
  const opt = (values: string[]) => [{ value: "all", label: "all" }, ...values.map((v) => ({ value: v, label: v }))];

  const causeKeys = useMemo(() => {
    const keys = new Set(Object.keys(taxonomy));
    failures.forEach((f) => keys.add(f.primary_cause));
    return Array.from(keys);
  }, [taxonomy, failures]);

  const counts = useMemo(() => {
    const primary = new Map<string, number>();
    const contributing = new Map<string, number>();
    filtered.forEach((f) => {
      primary.set(f.primary_cause, (primary.get(f.primary_cause) ?? 0) + 1);
      (f.contributing_causes ?? []).forEach((c) => contributing.set(c, (contributing.get(c) ?? 0) + 1));
    });
    return { primary, contributing };
  }, [filtered]);

  const globalCounts = useMemo(() => {
    const m = new Map<string, number>();
    (data?.summary_by_cause ?? []).forEach((s) => m.set(s.cause, s.count));
    if (m.size === 0) failures.forEach((f) => m.set(f.primary_cause, (m.get(f.primary_cause) ?? 0) + 1));
    return m;
  }, [data, failures]);

  const falseCount = filtered.filter(isFalseClaim).length;
  const pairedCount = filtered.filter((f) => f.paired_success !== null).length;
  const topCause = Array.from(counts.primary.entries()).sort((a, b) => b[1] - a[1])[0] ?? null;

  const groups = useMemo(() => {
    const map = new Map<string, FailureRow[]>();
    filtered.forEach((f) => {
      const key = groupValue(f, groupBy);
      map.set(key, [...(map.get(key) ?? []), f]);
    });
    return Array.from(map.entries()).sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
  }, [filtered, groupBy]);

  const selected = selectedKey ? (filtered.find((f) => rowKey(f) === selectedKey) ?? failures.find((f) => rowKey(f) === selectedKey) ?? null) : null;

  useEffect(() => {
    if (selectedKey && compareRef.current) compareRef.current.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [selectedKey]);

  const chartRows = causeKeys
    .map((k) => ({ key: k, primary: counts.primary.get(k) ?? 0, contributing: counts.contributing.get(k) ?? 0, global: globalCounts.get(k) ?? 0 }))
    .sort((a, b) => b.primary - a.primary || b.global - a.global);

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h2 className="view-title">Failure Explorer</h2>
            <p className="view-sub">
              Every verified failure, labelled with an evidence-supported primary cause from the 16-category taxonomy. A model's own success claim is never evidence:
              <span className="mono"> false_success_claim</span> marks runs that claimed success while independent verification failed.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={reload} disabled={loading}>
            Refresh
          </button>
        </div>
        <div className="filter-bar">
          <FilterSelect id="fx-model" label="Model" value={model} onChange={setModel} options={opt(unique((f) => f.model))} />
          <FilterSelect id="fx-strategy" label="Strategy" value={strategy} onChange={setStrategy} options={opt(unique((f) => f.strategy))} />
          <FilterSelect id="fx-category" label="Task category" value={category} onChange={setCategory} options={opt(unique((f) => f.category))} />
          <FilterSelect id="fx-cause" label="Primary cause" value={cause} onChange={setCause} options={opt(causeKeys)} />
          <FilterSelect
            id="fx-group"
            label="Group by"
            value={groupBy}
            onChange={(v) => setGroupBy(v as GroupBy)}
            options={[
              { value: "none", label: "no grouping" },
              { value: "model", label: "model" },
              { value: "strategy", label: "strategy" },
              { value: "category", label: "task category" },
              { value: "primary_cause", label: "primary cause" },
            ]}
          />
          <label className="check-item filter-check">
            <input type="checkbox" checked={falseOnly} onChange={(e) => setFalseOnly(e.target.checked)} />
            <span>False success claims only</span>
          </label>
        </div>
      </div>

      <LoadState loading={loading && !data} error={error} what="failures" onRetry={reload} />

      {data && (
        <div className="stat-grid">
          <Stat label="Failures shown" value={filtered.length} sub={`of ${failures.length} recorded`} />
          <Stat
            label="False success claims"
            value={falseCount}
            tone={falseCount > 0 ? "err" : "neutral"}
            sub={filtered.length ? `${Math.round((falseCount / filtered.length) * 100)}% of shown` : NA}
          />
          <Stat label="With a paired success" value={pairedCount} sub="same task verified elsewhere" />
          <Stat label="Most common cause" value={topCause ? topCause[0] : NA} sub={topCause ? `${topCause[1]} failures` : undefined} />
        </div>
      )}

      {data && failures.length === 0 && !loading && (
        <div className="empty-state">No verified failures have been recorded yet.</div>
      )}

      {data && failures.length > 0 && (
        <div className="card">
          <h3 className="section-title">Failure taxonomy breakdown</h3>
          <div className="brand-sub" style={{ marginBottom: 8 }}>
            Bars count <em>primary</em> causes in the current selection (the lighter bar behind is the unfiltered total). Click a bar to filter by that cause.
          </div>
          <HBars
            ariaLabel="Failures by primary cause"
            rows={chartRows.map((r) => ({
              id: r.key,
              label: `${r.key === "false_success_claim" ? "★ " : ""}${r.key}`,
              sub: r.contributing > 0 ? `+${r.contributing} contributing` : undefined,
              value: r.primary,
              ghost: r.global,
              display: `${r.primary}${r.global !== r.primary ? ` / ${r.global}` : ""}`,
              color: r.key === "false_success_claim" ? "#b83227" : cause === r.key ? "#0f6e56" : "#6b7a70",
              emphasis: r.key === "false_success_claim",
              title: taxonomy[r.key] ?? r.key,
              onClick: () => setCause(cause === r.key ? "all" : r.key),
            }))}
          />
          <LazyDetails summary="Taxonomy definitions (16 categories)">
            {() => (
              <div className="table-scroll">
                <table className="dense">
                  <thead>
                    <tr>
                      <th>Category</th>
                      <th>Supported by</th>
                      <th>Primary</th>
                      <th>Contributing</th>
                    </tr>
                  </thead>
                  <tbody>
                    {causeKeys.map((k) => (
                      <tr key={k} className={k === "false_success_claim" ? "row-err" : undefined}>
                        <td className="mono">{k}</td>
                        <td>{taxonomy[k] ?? NA}</td>
                        <td className="mono">{counts.primary.get(k) ?? 0}</td>
                        <td className="mono">{counts.contributing.get(k) ?? 0}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </LazyDetails>
        </div>
      )}

      {filtered.length > 0 && (
        <div className="card">
          <h3 className="section-title">Failures ({filtered.length})</h3>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Case</th>
                  <th>Category · split</th>
                  <th>Model · strategy</th>
                  <th>Primary cause</th>
                  <th>Contributing</th>
                  <th>Claimed → verified</th>
                  <th>Duration</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {groups.map(([groupKey, rows]) => (
                  <React.Fragment key={groupKey || "all"}>
                    {groupBy !== "none" && (
                      <tr className="group-row">
                        <td colSpan={9}>
                          <strong>
                            {prettyKey(groupBy)}: <span className="mono">{groupKey}</span>
                          </strong>{" "}
                          · {rows.length} failure{rows.length === 1 ? "" : "s"}
                          {rows.some(isFalseClaim) ? ` · ${rows.filter(isFalseClaim).length} false success claim${rows.filter(isFalseClaim).length === 1 ? "" : "s"}` : ""}
                        </td>
                      </tr>
                    )}
                    {rows.map((f) => {
                      const key = rowKey(f);
                      const falseClaim = isFalseClaim(f);
                      return (
                        <tr key={key} className={`${selectedKey === key ? "row-selected" : ""} ${falseClaim ? "row-false-claim" : ""}`}>
                          <td className="mono nowrap" title={f.run_id}>
                            {shortId(f.run_id, 8)}
                          </td>
                          <td className="mono nowrap">
                            <strong>{f.case_id}</strong>
                            <div className="cell-sub">trial {f.trial}</div>
                          </td>
                          <td className="mono nowrap">
                            {f.category}
                            <div className="cell-sub">{f.split}</div>
                          </td>
                          <td className="mono nowrap">
                            {f.model}
                            <div className="cell-sub">{f.strategy}</div>
                          </td>
                          <td>
                            <span className={`badge ${f.primary_cause === "false_success_claim" ? "badge-err" : "badge-purple"}`} title={taxonomy[f.primary_cause] ?? f.explanation}>
                              {f.primary_cause}
                            </span>
                          </td>
                          <td>
                            <span className="tag-row">
                              {(f.contributing_causes ?? []).length === 0
                                ? NA
                                : (f.contributing_causes ?? []).map((c) => (
                                    <span key={c} className={`badge ${c === "false_success_claim" ? "badge-err" : "badge-neutral"}`}>
                                      {c}
                                    </span>
                                  ))}
                            </span>
                          </td>
                          <td>
                            <span className="tag-row">
                              <TriBadge label="claimed" value={f.claimed_success} />
                              <TriBadge label="verified" value={f.verified_success} />
                            </span>
                          </td>
                          <td className="mono nowrap">{fmtMs(f.duration_ms)}</td>
                          <td>
                            <div className="action-row">
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => setSelectedKey(key)}
                                title={f.paired_success ? "Compare with the paired successful execution" : "Inspect this failure (no paired success recorded)"}
                              >
                                {f.paired_success ? "Compare with success" : "Inspect"}
                              </button>
                              <button type="button" className="btn btn-sm" onClick={() => onOpenCaseTrace(f.run_id, f.case_id, f.strategy, f.trial)}>
                                Trace
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {data && failures.length > 0 && filtered.length === 0 && <div className="empty-state">No failure matches the current filters.</div>}

      <div ref={compareRef}>{selected && <PairedComparison key={rowKey(selected)} failure={selected} onOpenCaseTrace={onOpenCaseTrace} />}</div>
    </div>
  );
}
