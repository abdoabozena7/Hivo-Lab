import React, { useEffect, useMemo, useState } from "react";
import type { CaseResult, SubtaskNode, TraceEvent } from "../types";
import {
  LINK_LABELS,
  analyzeFailure,
  classifyPhase,
  computeSpans,
  isFailedEvent,
  phaseInfo,
  type PhaseId,
} from "../traceUtils";
import { DiffViewer, LazyDetails } from "./common";
import { EventExtras } from "./TraceInspector";
import { OrganizationTraceCard } from "./OrgTraceCard";
import {
  CaseHeaderCard,
  FailureAnalysisCard,
  MetricsCard,
  OutcomePill,
  PhaseTimeline,
  ValidationCard,
} from "./TracePanels";

interface Props {
  activeCase: CaseResult | null;
  liveEvents: TraceEvent[];
  isRunning: boolean;
  onOpenHardware?: () => void;
  onOpenOrgDesign?: (caseId: string, strategy: string) => void;
}

function extractDiff(data: Record<string, unknown>): string | null {
  if (typeof data.diff === "string" && data.diff.trim()) return data.diff;
  const ev = data.evidence as Record<string, unknown> | undefined;
  if (ev && typeof ev.diff === "string" && ev.diff.trim()) return ev.diff;
  return null;
}

export function FlowVisualizer({ activeCase, liveEvents, isRunning, onOpenHardware, onOpenOrgDesign }: Props) {
  const events = activeCase ? activeCase.events : liveEvents;
  const taskTree: SubtaskNode[] = activeCase?.extra?.task_tree ?? [];
  const [selectedStep, setSelectedStep] = useState<number | null>(null);
  const [selectedSubtask, setSelectedSubtask] = useState<string | null>(null);
  const [phaseFilter, setPhaseFilter] = useState<PhaseId | null>(null);

  // Opening another case must not keep a step/phase selection from the previous one.
  useEffect(() => {
    setSelectedStep(null);
    setSelectedSubtask(null);
    setPhaseFilter(null);
  }, [activeCase]);

  const phases = useMemo(() => events.map(classifyPhase), [events]);
  const spans = useMemo(() => computeSpans(events), [events]);
  const analysis = useMemo(() => analyzeFailure(events), [events]);

  const selectedEvent = useMemo(() => {
    if (events.length === 0) return null;
    if (selectedStep !== null) {
      const found = events.find((e) => e.step === selectedStep);
      if (found) return found;
    }
    // A failed case opens on the event where the failure originated; otherwise on the latest event.
    if (activeCase && activeCase.task_success !== true && analysis.origin) return analysis.origin;
    return events[events.length - 1];
  }, [events, selectedStep, activeCase, analysis]);

  const inspectedSubtask = useMemo(() => {
    if (!taskTree.length) return null;
    return taskTree.find((n) => n.id === selectedSubtask) ?? taskTree[0];
  }, [taskTree, selectedSubtask]);

  if (!activeCase && events.length === 0 && taskTree.length === 0) {
    return (
      <div className="empty-state">
        {isRunning
          ? "Waiting for first observable event from local model..."
          : "Run a test or select a case from a previous run to inspect the execution flow."}
      </div>
    );
  }

  const diffText = selectedEvent ? extractDiff(selectedEvent.data) : null;
  const originStep = analysis.origin?.step ?? null;
  const visibleIdx = events.map((_, i) => i).filter((i) => phaseFilter === null || phases[i] === phaseFilter);

  return (
    <div className="main-stack">
      {activeCase && (
        <CaseHeaderCard activeCase={activeCase} eventCount={events.length} onOpenHardware={onOpenHardware} />
      )}

      {activeCase?.extra?.organization_trace && (
        <OrganizationTraceCard
          activeCase={activeCase}
          onOpenOrgDesign={onOpenOrgDesign ? () => onOpenOrgDesign(activeCase.case_id, activeCase.strategy) : undefined}
        />
      )}

      {events.length > 0 && (
        <PhaseTimeline
          events={events}
          phases={phases}
          spans={spans}
          selectedStep={selectedEvent?.step ?? null}
          originStep={originStep}
          phaseFilter={phaseFilter}
          onPhase={setPhaseFilter}
          onSelect={setSelectedStep}
        />
      )}

      <FailureAnalysisCard activeCase={activeCase} events={events} analysis={analysis} onSelect={setSelectedStep} />

      {activeCase && events.length === 0 && taskTree.length === 0 && (
        <div className="empty-state">
          No trace events were recorded for this case
          {activeCase.task_success === null ? " (non-evaluable cell)" : " (legacy or checkpoint-only record)"}.
        </div>
      )}

      {taskTree.length > 0 && (
        <div className="card">
          <h3 style={{ margin: "0 0 10px", fontSize: 14 }}>Delegation Task Tree</h3>
          <div className="tree-grid">
            {taskTree.map((node) => {
              const statusCls = node.escalated
                ? "escalated"
                : node.status === "passed"
                ? "pass"
                : "fail";
              return (
                <button
                  key={node.id}
                  type="button"
                  className={`subtask-card ${statusCls} ${inspectedSubtask?.id === node.id ? "selected" : ""}`}
                  onClick={() => setSelectedSubtask(node.id)}
                >
                  <div className="flow-node-top">
                    <span>{node.id}</span>
                    <span>{node.assigned_model}</span>
                  </div>
                  <div className="flow-node-label">{node.title}</div>
                  <div className="tag-row">
                    <span className="tag">status: {node.status}</span>
                    {node.depends_on.length > 0 && (
                      <span className="tag">deps: {node.depends_on.join(", ")}</span>
                    )}
                    {node.escalated && <span className="tag">escalated</span>}
                  </div>
                </button>
              );
            })}
          </div>
          {inspectedSubtask && (
            <div className="inspector-box">
              <h4>
                <span>Subtask: {inspectedSubtask.title}</span>
                <span className="pill">{inspectedSubtask.assigned_model}</span>
              </h4>
              <div className="kv-grid">
                <div className="kv-item">
                  <div className="kv-k">Status</div>
                  <div className="kv-v">{inspectedSubtask.status}</div>
                </div>
                <div className="kv-item">
                  <div className="kv-k">Dependencies</div>
                  <div className="kv-v">
                    {inspectedSubtask.depends_on.length ? inspectedSubtask.depends_on.join(", ") : "None"}
                  </div>
                </div>
                <div className="kv-item">
                  <div className="kv-k">Modified Files</div>
                  <div className="kv-v">
                    {inspectedSubtask.modified_files?.length
                      ? inspectedSubtask.modified_files.join(", ")
                      : "None"}
                  </div>
                </div>
                <div className="kv-item">
                  <div className="kv-k">Duration</div>
                  <div className="kv-v">
                    {inspectedSubtask.duration_ms != null ? `${inspectedSubtask.duration_ms} ms` : "Unavailable"}
                  </div>
                </div>
              </div>
              {inspectedSubtask.input && (
                <div>
                  <div className="kv-k">Worker Input</div>
                  <pre className="code-block">{inspectedSubtask.input}</pre>
                </div>
              )}
              {inspectedSubtask.output && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Worker Output</div>
                  <pre className="code-block">{inspectedSubtask.output}</pre>
                </div>
              )}
              {inspectedSubtask.diff && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">File Diff</div>
                  <DiffViewer diff={inspectedSubtask.diff} />
                </div>
              )}
              {inspectedSubtask.error && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Error</div>
                  <pre className="code-block">{inspectedSubtask.error}</pre>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <div className="card">
        <div className="exp-card-head" style={{ marginBottom: 12 }}>
          <h3 style={{ margin: 0, fontSize: 14 }}>
            Observable Execution Flow {activeCase ? `— ${activeCase.case_id} (${activeCase.strategy})` : "(Live)"}
          </h3>
          {activeCase && <OutcomePill c={activeCase} />}
        </div>

        {phaseFilter && (
          <div className="brand-sub" style={{ marginBottom: 8 }}>
            Showing only <strong>{phaseInfo(phaseFilter).label}</strong> events ({visibleIdx.length} of {events.length}).
          </div>
        )}

        <div className="flow-split">
          <div className="flow-nodes">
            {visibleIdx.map((idx, pos) => {
              const ev = events[idx];
              const info = phaseInfo(phases[idx]);
              const links = analysis.links.get(ev.step) ?? [];
              const isOrigin = ev.step === originStep;
              return (
                <React.Fragment key={ev.step}>
                  {pos > 0 && <div className="flow-arrow">↓</div>}
                  <button
                    type="button"
                    className={`flow-node ${ev.ok ? "ok" : "err"} ${selectedEvent?.step === ev.step ? "selected" : ""} ${
                      isOrigin ? "origin" : ""
                    } ${links.length > 0 ? "affected" : ""}`}
                    onClick={() => setSelectedStep(ev.step)}
                  >
                    <div className="flow-node-top">
                      <span>
                        #{ev.step} · {ev.kind}
                      </span>
                      <span>{ev.elapsed_ms} ms</span>
                    </div>
                    <div className="flow-node-label">{ev.label}</div>
                    <div className="flow-node-badges">
                      <span className="phase-tag" style={{ borderColor: info.color, color: info.color }}>
                        {info.label}
                      </span>
                      {isFailedEvent(ev) && !isOrigin && <span className="badge badge-err">failed</span>}
                      {isOrigin && <span className="badge badge-err">failure origin</span>}
                      {links.map((t) => (
                        <span key={t} className="badge badge-info" title="Linked to the failure origin by recorded evidence">
                          {LINK_LABELS[t]}
                        </span>
                      ))}
                    </div>
                  </button>
                </React.Fragment>
              );
            })}
          </div>

          {selectedEvent && (
            <div className="inspector-box">
              <h4>
                <span>
                  Step #{selectedEvent.step}: {selectedEvent.kind}
                </span>
                <span className={`pill ${selectedEvent.ok ? "ok" : "err"}`}>
                  {selectedEvent.ok ? "OK" : "ERROR"} · {selectedEvent.elapsed_ms} ms
                </span>
              </h4>
              <div className="tag-row" style={{ marginBottom: 10 }}>
                <span className="phase-tag" style={{ borderColor: phaseInfo(classifyPhase(selectedEvent)).color, color: phaseInfo(classifyPhase(selectedEvent)).color }}>
                  {phaseInfo(classifyPhase(selectedEvent)).label}
                </span>
                {selectedEvent.step === originStep && <span className="badge badge-err">failure origin</span>}
                {(analysis.links.get(selectedEvent.step) ?? []).map((t) => (
                  <span key={t} className="badge badge-info">
                    affected via {LINK_LABELS[t]}
                  </span>
                ))}
              </div>

              <div className="kv-grid">
                {typeof selectedEvent.data.model === "string" && (
                  <div className="kv-item">
                    <div className="kv-k">Model</div>
                    <div className="kv-v">{selectedEvent.data.model}</div>
                  </div>
                )}
                {selectedEvent.data.latency_ms !== undefined && (
                  <div className="kv-item">
                    <div className="kv-k">Latency</div>
                    <div className="kv-v">{String(selectedEvent.data.latency_ms)} ms</div>
                  </div>
                )}
                {selectedEvent.data.input_tokens !== undefined && (
                  <div className="kv-item">
                    <div className="kv-k">Input Tokens</div>
                    <div className="kv-v">
                      {selectedEvent.data.input_tokens === null
                        ? "Unavailable"
                        : String(selectedEvent.data.input_tokens)}
                    </div>
                  </div>
                )}
                {selectedEvent.data.output_tokens !== undefined && (
                  <div className="kv-item">
                    <div className="kv-k">Output Tokens</div>
                    <div className="kv-v">
                      {selectedEvent.data.output_tokens === null
                        ? "Unavailable"
                        : String(selectedEvent.data.output_tokens)}
                    </div>
                  </div>
                )}
                {typeof selectedEvent.data.name === "string" && (
                  <div className="kv-item">
                    <div className="kv-k">Tool Name</div>
                    <div className="kv-v">{selectedEvent.data.name}</div>
                  </div>
                )}
                {typeof selectedEvent.data.tool === "string" && (
                  <div className="kv-item">
                    <div className="kv-k">Tool</div>
                    <div className="kv-v">{selectedEvent.data.tool}</div>
                  </div>
                )}
              </div>

              {typeof selectedEvent.data.prompt === "string" && (
                <div>
                  <div className="kv-k">Prompt</div>
                  <pre className="code-block">{selectedEvent.data.prompt}</pre>
                </div>
              )}

              {typeof selectedEvent.data.content === "string" && selectedEvent.data.content && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Model Text Content</div>
                  <pre className="code-block">{selectedEvent.data.content}</pre>
                </div>
              )}

              {selectedEvent.data.arguments !== undefined && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Tool Arguments</div>
                  <pre className="code-block">{JSON.stringify(selectedEvent.data.arguments, null, 2)}</pre>
                </div>
              )}

              {typeof selectedEvent.data.output === "string" && selectedEvent.data.output && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Tool Output</div>
                  <pre className="code-block">{selectedEvent.data.output}</pre>
                </div>
              )}

              {diffText && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">File Diff</div>
                  <DiffViewer diff={diffText} />
                </div>
              )}

              {Boolean(selectedEvent.data.checks && typeof selectedEvent.data.checks === "object") && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Independent Validation Checks</div>
                  <div className="tag-row" style={{ marginTop: 6 }}>
                    {Object.entries(selectedEvent.data.checks as Record<string, unknown>).map(([k, v]) => (
                      <span key={k} className={`pill ${v ? "ok" : "err"}`}>
                        {k}: {String(v)}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {Boolean(selectedEvent.data.error || selectedEvent.data.parse_error) && (
                <div style={{ marginTop: 10 }}>
                  <div className="kv-k">Error Details</div>
                  <pre className="code-block">
                    {String(selectedEvent.data.error || selectedEvent.data.parse_error)}
                  </pre>
                </div>
              )}

              <EventExtras event={selectedEvent} events={events} onSelect={setSelectedStep} />

              <LazyDetails summary="Inspect Full Event Payload (JSON)">
                {() => <pre className="code-block">{JSON.stringify(selectedEvent.data, null, 2)}</pre>}
              </LazyDetails>
            </div>
          )}
        </div>
      </div>

      {activeCase && <ValidationCard activeCase={activeCase} />}
      {activeCase && <MetricsCard activeCase={activeCase} />}
    </div>
  );
}
