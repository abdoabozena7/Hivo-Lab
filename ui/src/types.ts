export interface ModelInfo {
  name: string;
  size_bytes?: number;
  parameter_size?: string;
  quantization?: string;
  digest?: string | null;
  family?: string | null;
  families?: string[] | null;
}

export interface ResourceSnapshot {
  process_ram_mb: number | null;
  system_ram_used_mb: number | null;
  system_ram_total_mb: number | null;
  gpu_name: string | null;
  vram_used_mib: number | null;
  vram_total_mib: number | null;
}

export interface HealthResponse {
  ok: boolean;
  ollama_reachable: boolean;
  ollama_error: string | null;
  models: ModelInfo[];
  tools: string[];
  resources: ResourceSnapshot;
}

export interface StrategyMeta {
  id: string;
  label: string;
  description: string;
}

export interface CaseMeta {
  case_id: string;
  split: string;
  title: string;
  prompt: string;
  expected_tool?: string;
  files?: string[];
}

export interface SplitSummary {
  total: number;
  passed: number;
  success_rate: number | null;
  planned_cases?: number;
  evaluable_cases?: number;
  failed_cases?: number;
  missing_cases?: number;
  planned_yield_rate?: number | null;
  avg_duration_ms?: number | null;
  median_duration_ms?: number | null;
  p95_duration_ms?: number | null;
  success_per_minute?: number | null;
}

/**
 * Phase 5 adds optional fields to the strategy summary. Legacy runs lack them entirely and
 * `null` means "not measured" (never zero), so every consumer must treat them as nullable.
 */
export interface StrategySummary {
  strategy: string;
  total_cases: number;
  planned_cases?: number;
  evaluable_cases?: number;
  passed_cases?: number;
  failed_cases?: number;
  missing_cases?: number;
  task_success_rate: number | null;
  planned_yield_rate?: number | null;
  tool_call_validity_rate: number | null;
  tool_execution_success_rate: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  orchestrator_input_tokens: number | null;
  orchestrator_output_tokens: number | null;
  orchestrator_latency_ms: number | null;
  avg_duration_ms: number | null;
  total_duration_ms: number | null;
  median_duration_ms?: number | null;
  p95_duration_ms?: number | null;
  success_per_minute?: number | null;
  total_retries: number;
  cost_usd: number | null;
  failure_categories: Record<string, number>;
  failure_taxonomy_counts?: Record<string, number>;
  missing_reasons?: Record<string, number>;
  split_breakdown: Record<string, SplitSummary>;
  total_model_calls?: number | null;
  total_worker_tokens?: number | null;
  total_orchestrator_tokens?: number | null;
  total_verifier_tokens?: number | null;
  total_tokens?: number | null;
  observed_tokens_subtotal?: number | null;
  avg_prompt_tps?: number | null;
  avg_eval_tps?: number | null;
  peak_vram_mib?: number | null;
  peak_system_ram_mb?: number | null;
  peak_server_rss_mb?: number | null;
  peak_lab_rss_mb?: number | null;
}

export interface RunListItem {
  run_id: string;
  experiment: string;
  created_at: string;
  status: string;
  model: string | null;
  strategies: string[];
  summaries: Record<string, StrategySummary>;
}

export interface ExperimentMeta {
  id: string;
  title: string;
  question: string;
  strategies: StrategyMeta[];
  default_tools?: string[];
  supports_orchestrator?: boolean;
  supports_budget_mode?: boolean;
  budget_modes?: string[];
  cases: CaseMeta[];
  status: string;
  latest_run: RunListItem | null;
}

export interface TraceEvent {
  step: number;
  kind: string;
  label: string;
  elapsed_ms: number;
  ok: boolean;
  data: Record<string, unknown>;
  event_id?: string | null;
  parent_event_id?: string | null;
  timestamp?: string | null;
  duration_ms?: number | null;
  event_type?: string | null;
  outcome?: string | null;
  run_id?: string | null;
  case_id?: string | null;
  trial_id?: number | string | null;
  strategy?: string | null;
  model_id?: string | null;
  agent_id?: string | null;
  evidence_ref?: string | null;
}

export interface SubtaskNode {
  id: string;
  title: string;
  depends_on: string[];
  assigned_model: string;
  role?: string;
  target_files?: string[];
  status: string;
  input?: string;
  output?: string;
  modified_files?: string[];
  diff?: string;
  validation?: Record<string, unknown>;
  escalated?: boolean;
  error?: string | null;
  duration_ms?: number;
}

/** One provider call as recorded by `ModelResponse.to_dict()` (+ optional `role`). */
export interface ModelCallRecord {
  role?: string | null;
  provider?: string | null;
  model?: string | null;
  ok?: boolean | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  reasoning_tokens?: number | null;
  latency_ms?: number | null;
  load_duration_ms?: number | null;
  prompt_eval_duration_ms?: number | null;
  eval_duration_ms?: number | null;
  provider_total_duration_ms?: number | null;
  ttft_ms?: number | null;
  prompt_tps?: number | null;
  eval_tps?: number | null;
  context_used_tokens?: number | null;
  context_budget_tokens?: number | null;
  context_occupancy_pct?: number | null;
  context_truncated?: boolean | null;
  stop_reason?: string | null;
  is_cold_load?: boolean | null;
  malformed_response?: boolean | null;
  thinking_content?: string | null;
  error?: string | null;
  [key: string]: unknown;
}

export interface ModelMetrics {
  calls?: ModelCallRecord[];
  total_model_calls?: number | null;
  prompt_tps?: number | null;
  eval_tps?: number | null;
  [key: string]: unknown;
}

export interface ResidentModel {
  name: string;
  digest?: string | null;
  size_bytes: number | null;
  size_vram_bytes: number | null;
  cpu_offload_bytes: number | null;
  gpu_residency_pct: number | null;
}

export interface ResourceSample {
  timestamp: string;
  elapsed_ms: number;
  phase: string;
  lab_rss_mb: number | null;
  server_rss_mb: number | null;
  system_ram_used_mb: number | null;
  system_cpu_pct: number | null;
  vram_used_mib: number | null;
  vram_total_mib: number | null;
  gpu_util_pct: number | null;
  gpu_temp_c: number | null;
  gpu_power_w: number | null;
  lab_cpu_pct?: number | null;
  server_cpu_pct?: number | null;
  gpu_name?: string | null;
  [key: string]: unknown;
}

export interface HardwareTelemetry {
  peak_vram_mib?: number | null;
  peak_system_ram_mb?: number | null;
  peak_server_rss_mb?: number | null;
  peak_lab_rss_mb?: number | null;
  peak_gpu_util_pct?: number | null;
  peak_cpu_pct?: number | null;
  peak_gpu_temp_c?: number | null;
  peak_gpu_power_w?: number | null;
  integrated_gpu_energy_joules?: number | null;
  energy_caveat?: string;
  resident_models?: ResidentModel[] | null;
  oom_detected?: boolean | null;
  sampler_stop_timed_out?: boolean;
  sampler_overhead_ms?: number;
  sampler_cpu_ms?: number;
  overhead_pct?: number | null;
  samples?: ResourceSample[];
  [key: string]: unknown;
}

export interface OrchestrationMetrics {
  worker_model_calls?: number | null;
  orchestrator_model_calls?: number | null;
  verifier_model_calls?: number | null;
  worker_input_tokens?: number | null;
  worker_output_tokens?: number | null;
  orchestrator_input_tokens?: number | null;
  orchestrator_output_tokens?: number | null;
  verifier_input_tokens?: number | null;
  verifier_output_tokens?: number | null;
  decomposition_ms?: number | null;
  subtask_count?: number | null;
  verification_ms?: number | null;
  scope_violations?: number | null;
  [key: string]: unknown;
}

export interface ArtifactMetrics {
  initial_hash?: string;
  final_hash?: string;
  modified_files?: string[];
  created_files?: string[];
  deleted_files?: string[];
  unchanged_files?: string[];
  diffs?: Record<string, string>;
  initial_inventory?: Record<string, unknown>;
  final_inventory?: Record<string, unknown>;
  pytest?: Record<string, unknown>;
  public_pytest?: Record<string, unknown>;
  hidden_pytest?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface FailureAttribution {
  primary_cause?: string;
  contributing_causes?: string[];
  evidence_refs?: string[];
  explanation?: string;
  claimed_success?: boolean | null;
  verified_success?: boolean | null;
  false_claim_detected?: boolean;
}

export interface CaseResult {
  case_id: string;
  split: string;
  strategy: string;
  trial: number;
  /** `null` = non-evaluable (missing) cell; never the same as a failed attempt. */
  task_success: boolean | null;
  missing_reason?: string | null;
  syntax_valid: boolean | null;
  tool_execution_ok: boolean | null;
  failure_category: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  orchestrator_input_tokens: number | null;
  orchestrator_output_tokens: number | null;
  orchestrator_latency_ms: number | null;
  duration_ms: number | null;
  retries: number;
  cost_usd: number | null;
  validation: Record<string, unknown>;
  events: TraceEvent[];
  extra: {
    title?: string;
    expected_tool?: string;
    task_tree?: SubtaskNode[];
    diff?: string;
    [key: string]: unknown;
  };
  model_metrics?: ModelMetrics;
  hardware_telemetry?: HardwareTelemetry;
  orchestration_metrics?: OrchestrationMetrics;
  artifact_metrics?: ArtifactMetrics;
  failure_attribution?: FailureAttribution;
}

export interface RunRecord {
  run_id: string;
  experiment: string;
  created_at: string;
  status: string;
  config: Record<string, unknown>;
  resources: {
    before: ResourceSnapshot;
    after: ResourceSnapshot;
  };
  summaries: Record<string, StrategySummary>;
  cases: CaseResult[];
}

/* ------------------------------------------------------------------ */
/* Read endpoints for Views A, B, E and F                              */
/* ------------------------------------------------------------------ */

export type QualificationStatus = "QUALIFIED" | "MARGINAL" | "UNQUALIFIED";

export interface CapabilityInfo {
  id: string;
  name: string;
  title: string;
  critical: boolean;
}

export interface CapabilityCaseRef {
  run_id: string;
  case_id: string;
  split: string;
  strategy: string;
  task_success: boolean | null;
  failure_cause: string | null;
  duration_ms: number | null;
}

export interface CapabilityModeCell {
  planned: number;
  evaluable: number;
  passed: number;
  failed: number;
  missing: number;
  pass_rate: number | null;
  cases: CapabilityCaseRef[];
}

/** `cells[capability][mode]` holds a `CapabilityModeCell`; `diagnosis` is the counterfactual bottleneck. */
export interface CapabilityCell {
  capability_id: string;
  diagnosis?: string | null;
  [mode: string]: unknown;
}

export interface NormalSummary {
  planned: number;
  evaluable: number;
  passed: number;
  failed: number;
  missing: number;
  pass_rate: number | null;
  held_out_passed: number;
  held_out_total: number;
}

export interface CapabilityModelRow {
  model: string;
  qualification_status: QualificationStatus | null;
  missing_reason: string | null;
  normal_summary: NormalSummary;
  cells: Record<string, CapabilityCell>;
}

export interface CapabilityMatrixResponse {
  capabilities: CapabilityInfo[];
  context_modes: string[];
  models: CapabilityModelRow[];
}

export interface CategoryComparison {
  single_rate: number | null;
  hivo_rate: number | null;
  delta_pp: number | null;
}

export interface OrchestrationRow {
  group_key: string;
  experiment: string;
  model: string;
  orchestrator_model: string | null;
  budget_mode: string;
  split: string;
  manifest_hash: string | null;
  single_run_id: string | null;
  hivo_run_id: string | null;
  single_strategy: string;
  hivo_strategy: string;
  single_success_rate: number | null;
  hivo_success_rate: number | null;
  delta_pp: number | null;
  relative_improvement_pct: number | null;
  single_avg_duration_ms: number | null;
  hivo_avg_duration_ms: number | null;
  latency_overhead_pct: number | null;
  single_total_tokens: number | null;
  hivo_total_tokens: number | null;
  token_overhead_pct: number | null;
  single_success_per_min: number | null;
  hivo_success_per_min: number | null;
  peak_ram_mb: number | null;
  peak_vram_mib: number | null;
  category_breakdown: Record<string, CategoryComparison>;
  comparability_warnings: string[];
}

export interface OrchestrationComparisonResponse {
  rows: OrchestrationRow[];
  strategy_runs: Array<Record<string, unknown>>;
}

export interface FailurePairedSuccess {
  run_id: string;
  strategy: string;
  model: string;
  duration_ms: number | null;
}

export interface FailureRow {
  run_id: string;
  experiment: string;
  case_id: string;
  category: string;
  split: string;
  model: string;
  strategy: string;
  trial: number;
  primary_cause: string;
  contributing_causes: string[];
  claimed_success: boolean | null;
  verified_success: boolean | null;
  explanation: string;
  evidence_refs: string[];
  duration_ms: number | null;
  paired_success: FailurePairedSuccess | null;
}

export interface FailuresResponse {
  taxonomy: Record<string, string>;
  summary_by_cause: Array<{ cause: string; count: number }>;
  failures: FailureRow[];
}

export type EvidenceTier = "MEASURED" | "UNVALIDATED" | "NULL";

export interface DeploymentRow {
  model: string;
  architecture: string;
  parameters: string;
  active_parameters: string | null;
  quantization: string | null;
  weights_gib: number | null;
  loads_successfully: boolean | null;
  inference_stable: boolean | null;
  multistep_practical: boolean | null;
  peak_ram_mb: number | null;
  peak_vram_mib: number | null;
  eval_tps: number | null;
  prompt_tps: number | null;
  median_latency_ms: number | null;
  p95_latency_ms: number | null;
  qualification_status: string | null;
  verified_success_rate: number | null;
  evidence_tier: EvidenceTier;
  notes: string;
}

export interface RuntimeQualificationResponse {
  host: Record<string, unknown>;
  deployment_summary: DeploymentRow[];
  hardware_tiers: Array<Record<string, unknown>>;
  offload_sweeps: Record<string, unknown>;
  airllm: Record<string, unknown>;
  paired_backend_probe: Record<string, unknown>;
}
