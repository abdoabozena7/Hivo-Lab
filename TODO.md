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

## Gate 13 (Phase 8) — Progressive Real Model Experiments & Dynamic Sequential Placement
- **Problem**: All conclusions must rest on real local model executions persisted in SQLite and JSON, not mocks or assumptions, and users must be able to run any installed Ollama model sequentially without manual memory tuning or RAM crashes.
- **Intended Result**: Hardware-agnostic sequential placement & run-time planner (`core/runtime.py::plan_model_execution`, `SequentialOllamaCoordinator`, `GET /api/execution-plan`, live UI forecast) plus executed capability qualification profiles, paired `single_agent` vs `hivo_orchestrated` 30-task benchmark runs, secondary 5-way ablations, and repeated trials persisted in `results/`.
- **Verification Evidence**:
  - Persisted **34 complete runs** in `results/hivo_lab.db` and **34 matching JSON exports** in `results/runs/*.json` (`1,007+` total case cells).
  - Phase 3 Capability Floor (`manifest_hash=a7d93ea7...`): `1.5b` **0/20 (0%)** (`e5c374ad13b3`), `3b` **2/20 (10%)** (`c67a3d1fd4e9`), `7b` **7/20 (35%)** (`7ae1f0373825`, 2-trial `cf72508ea05c`), `14b` **8/20 (40%; 54.5% held-out with `explicit_contract`)** (`88d3fc250e1b`, `8558886fca5f`, `6aa34e65b52d`), `gpt-oss:20b` (`think=low`) **13/20 (65%)** (`1d06ee350cb1`, `e5f3a542f689`), `gpt-oss:20b` (`think=high`, `use_mmap=True`) **5/20 (25%)** (`42113d8887d0`, `2177526d8f14`, `8e3d1c567795`), plus `32b` (`3c4db85b0a5f`) and `devstral:24b` (`89f4992d86d1`) recorded honestly as `null`.
  - Phase 4 Controlled 30-Task Benchmark (`manifest_hash=883125b2...`): `7b` (`658992ec3d98`: `single_agent` **8/30 = 26.7%** vs `hivo_orchestrated` **1/30 = 3.3%**; 5-way ablation `7e202f747060`; practical 2-trial `ffeb9a4953b3`), `14b` (`a5bf8ce76992`: `single_agent` **10/27 = 37.0%** vs `hivo_orchestrated` **5/27 = 18.5%** with 2 rescues `CB-A07`, `CB-A10`; 2-trial `e716066d11b5`), `gpt-oss:20b` auto-planned (`a4150b1cc40d`: `single_agent` **15/25 = 60.0%, 55.6% held-out** vs `hivo_orchestrated` **6/23 = 26.1%** with 4 rescues `CB-A02`, `CB-I02`, `CB-I10`, `CB-M07`), `32b` (`72f7fec313f6`: `null`).
- **Status**: `DONE` (PASS)

---

## Gate 14 (Phase 7 & Deliverables) — Independent Scientific Audit & Final Reports
- **Problem**: Experimental claims require independent verification of workspaces, patches, hidden-test isolation, budgets, UI accuracy, and clean-workspace reproducibility.
- **Intended Result**: `INDEPENDENT_AUDIT_REPORT.md`, `MODEL_CAPABILITY_REPORT.md`, finalized `HARDWARE_REQUIREMENTS.md`, `TRANSFER_REPORT.md`, `EXPERIMENT_PROTOCOL.md`, `TRACE_SCHEMA.md`, `TODO.md`, and green full regression suite.
- **Verification Evidence**:
  - Independent Auditor (`agent_f_final_audit`) audited all SQLite runs, verified zero private `test_hidden.py` leaks across 1,528 model calls, verified desktop (`1280×800`) & mobile (`390×844`) Playwright Edge browser journeys across all views, reproduced **7/7** real local model verdicts from clean temporary workspaces (`persist=False`), verified remediations, and recorded **Final Phase 7 Sign-Off** in `INDEPENDENT_AUDIT_REPORT.md`.
  - Full repository regression suite: **198 passed, 0 failed** (`pytest -v`), and clean frontend production build (`cd ui && npm run build`, 0 errors, 0 warnings).
- **Status**: `DONE` (PASS)

---

# Phase III Research Extension — Experiment 6: Dynamic Agent Organization Design & Adaptive Orchestration

## Gate 15 (Exp 6 Gate 0) — Existing System & Raw Trace Audit
- **Problem**: Before adding Experiment 6, preserve all historical runs, manifests, sequential runtime behavior, and verify raw failure traces directly from SQLite.
- **Verification Evidence**:
  - Git HEAD SHA: `e9d41cd208bcce75e1574928afaa1a43961e0976` (existing uncommitted Phase II enhancements preserved untouched).
  - SQLite DB `results/hivo_lab.db` SHA-256: `d97da3b364981863e3bfe573a175e5103d2fb46e224ac4fddeb0f4dea79e2930` (**34 runs**, **821 checkpoints**, **34 matching `results/runs/*.json` exports**).
  - Frozen manifests preserved untouched: `qualification` (`a7d93ea7a6eebd20eb1d055a8ff5c6ade48222a1a2f1bb61616d77dd75144dce`), `coding_benchmark` (`883125b2f5bcd80f46990f430820e33677ed787509d25c72755763847f8e498a`).
  - Baseline fast unit/integration check: **78 passed** in 20.59s.
  - Agent A (`agent_a_investigator`) audited all raw event traces in SQLite (`exp6_agent_a_brief.md`), confirming matched-pair numbers (`7B` 30 pairs: 0 rescues, 7 regressions; `14B` 26 pairs: 2 rescues, 7 regressions; `GPT-OSS 20B` 21 pairs: 4 rescues, 11 regressions) and proving 15/17 `GPT-OSS` orchestrated failures halted at planner admission before running any worker, while `think=high` failures stemmed from context-headroom clipping (`205–1,857` tokens) + greedy reasoning loops.
- **Status**: `DONE` (PASS)

---

## Gate 16 (Exp 6 Gate 1) — Protocol & Runtime Weakness Investigation
- **Problem**: Isolate and fix GPT-OSS 20B planner/verifier Harmony `repo_browser.*` hallucinations, verify role-specific `think="high"` vs `think="low"` residency without weight reloads, and test unnumbered vs line-numbered source excerpts on edit accuracy.
- **Verification Evidence**:
  - Agent D (`agent_d_protocol_specialist`) executed controlled dev-only probes persisted to `results/exp6_protocol_investigation.json` (with `hivo_lab.db` SHA-256 verified unchanged and `/api/ps` unloaded):
    - **Investigation A (Harmony Hallucinations)**: Injecting exact fenced public source into `tools=None` planner/verifier prompts (`V5`) eliminated undeclared tool calls (`41/41` = **100%** usable vs `15/41` = **36.6%** baseline), outperforming `submit_final`-only (`5/15`, 3 HTTP 500s) and Ollama `format` (`9/15`).
    - **Investigation B (Role-Specific Thinking Residency)**: Alternating `gpt-oss:20b` across `think="high"`, `"medium"`, and `"low"` + varying `num_predict` and `tools` across 18 warm calls **never reloaded weights** (`load_duration_ms = 5.7–24.8 ms`, median `7.8 ms`, constant runner PID); only `num_ctx`/`num_gpu` changes reloaded (~17 s). At `T=0`, `think="high"` entered reasoning loops (`1/5` finished even at `3,072` tokens).
    - **Investigation C (Source Excerpts & Edit Anchors)**: Exact unnumbered fenced blocks fixed the Phase II `CB-I02` `7b` failure (`18/21` vs `17/21`), and deterministic unique-only host anchor normalization resolved `12/12` residual misses.
- **Status**: `DONE` (PASS)

---

## Gate 17 (Exp 6 Gate 2) — Executable Organization Contract & Deterministic Validator
- **Problem**: Define a minimal machine-validated organization contract supporting all 8 collaboration patterns (`direct`, `sequential_pipeline`, `independent_branches`, `hypothesis_investigation`, `competing_solutions`, `impl_and_review`, `prototype_and_qualification`, `bounded_adaptive_repair`) and rejecting all 12 invalid plan classes, paired with `ORGANIZATION_DESIGN_PROTOCOL.md`.
- **Verification Evidence**:
  - Implemented `experiments/organization_design/schema.py` + `ORGANIZATION_DESIGN_PROTOCOL.md` + `tests/test_org_schema.py` (`.\.venv\Scripts\python.exe -m pytest tests/test_org_schema.py -v` -> **59 passed**).
- **Status**: `DONE` (PASS)

---

## Gate 18 (Exp 6 Gate 3) — Planning-Only Qualification Suite
- **Problem**: Measure whether `gpt-oss:20b` (`low` vs `high` thinking), `qwen2.5-coder:14b`, and `qwen2.5-coder:7b` design syntactically valid, executable, semantically adequate organizations (including choosing `direct` when orchestration is unnecessary!) before running full task execution.
- **Verification Evidence**:
  - Executed and persisted across all 16 fixtures (`6 dev` + `10 held_out`, `planning_manifest.json` frozen):
    - `qwen2.5-coder:7b` (`eadd3872dbad`): `matched` `81.3%` syn / `81.3%` exec / `18.8%` sem; `extended` **`100%` syn / `87.5%` exec (`90%` held-out) / `18.8%` sem / `0%` over-orchestration**.
    - `qwen2.5-coder:14b` (`a7e918d732be`): `matched` `12.5%` syn/exec; `extended` **`100%` syn / `75.0%` exec (`80%` held-out) / `0%` sem** (`60%` held-out over-orchestration).
    - `gpt-oss:20b` (`fe714ea29dbf`): `extended_budget_low` **`93.8%` syn (`90%` held-out) / `62.5%` exec (`70%` held-out) / `18.8%` sem**; `matched_budget_high` & `extended_budget_high` **`0/16 (0%)`** due to greedy reasoning loops.
- **Status**: `DONE` (PASS)

---

## Gate 19 (Exp 6 Gate 4) — Static Dynamic Organization Execution Engine
- **Problem**: Execute validated organizations across all 8 patterns through one minimal shared mechanism reusing `AgentSession`, `BudgetLedger`, `SequentialOllamaCoordinator`, candidate workspace isolation, and sealed verification.
- **Verification Evidence**:
  - Implemented `experiments/organization_design/{cases.py,engine.py,experiment.py}` with frozen `planning_manifest.json` (`16` planning fixtures) and `manifest.json` (`18` brand-new end-to-end tasks `OD-D01..OD-D06`, `OD-H01..OD-H12`) + `GET /api/organization-design` in `server.py`.
  - Verified by Agent F (`agent_f_adversarial_qa`) in `tests/test_organization_design.py` (**64 deterministic adversarial & behavioral tests passed**, proving genuine execution differences across all 8 patterns, isolated candidate workspaces, handoff failure blocking, and out-of-scope path sanitization).
- **Status**: `DONE` (PASS)

---

## Gate 20 (Exp 6 Gate 5) — Bounded Adaptive Organization Restructuring
- **Problem**: Allow at most one host-validated organization restructuring on observed failure within the original end-to-end budget while preserving completed valid upstream artifacts.
- **Verification Evidence**:
  - Implemented bounded 1-pass restructuring in `engine.py` (`RESTRUCTURE_MIN_TOKENS`, `RESTRUCTURE_MIN_SECONDS`, SHA-256 & lineage preservation of valid upstream artifacts without resetting `BudgetLedger`, and rejection of invalid revised specs), verified in `tests/test_organization_design.py`.
- **Status**: `DONE` (PASS)

---

## Gate 21 (Exp 6 Gate 6) — Organization Design UI & Observability
- **Problem**: Expose selected/rejected organizations, decision rationales, executable DAGs, logical vs physical concurrency, role-specific thinking/token/time costs, handoff artifacts, adaptive restructuring diffs, and side-by-side Fixed vs Dynamic graphs in React UI (desktop & mobile).
- **Verification Evidence**:
  - Implemented `OrganizationDesignView.tsx` (`OrgGraphPanel.tsx`, `OrgInspector.tsx`, `OrgTraceCard.tsx`, `orgModel.ts`) + `"org_design"` tab in `App.tsx` and `FlowVisualizer.tsx` link.
  - `cd ui && npm run build` passed with 0 errors and 0 warnings; responsive layout verified at `1280px` desktop and `390px` mobile across all 9 tabs.
- **Status**: `DONE` (PASS)

---

## Gate 22 (Exp 6 Gate 7) — Development Pilot & Harness Isolation Check
- **Problem**: Execute real local development runs and historical-vs-v2 harness isolation checks to eliminate implementation defects before freezing confirmatory held-out tasks.
- **Verification Evidence**:
  - Gate 1 6-task `seed=42` Harness Isolation Panel (`f87a3ea194f8`): `single_agent` unchanged (**4/6 -> 4/6**, `0.00 pp`); `fixed_hivo` (`v2` harness bundle) rose from **1/5 -> 3/5 on matched pairs (`+40.00 pp`, rescues `CB-A07`, `CB-I01`, `CB-I05`, regression `CB-M07`)** and **1/6 -> 4/6 planned yield (`+50.00 pp`, `CB-M01` `null` -> pass)**, cutting final-only rejections **8 -> 0** (`9 -> 1` all roles).
  - Gate 7 Dev Pilot (`ab26df3448b7`, `OD-D01..OD-D06`, `seed=42`, `0` missing cells): `single_agent_v2` `5/6` (`83.3%`), `fixed_hivo_v2` `3/6` (`50.0%`), `dynamic_org_low` `2/6` (`33.3%`, passing 2-node `impl_and_review` on `OD-D02` and 1-node `direct` on `OD-D05`), `dynamic_org_high` `0/6`, `adaptive_org` `0/6`.
- **Status**: `DONE` (PASS)

---

## Gate 23 (Exp 6 Gate 8) — Confirmatory Frozen Evaluation
- **Problem**: Execute frozen sequential comparisons across Arms A (`single_agent_v2`), B (`fixed_hivo_v2`), C (`dynamic_org_low`), D (`dynamic_org_high`), E (`adaptive_org`) + mixed-model `20B planner -> 7B worker` probe on a brand-new unseen held-out suite.
- **Verification Evidence**:
  - Executed sequentially at `seed=42` with **0 missing cells** across all confirmatory runs (`45` total runs in `results/hivo_lab.db` == `45` JSON files in `results/runs/*.json`, `284` new Experiment 6 cells):
    - `631d6c49009a` (`OD-H01..OD-H12`, Equal-Budget): `single_agent_v2` **9/12 (75.0%, 34.31 s, 39,036 tok)**, `fixed_hivo_v2` **9/12 (75.0%, 102.17 s, 84,374 tok, rescued `OD-H04` where `A` violated `regions_ok`)**, `dynamic_org_low` **7/12 (58.3%, 40.94 s, 35,251 tok; proposed 1-node `direct` on `12/12` tasks, `8/12` admitted, `7/8` of admitted passed)**.
    - `68e98a1ec45c` (`OD-H01..OD-H12`, Equal-Budget): `dynamic_org_high` **0/12 (0%)**, primary `adaptive_org (high)` **0/12 (0%, `−75.00 pp` vs A and B; 13 cap stops + 11 local planning timeouts)**.
    - `23cd4cf47fa7` (`OD-H01..OD-H12`, exploratory low-effort isolation `E′`): `adaptive_org (low)` **5/12 (41.7%, `9/12` admitted)**, 1 redesign requested on `OD-H09` (`not_admitted`, `0` executed revisions).
    - `ff9593565051` (Mixed `20B(high)->7B`): **0/6 (0% vs 0% D, 160.77 s; 6 `7b` evictions, 0 `7b` worker calls)**; `bb387fb296a3` (`7b` v2 6-task panel): **0/6 (0%)** across all 3 arms; `27c6b7540b0c` (Practical 600s Arm D): **0/6 (0%)**.
- **Status**: `DONE` (PASS)

---

## Gate 24 (Exp 6 Gate 9) — Independent Scientific Audit & Final Deliverables
- **Problem**: Independently audit manifests, code, raw traces, matched-pair metrics, leakage protection, UI accuracy, and clean-workspace reproducibility; produce `ORGANIZATION_DESIGN_REPORT.md`, `EXP6_INDEPENDENT_AUDIT_REPORT.md`, and updated `TRANSFER_REPORT.md`.
- **Verification Evidence**:
  - Independent Auditor (`agent_h_independent_auditor`, `gpt-6.2-sol`) verified **45/45** SQLite-to-JSON mirrors, **1,105/1,105** checkpoints, **4/4** frozen SHA-256 manifests (`qualification`, `coding_benchmark`, `planning_manifest`, `organization_design`), **0** hidden-test or credential leaks across **723** model requests / **340** tool calls / **126** handoffs, **2,299/2,299** live `/api/organization-design` SQLite assertions, headless Edge desktop (`1280×800`) & mobile (`390×844`) journeys across all 9 tabs (`0` overflow, `0` console/network errors), clean-workspace reproduction (`persist=False`), and full remediation closure (`R1–R3`), recording **Gate 9 Sign-Off** for the recorded `seed=42` results and rebuilt UI in `EXP6_INDEPENDENT_AUDIT_REPORT.md`.
  - Complete repository test suite: **322 passed, 0 failed** (`pytest -v`), and clean frontend production build (`cd ui && npm run build`, `0` errors, `0` warnings).
- **Status**: `DONE` (PASS)
