export interface ModelInfo {
  name: string;
  size_bytes?: number;
  parameter_size?: string;
  quantization?: string;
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

export interface StrategySummary {
  strategy: string;
  total_cases: number;
  passed_cases?: number;
  task_success_rate: number | null;
  tool_call_validity_rate: number | null;
  tool_execution_success_rate: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  orchestrator_input_tokens: number | null;
  orchestrator_output_tokens: number | null;
  orchestrator_latency_ms: number | null;
  avg_duration_ms: number | null;
  total_duration_ms: number;
  total_retries: number;
  cost_usd: number | null;
  failure_categories: Record<string, number>;
  split_breakdown: Record<string, { total: number; passed: number; success_rate: number }>;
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

export interface CaseResult {
  case_id: string;
  split: string;
  strategy: string;
  trial: number;
  task_success: boolean;
  syntax_valid: boolean | null;
  tool_execution_ok: boolean | null;
  failure_category: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  orchestrator_input_tokens: number | null;
  orchestrator_output_tokens: number | null;
  orchestrator_latency_ms: number | null;
  duration_ms: number;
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
