import type {
  OrgBenchmarkComparison,
  OrgHandoffArtifact,
  OrgModelSwitch,
  OrgRestructuringEvent,
  OrgRoleCost,
  OrgTaskArm,
  OrgTaskOrganization,
  OrganizationTrace,
  OrganizationTraceNode,
} from "../types";
import { fmtMs, isRec, num, pickStr, recList, str, strList, type Rec } from "../utils";

/* ------------------------------------------------------------------ */
/* Arms                                                                */
/* ------------------------------------------------------------------ */

export interface ArmInfo {
  /** A–E, E′ (exploratory low-effort adaptive), M (mixed-model probe) or `?`. */
  letter: string;
  strategy: string;
  short: string;
  /**
   * What to print instead of the bare strategy id: the strategy plus its designer-effort treatment, so the
   * preregistered `adaptive_org (high)` can never be mistaken for the exploratory `adaptive_org (low · exploratory)`.
   */
  displayArm: string;
  color: string;
  order: number;
  baseline: boolean;
  dynamic: boolean;
  mixed: boolean;
  /** Designer thinking effort when the arm has a designer and it is known. */
  effort: string | null;
  /** Exploratory treatments are reported next to, and never in place of, the preregistered arm. */
  exploratory: boolean;
}

const ARM_DEFS = [
  { key: "single_agent", letter: "A", short: "Single agent", color: "#6b7a70", baseline: true, dynamic: false },
  { key: "fixed_hivo", letter: "B", short: "Fixed Hivo", color: "#2b5f8a", baseline: true, dynamic: false },
  { key: "dynamic_org_low", letter: "C", short: "Dynamic · designer low", color: "#4aa391", baseline: false, dynamic: true },
  { key: "dynamic_org_high", letter: "D", short: "Dynamic · designer high", color: "#0f6e56", baseline: false, dynamic: true },
  { key: "adaptive_org", letter: "E", short: "Adaptive", color: "#6d4a9a", baseline: false, dynamic: true },
];

const MIXED_COLOR = "#c2731a";
const EXPLORATORY_ADAPTIVE_COLOR = "#8a63b8";
const MODEL_TAG = /[a-z0-9._-]+:[0-9.]+[bm]\b/gi;

/** A mixed-model bundle is labelled by strategy, by a separator between two models, or by naming two model tags. */
export function looksMixed(strategy: string | null | undefined, model: string | null | undefined): boolean {
  const s = (strategy ?? "").toLowerCase();
  const m = model ?? "";
  if (s.includes("mixed") || /\bmixed\b/i.test(m)) return true;
  if (/[+→⇢|]|->|\s\/\s|\s&\s/.test(m)) return true;
  const tags = new Set((m.match(MODEL_TAG) ?? []).map((t) => t.toLowerCase()));
  return tags.size >= 2;
}

/**
 * Maps a strategy id to the protocol's arm letter (A–E, E′ = exploratory adaptive, M = mixed-model probe) and a
 * stable colour. `adaptive_org` is E only at the preregistered `high` designer effort; any other effort, or an
 * explicit exploratory flag, makes it E′.
 */
export function armInfo(strategy: string | null | undefined, model?: string | null, designerEffort?: string | null, exploratoryFlag?: boolean): ArmInfo {
  const s = (strategy ?? "").toLowerCase();
  const idx = ARM_DEFS.findIndex((d) => s.includes(d.key));
  const mixed = looksMixed(strategy, model);
  const name = strategy ?? "unknown";
  const effort = designerEffort && designerEffort.trim() ? designerEffort.trim() : null;
  const flagged = exploratoryFlag === true;
  const flaggedName = flagged ? `${name} (exploratory)` : name;
  if (idx < 0) {
    return {
      letter: mixed ? "M" : "?",
      strategy: name,
      short: name,
      displayArm: flaggedName,
      color: mixed ? MIXED_COLOR : "#8a948c",
      order: mixed ? 5 : 6,
      baseline: false,
      dynamic: mixed,
      mixed,
      effort,
      exploratory: flagged,
    };
  }
  const d = ARM_DEFS[idx];
  if (mixed) {
    return {
      letter: "M",
      strategy: name,
      short: `${d.short} · mixed model`,
      displayArm: flaggedName,
      color: MIXED_COLOR,
      order: 5 + idx / 10,
      baseline: false,
      dynamic: d.dynamic,
      mixed: true,
      effort,
      exploratory: flagged,
    };
  }
  if (d.key === "adaptive_org") {
    if (flagged || (effort !== null && effort.toLowerCase() !== "high")) {
      const shown = effort ?? "low";
      return {
        letter: "E′",
        strategy: name,
        short: `Adaptive · designer ${shown} (exploratory)`,
        displayArm: `${name} (${shown} · exploratory)`,
        color: EXPLORATORY_ADAPTIVE_COLOR,
        order: 4.5,
        baseline: false,
        dynamic: true,
        mixed: false,
        effort: shown,
        exploratory: true,
      };
    }
    return {
      letter: "E",
      strategy: name,
      short: effort ? `Adaptive · designer ${effort}` : "Adaptive",
      displayArm: effort ? `${name} (${effort})` : name,
      color: d.color,
      order: 4,
      baseline: false,
      dynamic: true,
      mixed: false,
      effort,
      exploratory: false,
    };
  }
  return {
    letter: d.letter,
    strategy: name,
    short: d.short,
    displayArm: flaggedName,
    color: d.color,
    order: idx,
    baseline: d.baseline,
    dynamic: d.dynamic,
    mixed: false,
    effort,
    exploratory: flagged,
  };
}

/** Arm identity of a per-task arm: the designer effort falls back to the recorded trace when the top-level field is absent. */
export function armInfoOf(arm: Pick<OrgTaskArm, "strategy" | "model"> & Partial<Pick<OrgTaskArm, "designer_reasoning_effort" | "exploratory" | "organization_trace">>): ArmInfo {
  return armInfo(arm.strategy, arm.model, arm.designer_reasoning_effort ?? arm.organization_trace?.designer_reasoning_effort, arm.exploratory);
}

/** Arm identity of a benchmark-comparison row. */
export function armInfoOfRow(r: Pick<OrgBenchmarkComparison, "arm" | "model"> & Partial<Pick<OrgBenchmarkComparison, "designer_reasoning_effort" | "exploratory">>): ArmInfo {
  return armInfo(r.arm, r.model, r.designer_reasoning_effort, r.exploratory);
}

/** Unique per (run, strategy, model, seed): one run can carry several seeds of the same task. */
export function armKey(arm: Pick<OrgTaskArm, "run_id" | "strategy" | "model"> & { seed?: number | null }): string {
  return `${arm.run_id}::${arm.strategy}::${arm.model}::${arm.seed ?? ""}`;
}

/** Rates arrive as fractions; a percent-scaled payload (any value above 1) is tolerated. */
export function rateScale(values: Array<number | null | undefined>): number {
  return values.some((v) => typeof v === "number" && Number.isFinite(v) && v > 1.0000001) ? 0.01 : 1;
}

export function toFrac(v: number | null | undefined, scale: number): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v * scale : null;
}

/** `OD-H03@42` / `OD-H03 (seed 42)` → `OD-H03`. */
export function caseIdFromPairKey(key: string): string {
  return key.trim().split(/[@:#|\s(\/,]/)[0] ?? key;
}

/** `OD-H03@42` → 42; `null` when the label carries no seed. */
export function seedFromPairKey(key: string): number | null {
  const m = /@(\d+)\s*$/.exec(key.trim());
  return m ? Number(m[1]) : null;
}

/** Sorted, de-duplicated finite seeds from any mix of numbers and arrays. */
export function uniqueSeeds(...groups: Array<ReadonlyArray<unknown> | null | undefined>): number[] {
  const out = new Set<number>();
  for (const g of groups) {
    for (const v of g ?? []) {
      const n = typeof v === "number" ? v : typeof v === "string" && /^\d+$/.test(v.trim()) ? Number(v) : NaN;
      if (Number.isFinite(n)) out.add(n);
    }
  }
  return Array.from(out).sort((a, b) => a - b);
}

export interface PairedOutcome {
  pairs: number;
  aPassed: number;
  bPassed: number;
  /** b minus a, in percentage points over the matched evaluable pairs. */
  deltaPp: number | null;
  rescued: string[];
  regressed: string[];
  bothPass: number;
  bothFail: number;
  /** `case@seed` labels of the matched cells. */
  labels: string[];
  /** Observed wall time of each arm over the matched cells, and how many of those cells had a measured duration. */
  aTotalMs: number | null;
  bTotalMs: number | null;
  aTimed: number;
  bTimed: number;
}

/**
 * Descriptive matched-pair comparison of two arms over the cells that carry both (same task AND seed): only cells
 * that are evaluable in both arms (task_success not null) count; null cells are never treated as failures.
 */
export function pairArms(tasks: OrgTaskOrganization[], a: { runId: string; strategy: string }, b: { runId: string; strategy: string }): PairedOutcome {
  let aPassed = 0;
  let bPassed = 0;
  let bothPass = 0;
  let bothFail = 0;
  const rescued: string[] = [];
  const regressed: string[] = [];
  const labels: string[] = [];
  const aMs: number[] = [];
  const bMs: number[] = [];
  for (const t of tasks) {
    const xs = t.arms.filter((arm) => arm.run_id === a.runId && arm.strategy === a.strategy);
    const ys = t.arms.filter((arm) => arm.run_id === b.runId && arm.strategy === b.strategy);
    for (const x of xs) {
      const y = ys.find((arm) => (arm.seed ?? null) === (x.seed ?? null));
      if (!y || x.task_success === null || y.task_success === null) continue;
      const label = x.seed != null ? `${t.case_id}@${x.seed}` : t.case_id;
      labels.push(label);
      if (x.task_success) aPassed += 1;
      if (y.task_success) bPassed += 1;
      if (x.task_success && y.task_success) bothPass += 1;
      else if (!x.task_success && !y.task_success) bothFail += 1;
      else if (y.task_success) rescued.push(label);
      else regressed.push(label);
      if (num(x.duration_ms) !== null) aMs.push(x.duration_ms as number);
      if (num(y.duration_ms) !== null) bMs.push(y.duration_ms as number);
    }
  }
  const pairs = labels.length;
  const total = (values: number[]) => (values.length ? values.reduce((acc, v) => acc + v, 0) : null);
  return {
    pairs,
    aPassed,
    bPassed,
    deltaPp: pairs > 0 ? ((bPassed - aPassed) / pairs) * 100 : null,
    rescued,
    regressed,
    bothPass,
    bothFail,
    labels,
    aTotalMs: total(aMs),
    bTotalMs: total(bMs),
    aTimed: aMs.length,
    bTimed: bMs.length,
  };
}

/* ------------------------------------------------------------------ */
/* Restructuring: attempted vs admitted                                */
/* ------------------------------------------------------------------ */

/**
 * A redesign counts as restructuring ONLY when the host admitted the new organization (`new_org` present or an
 * `admitted` / `execution_completed` outcome). A `not_admitted` proposal has `new_org: null` and changes nothing:
 * the original execution output is retained.
 */
export function isAdmittedRestructure(ev: OrgRestructuringEvent): boolean {
  if (isRec(ev.new_org)) return true;
  const outcome = (ev.outcome ?? "").trim().toLowerCase();
  return outcome === "admitted" || outcome === "execution_completed";
}

export interface RestructureState {
  /** A restructuring proposal was actually admitted. */
  admitted: boolean;
  /** A redesign was requested (whether or not it was admitted). */
  attempted: boolean;
}

export function restructureState(arm: Pick<OrgTaskArm, "restructured" | "organization_trace"> & Partial<Pick<OrgTaskArm, "restructure_attempted">>): RestructureState {
  const events = arm.organization_trace?.restructuring_events ?? [];
  const admitted = Boolean(arm.restructured) && (events.length === 0 || events.some(isAdmittedRestructure));
  const attempted = admitted || Boolean(arm.restructure_attempted ?? events.length > 0);
  return { admitted, attempted };
}

/* ------------------------------------------------------------------ */
/* Node kinds                                                          */
/* ------------------------------------------------------------------ */

export type NodeKind =
  | "planning"
  | "investigation"
  | "implementation"
  | "branch"
  | "candidate"
  | "selection"
  | "verification"
  | "repair"
  | "integration"
  | "direct";

export const NODE_KINDS: { id: NodeKind; label: string; hint: string }[] = [
  { id: "planning", label: "Planning", hint: "Designer / planner chooses and justifies the organization" },
  { id: "investigation", label: "Investigation", hint: "Read-only investigator: competing hypotheses plus public evidence" },
  { id: "implementation", label: "Implementation", hint: "Worker / implementer edits its scoped files" },
  { id: "branch", label: "Independent branch", hint: "Member of a logical_parallel_group; executed sequentially on one GPU" },
  { id: "candidate", label: "Competing candidate", hint: "Member of an isolated candidate_group working from an identical workspace copy" },
  { id: "selection", label: "Selection", hint: "Selector applies the host rule: public tests, AST validity, smallest diff" },
  { id: "verification", label: "Verification / review", hint: "Reviewer or public tester: reads public evidence only" },
  { id: "repair", label: "Repair & restructuring", hint: "Conditional repair node or a node created by a restructuring" },
  { id: "integration", label: "Integration", hint: "Integrator merges typed branch patches" },
  { id: "direct", label: "Direct execution", hint: "One node, ordinary public tool loop, no coordination overhead" },
];

export const KIND_LABEL: Record<NodeKind, string> = Object.fromEntries(NODE_KINDS.map((k) => [k.id, k.label])) as Record<NodeKind, string>;

/** Role colours mirror the node-kind palette in styles.css so cost bars match the graph. */
export const ROLE_COLOR: Record<string, string> = {
  designer: "#5b4bb3",
  planner: "#5b4bb3",
  investigator: "#1f7bb8",
  worker: "#3f8f3f",
  implementer: "#3f8f3f",
  selector: "#b03a8f",
  reviewer: "#b87400",
  tester_public: "#b87400",
  integrator: "#4a6572",
};

export type NodeStatus = "passed" | "failed" | "skipped" | "blocked" | "planned";

export function normStatus(raw: unknown): NodeStatus {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (["passed", "pass", "ok", "success", "succeeded", "completed", "complete"].includes(s)) return "passed";
  if (["failed", "fail", "error", "errored", "timeout"].includes(s)) return "failed";
  if (["skipped", "skip", "not_run"].includes(s)) return "skipped";
  if (["blocked", "block"].includes(s)) return "blocked";
  return "planned";
}

export const LOGICAL_PARALLEL_TEXT = "Logical Parallel · Executed Sequentially on 1 GPU";
const PLANNING_ROLES = new Set(["designer", "planner"]);
export const DESIGNER_NODE_ID = "__designer";
const REPAIR_TRIGGERS = new Set(["on_fail", "on_review_issue"]);

/* ------------------------------------------------------------------ */
/* Graph model                                                         */
/* ------------------------------------------------------------------ */

export interface GraphNode {
  id: string;
  title: string;
  role: string;
  kind: NodeKind;
  status: NodeStatus;
  rec: OrganizationTraceNode;
  spec: Rec | null;
  deps: string[];
  layer: number;
  /** Position in the recorded node list; keeps skipped nodes in a stable place within a layer. */
  index: number;
  /** 1-based physical execution position among nodes that actually ran (single GPU, one at a time). */
  order: number | null;
  parallelGroup: string | null;
  candidateGroup: string | null;
  condition: string | null;
  conditionTrigger: string | null;
  restructured: boolean;
  preserved: boolean;
  discarded: boolean;
  synthetic: boolean;
  attempts: number;
  invalidInputs: string[];
}

export interface GraphEdge {
  id: string;
  from: string;
  to: string;
  conditional: boolean;
  handoff: "none" | "valid" | "invalid";
  design: boolean;
  label: string | null;
}

export interface GraphGroup {
  key: string;
  type: "parallel" | "candidate";
  name: string;
  nodeIds: string[];
}

export type LayerItem = { type: "node"; node: GraphNode } | { type: "group"; group: GraphGroup; nodes: GraphNode[] };

export interface GraphModel {
  nodes: GraphNode[];
  byId: Map<string, GraphNode>;
  layers: LayerItem[][];
  edges: GraphEdge[];
  groups: GraphGroup[];
  pattern: string | null;
  direct: boolean;
  /** True when no execution record exists and the graph shows the planned organization only. */
  plannedOnly: boolean;
  blockedIds: string[];
}

function orgNodes(org: unknown): Rec[] {
  if (!isRec(org)) return [];
  const full = recList(org.nodes);
  if (full.length > 0) return full;
  // Summaries may carry bare node IDs instead of full node specs.
  return [...strList(org.nodes), ...strList(org.node_ids)].map((id) => ({ id }));
}

function groupKey(n: Pick<GraphNode, "candidateGroup" | "parallelGroup">): string | null {
  if (n.candidateGroup) return `cand:${n.candidateGroup}`;
  if (n.parallelGroup) return `par:${n.parallelGroup}`;
  return null;
}

function unique<T>(items: T[]): T[] {
  return Array.from(new Set(items));
}

export function emptyGraph(): GraphModel {
  return { nodes: [], byId: new Map(), layers: [], edges: [], groups: [], pattern: null, direct: false, plannedOnly: false, blockedIds: [] };
}

/**
 * Builds the executable DAG for one arm from its recorded organization trace: executed nodes carry the
 * outcome, organization specs fill in scopes/tools/dependencies, and a synthetic Planning node represents
 * the designer call when the trace records one but no node.
 */
export function buildGraphModel(arm: OrgTaskArm | null): GraphModel {
  const trace: OrganizationTrace | null = arm?.organization_trace ?? null;
  if (!arm || !trace) return emptyGraph();
  const info = armInfoOf(arm);
  const finalOrg = isRec(trace.final_organization) ? trace.final_organization : null;
  const initialOrg = isRec(trace.initial_organization) ? trace.initial_organization : null;
  const events = trace.restructuring_events ?? [];

  const specById = new Map<string, Rec>();
  const rules = new Map<string, Rec>();
  const sources: unknown[] = [finalOrg, initialOrg];
  for (const ev of events) sources.push(ev.new_org, ev.previous_org);
  for (const org of sources) {
    for (const n of orgNodes(org)) {
      const id = str(n.id);
      if (id && !specById.has(id)) specById.set(id, n);
    }
    if (isRec(org)) {
      for (const r of recList(org.conditional_rules)) {
        const rid = str(r.rule_id);
        if (rid && !rules.has(rid)) rules.set(rid, r);
      }
    }
  }
  const repairIds = new Set<string>();
  for (const r of rules.values()) {
    if (REPAIR_TRIGGERS.has(str(r.trigger) ?? "")) strList(r.activate_node_ids).forEach((id) => repairIds.add(id));
  }

  const preserved = new Set<string>();
  const regenerated = new Set<string>();
  const discarded = new Set<string>();
  for (const ev of events) {
    // A redesign the host never admitted changes nothing: no node is discarded, and the original output stays as recorded.
    if (!isAdmittedRestructure(ev)) continue;
    const kept = new Set(strList(ev.preserved_nodes));
    const prev = new Set(orgNodes(ev.previous_org).map((n) => str(n.id)).filter((x): x is string => x !== null));
    const next = new Set(orgNodes(ev.new_org).map((n) => str(n.id)).filter((x): x is string => x !== null));
    kept.forEach((id) => preserved.add(id));
    next.forEach((id) => {
      if (!kept.has(id)) regenerated.add(id);
    });
    prev.forEach((id) => {
      if (!next.has(id) && !kept.has(id)) discarded.add(id);
    });
  }

  // Recorded execution (deduplicated by id: the last record wins, the first position fixes the order).
  const recorded = new Map<string, { rec: OrganizationTraceNode; attempts: number }>();
  for (const rec of trace.executed_nodes ?? []) {
    if (!rec || typeof rec.id !== "string") continue;
    const seen = recorded.get(rec.id);
    recorded.set(rec.id, { rec, attempts: (seen?.attempts ?? 0) + 1 });
  }
  let plannedOnly = false;
  if (recorded.size === 0) {
    const planned = orgNodes(finalOrg ?? initialOrg);
    for (const n of planned) {
      const id = str(n.id);
      if (!id) continue;
      recorded.set(id, {
        attempts: 1,
        rec: {
          id,
          role: str(n.role) ?? "worker",
          title: str(n.title) ?? id,
          responsibility: str(n.responsibility) ?? undefined,
          model_profile_id: str(n.model_profile_id) ?? undefined,
          reasoning_effort: str(n.reasoning_effort),
          status: "planned",
          depends_on: strList(n.depends_on),
          logical_parallel_group: str(n.logical_parallel_group),
          candidate_group: str(n.candidate_group),
          condition: str(n.condition),
          allowed_tools: strList(n.allowed_tools),
          read_scope: strList(n.read_scope),
          write_scope: strList(n.write_scope),
          expected_artifact_type: str(n.expected_artifact_type) ?? undefined,
        },
      });
    }
    plannedOnly = recorded.size > 0;
  }

  const entries: Array<{ rec: OrganizationTraceNode; attempts: number; synthetic: boolean; order: number | null; index: number }> = [];
  const hasPlanning = Array.from(recorded.values()).some((e) => PLANNING_ROLES.has((e.rec.role ?? "").toLowerCase()));
  const wantDesigner = Boolean(trace.designer_model) || (info.dynamic && Boolean(initialOrg || (trace.rejected_organizations?.length ?? 0) > 0));
  if (!hasPlanning && wantDesigner) {
    const cost = trace.role_cost_breakdown?.designer ?? trace.role_cost_breakdown?.planner;
    const accepted = Boolean(initialOrg);
    entries.push({
      attempts: 1 + (trace.rejected_organizations?.length ?? 0),
      synthetic: true,
      order: null,
      index: 0,
      rec: {
        id: DESIGNER_NODE_ID,
        role: "designer",
        title: "Organization design",
        responsibility: "Choose one admitted organization for this task (one-node direct included) and justify it concisely.",
        model: trace.designer_model ?? undefined,
        reasoning_effort: trace.designer_reasoning_effort ?? null,
        status: accepted ? "passed" : "failed",
        depends_on: [],
        output_summary: arm.rationale ?? (initialOrg ? str(initialOrg.rationale) ?? undefined : undefined),
        tokens_in: cost?.input_tokens ?? null,
        tokens_out: cost?.output_tokens ?? null,
        reasoning_tokens: cost?.reasoning_tokens ?? null,
        duration_ms: cost?.latency_ms ?? null,
        load_duration_ms: cost?.load_ms ?? null,
        error: accepted ? null : "No organization was admitted",
      },
    });
  }
  let position = 0;
  let index = 0;
  for (const e of recorded.values()) {
    const ran = !plannedOnly && ["passed", "failed"].includes(normStatus(e.rec.status));
    if (ran) position += 1;
    // The recorded physical_order is authoritative; the listing order is only a fallback for older traces.
    const recordedOrder = typeof e.rec.physical_order === "number" && Number.isFinite(e.rec.physical_order) ? e.rec.physical_order : null;
    entries.push({ ...e, synthetic: false, order: ran ? (recordedOrder ?? position) : null, index: ++index });
  }

  const ids = new Set(entries.map((e) => e.rec.id));
  const artifacts = trace.handoff_artifacts ?? [];

  const nodes: GraphNode[] = entries.map(({ rec, attempts, synthetic, order, index }) => {
    const spec = specById.get(rec.id) ?? null;
    const role = (rec.role || (spec ? str(spec.role) : null) || "worker").toLowerCase();
    const condition = str(rec.condition) ?? (spec ? str(spec.condition) : null);
    const rule = condition ? rules.get(condition) ?? null : null;
    const ruleSource = rule ? str(rule.source_node_id) : null;
    const deps = unique([...(rec.depends_on ?? []), ...(spec ? strList(spec.depends_on) : []), ...(ruleSource ? [ruleSource] : [])]).filter(
      (d) => ids.has(d) && d !== rec.id
    );
    return {
      id: rec.id,
      title: rec.title || rec.id,
      role,
      kind: "implementation",
      status: normStatus(rec.status),
      rec,
      spec,
      deps,
      layer: 0,
      index,
      order,
      parallelGroup: str(rec.logical_parallel_group) ?? (spec ? str(spec.logical_parallel_group) : null),
      candidateGroup: str(rec.candidate_group) ?? (spec ? str(spec.candidate_group) : null),
      condition,
      conditionTrigger: rule ? str(rule.trigger) : null,
      restructured: regenerated.has(rec.id),
      preserved: preserved.has(rec.id),
      discarded: discarded.has(rec.id),
      synthetic,
      attempts,
      invalidInputs: artifacts.filter((a) => a.valid === false && (a.consumers ?? []).includes(rec.id)).map((a) => a.artifact_id),
    };
  });

  const planning = nodes.find((n) => PLANNING_ROLES.has(n.role));
  const work = nodes.filter((n) => !PLANNING_ROLES.has(n.role));
  const pattern = arm.selected_pattern ?? (initialOrg ? str(initialOrg.selected_pattern) : null) ?? (finalOrg ? str(finalOrg.selected_pattern) : null);
  // Direct is a designer outcome; a baseline that merely runs one node is not "choosing" it.
  const direct = (pattern === "direct" || arm.chose_direct === true || trace.chose_direct === true) && (info.dynamic || Boolean(trace.designer_model));

  for (const n of nodes) {
    if (PLANNING_ROLES.has(n.role)) n.kind = "planning";
    else if (repairIds.has(n.id)) n.kind = "repair";
    else if (direct && work.length === 1 && ["worker", "implementer"].includes(n.role)) n.kind = "direct";
    else if (n.role === "selector") n.kind = "selection";
    else if (n.candidateGroup) n.kind = "candidate";
    else if (n.parallelGroup && n.role !== "integrator") n.kind = "branch";
    else if (n.role === "integrator") n.kind = "integration";
    else if (n.role === "investigator") n.kind = "investigation";
    else if (n.role === "reviewer" || n.role === "tester_public") n.kind = "verification";
    else if (n.restructured) n.kind = "repair";
    else n.kind = "implementation";
  }

  // Layering: the planning node feeds every root; a node sits one layer below its deepest dependency.
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const layerOf = (n: GraphNode): number => {
    const cached = depth.get(n.id);
    if (cached !== undefined) return cached;
    if (visiting.has(n.id)) return 0;
    visiting.add(n.id);
    const parents = n.deps.length === 0 && planning && !PLANNING_ROLES.has(n.role) ? [planning.id] : n.deps;
    let best = 0;
    for (const p of parents) {
      const pn = byId.get(p);
      if (pn) best = Math.max(best, layerOf(pn) + 1);
    }
    visiting.delete(n.id);
    depth.set(n.id, best);
    return best;
  };
  for (const n of nodes) n.layer = layerOf(n);

  const edges: GraphEdge[] = [];
  for (const n of nodes) {
    if (n.deps.length === 0 && planning && !PLANNING_ROLES.has(n.role)) {
      edges.push({ id: `${planning.id}=>${n.id}`, from: planning.id, to: n.id, conditional: false, handoff: "none", design: true, label: null });
      continue;
    }
    const rule = n.condition ? rules.get(n.condition) ?? null : null;
    const ruleSource = rule ? str(rule.source_node_id) : null;
    for (const d of n.deps) {
      const arts = artifacts.filter((a) => a.producer === d && (a.consumers ?? []).includes(n.id));
      const bad = arts.find((a) => a.valid === false);
      edges.push({
        id: `${d}->${n.id}`,
        from: d,
        to: n.id,
        conditional: Boolean(n.condition) && (ruleSource === null || ruleSource === d),
        handoff: bad ? "invalid" : arts.length > 0 ? "valid" : "none",
        design: false,
        label: (bad ?? arts[0])?.artifact_id ?? null,
      });
    }
  }

  const groupsByKey = new Map<string, GraphGroup>();
  for (const n of nodes) {
    const key = groupKey(n);
    if (!key) continue;
    const g = groupsByKey.get(key) ?? { key, type: key.startsWith("cand:") ? "candidate" : "parallel", name: key.slice(key.indexOf(":") + 1), nodeIds: [] };
    g.nodeIds.push(n.id);
    groupsByKey.set(key, g);
  }

  const layerCount = nodes.reduce((m, n) => Math.max(m, n.layer), -1) + 1;
  const layers: LayerItem[][] = [];
  for (let l = 0; l < layerCount; l++) {
    const members = nodes.filter((n) => n.layer === l).sort((a, b) => a.index - b.index);
    const items: LayerItem[] = [];
    const used = new Set<string>();
    for (const n of members) {
      if (used.has(n.id)) continue;
      const key = groupKey(n);
      if (key) {
        const inLayer = members.filter((m) => groupKey(m) === key);
        const group = groupsByKey.get(key);
        if (group && inLayer.length >= 2) {
          inLayer.forEach((m) => used.add(m.id));
          items.push({ type: "group", group, nodes: inLayer });
          continue;
        }
      }
      used.add(n.id);
      items.push({ type: "node", node: n });
    }
    layers.push(items);
  }

  const blocked = new Set<string>(nodes.filter((n) => n.status === "blocked").map((n) => n.id));
  for (const a of artifacts) if (a.valid === false) (a.consumers ?? []).forEach((c) => ids.has(c) && blocked.add(c));
  for (const f of trace.handoff_failures ?? []) {
    for (const key of ["consumer", "consumer_node_id", "blocked_node", "blocked_node_id"]) {
      const v = str(f[key]);
      if (v && ids.has(v)) blocked.add(v);
    }
    for (const key of ["consumers", "consumer_node_ids", "blocked_nodes", "downstream", "blocked"]) {
      strList(f[key]).forEach((c) => ids.has(c) && blocked.add(c));
    }
  }

  return { nodes, byId, layers, edges, groups: Array.from(groupsByKey.values()), pattern, direct, plannedOnly, blockedIds: Array.from(blocked) };
}

/** The node the inspector opens on: the first executed work node, else the planning node. */
export function defaultNodeId(model: GraphModel): string | null {
  return (model.nodes.find((n) => n.kind !== "planning") ?? model.nodes[0])?.id ?? null;
}

/* ------------------------------------------------------------------ */
/* Organization summaries                                              */
/* ------------------------------------------------------------------ */

export interface OrgSummary {
  pattern: string | null;
  secondary: string[];
  rationale: string | null;
  characteristics: Rec;
  uncertainties: string[];
  assumptions: string[];
  budget: Rec;
  stopping: string[];
  recovery: Rec[];
  conditional: Rec[];
  policy: Rec;
}

export function summarizeOrg(org: Rec | null | undefined): OrgSummary {
  const o: Rec = isRec(org) ? org : {};
  return {
    pattern: pickStr(o, "selected_pattern", "primary_pattern"),
    secondary: strList(o.secondary_patterns),
    rationale: str(o.rationale),
    characteristics: isRec(o.task_characteristics) ? o.task_characteristics : {},
    uncertainties: strList(o.uncertainties),
    assumptions: strList(o.assumptions),
    budget: isRec(o.budget_allocation) ? o.budget_allocation : {},
    stopping: strList(o.stopping_conditions),
    recovery: recList(o.recovery_rules),
    conditional: recList(o.conditional_rules),
    policy: isRec(o.final_acceptance_policy) ? o.final_acceptance_policy : {},
  };
}

/* ------------------------------------------------------------------ */
/* Restructuring diff                                                  */
/* ------------------------------------------------------------------ */

export interface DiffNode {
  id: string;
  title: string;
  role: string;
  /** `retained`: the proposal was not admitted, so this node simply stays as originally executed. */
  state: "preserved" | "removed" | "added" | "rerun" | "retained";
}

export interface RestructuringDiff {
  prevPattern: string | null;
  nextPattern: string | null;
  prev: DiffNode[];
  next: DiffNode[];
  hasOrgs: boolean;
  /** False for a redesign attempt the host did not admit (`new_org: null`, outcome `not_admitted`). */
  admitted: boolean;
}

export function diffRestructuring(ev: OrgRestructuringEvent): RestructuringDiff {
  const admitted = isAdmittedRestructure(ev);
  const kept = new Set(ev.preserved_nodes ?? []);
  const prevRecs = orgNodes(ev.previous_org);
  const nextRecs = orgNodes(ev.new_org);
  const prevIds = new Set(prevRecs.map((n) => str(n.id)).filter((x): x is string => x !== null));
  const nextIds = new Set(nextRecs.map((n) => str(n.id)).filter((x): x is string => x !== null));
  const toNode = (n: Rec, state: DiffNode["state"]): DiffNode => {
    const id = str(n.id) ?? "?";
    return { id, title: str(n.title) ?? id, role: str(n.role) ?? "worker", state };
  };
  return {
    prevPattern: ev.previous_org ? pickStr(ev.previous_org, "selected_pattern", "primary_pattern") : null,
    nextPattern: ev.new_org ? pickStr(ev.new_org, "selected_pattern", "primary_pattern") : null,
    // Nothing is removed by a redesign that was never admitted.
    prev: prevRecs.map((n) => toNode(n, !admitted ? "retained" : kept.has(str(n.id) ?? "") ? "preserved" : "removed")),
    next: nextRecs.map((n) => {
      const id = str(n.id) ?? "";
      return toNode(n, kept.has(id) ? "preserved" : prevIds.has(id) ? "rerun" : "added");
    }),
    hasOrgs: prevRecs.length > 0 || nextRecs.length > 0 || nextIds.size > 0,
    admitted,
  };
}

/* ------------------------------------------------------------------ */
/* Handoffs                                                            */
/* ------------------------------------------------------------------ */

export interface HandoffRow {
  id: string;
  type: string | null;
  producer: string | null;
  consumers: string[];
  requiredFields: string[];
  expected: boolean;
  produced: boolean;
  valid: boolean | null;
  summary: string | null;
  error: string | null;
}

/** Joins the declared handoffs (organization spec) with the ones the run actually produced. */
export function mergeHandoffs(trace: OrganizationTrace | null): HandoffRow[] {
  if (!trace) return [];
  const rows = new Map<string, HandoffRow>();
  const orgs = [trace.final_organization, trace.initial_organization];
  for (const org of orgs) {
    if (!isRec(org)) continue;
    for (const h of recList(org.handoff_artifacts)) {
      const id = str(h.artifact_id);
      if (!id || rows.has(id)) continue;
      rows.set(id, {
        id,
        type: str(h.artifact_type),
        producer: pickStr(h, "producer_node_id", "producer"),
        consumers: strList(h.consumer_node_ids ?? h.consumers),
        requiredFields: strList(h.required_fields),
        expected: true,
        produced: false,
        valid: null,
        summary: null,
        error: null,
      });
    }
  }
  for (const a of (trace.handoff_artifacts ?? []) as OrgHandoffArtifact[]) {
    const prev = rows.get(a.artifact_id);
    rows.set(a.artifact_id, {
      id: a.artifact_id,
      type: a.artifact_type ?? prev?.type ?? null,
      producer: a.producer ?? prev?.producer ?? null,
      consumers: a.consumers?.length ? a.consumers : prev?.consumers ?? [],
      requiredFields: prev?.requiredFields ?? [],
      expected: prev?.expected ?? false,
      produced: true,
      valid: typeof a.valid === "boolean" ? a.valid : null,
      summary: a.summary ?? null,
      error: a.error ?? null,
    });
  }
  return Array.from(rows.values());
}

/* ------------------------------------------------------------------ */
/* Costs                                                               */
/* ------------------------------------------------------------------ */

export interface RoleCostRow {
  role: string;
  calls: number | null;
  input: number | null;
  output: number | null;
  reasoning: number | null;
  latencyMs: number | null;
  loadMs: number | null;
  derived: boolean;
}

function sumNullable(values: Array<number | null | undefined>): number | null {
  const present = values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  return present.length === 0 ? null : present.reduce((a, b) => a + b, 0);
}

/** Per-role cost: the recorded breakdown, or one aggregated from node records when it is absent. */
export function roleCostRows(trace: OrganizationTrace | null, graph: GraphModel): RoleCostRow[] {
  const recorded = trace?.role_cost_breakdown;
  if (recorded && Object.keys(recorded).length > 0) {
    return Object.entries(recorded).map(([role, c]: [string, OrgRoleCost]) => ({
      role,
      calls: num(c.calls),
      input: num(c.input_tokens),
      output: num(c.output_tokens),
      reasoning: num(c.reasoning_tokens),
      latencyMs: num(c.latency_ms),
      loadMs: num(c.load_ms),
      derived: false,
    }));
  }
  const byRole = new Map<string, GraphNode[]>();
  for (const n of graph.nodes) {
    if (n.synthetic && n.rec.tokens_in == null && n.rec.duration_ms == null) continue;
    byRole.set(n.role, [...(byRole.get(n.role) ?? []), n]);
  }
  return Array.from(byRole.entries()).map(([role, list]) => ({
    role,
    calls: list.length,
    input: sumNullable(list.map((n) => n.rec.tokens_in)),
    output: sumNullable(list.map((n) => n.rec.tokens_out)),
    reasoning: sumNullable(list.map((n) => n.rec.reasoning_tokens)),
    latencyMs: sumNullable(list.map((n) => n.rec.duration_ms)),
    loadMs: sumNullable(list.map((n) => n.rec.load_duration_ms)),
    derived: true,
  }));
}

/** A load shorter than ~100 ms means the weights stayed resident; seconds means a real (re)load. */
export function loadTone(ms: number | null | undefined): { tone: "ok" | "warn" | "err" | "neutral"; label: string } {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return { tone: "neutral", label: "load time not measured" };
  if (ms < 100) return { tone: "ok", label: "warm switch · no weight reload" };
  if (ms < 1000) return { tone: "warn", label: "partial load" };
  return { tone: "err", label: "weights (re)loaded" };
}

/** One line per model switch: an unmeasured weight load is shown as such (never as zero), plus eviction and round-trip when recorded. */
export function switchSummary(s: OrgModelSwitch): string {
  const load = num(s.load_duration_ms);
  const parts = [`${s.from_model} → ${s.to_model}`, load === null ? "load not measured" : `load ${fmtMs(load)}`];
  if (num(s.eviction_duration_ms) !== null) parts.push(`evicted in ${fmtMs(s.eviction_duration_ms)}`);
  if (num(s.duration_ms) !== null) parts.push(`switch took ${fmtMs(s.duration_ms)}`);
  return parts.join(" · ");
}

export function modelLabel(model: string | null | undefined, effort: string | null | undefined): string {
  const m = model && model.trim() ? model : null;
  if (!m) return effort ? `effort ${effort}` : "—";
  return effort ? `${m} (${effort})` : m;
}

export function outcomeTone(outcome: string | null | undefined): "ok" | "err" | "neutral" {
  const s = (outcome ?? "").toLowerCase();
  if (/(rescue|recover|success|pass|improv)/.test(s)) return "ok";
  if (/(harm|regress|fail|worse|abort|exhaust|timeout)/.test(s)) return "err";
  return "neutral";
}
