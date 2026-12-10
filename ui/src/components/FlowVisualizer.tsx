import React, { useMemo, useState } from "react";
import type { CaseResult, SubtaskNode, TraceEvent } from "../types";

interface Props {
  activeCase: CaseResult | null;
  liveEvents: TraceEvent[];
  isRunning: boolean;
}

function DiffViewer({ diff }: { diff: string }) {
  const lines = diff.split("\n");
  return (
    <div className="diff-block">
      {lines.map((line, i) => {
        let cls = "diff-ctx";
        if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) cls = "diff-hdr";
        else if (line.startsWith("+")) cls = "diff-add";
        else if (line.startsWith("-")) cls = "diff-del";
        return (
          <div key={i} className={`diff-line ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </div>
  );
}

function extractDiff(data: Record<string, unknown>): string | null {
  if (typeof data.diff === "string" && data.diff.trim()) return data.diff;
  const ev = data.evidence as Record<string, unknown> | undefined;
  if (ev && typeof ev.diff === "string" && ev.diff.trim()) return ev.diff;
  return null;
}

export function FlowVisualizer({ activeCase, liveEvents, isRunning }: Props) {
  const events = activeCase ? activeCase.events : liveEvents;
  const taskTree: SubtaskNode[] = activeCase?.extra?.task_tree ?? [];
  const [selectedStep, setSelectedStep] = useState<number | null>(null);
  const [selectedSubtask, setSelectedSubtask] = useState<string | null>(null);

  const selectedEvent = useMemo(() => {
    if (events.length === 0) return null;
    if (selectedStep !== null) {
      const found = events.find((e) => e.step === selectedStep);
      if (found) return found;
    }
    return events[events.length - 1];
  }, [events, selectedStep]);

  const inspectedSubtask = useMemo(() => {
    if (!taskTree.length) return null;
    return taskTree.find((n) => n.id === selectedSubtask) ?? taskTree[0];
  }, [taskTree, selectedSubtask]);

  if (events.length === 0 && taskTree.length === 0) {
    return (
      <div className="empty-state">
        {isRunning
          ? "Waiting for first observable event from local model..."
          : "Run a test or select a case from a previous run to inspect the execution flow."}
      </div>
    );
  }

  const diffText = selectedEvent ? extractDiff(selectedEvent.data) : null;

  return (
    <div className="main-stack">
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
          {activeCase && (
            <span className={`pill ${activeCase.task_success ? "ok" : "err"}`}>
              {activeCase.task_success ? "PASS" : `FAIL: ${activeCase.failure_category || "failed"}`}
            </span>
          )}
        </div>

        <div className="flow-split">
          <div className="flow-nodes">
            {events.map((ev, idx) => (
              <React.Fragment key={ev.step}>
                {idx > 0 && <div className="flow-arrow">↓</div>}
                <button
                  type="button"
                  className={`flow-node ${ev.ok ? "ok" : "err"} ${selectedEvent?.step === ev.step ? "selected" : ""}`}
                  onClick={() => setSelectedStep(ev.step)}
                >
                  <div className="flow-node-top">
                    <span>
                      #{ev.step} · {ev.kind}
                    </span>
                    <span>{ev.elapsed_ms} ms</span>
                  </div>
                  <div className="flow-node-label">{ev.label}</div>
                </button>
              </React.Fragment>
            ))}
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

              <details>
                <summary>Inspect Full Event Payload (JSON)</summary>
                <pre className="code-block">{JSON.stringify(selectedEvent.data, null, 2)}</pre>
              </details>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
