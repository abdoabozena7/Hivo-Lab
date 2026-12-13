# Hivo Lab — Mandatory TODO List

Every task follows: **Understand → Simplify → Implement → Test → Visualize → Verify → Document**.
No task is marked `DONE` until real execution evidence passes its acceptance criteria.

---

## Gate 0 — Research and Scope
- **Problem**: Need verified understanding of reference repositories, licensing constraints, minimal architecture, and experimental scope before writing code.
- **Intended Result**: Verified source-code study of all 6 reference repos + `mini_hivo`, documented in `RESEARCH.md`, minimal architecture in `README.md`, and structured `TODO.md`.
- **Smallest Necessary Implementation**: Inspect source files and commit SHAs of all 7 repos via GitHub API; write `RESEARCH.md`, `README.md`, `TODO.md`, `.gitignore`, `requirements.txt`.
- **Acceptance Criteria**:
  1. Every reference repo exists and has verified commit SHA, inspected source files, core mechanism, and license recorded.
  2. Minimal directory layout and technology choices are documented without premature abstractions.
  3. Local environment capabilities (Python, Node, Ollama models, GPU) are verified.
- **Verification Evidence**:
  - Verified all 7 GitHub repos & HEAD SHAs (`mini_hivo@b0200d0a`, `little-coder@89d4fa0a`, `localcoding@788bade4`, `forge@6a6f728d`, `oh-my-pi@fdd74723`, `aider@5dc9490b`, `mini-swe-agent@04d809ce`).
  - Verified local runtime: Python 3.13.7, Node v22.18.0, RTX 3060 (6144 MiB), Ollama running on `127.0.0.1:11434` with `qwen2.5-coder:1.5b`, `3b`, `7b`, `qwen3.5:2b-q4_K_M`, `gemma4:e4b`.
- **Status**: `DONE` (PASS)

---

## Gate 1 — Real Model Connection
- **Problem**: Experiments need a minimal, transparent interface to real local Ollama models and OpenAI-compatible endpoints without hidden SDK magic.
- **Intended Result**: `core/models.py` sends real chat requests, returns raw request/response payloads, token usage, latency, and clean error objects on network/HTTP/timeout/invalid-model failures.
- **Smallest Necessary Implementation**: Dataclasses `ModelConfig`, `ModelResponse` and function `call_model(...)` using Python stdlib `urllib.request` supporting Ollama (`/api/chat`) and OpenAI-compatible (`/v1/chat/completions`) plus `list_ollama_models()`.
- **Acceptance Criteria**:
  1. Real request to local Ollama (`qwen2.5-coder:1.5b`) returns non-empty response with measured latency and token counts.
  2. Raw request and raw response JSON are captured verbatim.
  3. Error handling verified against invalid model name, unreachable port, and malformed endpoint.
  4. OpenAI-compatible path verified against Ollama's `/v1/chat/completions` endpoint.
- **Verification Evidence**:
  - `pytest tests/test_models.py -v` — 6 passed in 41.82s against real local Ollama (`qwen2.5-coder:1.5b`).
  - Verified `/api/tags`, `/api/chat` (tokens + latency + raw payloads), `/v1/chat/completions`, HTTP 404 invalid model, unreachable port connection error, and unsupported provider error.
  - Discovered real cold-load timeout when Ollama defaults to 32K context; added explicit `num_ctx=4096` to `ModelConfig`.
- **Status**: `DONE` (PASS)

---

## Gate 2 — Real Tool Execution
- **Problem**: Agents need deterministic, safe, observable file and test tools restricted to an isolated experimental workspace.
- **Intended Result**: `core/tools.py` implements `list_files`, `read_file`, `edit_file`, and `run_tests` with strict path sandboxing, argument validation, bounded command timeouts, and explicit execution evidence.
- **Smallest Necessary Implementation**: Pure functions + `ToolResult` dataclass + `execute_tool(workspace, name, arguments)` dispatcher.
- **Acceptance Criteria**:
  1. All 4 tools execute against isolated temporary workspaces and produce verifiable filesystem/test outcomes.
  2. Path traversal (`../`), missing files, ambiguous edits, missing required args, unknown tools, and command timeouts fail cleanly with structured error codes.
  3. Unit and integration tests pass via `pytest`.
- **Verification Evidence**:
  - `pytest tests/test_tools.py -v` — 4 passed in 2.12s against isolated temp fixtures.
  - Verified real file listing, line-range reading, unique exact-match editing with diff evidence + on-disk check, pytest execution before/after fix, path traversal blocking, ambiguous/missing edit errors, unknown/disallowed tool errors, and `run_tests` subprocess timeout enforcement.
- **Status**: `DONE` (PASS)

---

## Gate 3 — First Complete Experiment (Experiment 1: Small Model Tool Calling)
- **Problem**: Small local models often fail tool calling due to syntax errors, schema violations, or selecting the wrong tool/arguments.
- **Intended Result**: Controlled comparison of Strategy A (Native tool calling), Strategy B (Structured JSON Schema via Ollama `format`), and Strategy C (Simplified text protocol with brace-balanced extraction) across 10 deterministic tasks (dev + held-out split) on the exact same model, tools, workspace, and budget.
- **Smallest Necessary Implementation**: `core/runner.py`, `core/metrics.py` (SQLite persistence + RAM/VRAM snapshot), and `experiments/tool_calling/` (10 deterministic tasks, 3 strategies, independent syntax + semantic validator).
- **Acceptance Criteria**:
  1. Syntax validity is scored separately from semantic correctness and actual tool-execution success.
  2. Baseline (A) and alternatives (B, C) execute against a real local Ollama model (`qwen2.5-coder:1.5b`).
  3. Genuine comparison results are persisted to SQLite/JSON with measured tokens, latency, retries, RAM/VRAM, and failure categories.
  4. Reproducibility verified (temperature=0, repeated trial check).
- **Verification Evidence**:
  - `pytest tests/test_exp1_tool_calling.py -v` — 3 passed in 11.38s (including real Ollama 3-strategy smoke test).
  - Full 10-case comparison (`run_id=29b20da058ac`, `qwen2.5-coder:1.5b`, 6 dev + 4 held-out):
    - `native`: 0/10 (0%) task success, 0% validity, 10 retries, 9,490 in / 588 out tokens, avg 386.2 ms (model emitted text JSON instead of Ollama `tool_calls`).
    - `structured_json`: 10/10 (100%) task success, 100% validity, 0 retries, 1,882 in / 248 out tokens, avg 288.1 ms.
    - `simplified_protocol`: 10/10 (100%) task success, 100% validity, 0 retries, 2,162 in / 173 out tokens, avg 230.1 ms.
  - Reproducibility verified across 2 trials (`run_id=290b5deb99e9`): exact identical scores (0/20, 20/20, 20/20) and exact 2x token counts.
- **Status**: `DONE` (PASS)

---

## Gate 4 — Functional Visual Playground
- **Problem**: Raw JSON logs make it hard to inspect execution traces, compare strategies, and spot failure modes.
- **Intended Result**: Thin FastAPI `server.py` + clean, mobile-responsive React UI (`ui/`) connected to real Experiment 1 execution with SSE live events, inspectable flow nodes, and verified side-by-side comparison charts.
- **Smallest Necessary Implementation**: `server.py` (REST + SSE + run cancellation) and minimal Vite+React TypeScript app (`Home`, `Configure & Run`, `Live Flow Inspector`, `Comparison View`).
- **Acceptance Criteria**:
  1. Every UI control connects to real backend functionality (run single test, run comparison, cancel active run, inspect past runs).
  2. Live execution flow displays real observable events (`Input -> Model request -> Model response -> Tool call -> Actual execution -> Independent validation -> Result`).
  3. Clicking any node inspects prompt, raw response, parsed call, tool output, diff, timing, validation evidence, and errors.
  4. Comparison view displays verified success rate, latency, tokens, resource usage, failure categories, and per-test matrix.
  5. Verified live in browser at desktop and mobile viewport sizes.
- **Verification Evidence**:
  - `cd ui && npm run build` — clean TypeScript + Vite production build (53.12 kB gzip JS, 2.39 kB gzip CSS).
  - `pytest tests/test_server.py -v` — 2 passed in 6.02s over real HTTP + SSE against local Ollama.
  - Verified live in integrated browser at `http://127.0.0.1:8765`: Home cards, Comparison View charts & matrix (`run_id=290b5deb99e9`), Flow Visualizer + File Diff inspector (`tc_05_edit_bug`), live single-test execution through UI (`run_id=85e4d385022b`), desktop (1280x800, overflow=false) and mobile (390x844, overflow=false).
- **Status**: `DONE` (PASS)

---

## Gate 5a — Experiment 2: Asymmetric Task Delegation
- **Problem**: Small local models struggle with multi-file coding tasks requiring coordinated changes across modules.
- **Intended Result**: Controlled comparison of Strategy A (Direct small worker), Strategy B (Symmetric decomposition by small model), and Strategy C (Asymmetric orchestrator `qwen2.5-coder:7b` -> worker `qwen2.5-coder:1.5b`) on controlled multi-file Python tasks with separate orchestrator vs worker accounting and visual task-tree UI.
- **Smallest Necessary Implementation**: `experiments/decomposition/` (controlled multi-file tasks with independent pytest validators, 3 strategies, failure/escalation tracking) + UI task-tree DAG view.
- **Acceptance Criteria**:
  1. All 3 strategies run on identical multi-file workspaces and independent test suites using real Ollama models.
  2. Orchestrator tokens and latency are recorded separately from worker tokens and latency.
  3. UI renders the task tree with dependencies, assigned model, inputs/outputs, modified files, validation results, and escalation events.
- **Verification Evidence**:
  - `pytest tests/test_exp2_decomposition.py -v` — 2 passed in 55.54s against real Ollama (`qwen2.5-coder:1.5b` + `qwen2.5-coder:7b`).
  - Full 6-case multi-file comparison (`run_id=fb92203a226e`, 4 dev + 2 held-out):
    - `direct_small` (`1.5b`): 2/6 (33.3% — 2/4 dev, 0/2 held-out), 4,052 in / 2,163 out worker tokens, avg 3,258 ms.
    - `symmetric_decomposition` (`1.5b -> 1.5b`): 0/6 (0%), 8,644 in / 3,545 out worker tokens, avg 5,283 ms (self-decomposition degraded quality and doubled tokens).
    - `asymmetric_delegation` (`7b -> 1.5b`): 2/6 (33.3% — 1/4 dev, 1/2 held-out; solved 3-file `dec_04_inventory_order` & held-out `dec_05_config_loader` that `direct_small` failed), 5,114 in / 1,682 out worker tokens + 4,327 in / 2,125 out orchestrator tokens (211.4 s orchestrator latency due to 7B/1.5B VRAM swaps on 6 GB GPU).
  - Orchestrator metrics recorded separately; Task Tree DAG wired into `FlowVisualizer.tsx`.
- **Status**: `DONE` (PASS)

---

## Gate 5b — Experiment 3: Reliable Code Editing
- **Problem**: Small models frequently fail to apply clean code edits due to whitespace drift, ambiguous anchors, line-number errors, or malformed diffs.
- **Intended Result**: Controlled comparison of Strategy A (Search-and-Replace), Strategy B (Unified Diff), and Strategy C (Hashline editing `LINE:HASH|content`) on identical source files, modification objectives, model, and independent filesystem/test verification.
- **Smallest Necessary Implementation**: `experiments/code_editing/` (deterministic editing benchmark tasks covering single-line, multi-line, repeated-pattern, and indentation-sensitive edits + 3 edit formats + strict independent verifier checking intended file, modified lines, unrelated lines untouched, syntax validity, and behavior tests) + UI integration.
- **Acceptance Criteria**:
  1. Independent verifier checks all 5 required criteria (intended file, correct lines, unrelated content untouched, valid Python syntax, passing behavior tests).
  2. All 3 strategies run against a real Ollama model with genuine recorded comparison results.
  3. UI displays file diffs, per-check verification breakdown, and side-by-side comparison.
- **Verification Evidence**:
  - `pytest tests/test_exp3_code_editing.py -v` — 2 passed in 27.54s (unit failure-mode tests + real Ollama smoke test).
  - Full 8-case × 2-trial comparison on `qwen2.5-coder:1.5b` (`run_id=e4457a4de254`, 5 dev + 3 held-out):
    - `search_replace`: 10/16 (62.5% — 60% dev, 66.7% held-out), 4,704 in / 1,948 out tokens, avg 1,590 ms, all 6 failures clean `not_found` (zero syntax corruptions).
    - `unified_diff`: 0/16 (0%), 10,637 in / 5,510 out tokens, avg 2,749 ms (`context_mismatch: 9`, `parse_error: 5`, `failed_correct_lines_modified: 2`).
    - `hashline`: 2/16 (12.5%), 75% apply rate & lowest output tokens (1,070), but 6/16 failed `syntax_valid` because 1.5B dropped/corrupted Python indentation when not echoing original lines.
  - Cross-model verification on `qwen2.5-coder:3b` (`run_id=5e8cef7f74e5`): `search_replace` 8/8 (100%), `hashline` 3/8 (37.5%, 66.7% held-out), `unified_diff` 0/8 (0%).
  - Verified all 3 experiment cards, Experiment 2 Task Tree DAG, and Experiment 3 results live in browser UI.
- **Status**: `DONE` (PASS)

---

## Gate 6 — Final Audit & Mini Hivo Transfer Report
- **Problem**: Experimental codebases accumulate dead code, duplication, or unnecessary complexity over iterations.
- **Intended Result**: Audited, simplified codebase with all tests green and a grounded `TRANSFER_REPORT.md` classifying each technique for Mini Hivo.
- **Smallest Necessary Implementation**: Audit every file, remove dead code/unused dependencies, re-run full test suite and UI build, write `TRANSFER_REPORT.md` strictly from measured experimental evidence.
- **Acceptance Criteria**:
  1. Zero unused dependencies, zero unverified functionality, minimal clean code.
  2. Full `pytest` suite and `ui` production build pass after simplification.
  3. `TRANSFER_REPORT.md` classifies every technique with real baseline vs experimental numbers, trade-offs, failure cases, and integration requirements.
- **Verification Evidence**:
  - AST audit confirmed zero unused imports across all 24 Python files; only 4 minimal Python deps (`fastapi`, `uvicorn`, `pytest`, `psutil`) and minimal React/Vite UI deps.
  - Simplified code: removed speculative `try/except ImportError` blocks in `server.py`, deduplicated workspace file materialization into `core/tools.py::materialize_files` (shared across all 3 experiments), removed unused test fixture/TS prop.
  - Re-ran full `pytest -v` after simplification: **19 passed in 156.84s** (including real Ollama tests across all 3 experiments and live HTTP/SSE API).
  - Re-ran `cd ui && npm run build`: clean TypeScript + Vite build (53.12 kB gzip JS, 2.39 kB gzip CSS).
  - Wrote `TRANSFER_REPORT.md` grounded strictly in persisted SQLite experimental runs (`290b5deb99e9`, `fb92203a226e`, `e4457a4de254`, `5e8cef7f74e5`).
- **Status**: `DONE` (PASS)

---

# Phase II Research Extension — Model Capability Floor & Observable Execution

## Gate 7 (Phase 0) — System & Baseline Audit
- **Problem**: Before extending Hivo Lab to study the model capability floor across 7B–32B+ models, we must verify existing functionality, baseline environment, persisted runs, and current observability gaps.
- **Intended Result**: Full audit of current codebase, verified baseline test run, recorded Git SHA and hardware profile, and adaptive multi-agent dependency graph.
- **Smallest Necessary Implementation**: Read-only audit of all `core/`, `experiments/`, `server.py`, `ui/`, and `results/hivo_lab.db`; execute `pytest -v` unmodified.
- **Acceptance Criteria**:
  1. Initial Git commit SHA and working tree status recorded.
  2. All existing tests pass without modification.
  3. Reusability, current readings, missing readings, and supported vs unverified claims documented.
- **Verification Evidence**:
  - Initial Git commit: `57eea30afe782632c34d4304d93f0289982105ee` (clean working tree).
  - Baseline test suite: `.\.venv\Scripts\python.exe -m pytest -v` -> **19 passed in 152.40s**.
  - Verified hardware & runtime: Windows 11 Pro (`10.0.26300`), AMD Ryzen 7 6800H (8 physical / 16 logical cores), 15.25 GB physical RAM (~4.73–5.0 GB free physical, 35.5 GB virtual commit limit), NVIDIA GeForce RTX 3060 Laptop GPU (`6144 MiB` VRAM, Driver `617.14`, CUDA `13.4`, 138W cap), Disk `C:` 57.78 GB free / `D:` 95.94 GB free, Python `3.13.7`, Ollama `0.40.22` + `llama-server.exe`.
  - Preserved 9 existing SQLite runs in `results/hivo_lab.db` (`29b20da058ac`, `290b5deb99e9`, `b8a4627312c8`, `85e4d385022b`, `fb92203a226e`, `e4457a4de254`, `5e8cef7f74e5`, `aca32322a974`, `b2f339791571`).
  - **What works & is reused**: `core/models.py` HTTP client, `core/tools.py` sandboxed workspace tools, `core/runner.py` event emitter, `core/metrics.py` SQLite persistence, Experiments 1–3, `server.py` SSE API, and `ui/` React playground.
  - **Missing readings identified**: Provider timing breakdown (`load_duration`, `prompt_eval_duration`, `eval_duration`, TTFT, prompt/eval tok/s, stop reason, context occupancy/truncation, reasoning output), periodic hardware time-series separating Hivo Lab PID vs inference server PID vs whole-system + GPU util/temp/power + `/api/ps` GPU/CPU residency, workspace SHA-256 hashes, 16-category evidence-backed failure attribution, trace correlation IDs, and hidden-test workspace isolation for multi-step coding benchmarks.
- **Status**: `DONE` (PASS)

---

## Gate 8 (Phase 1 & Protocol) — Research Methodology & Protocol Freeze
- **Problem**: Scaling comparisons across model families and orchestration strategies are easily confounded by context leakage, unequal token/time budgets, or post-hoc threshold tuning.
- **Intended Result**: Frozen `EXPERIMENT_PROTOCOL.md` defining RQ1–RQ7 hypotheses, confounding controls, counterfactual capability floor design, qualification thresholds, and the 30-task controlled coding benchmark protocol.
- **Verification Evidence**:
  - Wrote and froze `EXPERIMENT_PROTOCOL.md` (v1.0) prior to benchmark implementation and held-out runs.
  - Audited independently in Gate Audit #1 (`agent_f_gate1_audit`) and aligned RQ1–RQ7 1-to-1 with all 7 mission questions, profile-pinned runtime adapters, hidden-test isolation, Equal-Budget vs Practical accounting, and `task_success: null` missing-cell policy.
- **Status**: `DONE` (PASS)

---

## Gate 9 (Phase 1 & Phase 2) — Model Ladder & Runtime/Hardware Qualification
- **Problem**: Running 7B, 14B, 20B MoE, and 32B models on a 6 GB VRAM / 15.25 GB RAM machine requires empirical measurement of Ollama, `llama.cpp` controlled offloading, and AirLLM layer-streaming viability.
- **Intended Result**: `core/runtime.py`, `tests/test_runtime.py`, `results/runtime_qualification.json`, and `HARDWARE_REQUIREMENTS.md` with real cold/warm inference, multi-turn tool smoke tests, memory residency, and compatibility evidence.
- **Verification Evidence**:
  - Pulled and profiled `qwen2.5-coder:14b` (9.0 GB) and `gpt-oss:20b` (13 GB MXFP4 MoE) alongside `qwen2.5-coder:7b` (4.7 GB), `3b`, and `1.5b` while preserving `C:` free disk above 20 GiB (`37.6 GiB` remaining).
  - Measured Ollama vs standalone `llama-server.exe` offload sweeps: `7b` doubled from 33 tok/s (default) to **65–66 tok/s** (`num_gpu=99` / `-ngl 99`; 6 paired warm probes median ratio `1.0305`); `14b` reached **8.3–8.4 tok/s** (`-ngl 30`) and **7.7 tok/s** (`num_gpu=30`) while `-ngl 99` spilled 3.3 GiB into WDDM shared memory (`4.06 tok/s`); `gpt-oss:20b` MoE achieved **16–20 tok/s** on Ollama and **24.6 tok/s** on `llama-server --n-cpu-moe 17 -lm mmap` (3× faster than dense 14B!).
  - Tested `AirLLM 4.0.1` empirically: 4.16 s/token (0.24 tok/s) on 0.5B CPU due to per-token disk layer restreaming, incompatible with GGUF and failing `gpt-oss` MXFP4 with missing `triton` on Windows.
  - `.\.venv\Scripts\python.exe -m pytest tests/test_runtime.py -v` -> **52 passed**.
- **Status**: `DONE` (PASS)

---

## Gate 10 (Phase 5) — Full Execution Observability & Trace Schema
- **Problem**: Existing runs only capture end-to-end wall latency and before/after RAM/VRAM snapshots, making causal failure attribution and hardware bottleneck diagnosis incomplete.
- **Intended Result**: `TRACE_SCHEMA.md`, `core/observability.py`, backward-compatible instrumentation in `core/models.py`, `core/metrics.py`, `core/runner.py`, and `tests/test_observability.py`.
- **Verification Evidence**:
  - Implemented provider timing/streaming TTFT/thinking/context-occupancy extraction, whole-call monotonic deadlines, `ResourceMonitor` separating Lab PID vs `ollama`/`llama-server` PIDs vs host + GPU power/energy/VRAM + `/api/ps` residency, `seal_workspace_inventory` + `compute_workspace_diff`, 16-category `classify_failure`, secret redaction, and `cell_key`/`manifest_hash`-checked SQLite case checkpoints.
  - Combined Gate Audit #1 regression suite: `.\.venv\Scripts\python.exe -m pytest tests/test_observability.py tests/test_runtime.py tests/test_tools.py -v` -> **112 passed in 65.02s**; all 9 historical SQLite runs verified intact.
- **Status**: `DONE` (PASS)

---

## Gate 11 (Phase 3 & Phase 4) — Capability Qualification Suite & 30-Task Coding Benchmark
- **Problem**: Need an elementary capability floor suite (10 capabilities × counterfactual context modes) and a frozen 30-task repository-level software engineering benchmark (10 atomic, 10 multi-file, 10 integration/testing) comparing `single_agent` vs `hivo_orchestrated` fairly without hidden-test leakage.
- **Intended Result**: `experiments/qualification/`, `experiments/coding_benchmark/`, SHA-256 frozen `manifest.json` files, resumable runner, `server.py` endpoints, and deterministic tests.
- **Verification Evidence**:
  - Implemented 21 qualification fixtures (`Q01-D1..Q10-H1` + diagnostic `Q09-X1`) with frozen `experiments/qualification/manifest.json` and 30 repository-level coding tasks (`CB-A01..CB-I10`) with frozen `experiments/coding_benchmark/manifest.json`.
  - Implemented strict sealed clean-copy hidden-test isolation, shared token/deadline budget enforcement, checkpoint resume, and 4 new API endpoints (`/api/capability-matrix`, `/api/orchestration-comparison`, `/api/failures`, `/api/runtime-qualification`).
  - `.\.venv\Scripts\python.exe -m pytest tests/test_qualification.py tests/test_coding_benchmark.py -v` -> **68 passed in 94.57s** (100% of unmodified fixtures fail and 100% of canonical gold solutions pass).
- **Status**: `DONE` (PASS)

---

## Gate 12 (Phase 6) — Hivo Lab UI Extension (Views A–F)
- **Problem**: Researchers need interactive visual inspection of the Capability Matrix, Model vs Orchestration comparison, Execution Trace timeline, Hardware Monitor time-series, Failure Explorer, and Deployment Requirements without breaking existing UI views.
- **Intended Result**: Extended React UI in `ui/src/` with Views A–F backed by real API data, clean production build, and verified desktop + mobile usability.
- **Verification Evidence**:
  - Implemented Views A–F (`CapabilityMatrixView`, `OrchestrationComparisonView`, enhanced `FlowVisualizer` timeline & causal trace inspector, `HardwareMonitorView` SVG time-series, `FailureExplorerView` side-by-side diff/run comparator, and `DeploymentRequirementsView` separating `MEASURED` vs `UNVALIDATED` vs `NULL`).
  - `cd ui && npm run build` passed with 0 errors and 0 warnings; verified across widths 390px, 768px, 1280px, and 1920px with zero horizontal overflow and preserved rendering of all 9 historical runs.
- **Status**: `DONE` (PASS)

---

## Gate 13 (Phase 8) — Progressive Real Model Experiments
- **Problem**: All conclusions must rest on real local model executions persisted in SQLite and JSON, not mocks or assumptions.
- **Intended Result**: Executed capability qualification profiles, paired `single_agent` vs `hivo_orchestrated` benchmark runs across qualified models, secondary ablations, and repeated trials persisted in `results/`.
- **Status**: `IN_PROGRESS`

---

## Gate 14 (Phase 7 & Deliverables) — Independent Scientific Audit & Final Reports
- **Problem**: Experimental claims require independent verification of workspaces, patches, hidden-test isolation, budgets, UI accuracy, and clean-workspace reproducibility.
- **Intended Result**: `INDEPENDENT_AUDIT_REPORT.md`, `MODEL_CAPABILITY_REPORT.md`, finalized `HARDWARE_REQUIREMENTS.md`, `TRANSFER_REPORT.md`, `TODO.md`, and green full regression suite.
- **Status**: `PENDING`

