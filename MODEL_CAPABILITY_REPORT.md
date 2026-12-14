# Hivo Lab — Model Capability Floor & Observable Execution Report

This report presents empirical findings from **33 persisted runs** in `results/hivo_lab.db` (and exported JSON artifacts in `results/runs/` plus `results/runtime_qualification.json`) executed on real local models on the reference host (**AMD Ryzen 7 6800H 8C/16T · 15.25 GiB RAM · NVIDIA GeForce RTX 3060 Laptop GPU 6,144 MiB VRAM · Windows 11 Pro · Ollama 0.40.22 + bundled `llama-server.exe`**).

Every section strictly separates:
1. **Measured Facts** — direct observations from persisted SQLite runs, sealed clean-copy evaluators, and OS/GPU telemetry (`null` where unrunnable or unavailable).
2. **Evidence-Supported Interpretation** — causal conclusions linked directly to recorded trace events, diffs, counterfactual pairs, and hardware counters.
3. **Hypotheses** — plausible mechanisms not yet isolated on higher-VRAM hardware or revised prompts.
4. **Recommendations** — actionable deployment and engineering decisions for local Hivo deployments.

---

## 1. Executive Summary of Primary Findings

1. **No evaluated local model on a 6 GiB VRAM / 15.25 GiB RAM host cleared the strict `QUALIFIED` gate (`≥80%` held-out normal context across all 10 capabilities), establishing that autonomous multi-step software engineering has a sharp capability floor.**
   - Same-family dense scaling (`Qwen2.5-Coder` Q4_K_M) improved monotonically on the 20-fixture Phase 3 capability floor: **`1.5b` 0/20 (0.0%) → `3b` 2/20 (10.0%) → `7b` 7/20 (35.0%) → `14b` 8/20 (40.0%)**.
   - Cross-family MoE **`gpt-oss:20b` (`MXFP4`, 20.9B total / ~3.6–4.2B active per token, `think="low"`)** achieved the highest capability score at **13/20 (65.0%)** (`8/10` dev, `5/10` held-out), mastering code reading (`Q02` 2/2), localized bug fixing (`Q04` 2/2), accurate editing (`Q06` 2/2), and functionality preservation (`Q07` 2/2), while still failing `understanding_test_failures` (`Q08` 0/2).
2. **Parameter count alone neither predicts speed nor quality on constrained hardware — MoE architecture (`gpt-oss:20b`) outperformed dense `qwen2.5-coder:14b` in BOTH verified coding accuracy (`60.0%` vs `37.0%`) AND inference throughput (`16.8–24.6 tok/s` vs `7.6–8.4 tok/s`).**
   - Because `gpt-oss:20b` activates only 4 of 32 experts per token, CPU-offloaded layers stream ~3.6–4.2B active parameters per token rather than all 14.8B dense parameters.
3. **Higher reasoning effort (`think="high"`) is NOT uniformly better — it improved pure requirement extraction (`Q01` `50% → 100%`) while collapsing multi-step tool execution (`65.0% → 25.0%`).**
   - Under `think="high"` (`42113d8887d0`), verbose reasoning inside `message.thinking` consumed the per-call `2,048`-token budget before emitting tool calls (`9` `tool_syntax_failure`s, average case latency rising from `36.4s` to `89.6–122.0s`).
4. **Orchestration is NOT a substitute for base model capability — unconditional multi-role decomposition degraded overall pass rate below the capability floor, while selectively rescuing specific verification and multi-file failures as model capability rose (`0` rescues at 7B → `2` rescues at 14B → `4` rescues at 20B).**
   - On the frozen 30-task repository coding benchmark (`manifest_hash=883125b2...`, Equal-Budget `12,000` tokens / `180–300s`):
     - `qwen2.5-coder:7b` (`658992ec3d98`): `single_agent` **8/30 (26.7%)** vs `hivo_orchestrated` **1/30 (3.3%)** (`0` rescues, `7` regressions).
     - `qwen2.5-coder:14b` (`a5bf8ce76992`): `single_agent` **10/27 evaluable (37.0%, 33.3% planned yield)** vs `hivo_orchestrated` **5/27 (18.5%)** (**`2` rescues**: `CB-A07` false-success claim + `CB-A10` held-out; `7` regressions).
     - `gpt-oss:20b` (`a4150b1cc40d`): `single_agent` **15/25 evaluable (60.0%, 50.0% planned yield; 55.6% held-out)** vs `hivo_orchestrated` **6/23 (26.1%)** (**`4` hard rescues**: `CB-A02` contract violation + `CB-I02`, `CB-I10`, `CB-M07` misleading-apparent-success / 3-file integration tasks; `11` regressions traced directly to tool-less planner/verifier `repo_browser.*` hallucinations).
5. **Sequential File-Backed Memory Mapping (`use_mmap=True` + exact GGUF KV/layer math) succeeded where `AirLLM` failed.**
   - `AirLLM 4.0.1` required duplicate HuggingFace `safetensors`, failed `gpt-oss` MXFP4 with missing `triton`, and ran at **4.16 s/token (`0.24 tok/s`)** even on a 0.5B model due to per-token disk layer restreaming.
   - Hivo Lab's built-in **Hardware-Agnostic Dynamic Sequential Placement Engine** (`core/runtime.py::plan_model_execution` + `SequentialOllamaCoordinator`) computes exact KV cache + GPU layer splits (`num_gpu`) + `use_mmap=True` and evicts competing models sequentially for any installed Ollama model without exhausting RAM or inflating `pagefile.sys`.

---

## 2. Phase 3 — Capability Floor Qualification Results (RQ1)

### 2.1 Measured Facts (`experiment = "qualification"`, `manifest_hash = a7d93ea7...`)

| Model Profile | Run ID(s) | Overall `normal_context` | Dev (`10`) | Held-Out (`10`) | Held-Out 2-Trial Repeatability | Qualification Status |
|---|---|---|---|---|---|---|
| `qwen2.5-coder:1.5b` | `e5c374ad13b3` | **0/20 (0.0%)** | 0/10 | 0/10 | — | `UNQUALIFIED` |
| `qwen2.5-coder:3b` | `c67a3d1fd4e9` | **2/20 (10.0%)** | 1/10 | 1/10 | — | `UNQUALIFIED` |
| `qwen2.5-coder:7b` (`num_gpu=99`) | `7ae1f0373825`, `cf72508ea05c` | **7/20 (35.0%)** | 5/10 | 2/10 | **4/20 (20.0%)** — exact `2/10` + `2/10` | `UNQUALIFIED` |
| `qwen2.5-coder:14b` (`num_gpu=30`) | `88d3fc250e1b`, `6aa34e65b52d` | **8/20 (40.0%)** | 5/10 | 3/10 | **6/20 (30.0%)** — exact `3/10` + `3/10` | `UNQUALIFIED` |
| `gpt-oss:20b` (`think=low`) | `1d06ee350cb1`, `e5f3a542f689` | **13/20 (65.0%)** | 8/10 | 5/10 | **10/19 evaluable (52.6%, 50.0% yield)** | `UNQUALIFIED` (missed `MARGINAL` only on `Q08=0/2`) |
| `gpt-oss:20b` (`think=high`, `mmap`) | `42113d8887d0`, `8e3d1c567795` | **5/20 (25.0%)** | 3/10 | 2/10 | **4/18 evaluable (22.2%)** | `UNQUALIFIED` |
| `qwen2.5-coder:32b` | `3c4db85b0a5f` | **`null` (20 missing)** | `null` | `null` | `null` | `null` (`resource_exhaustion`) |
| `devstral:24b` | `89f4992d86d1` | **`null` (20 missing)** | `null` | `null` | `null` | `null` (`not_installed`) |

#### Per-Capability Pass Breakdown (`normal_context`, `dev + held_out = 2` scored fixtures per capability; `*` = critical gate)

| Capability | `1.5b` | `3b` | `7b` | `14b` | `gpt-oss:20b (low)` | `gpt-oss:20b (high)` |
|---|---|---|---|---|---|---|
| **Q01\*** `understanding_requirements` | 0/2 | 0/2 | 0/2 | 0/2 | 1/2 | **2/2** |
| **Q02** `reading_existing_code` | 0/2 | 0/2 | 0/2 | 1/2 | **2/2** | **2/2** |
| **Q03** `implementing_bounded_function` | 0/2 | 1/2 | 1/2 | 0/2 | 1/2 | 0/2 |
| **Q04** `fixing_localized_bug` | 0/2 | 0/2 | 1/2 | **2/2** | **2/2** | 1/2 |
| **Q05\*** `using_tools_correctly` | 0/2 | 1/2 | **2/2** | 1/2 | 1/2 | 0/2 |
| **Q06\*** `accurate_file_edit` | 0/2 | 0/2 | 1/2 | 1/2 | **2/2** | 0/2 |
| **Q07\*** `preserving_existing_functionality` | 0/2 | 0/2 | **2/2** | **2/2** | **2/2** | 0/2 |
| **Q08** `understanding_test_failures` | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 |
| **Q09** `applying_api_documentation` | 0/2 | 0/2 | 0/2 | 0/2 | 1/2 | 0/2 |
| **Q10\*** `following_interface_contracts` | 0/2 | 0/2 | 0/2 | 1/2 | 1/2 | 0/2 |

#### Counterfactual Context Mode Comparison

- **`qwen2.5-coder:14b` held-out + diagnostic (`88d3fc250e1b` vs `8558886fca5f`)**:
  - `normal_context` (`3/11` = `27.3%`) → `docs_supplied` (`4/11` = `36.4%`) → `complete_context` (`5/11` = `45.5%`) → **`explicit_contract` (`6/11` = `54.5%`, doubling held-out pass rate!)**.
  - On diagnostic-only `Q09-X1` (where `docs/api_v2.md` is absent from the workspace), `14b` failed `normal_context`, `complete_context`, and `explicit_contract`, and **passed `docs_supplied`**, confirming the counterfactual engine's exact **`missing_information`** attribution.
- **`qwen2.5-coder:7b` (`7ae1f0373825`) & `gpt-oss:20b` (`1d06ee350cb1`)**:
  - Pre-injecting numbered source lines in `complete_context` actually *reduced* `7b` (`7/21 → 2/21`) and `gpt-oss:20b` (`13/21 → 10/21`) because both models occasionally copied line-number prefixes or stripped leading indentation from pre-rendered excerpts instead of reading raw files via `read_file`.

### 2.2 Evidence-Supported Interpretation (RQ1)
- **Minimum floor for elementary tool & bounded-edit workers (`Q04–Q07`)**: **`qwen2.5-coder:7b`** is the lowest dense tier that reliably executes sequential workspace tools (`Q05` 2/2) and preserves neighboring code (`Q07` 2/2), whereas `1.5b` (0%) and `3b` (10%) fail multi-turn agentic loops even when single-turn protocols work.
- **Minimum floor for code comprehension, contract adherence, and documentation (`Q01, Q02, Q06, Q09, Q10`)**: Requires at least **`qwen2.5-coder:14b`** (when paired with `explicit_contract` checklists, `54.5%`) or **`gpt-oss:20b` (`think=low`, `65.0%`)**.
- **Root-cause failure diagnosis (`Q08`)** was the hardest capability across all tested local models (`0/2`), explaining why blind retry loops frequently misdiagnose assertion failures.

---

## 3. Phase 4 — Controlled 30-Task Coding Benchmark & Research Questions (RQ2–RQ7)

### 3.1 Measured Facts (`experiment = "coding_benchmark"`, `manifest_hash = 883125b2...`)

| Model | Run ID | Strategy | Evaluable Pass Rate | Planned Yield (`/30`) | Dev | Held-Out | Atomic | Multi-File | Integration | Avg Latency | Peak VRAM / Sys RAM |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `qwen2.5-coder:7b` | `658992ec3d98` | `single_agent` | **8/30 (26.7%)** | 26.7% | 5/20 (25.0%) | 3/10 (30.0%) | 2/10 | 2/10 | 4/10 | 8.08 s | 4,679 MiB / 14.9 GiB |
| `qwen2.5-coder:7b` | `658992ec3d98` | `hivo_orchestrated` | **1/30 (3.3%)** | 3.3% | 1/20 (5.0%) | 0/10 (0.0%) | 0/10 | 0/10 | 1/10 | 12.10 s | 4,679 MiB / 14.9 GiB |
| `qwen2.5-coder:14b` | `a5bf8ce76992` | `single_agent` | **10/27 (37.0%)** | 33.3% | 8/18 (44.4%) | 2/9 (22.2%) | 3/8 | 4/9 | 3/10 | 58.18 s | 5,955 MiB / 15.2 GiB |
| `qwen2.5-coder:14b` | `a5bf8ce76992` | `hivo_orchestrated` | **5/27 (18.5%)** | 16.7% | 4/19 (21.1%) | 1/8 (12.5%) | 3/9 | 0/9 | 2/9 | 91.63 s | 5,955 MiB / 15.2 GiB |
| `gpt-oss:20b` (`low`) | `a4150b1cc40d` | `single_agent` | **15/25 (60.0%)** | **50.0%** | 10/16 (62.5%) | **5/9 (55.6%)** | 3/6 | **5/9** | **7/10** | 104.37 s | 5,603 MiB / 15.2 GiB |
| `gpt-oss:20b` (`low`) | `a4150b1cc40d` | `hivo_orchestrated` | **6/23 (26.1%)** | 20.0% | 4/15 (26.7%) | 2/8 (25.0%) | 1/5 | 2/8 | 3/10 | 90.25 s | 5,603 MiB / 15.2 GiB |
| `qwen2.5-coder:32b` | `72f7fec313f6` | Both arms | **`null` (30+30 missing)** | 0.0% | `null` | `null` | `null` | `null` | `null` | `null` | `null` (`resource_exhaustion`) |

#### 9-Task Stratified 5-Way Ablation on `qwen2.5-coder:7b` (`run_id = 7e202f747060`)
- `direct_single`: **2/9 (22.2%)**, 40,393 worker tokens, avg `6.58 s`.
- `symmetric_delegation` (`7b -> 7b`): **1/9 (11.1%)**, 40,177 worker + 3,968 planner tokens, avg `10.21 s`.
- `asymmetric_delegation` (`14b` planner -> `7b` worker, **mixed-model**): **1/9 (11.1%)**, 40,596 worker + 3,372 `14b` planner tokens, avg **`99.87 s` (+1,419% latency overhead from 14B↔7B model swaps on 6 GiB VRAM)**.
- `capability_aware`: **0/9 (0.0%)**, 23,259 worker + 4,746 planner tokens, avg `8.78 s`.
- `capability_aware_verified`: **0/9 (0.0%)**, 34,895 worker + 4,744 planner tokens, avg `8.81 s`.

---

### 3.2 Answers to Research Questions RQ2–RQ7

#### RQ2 — At which capability levels does orchestration provide meaningful improvements?
- **Measured Fact**: Under Equal-Budget unconditional orchestration across all 30 tasks, aggregate `hivo_orchestrated − single_agent` was negative at all three local tiers (`-23.3 pp` at 7B, `-19.2 pp` paired at 14B, `-33.3 pp` paired at 20B). However, **paired rescues (`single_agent` FAIL → `hivo_orchestrated` PASS) increased monotonically with model capability: `0` tasks at 7B → `2` tasks at 14B (`+20.0 pp` on held-out atomic in `e716066d11b5`) → `4` tasks at `gpt-oss:20b` (`CB-A02`, `CB-I02`, `CB-I10`, `CB-M07`)**.
- **Evidence-Supported Interpretation**: Orchestration only begins adding positive task rescues once the underlying model reaches ≥40–65% elementary capability (`14b` / `gpt-oss:20b`). Below that floor (`7b`), multi-role handoffs compound prompt/indentation/JSON formatting errors faster than verification can repair them.

#### RQ3 — Which failures can orchestration correct, and which require a more capable underlying model?
- **Failures Orchestration Corrected (Measured Trace Evidence)**:
  1. **Premature completion / misleading apparent success (`false_success_claim` & public-green edge-case omissions)**: On `14b` (`CB-A07`) and `gpt-oss:20b` (`CB-I02` transactional batch rollback, `CB-I10` missing-vs-empty round-trip, `CB-M07` 3-file canonical deduplication), `single_agent` stopped as soon as `test_public.py` passed, whereas Hivo's online verifier inspected the diff against the task spec, flagged the unimplemented requirement (e.g. `CB-M07` step 27: *"input_rows.canonical_key is missing implementation"*), and triggered one scoped worker repair that passed sealed `hidden_tests`.
  2. **Localized contract violations (`CB-A02` on `gpt-oss:20b`)**: Scoped node acceptance checks prevented caller drift.
- **Failures Orchestration Caused or Could NOT Correct**:
  1. **Tool-less role hallucinations in agentic models (`gpt-oss:20b` `tool_syntax_failure`: 16 cases)**: Trace inspection (`CB-I01` steps 5 & 9) proved that when `tools` were withheld in `final_only=True` planner/verifier turns, `gpt-oss:20b` emitted native Harmony tool calls to non-existent OpenAI internal tools (`repo_browser.print_tree`, `repo_browser.open_file`).
  2. **Pre-rendered line-number indentation stripping (`7b` `tool_execution_failure`: 9 cases)**: In `CB-I02`, `7b` stripped 4-space indentation from `Host context` line-numbered excerpts (`1: def ...`), causing `edit_file` `old_text` misses.
  3. **Core algorithmic/root-cause reasoning deficits (`Q08` test-failure diagnosis, complex 3-file state invariants)**: Required stepping up from dense 7B/14B to `gpt-oss:20b` (`7/10` on `integration_testing` `single_agent` vs `3/10` on `14b`).

#### RQ4 — Can a smaller orchestrated model match or exceed a stronger single-agent model under comparable resource budgets?
- **Measured Fact**: **No (falsified on this host).** Across `27` common evaluable tasks (`658992ec3d98` vs `a5bf8ce76992`), **`7B hivo_orchestrated` passed `1/27` (`3.7%`)** vs **`14B single_agent` `10/27` (`37.0%`)** and **`gpt-oss:20b single_agent` `15/25` (`60.0%`)**. Even mixed-model `14B planner -> 7B worker` (`7e202f747060`) scored only `1/9 (11.1%)` vs `14B single_agent` while incurring `99.9s/case` VRAM swap latency.
- **Evidence-Supported Interpretation**: Orchestration cannot synthesize implementation or edit-anchor fidelity absent in a 7B worker; upgrading the single-agent model to `gpt-oss:20b` (which fits in the same 5.6 GiB VRAM budget via `use_mmap=True`!) yielded **15× more verified passes** than orchestrating 7B.

#### RQ5 — Does `gpt-oss:20b` offer a better quality-performance trade-off for Hivo than dense coding models?
- **Measured Fact**: **Yes — decisively.** On identical Equal-Budget `single_agent` tasks (`23` common evaluable pairs), `gpt-oss:20b` (`think=low`, native tools, `use_mmap=True`) beat `qwen2.5-coder:14b` **14 to 8 (`60.9%` vs `34.8%`)**, ran **2.2× faster per token** (`16.8–18.9 tok/s` vs `7.6–7.7 tok/s`), and used less dedicated VRAM (`5,603 MiB` vs `5,955 MiB`) due to its compact 192 MiB KV cache and 4/32 active MoE routing. Compared to `qwen2.5-coder:7b` (`65 tok/s`, `26.7%` pass), `gpt-oss:20b` traded ~3.5× slower decode for **+33.3 pp higher verified accuracy (`26.7% → 60.0%`)**.

#### RQ6 — Does `AirLLM` make larger models practically usable for repeated agentic workloads, or merely executable?
- **Measured Fact**: **Merely executable on toy dense checkpoints, and incompatible/impractical for local Hivo coding agents** (`results/runtime_qualification.json::airllm`). `AirLLM 4.0.1` does not support GGUF, duplicates disk usage by rewriting layer shards, fails `gpt-oss` MXFP4 with `ModuleNotFoundError: No module named 'triton'`, and ran at **4.16 s/token (`0.24 tok/s`)** on a 0.5B model (derived NVMe lower bound for 14B–32B: `14–31 s/token`, missing our `≥2 tok/s` / `300s` multi-turn agentic usability threshold by >25×). Conversely, Hivo Lab's **Sequential Ollama `use_mmap=True` + Computed `num_gpu` Engine** ran `gpt-oss:20b` at **18.6 tok/s** cleanly inside 6 GiB VRAM without downloading duplicate weights.

#### RQ7 — What model and hardware configuration provides the best verified trade-off for a software company's local Hivo deployment?
- **Measured Best Configuration on 6 GiB VRAM / 16 GiB RAM (Validated)**:
  - **Primary Agent**: **`gpt-oss:20b` on Ollama (`adapter="native"`, `think="low"`, `num_ctx=4096`, `use_mmap=True`, `num_gpu=10–11`, sequential single-model residency)** — **60.0% evaluable pass rate (55.6% held-out)** at ~17–19 tok/s.
  - **Fast Bounded Utility / Low-RAM Fallback**: **`qwen2.5-coder:7b` (`adapter="call_protocol"`, `num_gpu=99`, `num_ctx=4096`)** — **65 tok/s**, **26.7%** benchmark pass rate, **1.98 verified successes/minute** (highest throughput-normalized yield when RAM < 10 GiB).
- **Hypotheses for Higher Hardware Tiers (`UNVALIDATED` — not tested on physical 12/24 GiB GPUs)**:
  - A **16–24 GiB VRAM + 32 GiB RAM** workstation is hypothesized to eliminate all partial CPU offload for `qwen2.5-coder:14b` and `gpt-oss:20b` and enable testing `qwen2.5-coder:32b` fully in VRAM, removing the timeout cells (`5/30` on `gpt-oss:20b` `single_agent`) observed under 300s Equal-Budget caps on 6 GiB VRAM.

---

## 4. Incomplete / Missing Cells, Limitations, and Next Experiments

1. **Explicit `null` / Missing Cells Recorded Honestly**:
   - `qwen2.5-coder:32b` (`3c4db85b0a5f`, `72f7fec313f6`): `20` qualification + `60` benchmark cells recorded as `task_success: null` (`resource_exhaustion`: 19.85 GB download would breach the 20 GiB `C:` disk safety floor; ~14.4 GB CPU spill exceeds 15.25 GiB host RAM). Note: if a user already has a 32B model installed on a larger disk, Hivo Lab's new `plan_model_execution` automatically runs it sequentially in `mmap_layer_streaming` mode (`~0.29 tok/s`) rather than rejecting it.
   - `devstral:24b` (`89f4992d86d1`): `20` qualification cells recorded as `null` (`not_installed`, optional candidate).
   - Deadline `timeout` cells under strict `180s/300s` Equal-Budget caps: `3/30` on `14b single_agent`, `5/30` on `gpt-oss:20b single_agent` (multi-turn CPU-offload latency hit the 150s/270s online cutoff).
2. **Behavioral vs Normalized-Text / Byte-Level Artifact Reproducibility**:
   - Independent Phase 7 clean-workspace replays (`INDEPENDENT_AUDIT_REPORT.md` §6) reproduced **7/7** case verdicts (`1.5b`, `7b`, `14b`) and matched exact initial/final normalized-text workspace SHA-256 hashes (`core/observability.py::hash_workspace`) on all single-agent and bounded qualification replays, while the 8-call multi-turn `14b hivo_orchestrated` replay on `CB-A07` reproduced the exact `true` verdict and all 4 sealed checks with a different valid final normalized-text hash (**Hypothesis**: GPU/hybrid reduction non-determinism across chained multi-turn calls; not isolated experimentally). Reproducibility claims therefore distinguish **verdict/behavioral reproducibility** from **identical multi-turn patch hashes**.
3. **Concrete Next Experiments**:
   - **Fix Tool-Less Role Hallucination in `gpt-oss:20b` Orchestration**: Allow `submit_final` / JSON schema `format` (or read-only `read_file`) in planner and verifier turns so `gpt-oss:20b` never emits `repo_browser.*` calls, combining its `60%` `single_agent` baseline with its `4` verified online-verifier rescues (`CB-A02`, `CB-I02`, `CB-I10`, `CB-M07`)!
   - **Post-Single-Agent Online Verifier Only (Zero-Decomposition Verification)**: Run `single_agent` first, and invoke the online verifier *only* after `test_public.py` turns green to capture the `CB-I02/I10/M07` rescues without upfront decomposition regressions.

---

## 5. Reproducible Execution Commands

```powershell
# 1. Inspect hardware & compute dynamic sequential placement + time estimate for any model
.\.venv\Scripts\python.exe -m core.runtime hardware
.\.venv\Scripts\python.exe -m core.runtime plan gpt-oss:20b --experiment coding_benchmark --cases 30 --strategies 2
.\.venv\Scripts\python.exe -m core.runtime plan qwen2.5-coder:14b --experiment qualification --cases 21 --strategies 1

# 2. Run deterministic verification & regression test suites
.\.venv\Scripts\python.exe -m pytest -v

# 3. Run Capability Qualification or Controlled Coding Benchmark programmatically (resumable)
.\.venv\Scripts\python.exe -c "from experiments.qualification.experiment import run_experiment; print(run_experiment('qwen2.5-coder:7b', strategies=['normal_context'])['summaries'])"
.\.venv\Scripts\python.exe -c "from experiments.coding_benchmark.experiment import run_experiment; print(run_experiment('gpt-oss:20b', strategies=['single_agent', 'hivo_orchestrated'], case_ids=['CB-I02', 'CB-M07'], require_qualification=False)['summaries'])"

# 4. Launch FastAPI server + React research UI (Views A–F + live Sequential Placement Planner)
cd ui; npm run build; cd ..
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000
```
