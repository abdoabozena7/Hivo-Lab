import React from "react";
import type { ModelCallRecord } from "../types";
import { NA, fmtFixed, fmtInt } from "../utils";

function ms(v: unknown): string {
  return typeof v === "number" && Number.isFinite(v) ? fmtFixed(v, v < 100 ? 1 : 0) : NA;
}

function count(v: unknown): string {
  return typeof v === "number" && Number.isFinite(v) ? fmtInt(v) : NA;
}

/** Provider-reported per-call evidence. Missing fields stay `—`: client latency is never substituted. */
export function ModelCallTable({ calls }: { calls: ModelCallRecord[] }) {
  if (calls.length === 0) return <div className="empty-state compact">No provider calls were recorded.</div>;
  return (
    <div className="table-scroll">
      <table className="dense">
        <thead>
          <tr>
            <th>#</th>
            <th>Role</th>
            <th>Model</th>
            <th>In</th>
            <th>Out</th>
            <th title="Reasoning tokens are part of output, not additional">Reason.</th>
            <th>Load ms</th>
            <th>Prefill ms</th>
            <th>Decode ms</th>
            <th>TTFT ms</th>
            <th>Prompt tok/s</th>
            <th>Eval tok/s</th>
            <th>Context</th>
            <th>Stop</th>
          </tr>
        </thead>
        <tbody>
          {calls.map((c, i) => {
            const used = typeof c.context_used_tokens === "number" ? c.context_used_tokens : null;
            const budget = typeof c.context_budget_tokens === "number" ? c.context_budget_tokens : null;
            return (
              <tr key={i} className={c.ok === false ? "row-err" : undefined}>
                <td className="mono">{i + 1}</td>
                <td className="mono">{typeof c.role === "string" ? c.role : NA}</td>
                <td className="mono">{typeof c.model === "string" ? c.model : NA}</td>
                <td className="mono">{count(c.input_tokens)}</td>
                <td className="mono">{count(c.output_tokens)}</td>
                <td className="mono">{count(c.reasoning_tokens)}</td>
                <td className="mono">{ms(c.load_duration_ms)}</td>
                <td className="mono">{ms(c.prompt_eval_duration_ms)}</td>
                <td className="mono">{ms(c.eval_duration_ms)}</td>
                <td className="mono">{ms(c.ttft_ms)}</td>
                <td className="mono">{ms(c.prompt_tps)}</td>
                <td className="mono">{ms(c.eval_tps)}</td>
                <td className="mono">{used !== null && budget !== null ? `${fmtInt(used)} / ${fmtInt(budget)}` : NA}</td>
                <td className="mono">{typeof c.stop_reason === "string" ? c.stop_reason : NA}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
