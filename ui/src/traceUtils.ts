import type { TraceEvent } from "./types";
import { isRec } from "./utils";

export type PhaseId =
  | "task"
  | "planning"
  | "decomposition"
  | "agent"
  | "tools"
  | "files"
  | "testing"
  | "verification";

export interface PhaseInfo {
  id: PhaseId;
  label: string;
  color: string;
  hint: string;
}

export const PHASES: PhaseInfo[] = [
  { id: "task", label: "Task", color: "#7b8a80", hint: "Case input and task statement" },
  { id: "planning", label: "Planning", color: "#7a4fa3", hint: "Planner / orchestrator model requests and plans" },
  { id: "decomposition", label: "Decomposition", color: "#2b5f8a", hint: "Subtask graph construction, delegation and escalation" },
  { id: "agent", label: "Agent execution", color: "#0f6e56", hint: "Worker model requests and responses" },
  { id: "tools", label: "Tool calls", color: "#c98a1b", hint: "Parsed tool calls and tool dispatch" },
  { id: "files", label: "File changes", color: "#a8567a", hint: "Edits applied to the workspace" },
  { id: "testing", label: "Testing", color: "#2a9d8f", hint: "Public tests executed during the run" },
  { id: "verification", label: "Verification", color: "#4c5fb5", hint: "Independent validation and the final result" },
];

export function phaseInfo(id: PhaseId): PhaseInfo {
  return PHASES.find((p) => p.id === id) ?? PHASES[3];
}

const PHASE_SYNONYMS: Record<string, PhaseId> = {
  task: "task",
  input: "task",
  planning: "planning",
  plan: "planning",
  planner: "planning",
  decomposition: "decomposition",
  decompose: "decomposition",
  agent: "agent",
  agent_execution: "agent",
  execution: "agent",
  worker: "agent",
  tools: "tools",
  tool: "tools",
  tool_calls: "tools",
  tool_call: "tools",
  files: "files",
  file_changes: "files",
  file_change: "files",
  edit: "files",
  testing: "testing",
  test: "testing",
  tests: "testing",
  verification: "verification",
  verify: "verification",
  validation: "verification",
};

/**
 * Maps a recorded event to one of the eight timeline phases. A `data.phase` hint wins; otherwise the
 * mapping uses only recorded fields (`kind`, `event_type`, role, tool name, label).
 */
export function classifyPhase(ev: TraceEvent): PhaseId {
  const data = isRec(ev.data) ? ev.data : {};
  if (typeof data.phase === "string") {
    const hinted = PHASE_SYNONYMS[data.phase.toLowerCase()];
    if (hinted) return hinted;
  }

  const kind = (ev.kind ?? "").toLowerCase();
  const type = (ev.event_type ?? "").toLowerCase();
  const label = (ev.label ?? "").toLowerCase();
  const role = String(data.role ?? data.agent_role ?? ev.agent_id ?? "").toLowerCase();
  const tool = String(data.tool ?? data.name ?? data.tool_name ?? "").toLowerCase();
  const tokens = new Set(`${kind} ${type}`.split(/[^a-z0-9]+/).filter(Boolean));
  const has = (...names: string[]) => names.some((n) => tokens.has(n));

  if (has("input", "task") && !has("tool", "subtask")) return "task";

  if (
    role.includes("verif") ||
    has("verification", "verify", "verifier", "validation", "validate", "result", "final", "seal", "evaluation", "evaluator")
  ) {
    return "verification";
  }

  if (
    has("planning", "plan", "replan") ||
    (has("model", "request", "response") && /planner|orchestrator|planning/.test(role)) ||
    /\bplanner\b|\bplan (generated|request)|replan/.test(label)
  ) {
    return "planning";
  }

  if (has("decomposition", "decompose", "subtask", "escalation", "dag", "delegation") || /decompos|task tree|escalat/.test(label)) {
    return "decomposition";
  }

  if (has("tool")) {
    if (has("call") && !has("execution", "result")) return "tools";
    const isTest = /run_tests|pytest/.test(tool) || /pytest|run_tests|run tests/.test(label);
    const isEdit =
      /edit_file|write_file|apply_patch/.test(tool) ||
      /\b(apply|applied|update|updated|edit|patch|wrote|written|create|created)\b/.test(label) ||
      typeof data.diff === "string" ||
      Array.isArray(data.modified_files);
    if (isTest) return "testing";
    if (isEdit) return "files";
    return "tools";
  }

  if (has("file", "files", "diff", "artifact", "edit")) return "files";
  if (has("test", "tests", "testing", "pytest")) return "testing";
  return "agent";
}

export function isFailedEvent(ev: TraceEvent): boolean {
  if (ev.ok === false) return true;
  const outcome = (ev.outcome ?? "").toLowerCase();
  return outcome === "failure" || outcome === "error" || outcome === "failed";
}

export interface EventSpan {
  start: number;
  end: number;
  dur: number;
}

/**
 * Each event owns the interval since the previous event unless it carries an explicitly measured
 * `duration_ms` (which then wins). Times are recorder-relative milliseconds.
 */
export function computeSpans(events: TraceEvent[]): EventSpan[] {
  let prevEnd = 0;
  return events.map((ev) => {
    const end = Math.max(0, Number.isFinite(ev.elapsed_ms) ? ev.elapsed_ms : prevEnd);
    const explicit = typeof ev.duration_ms === "number" && Number.isFinite(ev.duration_ms) && ev.duration_ms >= 0 ? ev.duration_ms : null;
    const dur = explicit !== null ? explicit : Math.max(0, end - prevEnd);
    prevEnd = Math.max(prevEnd, end);
    return { start: Math.max(0, end - dur), end, dur };
  });
}

export type LinkType = "parent_event_id" | "depends_on" | "tool_error" | "recorded_order";

export const LINK_LABELS: Record<LinkType, string> = {
  parent_event_id: "parent_event_id",
  depends_on: "depends_on",
  tool_error: "recorded tool error",
  recorded_order: "later in recorded order",
};

export interface FailureAnalysis {
  origin: TraceEvent | null;
  failedCount: number;
  /** step → how the event is linked to the origin by recorded evidence */
  links: Map<number, LinkType[]>;
  downstream: TraceEvent[];
  /** true when at least one event carries `parent_event_id` or `depends_on` */
  hasExplicitLinks: boolean;
}

function dependsList(ev: TraceEvent): string[] {
  const d = isRec(ev.data) ? ev.data : {};
  const raw = d.depends_on ?? d.dependencies;
  if (Array.isArray(raw)) return raw.map((x) => String(x));
  if (typeof raw === "string" && raw) return [raw];
  if (typeof raw === "number") return [String(raw)];
  return [];
}

function eventKeys(ev: TraceEvent): string[] {
  const d = isRec(ev.data) ? ev.data : {};
  const keys = [String(ev.step)];
  if (ev.event_id) keys.push(ev.event_id);
  if (typeof d.subtask_id === "string") keys.push(d.subtask_id);
  if (typeof d.id === "string") keys.push(d.id);
  return keys;
}

function isToolErrorEvent(ev: TraceEvent): boolean {
  if (!(ev.kind ?? "").toLowerCase().includes("tool")) return false;
  if (!isFailedEvent(ev)) return false;
  const d = isRec(ev.data) ? ev.data : {};
  return Boolean((typeof d.error === "string" && d.error) || d.error_code || d.parse_error);
}

/**
 * Finds the first failing event (where a failure originated) and the later events that are
 * connected to it by *recorded* evidence only. Attribution (`failure_attribution`) is a separate,
 * classifier-supplied record and is not used here.
 */
export function analyzeFailure(events: TraceEvent[]): FailureAnalysis {
  const failed = events.filter(isFailedEvent);
  const origin = failed[0] ?? null;
  const hasExplicitLinks = events.some((e) => Boolean(e.parent_event_id) || dependsList(e).length > 0);
  const links = new Map<number, LinkType[]>();
  if (!origin) return { origin: null, failedCount: 0, links, downstream: [], hasExplicitLinks };

  const addLink = (step: number, type: LinkType) => {
    const cur = links.get(step) ?? [];
    if (!cur.includes(type)) cur.push(type);
    links.set(step, cur);
  };

  const affected = new Set<number>([origin.step]);
  const affectedKeys = new Set<string>(eventKeys(origin));

  let changed = true;
  while (changed) {
    changed = false;
    for (const ev of events) {
      if (affected.has(ev.step)) continue;
      if (ev.parent_event_id && affectedKeys.has(ev.parent_event_id)) {
        affected.add(ev.step);
        addLink(ev.step, "parent_event_id");
        eventKeys(ev).forEach((k) => affectedKeys.add(k));
        changed = true;
        continue;
      }
      if (dependsList(ev).some((d) => affectedKeys.has(d))) {
        affected.add(ev.step);
        addLink(ev.step, "depends_on");
        eventKeys(ev).forEach((k) => affectedKeys.add(k));
        changed = true;
      }
    }
  }

  for (const ev of events) {
    if (ev.step > origin.step && isToolErrorEvent(ev)) {
      affected.add(ev.step);
      addLink(ev.step, "tool_error");
    }
  }

  if (!hasExplicitLinks) {
    for (const ev of events) {
      if (ev.step > origin.step) {
        affected.add(ev.step);
        if (!links.has(ev.step)) addLink(ev.step, "recorded_order");
      }
    }
  }

  const downstream = events.filter((e) => e.step !== origin.step && affected.has(e.step));
  return { origin, failedCount: failed.length, links, downstream, hasExplicitLinks };
}

/** Resolves an `evidence_refs` entry to a recorded event (by event_id, evidence_ref or `#step`). */
export function findEventByRef(events: TraceEvent[], ref: string): TraceEvent | null {
  const direct = events.find((e) => e.event_id === ref || e.evidence_ref === ref);
  if (direct) return direct;
  const m = /^(?:#|step[\s:#-]*)(\d+)$/i.exec(ref.trim());
  if (m) {
    const step = Number(m[1]);
    return events.find((e) => e.step === step) ?? null;
  }
  return null;
}

/** Looks a field up in the event's `data` (nested objects included), then in its top-level fields. */
export function eventValue(ev: TraceEvent, key: string): unknown {
  const queue: Array<[unknown, number]> = [[ev.data, 0]];
  while (queue.length > 0) {
    const [cur, depth] = queue.shift() as [unknown, number];
    if (!isRec(cur)) continue;
    if (key in cur && cur[key] !== undefined) return cur[key];
    if (depth < 3) {
      for (const v of Object.values(cur)) if (isRec(v)) queue.push([v, depth + 1]);
    }
  }
  const top = (ev as unknown as Record<string, unknown>)[key];
  return top === undefined ? undefined : top;
}

export interface PytestVerdict {
  label: "PASS" | "FAIL" | "UNVERIFIED" | "NOT RECORDED";
  tone: "ok" | "err" | "warn" | "null";
  detail: string;
}

/**
 * `parse_pytest_output` is authoritative only when the caller observed an exit code; a printed
 * passing summary without one is not verification (TRACE_SCHEMA.md).
 */
export function pytestVerdict(p: unknown): PytestVerdict {
  if (!isRec(p) || Object.keys(p).length === 0) {
    return { label: "NOT RECORDED", tone: "null", detail: "No pytest evidence recorded for this case." };
  }
  const exit = typeof p.exit_code === "number" ? p.exit_code : null;
  if (exit === null) {
    return { label: "UNVERIFIED", tone: "warn", detail: "No exit code was observed, so printed counts are not verification." };
  }
  return exit === 0
    ? { label: "PASS", tone: "ok", detail: "Observed exit code 0." }
    : { label: "FAIL", tone: "err", detail: `Observed exit code ${exit}.` };
}
