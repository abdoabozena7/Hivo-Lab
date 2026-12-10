# Reference Repository Research & Provenance

All reference repositories were verified directly against their GitHub source code (not just READMEs) during Gate 0. No code is copied wholesale; every technique studied in Hivo Lab is re-implemented from scratch in minimal, explicit Python.

## 1. Main Target Project (Read-Only Reference)

- **Repository**: `abdoabozena7/mini_hivo`
- **Verified Commit**: `b0200d0aa3e4d8647c25535546b3cc7c2dcf10ac` (2026-12-04)
- **Relevant Source Files Inspected**:
  - `hivo/tools/protocol.py` — Implements a 3-mode `ToolProtocolAdapter` (`native`, `grammar_json` with JSON Schema + GBNF grammar builder, `xml_tags` with `<tool_call>{...}</tool_call>`).
  - `hivo/tools/edit_strategies.py` — Implements swappable edit tools (search-and-replace, unified diff, hashline) with post-edit syntax sensors and refreshed hashline windows.
  - `hivo/hybrid/local_plan.py` — Executes a host-authored local DAG where only host checks grant acceptance.
- **Role in Hivo Lab**: Read-only baseline target. Hivo Lab never modifies `mini_hivo`; proven mechanisms are evaluated independently here and documented in `TRANSFER_REPORT.md`.

## 2. Reference Repositories Inspected

### 2.1 `itayinbarr/little-coder` — Small-Model Harness Optimization
- **Verified Commit**: `89d4fa0af864230527ab75d12604ed0eb320e6df` (2026-09-18)
- **License**: Apache License 2.0 (includes `NOTICE` file; any derivative code would require preserving Apache 2.0 + NOTICE, though Hivo Lab only studies the conceptual mechanism and implements from scratch).
- **Relevant Source Files Inspected**:
  - `.pi/extensions/output-parser/parser.ts`
  - `.pi/extensions/tool-gating/index.ts`
- **Original Problem**: Small local models frequently emit malformed JSON or leak tool calls as plain text (fenced blocks, `<tool_call>` tags, or bare JSON objects) instead of valid native tool calls, or call tools outside the allowed subset.
- **Core Mechanism**:
  1. Pure-function JSON repair (`escapeNewlinesInJsonStrings`, trailing-comma removal, unquoted-key fix, missing-brace completion, brace-balanced object extraction).
  2. Known-tool filtering (`filterKnownTools`) so prose objects with `"name"` fields are not misread as tool calls.
  3. Explicit allowed-tool gating (`tool-gating/index.ts`) blocking unpermitted tools with a structured reason.
- **Our Simplified Implementation (Experiment 1)**:
  - Keep tool protocol comparison clean and controlled across three distinct protocols:
    - **A (Native)**: Ollama/OpenAI native `tools` field.
    - **B (Structured JSON)**: Ollama `format` JSON Schema constraint forcing `{"tool": ..., "arguments": ...}` or `{"final": ...}`.
    - **C (Simplified Text Protocol)**: Minimal `CALL tool_name {"arg": "val"}` / `<tool_call>` single-line protocol with brace-balanced JSON extraction and known-tool validation.
- **Differences & Limitations**: We intentionally do not include Liquid/LFM2 Pythonic call recovery or Pi extension hooks so the protocol effect is isolated cleanly.

### 2.2 `tiny-intelligence/localcoding` — Task Delegation & Model Routing
- **Verified Commit**: `788bade404d39fc50bc11274d3c5de5f769350da` (2026-07-23)
- **License**: **PolyForm Noncommercial License 1.0.0** (`Required Notice: Copyright (c) 2026 Paul Gernhardt.`). Noncommercial research/experimentation only; no code from `localcoding` is copied into Hivo Lab (concepts only).
- **Relevant Source Files Inspected**:
  - `supervisors/README.md`
  - `harnesses/README.md`
  - `local-architecture/local-lead-plan-check.json`
- **Original Problem**: Small local models stall or drift on multi-step coding tasks; mixing supervision with direct file editing blurs responsibility and hides supervisor compute cost.
- **Core Mechanism**: Advisory supervisors (local or cloud via OpenAI-compatible endpoints) produce structured routing/packet/handoff artifacts without directly editing files; local workers execute bounded task packets; harness validation owns acceptance.
- **Our Simplified Implementation (Experiment 2)**:
  - Compare three controlled strategies on multi-file coding tasks:
    - **A (Direct Small)**: Small worker model solves the full task directly.
    - **B (Symmetric Decomposition)**: Same small model decomposes the task into a JSON subtask DAG and executes each subtask.
    - **C (Asymmetric Delegation)**: Stronger orchestrator model (`qwen2.5-coder:7b`) decomposes the task into file-scoped subtasks with dependencies and reviews/escalates failures, while the small worker (`qwen2.5-coder:1.5b`) executes each subtask. Orchestrator tokens and latency are recorded separately from worker usage.
- **Differences & Limitations**: No external Codex/OpenHands harness wrappers; all execution happens in-process against our isolated workspace tools for full observability.

### 2.3 `andreglegg/forge` — Local Coding Reliability
- **Verified Commit**: `6a6f728de1fe5a7d78e19e09db381dc52382ee37` (2026-11-16)
- **License**: Apache License 2.0 (includes `NOTICE`). Concepts studied only; clean-room Python implementation.
- **Relevant Source Files Inspected**:
  - `src/protocol.ts`
- **Original Problem**: Small local models fail edit turns disproportionately due to JSON escaping overhead (~8.6% of characters) and truncation, plus stale edits or ambiguous search matches landing in the wrong function.
- **Core Mechanism**:
  1. Decouple *what the model wants* (`ActionProposal` / `EditProposal`) from *how it encoded it* (native vs text codec).
  2. Require `expectedMatches` (default 1) so ambiguous search/replace fails explicitly instead of mutating the first match silently.
  3. Carry a `baseRevision` hash so edits against stale file state are rejected.
- **Our Simplified Implementation (Experiment 3)**:
  - Incorporate exact-match uniqueness checking (`expected_matches == 1`) and explicit failure categories (`not_found`, `ambiguous_match`, `parse_error`, `syntax_error`) in our Search-and-Replace baseline, and record codec/parse repairs explicitly.

### 2.4 `can1357/oh-my-pi` — Tool Design & Reliable File Editing
- **Verified Commit**: `fdd74723abf071737fbec3a381564773800760bf` (2026-12-08)
- **License**: MIT License (`Copyright (c) 2025 Mario Zechner`, `Copyright (c) 2025-2026 Can Bölük`, `Copyright (c) 2026 Stencil Labs, Inc.`). Concepts studied only; clean-room Python implementation.
- **Relevant Source Files Inspected**:
  - `crates/edit/src/modes/hashline/format.rs`
  - `crates/edit/prompts/hashline.md`
- **Original Problem**: Exact search-and-replace requires small models to reproduce multi-line existing code verbatim (prone to whitespace/indentation/escaping errors), while raw line numbers drift after edits.
- **Core Mechanism**: Display files with content-verified line tags (line number + short content hash / snapshot tag) and accept compact range/gap edit operations anchored by line number + hash so the model never has to re-type old code, and stale anchors are rejected deterministically.
- **Our Simplified Implementation (Experiment 3)**:
  - Format files as `LINE:HASH|content` (4-hex per-line hash of normalized line content).
  - Accept compact edit ops: `REPLACE start_ref end_ref` (inclusive range), `INSERT_AFTER ref`, `DELETE start_ref end_ref` where each ref is `line:hash`. Reject immediately if any line hash mismatches the current file on disk.
- **Differences & Limitations**: Omits syntactic-block `*` anchors, clipboard registers (`@name`), and file move/remove commands to isolate the core line+hash addressing benefit.

### 2.5 `Aider-AI/aider` — Architect / Editor Separation & Diff Formats
- **Verified Commit**: `5dc9490bb35f9729ef2c95d00a19ccd30c26339c` (2026-05-22)
- **License**: Apache License 2.0. Concepts studied only; clean-room Python implementation.
- **Relevant Source Files Inspected**:
  - `aider/coders/architect_coder.py`
  - `aider/coders/udiff_coder.py` (structure verified)
- **Original Problem**: Combining high-level reasoning/design with precise edit formatting in one model call degrades performance, especially when a stronger reasoning model is paired with a fast/cheaper editor model.
- **Core Mechanism**: `ArchitectCoder` generates an architectural change plan in freeform text, then instantiates a separate `editor_coder` running `editor_model` with `editor_edit_format` to translate the plan into concrete edits, tracking costs separately.
- **Our Simplified Implementation (Experiments 2 & 3)**:
  - Experiment 2 tests asymmetric planning (stronger local model plans subtasks) + worker execution (smaller local model edits/runs tests) with separate token/latency accounting.
  - Experiment 3 compares Search-and-Replace, Unified Diff, and Hashline under identical prompts, models, and verification.

### 2.6 `SWE-agent/mini-swe-agent` — Minimal Agent Execution & Evaluation
- **Verified Commit**: `04d809ceab9df28f9adaed044884180159172930` (2026-09-03)
- **License**: MIT License (`Copyright (c) 2025 Kilian A. Lieret and Carlos E. Jimenez`). Concepts studied only; clean-room Python implementation.
- **Relevant Source Files Inspected**:
  - `src/minisweagent/agents/default.py`
- **Original Problem**: Complex agent frameworks obscure failure causes and make controlled evaluation difficult to reproduce.
- **Core Mechanism**: A single ~100-line `step() -> query() -> execute_actions()` loop with explicit step/time/consecutive-format-error limits and full JSON trajectory serialization after every step.
- **Our Simplified Implementation (`core/runner.py`)**:
  - Explicit bounded event loop (`max_steps`, `max_retries`, `timeout_seconds`) emitting structured observable events (`input`, `model_request`, `model_response`, `tool_call`, `tool_execution`, `validation`, `result`) saved to SQLite/JSON.
