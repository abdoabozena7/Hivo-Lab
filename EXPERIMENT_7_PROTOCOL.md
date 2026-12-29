# Hivo Lab · Experiment 7 Protocol · Adaptive Prompt Generation & Reasoning Budget Diagnostics

**Version 1.0 (Prospective Protocol — Frozen prior to Held-Out Execution)**  
**Starting Repository Commit:** `ecc71fc095d00b8a049dad9ed7aabc0e7b39e273`  
**Experiments 1–6 Preservation:** `results/hivo_lab.db` (`45` runs), `results/runs/*.json` (`45` exports), and all Phase II / Experiment 6 manifests remain strictly read-only. All Experiment 7 artifacts live under `experiments/adaptive_prompting/` and `results/adaptive_prompting/`.

---

## 1. Research Questions & Decision Rules

### Primary Workflow Under Test
A user gives a frontier planner a software task and states only that they have a coding agent capable of inspecting a repository, editing files, running tests, and delegating work to multiple agents. The planner writes one natural-language prompt with zero repository access, tools, file lists, benchmark examples, or test feedback. That generated prompt is pasted **verbatim (byte-for-byte)** into an autonomous multi-agent coding executor, which owns all exploration, delegation, implementation, testing, and repair decisions.

### Three Separate Research Questions
1. **RQ1 (Tailored Task-Only Prompting — `C vs A` and `C vs B`, Primary):** Does a task-only tailored prompt (`Arm C`) improve independently verified task completion without human intervention over both the raw original task (`Arm A`) and a strong frozen reusable autonomous instruction (`Arm B`)?
   - **Decision Rule:**
     - `C` beats `A` **and** `C` beats `B` -> supports **task-specific prompt tailoring**.
     - `C` beats `A` **but** ties or trails `B` -> supports **stronger generic autonomous instructions**, not task-specific tailoring.
     - Mixed across metrics (correctness vs wall time vs supervision/repairs) or CIs spanning zero -> **inconclusive**; report correctness, completion speed, and supervision/autonomy separately.
2. **RQ2 (Bounded Public Context in Planning — `D vs C`):** Does appending a deterministic, `4,096`-byte-capped public repository snapshot to the planner (`Arm D`) improve verified completion or reduce invented constraints / lost requirements relative to task-only `Arm C`?
3. **RQ3 (High-Reasoning Failure Diagnosis — Study 2):** Why did `gpt-oss:20b` `think="high"` produce `0/24` admitted plans in Experiment 6 (`13` length stops at `1,536` tokens + `11` local planning timeouts at `150s`)? Separate the effects of **reasoning effort** (`low / medium / high`), **output format** (`natural_language` vs `strict_json`), **generation cap** (`1536 / 4096 / 8192` under verified `num_ctx = 16384`), and **per-call timeout** (`150s` vs calibrated generous deadline `600s`) before drawing conclusions about planning capability.

---

## 2. Builder vs Evaluated Agent Isolation & Runtime Inventory

### Strict Separation of Builders and Evaluated Sessions
- Agents building and auditing Hivo Lab never act as evaluated trials.
- Every evaluated trial runs in a fresh external sandbox directory outside `D:\projects\Ai\Hivo Lab` with:
  - Zero access to the Hivo Lab checkout, `EXPERIMENT_7_AGENT_PROMPT.md`, scoring code, `gold_files`, `test_hidden.py`, prior attempts, or parent conversation history.
  - Scrubbed environment variables (`HIVO_*`, `COPILOT_*` removed) and a neutral directory junction for `python -m pytest` so `"Hivo Lab"` never appears in `PATH`, `PWD`, or `VIRTUAL_ENV`.
  - **Verified Child Inheritance Control:** Preflight probing caught `codex-cli` discovering user host skills (`~/.agents/skills/harrtest/SKILL.md`). Every evaluated `Frontier` session uses a per-trial isolated `CODEX_HOME` with `web_search = "disabled"`, `--ignore-rules`, `--disable plugins --disable apps`, and explicit `[[skills.config]] enabled = false` rules disabling all host and system `SKILL.md` files.

### Execution Profiles (Never Pooled)
1. **Frontier Profile (`frontier_codex_gpt62sol`)**:
   - **Runtime:** `OpenAI Codex CLI v0.169.0` (`provider = "openai"`, `model = "gpt-6.2-sol"`, authenticated via OpenAI ChatGPT account; recorded explicitly as `openai/gpt-6.2-sol via codex-cli 0.169.0`, not the `chatgpt.com` browser UI).
   - **Planner Session (Arms C & D):** Fresh `--ephemeral` `codex exec` in an **empty** directory (`0` files), `-s read-only`, `--disable shell_tool --disable unified_exec --disable multi_agent --disable multi_agent_v2`, `model_reasoning_effort = "medium"`. Verified `0` shell/file tool executions in JSONL trace.
   - **Executor Session (Arms A–D):** Fresh `codex exec` in an isolated public workspace copy with `--enable multi_agent_v2` (native `collaboration.spawn_agent`, `send_message`, `wait_agent`, `followup_task`), `model_reasoning_effort = "low"`, `240s` wall-clock timeout. Captures both stdout JSONL and all `$CODEX_HOME/sessions/**/*.jsonl` parent + child rollout logs. Seed control is unsupported by the CLI (`seed_control = false`; independent `trial_id`s recorded).
2. **Local Profile (`local_ollama_gpt_oss_20b`)**:
   - **Runtime:** Local Ollama `0.40.22` on **AMD Ryzen 7 6800H · 15.25 GiB RAM · NVIDIA RTX 3060 Laptop GPU (6,144 MiB VRAM)** running `gpt-oss:20b` (`digest = f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe`, `MXFP4`, `num_gpu = 10`, `use_mmap = True`, `num_ctx = 16384`, `temperature = 0.0`, deterministic `seed` control).
   - **Planner Session (Arms C & D):** Fresh single-turn `call_model(..., tools=None, reasoning_effort="low")`, zero workspace access.
   - **Executor Session (Arms A–D):** Shared `LocalDelegatingCodingAgent` (`reasoning_effort = "low"`) equipped with `list_files`, `read_file`, `edit_file`, `run_tests`, `delegate_agent` (spawning fresh isolated specialist subagent sessions scheduled sequentially on the single GPU; `logical_delegation = True`, `physical_concurrency = "sequential_1gpu"`), and `submit_final`.

---

## 3. Study 1 · Five Experimental Conditions & Budget Designs

### Five Arms
| Arm | ID | Input Delivered to Downstream Coding Agent |
|---|---|---|
| **A · Direct** | `arm_a_direct` | Exact `case.task` verbatim. Downstream agent still has full delegation capability. |
| **B · Static** | `arm_b_static` | Frozen reusable autonomous instruction (`STATIC_INSTRUCTION_B`) + `\n\n` + `case.task`. No planner call. |
| **C · Task-only adaptive (Primary)** | `arm_c_task_only` | **Exact byte-for-byte text** produced by the task-only planner (`PLANNER_PROMPT_TEMPLATE_C` with `{task}` replaced). No second copy of `case.task` appended. |
| **D · Context-aware adaptive** | `arm_d_context_aware` | **Exact byte-for-byte text** produced by the planner given `PLANNER_PROMPT_TEMPLATE_C` + delimited deterministic `4,096`-byte public snapshot (`SNAPSHOT_RULE_ID = lexicographic_tree_ast_and_head_4096b_v1`). |
| **E · Strict organization** | `arm_e_strict_org` | Matched reference using Experiment 6's `OrganizationSpec` JSON schema, `validate_organization` host admission, and staged node execution (same worker/tools on Local; explicit system comparison on Frontier). |

### Budget Designs
1. **Primary User-Workflow Comparison (`budget_mode = "downstream_matched"`):**
   - Arms A–D receive identical downstream execution limits (`Local`: `16,000` tokens, `24` model requests, `24` tool calls, `240s` online deadline + `30s` sealed verification reserve; `Frontier`: `240s` online deadline + `30s` sealed verification reserve).
   - Planner calls in C and D (`max_tokens = 2048`, `timeout = 120s`) are accounted separately and added to total tokens, cost, and total wall time.
2. **Matched-Total-Budget Comparison (`budget_mode = "total_matched"`):**
   - On `Local` (`gpt-oss:20b`), planning tokens, requests, and elapsed seconds in C and D are deducted directly from the shared end-to-end `16,000`-token / `24`-request / `240s` allowance before downstream execution starts, and rerun cleanly under those limits.
   - On `Frontier` (`codex-cli`), the CLI does not expose a hard pre-dispatch token ceiling (`provider_token_cap_unsupported`); `total_matched` token-cap cells on Frontier are explicitly marked `unavailable` (`null`) rather than approximated.

### Tasks & Counterbalanced Schedule
- **Development Pilot (`split = "dev"`, 3 tasks, kept strictly separate from confirmatory scores):**
  - `AP-D01` (`localized_fix`), `AP-D02` (`multi_file_contract` with deliberate initial public failure exercising recovery), `AP-D03` (`independent_workstreams`).
- **Fresh Unseen Held-Out Suite (`split = "held_out"`, 12 tasks `AP-H01..AP-H12`, 3 per stratum):**
  - `AP-H01..H03`: `localized_fix`
  - `AP-H04..H06`: `multi_file_contract`
  - `AP-H07..H09`: `independent_workstreams`
  - `AP-H10..H12`: `debugging_regression` (including public-smoke-green / incomplete-public-test tasks where passing `test_public.py` alone is insufficient).
- **Schedule & Repeats:** Target seeds `42, 43, 44` (or independent trials `1, 2, 3` on Frontier) with deterministic arm-order counterbalancing (`SCHEDULE_SEED = 20261214`) within each `(case_id, repeat)` block. Final post-pilot capacity-scaled held-out schedule and `manifest.json` SHA-256 are frozen in Section 5 below prior to any held-out scoring.

---

## 4. Study 2 · Reasoning Effort, Output Format, Cap & Deadline Matrix

Executed on `gpt-oss:20b` (`Ollama 0.40.22`, `temperature = 0.0`, `seed = 42`, `num_gpu = 10`, `use_mmap = True`) on public development tasks only (planning-only, before worker execution):
1. **Experiment 6 Raw Trace Verification:** Re-audit `68e98a1ec45c` (`24` Equal-Budget `high` cells), `27c6b7540b0c` (`6` Practical `high` cells), and `fe714ea29dbf` (`32` Gate 3 `high` cells) directly from `results/hivo_lab.db`.
2. **Step 1 — Strict Control Replay:** Original Experiment 6 strict JSON designer prompt + original settings (`num_ctx = 8192`, `max_tokens = 1536`, `timeout = 150s`) across `low / medium / high`, capturing exact effective HTTP `raw_request`.
3. **Step 2 & 3 — Calibration, Deadline Isolation & `3 × 3 × 2` Factorial Sweep:**
   - Verify common `num_ctx = 16384` placement, VRAM/RAM footprint, and `eval_tps` vs `num_ctx = 8192`; calibrate constant generous per-call deadline (`600s`).
   - Compare `150s` vs `600s` at `max_tokens = 1536` (`low / medium / high`).
   - Full `3 × 3 × 2` sweep: `effort ∈ {low, medium, high}` × `max_tokens ∈ {1536, 4096, 8192}` × `format_kind ∈ {natural_language, strict_json}` on matched public development tasks of contrasting complexity (`OD-D01` / `AP-D01` simple vs `OD-D02` / `AP-D03` multi-file/multi-stream).
4. **Telemetry & Privacy Rules:** Stream responses to record `time_to_first_visible_answer_ms` (first non-empty `message.content` chunk), total completion time, `input_tokens`, `output_tokens`, `visible_output_chars`, `stop_reason`, and `cap_silently_clipped`. **Never store private `thinking` text and never infer `reasoning_tokens` from silence (`null` when unreported).**
5. **Dual Scoring (Deterministic + Blinded Reviewer):** Score every cell against the frozen 6-criterion format-independent rubric (`requirement_preservation`, `appropriate_delegation`, `dependencies`, `integration`, `verification`, `recovery`), score JSON validity/admission separately, and have a fresh **blinded reviewer agent** score anonymized visible outputs without seeing effort, cap, or execution labels.

---

## 5. Pre-Held-Out Freeze Ledger (Sealed Prior to Any Held-Out Execution)

- **Frozen Manifest Path:** `experiments/adaptive_prompting/manifest.json`
- **Frozen `manifest_hash` (SHA-256):** `7c0ec805d79f294bc1155092c29f16dcce226b1e0e4f0c6e11c393bbef491bb0`
- **Prompt Template Bundle SHA-256:** `ebbb2c9622777276ffc1b18934cfd7662c801153794adcd71ac95965dc0f464e`
  - `STATIC_INSTRUCTION_B`: `df12ca50c7dd4b9a120ed3077ab69a2e77c28e1e348ff291bad6127bf2c81ec3`
  - `PLANNER_PROMPT_TEMPLATE_C`: `85bd79777348f244620b5ea8233fb194bc086695cb2ed0b561c198de1b71e432`
  - `LOCAL_EXECUTOR_COMMON_SYSTEM`: `090f52b211b95ee6becac1a9c967f123e38048cac99de0412e1f2c80d243c9c8`
- **Pre-Freeze Dev Pilot Calibration (`AP-D01..AP-D03` only — never scored in confirmatory analyses):**
  - During the initial Frontier pilot check, `arm_c_task_only`'s generated prompt instructed the executor to add regression tests for uncovered edge cases; `codex` fixed the production code cleanly while appending unit tests to `test_public.py`. Before touching any held-out task, `evaluate_exp7_workspace` and `FrontierCodexRunner` were updated symmetrically across all arms and both profiles: non-editable production source files (`set(source_files) - set(editable_files)`) are OS-protected (`stat.S_IREAD`) and strictly hash-verified (`untouched_files_ok`), agent test modifications (`test_*.py` / `test_public.py`) are logged in `agent_test_files_touched`, and the sealed evaluator always stages `{**source_files, **editable_edits}` against the **frozen original `test_public.py` and frozen `test_hidden.py`**.
  - Post-calibration pilot timings (`exp7_pilot_local_v1` and `exp7_pilot_frontier_v1`, `15` cells each):
    - `frontier_codex_gpt62sol`: `56.6 s/cell` across A–E (`15/15` passed: `3/3` per arm).
    - `local_ollama_gpt_oss_20b`: `115.8 s/cell` across A–E (`A`: `3/3`, `B`: `1/3`, `C`: `1/3`, `D`: `1/3`, `E`: `0/3`).
- **Frozen Capacity-Scaled Held-Out Schedule (Sealed Before Held-Out Scoring):**
  - **Frontier Profile (`frontier_codex_gpt62sol`):**
    1. `exp7_s1_frontier_heldout_r1` (`downstream_matched`, `trial = 1`): Complete counterbalanced 5-arm (`A, B, C, D, E`) block across all 12 held-out tasks (`AP-H01..H12`, **`60` cells**).
    2. `exp7_s1_frontier_heldout_abc_r2` (`downstream_matched`, `trial = 2`, `trial_offset = 1`): Second independent counterbalanced repeat of the primary `A, B, C` arms across all 12 held-out tasks (`AP-H01..H12`, **`36` cells** -> `96` executed / `84` unrun of the 180-cell theoretical 3-repeat 5-arm grid: `D, E` repeat 2 and `A–E` repeat 3 remain unrun due to session runtime/quota limits).
    3. `exp7_s1_frontier_heldout_total_matched` (`total_matched`, `C, D` × `AP-H01..H12`, `24` cells): Recorded explicitly as `unavailable` (`provider_token_cap_unsupported`) because `codex-cli` does not expose a hard pre-dispatch token ceiling.
  - **Local Profile (`local_ollama_gpt_oss_20b`):**
    1. `exp7_s1_local_heldout_s42` (`downstream_matched`, `seed = 42`): Complete counterbalanced 5-arm (`A, B, C, D, E`) block across all 12 held-out tasks (`AP-H01..H12`, **`60` cells**).
    2. `exp7_s1_local_heldout_total_s42` (`total_matched`, `seed = 42`): Matched-total-budget rerun of `C` and `D` across all 12 held-out tasks (`AP-H01..H12`, **`24` cells**), deducting planning tokens, requests, and elapsed wall time from the shared `16,000`-token / `24`-request / `240s` end-to-end allowance (paired against `A` and `B`, which make `0` planner calls and therefore have identical `16,000`-token / `24`-request / `240s` total budgets).
    3. `exp7_s1_local_heldout_abc_s43` (`downstream_matched`, `seed = 43`, `trial_offset = 1`): Second-seed (`seed = 43`) repeatability block of primary `A, B, C` across a balanced 4-task stratified panel (`AP-H01, AP-H04, AP-H07, AP-H10` — 1 per category, **`12` cells** -> `72` executed / `108` unrun in the 180-cell `downstream_matched` 3-seed grid due to single-GPU wall-clock capacity).
  - **Study 2 Diagnostic Schedule (`exp7_study2_main`, Dev Tasks Only):**
    - Raw Experiment 6 SQLite verification + `num_ctx=8192 vs 16384` calibration probe + `control_exp6_replay` (`OD-D01, OD-D02` × `low, medium, high` = `6` cells) + `deadline_contrast_1536` (`AP-D01, AP-D03` × `low, medium, high` × `NL, JSON` at `150s` = `12` cells) + `factorial_sweep` (`AP-D01, AP-D03` × `low, medium, high` × `1536, 4096, 8192` × `NL, JSON` at calibrated generous timeout = `36` cells) -> **`54` Study 2 model cells** + blinded independent review.


---

## 6. Post-Collection Execution Record, Deviations & Amendments (appended 2026-12-15 after all scored runs; Sections 1–5 unchanged)

- **Executed exactly as frozen in Section 5:** `exp7_s1_frontier_heldout_r1` (60), `exp7_s1_frontier_heldout_abc_r2` (36), `exp7_s1_frontier_heldout_total_matched` (24, all `unavailable`), `exp7_s1_local_heldout_s42` (60), `exp7_s1_local_heldout_total_s42` (24), `exp7_s1_local_heldout_abc_s43` (12), `exp7_study2_main` (54) + blinded review (28 non-empty outputs; unblinded merge stored in the run record).
- **Deviation D1 — calibration step not executed in `exp7_study2_main`.** The sweep ran with the fixed `600 s` deadline. Root cause: the `study2` CLI resolved the strict engine (`run_study2_reasoning`) before the CLI-compatible wrapper (`run_study2`), so the kwarg filter silently dropped `--caps`/`--timeouts`, and no flag existed to request calibration. Scored values were unaffected (intended caps and the 600 s deadline equal the defaults). Post-hoc calibration (`results/adaptive_prompting/raw/study2_calibration.json`) measured ≈9–10 tok/s for long generations, so `high @ 8192 @ 600 s` cells ended by timeout and did not test the cap.
- **Supplement S1 — `exp7_study2_high_relaxed_deadline`:** `high × 8192 × {NL, JSON} × {AP-D01, AP-D03}` at an explicit `1500 s` deadline, otherwise identical settings (T = 0, seed 42, `num_ctx = 16384`). **Supplement S2 — `exp7_study2_high_maxctx_probe`:** `high × 12288 × {NL, JSON} × AP-D01` at `2100 s` (prompt + cap fit `num_ctx = 16384`). Both overlapped the Frontier chain in wall-clock time; every cell ended by `length` before its deadline.
- **Exploratory E1 (outside protocol) — `exp7_study2_exploratory_high_t1_nl` / `_json`:** `high × 8192 × T = 1.0 @ 1500 s` (NL: AP-D01, AP-D03; JSON: AP-D01), launched after all scored runs. Excluded from the confirmatory package because the Study 2 grouping key ignores temperature; packaged separately.
- **Analysis note A1 — matched-total-budget pairing.** Section 5 pairs local `total_matched` C/D against `downstream_matched` A/B (identical budgets because A/B make no planner call). The engine stratifies by budget mode and does not form these cross-run pairs, so the report computes them with the engine's own `compute_paired_contrast` (same bootstrap seed `20261214`).
- **Amendment M1 (post-collection, wiring only) — `experiments/adaptive_prompting/cli.py`.** `study2` now prefers `run_study2`, forwards `--caps`/`--timeouts`, adds `--run-calibration` and `--temperature`, and keeps the `150 s / 600 s` defaults when neither calibration nor timeouts are given. Newline-normalized SHA-256: frozen `4ffc21b642a7e280d5157bbe13ef54bef10ab3fd20412c7549b1538f6ea94988` (archived at `results/adaptive_prompting/raw/frozen_sources/cli.py`) → amended `c1ef160e7556f0167946a05bb4d261fa43bfca8622fe4297f099e7a336821aeb`. All other pinned sources were unchanged by M1; `manifest.json` is intentionally **not** re-frozen, so `freeze-manifest --verify` reports `ok: false` solely because of the disclosed amendments M1 and M2.
- **Known limitation L1:** `compute_generous_timeout_seconds` clamps calibrated deadlines to `[600, 900] s` (calibration would have chosen 900 s; one measured `high @ 8192` cell needed 906 s). Use explicit `--timeouts 150 1500` for 8,192-token high-effort cells. Not changed, to keep the frozen engine intact.
- **Known limitation L2:** with seed 42 and T = 0 recorded in every request, only 1/18 local planner outputs were byte-identical across the two seed-42 runs; local paired contrasts include run-to-run variation.
- **Deviation D2 — preserved-records preservation not met during the session (audit F35; remediated).** The header states that `results/hivo_lab.db` (45 runs) and `results/runs/*.json` (45 exports) remain strictly read-only. At Experiment 7 start the store actually held 46 runs and exports: the 46th, `a80207c87826`, is a `tool_calling` smoke run written during the Experiment 6 session by the pre-existing test `tests/test_server.py::test_real_single_case_run_and_sse_stream_via_api`. That test also persisted one run per full regression-suite execution in this session (`aed74f0b3da3`, `46f96c6f6a5d`). Both were removed after the audit, with backups kept outside the repository. The store again equals its pre-Experiment-7 state (46 runs, 46 exports, 1,105 checkpoints; remaining payloads byte-identical). The test's persistence should be isolated before the suite is run again.
- **Known limitation L3 — evaluated-agent isolation weaker than Section 2 states (audit F12–F14).** Frontier executors ran `codex exec -s danger-full-access` in per-trial directories that are siblings of the checkout, and their `py_env` junction points into the checkout's `.venv`. Their command traces were parsed for metrics and then deleted with each sandbox, so "zero access to the checkout" cannot be verified for the scored sessions. Local executor workspaces were temporary directories inside the checkout (`hivo_exp7_ws_*`), reachable by the agent only through path-confined tools (0 escape attempts in 1,278 tool events). No retained output contains hidden-test content or host paths. A post-hoc probe of 6 fresh executor sessions (arms A and B only) under the identical flags found 0 references to the checkout, fixtures or hidden tests across 62 tool calls (42 shell executions + 20 collaboration calls), and every absolute path touched lay inside the trial's own sandbox. The rollouts were captured for scanning and then deleted; the scripts and scan results are kept in `results/adaptive_prompting/raw/isolation_probe/`.
- **Amendment M2 (post-audit finding N1, presentation only) — `experiments/adaptive_prompting/analysis.py`.** The package writer printed the original task under "DELIVERED EXECUTOR INPUT" for cells where no executor ran (37 prompt files: 24 unavailable, 7 planner timeouts, 6 rejected plans). It now prints `(none delivered: <reason>)` and shows the task under a separate "not delivered" heading. Newline-normalized SHA-256: frozen `e500f14115085d96467806abf5ec15f67ce50632a7c99892c040e1c5e979344a` (archived at `results/adaptive_prompting/raw/frozen_sources/analysis.py`) → amended `d9b1ad213f6608bbf19e1f4718322845c681be6e6ed34fcb4b389185366a8005`. The confirmatory package was rebuilt: exactly those 37 files and the `generated_at` timestamps changed, and no analysis value changed.
