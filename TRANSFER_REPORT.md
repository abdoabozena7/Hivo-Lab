# Mini Hivo Transfer Report

This report synthesizes **measured, reproducible experimental evidence** collected in Hivo Lab on local hardware (NVIDIA GeForce RTX 3060 Laptop GPU 6144 MiB, Ollama local runtime, `num_ctx=4096` in Phases I–II, the standalone residency probe, and recorded Qwen Experiment 6 requests; `num_ctx=8192` for recorded `gpt-oss:20b` Experiment 6 requests across both Gate 3 and E2E; `temperature=0.0`) to guide selective transfer into [abdoabozena7/mini_hivo](https://github.com/abdoabozena7/mini_hivo).

No experimental code has been merged into `mini_hivo`. Every classification below follows the observed numbers honestly, including negative and mixed results.

---

## Summary Classification Table

| # | Technique | Experiment | Measured Outcome | Classification |
|---|-----------|------------|------------------|----------------|
| 1 | Simplified Text Tool Protocol (`CALL <tool> <json>`) + Brace-Balanced Extraction | Exp 1 | `0% -> 100%` (20/20 across 2 trials on 1.5B), fastest latency & lowest output tokens | **Ready for integration** |
| 2 | Schema-Constrained JSON Tool Calling (Ollama `format` JSON Schema) | Exp 1 | `0% -> 100%` (20/20 across 2 trials on 1.5B), lowest input tokens | **Ready for integration** |
| 3 | Exact Unique Search-and-Replace (`expected_matches == 1`) under Structured JSON | Exp 3 | `62.5%` (1.5B) & `100%` (3B), zero syntax corruptions | **Ready for integration** |
| 4 | Asymmetric Orchestrator (`7b`) -> Worker (`1.5b`) Delegation | Exp 2 | `33.3%` overall (matched baseline, solved harder 3-file + held-out cases, but 211s VRAM swap penalty) | **Promising but requires more testing** |
| 5 | Hashline Editing (`LINE:HASH\|content`) for 1.5B–3B Models | Exp 3 | `12.5%` (1.5B) & `37.5%` (3B) — high apply rate (75%) but severe Python indentation loss on 1.5B | **Promising but requires more testing** |
| 6 | Symmetric Small-Model Self-Decomposition (`1.5b` plans + `1.5b` executes) | Exp 2 | `0%` (0/6) vs `33.3%` direct baseline, 2.1x worker tokens | **Rejected due to complexity or regressions** |
| 7 | Unified Diff (`@@` hunks) for 1.5B–3B Models | Exp 3 | `0%` (0/16 on 1.5B, 0/8 on 3B), highest token cost & retry waste | **Rejected due to complexity or regressions** |
| 8 | Hardware-Agnostic Dynamic Sequential Layer/MMap Placement (`plan_model_execution` + `SequentialOllamaCoordinator`) | Phase II | Eliminated `pagefile.sys` bloat (`13.8 GB -> 6.86 GiB` footprint), enabled 4h+ stable `gpt-oss:20b` & `14b` sequential runs at `18.6` & `7.7 tok/s` | **Ready for integration** |
| 9 | Local MoE Agent Backbone (`gpt-oss:20b`, `think="low"`, native tools, `use_mmap=True`) | Phase II | `65.0%` capability floor & **`60.0%` 30-task coding pass rate** (`55.6%` held-out) vs `37.0%` (`14b`) & `26.7%` (`7b`), 2.2× faster than dense `14b` | **Ready for integration** |
| 10 | Post-Public-Test Online Independent Verifier + Single Scoped Repair | Phase II | Rescued `false_success_claim` & misleading public-green failures (`CB-A07` on `14b`; `CB-A02`, `CB-I02`, `CB-I10`, `CB-M07` on `gpt-oss:20b`) | **Promising (gate behind `single_agent` green check)** |
| 11 | Unconditional Upfront Multi-Role Decomposition on `<20B` Local Models | Phase II | Degraded 30-task pass rate (`26.7% -> 3.3%` on `7b`, `37.0% -> 18.5%` on `14b`, `60.0% -> 26.1%` on `gpt-oss:20b` where `15/17` evaluable fixed failures had `0` worker calls + protocol rejection, `10/15` logging `repo_browser.*`) | **Rejected as unconditional default** |
| 12 | `AirLLM` Per-Token Disk Layer Restreaming for Local Multi-Turn Agents | Phase II | `4.16 s/token` (`0.24 tok/s`) on 0.5B CPU, no GGUF support, fails `gpt-oss` MXFP4 (`No module named 'triton'`) | **Rejected due to incompatibility & latency** |
| 13 | `v2` Harness Bundle (`V5` Verbatim Fenced Source in Final-Only Prompts + Role Transport/Edit Handling) | Exp 6 (`seed=42`) | Prompt probe `V5`: `41/41` vs `15/41` usable (`V1`). Gate 1 `v2` bundle: Fixed Hivo `1/5 -> 3/5` matched (`+40.0 pp`), `1/6 -> 4/6` planned yield (`+50.0 pp`), `8 -> 0` final-only rejections; unseen Exp 6 held-out: `9/12 (75.0%)` | **Ready for integration** |
| 14 | Autonomous `dynamic_org_low` Organization Designer vs `single_agent_v2` Baseline | Exp 6 (`seed=42`) | Proposed 1-node `direct` on `12/12` held-out tasks (`8/12` admitted, `7/12 = 58.3%` pass; `4/12` rejected on `nodes[0].required_fields` or scope). On 8 admitted tasks: `29,115` tok / `44.96s` (`−11.9%` tok & `−36.9%` time vs Fixed `B`, but costlier & `−16.67 pp` overall vs `single_agent_v2` `A`) | **Not superior to `single_agent_v2` (keep `direct` default; host templates untested)** |
| 15 | `think="high"` (`T=0`) Organization Designer on `gpt-oss:20b` | Exp 6 (`seed=42`) | `0/16` in Gate 3 planning (`32/32` `length` stops) & `0/12` Equal-Budget / `0/6` Practical in Gate 8 (`13` cap stops + `11` local planning timeouts in Equal-Budget, `6/6` cap stops in Practical; `0` valid JSON plans) | **Rejected due to cap/timeout exhaustion** |

---

## Detailed Technique Reports

### 1. Simplified Text Tool Protocol & Structured JSON Tool Calling (Experiment 1)
- **Original Problem**: Small local models (`qwen2.5-coder:1.5b`) fail native Ollama tool calling completely because they emit plain-text JSON blocks instead of populating the provider's native `tool_calls` array, while consuming ~4.5x more prompt tokens for full OpenAI tool schemas.
- **Simplified Mechanism**:
  - `simplified_protocol`: Compact tool list + single-line `CALL <tool_name> <json_args>` format with pure-function brace-balanced JSON extraction, minimal JSON repair (trailing commas, fences, single quotes), and strict known-tool + schema validation.
  - `structured_json`: Ollama native `format` JSON Schema constraining `{"tool": enum, "arguments": object}` with null-arg stripping and strict schema validation.
- **Baseline Results (`native`, `qwen2.5-coder:1.5b`, run `290b5deb99e9`, 10 cases × 2 trials)**:
  - Task success: **0/20 (0%)** (`dev`: 0/12, `held_out`: 0/8)
  - Syntax validity: **0%** (`no_tool_call: 20`)
  - Tokens: 18,980 input / 1,176 output · Avg latency: 382.0 ms · Retries: 20
- **Experimental Results (identical model, tasks, tools, budget)**:
  - `structured_json`: **20/20 (100%)**, 0 retries, **3,764 input / 496 output tokens**, avg 339.8 ms.
  - `simplified_protocol`: **20/20 (100%)**, 0 retries, 4,324 input / **346 output tokens**, **avg 237.4 ms**.
- **Resource Trade-offs**: Both cut input tokens by ~77–80% and output tokens by ~58–71% vs native `tools`, with zero extra VRAM.
- **Failure Cases**: None on the 10-case single-step suite (dev or held-out). Multi-step tool chaining and ambiguous multi-tool prompts remain to be tested.
- **Relevant Source Files**: `experiments/tool_calling/strategies.py`, `experiments/tool_calling/cases.py`, `core/tools.py`.
- **Integration Requirements**: `mini_hivo/hivo/tools/protocol.py` already has a 3-mode adapter (`native`, `grammar_json`, `xml_tags`). Adding explicit `num_ctx` pinning (e.g., `4096`) and `CALL <tool> <json>` + brace-balanced repair as a lightweight text protocol mode (or defaulting small Ollama models away from `native`) is low-risk and self-contained.
- **Recommended Next Action**: Default `qwen2.5-coder:1.5b` (and similar small local models lacking reliable native tool calling) to `structured_json` or `simplified_protocol` in Mini Hivo's model policy; add a fallback text-call recovery test before dropping native support on larger models.
- **Classification**: **Ready for integration**

---

### 2. Exact Unique Search-and-Replace Editing (Experiment 3)
- **Original Problem**: Small coding models struggle with complex patch syntaxes, often corrupting surrounding code or misplacing edits when line numbers or diff context drift.
- **Simplified Mechanism**: Structured JSON `{"old_text": "...", "new_text": "..."}` enforced by `apply_search_replace` requiring **exact match count == 1** (rejecting `0` matches as `not_found` and `>1` matches as `ambiguous_match` so wrong-location edits never land silently).
- **Baseline / Experimental Results**:
  - On `qwen2.5-coder:1.5b` (run `e4457a4de254`, 8 cases × 2 trials):
    - `search_replace`: **10/16 (62.5%)** (`dev`: 60%, `held_out`: 66.7%), 4,704 in / 1,948 out tokens, avg 1,590 ms, **0 syntax corruptions** (all 6 failures cleanly caught as `not_found`).
    - `unified_diff`: **0/16 (0%)**, 10,637 in / 5,510 out tokens, avg 2,749 ms.
    - `hashline`: **2/16 (12.5%)**, 7,880 in / 1,070 out tokens, avg 5,225 ms.
  - Cross-model check on `qwen2.5-coder:3b` (run `5e8cef7f74e5`, 8 cases × 1 trial):
    - `search_replace`: **8/8 (100%)**, 0 retries, 1,429 in / 664 out tokens, avg 1,585 ms.
    - `hashline`: **3/8 (37.5%)** (`held_out`: 66.7%), 590 out tokens, avg 1,243 ms.
    - `unified_diff`: **0/8 (0%)**, 8 retries.
- **Resource Trade-offs**: Uses ~2x more output tokens than `hashline` (must repeat `old_text`), but achieves far higher end-to-end correctness and zero silent syntax breakage on 1.5B–3B models.
- **Failure Cases**: On 1.5B, failed multi-line insertion/deletion cases (`ed_03`, `ed_04`, `ed_08`) due to exact whitespace mismatch (`not_found`), which resolved completely on 3B (8/8).
- **Relevant Source Files**: `experiments/code_editing/mechanisms.py`, `core/tools.py` (`tool_edit_file`).
- **Integration Requirements**: Mini Hivo's `hivo/tools/edit_strategies.py` already supports search-and-replace; ensure `expected_matches == 1` is strictly enforced by default and `search_replace` is prioritized over `unified_diff` and `hashline` for <=3B local workers.
- **Recommended Next Action**: Make unique exact `search_replace` the primary edit strategy for small local workers in Mini Hivo.
- **Classification**: **Ready for integration**

---

### 3. Asymmetric Task Delegation (`7b` Orchestrator -> `1.5b` Worker) (Experiment 2)
- **Original Problem**: Standalone 1.5B workers fail on coordinated 3-file coding tasks and unseen multi-file requirements.
- **Simplified Mechanism**: Stronger orchestrator (`qwen2.5-coder:7b`) generates a topologically ordered file-scoped subtask DAG (`depends_on`), delegates each file edit to the weak worker (`qwen2.5-coder:1.5b`), and handles test-failure escalations with refined worker instructions while logging orchestrator tokens and latency separately.
- **Baseline Results (`direct_small`, `1.5b`, run `fb92203a226e`, 6 multi-file cases)**:
  - Task success: **2/6 (33.3%)** (`dev`: 2/4, `held_out`: 0/2; solved `dec_01`, `dec_03`, failed all 3-file and held-out tasks).
  - Worker tokens: 4,052 in / 2,163 out · Avg latency: 3,258 ms.
- **Experimental Results**:
  - `symmetric_decomposition` (`1.5b -> 1.5b`): **0/6 (0%)**, 8,644 in / 3,545 out tokens, avg 5,283 ms.
  - `asymmetric_delegation` (`7b -> 1.5b`): **2/6 (33.3%)** (`dev`: 1/4, `held_out`: **1/2** — solved 3-file `dec_04_inventory_order` and held-out `dec_05_config_loader` with 0 retries, both of which `direct_small` failed!).
  - Separate orchestrator overhead: **4,327 input / 2,125 output tokens**, **211.4 s total orchestrator latency** (56.7 s/case average).
- **Resource Trade-offs**: On a 6 GB VRAM GPU, alternating between a 4.7 GB orchestrator (`7b`) and a 1.0 GB worker (`1.5b`) triggers costly model evictions/reloads (~15–20s per swap). In a hybrid cloud-orchestrator + local-worker setup (or >=12 GB VRAM where both stay resident), this swap penalty disappears.
- **Failure Cases**: On simpler 2-file tasks (`dec_01`, `dec_03`), the 7B planner occasionally paraphrased exact prompt edge cases (e.g., default parameter names or error strings), causing worker drift. Passing the original task specification verbatim alongside the orchestrator's subtask instructions is a concrete next hypothesis to test.
- **Relevant Source Files**: `experiments/decomposition/experiment.py`, `experiments/decomposition/cases.py`.
- **Integration Requirements**: Requires explicit orchestrator/worker usage separation in telemetry, DAG ordering (`graphlib.TopologicalSorter`), and avoiding dual-model local VRAM thrashing on <=6 GB GPUs.
- **Recommended Next Action**: Re-test asymmetric delegation with (a) verbatim task context retained in worker prompts and (b) a remote/cloud orchestrator or resident-VRAM setup before changing Mini Hivo's hybrid router.
- **Classification**: **Promising but requires more testing**

---

### 4. Hashline Editing (`LINE:HASH|content`) (Experiment 3)
- **Original Problem**: Avoid forcing models to repeat long `old_text` blocks verbatim and reject stale line edits deterministically.
- **Simplified Mechanism**: Render files as `LINE:HASH|content` (4-hex per-line hash) and accept `replace` / `insert_after` / `delete` ops validated against current file line hashes, applied bottom-to-top.
- **Baseline vs Experimental Results**:
  - `1.5b` (run `e4457a4de254`): **12.5% (2/16)** vs `62.5%` `search_replace`, despite **75% apply rate** and **lowest output tokens (1,070)**.
  - `3b` (run `5e8cef7f74e5`): **37.5% (3/8)** (`held_out`: 66.7%) vs `100%` `search_replace`, lowest output tokens (590) and fastest avg latency (1,243 ms).
- **Resource Trade-offs**: Cuts output tokens by ~45% on 1.5B (and ~11% on 3B) and rejects stale edits deterministically, AND was the only format on 1.5B that cleanly solved `ed_04_delete_dead_branch`.
- **Failure Cases**: Because `hashline` does not make the model echo original indented code, `qwen2.5-coder:1.5b` stripped or mangled Python leading whitespace in 6/16 runs (`failed_syntax_valid`), and lacked an `insert_before` op for `ed_03_multiline_guard`.
- **Relevant Source Files**: `experiments/code_editing/mechanisms.py`.
- **Integration Requirements**: Would require (1) adding `insert_before`, (2) optional auto-indentation preservation or post-edit `ast.parse` retry feedback, and (3) restricting hashline to larger (>=7B) models where indentation fidelity is higher.
- **Recommended Next Action**: Test `hashline` with `insert_before` + `qwen2.5-coder:7b` before considering it as a default in Mini Hivo.
- **Classification**: **Promising but requires more testing**

---

### 5. Symmetric Small-Model Self-Decomposition & Unified Diff Editing (Experiments 2 & 3)
- **Observed Results**:
  - `symmetric_decomposition` (`1.5b -> 1.5b`): **0/6 (0%)** vs `33.3%` direct baseline, >2x token consumption.
  - `unified_diff`: **0/16 (0%)** on 1.5B and **0/8 (0%)** on 3B, highest token cost and retry count.
- **Recommended Next Action**: Do NOT enable self-decomposition on <=1.5B models or `unified_diff` editing on <=3B models in Mini Hivo.
- **Classification**: **Rejected due to complexity or regressions**

---

## Phase II Additions — Capability Floor, Dynamic Sequential Placement & Controlled 30-Task Benchmark

### 6. Hardware-Agnostic Dynamic Sequential Placement & Pre-Run Estimator (`core/runtime.py`)
- **Original Problem**: On 6 GiB VRAM / 15.25 GiB RAM laptops, Ollama's default settings either under-offload layers (`7b` at 33 tok/s vs 65 tok/s), over-offload into slow WDDM shared memory (`14b` `-ngl 99` at 4.0 tok/s vs 8.3 tok/s at `-ngl 30`), or disable `mmap` on Windows CUDA so `gpt-oss:20b` inflates `C:\pagefile.sys` to 29.2 GiB.
- **Simplified Mechanism**: `compute_model_placement_plan` + `SequentialOllamaCoordinator` inspect any host's GPU/RAM/Disk and any Ollama model's `/api/show` GGUF dimensions (`block_count`, KV attention heads, `Dense` vs `MoE` active parameters), compute exact `num_gpu` + `use_mmap=True` + expected `tok/s` and run duration before execution, and evict competing resident models via `/api/ps` (`keep_alive=0`) before switching models.
- **Measured Results**: Kept `gpt-oss:20b` at **6.86 GiB** resident (`5.74 GiB` VRAM + `1.12 GiB` file-backed RAM, **18.6 tok/s**), `14b` at **7.6–7.7 tok/s**, and `7b` at **65 tok/s** across 33 persisted SQLite runs with zero OOM crashes.
- **Integration Requirements**: Port `compute_model_placement_plan` and `SequentialOllamaCoordinator.ensure_exclusive_residency` into `mini_hivo`'s local Ollama provider so users can select any pulled Ollama model without manual `num_gpu`/`mmap` tuning or RAM crashes.
- **Classification**: **Ready for integration**

---

### 7. Model Capability Floor, MoE Advantage & Selective Online Verification (`experiments/qualification/`, `experiments/coding_benchmark/`)
- **Measured Capability Floor (`Q01–Q10`, 20 scored fixtures)**:
  - Dense `Qwen2.5-Coder` Q4_K_M: `1.5b` **0%** (`e5c374ad13b3`) -> `3b` **10%** (`c67a3d1fd4e9`) -> `7b` **35%** (`7ae1f0373825`) -> `14b` **40%** (`88d3fc250e1b`; rises to **54.5%** held-out when given explicit acceptance checklists in `8558886fca5f`).
  - MoE `gpt-oss:20b` (`MXFP4`, `think="low"`, `1d06ee350cb1`): **65.0%** (`8/10` dev, `5/10` held-out). Setting `think="high"` (`42113d8887d0`) raised requirement extraction `Q01` (`50% -> 100%`) but collapsed multi-turn tool execution (`65% -> 25%`) due to reasoning tokens exhausting per-call `num_predict`.
- **Measured 30-Task Controlled Coding Benchmark (`manifest_hash=883125b2...`, Equal-Budget)**:
  - `qwen2.5-coder:7b` (`658992ec3d98`): `single_agent` **26.7% (8/30)** vs `hivo_orchestrated` **3.3% (1/30)** (`0` rescues).
  - `qwen2.5-coder:14b` (`a5bf8ce76992`): `single_agent` **37.0% (10/27)** vs `hivo_orchestrated` **18.5% (5/27)** (**`2` rescues**: `CB-A07` false-success claim + `CB-A10` held-out).
  - `gpt-oss:20b` (`a4150b1cc40d`): `single_agent` **60.0% (15/25; 55.6% held-out)** vs `hivo_orchestrated` **26.1% (6/23)** (**`4` rescues**: `CB-A02`, `CB-I02`, `CB-I10`, `CB-M07`; `11` regressions traced in raw events to `gpt-oss:20b` emitting native `repo_browser.*` tool calls when `tools=None` in planner/verifier roles).
- **Recommended Next Action for Mini Hivo**:
  1. Adopt **`gpt-oss:20b` (`think="low"`, native tools, `use_mmap=True`)** as the recommended local model on 6–8 GiB VRAM / 16 GiB RAM machines, with **`qwen2.5-coder:7b` (`call_protocol`, `num_gpu=99`)** as the fast low-RAM fallback.
  2. Do **not** force upfront multi-node decomposition on every task for `<20B` local models; instead run `single_agent` first with explicit acceptance checklists, and trigger **online independent verification + 1 scoped repair** after public tests pass to catch `false_success_claim` and edge-case omissions (`CB-I02`, `CB-I10`, `CB-M07`).
  3. *(Updated by Experiment 6 Gate 1 empirical evidence — see Section 8 below)*: Do **not** rely on `submit_final` or `format` alone for tool-less planner/verifier roles (`5/15` and `9/15` usable in Investigation A); instead **inject verbatim unnumbered fenced source files directly into `tools=None` planner/reviewer prompts (`V5`: `41/41 = 100%` usable in probe; `v2` harness bundle `+40.00 pp` matched / `8 → 0` final-only rejections on Gate 1 `seed=42`)**.
- **Classification**: **Ready for integration (Model Policy & Sequential Placement) / Promising with targeted adapter fix (Online Verifier)**

---

## Phase III Additions — Experiment 6: Dynamic Organization Design & Adaptive Orchestration (`seed = 42` Cohort)

### 8. `v2` Harness Bundle, Warm Role-Effort Residency & Selective Orchestration Restraint (`experiments/organization_design/`)
- **Scope & Schedule Note**: All 11 Experiment 6 runs (`284` new persisted cells across `planning_qualification` `895a9478...` and `organization_design` `8dd786fd...`) were executed at **a single seed (`seed = 42`)** (`631d6c49009a` for held-out `A/B/C` and `68e98a1ec45c` for held-out `D/E`; multi-seed replications `43/44` were not run). Claims below are scoped to this observed `seed = 42` sample.
- **Original Problem**: In Phase II's `gpt-oss:20b` run (`a4150b1cc40d`: `15/25 vs 6/23`; `13/21 vs 6/21` common evaluable), `15/17` evaluable fixed-Hivo failures had `0` worker calls + a protocol rejection (`10/15` logging `repo_browser.*`). Separately, unconditional multi-stage orchestration adds 2–3× cost on 1–2 file tasks, while asking local models to author raw multi-node DAG JSON from scratch risks admission rejections.
- **Measured `seed = 42` Results (`f87a3ea194f8`, `fe714ea29dbf`, `631d6c49009a`, `68e98a1ec45c`, `23cd4cf47fa7`, `ff9593565051`, `27c6b7540b0c`)**:
  - **`v2` Harness Bundle (`Ready for integration`)**: In Investigation A, `V5` (verbatim fenced source in `tools=None` prompts) reached `41/41` usable vs `15/41` for `V1`. On the Gate 1 E2E dev panel (`f87a3ea194f8`, `12,000` tok / historical timeouts via `PinnedTransport`), `single_agent` stayed `4/6 → 4/6`, while the combined `v2` harness bundle raised `fixed_hivo` from **`1/5` → `3/5` on matched pairs (`+40.00 pp`; rescues `CB-A07, CB-I01, CB-I05`, regression `CB-M07`; `1/6 → 4/6 = +50.00 pp` planned yield with `CB-M01` `null` → pass)** and cut planner/verifier rejections **`8 → 0`** (`9 → 1` all roles).
  - **Warm Role-Specific Residency (`Ready for integration`)**: Keeping `(model, num_ctx, num_gpu, use_mmap)` constant switched `think` and `max_tokens` in **`5.75–24.81 ms` (median `7.83 ms`, `18/18` warm calls at `num_ctx=4096`)**, and `458/460` warm E2E 20B loads at `num_ctx=8192` measured `5.88–67.33 ms` (median `10.97 ms`).
  - **Baselines (`A` vs `B` on 12 Unseen Held-Out Tasks)**: `single_agent_v2` (`A`) and `fixed_hivo_v2` (`B`) both scored **`9/12 (75.0%, `Δ = 0.00 pp`)`**, with `B` costing **`2.98×` latency (`102.17 s` vs `34.31 s`) and `2.16×` tokens (`84,374` vs `39,036`)**. `B` rescued `OD-H04` (where `A` passed behavioral tests but violated `regions_ok`; in Gate 9 clean-workspace reproduction `B` had 1 timeout at `300.08 s` and 1 full pass on isolated retry at `287.19 s` with review/repair skipped at cap), while `A` won `OD-H10` (`+50.00 pp` on the 2-task `OD-H09/H10` stratum).
  - **Dynamic & Adaptive Organization (`H1, H6, H7, H8` Not Supported)**:
    - Primary **`E` (`adaptive_org` `high`)** and **`D` (`dynamic_org_high`)**: **`0/12 (0.0%, `Δ = −75.00 pp` vs A and B)`** in Equal-Budget (`13` cap stops + `11` local planning timeouts, `0` admitted plans), **`0/6`** in Practical 600s (`D`), and **`0/16`** in Gate 3 planning (`matched` and `extended` `high`).
    - **`C` (`dynamic_org_low`)**: **`7/12 (58.3%, `Δ = −16.67 pp` vs A and B)`** overall (`40.94 s`, `35,251` tokens across all 12, including 4 unadmitted cells). All **12/12** initial `C` proposals on `held_out` selected 1-node `direct` (`0` `handoff_artifacts`): `8/12` were admitted (`8/8` of admitted) and `4/12` were rejected (`OD-H03, H04, H09` for unsupported `org.nodes[0].required_fields` and `OD-H10` for file/test-write scope rules — `C` did not attempt multi-node decomposition on `held_out`). On the **8 common `direct`-admitted tasks**, `A`, `B`, and `C` each passed `7/8` at **`18,623` / `33,056` / `29,115` tokens** and **`21.96 s` / `71.20 s` / `44.96 s`** (`C` saved `11.92%` tokens and `36.86%` time vs `B`, while costing more than `A`).
    - Exploratory **`E′` (`adaptive_org` `low`, `23cd4cf47fa7`)**: **`5/12 (41.7%, `−33.33 pp` vs A/B)`** (`9/12` admitted); `OD-H09` requested a redesign (`2,782` tok, `70.21 s`) that was **`not_admitted`** (`0` executed revisions, `0` rescues).
    - **Mixed `20B(high) → 7B` (`ff9593565051`)**: **`0/6` vs `0/6` for same-model `D`** (`0` successes/min in both, `160.77 s` vs `142.66 s`; `6` `7b` evictions `2.17–3.28 s`, `6` unmeasured `20b` timeouts, `0` `7b` worker calls, `0` `20b→7b` return switches — conjunctive `H7` failed).
- **Recommended Transfer to Mini Hivo**:
  1. **Ready for integration**: Integrate the `v2` harness bundle (`V5` verbatim unnumbered fenced source injection in tool-less planner/reviewer prompts, pinned `(model, num_ctx, num_gpu, use_mmap)` residency, and `think="low"` at `T=0` for `gpt-oss:20b`), and keep **`single_agent_v2` (`direct`) as the default execution path** (`75.0%` at `1.312` passes/min vs `0.440` for unconditional `fixed_hivo_v2`).
  2. **Rejected**: Do **not** transfer `think="high"` at `T=0` (`0%` across Gate 3 and Gate 8) or autonomous raw-JSON `OrganizationSpec` generation as a default router (`−16.67 pp` vs baselines).
  3. **Untested hypothesis (requires dedicated Lab validation before transfer)**: Restricting a lightweight pattern selector to choose only a pattern label (`direct` vs **host-compiled** AST `sequential_pipeline` / `impl_and_review` templates) so host code owns all node/scope/handoff schemas (note that `A ∪ B = 10/12` is an oracle hindsight bound, not an evaluated router).
