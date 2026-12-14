import React, { useId, useLayoutEffect, useRef, useState } from "react";
import type { OrgTaskArm } from "../types";
import { NA, fmtInt, fmtMs, num, strList } from "../utils";
import { Badge, Note } from "./common";
import {
  KIND_LABEL,
  LOGICAL_PARALLEL_TEXT,
  NODE_KINDS,
  armInfoOf,
  loadTone,
  restructureState,
  switchSummary,
  type ArmInfo,
  type GraphEdge,
  type GraphGroup,
  type GraphModel,
  type GraphNode,
} from "./orgModel";

/* ------------------------------------------------------------------ */
/* Small shared primitives                                             */
/* ------------------------------------------------------------------ */

export function ArmDot({ info }: { info: ArmInfo }) {
  return (
    <span className="org-arm-dot" style={{ background: info.color }} title={info.short} aria-hidden="true">
      {info.letter}
    </span>
  );
}

/** Marks the exploratory E′ so it is never read as the preregistered arm it resembles. */
export function ExploratoryBadge({ info }: { info: ArmInfo }) {
  if (!info.exploratory) return null;
  return (
    <Badge tone="purple" title="Exploratory treatment: reported next to, never in place of, the preregistered arm">
      exploratory
    </Badge>
  );
}

/** Verified outcome of an arm: pass, fail, or `null` (non-evaluable, never counted as a failure). */
export function OutcomeBadge({ success, reason }: { success: boolean | null; reason?: string | null }) {
  if (success === true) {
    return (
      <Badge tone="ok" title="Independent sealed evaluation passed">
        ✓ sealed PASS
      </Badge>
    );
  }
  if (success === false) {
    return (
      <Badge tone="err" title="Independent sealed evaluation failed">
        ✗ sealed FAIL
      </Badge>
    );
  }
  return (
    <Badge tone="null" title={reason ? `Non-evaluable cell: ${reason}` : "Non-evaluable cell (null): not counted as a failure"}>
      NULL{reason ? ` · ${reason}` : ""}
    </Badge>
  );
}

export function DirectBadge({ compact = false }: { compact?: boolean }) {
  return (
    <span className="org-direct-badge" title="Direct: exactly one node running the ordinary public tool loop. Choosing it when the task is small and fully specified is a legitimate, intelligent outcome.">
      Direct{compact ? "" : " · 1-node fast path"}
    </span>
  );
}

export function EffortBadge({ effort }: { effort: string | null | undefined }) {
  if (!effort) return null;
  return <span className={`org-effort effort-${effort.toLowerCase()}`} title={`reasoning_effort = ${effort}`}>think {effort}</span>;
}

/* ------------------------------------------------------------------ */
/* Legend                                                              */
/* ------------------------------------------------------------------ */

export function OrgLegend() {
  return (
    <div className="org-legend" aria-label="Node and edge legend">
      <div className="org-legend-row">
        {NODE_KINDS.map((k) => (
          <span key={k.id} className="org-legend-item" title={k.hint}>
            <span className={`org-swatch kind-${k.id}`} />
            {k.label}
          </span>
        ))}
      </div>
      <div className="org-legend-row">
        <span className="org-legend-item">
          <svg width="26" height="8" aria-hidden="true">
            <line x1="1" x2="25" y1="4" y2="4" stroke="#8a948c" strokeWidth="1.6" />
          </svg>
          dependency
        </span>
        <span className="org-legend-item">
          <svg width="26" height="8" aria-hidden="true">
            <line x1="1" x2="25" y1="4" y2="4" stroke="#157a49" strokeWidth="2" />
          </svg>
          valid handoff
        </span>
        <span className="org-legend-item">
          <svg width="26" height="8" aria-hidden="true">
            <line x1="1" x2="25" y1="4" y2="4" stroke="#b83227" strokeWidth="2" strokeDasharray="5 3" />
          </svg>
          failed handoff
        </span>
        <span className="org-legend-item">
          <svg width="26" height="8" aria-hidden="true">
            <line x1="1" x2="25" y1="4" y2="4" stroke="#a66300" strokeWidth="1.8" strokeDasharray="5 3" />
          </svg>
          conditional
        </span>
        <span className="org-legend-item">
          <svg width="26" height="8" aria-hidden="true">
            <line x1="1" x2="25" y1="4" y2="4" stroke="#aab3ac" strokeWidth="1.6" strokeDasharray="1.5 3.5" strokeLinecap="round" />
          </svg>
          designed by
        </span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Graph                                                               */
/* ------------------------------------------------------------------ */

interface EdgePath {
  edge: GraphEdge;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

const EDGE_COLORS = { none: "#8a948c", valid: "#157a49", invalid: "#b83227", conditional: "#a66300", design: "#aab3ac" } as const;
type EdgeTone = keyof typeof EDGE_COLORS;

function edgeTone(e: GraphEdge): EdgeTone {
  if (e.design) return "design";
  if (e.handoff === "invalid") return "invalid";
  if (e.handoff === "valid") return "valid";
  if (e.conditional) return "conditional";
  return "none";
}

function pathD(p: EdgePath): string {
  const dy = Math.max(12, Math.abs(p.y2 - p.y1) / 2);
  return `M ${p.x1} ${p.y1} C ${p.x1} ${p.y1 + dy}, ${p.x2} ${p.y2 - dy}, ${p.x2} ${p.y2}`;
}

function NodeCard({
  node,
  selected,
  register,
  onSelect,
}: {
  node: GraphNode;
  selected: boolean;
  register: (id: string, el: HTMLButtonElement | null) => void;
  onSelect: (id: string) => void;
}) {
  const r = node.rec;
  const effort = r.reasoning_effort ?? null;
  const tin = num(r.tokens_in);
  const tout = num(r.tokens_out);
  const load = num(r.load_duration_ms);
  const lt = loadTone(load);
  const blocked = node.status === "blocked" || node.invalidInputs.length > 0;
  return (
    <button
      type="button"
      ref={(el) => register(node.id, el)}
      className={`org-node kind-${node.kind} st-${node.status} ${selected ? "selected" : ""} ${blocked ? "blocked" : ""} ${node.discarded ? "discarded" : ""} ${node.restructured ? "restructured" : ""}`}
      aria-pressed={selected}
      aria-label={`${KIND_LABEL[node.kind]} node ${node.title}, status ${node.status}`}
      title={r.responsibility ?? node.title}
      onClick={() => onSelect(node.id)}
    >
      <span className="org-node-top">
        <span className="org-kind">{node.kind === "direct" ? "Direct execution" : KIND_LABEL[node.kind]}</span>
        <span className={`org-status st-${node.status}`}>{node.status}</span>
      </span>
      <span className="org-node-title">{node.title}</span>
      <span className="org-node-meta">
        <span className="org-role">{node.role}</span>
        {(r.model || r.model_profile_id) && <span className="org-model">{r.model ?? r.model_profile_id}</span>}
        <EffortBadge effort={effort} />
      </span>
      <span className="org-node-chips">
        {node.order !== null && (
          <span className="org-chip" title="Physical execution position: nodes run one after another on a single GPU">
            exec #{node.order}
          </span>
        )}
        {node.kind === "direct" && <DirectBadge compact />}
        {node.parallelGroup && (
          <span className="org-chip parallel" title={`logical_parallel_group = ${node.parallelGroup}`}>
            {LOGICAL_PARALLEL_TEXT}
          </span>
        )}
        {node.candidateGroup && (
          <span className="org-chip candidate" title={`candidate_group = ${node.candidateGroup}`}>
            Candidate · isolated workspace
          </span>
        )}
        {node.condition && (
          <span className="org-chip conditional" title={`Runs only when rule ${node.condition}${node.conditionTrigger ? ` fires (${node.conditionTrigger})` : " fires"}`}>
            if {node.conditionTrigger ?? node.condition}
          </span>
        )}
        {node.restructured && <span className="org-chip repair">restructured</span>}
        {node.preserved && <span className="org-chip preserved" title="Preserved across the restructuring by hash and lineage">preserved</span>}
        {node.discarded && <span className="org-chip discard">discarded</span>}
        {node.attempts > 1 && <span className="org-chip">×{node.attempts}</span>}
        {node.invalidInputs.length > 0 && <span className="org-chip repair">failed handoff in</span>}
      </span>
      <span className="org-node-foot">
        {node.status === "skipped" || node.status === "blocked" || node.status === "planned" ? (
          <span>
            {node.status === "skipped"
              ? "not executed · condition not met"
              : node.status === "blocked"
                ? "not executed · upstream handoff failed"
                : "planned · not run"}
          </span>
        ) : (
          <>
            <span>{tin !== null || tout !== null ? `${fmtInt(tin)}→${fmtInt(tout)} tok` : "tokens —"}</span>
            <span>{fmtMs(num(r.duration_ms))}</span>
            {load !== null && (
              <span className={`org-load ${lt.tone}`} title={`load_duration_ms = ${load} · ${lt.label}`}>
                load {fmtMs(load)}
              </span>
            )}
          </>
        )}
      </span>
    </button>
  );
}

function GroupBox({
  group,
  nodes,
  children,
}: {
  group: GraphGroup;
  nodes: GraphNode[];
  children: React.ReactNode;
}) {
  const orders = nodes
    .filter((n) => n.order !== null)
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    .map((n) => `#${n.order} ${n.id}`);
  return (
    <div className={`org-group ${group.type}`}>
      <div className="org-group-head">
        {group.type === "parallel" ? (
          <>
            <strong>Independent branches</strong> <span className="mono">{group.name}</span> · {nodes.length} branches
            <div className="org-group-sub">
              {LOGICAL_PARALLEL_TEXT}
              {orders.length > 1 ? ` · physical order ${orders.join(" → ")}` : ""}
            </div>
          </>
        ) : (
          <>
            <strong>Competing candidates</strong> <span className="mono">{group.name}</span> · isolated identical workspaces
            <div className="org-group-sub">A selector keeps only the smallest eligible diff (public tests, AST valid, scope clean)</div>
          </>
        )}
      </div>
      <div className="org-group-body">{children}</div>
    </div>
  );
}

export function OrgGraph({
  model,
  selectedId,
  onSelect,
  label,
}: {
  model: GraphModel;
  selectedId: string | null;
  onSelect: (id: string) => void;
  label: string;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const wrapRef = useRef<HTMLDivElement>(null);
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const [geo, setGeo] = useState<{ w: number; h: number; paths: EdgePath[] }>({ w: 0, h: 0, paths: [] });

  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    const measure = () => {
      const box = wrap.getBoundingClientRect();
      const paths: EdgePath[] = [];
      for (const edge of model.edges) {
        const a = refs.current.get(edge.from);
        const b = refs.current.get(edge.to);
        if (!a || !b) continue;
        const ra = a.getBoundingClientRect();
        const rb = b.getBoundingClientRect();
        paths.push({
          edge,
          x1: ra.left - box.left + ra.width / 2,
          y1: ra.bottom - box.top,
          x2: rb.left - box.left + rb.width / 2,
          y2: rb.top - box.top,
        });
      }
      setGeo({ w: box.width, h: box.height, paths });
    };
    measure();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(wrap);
    refs.current.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [model]);

  const register = (id: string, el: HTMLButtonElement | null) => {
    if (el) refs.current.set(id, el);
    else refs.current.delete(id);
  };

  if (model.nodes.length === 0) {
    return <div className="empty-state compact">No organization graph was recorded for this arm.</div>;
  }

  return (
    <div className="org-graph" ref={wrapRef} role="group" aria-label={label}>
      <svg className="org-edges" width={geo.w} height={geo.h} aria-hidden="true">
        <defs>
          {(Object.keys(EDGE_COLORS) as EdgeTone[]).map((tone) => (
            <marker key={tone} id={`${uid}-${tone}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
              <path d="M 0 0 L 10 5 L 0 10 z" fill={EDGE_COLORS[tone]} />
            </marker>
          ))}
        </defs>
        {geo.paths.map((p) => {
          const tone = edgeTone(p.edge);
          const dash = tone === "invalid" || tone === "conditional" ? "6 4" : tone === "design" ? "1.5 4" : undefined;
          const midX = (p.x1 + p.x2) / 2;
          const midY = (p.y1 + p.y2) / 2;
          return (
            <g key={p.edge.id}>
              <path
                d={pathD(p)}
                fill="none"
                stroke={EDGE_COLORS[tone]}
                strokeWidth={tone === "invalid" ? 2.2 : tone === "valid" ? 1.9 : 1.5}
                strokeDasharray={dash}
                strokeLinecap={tone === "design" ? "round" : undefined}
                markerEnd={`url(#${uid}-${tone})`}
              />
              {tone === "invalid" && (
                <text className="org-edge-label err" x={midX} y={midY} textAnchor="middle" dominantBaseline="middle">
                  ✕ {p.edge.label ?? "handoff failed"}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {model.layers.map((items, li) => (
        <div className="org-layer" key={li}>
          {items.map((item) =>
            item.type === "node" ? (
              <NodeCard key={item.node.id} node={item.node} selected={item.node.id === selectedId} register={register} onSelect={onSelect} />
            ) : (
              <GroupBox key={item.group.key} group={item.group} nodes={item.nodes}>
                {item.nodes.map((n) => (
                  <NodeCard key={n.id} node={n} selected={n.id === selectedId} register={register} onSelect={onSelect} />
                ))}
              </GroupBox>
            )
          )}
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* One side of the side-by-side comparison                             */
/* ------------------------------------------------------------------ */

export function OrgGraphPanel({
  side,
  arm,
  model,
  selectedId,
  onSelectNode,
  onOpenTrace,
}: {
  side: "left" | "right";
  arm: OrgTaskArm | null;
  model: GraphModel;
  selectedId: string | null;
  onSelectNode: (id: string) => void;
  onOpenTrace: () => void;
}) {
  if (!arm) {
    return (
      <section className={`card org-panel org-panel-${side}`} aria-label={`${side} arm`}>
        <div className="empty-state compact">No arm selected for the {side} side.</div>
      </section>
    );
  }
  const info = armInfoOf(arm);
  const trace = arm.organization_trace;
  const failedHandoffs = (trace?.handoff_artifacts ?? []).filter((a) => a.valid === false);
  const blockedNodes = model.blockedIds.map((id) => model.byId.get(id)?.title ?? id);
  const switches = trace?.model_switches ?? [];
  const secondary = strList(trace?.initial_organization?.secondary_patterns);
  const pattern = model.pattern ?? arm.selected_pattern;
  const logicalBranches = trace?.logical_parallel_branches ?? 0;
  const restructure = restructureState(arm);
  // A designer was called even when its proposal never became an organization.
  const hasDesigner = info.dynamic || Boolean(trace?.designer_model);

  return (
    <section className={`card org-panel org-panel-${side}`} aria-label={`${side} arm: ${info.displayArm}`}>
      <div className="org-panel-head">
        <div className="org-panel-title">
          <span className="org-side">{side === "left" ? "Left" : "Right"}</span>
          <ArmDot info={info} />
          <strong className="mono-wrap">{info.displayArm}</strong>
          <ExploratoryBadge info={info} />
          {info.mixed && <Badge tone="warn" title="Designer and workers use different models: a bundle, never a same-model gain; swap time is part of its cost">mixed-model</Badge>}
        </div>
        <button type="button" className="btn btn-sm" onClick={onOpenTrace} title="Load this arm's recorded step-by-step events in Playground & Trace">
          Open Raw Step Trace →
        </button>
      </div>

      <div className="org-badge-row">
        <OutcomeBadge success={arm.task_success} reason={arm.missing_reason} />
        <Badge tone="neutral" title="Model recorded for this arm">{arm.model}</Badge>
        {arm.seed != null && (
          <Badge tone="neutral" title="Seed of this cell">
            seed {arm.seed}
          </Badge>
        )}
        {model.direct ? (
          <DirectBadge />
        ) : pattern ? (
          <Badge tone="info" title="Selected organization pattern">
            pattern: {pattern}
          </Badge>
        ) : hasDesigner ? (
          <Badge
            tone={arm.rejected_count > 0 ? "err" : "warn"}
            title={
              arm.rejected_count > 0
                ? "The designer ran, but every proposal was rejected by the host, so no organization was admitted and no worker node executed."
                : "The designer ran, but no organization was admitted for this cell."
            }
          >
            {arm.rejected_count > 0 ? "proposal rejected" : "designer not admitted"}
          </Badge>
        ) : (
          <Badge tone="null" title="This arm follows a fixed procedure: there is no designer, so there is no organization rationale to inspect.">
            no designer (baseline)
          </Badge>
        )}
        {secondary.map((p) => (
          <Badge key={p} tone="info" title="Secondary pattern">
            + {p}
          </Badge>
        ))}
        {restructure.admitted ? (
          <Badge tone="purple" title="A restructuring proposal was admitted and executed">
            ↻ restructured
          </Badge>
        ) : (
          restructure.attempted && (
            <Badge tone="warn" title="A redesign was requested after a failure, but the host did not admit a new organization: the original execution output was retained.">
              ↻ redesign attempted, not admitted
            </Badge>
          )
        )}
        {arm.rejected_count > 0 && (
          <Badge tone="warn" title="Organization proposals the host rejected before execution">
            {arm.rejected_count} rejected plan{arm.rejected_count === 1 ? "" : "s"}
          </Badge>
        )}
      </div>

      <div className="org-stat-row">
        <span>
          <b>{arm.nodes_count}</b> node{arm.nodes_count === 1 ? "" : "s"}
        </span>
        <span>
          <b>{fmtMs(arm.duration_ms)}</b>
        </span>
        <span>
          <b>{fmtInt(arm.total_tokens)}</b> tok
        </span>
        {logicalBranches > 0 && (
          <span title="Logically independent branches executed one at a time on a single GPU">
            <b>{logicalBranches}</b> logical branches · {trace?.physical_execution_mode ?? "sequential"}
          </span>
        )}
        {switches.length > 0 && (
          <span title={switches.map(switchSummary).join("\n")}>
            <b>{switches.length}</b> model switch{switches.length === 1 ? "" : "es"}
          </span>
        )}
      </div>

      {arm.rationale && (
        <div className="org-rationale">
          <span className="kv-k">Designer rationale</span>
          <div>
            <Note text={arm.rationale} limit={170} />
          </div>
        </div>
      )}

      {(failedHandoffs.length > 0 || blockedNodes.length > 0) && (
        <div className="org-note err" role="alert">
          <strong>Failed handoff</strong>
          {failedHandoffs.length > 0 && (
            <>
              {" "}
              — artifact{failedHandoffs.length === 1 ? "" : "s"} <span className="mono">{failedHandoffs.map((a) => a.artifact_id).join(", ")}</span> invalid
            </>
          )}
          {blockedNodes.length > 0 && (
            <>
              ; blocked downstream: <span className="mono">{blockedNodes.join(", ")}</span>
            </>
          )}
          .
        </div>
      )}

      {model.plannedOnly && <div className="org-note info">No execution record: showing the planned organization only.</div>}

      <OrgGraph model={model} selectedId={selectedId} onSelect={onSelectNode} label={`${side} organization graph for ${info.displayArm}`} />
      {!trace && <div className="cell-sub">{NA} No organization trace is attached to this arm.</div>}
    </section>
  );
}
