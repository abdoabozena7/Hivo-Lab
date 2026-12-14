import React from "react";
import type { OrgTaskArm, OrgTaskOrganization } from "../types";
import { NA, fmtInt, fmtMs, isRec, num, prettyKey, str, strList } from "../utils";
import { Badge, GenericKV, JsonBlock, KV, LazyDetails, Note } from "./common";
import { HBars, type HBarRow } from "./charts";
import { ArmDot, DirectBadge, EffortBadge, ExploratoryBadge, OutcomeBadge } from "./OrgGraphPanel";
import {
  KIND_LABEL,
  LOGICAL_PARALLEL_TEXT,
  ROLE_COLOR,
  armInfoOf,
  diffRestructuring,
  loadTone,
  mergeHandoffs,
  modelLabel,
  outcomeTone,
  roleCostRows,
  summarizeOrg,
  type DiffNode,
  type GraphModel,
  type GraphNode,
  type HandoffRow,
} from "./orgModel";

interface Props {
  task: OrgTaskOrganization;
  side: "left" | "right";
  arm: OrgTaskArm;
  model: GraphModel;
  nodeId: string | null;
  onSelectNode: (id: string) => void;
  onOpenTrace: () => void;
  onBackToGraphs: () => void;
}

function Section({
  title,
  count,
  hint,
  tone,
  children,
}: {
  title: string;
  count?: number | string;
  hint?: React.ReactNode;
  tone?: "err" | "warn";
  children: React.ReactNode;
}) {
  return (
    <div className={`org-section ${tone ?? ""}`}>
      <div className="org-section-title">
        <span>{title}</span>
        {count !== undefined && <span className="org-count">{count}</span>}
      </div>
      {hint && <div className="org-section-hint">{hint}</div>}
      {children}
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  const cls = status === "passed" ? "ok" : status === "failed" ? "err" : status === "blocked" ? "warn" : "";
  return <span className={`pill ${cls}`}>{status}</span>;
}

function scalarText(v: unknown): string | null {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") return String(v);
  return JSON.stringify(v);
}

function ChipList({
  items,
  empty,
  onPick,
  known,
}: {
  items: string[];
  empty: string;
  onPick?: (id: string) => void;
  known?: (id: string) => boolean;
}) {
  if (items.length === 0) return <div className="cell-sub">{empty}</div>;
  return (
    <div className="tag-row">
      {items.map((id) =>
        onPick && (!known || known(id)) ? (
          <button key={id} type="button" className="tag tag-link" onClick={() => onPick(id)} title={`Select ${id}`}>
            {id}
          </button>
        ) : (
          <span key={id} className="tag org-path">
            {id}
          </span>
        )
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Node-level sections                                                 */
/* ------------------------------------------------------------------ */

function NodeSections({ node, model, trace, onSelectNode }: { node: GraphNode; model: GraphModel; trace: OrgTaskArm["organization_trace"] | null; onSelectNode: (id: string) => void }) {
  const r = node.rec;
  const spec = node.spec;
  const known = (id: string) => model.byId.has(id);
  const downstream = model.nodes.filter((n) => n.deps.includes(node.id)).map((n) => n.id);
  const acceptance = spec ? strList(spec.acceptance_checks) : [];
  const inputs = spec ? strList(spec.inputs) : [];
  const allowedTools = r.allowed_tools?.length ? r.allowed_tools : spec ? strList(spec.allowed_tools) : [];
  const readScope = r.read_scope?.length ? r.read_scope : spec ? strList(spec.read_scope) : [];
  const writeScope = r.write_scope?.length ? r.write_scope : spec ? strList(spec.write_scope) : [];
  const load = num(r.load_duration_ms);
  const lt = loadTone(load);
  const executed = model.nodes.filter((n) => n.order !== null).length;
  const handoffs = mergeHandoffs(trace ?? null);
  const relevant = (h: HandoffRow) => h.producer === node.id || h.consumers.includes(node.id);
  const nodeHandoffs = [...handoffs].sort((a, b) => Number(relevant(b)) - Number(relevant(a)));
  const failures = trace?.handoff_failures ?? [];
  const evaluations = trace?.candidate_evaluations ?? [];
  const decisions = trace?.conditional_decisions ?? [];
  const showEvaluations = evaluations.length > 0 || node.role === "selector" || node.kind === "candidate";
  const eligible = evaluations.filter((e) => e.public_passed === true && e.ast_valid && e.scope_ok);
  const ruleWinner = [...eligible].sort((a, b) => a.changed_lines - b.changed_lines || a.candidate_id.localeCompare(b.candidate_id))[0] ?? null;
  const recordedWinner = evaluations.find((e) => e.selected) ?? null;
  const mismatch = evaluations.length > 0 && (ruleWinner?.candidate_id ?? null) !== (recordedWinner?.candidate_id ?? null);
  const decisionsSorted = [...decisions].sort((a, b) => Number(JSON.stringify(b).includes(`"${node.id}"`)) - Number(JSON.stringify(a).includes(`"${node.id}"`)));

  return (
    <>
      <Section title="Identity & wiring">
        <div className="org-node-head">
          <span className={`org-kindtag kind-${node.kind}`}>{KIND_LABEL[node.kind]}</span>
          <strong>{node.title}</strong>
          <span className="mono-wrap neutral-text">{node.synthetic ? "derived from trace" : node.id}</span>
          <StatusPill status={node.status} />
        </div>
        {r.responsibility && <p className="org-resp">{r.responsibility}</p>}
        {node.synthetic && (
          <div className="org-note info">
            The trace records a designer call but no node record for it, so this Planning node is derived from the organization trace (designer model, rejected proposals, accepted plan).
          </div>
        )}
        {r.error && (
          <div className="org-note err">
            <strong>Error</strong> <span className="mono-wrap">{r.error}</span>
          </div>
        )}
        <div className="kv-grid">
          <KV label="Role" value={node.role} />
          <KV
            label="Physical order"
            value={node.order !== null ? `#${node.order} of ${executed}` : NA}
            title="Position in the recorded execution: independent branches still run one after another on a single GPU"
          />
          <KV label="Expected artifact" value={r.expected_artifact_type ?? (spec ? str(spec.expected_artifact_type) : null)} />
          <KV label="Produced artifact" value={r.artifact_id} />
          <KV label="Max requests" value={spec ? scalarText(spec.max_requests) : null} />
          <KV label="Attempts" value={node.attempts > 1 ? String(node.attempts) : "1"} />
        </div>
        <div className="org-rel">
          <span className="kv-k">Depends on</span>
          <ChipList items={node.deps} empty={node.kind === "planning" ? "Designs the organization first" : "No upstream dependency"} onPick={onSelectNode} known={known} />
        </div>
        <div className="org-rel">
          <span className="kv-k">Feeds</span>
          <ChipList items={downstream} empty="No downstream node" onPick={onSelectNode} known={known} />
        </div>
        <div className="tag-row org-facets">
          {node.parallelGroup && <Badge tone="info" wrap title={`logical_parallel_group = ${node.parallelGroup}`}>{LOGICAL_PARALLEL_TEXT}</Badge>}
          {node.candidateGroup && (
            <Badge tone="purple" wrap title={`candidate_group = ${node.candidateGroup}`}>
              Candidate group {node.candidateGroup} · isolated workspace
            </Badge>
          )}
          {node.condition && (
            <Badge tone="warn" wrap title="Conditional node: activated by a recorded rule">
              Conditional · rule {node.condition}
              {node.conditionTrigger ? ` (${node.conditionTrigger})` : ""}
            </Badge>
          )}
          {node.restructured && <Badge tone="err">created by restructuring</Badge>}
          {node.preserved && <Badge tone="ok">preserved across restructuring</Badge>}
          {node.discarded && <Badge tone="err">discarded by restructuring</Badge>}
        </div>
      </Section>

      <Section title="Role-specific prompt & inputs">
        {r.prompt ? <pre className="code-block">{r.prompt}</pre> : <div className="cell-sub">No prompt was recorded for this node{node.synthetic ? " (derived node)" : ""}.</div>}
        {inputs.length > 0 && (
          <div className="org-rel">
            <span className="kv-k">Artifact inputs</span>
            <ChipList items={inputs} empty="" />
          </div>
        )}
        {acceptance.length > 0 && (
          <div className="org-rel">
            <span className="kv-k">Acceptance checks (public evidence only)</span>
            <ul className="org-list">
              {acceptance.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </div>
        )}
        {r.output_summary && (
          <div className="org-rel">
            <span className="kv-k">Output summary</span>
            <div className="org-quote">
              <Note text={r.output_summary} limit={260} />
            </div>
          </div>
        )}
      </Section>

      <Section title="Model, reasoning effort & timing">
        <div className="kv-grid">
          <KV label="Model" value={r.model} />
          <KV label="Model profile" value={r.model_profile_id} />
          <KV label="Reasoning effort" value={r.reasoning_effort ? <EffortBadge effort={r.reasoning_effort} /> : "default"} />
          <KV label="Duration" value={fmtMs(num(r.duration_ms))} />
          <KV label="Tokens in" value={fmtInt(num(r.tokens_in))} />
          <KV label="Tokens out" value={fmtInt(num(r.tokens_out))} />
          <KV label="Reasoning tokens" value={fmtInt(num(r.reasoning_tokens))} title="Measured breakdown inside the output tokens; never added on top" />
          <KV label="load_duration_ms" value={load === null ? NA : fmtMs(load)} />
        </div>
        <div className={`org-note ${lt.tone === "ok" ? "ok" : lt.tone === "neutral" ? "info" : lt.tone}`}>
          {load === null ? (
            <>load_duration_ms was not measured for this node, so a weight reload can be neither confirmed nor ruled out.</>
          ) : lt.tone === "ok" ? (
            <>
              <strong>Warm switch — zero weight reload.</strong> load_duration_ms = {fmtMs(load)}: the weights stayed resident, so changing role or reasoning effort (low ↔ high) did not reload the model.
            </>
          ) : lt.tone === "warn" ? (
            <>
              <strong>Partial load.</strong> load_duration_ms = {fmtMs(load)}: longer than a warm switch but far below a full weight load.
            </>
          ) : (
            <>
              <strong>Weights were (re)loaded.</strong> load_duration_ms = {fmtMs(load)}: a cold start or a model swap, charged to the shared clock.
            </>
          )}
        </div>
      </Section>

      <Section title="Tools & file scopes">
        <div className="org-rel">
          <span className="kv-k">Allowed tools</span>
          <ChipList items={allowedTools} empty="No tools recorded" />
        </div>
        <div className="org-rel">
          <span className="kv-k">read_scope</span>
          <ChipList items={readScope} empty="No read scope recorded" />
        </div>
        <div className="org-rel">
          <span className="kv-k">write_scope</span>
          <ChipList items={writeScope} empty="None: this role is read-only" />
        </div>
      </Section>

      <Section
        title="Handoff artifacts — expected vs actual"
        count={handoffs.length}
        tone={failures.length > 0 || handoffs.some((h) => h.valid === false) ? "err" : undefined}
        hint="Rows touching the selected node come first. An artifact input also requires the producer's validated output."
      >
        {nodeHandoffs.length === 0 ? (
          <div className="cell-sub">No typed handoff is declared or recorded for this organization.</div>
        ) : (
          <div className="org-card-list">
            {nodeHandoffs.map((h) => {
              const bad = h.produced && h.valid === false;
              const blocked = bad ? h.consumers.filter((c) => known(c)) : [];
              return (
                <div key={h.id} className={`org-handoff ${bad ? "bad" : ""} ${relevant(h) ? "relevant" : ""}`}>
                  <div className="org-handoff-top">
                    <strong className="mono-wrap">{h.id}</strong>
                    {h.type && <span className="tag">{h.type}</span>}
                    {bad ? (
                      <Badge tone="err">✗ INVALID</Badge>
                    ) : h.produced && h.valid ? (
                      <Badge tone="ok">✓ valid</Badge>
                    ) : h.produced ? (
                      <Badge tone="neutral">produced · validity unknown</Badge>
                    ) : (
                      <Badge tone="warn">expected · not produced</Badge>
                    )}
                    {!h.expected && h.produced && <Badge tone="info">undeclared</Badge>}
                  </div>
                  <div className="org-handoff-flow">
                    <span className="kv-k">producer</span>
                    {h.producer ? <ChipList items={[h.producer]} empty="" onPick={onSelectNode} known={known} /> : NA}
                    <span aria-hidden="true">→</span>
                    <span className="kv-k">consumers</span>
                    <ChipList items={h.consumers} empty="none" onPick={onSelectNode} known={known} />
                  </div>
                  {h.requiredFields.length > 0 && (
                    <div className="cell-sub">
                      required fields: <span className="mono">{h.requiredFields.join(", ")}</span>
                    </div>
                  )}
                  {h.summary && <div className="org-quote"><Note text={h.summary} limit={200} /></div>}
                  {h.error && (
                    <div className="org-note err">
                      <span className="mono-wrap">{h.error}</span>
                    </div>
                  )}
                  {blocked.length > 0 && (
                    <div className="err-text cell-sub">
                      Blocked downstream: <span className="mono">{blocked.join(", ")}</span>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
        {failures.length > 0 && (
          <div className="org-failures">
            <div className="kv-k err-text">Failed handoffs ({failures.length}) — recorded by the host</div>
            {failures.map((f, i) => (
              <div key={i} className="org-failure">
                <GenericKV record={f} />
              </div>
            ))}
          </div>
        )}
      </Section>

      {showEvaluations && (
        <Section
          title="Candidate evaluation & selection"
          count={evaluations.length}
          hint="Host rule: reject scope, AST or public-test failures, keep the smallest changed-line diff, break ties by candidate ID. No eligible patch means no winner; prose cannot override it."
        >
          {evaluations.length === 0 ? (
            <div className="cell-sub">No candidate evaluation was recorded for this arm.</div>
          ) : (
            <>
              <div className="table-scroll">
                <table className="dense">
                  <thead>
                    <tr>
                      <th>Candidate</th>
                      <th>Public tests</th>
                      <th>AST valid</th>
                      <th>Scope ok</th>
                      <th>Changed lines</th>
                      <th>Outcome</th>
                    </tr>
                  </thead>
                  <tbody>
                    {evaluations.map((e) => {
                      const ok = e.public_passed === true && e.ast_valid && e.scope_ok;
                      return (
                        <tr key={e.candidate_id} className={e.selected ? "row-selected" : ""}>
                          <td className="mono">{e.candidate_id}</td>
                          <td className={e.public_passed === true ? "ok-text" : e.public_passed === false ? "err-text" : "na"}>
                            {e.public_passed === null ? "n/a" : e.public_passed ? "✓ pass" : "✗ fail"}
                          </td>
                          <td className={e.ast_valid ? "ok-text" : "err-text"}>{e.ast_valid ? "✓" : "✗"}</td>
                          <td className={e.scope_ok ? "ok-text" : "err-text"}>{e.scope_ok ? "✓" : "✗"}</td>
                          <td className="mono">{fmtInt(e.changed_lines)}</td>
                          <td>
                            {e.selected ? (
                              <Badge tone="purple">★ selected</Badge>
                            ) : ok ? (
                              <Badge tone="ok">eligible</Badge>
                            ) : (
                              <Badge tone="err">rejected</Badge>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {eligible.length === 0 && <div className="org-note warn">No candidate is eligible, so the host selects no winner.</div>}
              {mismatch && (
                <div className="org-note err">
                  The recorded selection ({recordedWinner?.candidate_id ?? "none"}) differs from what the host rule yields ({ruleWinner?.candidate_id ?? "none"}). Check the raw trace.
                </div>
              )}
            </>
          )}
        </Section>
      )}

      {decisions.length > 0 && (
        <Section title="Conditional decisions" count={decisions.length} hint="Which conditional rules fired, and which nodes they activated or skipped.">
          <div className="org-card-list">
            {decisionsSorted.map((d, i) => {
              const mine = JSON.stringify(d).includes(`"${node.id}"`);
              return (
                <div key={i} className={`org-decision ${mine ? "relevant" : ""}`}>
                  <div className="org-handoff-top">
                    <strong className="mono-wrap">{str(d.rule_id) ?? `decision ${i + 1}`}</strong>
                    {mine && <Badge tone="info">involves this node</Badge>}
                  </div>
                  <GenericKV record={d} skip={["rule_id"]} />
                </div>
              );
            })}
          </div>
        </Section>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Arm-level sections                                                  */
/* ------------------------------------------------------------------ */

function DiffColumn({ nodes, empty }: { nodes: DiffNode[]; empty: string }) {
  if (nodes.length === 0) return <div className="cell-sub">{empty}</div>;
  return (
    <div className="org-diff-nodes">
      {nodes.map((n) => (
        <div key={`${n.id}-${n.state}`} className={`org-diff-node ${n.state}`} title={`${n.title} (${n.role})`}>
          <span className="org-diff-mark" aria-hidden="true">
            {n.state === "added" ? "+" : n.state === "removed" ? "−" : n.state === "preserved" || n.state === "retained" ? "=" : "↻"}
          </span>
          <span className="mono-wrap">{n.id}</span>
          <span className="cell-sub">{n.role}</span>
          <span className="org-diff-state">
            {n.state === "preserved" ? "preserved" : n.state === "retained" ? "retained" : n.state === "removed" ? "discarded" : n.state === "rerun" ? "re-run" : "new"}
          </span>
        </div>
      ))}
    </div>
  );
}

function ArmSections({ arm, model, task, onOpenTrace }: { arm: OrgTaskArm; model: GraphModel; task: OrgTaskOrganization; onOpenTrace: () => void }) {
  const trace = arm.organization_trace ?? null;
  const info = armInfoOf(arm);
  const org = trace && (isRec(trace.initial_organization) ? trace.initial_organization : isRec(trace.final_organization) ? trace.final_organization : null);
  const finalOrg = trace && isRec(trace.final_organization) ? trace.final_organization : null;
  const summary = summarizeOrg(org);
  const policy = summarizeOrg(finalOrg ?? org).policy;
  const rejected = trace?.rejected_organizations ?? [];
  const events = trace?.restructuring_events ?? [];
  const switches = trace?.model_switches ?? [];
  const costs = roleCostRows(trace, model);
  const executedNodes = model.nodes.filter((n) => n.order !== null).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const statusCount = (s: string) => model.nodes.filter((n) => !n.synthetic && n.status === s).length;
  const hasDesigner = Boolean(trace?.designer_model) || Boolean(org);
  const switchTotal = switches.reduce((acc, s) => acc + (num(s.load_duration_ms) ?? 0), 0);
  const switchMeasured = switches.some((s) => num(s.load_duration_ms) !== null);
  const evictionMeasured = switches.some((s) => num(s.eviction_duration_ms) !== null);
  const evictionTotal = switches.reduce((acc, s) => acc + (num(s.eviction_duration_ms) ?? 0), 0);
  const pattern = summary.pattern ?? arm.selected_pattern;
  const totalTokens = costs.reduce((acc, c) => acc + (c.input ?? 0) + (c.output ?? 0), 0);
  const bars: HBarRow[] = costs
    .map((c) => {
      const tokens = (c.input ?? 0) + (c.output ?? 0);
      return {
        id: c.role,
        label: c.role,
        value: c.input === null && c.output === null ? null : tokens,
        color: ROLE_COLOR[c.role] ?? "#6b7a70",
        display: `${c.input === null && c.output === null ? NA : fmtInt(tokens)} tok · ${fmtMs(c.latencyMs)}`,
        sub: `${fmtInt(c.calls)} call${c.calls === 1 ? "" : "s"}`,
      };
    })
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));

  return (
    <>
      <Section title="Designer decision" hint={hasDesigner ? "Concise external rationale, characteristics, uncertainties and assumptions as recorded; no hidden chain-of-thought." : undefined}>
        {!hasDesigner ? (
          <div className="cell-sub">
            {info.baseline ? "This arm has no designer: it follows a fixed procedure, so there is no organization rationale to inspect." : "No designer decision was recorded for this arm."}
          </div>
        ) : (
          <>
            <div className="tag-row">
              {model.direct ? (
                <DirectBadge />
              ) : pattern ? (
                <Badge tone="info">pattern: {pattern}</Badge>
              ) : (
                <Badge
                  tone={arm.rejected_count > 0 ? "err" : "warn"}
                  title={arm.rejected_count > 0 ? "The designer ran, but every proposal was rejected by the host: no organization was admitted." : "The designer ran, but no organization was admitted."}
                >
                  {arm.rejected_count > 0 ? "proposal rejected" : "designer not admitted"}
                </Badge>
              )}
              {summary.secondary.map((p) => (
                <Badge key={p} tone="info">+ {p}</Badge>
              ))}
              {trace?.designer_model && (
                <Badge tone="purple" title="Designer model and reasoning effort">
                  designer {modelLabel(trace.designer_model, trace.designer_reasoning_effort)}
                </Badge>
              )}
              {trace?.worker_model && (
                <Badge tone="neutral" title="Worker model for execution roles">
                  workers {trace.worker_model}
                </Badge>
              )}
            </div>
            {(arm.rationale ?? summary.rationale) && (
              <div className="org-rel">
                <span className="kv-k">Rationale</span>
                <div className="org-quote">{arm.rationale ?? summary.rationale}</div>
              </div>
            )}
            {Object.keys(summary.characteristics).length > 0 && (
              <div className="org-rel">
                <span className="kv-k">Task characteristics</span>
                <div className="kv-grid">
                  {Object.entries(summary.characteristics).map(([k, v]) => (
                    <KV key={k} label={prettyKey(k)} value={scalarText(v)} />
                  ))}
                </div>
              </div>
            )}
            <div className="org-rel">
              <span className="kv-k">Uncertainties</span>
              {summary.uncertainties.length > 0 ? (
                <ul className="org-list">
                  {summary.uncertainties.map((u, i) => (
                    <li key={i}>{u}</li>
                  ))}
                </ul>
              ) : (
                <div className="cell-sub">None stated.</div>
              )}
            </div>
            <div className="org-rel">
              <span className="kv-k">Assumptions</span>
              {summary.assumptions.length > 0 ? (
                <ul className="org-list">
                  {summary.assumptions.map((u, i) => (
                    <li key={i}>{u}</li>
                  ))}
                </ul>
              ) : (
                <div className="cell-sub">None stated.</div>
              )}
            </div>
            {Object.keys(summary.budget).length > 0 && (
              <div className="org-rel">
                <span className="kv-k">Budget allocation</span>
                <div className="kv-grid">
                  {Object.entries(summary.budget).map(([k, v]) => (
                    <KV key={k} label={prettyKey(k)} value={scalarText(v)} />
                  ))}
                </div>
              </div>
            )}
            {(summary.conditional.length > 0 || summary.recovery.length > 0) && (
              <div className="org-rel">
                <span className="kv-k">Conditional & recovery rules</span>
                <ul className="org-list mono-wrap">
                  {summary.conditional.map((r, i) => (
                    <li key={`c${i}`}>
                      {str(r.rule_id) ?? "rule"}: {str(r.source_node_id) ?? "?"} {str(r.trigger) ?? ""} → activate [{strList(r.activate_node_ids).join(", ")}]
                      {strList(r.skip_node_ids).length > 0 ? ` · skip [${strList(r.skip_node_ids).join(", ")}]` : ""}
                    </li>
                  ))}
                  {summary.recovery.map((r, i) => (
                    <li key={`r${i}`}>
                      {str(r.rule_id) ?? "recovery"}: {str(r.trigger) ?? "?"} → {str(r.action) ?? "?"} (max {scalarText(r.max_attempts) ?? "?"})
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {org && (
              <LazyDetails summary="Normalized organization (JSON)">{() => <JsonBlock value={org} />}</LazyDetails>
            )}
          </>
        )}
      </Section>

      <Section
        title="Rejected organization candidates"
        count={Math.max(rejected.length, arm.rejected_count)}
        tone={rejected.length > 0 ? "warn" : undefined}
        hint="The host validates scopes, tools, profiles and remaining budget before executing anything. A rejected proposal is not an observed execution failure."
      >
        {rejected.length === 0 ? (
          <div className="cell-sub">
            {arm.rejected_count > 0
              ? `${arm.rejected_count} rejected proposal(s) counted, but no details were recorded.`
              : hasDesigner
                ? "None: the first proposal was admitted."
                : "Not applicable: no designer proposes organizations in this arm."}
          </div>
        ) : (
          <div className="org-card-list">
            {rejected.map((rj, i) => (
              <div key={i} className="org-rejected">
                <div className="org-handoff-top">
                  <strong>Attempt {rj.attempt ?? i + 1}</strong>
                  <Badge tone="warn">rejected</Badge>
                  {rj.stage && (
                    <Badge tone="neutral" title="Stage of the run in which the proposal was made">
                      stage: {rj.stage}
                    </Badge>
                  )}
                  {(rj.error_codes ?? []).map((c) => (
                    <Badge key={c} tone="err" wrap>
                      {c}
                    </Badge>
                  ))}
                </div>
                {(rj.errors ?? []).length > 0 && (
                  <ul className="org-list">
                    {(rj.errors ?? []).map((e, j) => (
                      <li key={j} className="mono-wrap">
                        {e}
                      </li>
                    ))}
                  </ul>
                )}
                {rj.raw !== undefined && rj.raw !== null && <LazyDetails summary="Raw rejected proposal">{() => <JsonBlock value={rj.raw} />}</LazyDetails>}
              </div>
            ))}
          </div>
        )}
      </Section>

      <Section
        title="Adaptive restructuring diff"
        count={events.length}
        hint="Each entry is a redesign ATTEMPT. At most one host-validated restructuring per run: valid upstream artifacts are preserved by hash and lineage, invalid descendants are discarded or rerun, and nothing resets the overall budget. A proposal the host does not admit changes nothing."
      >
        {events.length === 0 ? (
          <div className="cell-sub">
            {info.strategy.includes("adaptive")
              ? "No restructuring occurred: no node, handoff, review or public-verification failure triggered one."
              : "Not applicable: this arm cannot restructure after admission."}
          </div>
        ) : (
          <div className="org-card-list">
            {events.map((ev, i) => {
              const diff = diffRestructuring(ev);
              const evidence = ev.evidence ?? "";
              return (
                <div key={i} className={`org-restructure ${diff.admitted ? "" : "not-admitted"}`}>
                  <div className="org-handoff-top">
                    <strong>{diff.admitted ? `Restructuring ${i + 1}` : `Redesign attempt ${i + 1} (not admitted)`}</strong>
                    <Badge tone="warn" wrap>
                      trigger: {ev.trigger}
                    </Badge>
                    {ev.outcome && (
                      <Badge tone={diff.admitted ? outcomeTone(ev.outcome) : "warn"} wrap>
                        outcome: {ev.outcome}
                      </Badge>
                    )}
                  </div>
                  <div className="org-diff">
                    <div className="org-diff-col">
                      <h5>1 · Previous organization</h5>
                      {diff.prevPattern && <Badge tone="info">{diff.prevPattern}</Badge>}
                      <DiffColumn nodes={diff.prev} empty="Previous organization not recorded" />
                    </div>
                    <div className="org-diff-arrow" aria-hidden="true">
                      ↓
                    </div>
                    <div className="org-diff-col trigger">
                      <h5>2 · Trigger &amp; public evidence</h5>
                      {evidence.length > 200 || evidence.includes("\n") ? <pre className="code-block">{evidence}</pre> : <div className="org-quote">{evidence || "No evidence text recorded."}</div>}
                      {ev.budget_remaining_before && Object.keys(ev.budget_remaining_before).length > 0 && (
                        <>
                          <span className="kv-k">Budget remaining before</span>
                          <div className="kv-grid">
                            {Object.entries(ev.budget_remaining_before).map(([k, v]) => (
                              <KV key={k} label={prettyKey(k)} value={scalarText(v)} />
                            ))}
                          </div>
                        </>
                      )}
                    </div>
                    <div className="org-diff-arrow" aria-hidden="true">
                      ↓
                    </div>
                    <div className="org-diff-col">
                      <h5>3 · New organization</h5>
                      {diff.admitted ? (
                        <>
                          {diff.nextPattern && <Badge tone="purple">{diff.nextPattern}</Badge>}
                          <DiffColumn nodes={diff.next} empty="New organization not recorded" />
                        </>
                      ) : (
                        <div className="org-note warn">Redesign proposal not admitted — original execution output retained</div>
                      )}
                    </div>
                  </div>
                  <div className="org-rel">
                    <span className="kv-k">Preserved upstream nodes (by hash &amp; lineage)</span>
                    <ChipList items={ev.preserved_nodes ?? []} empty={diff.admitted ? "None preserved" : "Nothing to preserve: no new organization was admitted"} />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Section>

      <Section title="Role-specific cost breakdown" count={costs.length} hint="Tokens are input + output; reasoning tokens are a measured breakdown inside the output, never added on top.">
        {costs.length === 0 ? (
          <div className="cell-sub">No role cost was recorded for this arm.</div>
        ) : (
          <>
            <HBars ariaLabel="Tokens and latency per role" rows={bars} stacked max={Math.max(totalTokens, 1)} />
            <div className="table-scroll">
              <table className="dense">
                <thead>
                  <tr>
                    <th>Role</th>
                    <th>Calls</th>
                    <th>tokens_in</th>
                    <th>tokens_out</th>
                    <th>reasoning</th>
                    <th>latency</th>
                    <th>load</th>
                  </tr>
                </thead>
                <tbody>
                  {costs.map((c) => (
                    <tr key={c.role}>
                      <td className="mono">
                        <span className="org-role-dot" style={{ background: ROLE_COLOR[c.role] ?? "#6b7a70" }} />
                        {c.role}
                      </td>
                      <td className="mono">{fmtInt(c.calls)}</td>
                      <td className="mono">{fmtInt(c.input)}</td>
                      <td className="mono">{fmtInt(c.output)}</td>
                      <td className="mono">{fmtInt(c.reasoning)}</td>
                      <td className="mono">{fmtMs(c.latencyMs)}</td>
                      <td className="mono">{fmtMs(c.loadMs)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {costs.some((c) => c.derived) && <div className="cell-sub">Aggregated from node records: the trace carries no role_cost_breakdown.</div>}
            <LazyDetails summary="Per-node cost">
              {() => (
                <div className="table-scroll">
                  <table className="dense">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Node</th>
                        <th>Role</th>
                        <th>Model · effort</th>
                        <th>in</th>
                        <th>out</th>
                        <th>reasoning</th>
                        <th>duration</th>
                        <th>load</th>
                      </tr>
                    </thead>
                    <tbody>
                      {model.nodes.map((n) => (
                        <tr key={n.id}>
                          <td className="mono">{n.order ?? NA}</td>
                          <td className="mono">{n.synthetic ? "designer (derived)" : n.id}</td>
                          <td className="mono">{n.role}</td>
                          <td className="mono">{modelLabel(n.rec.model ?? n.rec.model_profile_id, n.rec.reasoning_effort)}</td>
                          <td className="mono">{fmtInt(num(n.rec.tokens_in))}</td>
                          <td className="mono">{fmtInt(num(n.rec.tokens_out))}</td>
                          <td className="mono">{fmtInt(num(n.rec.reasoning_tokens))}</td>
                          <td className="mono">{fmtMs(num(n.rec.duration_ms))}</td>
                          <td className="mono">{fmtMs(num(n.rec.load_duration_ms))}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </LazyDetails>
          </>
        )}
      </Section>

      <Section title="Physical execution & model switches" hint="Logical independence never implies concurrent calls: everything runs serially on the single GPU.">
        <div className="kv-grid">
          <KV label="Logical parallel branches" value={fmtInt(trace?.logical_parallel_branches ?? 0)} />
          <KV label="Physical mode" value={prettyKey(trace?.physical_execution_mode ?? "sequential single gpu")} title="Everything runs one node at a time on the single GPU" />
          <KV label="Model switches" value={fmtInt(switches.length)} />
          <KV
            label="Switch overhead"
            value={switchMeasured ? fmtMs(switchTotal) : NA}
            title="Sum of the measured load_duration_ms across switches; — means the weight load was not measured (null), never zero"
          />
          {switches.length > 0 && <KV label="Eviction time" value={evictionMeasured ? fmtMs(evictionTotal) : NA} title="Sum of the measured eviction_duration_ms across switches" />}
        </div>
        {executedNodes.length > 0 && (
          <div className="org-rel">
            <span className="kv-k">Physical order</span>
            <div className="org-order">
              {executedNodes.map((n, i) => (
                <React.Fragment key={n.id}>
                  {i > 0 && <span aria-hidden="true">→</span>}
                  <span className={`org-order-chip kind-${n.kind}`} title={`${n.title} · ${n.status}`}>
                    #{n.order} {n.id}
                    {n.parallelGroup ? " ∥" : ""}
                  </span>
                </React.Fragment>
              ))}
            </div>
            {model.nodes.some((n) => n.parallelGroup) && <div className="cell-sub">∥ = member of a logical parallel group, still executed in this order.</div>}
          </div>
        )}
        {switches.length === 0 ? (
          <div className="cell-sub">No model switch was recorded (a single resident model served every role).</div>
        ) : (
          <ul className="org-list">
            {switches.map((s, i) => {
              const lt = loadTone(num(s.load_duration_ms));
              const resident = [s.resident_before?.length ? `resident before: ${s.resident_before.join(", ")}` : null, s.resident_after_eviction ? `resident after eviction: ${s.resident_after_eviction.length ? s.resident_after_eviction.join(", ") : "none"}` : null]
                .filter(Boolean)
                .join("\n");
              return (
                <li key={i}>
                  <span className="mono-wrap">
                    {s.from_model} → {s.to_model}
                  </span>{" "}
                  <Badge tone={lt.tone} wrap title={lt.label}>
                    {num(s.load_duration_ms) === null ? "load not measured (null)" : `load ${fmtMs(num(s.load_duration_ms))} · ${lt.label}`}
                  </Badge>
                  {num(s.eviction_duration_ms) !== null && (
                    <Badge tone="neutral" wrap title={resident || "Time to evict the resident model"}>
                      evicted in {fmtMs(num(s.eviction_duration_ms))}
                    </Badge>
                  )}
                  {num(s.duration_ms) !== null && (
                    <Badge tone="neutral" wrap title="Wall time of the switch step as recorded">
                      switch step {fmtMs(num(s.duration_ms))}
                    </Badge>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Section>

      <Section title="Final sealed acceptance results" hint="One evaluation on an independent clean copy after every online action stops; hidden checks, private paths and scores are never visible to any role.">
        <div className="tag-row">
          <OutcomeBadge success={arm.task_success} reason={arm.missing_reason} />
          <Badge tone="neutral">{arm.model}</Badge>
        </div>
        <div className="kv-grid">
          <KV label="Duration" value={fmtMs(arm.duration_ms)} />
          <KV label="Total tokens" value={fmtInt(arm.total_tokens)} />
          <KV label="Nodes passed" value={String(statusCount("passed"))} />
          <KV label="Failed / blocked / skipped" value={`${statusCount("failed")} / ${statusCount("blocked")} / ${statusCount("skipped")}`} />
        </div>
        {Object.keys(policy).length > 0 && (
          <div className="tag-row">
            {Object.entries(policy)
              .filter(([, v]) => typeof v === "boolean")
              .map(([k, v]) => (
                <Badge key={k} tone={v ? "ok" : "neutral"} wrap>
                  {prettyKey(k)}: {String(v)}
                </Badge>
              ))}
            {strList(policy.selection_criteria).map((c) => (
              <Badge key={c} tone="purple" wrap>
                select by {c}
              </Badge>
            ))}
          </div>
        )}
        {arm.task_success === null && arm.missing_reason && <div className="org-note warn">Non-evaluable cell: {arm.missing_reason}. It is retained as null, never counted as a failure.</div>}
        <div className="action-row">
          <button type="button" className="btn btn-primary btn-sm" onClick={onOpenTrace}>
            Open Raw Step Trace →
          </button>
        </div>
        <div className="cell-sub">
          Task {task.case_id} · {task.split} · run <span className="mono">{arm.run_id}</span>
        </div>
      </Section>
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Inspector                                                           */
/* ------------------------------------------------------------------ */

export const OrgInspector = React.forwardRef<HTMLElement, Props>(function OrgInspector(
  { task, side, arm, model, nodeId, onSelectNode, onOpenTrace, onBackToGraphs },
  ref
) {
  const node = nodeId ? model.byId.get(nodeId) ?? null : null;
  const info = armInfoOf(arm);
  return (
    <section className="card org-inspector" ref={ref} aria-label="Node and artifact inspector">
      <div className="org-inspector-head">
        <div>
          <h3 className="section-title" style={{ marginBottom: 4 }}>
            Node &amp; Artifact Inspector
          </h3>
          <div className="org-inspector-ctx">
            <span className="org-side">{side === "left" ? "Left" : "Right"}</span>
            <ArmDot info={info} />
            <span className="mono-wrap">{info.displayArm}</span>
            <ExploratoryBadge info={info} />
            <span aria-hidden="true">›</span>
            <strong>{node ? node.title : "no node selected"}</strong>
          </div>
        </div>
        <div className="action-row">
          <button type="button" className="btn btn-sm" onClick={onBackToGraphs}>
            ↑ Graphs
          </button>
          <button type="button" className="btn btn-primary btn-sm" onClick={onOpenTrace}>
            Open Raw Step Trace →
          </button>
        </div>
      </div>
      <div className="org-inspector-grid">
        <div className="org-col">
          <div className="org-col-title">Selected node</div>
          {node ? (
            <NodeSections node={node} model={model} trace={arm.organization_trace ?? null} onSelectNode={onSelectNode} />
          ) : (
            <div className="empty-state compact">Select a node in either graph to inspect its prompt, scopes, model and handoffs.</div>
          )}
        </div>
        <div className="org-col">
          <div className="org-col-title">Whole arm · {info.displayArm}</div>
          <ArmSections arm={arm} model={model} task={task} onOpenTrace={onOpenTrace} />
        </div>
      </div>
    </section>
  );
});
