import React, { useEffect, useMemo, useRef, useState } from "react";
import { CapabilityMatrixView } from "./components/CapabilityMatrixView";
import { ComparisonView } from "./components/ComparisonView";
import { DeploymentRequirementsView } from "./components/DeploymentRequirementsView";
import { FailureExplorerView } from "./components/FailureExplorerView";
import { FlowVisualizer } from "./components/FlowVisualizer";
import { HardwareMonitorView } from "./components/HardwareMonitorView";
import { OrchestrationComparisonView } from "./components/OrchestrationComparisonView";
import { OrganizationDesignView, focusOrgDesignCase } from "./components/OrganizationDesignView";
import type {
  CaseResult,
  ExecutionPlanResponse,
  ExperimentMeta,
  HealthResponse,
  RunListItem,
  RunRecord,
  TraceEvent,
} from "./types";

type Tab =
  | "home"
  | "playground"
  | "comparison"
  | "capability"
  | "orchestration"
  | "hardware"
  | "failures"
  | "deployment"
  | "org_design";

const NAV_TABS: { id: Tab; label: string; hint: string }[] = [
  { id: "home", label: "Home", hint: "Experiments and recent runs" },
  { id: "playground", label: "Playground & Trace", hint: "Run experiments and inspect the execution trace" },
  { id: "comparison", label: "Strategy Compare", hint: "Per-run strategy comparison" },
  { id: "capability", label: "Capability Matrix", hint: "Q01–Q10 capabilities by model and context mode" },
  { id: "orchestration", label: "Model vs Hivo", hint: "Single agent versus Hivo orchestration" },
  { id: "hardware", label: "Hardware Monitor", hint: "VRAM, RAM, GPU, CPU and throughput over time" },
  { id: "failures", label: "Failure Explorer", hint: "Evidence-supported failure causes" },
  { id: "deployment", label: "Deployment & Hardware", hint: "Measured requirements and offload curves" },
  { id: "org_design", label: "Org Design (Exp 6)", hint: "Task-adaptive organization design: arms, graphs, handoffs and restructuring" },
];

const JUMP_CARDS: { tab: Tab; title: string; text: string; tag: string }[] = [
  {
    tab: "capability",
    title: "Capability Matrix",
    text: "Ten elementary capabilities by model, with counterfactual context modes and qualification status. Click a cell to open its trace.",
    tag: "View A",
  },
  {
    tab: "orchestration",
    title: "Model vs Hivo",
    text: "Single-agent versus orchestrated success, latency, token and memory cost on identical tasks, with comparability warnings.",
    tag: "View B",
  },
  {
    tab: "hardware",
    title: "Hardware Monitor",
    text: "VRAM, RAM, GPU and CPU time series with phase bands, model throughput per call, residency and energy.",
    tag: "View D",
  },
  {
    tab: "failures",
    title: "Failure Explorer",
    text: "Failures grouped by evidence-supported cause, false success claims, and failed-versus-success side by side.",
    tag: "View E",
  },
  {
    tab: "deployment",
    title: "Deployment & Hardware",
    text: "What each model needs on this machine, MEASURED apart from UNVALIDATED projections and NULL untested rows.",
    tag: "View F",
  },
  {
    tab: "org_design",
    title: "Org Design (Exp 6)",
    text: "Single agent vs fixed Hivo vs task-adaptive organizations: matched-pair transitions, side-by-side graphs, handoffs and restructuring diffs per task.",
    tag: "View G",
  },
];

const BUDGET_MODES = ["equal_budget", "practical"];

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
  const [budgetMode, setBudgetMode] = useState<string>("equal_budget");
  const [reasoningEffort, setReasoningEffort] = useState<string>("");
  const [execPlan, setExecPlan] = useState<ExecutionPlanResponse | null>(null);

  // Live run & inspection state
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [liveEvents, setLiveEvents] = useState<TraceEvent[]>([]);
  const [liveBanner, setLiveBanner] = useState<string>("");
  const [loadedRun, setLoadedRun] = useState<RunRecord | null>(null);
  const [selectedCase, setSelectedCase] = useState<CaseResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [traceOrigin, setTraceOrigin] = useState<{ tab: Tab; label: string } | null>(null);

  const eventSourceRef = useRef<EventSource | null>(null);
  const liveCaseKeyRef = useRef<string>("");

  const currentExp = useMemo(
    () => experiments.find((e) => e.id === selectedExpId) ?? experiments[0] ?? null,
    [experiments, selectedExpId]
  );
  const supportsBudgetMode = Boolean(
    currentExp && (currentExp.id === "coding_benchmark" || currentExp.supports_budget_mode)
  );
  const budgetOptions = currentExp?.budget_modes?.length ? currentExp.budget_modes : BUDGET_MODES;

  async function refreshMetadata() {
    // Each request is independent: a slow Ollama health probe must not block experiments or recent runs.
    const report = (err: unknown) => setErrorMsg(`Failed to reach Hivo Lab API: ${String(err)}`);

    const loadHealth = async () => {
      const hData: HealthResponse = await (await fetch("/api/health")).json();
      setHealth(hData);
      if (hData.models.length > 0 && !hData.models.some((m) => m.name === model)) {
        setModel(hData.models[0].name);
      }
    };
    const loadExperiments = async () => {
      const eData: { experiments: ExperimentMeta[] } = await (await fetch("/api/experiments")).json();
      setExperiments(eData.experiments);
      if (eData.experiments.length > 0 && !eData.experiments.some((e) => e.id === selectedExpId)) {
        setSelectedExpId(eData.experiments[0].id);
      }
    };
    const loadRuns = async () => {
      const rData: { runs: RunListItem[] } = await (await fetch("/api/runs?limit=25")).json();
      setRuns(rData.runs);
    };

    await Promise.all([loadHealth().catch(report), loadExperiments().catch(report), loadRuns().catch(report)]);
  }

  useEffect(() => {
    refreshMetadata();
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  useEffect(() => {
    if (!currentExp) return;
    const allIds = currentExp.strategies.map((s) => s.id);
    // The coding benchmark's primary comparison is single_agent vs hivo_orchestrated; its ablation arms stay opt-in.
    const primaryArms = allIds.filter((id) => id === "single_agent" || id === "hivo_orchestrated");
    setSelectedStrategies(allIds.length > 3 && primaryArms.length === 2 ? primaryArms : allIds);
    if (currentExp.default_tools) {
      setSelectedTools(currentExp.default_tools);
    }
    setCaseScope("all");
  }, [currentExp?.id]);

  useEffect(() => {
    if (!currentExp || !model) return;
    const allCases = currentExp.cases || [];
    let caseCount = allCases.length || 1;
    if (caseScope === "dev" || caseScope === "held_out") {
      caseCount = Math.max(1, allCases.filter((c) => c.split === caseScope).length);
    } else if (caseScope !== "all") {
      caseCount = 1;
    }
    const usesOrch = Boolean(
      currentExp.supports_orchestrator &&
        selectedStrategies.some((s) => s === "asymmetric_delegation")
    );
    const params = new URLSearchParams({
      model,
      experiment: currentExp.id,
      case_count: String(caseCount),
      strategy_count: String(Math.max(1, selectedStrategies.length)),
      trials: String(trials),
    });
    if (usesOrch && orchestratorModel) params.set("orchestrator_model", orchestratorModel);
    if (reasoningEffort) params.set("reasoning_effort", reasoningEffort);

    let cancelled = false;
    fetch(`/api/execution-plan?${params.toString()}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data: ExecutionPlanResponse | null) => {
        if (!cancelled && data) setExecPlan(data);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [
    currentExp?.id,
    model,
    orchestratorModel,
    selectedStrategies.join(","),
    caseScope,
    trials,
    reasoningEffort,
  ]);

  async function fetchRunRecord(runId: string): Promise<RunRecord | null> {
    const res = await fetch(`/api/runs/${runId}`);
    if (!res.ok) {
      setErrorMsg(`Could not load run ${runId}`);
      return null;
    }
    const data: RunRecord = await res.json();
    if (!Array.isArray(data.cases)) {
      setErrorMsg(`Run ${runId} has no recorded cases yet (it may still be running).`);
      return null;
    }
    return data;
  }

  async function loadRunById(runId: string, jumpToTab?: Tab) {
    setErrorMsg(null);
    const data = await fetchRunRecord(runId);
    if (!data) return;
    setLoadedRun(data);
    setSelectedCase(data.cases[0] ?? null);
    setTraceOrigin(null);
    if (jumpToTab) setTab(jumpToTab);
  }

  /** Loads one recorded case and jumps to Playground & Trace (View C). */
  async function openCaseTrace(runId: string, caseId: string, strategy?: string | null, trial?: number | null) {
    setErrorMsg(null);
    const data = await fetchRunRecord(runId);
    if (!data) return;
    const sameCase = data.cases.filter((c) => c.case_id === caseId);
    const sameStrategy = strategy ? sameCase.filter((c) => c.strategy === strategy) : sameCase;
    const pool = sameStrategy.length > 0 ? sameStrategy : sameCase;
    const target = (trial != null ? pool.find((c) => c.trial === trial) : undefined) ?? pool[0] ?? data.cases[0] ?? null;
    setSelectedExpId(data.experiment);
    setLoadedRun(data);
    setSelectedCase(target);
    setTraceOrigin(NAV_TABS.some((t) => t.id === tab) && tab !== "playground" ? { tab, label: NAV_TABS.find((t) => t.id === tab)?.label ?? tab } : null);
    setTab("playground");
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
      reasoning_effort: reasoningEffort || null,
      ...(supportsBudgetMode ? { budget_mode: budgetMode } : {}),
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
    liveCaseKeyRef.current = "";
    setTraceOrigin(null);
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
        // A new case/trial/strategy starts a fresh event list; an `input` event does too when no context ids are sent.
        const caseKey = [msg.strategy, msg.case_id, msg.trial ?? msg.event.trial_id].join("|");
        const hasContext = msg.case_id !== undefined || msg.strategy !== undefined;
        const isNewCase = hasContext ? caseKey !== liveCaseKeyRef.current : msg.event.kind === "input";
        liveCaseKeyRef.current = caseKey;
        setLiveEvents((prev) => (isNewCase ? [msg.event] : [...prev, msg.event]));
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
          {NAV_TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              className={`tab-btn ${tab === t.id ? "active" : ""}`}
              aria-current={tab === t.id ? "page" : undefined}
              title={t.hint}
              onClick={() => setTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </nav>

        <div className="status-pills">
          <span className={`pill ${health === null ? "" : health.ollama_reachable ? "ok" : "err"}`}>
            Ollama:{" "}
            {health === null
              ? "checking…"
              : health.ollama_reachable
                ? `${health.models.length} models`
                : "offline"}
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
                            {s.task_success_rate == null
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

          <section aria-label="Research views">
            <h3 className="section-heading">Research views</h3>
            <div className="jump-grid">
              {JUMP_CARDS.map((card) => (
                <button key={card.tab} type="button" className="jump-card" onClick={() => setTab(card.tab)}>
                  <span className="jump-card-top">
                    <strong>{card.title}</strong>
                    <span className="tag">{card.tag}</span>
                  </span>
                  <span className="jump-card-text">{card.text}</span>
                  <span className="jump-card-go">Open →</span>
                </button>
              ))}
            </div>
          </section>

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

            {supportsBudgetMode && (
              <div className="field">
                <label htmlFor="budget-select">Budget Mode</label>
                <select
                  id="budget-select"
                  value={budgetMode}
                  onChange={(e) => setBudgetMode(e.target.value)}
                  disabled={isRunning}
                >
                  {budgetOptions.map((b) => (
                    <option key={b} value={b}>
                      {b}
                    </option>
                  ))}
                </select>
                <small className="field-hint">
                  {budgetMode === "equal_budget"
                    ? "Equal-Budget: 12,000 model tokens and 180 s (atomic) / 300 s per task, shared by every role. The primary comparison."
                    : "Practical: 600 s safety ceiling and 24 model requests; reports spent tokens and latency. Not equal-token evidence."}
                </small>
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

            {(currentExp.id === "qualification" || currentExp.id === "coding_benchmark") && (
              <div className="field">
                <label htmlFor="effort-select">Reasoning Effort (Thinking Models)</label>
                <select
                  id="effort-select"
                  value={reasoningEffort}
                  onChange={(e) => setReasoningEffort(e.target.value)}
                  disabled={isRunning}
                >
                  <option value="">Auto (Recommended)</option>
                  <option value="low">low</option>
                  <option value="medium">medium</option>
                  <option value="high">high (auto 2048+ token cap)</option>
                </select>
              </div>
            )}

            {execPlan && (
              <div
                style={{
                  background: "var(--surface-muted)",
                  border: "1px solid var(--border)",
                  borderRadius: 8,
                  padding: "10px 12px",
                  fontSize: 12,
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <strong style={{ fontSize: 12 }}>Estimated Placement Forecast</strong>
                  <span
                    className={`pill ${
                      execPlan.worker_plan.execution_mode === "mmap_layer_streaming" ? "warn" : "ok"
                    }`}
                    style={{ fontSize: 10, padding: "2px 7px" }}
                  >
                    {execPlan.worker_plan.execution_mode}
                  </span>
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--text)" }}>
                  GPU: {execPlan.worker_plan.gpu_layers}/{execPlan.worker_plan.total_layers} layers (num_gpu=
                  {execPlan.worker_plan.ollama_num_gpu}) · mmap={String(execPlan.worker_plan.use_mmap)}
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  VRAM: ~{Math.round(execPlan.worker_plan.vram_estimated_peak_mib)}/
                  {execPlan.worker_plan.vram_total_mib} MiB (KV {Math.round(execPlan.worker_plan.vram_kv_cache_mib)}{" "}
                  MiB) · CPU Offload: ~{(execPlan.worker_plan.cpu_offload_mib / 1024).toFixed(1)} GiB (working set ~
                  {(execPlan.worker_plan.ram_working_set_mib / 1024).toFixed(1)} GiB)
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--accent)", fontWeight: 700 }}>
                  Est. {execPlan.worker_plan.estimated_eval_tps ?? "—"} tok/s · {execPlan.estimated_case_display}/case ·
                  Total {execPlan.estimated_total_display} ({execPlan.total_planned_cases} cells)
                </div>
                {execPlan.warnings.length > 0 && (
                  <div style={{ fontSize: 11, color: "var(--warn)", lineHeight: 1.35 }}>
                    {execPlan.warnings[0]}
                  </div>
                )}
              </div>
            )}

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
                    Open Strategy Compare →
                  </button>
                )}
              </div>
            )}

            {traceOrigin && (
              <div className="trace-origin" role="status">
                <span>
                  Opened from <strong>{traceOrigin.label}</strong>
                  {selectedCase ? (
                    <>
                      {" "}
                      · run <span className="mono">{loadedRun?.run_id}</span> · case{" "}
                      <span className="mono">{selectedCase.case_id}</span> ({selectedCase.strategy})
                    </>
                  ) : null}
                </span>
                <button type="button" className="btn btn-sm" onClick={() => setTab(traceOrigin.tab)}>
                  ← Back to {traceOrigin.label}
                </button>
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
                      title={c.task_success === null ? "Non-evaluable cell (null)" : undefined}
                      onClick={() => setSelectedCase(c)}
                    >
                      <span
                        className={`dot ${
                          c.task_success === true ? "pass" : c.task_success === false ? "fail" : "null"
                        }`}
                      />
                      {c.strategy}:{c.case_id}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <FlowVisualizer
              activeCase={selectedCase}
              liveEvents={liveEvents}
              isRunning={isRunning}
              onOpenHardware={() => setTab("hardware")}
              onOpenOrgDesign={(caseId, strategy) => {
                focusOrgDesignCase({ runId: loadedRun?.run_id ?? null, caseId, strategy });
                setTab("org_design");
              }}
            />
          </section>
        </div>
      )}

      {tab === "comparison" && (
        <ComparisonView
          run={loadedRun}
          onSelectCase={(c) => {
            setSelectedCase(c);
            setTraceOrigin({ tab: "comparison", label: "Strategy Compare" });
            setTab("playground");
          }}
        />
      )}

      {tab === "capability" && <CapabilityMatrixView onOpenCaseTrace={openCaseTrace} />}

      {tab === "orchestration" && (
        <OrchestrationComparisonView onOpenRun={(runId) => loadRunById(runId, "comparison")} />
      )}

      {tab === "hardware" && (
        <HardwareMonitorView
          runs={runs}
          loadedRun={loadedRun}
          selectedCase={selectedCase}
          liveEvents={liveEvents}
          isRunning={isRunning}
        />
      )}

      {tab === "failures" && <FailureExplorerView onOpenCaseTrace={openCaseTrace} />}

      {tab === "deployment" && <DeploymentRequirementsView />}

      {tab === "org_design" && (
        <OrganizationDesignView
          onOpenCaseTrace={openCaseTrace}
          onOpenRun={(runId) => loadRunById(runId, "comparison")}
        />
      )}
    </div>
  );
}
