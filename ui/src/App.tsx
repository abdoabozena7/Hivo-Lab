import React, { useEffect, useMemo, useRef, useState } from "react";
import { ComparisonView } from "./components/ComparisonView";
import { FlowVisualizer } from "./components/FlowVisualizer";
import type {
  CaseResult,
  ExperimentMeta,
  HealthResponse,
  RunListItem,
  RunRecord,
  TraceEvent,
} from "./types";

type Tab = "home" | "playground" | "comparison";

export default function App() {
  const [tab, setTab] = useState<Tab>("home");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [experiments, setExperiments] = useState<ExperimentMeta[]>([]);
  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [selectedExpId, setSelectedExpId] = useState<string>("tool_calling");

  // Configuration state
  const [model, setModel] = useState<string>("qwen2.5-coder:1.5b");
  const [orchestratorModel, setOrchestratorModel] = useState<string>("qwen2.5-coder:7b");
  const [selectedStrategies, setSelectedStrategies] = useState<string[]>([]);
  const [selectedTools, setSelectedTools] = useState<string[]>([
    "list_files",
    "read_file",
    "edit_file",
    "run_tests",
  ]);
  const [caseScope, setCaseScope] = useState<string>("all"); // "all" | "dev" | "held_out" | <case_id>
  const [maxRetries, setMaxRetries] = useState<number>(1);
  const [trials, setTrials] = useState<number>(1);

  // Live run & inspection state
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [liveEvents, setLiveEvents] = useState<TraceEvent[]>([]);
  const [liveBanner, setLiveBanner] = useState<string>("");
  const [loadedRun, setLoadedRun] = useState<RunRecord | null>(null);
  const [selectedCase, setSelectedCase] = useState<CaseResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const eventSourceRef = useRef<EventSource | null>(null);

  const currentExp = useMemo(
    () => experiments.find((e) => e.id === selectedExpId) ?? experiments[0] ?? null,
    [experiments, selectedExpId]
  );

  async function refreshMetadata() {
    try {
      const [hRes, eRes, rRes] = await Promise.all([
        fetch("/api/health"),
        fetch("/api/experiments"),
        fetch("/api/runs?limit=25"),
      ]);
      const hData: HealthResponse = await hRes.json();
      const eData: { experiments: ExperimentMeta[] } = await eRes.json();
      const rData: { runs: RunListItem[] } = await rRes.json();
      setHealth(hData);
      setExperiments(eData.experiments);
      setRuns(rData.runs);

      if (hData.models.length > 0 && !hData.models.some((m) => m.name === model)) {
        setModel(hData.models[0].name);
      }
      if (eData.experiments.length > 0 && !eData.experiments.some((e) => e.id === selectedExpId)) {
        setSelectedExpId(eData.experiments[0].id);
      }
    } catch (err) {
      setErrorMsg(`Failed to reach Hivo Lab API: ${String(err)}`);
    }
  }

  useEffect(() => {
    refreshMetadata();
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  useEffect(() => {
    if (!currentExp) return;
    setSelectedStrategies(currentExp.strategies.map((s) => s.id));
    if (currentExp.default_tools) {
      setSelectedTools(currentExp.default_tools);
    }
    setCaseScope("all");
  }, [currentExp?.id]);

  async function loadRunById(runId: string, jumpToTab?: Tab) {
    setErrorMsg(null);
    const res = await fetch(`/api/runs/${runId}`);
    if (!res.ok) {
      setErrorMsg(`Could not load run ${runId}`);
      return;
    }
    const data: RunRecord = await res.json();
    setLoadedRun(data);
    setSelectedCase(data.cases?.[0] ?? null);
    if (jumpToTab) setTab(jumpToTab);
  }

  function toggleItem(list: string[], value: string, setter: (v: string[]) => void) {
    if (list.includes(value)) {
      if (list.length === 1) return;
      setter(list.filter((x) => x !== value));
    } else {
      setter([...list, value]);
    }
  }

  async function startRun(mode: "single" | "comparison") {
    if (!currentExp) return;
    setErrorMsg(null);
    eventSourceRef.current?.close();

    const strategiesToRun =
      mode === "single" ? [selectedStrategies[0] || currentExp.strategies[0].id] : selectedStrategies;

    let split: string | null = null;
    let case_ids: string[] | null = null;
    if (caseScope === "dev" || caseScope === "held_out") {
      split = caseScope;
    } else if (caseScope !== "all") {
      case_ids = [caseScope];
    } else if (mode === "single" && currentExp.cases.length > 0) {
      case_ids = [currentExp.cases[0].case_id];
    }

    const body = {
      experiment: currentExp.id,
      model,
      orchestrator_model: currentExp.supports_orchestrator ? orchestratorModel : null,
      strategies: strategiesToRun,
      split,
      case_ids,
      allowed_tools: selectedTools,
      max_retries: maxRetries,
      trials: mode === "single" ? 1 : trials,
      temperature: 0.0,
    };

    const res = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      const txt = await res.text();
      setErrorMsg(`Failed to start run: ${txt}`);
      return;
    }
    const { run_id } = await res.json();
    setActiveRunId(run_id);
    setIsRunning(true);
    setLoadedRun(null);
    setSelectedCase(null);
    setLiveEvents([]);
    setLiveBanner(`Running ${currentExp.id} (${strategiesToRun.join(", ")})...`);
    setTab("playground");

    const es = new EventSource(`/api/runs/${run_id}/stream`);
    eventSourceRef.current = es;
    es.onmessage = (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.type === "trace_event" && msg.event) {
        setLiveBanner(
          `${msg.strategy} · ${msg.case_id} · step #${msg.event.step} (${msg.event.kind})`
        );
        setLiveEvents((prev) => {
          const isNewCase = msg.event.kind === "input";
          return isNewCase ? [msg.event] : [...prev, msg.event];
        });
      } else if (msg.type === "cancel_requested") {
        setLiveBanner("Cancellation requested — stopping after active step...");
      } else if (msg.type === "run_complete") {
        es.close();
        setIsRunning(false);
        setActiveRunId(null);
        if (msg.error) {
          setErrorMsg(msg.error);
        } else if (msg.result) {
          setLoadedRun(msg.result);
          setSelectedCase(msg.result.cases?.[0] ?? null);
          setLiveBanner(`Run ${run_id} ${msg.result.status}.`);
        }
        refreshMetadata();
      }
    };
    es.onerror = () => {
      es.close();
      setIsRunning(false);
    };
  }

  async function cancelActiveRun() {
    if (!activeRunId) return;
    await fetch(`/api/runs/${activeRunId}/cancel`, { method: "POST" });
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-row">
            <span className="brand-mark">HL</span>
            <h1>Hivo Lab</h1>
          </div>
          <span className="brand-sub">Minimal AI Agent Research Playground · Local Verified Evidence</span>
        </div>

        <nav className="nav-tabs" aria-label="Primary">
          <button
            type="button"
            className={`tab-btn ${tab === "home" ? "active" : ""}`}
            onClick={() => setTab("home")}
          >
            Home
          </button>
          <button
            type="button"
            className={`tab-btn ${tab === "playground" ? "active" : ""}`}
            onClick={() => setTab("playground")}
          >
            Playground & Flow
          </button>
          <button
            type="button"
            className={`tab-btn ${tab === "comparison" ? "active" : ""}`}
            onClick={() => setTab("comparison")}
          >
            Comparison View
          </button>
        </nav>

        <div className="status-pills">
          <span className={`pill ${health?.ollama_reachable ? "ok" : "err"}`}>
            Ollama: {health?.ollama_reachable ? `${health.models.length} models` : "offline"}
          </span>
          {health?.resources?.vram_total_mib && (
            <span className="pill">
              VRAM: {health.resources.vram_used_mib}/{health.resources.vram_total_mib} MiB
            </span>
          )}
        </div>
      </header>

      {errorMsg && (
        <div className="card" style={{ borderColor: "#b83227", marginBottom: 16, color: "#b83227" }}>
          <strong>Error:</strong> {errorMsg}
        </div>
      )}

      {tab === "home" && (
        <div className="main-stack">
          <div className="cards-grid">
            {experiments.map((exp) => {
              const latest = exp.latest_run;
              const sumList = latest ? Object.values(latest.summaries || {}) : [];
              return (
                <div key={exp.id} className="card exp-card">
                  <div className="exp-card-head">
                    <h2>{exp.title}</h2>
                    <span className={`pill ${exp.status === "verified" ? "ok" : "warn"}`}>
                      {exp.status}
                    </span>
                  </div>
                  <p className="exp-question">{exp.question}</p>
                  <div className="tag-row">
                    {exp.strategies.map((s) => (
                      <span key={s.id} className="tag">
                        {s.id}
                      </span>
                    ))}
                  </div>
                  <div className="mini-metrics">
                    {sumList.length > 0 ? (
                      sumList.map((s) => (
                        <div key={s.strategy} className="mini-metric">
                          <div className="mini-metric-label">{s.strategy}</div>
                          <div className="mini-metric-val">
                            {s.task_success_rate === null
                              ? "—"
                              : `${Math.round(s.task_success_rate * 100)}%`}
                          </div>
                        </div>
                      ))
                    ) : (
                      <div className="mini-metric">
                        <div className="mini-metric-label">Verified Results</div>
                        <div className="mini-metric-val" style={{ fontSize: 13 }}>
                          No runs yet
                        </div>
                      </div>
                    )}
                  </div>
                  <div className="action-row" style={{ marginTop: "auto" }}>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => {
                        setSelectedExpId(exp.id);
                        setTab("playground");
                      }}
                    >
                      Open Experiment
                    </button>
                    {latest && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          setSelectedExpId(exp.id);
                          loadRunById(latest.run_id, "comparison");
                        }}
                      >
                        Inspect Latest ({latest.run_id})
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 10px", fontSize: 14 }}>Recent Persisted Runs</h3>
            {runs.length === 0 ? (
              <div className="brand-sub">No runs recorded yet.</div>
            ) : (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Run ID</th>
                      <th>Experiment</th>
                      <th>Model</th>
                      <th>Strategies</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((r) => (
                      <tr key={r.run_id}>
                        <td className="mono">{r.run_id}</td>
                        <td className="mono">{r.experiment}</td>
                        <td className="mono">{r.model ?? "—"}</td>
                        <td className="mono">{r.strategies.join(", ")}</td>
                        <td>
                          <span className={`pill ${r.status === "completed" ? "ok" : "warn"}`}>
                            {r.status}
                          </span>
                        </td>
                        <td>
                          <div className="action-row">
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => {
                                setSelectedExpId(r.experiment);
                                loadRunById(r.run_id, "playground");
                              }}
                            >
                              Trace
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => {
                                setSelectedExpId(r.experiment);
                                loadRunById(r.run_id, "comparison");
                              }}
                            >
                              Compare
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "playground" && currentExp && (
        <div className="lab-layout">
          <aside className="card config-panel">
            <h3 style={{ margin: 0, fontSize: 15 }}>Experiment Configuration</h3>

            <div className="field">
              <label htmlFor="exp-select">Experiment</label>
              <select
                id="exp-select"
                value={currentExp.id}
                onChange={(e) => setSelectedExpId(e.target.value)}
                disabled={isRunning}
              >
                {experiments.map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.title}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="model-select">
                {currentExp.supports_orchestrator ? "Worker Model (Small)" : "Model"}
              </label>
              <select
                id="model-select"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                disabled={isRunning}
              >
                {(health?.models.length ? health.models : [{ name: model }]).map((m) => (
                  <option key={m.name} value={m.name}>
                    {m.name} {m.parameter_size ? `(${m.parameter_size})` : ""}
                  </option>
                ))}
              </select>
            </div>

            {currentExp.supports_orchestrator && (
              <div className="field">
                <label htmlFor="orch-select">Orchestrator Model (Strong)</label>
                <select
                  id="orch-select"
                  value={orchestratorModel}
                  onChange={(e) => setOrchestratorModel(e.target.value)}
                  disabled={isRunning}
                >
                  {(health?.models.length ? health.models : [{ name: orchestratorModel }]).map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.name} {m.parameter_size ? `(${m.parameter_size})` : ""}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="field">
              <label>Strategies</label>
              <div className="check-list">
                {currentExp.strategies.map((s) => (
                  <label key={s.id} className="check-item">
                    <input
                      type="checkbox"
                      checked={selectedStrategies.includes(s.id)}
                      onChange={() => toggleItem(selectedStrategies, s.id, setSelectedStrategies)}
                      disabled={isRunning}
                    />
                    <span>
                      <strong>{s.id}</strong>
                      <small>{s.description}</small>
                    </span>
                  </label>
                ))}
              </div>
            </div>

            {currentExp.default_tools && (
              <div className="field">
                <label>Available Tools</label>
                <div className="tag-row">
                  {currentExp.default_tools.map((t) => (
                    <label key={t} className="check-item" style={{ padding: "4px 8px" }}>
                      <input
                        type="checkbox"
                        checked={selectedTools.includes(t)}
                        onChange={() => toggleItem(selectedTools, t, setSelectedTools)}
                        disabled={isRunning}
                      />
                      <span className="mono" style={{ fontSize: 12 }}>
                        {t}
                      </span>
                    </label>
                  ))}
                </div>
              </div>
            )}

            <div className="field">
              <label htmlFor="case-select">Test Case / Suite</label>
              <select
                id="case-select"
                value={caseScope}
                onChange={(e) => setCaseScope(e.target.value)}
                disabled={isRunning}
              >
                <option value="all">All Cases ({currentExp.cases.length})</option>
                <option value="dev">Dev Split Only</option>
                <option value="held_out">Held-Out Split Only</option>
                {currentExp.cases.map((c) => (
                  <option key={c.case_id} value={c.case_id}>
                    [{c.split}] {c.case_id} — {c.title}
                  </option>
                ))}
              </select>
            </div>

            <div className="inline-2">
              <div className="field">
                <label htmlFor="retries-input">Max Retries</label>
                <input
                  id="retries-input"
                  type="number"
                  min={0}
                  max={3}
                  value={maxRetries}
                  onChange={(e) => setMaxRetries(Number(e.target.value))}
                  disabled={isRunning}
                />
              </div>
              <div className="field">
                <label htmlFor="trials-input">Trials</label>
                <input
                  id="trials-input"
                  type="number"
                  min={1}
                  max={3}
                  value={trials}
                  onChange={(e) => setTrials(Number(e.target.value))}
                  disabled={isRunning}
                />
              </div>
            </div>

            <div className="action-stack">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => startRun("comparison")}
                disabled={isRunning}
              >
                Run Comparison
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => startRun("single")}
                disabled={isRunning}
              >
                Run Single Test
              </button>
              {isRunning && (
                <button type="button" className="btn btn-danger" onClick={cancelActiveRun}>
                  Cancel Active Run
                </button>
              )}
            </div>

            <div className="field">
              <label htmlFor="history-select">Inspect Previous Run</label>
              <select
                id="history-select"
                value={loadedRun?.run_id ?? ""}
                onChange={(e) => e.target.value && loadRunById(e.target.value)}
              >
                <option value="">Select saved run...</option>
                {runs
                  .filter((r) => r.experiment === currentExp.id)
                  .map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.run_id} · {r.model} · {r.strategies.join("/")}
                    </option>
                  ))}
              </select>
            </div>
          </aside>

          <section className="main-stack">
            {liveBanner && (
              <div className="card" style={{ padding: "10px 14px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                <span className="mono" style={{ fontSize: 12 }}>
                  {liveBanner}
                </span>
                {loadedRun && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setTab("comparison")}
                  >
                    Open Comparison View →
                  </button>
                )}
              </div>
            )}

            {loadedRun && loadedRun.cases.length > 0 && (
              <div className="card">
                <div className="kv-k" style={{ marginBottom: 8 }}>
                  Recorded Case Executions ({loadedRun.cases.length})
                </div>
                <div className="case-strip">
                  {loadedRun.cases.map((c, idx) => (
                    <button
                      key={`${c.strategy}-${c.case_id}-${c.trial}-${idx}`}
                      type="button"
                      className={`case-chip ${
                        selectedCase?.case_id === c.case_id &&
                        selectedCase?.strategy === c.strategy &&
                        selectedCase?.trial === c.trial
                          ? "selected"
                          : ""
                      }`}
                      onClick={() => setSelectedCase(c)}
                    >
                      <span className={`dot ${c.task_success ? "pass" : "fail"}`} />
                      {c.strategy}:{c.case_id}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <FlowVisualizer activeCase={selectedCase} liveEvents={liveEvents} isRunning={isRunning} />
          </section>
        </div>
      )}

      {tab === "comparison" && (
        <ComparisonView
          run={loadedRun}
          onSelectCase={(c) => {
            setSelectedCase(c);
            setTab("playground");
          }}
        />
      )}
    </div>
  );
}
