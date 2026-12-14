import React, { useMemo } from "react";
import type { CaseResult, OrgTaskArm } from "../types";
import { fmtInt, fmtMs } from "../utils";
import { Badge } from "./common";
import { DirectBadge } from "./OrgGraphPanel";
import { KIND_LABEL, armInfo, buildGraphModel, isAdmittedRestructure, modelLabel } from "./orgModel";

/** Compact Experiment 6 summary shown above the raw step trace of a case that carries an organization trace. */
export function OrganizationTraceCard({ activeCase, onOpenOrgDesign }: { activeCase: CaseResult; onOpenOrgDesign?: () => void }) {
  const trace = activeCase.extra?.organization_trace ?? null;
  const graph = useMemo(() => {
    if (!trace) return null;
    const events = trace.restructuring_events ?? [];
    const arm: OrgTaskArm = {
      run_id: "",
      strategy: activeCase.strategy,
      model: trace.worker_model ?? "",
      task_success: activeCase.task_success,
      missing_reason: activeCase.missing_reason ?? null,
      selected_pattern: null,
      rationale: null,
      chose_direct: trace.chose_direct === true,
      nodes_count: trace.executed_nodes?.length ?? 0,
      rejected_count: trace.rejected_organizations?.length ?? 0,
      restructured: events.some(isAdmittedRestructure),
      restructure_attempted: events.length > 0,
      duration_ms: activeCase.duration_ms,
      total_tokens: null,
      organization_trace: trace,
    };
    return buildGraphModel(arm);
  }, [activeCase, trace]);
  if (!trace || !graph) return null;

  const failedHandoffs = (trace.handoff_artifacts ?? []).filter((a) => a.valid === false).length + (trace.handoff_failures?.length ?? 0);
  const ran = graph.nodes.filter((n) => n.order !== null).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const restructurings = trace.restructuring_events ?? [];
  const admittedRestructurings = restructurings.filter(isAdmittedRestructure).length;
  const notAdmittedRestructurings = restructurings.length - admittedRestructurings;
  const rejectedCount = trace.rejected_organizations?.length ?? 0;
  // A designer was called even when its proposal never became an organization.
  const hasDesigner = armInfo(activeCase.strategy, trace.worker_model, trace.designer_reasoning_effort).dynamic || Boolean(trace.designer_model);
  const switches = trace.model_switches ?? [];

  return (
    <div className="card">
      <div className="exp-card-head" style={{ marginBottom: 8 }}>
        <h3 style={{ margin: 0, fontSize: 14 }}>Organization trace · Experiment 6</h3>
        {onOpenOrgDesign && (
          <button type="button" className="btn btn-sm" onClick={onOpenOrgDesign} title="Open this case's organization graph, handoffs and restructuring in Org Design (Exp 6)">
            Open in Org Design →
          </button>
        )}
      </div>
      <div className="tag-row" style={{ marginBottom: 8 }}>
        {graph.direct ? (
          <DirectBadge />
        ) : graph.pattern ? (
          <Badge tone="info">pattern: {graph.pattern}</Badge>
        ) : hasDesigner ? (
          <Badge
            tone={rejectedCount > 0 ? "err" : "warn"}
            title={rejectedCount > 0 ? "The designer ran, but every proposal was rejected by the host, so no organization was admitted." : "The designer ran, but no organization was admitted for this cell."}
          >
            {rejectedCount > 0 ? "proposal rejected" : "designer not admitted"}
          </Badge>
        ) : (
          <Badge tone="null">no designer (baseline)</Badge>
        )}
        {trace.designer_model && <Badge tone="purple">designer {modelLabel(trace.designer_model, trace.designer_reasoning_effort)}</Badge>}
        {trace.worker_model && <Badge tone="neutral">workers {trace.worker_model}</Badge>}
        <Badge tone="neutral">{graph.nodes.filter((n) => !n.synthetic).length} nodes</Badge>
        {rejectedCount > 0 && <Badge tone="warn">{rejectedCount} rejected plan(s)</Badge>}
        {admittedRestructurings > 0 && <Badge tone="purple">↻ {admittedRestructurings} restructuring</Badge>}
        {notAdmittedRestructurings > 0 && (
          <Badge tone="warn" title="A redesign was requested after a failure, but the host did not admit a new organization: the original execution output was retained.">
            ↻ redesign attempted, not admitted
          </Badge>
        )}
        {failedHandoffs > 0 && <Badge tone="err">{failedHandoffs} failed handoff(s)</Badge>}
        {switches.length > 0 && (
          <Badge tone="neutral" title={switches.map((s) => `${s.from_model} → ${s.to_model}: ${fmtMs(s.load_duration_ms)}`).join("\n")}>
            {switches.length} model switch{switches.length === 1 ? "" : "es"}
          </Badge>
        )}
      </div>
      {ran.length > 0 && (
        <div className="org-order" aria-label="Physical execution order">
          {ran.map((n, i) => (
            <React.Fragment key={n.id}>
              {i > 0 && <span aria-hidden="true">→</span>}
              <span className={`org-order-chip kind-${n.kind}`} title={`${KIND_LABEL[n.kind]} · ${n.status} · ${fmtInt(n.rec.tokens_in)}→${fmtInt(n.rec.tokens_out)} tok`}>
                #{n.order} {n.id} · {n.status}
              </span>
            </React.Fragment>
          ))}
        </div>
      )}
    </div>
  );
}
