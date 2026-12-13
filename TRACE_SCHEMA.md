# Hivo Lab execution trace schema

Phase 5 adds fields without migrating historical run payloads. New optional observations are `null` when unavailable; a measured zero, empty list, or `false` has a different meaning. A legacy run may lack the added keys entirely. The new case-level collectors and checkpoint calls are opt-in: Experiments 1–3 still run with their existing defaults.

## What was captured before Phase 5

| Module | Previous evidence | Missing or coarse |
| --- | --- | --- |
| `core.models` | Selected provider/model, request/response payload, text and tool calls, prompt/completion token totals if reported, client wall latency, HTTP/error fields, and the legacy local-cost convention. | No streaming, time-to-first-output, visible reasoning, load/prefill/decode timing, context accounting, or finish reason. Config masked the top-level key only; stored requests were not recursively scrubbed. |
| `core.metrics` | `ResourceSnapshot` before/after a run: Lab process RSS, host used/total RAM, first-GPU name and VRAM. Cases recorded outcomes, retries, worker/planner token totals, duration, validation, and experiment-specific evidence. Strategy summaries had means/rates but not tail duration or sampled peaks. SQLite persisted run-level JSON on final save. | No time series or server/host separation beyond snapshots; no common rate, artifact, or causal records; no case-level restart point. |
| `core.runner` | Per-case ordinal, kind/label, recorder-relative elapsed wall time, `ok`, and event data; context was sent in the callback envelope. | No stable event IDs, timestamp, parents, or event-level correlation; no shared credential scrubbing. |

## Model configurations and calls

`ModelConfig.to_dict()` retains `model`, `provider`, `base_url`, `api_key`, `temperature`, `max_tokens`, `num_ctx`, `timeout_seconds`, and `seed`. Additions are `stream: bool = false`, `reasoning_effort: str | null = null`, and `extra_options: object | null = null`. Ollama receives `stream`, optional `think` (the effort string, where supported), and additional native `options`; explicit config values control `temperature`, `num_predict`, `num_ctx`, and `seed`. OpenAI-compatible providers receive optional `reasoning_effort` and extra top-level request parameters other than the explicit fields controlled by Hivo Lab. For OpenAI streams, `stream_options` defaults to `{"include_usage": true}`; an explicit `null` in `extra_options` omits it for servers that do not support it. A non-streamed OpenAI request keeps its legacy shape.

`ModelResponse` keeps `ok`, `provider`, `model`, `content`, `tool_calls`, `input_tokens`, `output_tokens`, `latency_ms`, `cost_usd`, `raw_request`, `raw_response`, `error`, `error_type`, and `http_status`. `latency_ms` is client monotonic wall time, rounded to two decimals, not the provider's inference time. `input_tokens`/`output_tokens` are integers reported as `prompt_eval_count`/`eval_count` by Ollama or `usage.prompt_tokens`/`usage.completion_tokens` by OpenAI-compatible endpoints. `cost_usd` keeps the previous local-URL convention (`0.0` on a successful local call; otherwise `null`), not a billing measurement.

`timeout_seconds` is one monotonic call budget, not a fresh inactivity allowance per line. At connection setup and before HTTP socket reads (including headers, response/error bodies, and streaming), the timeout is limited to the remaining budget. Parsed stream frames and completed responses are checked against the same deadline. Expiry yields `ok=false`, `error_type="timeout"`; already accepted streaming output and TTFT can still be present. The socket deadline cannot preempt work inside blocking OS name resolution or synchronous parsing, so the wall time observed by the caller may exceed the configured budget.

| New field | Type | Source and interpretation |
| --- | --- | --- |
| `reasoning_tokens` | int or null | **Provider:** OpenAI `usage.completion_tokens_details.reasoning_tokens` or an explicit Ollama `reasoning_tokens` extension. Integers only, not booleans, numeric strings, lengths, or estimates. |
| `thinking_content` | str or null | **Provider:** Ollama `message.thinking` or the OpenAI-compatible message/delta `reasoning_content`, with `reasoning` as the `llama-server` alias. Only exposed text, never reconstructed hidden reasoning. |
| `load_duration_ms`, `prompt_eval_duration_ms`, `eval_duration_ms`, `provider_total_duration_ms` | float or null | **Provider + unit conversion:** Ollama `load_duration`, `prompt_eval_duration`, `eval_duration`, `total_duration` divided by 1,000,000 (ns → ms). OpenAI-compatible `timings.prompt_ms` (prefill) and `timings.predicted_ms` (decode), when supplied by `llama-server`, are already in ms. Missing or invalid timings are not replaced with client latency. |
| `ttft_ms` | float or null | **Direct client clock:** monotonic elapsed ms from request start to the first decoded streaming chunk with nonempty content, thinking/reasoning text, or a tool-call delta. Role/usage/finish-only frames do not qualify. It includes transport and decoding delay, is not necessarily the first text token, and is always null for non-streaming. |
| `prompt_tps`, `eval_tps` | float or null | **Derived:** `round(input_tokens / (prompt_eval_duration_ms / 1000), 2)` or `round(output_tokens / (eval_duration_ms / 1000), 2)`, only when the count and provider duration are both positive. `llama-server`'s prefill duration may reflect cache reuse; its `timings.prompt_n` is not a fallback for full input usage. |
| `context_used_tokens`, `context_budget_tokens` | int or null | **Derived/configured:** sum the reported input and output counts if both are present; otherwise use the reported input count. Budget is `config.num_ctx`, not a provider-reported limit. |
| `context_occupancy_pct` | float or null | **Derived:** `round(100 * context_used_tokens / num_ctx, 2)` for known usage and positive budget. Can exceed 100%; the configured context need not match the effective provider budget. |
| `context_truncated` | bool or null | **Threshold, not proof of clipping:** `input_tokens >= num_ctx` when both are known. A lower count does not prove no clipping occurred. |
| `stop_reason` | str or null | **Provider:** Ollama `done_reason` or the selected OpenAI `choices[0].finish_reason`. |
| `is_cold_load` | bool or null | **Heuristic:** `load_duration_ms >= 500.0` when measured; not a residency test. |
| `malformed_response` | bool | **Parser observation:** invalid JSON/object or required message/choice envelope, bad stream frame, or EOF before completion. Defaults to `false`. HTTP, connection, timeout, and structured provider errors alone are not malformed payloads. |

Streaming accepts Ollama NDJSON from `/api/chat` and OpenAI SSE `data:` events from `/v1/chat/completions`. SSE combines an event's data fields with LF, dispatches on a blank line (LF or CRLF), ignores comments/control fields, and attempts to parse any pending final event at clean EOF. Streaming joins text in receipt order and assembles indexed tool arguments/names (retaining unindexed Ollama calls). OpenAI usage and timing metadata can arrive across frames, including frames without choices. The stream represents choice index zero; alternate choices do not contribute to text or TTFT. Completion requires Ollama `done: true`, or SSE `[DONE]` / a finish reason followed by EOF. Stream `raw_response` is an assembled provider-shaped object, not a saved wire log; interrupted streams may retain partial output. Non-streamed payloads retain the provider's raw response shape.

`list_ollama_models()` retains `name`, `size_bytes`, `parameter_size`, and `quantization` from `/api/tags`; it adds provider-reported `digest: str | null`, `family: str | null`, and `families: list[str] | null`. Missing metadata is not inferred from the model name.

### Redaction boundary

`redact_secrets` makes a scrubbed copy of JSON-like values. It masks credential values under `api_key`, `x_api_key`, `authorization`, `token`, `secret`, and `password` (case-insensitive, with hyphen/underscore equivalence), and bearer credential strings, using `***`. Null or empty credential slots remain empty. Request headers are sent to the provider but are not stored in `raw_request`; the stored request body, config/response dictionaries, and event data/callback context are scrubbed. `save_run`, `save_case_checkpoint`, and `export_run_json` also scrub supplied evidence before serialization, without changing the original objects or historical run rows. Redaction does not change live request options or the parsed response content used by callers. In-memory raw responses, arbitrary diffs/files, unlabelled secrets, and JSON embedded inside free-form strings are not automatically credential-safe.

## Hardware telemetry

`ResourceMonitor(interval_seconds=0.5, max_samples=1200, ollama_base_url=None)` samples on a daemon thread. It takes an initial sample when scheduled, then waits `interval_seconds` between sampling attempts; collection time can lengthen intervals. It retains at most the first `max_samples` and stops sampling at that cap. `set_phase` tags subsequent samples with `idle`, `model_load`, `inference`, `tool_execution`, or `verification`. Peaks and energy apply only to the retained window; gaps are not filled, and short spikes can be missed.

### `ResourceSample`

| Fields | Types | Source |
| --- | --- | --- |
| `timestamp`, `elapsed_ms`, `phase` | UTC ISO-8601 str, float ms, str | Local wall clock at sample start; monotonic time since monitor start; explicit phase label. Probes within a sample are sequential. |
| `lab_pid`, `lab_rss_mb`, `lab_cpu_pct` | int or null, float or null, float or null | `os.getpid()` plus `psutil` live process RSS and CPU percentage on the Lab Python process only. |
| `server_pids`, `server_rss_mb`, `server_cpu_pct` | list[int] or null, float or null, float or null | `psutil` sees processes named `ollama` or `llama-server` (case-insensitive, ignoring `.exe`, excluding the Lab PID). Sums are reported only when readings for every matched process are available. An observed empty process set yields `[]` and zero sums; unavailable enumeration yields null. |
| `system_ram_used_mb`, `system_ram_avail_mb`, `system_ram_total_mb`, `system_cpu_pct` | float or null each | Host-wide `psutil.virtual_memory().used/available/total` and `psutil.cpu_percent()`, not attributed to the run. |
| `disk_read_mb`, `disk_write_mb` | float or null each | Host cumulative `psutil.disk_io_counters().read_bytes/write_bytes`, not run deltas. |
| `gpu_name`, `vram_used_mib`, `vram_total_mib`, `gpu_util_pct`, `gpu_temp_c`, `gpu_power_w` | str or null; then float or null each | `nvidia-smi` CSV query on the **first listed GPU**, measuring name, used/total memory, utilization %, temperature °C, and power W. Absent device/command or unsupported fields remain null. |
| `resident_models` | list[object] or null | Optional `/api/ps` report on the first retained sample and sampled phase changes, only with `ollama_base_url` configured. Null means unprobed/unavailable; `[]` means an observed empty list. |

All RAM/RSS/disk `_mb` names retain the project's binary unit convention (bytes divided by `1024²`). Process CPU uses successive nonblocking readings and is null on the initial/baseline sample; it can exceed 100% on multiple cores. Summed RSS can double-count shared pages. The `resident_models` entries contain provider metadata `name`, `digest` (nullable strings) and `size_bytes`, `size_vram_bytes` (nullable integers). Derived `cpu_offload_bytes = max(size_bytes - size_vram_bytes, 0)` when both exist, and `gpu_residency_pct = round(100 * size_vram_bytes / size_bytes, 2)` when both exist and the denominator is positive. These use Ollama's reported model sizes, not independently measured CPU RSS, GPU memory distribution, or layers offloaded.

### `ResourceMonitor.stop()` → hardware record

- `samples: list[ResourceSample]` serialized as objects, in recording order; `resident_models` is the last available `/api/ps` reading, not necessarily end-of-run residency.
- Nullable **sample maxima**: `peak_vram_mib` (used), `peak_system_ram_mb` (used), `peak_server_rss_mb`, `peak_lab_rss_mb`, `peak_gpu_util_pct`, `peak_cpu_pct` (whole host), `peak_gpu_temp_c`, `peak_gpu_power_w`.
- `integrated_gpu_energy_joules: float | null`: sum of `((previous_watts + current_watts) / 2) * elapsed_seconds` for adjacent usable retained readings, rounded to three decimals. Null without such a pair; never interpolate across missing samples or before/after collection. `energy_caveat: str` explicitly states whole-GPU scope: this is sampled GPU energy, not power attributed to a model, process, or run, and not total-system energy.
- `oom_detected: bool | null`: `true` only if the caller uses `mark_oom()` after independent evidence (such as a provider allocator error). Null means no OOM evidence recorded, not proof of absence.
- `sampler_stop_timed_out: bool`: `stop()` signals the daemon sampler and waits at most five seconds for its thread. If a probe is still blocked, this is `true`, and the summary contains only measurements completed before it was frozen.
- `sampler_overhead_ms: float`: total monotonic wall ms for retained sample collection. `sampler_cpu_ms: float` uses sampler-thread CPU time only, not child `nvidia-smi` or server CPU. `overhead_pct: float | null` is `100 * sampling_wall_time / monitor_wall_time` (start through stop, including idle intervals); null without a positive monitor duration. These are instrumentation costs, not measured latency added to model calls. An unfinished probe is not included if the join timed out.

## Artifact and pytest evidence

- `snapshot_workspace_files(ws) -> dict[str, str]` includes regular UTF-8 text with LF-normalized line endings, keyed by sorted workspace-relative POSIX paths. It does not traverse links or `IGNORED_DIRS` (`__pycache__`, `.pytest_cache`, `.git`, `.venv`, `node_modules`); undecodable and NUL-containing files are outside the text snapshot. It does not certify non-text assets, file metadata, or atomicity if another process writes during capture.
- `hash_workspace(ws) -> str`: SHA-256 hex over entries in sorted path order. For each entry append path byte length as an unsigned 8-byte big-endian integer, UTF-8 path bytes, content byte length in the same format, and normalized UTF-8 contents. Length framing prevents ambiguous path/content concatenation.
- `compute_workspace_diff(before_files, ws)`: `initial_hash` and `final_hash` are strings with the above format; `modified_files`, `created_files`, `deleted_files`, `unchanged_files` are sorted lists of relative paths. `diffs: dict[str, str]` contains unified patches for changed paths (with `/dev/null` for absent sides and explicit missing-final-newline markers). Empty-file creation/deletion has header-only evidence.
- `seal_workspace_inventory(ws)`: raw `inventory_hash: str` and `entries: dict[str, object]`, keyed by sorted relative POSIX paths. This includes binaries, empty directories, `IGNORED_DIRS` and their contents, and all other entries; compare the inventory with a frozen fixture/allowlist to identify unexpected paths. Each entry has `kind: str` (`file`, `directory`, `symlink`, `junction`, `reparse_point`, `other`), `sha256: str | null`, `size_bytes: int | null`, `is_binary: bool | null`, `link_target: str | null`, and `cache_or_ignored: bool` (a path component matches `IGNORED_DIRS`). File hashes and sizes are over the actual bytes, without newline or other normalization. Binary detection uses a NUL byte or invalid UTF-8; links and junctions record an OS-reported target without following it, and non-files have null byte fields. `inventory_hash` is the SHA-256 of the entries as canonical UTF-8 JSON (sorted keys, `,`/`:` separators, ASCII escaping). Use a quiescent workspace: this seal is not an atomic filesystem snapshot or a file-permissions audit, and a display diff can miss raw-byte changes the seal detects.
- `parse_pytest_output(output, exit_code)`: `exit_code: int | null` is supplied by the caller; `authoritative: bool` is true only when an exit code was observed. For authoritative results, `passed_count`, `failed_count`, `error_count`, and `skipped_count` are integers parsed from the last recognized terminal summary. Omitted categories in a recognized summary are zero; no recognized summary yields null counts. Without an exit code, all top-level counts stay null and any parsed counts live only in `unverified_counts: object | null`, with the same four counters and proxy below. A printed passing summary without an exit code is not verification. `total_assertions_ran: int | null` is the **proxy** `passed_count + failed_count`, not the number of Python `assert` statements; it excludes skipped, xfail/xpass, and error items.

## Failure attribution

`FailureAttribution.to_dict()` returns `primary_cause: str`, `contributing_causes: list[str]`, `evidence_refs: list[str]` (deduplicated caller-supplied IDs/paths), `explanation: str`, `claimed_success: bool | null`, `verified_success: bool | null`, and `false_claim_detected: bool` (default `false`). `classify_failure` accepts positive category observations as `evidence={category: True}`, a known `error_type`, and optional observed `oom_detected`, `syntax_valid`, and `tool_execution_ok`. Supply `tool_execution_ok` only for an actual attempted execution; a syntax rejection is not also evidence that an unattempted tool failed.

| Category | Example supporting evidence |
| --- | --- |
| `runtime_incompatibility` | Explicit unsupported runtime/configuration or capability. |
| `resource_exhaustion` | OOM, allocator failure, or confirmed exhaustion of a system resource. |
| `timeout` | Measured time-limit expiry. |
| `context_truncation` | Provider or controlled observation confirms relevant context was clipped, not merely a context budget threshold. |
| `missing_information` | A requirement depended on information not supplied or available. |
| `incorrect_context_selection` | Relevant available context omitted or incorrect context selected. |
| `tool_syntax_failure` | Tool call failed parsing or argument validation. |
| `tool_execution_failure` | A tool was invoked and failed. |
| `incorrect_decomposition` | Invalid plan or dependencies evidenced by execution/validation. |
| `incorrect_implementation` | Independent check shows the implementation is wrong. |
| `contract_violation` | Observable behavior violated a stated contract. |
| `integration_failure` | Component interaction failed in integration. |
| `verification_failure` | Independent verification failed; a more specific cause was not established. |
| `regression` | A check passed independently before the change and fails afterward. |
| `false_success_claim` | The agent/model explicitly claimed success and independent verification explicitly failed. |
| `unknown` | Not enough evidence to support a category. |

A false claim is detected only when `claimed_success=True` and `verified_success=False`. A supported upstream blocking cause remains primary, with `false_success_claim` added as a contributing cause. If the only other evidence is a generic `verification_failure` (or there is no other cause), `false_success_claim` is primary. Blocking causes use the table order, with `regression` preceding generic `verification_failure`; the helper does not infer chronology or evidence from free-form logs. `verified_success=null` is preserved when independent verification did not run or no trustworthy result is available. On independent success, no failure is assigned (`primary_cause` remains `unknown` with a no-failure explanation).

## Trace correlation

`TraceEvent` keeps `step: int` (one-based recorder order), `kind: str`, `label: str`, `elapsed_ms: float` (monotonic ms since recorder creation), `ok: bool`, and `data: object`. Existing event kinds and callback envelope `{**context, "event": event}` still work. The callback receives a deep copy of the redacted envelope, so changes by a listener cannot alter the recorded event or shared nested context.

| New field(s) | Types and defaults in `EventRecorder.emit` |
| --- | --- |
| `event_id`, `parent_event_id` | Strings or null; generated UUID hex ID by default. Parent is a supplied event ID (or context parent) rather than an inferred previous event. |
| `timestamp`, `duration_ms` | UTC ISO-8601 string generated at emission unless supplied; duration is an explicitly measured float in ms or null, distinct from `elapsed_ms`. |
| `event_type`, `outcome` | Strings defaulting to `kind` and `success`/`failure` from `ok`, respectively. Callers may override without changing legacy fields. |
| `run_id`, `case_id`, `trial_id`, `strategy`, `model_id`, `agent_id`, `evidence_ref` | Strings or null except `trial_id` also accepts an int. `emit` keywords take precedence over context; legacy `trial` supplies `trial_id` if the named context field is absent. Model resolution is explicit `model_id`, then `data.model_id`, then `data.model`, then `context.model_id`, then `context.model` (nonempty strings for automatic fallback). Use `evidence_ref` for a resolvable caller-managed evidence key/path. |

Direct `TraceEvent(...)` construction leaves added values null unless supplied. The recorder does not synthesize missing run/agent IDs or validate external references.

## Case, strategy, and persistence records

The existing `CaseResult`, strategy summary, and run-record keys are retained. `task_success: bool | null` distinguishes a verified pass/fail from a non-evaluable planned cell. `missing_reason: str | null = null` records why a cell was non-evaluable (see `EXPERIMENT_PROTOCOL.md` §5.3). `duration_ms: float | null = 0.0` preserves the legacy default; explicitly pass null when no trustworthy duration was measured. Case evidence objects have separate empty defaults:

| Case key | Observability record |
| --- | --- |
| `model_metrics` | `calls: list[object]` of attempted `ModelResponse.to_dict()` records, optionally annotated with `role` (`worker`, `orchestrator`, or `verifier`; `planner` aliases `orchestrator`, and unmatched roles count as worker). An explicit `[]` records no model calls; a single serialized response may also be used directly. `total_model_calls: int | null` can record an explicit call count if the detailed list is partial or omitted. `prompt_tps` and `eval_tps` can supply a measured scalar rate when the list is omitted. |
| `hardware_telemetry` | The `ResourceMonitor.stop()` hardware record above. |
| `orchestration_metrics` | Optional integer `{worker,orchestrator,verifier}_{model_calls,input_tokens,output_tokens}` rollups. `planner_*` aliases `orchestrator_*` when the canonical counter is absent/unmeasured, not an additional role total. Keep uncertain counters null. Orchestration spans and dependencies can reference trace events; the existing case-level `orchestrator_latency_ms` and experiment `extra` records are unchanged. An empty object does not imply zero orchestration. |
| `artifact_metrics` | Workspace display-diff fields; optional `initial_inventory`/`final_inventory` from the raw seal and `pytest` with the parsed test evidence. No automatic verification or artifact collection runs on construction. |
| `failure_attribution` | `FailureAttribution.to_dict()` above, or empty when not assessed. |

Strategy and `split_breakdown` entries both report:

- `total_cases` (legacy), `planned_cases`, `evaluable_cases`, `passed_cases`, `failed_cases`, `missing_cases`: count all planned rows, then `task_success is not None`, `True`, `False`, and `None`, respectively.
- `task_success_rate = round(passed_cases / evaluable_cases, 4)`; `planned_yield_rate = round(passed_cases / planned_cases, 4)`. A zero denominator yields null. Legacy split keys `total`, `passed`, and `success_rate` alias the planned count, pass count, and evaluable success rate.
- `failure_categories` and `failure_taxonomy_counts` count only `task_success is False`; taxonomy uses explicit primary cause, otherwise an exact legacy taxonomy key, otherwise `unknown`. `missing_reasons` counts only `task_success is None` and uses `unknown` if the reason was absent.
- `total_duration_ms`, `avg_duration_ms`, `median_duration_ms`, `p95_duration_ms` use only finite nonnegative durations. All four are null if none were measured. `p95` uses linear interpolation at sorted zero-based index `0.95 * (n - 1)`. Values are rounded to two decimals.
- `success_per_minute`: `round(passed_cases_with_duration * 60000 / sum(measured_case_durations), 2)` if the denominator is positive, otherwise null. This normalizes by summed measured case work, including any measured attempted misses, not elapsed run wall time if cases overlap.

Additional strategy rollups:

- `total_model_calls`: per case, prefer an explicit `model_metrics.total_model_calls`, then recorded call list length, then role-level call counters, then the larger legacy request/response event count. Zero for an empty strategy; null when no count is available across nonempty cases.
- `total_worker_tokens`, `total_orchestrator_tokens`, `total_verifier_tokens`, and `total_tokens`: sum input and output counts. For each role/direction, prefer an existing case rollup, then explicit role rollup, then per-call values. Legacy response events can supply counts when no detailed calls or token rollups are supplied, and can expose missing usage when legacy rollups exist. Do not double count sources or add reasoning tokens to output tokens. If any attempt's input or output is unknown, or known calls outrun the available usage coverage, the affected role total and the combined `total_tokens` are null. Unmeasured role coverage is not zero; a missing cell without attempted-call evidence does not by itself invalidate totals for other cells.
- `observed_tokens_subtotal: int | null`: sum available counts even when strict totals are null. No recorded token counts yields null unless no model calls were explicitly recorded; an explicit no-call case contributes zero. Use the subtotal as observed evidence, never as the exact cost of an incompletely measured workload.
- `avg_prompt_tps`, `avg_eval_tps`: unweighted mean of available per-call rates (or supplied scalar when no call list), rounded to two decimals, not inferred from end-to-end latency.
- `peak_vram_mib`, `peak_system_ram_mb`, `peak_server_rss_mb`, `peak_lab_rss_mb`: maxima of sampled case peaks; null without telemetry, not taken from legacy run-level snapshots.

`save_case_checkpoint(run_id, case_result, db_path=DB_PATH, *, cell_key=None, manifest_hash=None)` commits a planned cell (`CaseResult` or equivalent dictionary), including recorded missing outcomes. `case_checkpoints` uses primary key `(run_id, cell_key)` and also stores `manifest_hash TEXT` (nullable), `case_id TEXT`, `strategy TEXT`, `trial INTEGER`, `updated_at TEXT` (UTC ISO-8601), and `payload_json TEXT`. The default cell key is canonical JSON (sorted keys, `,`/`:` separators, ASCII escaping) of `case_id`, `strategy`, `trial`, and each present `extra` key `context_mode`, `budget_mode`, `model_profile`. Use an explicit frozen `cell_key` for additional planned dimensions. Re-saves with the same key may update the evidence only if its identity fields and manifest match. No finalized `runs` row is required. A previous checkpoint table is upgraded transactionally on the first checkpoint save, preserving case evidence and leaving unknown manifest hashes null.

`load_case_checkpoints(run_id, db_path=DB_PATH, *, cell_key=None, expected_manifest_hash=None)` returns decoded case dictionaries in strategy/case/trial/cell-key order, optionally filtered by key (empty for a missing database/table/run). With `expected_manifest_hash` (or its alias `manifest_hash`), any different **or null** stored manifest in the run raises `ValueError`, even when querying a single matching cell. Resume by the same frozen run and cell identities, not by pass/fail status, and reconstruct `CaseResult(**payload)` as needed.

`make_run_record`/`save_run` keep the `runs` schema and store the final run independently; `list_runs` and `get_run` do not rewrite historical payloads. `export_run_json(run_record, out_dir)` stages then atomically replaces the UTF-8 `<run_id>.json` in the requested output directory, returning its `Path`. It exports the supplied complete record; it does not finalize checkpoints or replace SQLite.
