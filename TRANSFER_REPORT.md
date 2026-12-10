# Mini Hivo Transfer Report

This report synthesizes **measured, reproducible experimental evidence** collected in Hivo Lab on local hardware (NVIDIA GeForce RTX 3060 Laptop GPU 6144 MiB, Ollama local runtime, `num_ctx=4096`, `temperature=0.0`) to guide selective transfer into [abdoabozena7/mini_hivo](https://github.com/abdoabozena7/mini_hivo).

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
