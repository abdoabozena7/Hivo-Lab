import React from "react";
import type { CaseResult, RunRecord, StrategySummary } from "../types";

interface Props {
  run: RunRecord | null;
  onSelectCase: (c: CaseResult) => void;
}

function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined) return "Unavailable";
  return `${Math.round(v * 100)}%`;
}

function fmtNum(v: number | null | undefined, suffix = ""): string {
  if (v === null || v === undefined) return "Unavailable";
  return `${v.toLocaleString()}${suffix}`;
}

function BarChart({
  title,
  items,
  maxValue,
  unit,
  color = "#0f6e56",
}: {
  title: string;
  items: { label: string; value: number | null }[];
  maxValue?: number;
  unit: string;
  color?: string;
}) {
  const numeric = items.map((i) => i.value ?? 0);
  const max = maxValue ?? Math.max(...numeric, 1);

  return (
    <div className="chart-card">
      <h3>{title}</h3>
      <svg
        width="100%"
        viewBox={`0 0 360 ${Math.max(items.length * 46 + 10, 60)}`}
        role="img"
        aria-label={title}
      >
        {items.map((item, idx) => {
          const y = idx * 46 + 6;
          const pct = item.value === null ? 0 : Math.min(1, item.value / max);
          const barW = Math.max(pct * 220, item.value && item.value > 0 ? 4 : 0);
          return (
            <g key={item.label} transform={`translate(0, ${y})`}>
              <text x="0" y="13" fontSize="11" fontFamily="monospace" fill="#161b17" fontWeight="600">
                {item.label}
              </text>
              <text x="356" y="13" fontSize="11" fontFamily="monospace" fill="#525e55" textAnchor="end">
                {item.value === null ? "Unavailable" : `${item.value}${unit}`}
              </text>
              <rect x="0" y="20" width="356" height="12" rx="4" fill="#eef1ed" />
              <rect x="0" y="20" width={barW * (356 / 220)} height="12" rx="4" fill={color} />
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function ComparisonView({ run, onSelectCase }: Props) {
  if (!run) {
    return (
      <div className="empty-state">
        No run loaded yet. Launch a comparison run or select a previous run from history.
      </div>
    );
  }

  const summaries: StrategySummary[] = Object.values(run.summaries || {});
  const strategies = summaries.map((s) => s.strategy);
  const uniqueCaseIds = Array.from(new Set(run.cases.map((c) => c.case_id)));

  const hasOrchestratorMetrics = summaries.some(
    (s) => s.orchestrator_input_tokens !== null || s.orchestrator_output_tokens !== null
  );

  const resAfter = run.resources?.after;

  return (
    <div className="main-stack">
      <div className="card">
        <div className="exp-card-head" style={{ marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 15 }}>Verified Strategy Comparison</h3>
            <div className="brand-sub">
              Run <span className="mono">{run.run_id}</span> · Model{" "}
              <span className="mono">{String(run.config.model || run.config.worker_model || "unknown")}</span>
              {run.config.orchestrator_model ? ` · Orchestrator ${String(run.config.orchestrator_model)}` : ""} ·
              Status <span className="mono">{run.status}</span>
            </div>
          </div>
        </div>

        <div className="charts-grid">
          <BarChart
            title="Task Success Rate (%)"
            items={summaries.map((s) => ({
              label: s.strategy,
              value: s.task_success_rate === null ? null : Math.round(s.task_success_rate * 100),
            }))}
            maxValue={100}
            unit="%"
            color="#157a49"
          />
          <BarChart
            title="Avg Execution Time (ms)"
            items={summaries.map((s) => ({
              label: s.strategy,
              value: s.avg_duration_ms === null ? null : Math.round(s.avg_duration_ms),
            }))}
            unit=" ms"
            color="#0f6e56"
          />
          <BarChart
            title="Total Output Tokens (Worker)"
            items={summaries.map((s) => ({
              label: s.strategy,
              value: s.output_tokens,
            }))}
            unit=" tok"
            color="#2b5f8a"
          />
        </div>
      </div>

      <div className="card">
        <h3 style={{ margin: "0 0 10px", fontSize: 14 }}>Measured Metrics Summary</h3>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Strategy</th>
                <th>Task Success</th>
                <th>Syntax Validity</th>
                <th>Tool Exec</th>
                <th>Worker Tokens (In / Out)</th>
                {hasOrchestratorMetrics && <th>Orchestrator Tokens (In / Out)</th>}
                <th>Avg Latency</th>
                <th>Retries</th>
                <th>Cost</th>
                <th>Failure Categories</th>
              </tr>
            </thead>
            <tbody>
              {summaries.map((s) => (
                <tr key={s.strategy}>
                  <td className="mono">
                    <strong>{s.strategy}</strong>
                  </td>
                  <td className="mono">
                    {fmtPct(s.task_success_rate)} ({s.passed_cases ?? 0}/{s.total_cases})
                  </td>
                  <td className="mono">{fmtPct(s.tool_call_validity_rate)}</td>
                  <td className="mono">{fmtPct(s.tool_execution_success_rate)}</td>
                  <td className="mono">
                    {fmtNum(s.input_tokens)} / {fmtNum(s.output_tokens)}
                  </td>
                  {hasOrchestratorMetrics && (
                    <td className="mono">
                      {fmtNum(s.orchestrator_input_tokens)} / {fmtNum(s.orchestrator_output_tokens)}
                    </td>
                  )}
                  <td className="mono">{fmtNum(s.avg_duration_ms, " ms")}</td>
                  <td className="mono">{s.total_retries}</td>
                  <td className="mono">{s.cost_usd === null ? "Unavailable" : `$${s.cost_usd.toFixed(4)}`}</td>
                  <td>
                    {Object.keys(s.failure_categories).length === 0 ? (
                      <span className="pill ok">none</span>
                    ) : (
                      <div className="tag-row">
                        {Object.entries(s.failure_categories).map(([cat, count]) => (
                          <span key={cat} className="pill err">
                            {cat}: {count}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {resAfter && (
          <div className="kv-grid" style={{ marginTop: 14, marginBottom: 0 }}>
            <div className="kv-item">
              <div className="kv-k">GPU</div>
              <div className="kv-v">{resAfter.gpu_name ?? "Unavailable"}</div>
            </div>
            <div className="kv-item">
              <div className="kv-k">VRAM Used / Total</div>
              <div className="kv-v">
                {resAfter.vram_used_mib != null && resAfter.vram_total_mib != null
                  ? `${resAfter.vram_used_mib} / ${resAfter.vram_total_mib} MiB`
                  : "Unavailable"}
              </div>
            </div>
            <div className="kv-item">
              <div className="kv-k">Process RAM</div>
              <div className="kv-v">
                {resAfter.process_ram_mb != null ? `${resAfter.process_ram_mb} MB` : "Unavailable"}
              </div>
            </div>
            <div className="kv-item">
              <div className="kv-k">System RAM Used</div>
              <div className="kv-v">
                {resAfter.system_ram_used_mb != null && resAfter.system_ram_total_mb != null
                  ? `${Math.round(resAfter.system_ram_used_mb)} / ${Math.round(resAfter.system_ram_total_mb)} MB`
                  : "Unavailable"}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="card">
        <h3 style={{ margin: "0 0 10px", fontSize: 14 }}>Per-Test Results Matrix (Click any result to inspect)</h3>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Case</th>
                <th>Split</th>
                {strategies.map((s) => (
                  <th key={s}>{s}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {uniqueCaseIds.map((cid) => {
                const sample = run.cases.find((c) => c.case_id === cid);
                return (
                  <tr key={cid}>
                    <td className="mono">
                      <strong>{cid}</strong>
                      {sample?.extra?.title && (
                        <div style={{ fontSize: 11, color: "#525e55", fontFamily: "sans-serif" }}>
                          {sample.extra.title}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className="tag">{sample?.split ?? "—"}</span>
                    </td>
                    {strategies.map((strat) => {
                      const matches = run.cases.filter((c) => c.case_id === cid && c.strategy === strat);
                      if (matches.length === 0) return <td key={strat}>—</td>;
                      const passedCount = matches.filter((m) => m.task_success).length;
                      const first = matches[0];
                      return (
                        <td key={strat}>
                          <button
                            type="button"
                            className={`matrix-btn ${passedCount === matches.length ? "pass" : "fail"}`}
                            onClick={() => onSelectCase(first)}
                          >
                            {passedCount === matches.length
                              ? `PASS${matches.length > 1 ? ` (${passedCount}/${matches.length})` : ""}`
                              : `FAIL: ${first.failure_category || "err"}`}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
