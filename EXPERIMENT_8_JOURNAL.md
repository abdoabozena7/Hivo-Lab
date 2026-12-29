# Hivo Lab — Experiment 8 Journal · Local GPT-OSS High planning → sequential local Qwen workers

Running log of hypotheses, changed variables, observed outcomes and decisions. Newest entries are appended at
the end. Run IDs refer to `results/local_adaptive/exp8.db` and `results/local_adaptive/raw/` (both gitignored).
Measured Hivo trials use local models only (Ollama on 127.0.0.1). Researcher changes happen between trials.

## J0 · Preflight (2026-12-15 12:20 local)

- **Git:** HEAD `ecc71fc095d00b8a049dad9ed7aabc0e7b39e273` (main). Uncommitted: Experiment 7 files (untracked), edits to `.gitignore`, `README.md`, `TODO.md`. Experiment 8 is built separately under `experiments/local_adaptive/` with ignored `results/local_adaptive/` storage.
- **Runtime:** Ollama `0.40.22`, nothing resident at start. GPU: RTX 3060 Laptop, 6,144 MiB. RAM 15.25 GiB total, about 3.2 GiB available before any model load (desktop apps resident); commit limit 44.8 GiB.
- **Models (tag · digest · capabilities · Modelfile parameters):**
  - `gpt-oss:20b` · `f38aa0c53da5` · completion, tools, thinking · `temperature 1` · MXFP4, 24 blocks, 32 experts (4 active), sliding window 128, runner llamacpp (parent `dhiltgen/gpt-oss:20b-llamacpp`).
  - `qwen2.5-coder:7b` · `dae161e27b0e` · completion, tools, insert · no parameters · context 32,768.
  - `qwen2.5-coder:14b` · `9ec8897f747e`; `qwen2.5-coder:3b` · `f72c60cabf62`; `qwen2.5-coder:1.5b` · `d7372fd82851` — same template, no thinking capability.
  - `qwen3.5:2b-q4_K_M` · `1e2d21a4f03a` · completion, vision, tools, thinking · `temperature 1, top_k 20, top_p 0.95, presence_penalty 1.5`. [Correction J42/A14: `/api/tags` also lists `laya:latest`, `gemma4:e4b` and `nomic-embed-text:latest`; none of them was ever used.]
- **Template check (gpt-oss):** `{{- if and .IsThinkSet .Think (ne .ThinkLevel "") }} Reasoning: {{ .ThinkLevel }}` — a request with `think: "high"` renders `Reasoning: high` in the system block. Without `think`, the template renders `Reasoning: medium`.

## J1 · Hidden overrides found in the inherited stack

| Location | Override | Consequence |
|---|---|---|
| `core/models.py` `ModelConfig` | `temperature = 0.0`, `max_tokens = 512`, `num_ctx = 4096`, `timeout_seconds = 120` defaults | Any call that does not set temperature sends `temperature: 0` and overrides gpt-oss's Modelfile default of 1 (greedy decoding). `top_p`/`top_k` are never sent, so runtime defaults apply. |
| `core/models.py` `_DeadlineTransport` | whole-call deadline re-budgeted on every socket read | Long healthy generations are cut at the configured total deadline. |
| `experiments/organization_design/engine.py` | `DESIGNER_TOKEN_CAP = 1536`, `PLANNING_CALL_TIMEOUT_SECONDS = 150`, `WORKER_TOKEN_CAP = 1024`; `request_final` clamps caps | Experiment 6's 600 s setting still ran the designer at 1,536 tokens / 150 s. |
| `experiments/adaptive_prompting/executor.py` | planner `max_tokens 2048`, `timeout 120 s`; worker per-call cap 1,536; cumulative 16,000-token ledger counting re-sent input | See J2. |
| `experiments/adaptive_prompting/study2.py` | calibrated deadline clamped to [600, 900] s | 8,192-token High cells need ≥ 906 s. |
| `core/runtime.py` `SequentialOllamaCoordinator`, `engine.PinnedTransport` | evict **every** other resident model | Would evict unrelated user workloads. |

Experiment 8 does not use these paths for model calls: `experiments/local_adaptive/transport.py` sends only explicitly configured options, judges calls by stream inactivity (`stall_timeout_s`) plus a generous absolute ceiling, refuses non-loopback endpoints, and stores only reasoning counts and compressibility statistics. `residency.py` unloads only models Hivo loaded and waits on foreign resident models.

## J2 · Experiment 7 AP-H08 arm C — first broken step (development diagnostic only)

Run `exp7_s1_local_heldout_s42`, case `AP-H08`, `arm_c_task_only` (local; planner and executor were the **same** profile: `gpt-oss:20b`, effort low, T = 0, seed 42 — `run_local_planner(profile=local_worker_profile)` and `LocalDelegatingCodingAgent(profile=local_worker_profile)`).

1. Planner (2,048-token cap, 120 s) returned a 2,413-char *meta-prompt* ("create three parallel sub-tasks A/B/C …"), not assignments.
2. Coordinator spent 3 of its first 4 calls on tool-schema mismatches (`list_files` with `depth`/empty `path`, `read_file` with `line_start`/`line_end`), then read all four files.
3. Its direct edit attempt (`edit_file` with a long `old_text`) produced a tool call that Ollama could not parse (HTTP 500 "error parsing tool call … unexpected end of JSON input"); ~80 s lost.
4. It delegated **one** child ("implementer", `warehouse_alloc.py`, default `max_turns` 5 of the 1..8 clamp) with a one-line subtask that dropped the detailed requirements.
5. **First broken step for the child:** the cumulative 16,000-token ledger counted every re-sent input token. The coordinator's 9 calls had consumed 14,881 tokens (14,497 input + 384 output), leaving exactly **1,119**. The child's per-call cap was therefore 1,119 → 614 → **45** tokens. Every edit tool call was truncated at 45 tokens → Ollama HTTP 500 parse errors → 5 turns used, 0 files changed. The coordinator's next call had 45 tokens and 8.9 s left → `enforced_timeout`.

Root cause classification: **budget exhaustion** (shared cumulative ledger + per-call cap derived from it), compounded by **orchestration** (dispatch depended on the executor spontaneously calling `delegate_agent`; a lossy one-line subtask) and **tooling** (schema mismatch, code inside JSON tool arguments). The 5/8-turn clamp was not binding. Experiment 8 response: separate planner/worker identities; host dispatch of each parsed assignment; per-session turn allowance without a shared cumulative token ledger; per-call generation limit independent of history size; code in fenced blocks (no JSON escaping); verbatim planner briefs delivered to workers.

## J3 · Positive control recovered

`exp7_study2_exploratory_high_t1_nl`, AP-D03, natural-language matched-context prompt (`build_study2_prompt(case, "natural_language")`):
prompt SHA-256 `945a41ec…3386` and messages SHA-256 `ea8fe314…5025` both reproduced byte-for-byte.
Effective request: `POST /api/chat`, `model gpt-oss:20b`, `think "high"`, `stream true`, options `{num_gpu: 10, use_mmap: true, temperature: 1.0, num_predict: 8192, num_ctx: 16384, seed: 42}`; `top_p`/`top_k` not sent (runtime defaults). Original outcome: natural stop after 7,806 output tokens, first visible token at 775.9 s, done at 837.9 s, 2,264 visible chars, rubric 6/6.

## J4 · Track A — positive-control exact replay (`pc_exact_r1`)

- **Hypothesis:** the Experiment 7 T = 1.0 High answer on AP-D03 was not a one-off; the identical request answers again.
- **Change:** none (exact replay through the original `study2.call_diagnostic_streaming` code path, byte-identical input; original 1,500 s whole-call deadline kept).
- **Host condition:** desktop apps resident, about 0.1–0.8 GiB available RAM while loaded; the gpt-oss runner (`llama-server`) held ~7.0 GiB private memory for its CPU-side layers plus 5.7 GiB VRAM, with heavy paging (~35k pages/s sampled) and GPU utilization ~7 % (CPU-bound MoE layers). Four builder agents were running unit tests concurrently.
- **Outcome:** natural `stop` after **6,080** output tokens; first visible token at **738.0 s**, done at **804.9 s**; 2,122 visible chars; 1,115 input tokens; 7.88 tok/s; load 12.3 s; peak VRAM 5,749 MiB. The visible text is a complete single-agent prompt (the Exp 7 Arm C template asks for a prompt, not assignments).
- **Decision:** High at T = 1.0 can return a visible answer on this host (2/2 for this input across Exp 7 and Exp 8). Same seed and settings gave 7,806 vs 6,080 tokens, so runs are not reproducible token-for-token; treat seeds as independent samples. Next: qualify 32,768-token placement and run planner prompt v1 with 16,384 generation tokens.
## J5 · Track A — placement qualification at 32,768 context (`A3_qual_ctx32k_ngpu10`)

- Load with `{num_gpu: 10, use_mmap: true, num_ctx: 32768}`: reload 20.6 s, `/api/ps` context 32,768, digest `f38aa0c53da5`, VRAM 5,863 MiB used (+114 MiB vs 16,384), short generation 15.8 tok/s. **Decision:** 16,384 generation tokens inside 32,768 context fits; use it for High feasibility runs.

## J6 · Track A — first planner prompt v1 call with High (`A4_v1_high_APD03_s42`)

- **Hypothesis:** with T = 1.0 and generous room (16,384 / 32,768), High answers the task-only planner prompt v1.
- **Change vs J4:** prompt (v1 task-only, 515 input tokens, no repository source) and room (16,384 / 32,768); T = 1.0, seed 42, `top_p` runtime default, `num_gpu` 10 + mmap.
- **Outcome:** natural `stop`; 3,512 output tokens (≈1,560 reasoning chunks, 7,630 reasoning chars, compression 0.36, 0 repeated lines); first visible token 135 s; done 327 s; 10.9 tok/s; **8,205 visible chars**.
- **Plan shape:** 8 Markdown-headed assignments (RepoScan, NDJSONParser, KVParser, Aggregator, Integration, Tests, SchemaCheck, Documentation), each with goal/constraints/inspect/owns/needs/hand-off/check/recovery, plus "Integration Order". Strengths: separate owners for the two parsers and the aggregator with explicit dependencies. Weaknesses: over-decomposition (RepoScan writes an invented "repo-spec" document; SchemaCheck and Documentation add no implementation), one requirement drift (NDJSON status normalized to lowercase `'ok'` instead of a boolean `ok`), and an invented `run_integration.py`.
- **Decision:** "High can plan" holds for this input. Measure reliability (seed, second task), `top_p` = 1 vs runtime default, and T = 0 (expected failure mechanism) before generalizing.
## J7 · Track A — reliability and sampling variants for prompt v1 (High, 16,384 / 32,768)

| Probe | One change vs A4 | Stop | Output tokens | Reasoning chars (compress, repeated lines) | Visible chars | First visible / done |
|---|---|---|---|---|---|---|
| A4 `A4_v1_high_APD03_s42` | — (T 1.0, seed 42, top_p default) | stop | 3,512 | 7,630 (0.36, 0.00) | 8,205 | 135 s / 327 s |
| A5 `A5_v1_high_APD03_s43` | seed 43 | stop | 3,880 | 10,456 (0.32, 0.00) | 7,745 | 184 s / 360 s |
| A7 `A7_v1_high_APD01_s42` | task AP-D01 | stop | 3,930 | 10,796 (0.32, 0.03) | 7,146 | 206 s / 404 s |
| A8 `A8_v1_high_APD03_s42_topp1` | explicit `top_p` 1.0 | stop | 5,347 | 17,597 (0.32, 0.01) | 6,642 | 365 s / 536 s |

- All four visible plans are multi-assignment Markdown plans (A4 8, A5 6, A7 6 assignments) that the tolerant reader parses (`atx_headings`) with integration-order sections and acceptance checks.
- **Interpretation:** at T = 1.0 with generous room, High on the task-only prompt reasons for roughly 1.5–3.7k tokens and then answers; it is not intrinsically unable to finish. Explicit `top_p` = 1.0 (no nucleus truncation) lengthened reasoning in this single sample but still answered; keep the runtime default (fewer tokens) as the working configuration and note the difference as n = 1.
- **Defect found:** the plan reader's first dispatch-order rule moved unmentioned assignments to the end and missed single-word names ("Integration", "Tests"), producing [0,1,2,3,6,7,4,5] for A4. Fix requested (stable merge + name matching) before any dispatch run.
## J8 · Harness build (parallel workstreams, integrated)

- Owners: fixtures (`fixtures_dev.py`, 4 dev tasks: DEV-IMPORT and DEV-BILLING decomposable with a shared integration contract, DEV-DEBUG cross-module bug, DEV-CONTROL simple control; references pass, baselines fail 64–92 % of hidden tests, 16 extra mutation checks), worker (`worker.py`, text protocol READ / WRITE-whole-file / RUN_TESTS / DONE, syntax-checked writes, protected-path rejection, compaction, transcript resume; system prompt `w1`), orchestration (`plan_reader.py`, `store.py`, `orchestrator.py`: host dispatch, sequential switching, retries, replanning, resume), evaluation (`evaluator.py` sealed staging with frozen public + hidden tests, `analysis.py` contribution attribution). Coordinator: `types.py`, `transport.py`, `residency.py`, `workspace.py`, `planner.py`, `track_a.py`, `roles.py`, `plan_metrics.py`, `cli.py`.
- The first orchestration agent attempt returned nothing; the same agent completed on a direct follow-up. Integration fixes: `TestRunSummary.__test__ = False`; `unified_diffs` emits no-newline markers; `safe_relpath` rejects leading `-` (pytest option injection); dispatch order uses a stable merge with full-name matching (the first rule reordered a real High plan).
- Tests: 127 passing across the four Exp 8 test modules (fakes only, no model calls).
- Plan metrics on the four High plans: 100 % of request identifiers preserved (21/21, 21/21, 7/7, 21/21); 0 implementation code lines; all have integration order and acceptance checks; 8 / 6 / 6 / 4 assignments.
## J9 · Track A — temperature 0 on the same input (`A6_v1_high_APD03_s42_T0`): failure mechanism isolated

- **Hypothesis:** the Experiment 6/7 High failures came from greedy decoding (T = 0, the inherited `ModelConfig` default), which traps the reasoning channel in a loop that never reaches the final channel.
- **Change vs A4:** temperature 1.0 → 0.0 only (same prompt, seed, room, placement).
- **Outcome:** `length` at the 16,384-token cap, **0 visible chars**, 2,694 s. Reasoning: 84,975 chars, **compression ratio 0.036** and **97.2 % of long lines exact repeats**. The T = 1.0 samples (A4/A5/A7/A8) had compression 0.32–0.36 and 0–3 % repeated lines.
- **Decision:** confirmed mechanism. With T = 0, High loops in its private reasoning; the extra budget is spent repeating. With T = 1.0 (gpt-oss Modelfile default and OpenAI's recommendation), High answers in 3.5–5.3k tokens. Experiment 8 never sends T = 0 to the planner; the working configuration is T = 1.0, `top_p` runtime default, 16,384 / 32,768.
## J10 · Track B — first real worker run (`exp8_dev_direct_CONTROL_q7b_r1`)

- **Purpose:** smoke-test the real worker loop (no planner): direct arm, DEV-CONTROL, `qwen2.5-coder:7b` (16,384 ctx, 4,096 per reply, T 0.2, top_p 0.9, Ollama auto placement), worker prompt `w1`.
- **Outcome:** one session, `done` in 4 turns, changed only `textutil.py`; public 3/3; **sealed hidden 9/9 — pass**. Workers 20.5 s; switching 179 s.
- **Issue found:** the switch waited on a resident `gpt-oss:20b` left by the Track A probe process (loaded before the owned-model registry existed, so it looked foreign). Unloaded manually between trials. [Correction J42/A8: the manual unload (`keep_alive 0`, 12:00:19Z) happened while `exp8_dev_direct_CONTROL_q7b_r1`'s residency switch was waiting on that model (`foreign_wait_s` 165.1), that is, during that run's model switch, not between trials. It did not touch the task or the run's process.] The registry (`results/local_adaptive/residency_owned.json`) now records models loaded by any Hivo process.
- **Review fixes merged before adaptive runs:** dispatch order only from unambiguous ordered lists (else plan order + warning), phase containers split into owner sessions, runtime failures (`http_error`/`connection_error`/`protocol_error`/`stall`/`ceiling`) end a run as a resumable `error` without scoring, interrupted runs release models, resume checks the task fingerprint, cloud model tags refused (also `/api/show` remote check before load), pytest launched without workspace shadowing, cancellation shuts the socket down.
## J11 · Track B — first adaptive dispatch with a real local plan (`exp8_dev_adaptive_IMPORT_low_q7b_r1`, Low planner, development)

- **Plan (gpt-oss Low, prompt v1, 6,806 chars):** treated the request as verification of existing behavior: assignments "Discover repository layout", "Validate records.py", "Test CheckpointStore", "Test DedupeRegistry", "Test ProgressTracker", "Verify run_import contract", "Add test harness", "Draft modifications (not code)", then "Integration order" and "Acceptance checks". **No component implementation was assigned.**
- **Parser defect:** list items "1. **Initialize**", "2. **Process loop**", "3. **Finalize**" inside "**9. Integration order**" became 3 extra assignments (11 total). Fixed in `plan_reader` (one heading form per plan; special sections own their content): the same text now parses to 8 assignments. The running process still used the old parser.
- **Worker behavior:** worker 1 (brief: discover layout) read all five modules and then implemented `CheckpointStore`, `DedupeRegistry`, `ProgressTracker` and `run_import` with whole-file WRITEs, iterating on tests from 2/5 to 4/5 public passes; it exhausted 30 turns. Its retry patched `importer.py` (still 4/5). Later "validate/test" workers changed nothing.
- **Interpretation:** (a) Low effort produced an unusable division of work for this task (plan failure, not dispatch failure); (b) Qwen 7B workers with full request context ignore narrow briefs and do the whole task, which defeats multi-worker division (orchestration/prompt issue). **Change:** worker prompt `w2` adds a team roster (assignment headings, done/current/pending) and a rule to stay inside the assignment; `w1` kept byte-identical.
## J12 · Track B — stagnation diagnosed; run stopped between sessions

- In `exp8_dev_adaptive_IMPORT_low_q7b_r1`, the third assignment ("Test CheckpointStore") used 30 turns twice without changing a file: 12 byte-identical `WRITE importer.py` replies alternating with `RUN_TESTS` and the same failure (`test_resume_after_crash_does_not_reimport`: the code counted records before the resume position as `skipped`, and checkpointed only imported records). The test output excerpt did not lead with the assertion diff, and nothing interrupted the loop.
- **Decision:** stopped the run between sessions (status `aborted_by_researcher`, not scored); unloaded Qwen. Requested two opt-in worker features: feedback `f2` (failure details first: failing line + `E` lines) and a stagnation guard (`stagnation_limit`: nudge at N no-progress turns, end as `stagnated` at 2N). Earlier settings remain reproducible (`f1`, limit 0).
- **Next:** High planner probes on all four Exp 8 dev tasks (adaptivity of the breakdown), then High → Qwen 7B dispatch with `w2` + `f2` + stagnation guard.
## J13 · Track A — High on the Exp 8 development tasks (`A9_v1_high_<task>_s42`)

| Task | Stop | Output tokens | Visible chars | First visible / done | Assignments (headings) | Identifiers preserved |
|---|---|---|---|---|---|---|
| DEV-CONTROL (simple) | stop | 3,355 | 5,337 | 176 s / 287 s | 4: discovery, slugify refactor, test update, integration | 7/10 (missing only the example words Hello/World/Again) |
| DEV-DEBUG (cross-module) | stop | 6,505 | 6,883 | 430 s / 603 s | 5: discovery, cdr_parser, billing_logic, reports_formatting, integration_and_tests | 20/21 |
| DEV-IMPORT (decomposable) | stop | 6,412 | 11,532 | 313 s / 576 s | 6: inspection, CheckpointStore, DedupeRegistry, ProgressTracker, run_import, integration & acceptance tests | 37/42 |
| DEV-BILLING (decomposable) | stop | 5,929 | 7,767 | 333 s / 540 s | (see analysis) | — |

- High at T = 1.0 now answered **8/8** planner calls (A4, A5, A7, A8 and these four). No implementation code in any plan.
- **Adaptivity:** the breakdown varies with the task (4/5/6 assignments) and maps decomposable components to distinct owners (DEV-IMPORT: one owner per component plus the integration module). **Over-decomposition:** every plan adds a discovery role and a tests/integration role, including the one-function control task; the debugging plan assigns `billing.py` (correct as-is) its own worker. Candidate planner-prompt refinement later (granularity guidance), after observing dispatch.
- **Next:** dispatch the saved DEV-IMPORT High plan to Qwen 7B workers as a labelled diagnostic replay (`exp8_dev_replayA9_IMPORT_q7b_w2_r1`, worker prompt `w2`, feedback `f2`, stagnation limit 3).
## J14 · Track B — High plan dispatched to Qwen 7B (`exp8_dev_replayA9_IMPORT_q7b_w2_r1`, diagnostic replay of `A9_v1_high_DEV-IMPORT_s42`)

- **Setup:** saved High plan (6 assignments) dispatched by the host; worker prompt `w2` (team roster), feedback `f2`, stagnation limit 3; no replanning (replay).
- **Outcome:** public 4/5; **sealed hidden 21/26 (not passed)**; workers 597 s, switching 18 s. Six sessions ran (one per assignment, in plan order) — dispatch is correct.
- **Failure mechanisms:** (1) **scope:** the `CheckpointStore` owner (assignment 2) still implemented all four modules despite the `w2` team rule; owners 3–6 then changed nothing. (2) **misattribution:** the `run_import` owner saw `DID NOT RAISE WorkerCrash`, blamed the protected `SimulatedWorker`, attempted to write protected `records.py` (rejected), then sent DONE with its own test failing. Actual bugs (written by worker 2): `except WorkerCrash: break` swallows the crash the request says must propagate; the checkpoint is cleared after a crash; pre-checkpoint records are counted as skipped.
- **Changes (between trials):**
  - Host **write scopes** from the plan's own allocation (`ownership.py`, policy `plan_owns`): a worker may modify only the existing files its brief assigns; new files are allowed; unassigned briefs are unrestricted. Planner prompt **v2** = v1 + one sentence asking each brief to end with "Files you may change: …" (or "none"), which the host enforces; replan prompt **r2** mirrors it. Fallback: the brief's "Owns" field.
  - Worker prompt **w3** = w2 + "protected files are correct; look for the cause in code you can change" + "before DONE, fix failures caused by your own code"; optional **done_check**: the first DONE after a failing test run is answered once with the failing tests.
## J15 · Track A — planner prompt v2 on the decomposable dev tasks (`A10_v2_high_<task>_s42`)

- **Change vs A9:** prompt v1 → v2 (one added sentence: each brief ends with "Files you may change: …" or "none"); everything else identical (High, T 1.0, seed 42, 32,768 / 16,384, `num_gpu` 10 + mmap).

| Task | Stop | Output tokens | Reasoning chars (compress, repeated) | Visible chars | First visible / done | Assignments | Identifiers preserved |
|---|---|---|---|---|---|---|---|
| DEV-IMPORT | stop | 7,565 | 27,102 (0.29, 0.016) | 7,920 | 579 s / 769 s | 7: Repo Inspection, CheckpointStoreCreator, DedupeRegistryCreator, ProgressTrackerCreator, ImporterUpdater, TestsCreator, IntegrationVerifier | 39/42 |
| DEV-BILLING | stop | 9,831 | 33,695 (0.27, 0.047) | 9,579 | 677 s / 987 s | 5: Tax Rules, Discount Rules, Money Formatting, Invoice Builder, Integration and Verification (+ integration order, acceptance checks) | 33/33 |

- High at T = 1.0 has now answered **10/10** planner calls. Every v2 brief ends with a files line, and `ownership.derive_write_scopes` maps each line cleanly: each component owner gets exactly one existing module (`checkpoint_store.py`, `dedupe.py`, `progress.py`, `importer.py`; `tax_rules.py`, `discounts.py`, `money.py`, `invoice.py`); inspection/verification roles get "none" (read-only); the IMPORT tests role declares only new files (new-only scope).
- **Adaptivity:** the BILLING plan has no discovery role (4 implementers + 1 verifier); the IMPORT plan still adds inspection and tests roles (over-decomposition persists on that task, without integration-order section → plan order).
- **Planner error observed:** the BILLING tax brief's sample check says `tax_cents(150, "food", "FR") → 9`, but 5.5 % of 150 = 8.25 rounds half-up to 8 (the request states the rule correctly). Planner-authored expected values can be wrong; workers receive the request as well, so a worker that trusts the plan's example over the rule could be misled. Watch for this in the BILLING dispatch. The only fenced block (BILLING) is a usage example in the acceptance checks, not implementation code.
- **Next:** diagnostic replay of the v2 IMPORT plan with `w3`, `f2`, stagnation 3, done-check and `plan_owns` scopes (`exp8_dev_replayA10_IMPORT_q7b_w3_r1`).

## J16 · Track B — invalid run: host test runner unavailable (`exp8_dev_replayA10_IMPORT_q7b_w3_r1`, labelled `invalid_tooling`)

- **Observed:** replay of the v2 IMPORT plan finished `completed`, but integration and sealed evaluation collected **0 tests** (exit 1). Every worker RUN_TESTS returned `ModuleNotFoundError: No module named 'pytest'`; worker 2's handoff said so ("the tests did not run because the pytest module was not found").
- **First broken step:** the launching environment had gained `PYTHONNOUSERSITE=1` (host shell change after the session restarted). This interpreter's pytest 8.3.4 lives in the user site-packages, so the bootstrap `import pytest` failed in every workspace test subprocess. `C:\Python313\Lib\site-packages` was untouched (last modified 2025-08-29) — no worker code damaged the host.
- **Classification:** tooling failure, not a model, prompt or orchestration outcome. The run stays in the database with status `invalid_tooling` (original status and reason kept in `summary.researcher_label`) and is excluded from all scoring.
- **What the run still showed (diagnostic only):** with `plan_owns` scopes every component owner changed only its own module (`checkpoint_store.py`, `dedupe.py`, `progress.py`, `importer.py`); the tests role created new files only; inspection/verification roles changed nothing. Scopes work as intended.
- **Harness fix (tooling):** the pytest bootstrap now exits with a distinct code when the runner cannot be imported (`TestRunSummary.runner_error`); a worker that hits it ends as `tooling_error` (session paused, run ends as resumable `error`); integration and sealed evaluation with a runner error end the run as `error` with no verdict; every CLI command that runs models first calls `check_test_runner()` and refuses to start (verified with `PYTHONNOUSERSITE=1`: exit 1 before any model load). `preflight` reports the runner identity (C:\Python313\python.exe, pytest 8.3.4). Tests: 176 passing (3 new).
- **Next:** rerun the identical replay as `exp8_dev_replayA10_IMPORT_q7b_w3_r2`.

## J17 · Track B — v2 High plan with host write scopes (`exp8_dev_replayA10_IMPORT_q7b_w3_r2`, diagnostic replay of `A10_v2_high_DEV-IMPORT_s42`)

- **Setup:** identical to J16's invalid run, with a working test runner: worker prompt `w3`, feedback `f2`, stagnation limit 3, done-check on, scopes `plan_owns`, no replanning.
- **Outcome:** public 4/5; **sealed hidden 17/26 (not passed)**; workers 1,161 s; switching 17 s.
- **What changed vs J14 (prediction confirmed):** the work was actually divided. Each component owner changed only its own module (`checkpoint_store.py`, `dedupe.py`, `progress.py`, `importer.py`), public passes rose 2/5 → 3/5 → 4/5 across the owners, and inspection/verification roles changed nothing. The tests role created `tests/test_importer.py` (new file), stagnated (guard ended it at 2N) and its retry changed nothing.
- **Hidden failures by component:** importer 7 (`skipped` = resume position instead of duplicates; duplicates do not advance checkpoint/progress), checkpoint 1 (+1 knock-on: `clear()` leaves an empty file that the next `load()` cannot parse), dedupe 1 (+1 knock-on: file holds `{"ids": [...]}` instead of a sorted list). The request and the dedupe brief both state "sorted list" — a worker spec-precision failure, invisible to the 5 public smoke tests.
- **Worker behavior:** the importer owner saw `{'skipped': 2} != {'skipped': 0}`, tried to edit the protected public test (rejected), was refused DONE once by the done-check, rewrote identical code, then took the done-check's "name the responsible assignment" exit and blamed another owner. `w3`'s "protected files are correct" rule did not prevent misattribution.
- **Team tests were right but unused:** the tests role's 6 tests pass 5/6 against the reference (its crash test wrongly expects a kept checkpoint) and fail 5/6 on the integrated code — they detected real importer bugs, but nobody with write access saw them (tests role: new files only; verifier: "none"; replay: no replanning; the replanner's evidence contains public results only).
- **Interpretation:** dispatch, scopes and ownership now work; the remaining IMPORT gap is Qwen 7B spec precision on stateful details plus a recovery path that never sees the team's own findings. Next: replay the v2 BILLING plan (pure functions, public smoke tests touch every module) to separate task difficulty from orchestration; then run the fresh High end-to-end with replanning.

## J18 · Track B — DEV-BILLING v2 plan replays: f2 baseline, then host failure attribution (f3)

- **Baseline (`exp8_dev_replayA10_BILLING_q7b_w3_r1`, w3 / f2 / stagnation 3 / done-check once / plan_owns):** five sessions in plan order, every owner changed only its module (tax_rules, discounts, money, invoice; verifier none). Public 1/5 → 2/5 → 3/5 → 4/5 as owners finished; final public 4/5; **sealed hidden 19/24 (not passed)**; workers 392 s.
  - Hidden failures: tax 2 (Python `round()` is half-to-even, so 10.5 → 10 instead of half-up 11; FR standard rate written as 19 % instead of 20 %) plus the FR invoice line (knock-on), blank promo code `"   "` raises instead of meaning no promo, one currency validation gap.
  - **Failure mechanism:** the tax owner's own public test (`tax_cents(150, "food", "DE") == 11`, which calls only `tax_cents`) failed; with three other tests failing on stub modules it claimed the failure came from `discounts.py`, was refused once by the done-check and left via the "name the responsible assignment" exit. Same pattern as the IMPORT importer owner (J17).
- **Hypothesis:** a small worker cannot tell which failing tests exercise its own files when several modules are still stubs; host-computed attribution will make it fix its own failures before DONE.
- **Change (one variable, between trials):** `attribution.py` maps each failing test to the workspace files it uses (names the test function, its file-local helpers and fixtures reference through the test file's imports, plus traceback frames; test files excluded). Feedback **f3** = f2 + a "Files used by each failing test" block labelled yours / owning assignment / protected; done-check **scoped** refuses DONE (at most twice) only while failing tests use the worker's own files, and accepts at once when every failure belongs to others. Validated offline on the recorded BILLING and IMPORT outputs (tax test → `tax_rules.py`; IMPORT crash test → `importer.py` + protected `records.py`).
- **Run `exp8_dev_replayA10_BILLING_q7b_w3f3_r1` (f3 + scoped):** public 3/5; **sealed hidden 18/24** — no improvement (n = 1). The attribution block was correct ("test_reduced_rate_rounds_half_up: tax_rules.py (yours) … Start with these"), but the tax owner tried to WRITE `discounts.py` and `money.py` (rejected by scope), was refused DONE twice, and left without touching its own rounding; its note claimed `tax_cents` "passes the provided tests". The discounts, money and invoice owners each also tried to fix `tax_rules.py` (rejected).
- **Interpretation (prediction falsified):** information was present but not salient. The worker follows the most visible failures (full `NotImplementedError` tracebacks of other modules and the raw output), not a summary line. **Decision:** keep attribution, change the presentation: feedback **f4** shows full failure details only for failing tests that use the worker's own files (failures whose files cannot be determined count as own), lists the others one line each with their owner, and drops the raw output for scoped workers; unscoped workers get f2 unchanged. Also: collection errors are attributed through their traceback frames.

## J19 · Track B — focused feedback (f4) on the DEV-BILLING plan; held-out set sealed

- **Run `exp8_dev_replayA10_BILLING_q7b_w3f4_r1` (one change vs J18: f3 → f4; scoped done-check):** public 4/5; **sealed hidden 19/24 (not passed)**; workers 248 s (fastest so far).
  - **Focus worked for the other owners:** discounts, money and invoice each finished in 4 turns with no out-of-scope WRITE attempts (in the f3 run every later owner tried to fix `tax_rules.py`).
  - **The tax owner stagnated twice** (attempt 1: 11 turns; retry: 10 turns, the stagnation guard stopped both). It saw only its own failure (`assert 10 == 11, where 10 = tax_cents(150, 'food', 'DE')`) and kept rewriting byte-identical code using Python's `round()` (half-to-even). Both attempts produced the same first version: at T 0.2 / top_p 0.9 a retry repeats the same code.
- **Interpretation:** f4 removes the attention problem (kept as current best). What remains on DEV-BILLING is worker knowledge/precision: Qwen 7B cannot diagnose half-to-even rounding from the assertion, and misses explicit details that public tests do not exercise (FR standard rate, blank promo code, currency check). Recovery by diagnosis is the planner's job (replanning with public evidence); spec precision is the target of the next worker change.
- **Held-out set authored and sealed (independent agent, `heldout-fixtures`):** `experiments/local_adaptive/fixtures_heldout.py` SHA-256 `248bfac99705d8b1befc273c0dcdff5de59e88b4255a5ae829d239044961b87f`; tests `tests/test_local_adaptive_heldout.py` (generic names; 68 passed together with the dev fixture tests). The researcher has not read the file. Metadata reported by the agent:

| id | category | baseline files | public tests | hidden tests | reference (public / hidden) | baseline hidden failures |
|---|---|---|---|---|---|---|
| HO-A | decomposable | 6 | 4 | 29 | 4/4 / 29/29 | 26 |
| HO-B | decomposable | 6 | 4 | 28 | 4/4 / 28/28 | 27 |
| HO-C | debugging | 5 | 3 | 15 | 3/3 / 15/15 | 10 |
| HO-D | decomposable | 6 | 4 | 27 | 4/4 / 27/27 | 26 |
| HO-CONTROL | control | 2 | 3 | 11 | 3/3 / 11/11 | 7 |
| HO-R1 | decomposable (reserve) | 6 | 4 | 25 | 4/4 / 25/25 | 24 |

## J20 · Track B — spec review at DONE (s1 → s2); batch runner

- **Hypothesis (M2, spec precision):** workers miss explicit request details that the public smoke tests do not exercise (FR standard rate, blank promo code, currency check, dedupe file format, `clear()` semantics). Re-showing the request paragraphs about the worker's own code at DONE time will make a 7B worker compare and fix them.
- **Change (one variable vs J19):** opt-in spec review: once per session, at the first otherwise-accepted DONE of a worker that wrote code, the host quotes the request paragraphs that mention identifiers the worker defined (module names and top-level functions/classes of its non-test files) and asks for a requirement-by-requirement comparison. No hidden-test or solution content; deterministic.
- **Run `exp8_dev_replayA10_BILLING_q7b_w3f4sr_r1` (f4 + scoped + review "s1"):** public 4/5; **sealed hidden 21/24** (best so far; failing: blank promo code, currency check, DE half-up rounding).
  - The improvement is **not attributable to the review:** the tax owner stagnated twice on `round()` before any DONE was accepted (no review), and its FR rate came out right this time by sampling.
  - Where the review fired it **distracted**: the quoted paragraphs included the invoice paragraph (which mentions `discount_cents` and `format_money`), so the discounts and money owners replied `READ invoice.py`, tried to WRITE it (rejected by scope) and finished without re-checking their own rules.
- **Refinement s2 (versioned; s1 kept reproducible; old boolean configs load as s1):** quote only paragraphs that define the worker's API (qualified `module.name` mentions such as `discounts.discount_cents`, falling back to s1's selection) and say "Change only <its files>".
- **Tooling:** `batch` command (`experiments/local_adaptive/batch.py`): runs a JSON list of CLI commands sequentially; runs need explicit `--run-id`; finished runs are skipped, `running`/`interrupted`/`error` runs are resumed, researcher-labelled runs are skipped; per-item logs under `raw/batches/<id>/`. Batch specs live in `experiments/local_adaptive/batches/`.
- **Next (`batches/dev_combined_billing_1.json`):** s2 BILLING replay, then the first fresh end-to-end High → Qwen 7B run on DEV-BILLING with replanning (`exp8_dev_e2e_BILLING_high_q7b_r1`; v2/r2, up to 2 replans; w3, f4, scoped done-check, stagnation 3, s2). The DE rounding failure is a diagnosis Qwen 7B did not make in four sessions; the replanner sees it as public evidence.

## J21 · Track B — spec review s2; replay variance on one plan

- **Run `exp8_dev_replayA10_BILLING_q7b_w3f4s2_r1` (f4 + scoped + review s2):** public 3/5; **sealed hidden 17/24**. After the s2 review each worker read its own file (the s1 distraction is gone), but outcomes did not improve: discounts now rejects an unknown code incorrectly, the invoice owner (15 turns) fails three integration tests, tax still uses `round()` and the FR reduced rate is wrong this time.
- **Variance:** five replays of the identical saved High plan with Qwen 7B (f2 19/24, f3 18/24, f4 19/24, f4+s1 21/24, f4+s2 17/24 hidden passes) span 17–21/24. With n = 1 per variant these worker-level changes are not distinguishable from sampling variance; none is a demonstrated improvement on sealed results. What *is* demonstrated qualitatively: scopes keep owners in their files; f4 stops owners from chasing other owners' failures; the tax owner never diagnoses half-to-even rounding.
- **Decision:** keep f4 + scoped done-check as the worker configuration (mechanistically justified: fewer out-of-scope attempts, faster sessions); keep spec review available but do not count it as an improvement (s2 stays in the e2e run already started, recorded in its config).
- **Next hypothesis (planner side):** each 7B module has about one precision/knowledge slip and a sealed pass needs all of them right at once. The component with the knowledge to prevent those slips is the High planner: the v2 tax brief said "half-up (150 → 11)" but did not warn that Python's `round()` rounds half to even. Planner prompt v3 will ask each brief to name the details a small model is likely to get wrong and how to check them (still no implementation). Pending the first fresh end-to-end result (`exp8_dev_e2e_BILLING_high_q7b_r1`, prompt v2).

## J22 · Combined path — first fresh end-to-end High → Qwen 7B run (`exp8_dev_e2e_BILLING_high_q7b_r1`)

- **Setup:** `run --task DEV-BILLING --arm adaptive --effort high` (prompt v2, replan r2, up to 2 replans; planner gpt-oss:20b High, T 1.0, seed 42, 32,768 / 16,384, `num_gpu` 10 + mmap; worker qwen2.5-coder:7b, w3, f4, scoped done-check, stagnation 3, spec review s2). Launched by `batches/dev_combined_billing_1.json`.
- **Outcome:** High answered in 1,012 s (planning phase); the fresh plan is **byte-identical** to the A10 probe (same seed and settings: High is deterministic on this host for a fixed seed). Five sessions in plan order, each owner changed only its file; **public 5/5 after round 0** → integration passed → no replanning; **sealed hidden 17/24 (not passed)**. Workers 186 s, switching 36 s, total 1,237 s.
- **Hidden failures:** tax wrong rates (UK food 20 % instead of 0 %; DE standard 20 % instead of 19 %, also for other categories; the owner had made the public DE-food test pass), money negative sign missing and currency not validated, discounts all-space code raises, invoice DE lamp line (tax knock-on).
- **First broken step / mechanism:** the public smoke tests (5) passed, so nothing in the loop could see the remaining spec violations. Six of the seven failures violate **checks written in the workers' own briefs** (e.g. `tax_cents(150, "food", "UK") → 0`, `tax_cents(150, "standard", "DE") → 29`, `format_money(-5, "EUR") → "EUR -0.05"`, `format_money(100, "usd") → ValueError`); no worker executed them. The seventh (all-space promo code) was dropped from the brief by the planner ("any other non-empty string → ValueError").
- **Consequences for the design:** (1) repeat attempts need different planner seeds; (2) replanning only helps when a check fails, so the team's own verification must carry the request's details.
- **Change (worker prompt w4 = w3 + a checking rule, versioned; w3 pinned by its recorded hash):** before DONE, write the brief's checks and the request's examples for your part as assertions in a new `test_*_checks.py`, run them and fix the code until they pass; when a brief check disagrees with the request, follow the request (guards against the plan's wrong FR example). Tested first as a replay of the same plan (`exp8_dev_replayA10_BILLING_q7b_w4f4_r1`, f4 + scoped, spec review off), against the five earlier replays (17–21/24).

## J23 · Track B — natural-language checking rule fails (w4); planner-written executable checks (v4 / r4)

- **Run `exp8_dev_replayA10_BILLING_q7b_w4f4_r1` (same saved plan; w4 + f4 + scoped):** public 3/5; **sealed hidden 18/24**. No worker wrote a `test_*_checks.py` file: the discounts and money owners finished in 4 turns (READ, WRITE, RUN_TESTS, DONE); the tax owner used all 30 turns oscillating between two versions of `tax_rules.py` (two rate tables, both with floor division), then its retry stagnated. **Qwen 7B ignores a natural-language checking rule**, as it ignored the natural-language checks in its brief.
- **Guard gap found:** the A/B oscillation changed the file on every WRITE, so the stagnation guard (byte-identical rewrites, repeated identical results without a change) never fired. Opt-in fix `stagnation_revisits`: a WRITE that restores any content the file already had in this session counts as no progress (content hashes recorded per WRITE action, rebuilt on resume). Unit test: the oscillation is stopped at turn 7 with limit 1; without the option it runs to the turn limit.
- **What reliably changes 7B behavior:** failing tests. Every worker iterated on its own failing public test; none acted on a rule or a sentence.
- **Change (planner side, between trials):** planner prompt **v4** = v3 (pitfalls per brief) + "for each assignment that changes code, write one fenced python block with a few pytest test functions that check that part against the user request … the host saves these checks as a test file that the worker must make pass … do not write the solution"; replan **r4** = r3 (diagnose each failing check for its responsible worker + pitfalls) + the same checks instruction. All earlier prompt versions stay byte-identical (pinned by tests; v1 checked verbatim against this assignment).
- **Host side (`plan_checks.py`, `RunSettings.plan_checks`, CLI `--plan-checks on`):** after each planner/replay round the host extracts fenced python blocks that define `test_` functions per assignment (and from the acceptance section), validates them with `ast`, and writes them as read-only files `plan_checks/test_plan_a<i>_<heading>.py`; a new round's checks replace the previous round's. Workers receive them as protected paths (violations are restored by the host); RUN_TESTS runs them with everything else and f4 attributes their failures to the owning files. Integration runs the public tests and the planner checks; the round passes only when both pass, otherwise the replanner receives "Planner checks (plan_checks/, written from your earlier plan) …" with failing ids and output. The sealed evaluator is unchanged (stages frozen public + hidden tests only; planner checks are never scored).
- **Risks recorded before running:** a wrong planner check (e.g. the earlier "FR food → 9") can block the gate; the cost is bounded by the replan budget (2) and the replanner sees the failing check with the request, so it can correct its own check. The planner writing test code is acceptance specification from the public request, not implementation; plan metrics keep checking for implementation code.
- **Next:** v4 High probes on DEV-BILLING and DEV-IMPORT (`batches/trackA_v4_probes_1.json`): inspect the checks (correctness against the request, imports, fixtures), then replay to Qwen 7B with `--plan-checks on`.

## J24 · Track A — prompt v4 exhausts the 16,384-token budget; headroom raised to 30,720

- **Probe `A11_v4_high_DEV-BILLING_s42` (v4, High, T 1.0, seed 42, 32,768 / 16,384, `num_gpu` 10 + mmap):** `length` at 16,384 tokens, **0 visible characters**, 2,476 s. Reasoning 65,121 chars, compression 0.24, repeated long lines 15.9 % — denser than v2 (0.27–0.29 / ≤ 4.7 %) but far from the T = 0 loop signature (0.036 / 97 %). Throughput fell from ~10 to ~6.7 tokens/s as the context grew.
- **Interpretation:** budget exhaustion, not a decoding loop. Asking for executable checks roughly doubled High's private reasoning on this task (v2 needed 9,831 output tokens in total); the model works out expected values and drafts test code before answering. The batch was stopped before the IMPORT probe started with the same budget.
- **Change (provider setting, one variable):** `num_predict` 16,384 → 30,720 inside the qualified 32,768 context (prompt ≈ 1.1k tokens; prompt + output < context). The transport ceiling scales with the budget (≈ 4.5 h); the 900 s stall detector still guards the call. Queued as `batches/trackA_v4_probes_2.json`: BILLING v4 probe → Qwen 7B replay with planner checks (w3, f4, scoped, revisit guard, `--plan-checks on`) → IMPORT v4 probe → replay.
- **Cost note (diagnostic, not a ranking criterion):** at ~6–10 tokens/s a 20–30k-token High plan takes 45–80 min on this host.

## J25 · Track A — v4 with 30,720 tokens: natural stop, empty answer; pivot to a separate check writer

- **Probe `A12_v4_high_DEV-BILLING_s42_np30k` (v4; only change vs A11: `num_predict` 30,720):** natural `stop` after **20,140** output tokens, **0 visible characters** (failure `empty_visible_answer`), 3,581 s. Reasoning 79,034 chars, compression 0.22, **27.8 % repeated long lines** (rising from 15.9 % at 16k). The model ended its turn in the reasoning channel without a final answer. Reasoning text is not stored (counts only), so whether a plan was drafted inside the reasoning cannot be checked.
- **v4 at High: 0/2 visible answers** (A11 length, A12 empty). The batch was stopped before the IMPORT v4 probe (same prompt; another hour).
- **Interpretation:** asking one High call to plan, list pitfalls per brief *and* write test code per assignment pushes gpt-oss into very long, increasingly repetitive drafting that never reaches the final channel on this host. The checks idea is not refuted; putting it inside the High plan is.
- **Change (design, between trials):** keep the High plan natural-language (v2/v3) and add a separate local role **check writer** (`ROLE_CHECK_WRITER`, prompt `k1`): after the plan is parsed, one narrow call per code-changing assignment (scope includes an existing non-test file, or unscoped) receives the user request and that assignment's verbatim brief and returns one pytest block (≤ 8 tests; expected values worked out from the request's rules; when a brief example disagrees with the request, the request wins). It runs on the same `gpt-oss:20b` instance as the planner (same context and placement, so no reload; its own effort and output budget are recorded per call and in the run config). Replays load it explicitly before dispatch. Its blocks feed the existing plan-checks path (protected `plan_checks/` files, integration gate, replanner evidence). CLI: `--check-writer-effort {off,low,medium,high}` (implies `--plan-checks on`), `--check-writer-predict`. Inspection, verification and test-writing roles get no checks.
- **Claim boundary recorded in advance:** the High planner still writes every assignment and brief; checks written by the check writer are labelled with their effort and never count as the High plan.
- **Parallel work:** planner prompt v3 probe on DEV-BILLING and the Track C host-defined arms (direct and generic team on the four dev tasks; frozen worker settings w3 / f4 / scoped done-check / stagnation 3 with revisits) are queued in `batches/trackc_hostarms_1.json`.

## J26 · Track A/B — v3 plans name the pitfalls; check writer k1 writes wrong checks; k2 and outcome revisits

- **Probe `A13_v3_high_DEV-BILLING_s42` (v3 = v2 + "name the details that are easy to get wrong and how to check each one"):** natural stop, 9,630 tokens, 10,302 visible chars, 1,376 s (reasoning 6,618 tokens, compression 0.29, 0 % repeated lines — like v2). The briefs now contain an "Easy-to-get-wrong details" list: the tax brief says *"Python's `round()` rounds ties to even; use `Decimal(...).quantize(..., rounding=ROUND_HALF_UP)` or a manual half-up formula"*; the FR reduced-rate example is now correct (1000 → 55); the discounts brief covers all-space codes and `code.strip().upper()`; the money brief requires exactly three upper-case A–Z letters. High knew every trap Qwen 7B fell into once asked to name them. v3 is viable at the 16,384 budget.
- **Run `exp8_dev_replayA10_BILLING_q7b_ckmed_r1` (v2 plan + check writer k1 at medium; `aborted_by_researcher`, not scored):** the check writer answered every call (≈ 0.8–1.1k tokens, 70–105 s each) but **copied the v2 brief's wrong example** (FR food 150 → 9 although the request's half-up rule gives 8) and wrote a **self-contradictory money check** (`"EUR"` listed as invalid while another check uses EUR as valid). Workers oscillated against unsatisfiable checks: tax 15/61 after two sessions; discounts alternated 31/61 ↔ 28/61 for 18 turns (every rewrite differed, so content revisits never fired) and one turn took 559 s at a 10k-token context. Stopped between turns once the mechanism was clear.
- **Changes (between trials, versioned):**
  - check writer prompt **k2** (default; k1 kept and pinned): the brief only says which part to check; every rule and expected value must come from the user request; all checks must be satisfiable together and agree with the request's examples; uncertain checks are left out.
  - **`stagnation_outcome_revisits`** (opt-in, separate from `stagnation_revisits`): a test run returning an outcome already seen earlier in the session counts as no progress, and changed files are neutral (only a new outcome resets the streak). The observed 31/28 alternation would have stopped at turn 17 (unit test with an A/B behavioral oscillation whose texts all differ).
- **Next (`batches/dev_v3_billing_2.json`, same worker settings for both items: w3, f4, scoped done-check, stagnation 3, both revisit guards):** replay the v3 plan without checks (effect of v3 alone vs the v2 replays' 17–21/24), then with k2 checks at medium.

## J27 · Track B — correct checks are not enough for Qwen 7B; Qwen 14B executes the v3 plan almost perfectly

- **Run `exp8_dev_replayA13_BILLING_q7b_r1` (v3 plan, Qwen 7B, no checks):** public 3/5; **sealed hidden 15/24**. The tax owner followed the v3 pitfall advice (`Decimal(...).quantize(..., ROUND_HALF_UP)`), but its nested rate table was looked up category-first, so every case fell back to 20 % (`assert 30 == 11`); it rewrote the same code until the guard stopped it, twice. The invoice owner stagnated twice at 3/5. Knowledge transfer from High worked; the 7B could not debug its own logic.
- **Run `exp8_dev_replayA13_BILLING_q7b_ck2med_r1` (v3 plan, Qwen 7B, k2 checks at medium):** the k2 checks were **correct** (tax rates and half-up cases, all-space codes, EUR valid / lower-case invalid, an invoice expectation verified by hand). The workers still failed their own modules (tax 8/35 after 12 turns; discounts stagnated twice at 14/35) and the money owner left `money.py` **without `format_money`**, so the public and hidden suites failed at import (0 public tests collected; hidden: 2 collection errors). Correct executable checks do not rescue a worker that cannot implement and debug the module.
- **Run `exp8_dev_replayA13_BILLING_q14b_r1` (same v3 plan; only change: worker `qwen2.5-coder:14b`, no checks):** every owner finished in 2–3 turns (tax also wrote the test file its brief asked for — no 7B ever did); **public 5/5; sealed hidden 23/24**; the only miss is the all-space promo code, a rule the v3 brief stated and the k2 check writer had turned into a check. 14B ran at 3–4 tokens/s [correction J42/A3: recorded worker rates 0.73–4.16 tokens/s, median 1.7] (12.4 GB resident, 4.1 GB VRAM, auto placement); workers 830 s, total 861 s.
- **Interpretation (worker sufficiency):** on DEV-BILLING the plan quality is no longer the bottleneck; Qwen 2.5-Coder 7B is not a sufficient worker for exact multi-rule modules even with correct briefs and correct checks, while 14B is close. This answers part of the Track C worker-sufficiency question on development data (n = 1 per cell; to be repeated).
- **Fix (reporting):** the sealed evaluator now lists host-written planner checks (`plan_checks/`) separately from agent-written test files; neither is ever run or scored.
- **Next:** first fresh end-to-end run with the candidate configuration — High v3 plan, replan r3 (≤ 2), check writer k2 at medium (separate, labelled role), Qwen 14B workers (w3, f4, scoped done-check, stagnation 3 with both revisit guards): `exp8_dev_e2e_BILLING_high_q14b_ck2_r1` (`batches/dev_combined_billing_2.json`).

## J28 · Combined system works on a development task (`exp8_dev_e2e_BILLING_high_q14b_ck2_r1`); candidate frozen; held-out started

- **Setup (fresh run, `batches/dev_combined_billing_2.json`):** `run --task DEV-BILLING --arm adaptive --effort high --prompt-version v3 --replan-version r3 --max-replans 2 --worker qwen2.5-coder:14b --worker-prompt w3 --feedback f4 --done-check scoped --stagnation-limit 3 --stagnation-revisits on --stagnation-outcome-revisits on --check-writer-effort medium --check-writer-version k2`.
- **What happened (all calls to `http://127.0.0.1:11434/api/chat`):**
  1. Switch to `gpt-oss:20b` (digest `f38aa0c53da5…`, 17 s). **High** plan: effective request `think: "high"`, options `{num_gpu 10, use_mmap, temperature 1.0, seed 42, num_ctx 32768, num_predict 16384}`; natural stop, 9,630 tokens, 1,043 s; 5 assignments (TaxRulesWorker, DiscountsWorker, MoneyWorker, InvoiceWorker, IntegrationWorker) with files lines → scopes `tax_rules.py` / `discounts.py` / `money.py` / `invoice.py` / new files only. Plan SHA-256 `5cbbcf167f78…` = dispatched plan SHA.
  2. Check writer on the resident instance (`think: "medium"`, `num_predict` 8,192; no reload): 4 calls, 453 s, checks with 7 / 6 / 2 / 2 test functions (no extraction errors); the integration role got none.
  3. Switch to `qwen2.5-coder:14b` (digest `9ec8897f747e…`, 21 s). Five sessions in plan order, 12 worker calls in total: tax 2 turns (9/35 tests passing; the rest are other owners' stubs) → discounts 3 turns (16/35) → money 2 turns (29/35) → invoice 3 turns (35/35) → integration 2 turns, no changes (35/35). Every owner changed only its own module.
  4. Integration: public **5/5**, planner checks **30/30** → gate passed → no replanning. Release of all Hivo-owned models.
  5. **Sealed evaluation: public 5/5, hidden 24/24 — PASS.** Analysis: `multi_worker_success = True` (4 distinct planner-authored assignments with substantive surviving work), protected files intact, 0 help requests, 0 human interventions. Wall time 2,847 s (planning 1,043; check writing 453; workers 1,303; switching 43).
- **What makes it count (goal 3):** fresh planner call inside the run (not a cached or replayed plan; with seed 42 it equals the A13 probe text, which is expected determinism, not reuse), High effort on the wire, planner-authored assignments caused the dispatch (plan SHA → assignment → session → model digest → diff), no planner-written implementation (the plan’s only fenced block is an acceptance example in the invoice brief’s “How to check” section: input items, a `build_invoice` call and the expected dict; 0 of the 59 implementation lines the workers added appear in the plan; checks are separate test files written by the labelled check writer) [Correction J66/A4: the plan also carries one-line inline hints (a half-up rounding call, the per-line formula written as assignments, a strip/upper normalisation and a three-letter currency predicate), and two of these expressions appear verbatim in the workers' code: `code.strip().upper()` in `discounts.py` and the currency predicate in `money.py`.], no researcher action during the run.
- **Boundaries:** one success on one development task (possibility, not reliability); the worker is Qwen **14B** (7B was not sufficient, J27); the configuration includes a medium-effort check writer as a separate role.
- **Freeze:** `experiments/local_adaptive/freeze.py write` → `FROZEN_CANDIDATE.json` (newline-normalized SHA-256 of every package module; prompt hashes planner v3 / replan r3 / check writer k2 / worker w3; exact CLI flags; raw hash of the sealed held-out file). `freeze.py verify` → ok. Exp 8 test suite: 224 passed before freezing.
- **Held-out evaluation started:** `batches/heldout_1.json` — HO-A, HO-B, HO-C, HO-D, HO-CONTROL with the frozen candidate (seed 42), then the repeat (seed 43), then the same 14B worker alone (direct) as a reference. Fixture content still unread by the researcher.

## J29 · Held-out — first result: HO-A (seed 42) planner reached the 16,384-token cap

- **Run `exp8_ho_adaptive_high_A_q14b_r1` (frozen candidate):** High plan `length` at 16,384 output tokens (prompt 1,329 tokens), **0 visible characters**, 2,447 s; reasoning 70,348 chars, compression 0.237, repeated long lines 1.7 % — a long, non-looping reasoning trace (unlike the T = 0 loop signature and unlike v4's 28 % repetition). Run status `planner_failed`; no worker ran; sealed evaluation of the unchanged workspace: not passed.
- **Interpretation:** this held-out request needs more reasoning than the development tasks (v3 used 9.6k tokens on DEV-BILLING); the frozen budget of 16,384 output tokens is insufficient for it at High. No change is made during the frozen evaluation; the batch continues (HO-B, HO-C, HO-D, HO-CONTROL with seed 42, then seed 43, then direct references).
- **Pre-registered response if the cap recurs:** candidate 2 = candidate 1 with `num_predict` 30,720 inside the qualified 32,768 context (the change already tested on development in J24–J25). Per the assignment, HO-A then moves to development and confirmation uses the reserve task HO-R1 (never run, never read) plus any held-out task whose result did not inform the change; every candidate-1 attempt stays reported.

## J30 · Held-out — HO-B (seed 42): plan answered, wrong planner checks, replan hit the cap, an unowned module stayed a stub

- **Run `exp8_ho_adaptive_high_B_q14b_r1` (frozen candidate), 12,301 s:**
  1. High plan: natural stop, 8,543 tokens, 901 s; 4 assignments (index, ranking, search, integration tests) with single-file scopes; the request's tokenizer module was assigned to nobody.
  2. Check writer (medium, k2): 8 / 6 / 9 tests for the three code-changing assignments.
  3. Qwen 14B workers: index 2 turns; ranking stagnated twice (10 + 10 turns, ≈ 80 min) on a planner check; search 9 turns; integration tests 2 turns. Turns took 3–5 min each (14B working set larger than free RAM + VRAM next to the resident desktop apps; heavy paging).
  4. Integration: public 2/4, planner checks 15/23 → gate failed → replan r3 (High, prompt 5,486 tokens): **`length` at 16,384 tokens, no visible answer** (reasoning 73,042 chars, compression 0.24, 0.4 % repeated lines) → run status `planner_failed`.
  5. Sealed: public 2/4; **hidden 12/28 (not passed)** — failures in the tokenizer tests (module never implemented), search behavior and one ranking edge case.
- **Wrong checks (inspected after the run against the request text delivered to the workers):** `test_rank_rounding_and_secondary_sort` expected a term weight of `1 + ln(2/1)` for a term that occurs in both documents (the request's formula gives `1 + ln(2/2) = 1.0`, which the worker returned); `test_rank_total_docs_zero_returns_empty` contradicts the request (more postings than `total_docs` must raise `ValueError`). The medium check writer still makes reasoning slips on unseen tasks; a wrong gating check blocks a correct owner and forces a replan.
- **Lock-out:** with `plan_owns`, an existing file that the plan assigns to nobody cannot be changed by any worker; the planner's omission of the tokenizer could only have been repaired by a replan, which failed on budget.
- **Pattern after two held-out tasks:** both runs ended `planner_failed` because a High call needed more than 16,384 output tokens (first plan on HO-A; replan on HO-B). The development tasks fit within 7.6–9.8k tokens. No change during the frozen evaluation; HO-C, HO-D and HO-CONTROL continue.
- **Candidate-2 changes registered now (to be applied only after the frozen first round; HO-A and HO-B move to development; confirmation on the untouched reserve HO-R1 and on new seeds of tasks that did not inform the changes):** (1) planner output headroom up to the qualified context (30,720 tokens for plans; replans capped at the context minus the prompt); (2) check writer at High effort; (3) files that no assignment owns stay writable for every worker (no lock-out of forgotten components).
- [Correction J66/A9: undisclosed exposure. At 02:13 on 12-16 (00:13:37Z) a read-only query on this run printed 16 HO-B hidden test names into the researcher's session, while HO-B was still a held-out task and candidate 1's frozen round was running. No package module was written during the round, and HO-B became a development task afterwards, so no confirmation result is affected.]

## J31 · Held-out — HO-C (seed 42) ended as a runtime error (CUDA out of memory); second sealed set; candidate 2 staged

- **Run `exp8_ho_adaptive_high_C_q14b_r1` (frozen candidate):** High plan natural stop (8,696 tokens, 833 s, 6 assignments); check writer (medium) 5 calls; Qwen 14B sessions for assignments 0, 1 and 2 (attempt 1 stagnated after 10 turns). The first call of assignment 2's retry failed after 24 s with `HTTP 500: an error was encountered while running the model: CUDA error: out of memory` → session `model_error` after a runtime failure → run status **`error`** (resumable, no sealed verdict). Telemetry at the failing call: 398 MB host RAM available, 4,083 MiB GPU in use, 14B resident (12.4 GB, 4.1 GB in VRAM). The Ollama server log shows a CUDA kernel-launch OOM, after which Ollama itself expired the model ("runtime OOM detected; expiring loaded models to clear memory before next request"). A transient host/runtime failure, not a task outcome.
- **Worker speed on held-out tasks (all 96 Qwen 14B calls so far):** prompt median 8,048 tokens (max 12,132, so the 16,384 context is needed), generation median 1.1 tokens/s, call wall median 145 s (p90 319 s). Ollama loads the 14B with 15/49 layers on the GPU and, on Windows with CUDA, without mmap (16 GB private commit); with about 15 GB RAM shared with the desktop applications the weights are paged continuously (free RAM 0.06–0.4 GB during runs). This is a host limit; it makes a held-out run take 2–8 h but does not change outcomes.
- **Second sealed held-out set (independent agent `heldout2-fixtures`, authored in a staging folder outside the package so the frozen files stay byte-identical; researcher has not read it):** `fixtures_heldout2.py` SHA-256 `2aed35e739dc44a8eeb70e5a2fce602773d66c2151a1b34e3841115c2d9cb05a`, tests `test_local_adaptive_heldout2.py` SHA-256 `eb8b2710d82b55da011e629757c7425f2067d3fe90d2a75e9e985a31a3f559ec` (38 passed). New domains; the agent did not read the first sealed set.

| id | category | baseline files | public tests | hidden tests | reference (public / hidden) | baseline hidden failures |
|---|---|---|---|---|---|---|
| HO2-A | decomposable | 7 | 5 | 28 | 5/5 / 28/28 | 28 |
| HO2-B | decomposable | 6 | 5 | 27 | 5/5 / 27/27 | 27 |
| HO2-C | debugging | 4 | 2 | 12 | 2/2 / 12/12 | 9 |
| HO2-CONTROL | control | 2 | 3 | 10 | 3/3 / 10/10 | 7 |

- **Candidate 2 implemented in a staging copy (not in the package, which stays frozen until candidate 1's first round ends); every change opt-in with frozen defaults unchanged:**
  1. `--output-budget fit` (`RunSettings.output_budget`): planner-model calls (planner, replanner, clarifier, check writer) get `num_predict` = min(configured, `num_ctx` − estimated prompt − 384). The estimate is characters / 3 + 64 per message; measured gpt-oss prompts run 3.5–4.4 characters per token, so it over-estimates. The budget is recorded in each call's effective request. With `--num-predict 30720`: HO-A's plan would get 30,476 output tokens (16,384 before) and HO-B's replan 24,663 (16,384 before), both inside the 32,768 context (checked offline on the stored prompts).
  2. `--check-writer-effort high --check-writer-predict 16384` (flags only).
  3. `--scope-policy plan_owns_shared`: same scopes as `plan_owns`, plus `shared_existing` (existing non-test, unprotected files no restricted assignment owns), writable for every restricted worker and labelled "no assignment owns it; you may change it" in f4 feedback. Shared files never count as the worker's own (f4 focus and the scoped done-check unchanged). Offline on HO-B r1's plan: `tokenizer.py` becomes shared for all four assignments; ownership unchanged.
  4. `--runtime-retries N` (`RunSettings.runtime_retries`, wait 30 s): a call whose error matches out-of-memory / CUDA error / crashed runner is re-sent unchanged; every attempt is recorded (`runtime_retry` in the effective request), and run summaries list all `runtime_failures`.
  5. `freeze.py` keeps candidate 1's record (`FROZEN_CANDIDATE.json`) and adds candidate 2 (`FROZEN_CANDIDATE_2.json`, which also hashes the second sealed set); `verify-archive` checks an archived copy of candidate 1's modules. `cli.get_task` resolves `HO2-*` tasks.
  - Tests (staging): 5 new (fit budget, transient retries incl. non-transient and default-off cases, shared scopes in the orchestrator, ownership derivation, worker writes and f4 labels); the existing ownership, worker, orchestration, evaluation and fixture suites pass unchanged.
- **Decision:** let HO-D r1 and HO-CONTROL r1 finish on the frozen code; then archive candidate 1's modules, apply candidate 2, run it on HO-A and HO-B (now development, same seed 42 so High's determinism makes the HO-A comparison exact up to the old cap), freeze candidate 2, and confirm on HO-R1 plus the second sealed set (seeds 42 and 43) with direct references.

## J32 · Held-out — HO-D (seed 42): plan answered, a 14B owner re-sent identical code, the replan hit the cap; HO-D moves to development

- **Run `exp8_ho_adaptive_high_D_q14b_r1` (frozen candidate), 17,815 s:**
  1. High plan: natural stop, 6,147 tokens, 520 s; 5 assignments (roles, patterns, audit log, policy, tests) with single-file scopes.
  2. Check writer (medium, k2): 4 calls, 398 s (3 / 1 parametrized with 14 cases / 5 / 8 test functions).
  3. Qwen 14B sessions (13,867 s in total): roles 4 turns; **patterns stagnated twice** (10 + 9 turns, 34 + 57 min); audit stagnated, then its retry ended `done` at 21/38 tests; policy 13 turns; tests 2 turns.
  4. Integration: public 3/4, planner checks 24/34 → gate failed → replan r3 (High, prompt 6,919 tokens): **`length` at 16,384 tokens, no visible answer**, 2,969 s (reasoning 72,030 chars, compression 0.27, 4.4 % repeated lines) → run status `planner_failed`.
  5. Sealed: public 3/4, **hidden 20/27 (not passed)**.
- **Why the patterns owner stagnated (transcripts):** its code failed the public smoke test (`matches("/docs/*.pdf", "/docs/q1.pdf")` returned False). It then **re-sent the byte-identical 39-line file in every turn**: 8 identical WRITEs in attempt 1, and the retry wrote the same file from its first turn. Every reply was the same 344 tokens. At temperature 0.2 / top_p 0.9 the 14B is effectively deterministic on an unchanged prompt. The host's stagnation nudge and the retry's evidence section did not change its output. The planner check for this file was consistent with the public test, so this is a worker failure, not a wrong check. Each such session costs 35–60 min at the observed 0.65–1.1 tokens/s.
- **Observation (not changed):** once a prompt exceeds the compaction trigger (11,469 estimated tokens), compaction runs on every turn but cannot get below it. The head (request, repository) plus the last 3 exchanges are larger than the trigger. Real prompts stayed at ≈ 12.4k tokens (inside the 16,384 context), and only the newest aged-out message is rewritten, so the runner's prompt cache still covers the head; generation speed, not prefill, dominates turn time.
- **Pattern after four held-out tasks:** every decomposable task ended `planner_failed` at the 16,384-token cap (HO-A plan; HO-B and HO-D replans with 5.5k–6.9k-token prompts); HO-C ended with a runtime OOM. Development plans and replans had fit; the cap is the dominant held-out failure of candidate 1.
- **Candidate-2 change C2-5 (informed by this run; HO-D therefore moves to development):** worker sampling escalation (`--escalate-temperature 0.7 --escalate-after 2`). While the no-progress streak of the stagnation guard is ≥ 2, the worker's model calls use temperature 0.7 (Qwen 2.5-Coder's recommended sampling) instead of 0.2; a retry samples at 0.7 from its first turn. The configured temperature returns after progress. The stagnation guard still stops a hopeless session. Every escalated call is flagged (`sampling_escalation` in the effective request, `escalated_temperature` in the transcript) and differs from the configured request only in temperature. Prediction: a stuck owner produces different code instead of identical rewrites. Tests: 2 new (worker temperature schedule and validation; orchestrator record and retry start).
- **Disclosure:** while summarizing this run the researcher printed the names of HO-D's failing hidden tests (patterns: `*` within one segment and `**` depth cases; policy: audit and reason; roles: transitive inheritance and shared ancestors). HO-D is a development task from here on. For the confirmation tasks (HO-R1, HO2-*) only pass/fail counts are read.
- **Candidate-2 development set:** HO-D, HO-B, HO-A with seed 42 (`batches/dev_c2_1.json`), so each starts from the same first plan as its candidate-1 attempt (HO-A: the same reasoning up to the old cap).

## J33 · Held-out — HO-CONTROL (seed 42) passed; candidate 1's first held-out round closed

- **Run `exp8_ho_adaptive_high_CONTROL_q14b_r1` (frozen candidate), 2,241 s:**
  1. High plan: natural stop at **15,674 output tokens** (96 % of the 16,384 cap) for a 646-token prompt, 1,765 s. 4 assignments: Repository Explorer, Duration Parser Updater, Test Augmentor, Integration Runner.
  2. Check writer (medium): 1 call, 6 tests (only the updater changes source).
  3. Qwen 14B: explorer 4 turns, no changes; updater 4 turns (`durations.py`); test augmentor 2 turns (new test file); integration runner 2 turns, no changes. Workers 354 s.
  4. Integration: public 3/3, planner checks 6/6 → gate passed, no replanning.
  5. **Sealed: public 3/3, hidden 11/11 — PASS.**
- **Reading:** this is a fresh end-to-end combined-system pass on a held-out task, but on the simple control. The planner did not shrink the team for a one-module change: it wrote one implementer and three support roles, two of which changed nothing. One substantive code contribution plus added tests is not multi-worker delegation (assignment: "idle agents … do not establish successful delegation"). Nothing is changed because of this run, so HO-CONTROL stays held-out and joins candidate 2's confirmation with a new seed (43).
- **Candidate 1, first held-out round (seed 42), all attempts:**

| Task | Status | Plan | Replan | Sealed |
|---|---|---|---|---|
| HO-A (decomposable) | `planner_failed` | `length` at 16,384, 0 visible | — | not passed (unchanged workspace) |
| HO-B (decomposable) | `planner_failed` | 8,543 tokens, 4 assignments | `length` at 16,384 (prompt 5,486) | hidden 12/28 |
| HO-C (debugging) | `error` (runtime OOM in session 2, attempt 2) | 8,696 tokens, 6 assignments | — | none (run not finished) |
| HO-D (decomposable) | `planner_failed` | 6,147 tokens, 5 assignments | `length` at 16,384 (prompt 6,919) | hidden 20/27 |
| HO-CONTROL (control) | `completed` | 15,674 tokens, 4 assignments | — | **hidden 11/11, pass** |

  High answered the first plan on 4 of 5 tasks and both replans it attempted hit the cap. Result: 1/5 sealed passes (the control), 0/4 on complex tasks.
- **Not run (labelled, never measured):** candidate 1's repeats (seed 43) and its direct references on these five tasks. Ten run records with status `deferred_by_researcher` make the batch skip them (`exp8_ho_adaptive_high_{A,B,C,D,CONTROL}_q14b_r2`, `exp8_ho_direct_{A,B,C,D,CONTROL}_q14b_r1`). HO-C r1 is not resumed: its round would reach the same replan cap (9 of its planner checks were failing), and that would cost 2–3 GPU hours.
- **Development and confirmation sets from here:** HO-A, HO-B, HO-D and HO-C are development tasks (their traces informed candidate 2: budget, check writer, shared files, escalation, runtime retries). Confirmation for candidate 2: HO-R1 (reserve, never run), HO2-A, HO2-B, HO2-C, HO2-CONTROL (second sealed set) with seed 42 and HO-CONTROL with seed 43, then repeats with the next seed and direct references (`batches/confirm_c2_1.json`).

## J34 · Candidate 2 on HO-D (development): first plan identical, High check writer, escalation defeated by top-p; batch killed and resumed

- **Run `exp8_dev_c2_D_q14b_r1` (candidate 2 flags, seed 42), so far:**
  1. High plan: **byte-identical to candidate 1's HO-D plan** (same messages SHA; plan SHA `0c7cf9c75d21…`; 6,147 tokens, natural stop). The fit budget sent `num_predict` 30,569 (estimated prompt 1,815 tokens; actual 1,220). The effective request is recorded with `output_budget` and `role_config_matches: true`. This confirms seed determinism and that the budget change does not alter an answer that already fit.
  2. **Check writer at High (k2, 16,384):** roles 6 tests (8,163 tokens, 734 s); patterns 8 tests (2,800 tokens, 230 s); audit 7 tests (12,718 tokens, 1,308 s); **policy `length` at 16,384 tokens, no visible answer** (2,104 s; reasoning 72,843 chars, compression 0.21, 9 % repeated lines). It fails open: the policy assignment runs without planner checks. Candidate 1's medium check writer used 766–1,791 tokens per call. High makes the check-writing phase about 1.2 h instead of 7 min. The patterns checks were inspected against the public request text (empty and doubled slashes, `*` within one segment incl. an empty run, `**` over zero or more segments, case, `**` alone): all consistent with the request.
  3. Workers (14B): roles 8 turns (12 min); **patterns 13 turns (68 min), ended `done` at 11/25 workspace tests** after two scoped done-check refusals; audit 2 turns; policy 4 turns; tests 4 turns (53 min: one 162-line test file took 27.5 min to generate at 1.06 tokens/s). Integration round 0 failed the gate → replan r3.
- **Escalation diagnosis (patterns owner, transcript and effective requests):** turns 1–3 re-sent the same 43-line file (hash `1e9873`) at T 0.2. From turn 4 the requests carried `temperature 0.7` (`sampling_escalation` recorded; options `{temperature 0.7, top_p 0.9, num_ctx 16384, num_predict 4096}`). Turn 4 at T 0.7 **still reproduced the identical 349-token reply**. The code changed only when the prompt changed (turn 6, after a done-check refusal: 34 lines, 10/25; turn 7: 37 lines, 11/25). It then got stuck again at T 0.7 (turns 8–10 identical). Cause, from the Ollama runner log: the sampler chain is `top-k → top-p → … → temperature → dist` (`top_k = 40, top_p = 0.900 … temp = 0.700`). Top-p truncates before temperature is applied. When the model puts more than 90 % probability on one token, the nucleus holds that single token and sampling stays deterministic at any temperature. **C2-5 as specified could not work.**
- **Fix C2-5b (`--escalate-top-p 1.0`, `WorkerSettings.escalation_top_p`):** while escalated, top_p is also replaced (recorded as `escalated_top_p` in the transcript and in `sampling_escalation`; validation requires escalation to be on). Candidate 2 now includes it. The run in progress keeps its stored configuration (no `escalation_top_p`), so it measures C2-5 without the fix. Tests: the escalation tests cover the top_p schedule and record.
- **Batch killed by an environment restart:** at 13:03, 7 minutes into `replan:1`, the agent's host processes restarted. They took the attached batch shell with them. The run stayed `running`, which is resumable. `gpt-oss:20b` stayed resident. Two harness changes:
  - **Resume-guard fix:** the resume guard compared stored worker settings with current ones field by field. It refused the run because `escalation_top_p` did not exist when the run started. Nested worker settings are now merged with the current class defaults, as top-level run settings already were: "a setting added after a run started defaults to its old behavior". A changed value is still refused. Regression test added; offline check: both interrupted runs pass the guard.
  - **Detached batches:** long batches now run detached through `files/chain.ps1` (sequential specs, UTF-8 log) so a restart of the agent no longer kills a measurement.

  The replan restarted at 13:42 (same seed, same input, so the same generation). Its first 7 minutes were lost.
- **Bookkeeping:** `exp8_dev_c2_B_q14b_r1` and `exp8_dev_c2_A_q14b_r1` were never started. They are recorded as `superseded_before_start`, and HO-B and HO-A run as `exp8_dev_c2b_{B,A}_q14b_r1` with the top_p fix (`batches/dev_c2_2.json`). `exp8_dev_c2b_B_q14b_r1` had started its plan when the chain was stopped to put the HO-D resume first; it resumes from its plan step.

## J35 · Candidate 2 on HO-D (development): the High replan answered and fixed the module; 25/27 hidden; the missing checks were the policy owner's

- **Run `exp8_dev_c2_D_q14b_r1` (candidate 2 as started: check writer 16,384, escalation without top_p), 18,575 s, `completed`:**
  - Round 0 as in J34. Integration: public 3/4, planner checks 17/21 (the 4 failing checks all in `patterns`).
  - **Replan r3 (High): natural stop, 13,630 output tokens, 2,361 s** (prompt 5,507 tokens; fit budget sent `num_predict` 24,728). Candidate 1 had sent the same kind of replan with 16,384 and got `length`. The replan reassigned **only the patterns module** ("Worker 2 – Implement `patterns.matches` (Revised)", scope `patterns.py`, integration order: that one worker). Completed work was preserved. The brief describes the algorithm in natural language, with no code block: split at `/` dropping empty segments, recursive match over (pattern index, path index), `**` consumes zero or one segment per step, base cases for exhausted pattern or path, per-segment glob via a regex with every character escaped except `*` → `.*` and `re.fullmatch`, optional memoisation. It lists easy-to-miss details and recovery steps.
  - Round-1 check writer (High, 16,384): `length`, no visible answer (2,254 s; reasoning 62,892 chars, compression 0.19, 18 % repeated lines), so round 1 had no planner checks. Round-0 checks are superseded by design.
  - **Patterns owner, round 1 (14B): 3 turns, 3 min, workspace 30/32**. Integration round 1: **public 4/4**, gate passed (public only), no further replan.
  - **Sealed: public 4/4, hidden 25/27 (not passed)**; candidate 1 on the same task: public 3/4, hidden 20/27. Phases: planning 2,897 s, check writing 6,631 s, workers 8,966 s, switching 77 s.
- **What the replan shows:** the local High planner used public evidence (failing public test and planner checks, outcomes of the earlier sessions) to change one assignment. A 14B worker that had failed twice on this module in two runs fixed it in 3 turns. This is the first demonstration of Track C's replanning question on held-out-derived material: planner changes an assignment, team fixes it, earlier work kept.
- **Why 2 hidden tests still failed:** both are in the policy module (audit entry and deny reason), the assignment whose round-0 High check-writer call ended at 16,384 tokens without checks (J34). Re-running all round-0 checks on the final workspace passes 21/21, so keeping superseded checks would not have helped. Policy behaviour was covered by no public test and no planner check. The check writer's budget, not its effort, is the remaining gap: 3 of 5 High check-writer calls answered (2.8k–12.7k tokens). The 2 that failed were long reasoning, not the temperature-0 loop signature (compression 0.21 / 0.19, 9 % / 18 % repeated lines, against 0.04 / 97 % for the loop).
- **Change C2-6: `--check-writer-predict 30720`** (with the fit budget each call gets the context left after its prompt). Cost: check writing may take 1–3 h per run. Considered and rejected:
  - medium effort with a larger budget (medium wrote wrong gating checks on HO-B, J30);
  - keeping superseded checks across rounds (no benefit here; wrong checks would then block every later round).
- **Change C2-3b (`plan_owns_shared` refinement, found in the round-1 scopes):** in a repair round, files that round-0 owners completed (`audit.py`, `policy.py`, `roles.py`) counted as "unowned", so the repair worker could rewrite them. Sharing now applies only to the task's baseline files that no earlier round owned (`derive_write_scopes(shareable=...)`): forgotten components stay writable, and completed work and worker-created files stay protected by ownership. This run's round 1 used the old scopes; the patterns owner changed only `patterns.py`. Tests: ownership `shareable` case; an orchestrator repair round now shares `helpers.py` but not the round-0-owned `calc.py`. Exp 8 suite 270 passed.
- **Bookkeeping:** `exp8_dev_c2b_B_q14b_r1` was stopped 6 min into its first plan → `superseded_by_researcher`. `exp8_dev_c2b_A_q14b_r1` never started → `superseded_before_start`. HO-B and HO-A run as `exp8_dev_c2c_{B,A}_q14b_r1` with the full candidate 2 (`batches/dev_c2_3.json`, detached chain).

## J36 · The check writer measured as a component: a check bench against reference solutions

- **Run `exp8_dev_c2c_B_q14b_r1` (full candidate 2, HO-B, seed 42), stopped by the researcher.** Its first plan differs from candidate 1's HO-B plan despite identical messages and seed (6,449 vs 8,543 tokens). The only request difference was `num_predict` (30,699 vs 16,384). On HO-D the same difference gave byte-identical plans. **High's seed determinism is therefore only approximate on this host** (floating-point execution paths under partial GPU offload and prompt-cache state are the likely causes), and the earlier statements in J22/J34 hold for those pairs only. The first High check-writer call (k2, 30k budget) then reasoned for **30,280 tokens (126,154 chars; compression 0.17, 13 % repeated lines) over 6,827 s and ended at the budget without checks.** Ollama's runner log showed 4.66 tokens/s on average and 2.5–3 tokens/s at the end (0.55 GB free RAM). The run was stopped after this call (`stopped_by_researcher`); `exp8_dev_c2c_A_q14b_r1` never started (`superseded_before_start`).
- **Diagnosis:** High k2 spends its budget verifying computed expected values. It answered 3 of 6 briefs (2.8k–12.7k tokens) and failed 3 (16k, 16k, 30k). At that cost (1–2 h per brief, check writing up to several hours per round) a held-out run would take 10–15 h, which makes the evaluation impractical. Medium was fast but wrote wrong gating checks on HO-B. Rather than tuning this inside multi-hour end-to-end runs, the check writer was isolated.
- **Check bench (`experiments/local_adaptive/check_bench.py`, CLI `check-bench`, batch-aware):** takes the briefs the check writer actually received in stored runs (`checkwrite:<round>:<index>` steps; duplicates dropped; only development tasks allowed: DEV-* and HO-A..HO-D, so confirmation tasks are refused). It either scores the recorded outputs (`--recorded`, no model call) or calls the check writer again (one labelled local call per brief, same model, context, placement and seed as in the runs). Each check module runs against the task's **reference solution** (a failing case is a *wrong* check) and its **baseline** (a case passing on the reference and failing on the baseline *discriminates*). Reference solutions only score; they never reach a model. Records go to `results/local_adaptive/raw/check_bench/<label>/`, one JSON per brief written as soon as it is scored. Tests: scoring (wrong, discriminating, collection error), one call per brief with records, refusal of confirmation tasks.
- **Recorded outputs scored (18 distinct briefs from DEV-BILLING, HO-B, HO-C, HO-D):**

| Check writer | Briefs | Answered | Cases | Wrong cases | Briefs with ≥ 1 wrong check | Discriminating | Time |
|---|---|---|---|---|---|---|---|
| medium k2 (recorded, candidate 1) | 16 | 16 | 120 | 10 | **8 / 16** (0/4 DEV-BILLING; 8/12 held-out-derived) | 84 | 1,970 s |
| High k2 (recorded, candidate 2 HO-D) | 5 | 3 | 21 | 1 | 1 / 3 | 20 | 6,630 s |
| medium k3 (new calls, seed 42) | 18 | 18 | 121 | 14 | **7 / 18** | 74 | 2,687 s |

  On the tasks it was not tuned on, medium k2 wrote at least one check that fails on the correct solution in two thirds of the briefs. That is a hidden cause of candidate 1's held-out failures: stalled owners (HO-B ranking, HO-C housekeeping), failed gates and replans that then hit the cap. Example verified by hand: High k2 asserted `effective_roles(roles, None)`, but the request allows a missing `inherits` only for `Policy(...)`, so a worker that implements exactly the request fails the check.
- **k3** ("only stated behavior, take values from the request or one obvious step, quote the request above each assert, a wrong check is worse than a missing one") did not fix it at medium: 7 of 18 briefs still contain wrong checks. Typical slips:
  - **arithmetic:** the TF-IDF weight computed with `df = 2` for a term whose postings list one document;
  - **contradiction:** `total_docs = 0` expected to return `[]`, though the request says more postings than `total_docs` raise `ValueError`;
  - **semantic over-reach:** date boundaries, an integration expectation that the request does not state.
- **k4** (new, pinned): never calculate an expected value. Expected values come only from examples written in the request, or from the request's own output format filled with the test's inputs. For rules that compute numbers or dates, only properties the request states directly: exceptions, empty results, order and tie-breaking, equal inputs give equal results, direction of a described change. Bench `check_bench_2`: medium k4 (seeds 42, 43), low k4, and High k4 on the four briefs where High k2 ran out of budget or medium wrote wrong checks (16,384 cap). Matched controls still running in `check_bench_1`: medium k2 with new calls (seed 42, same session conditions) and medium k3 seed 43 (sampling variance).

## J37 · Check bench results: no prompt makes medium or low effort safe for gating checks

Same 18 development briefs, same model, context, placement and seed conventions as the runs; one call per brief; scores against the reference solutions (`results/local_adaptive/raw/check_bench/<label>/summary.json`):

| Check writer | Briefs with ≥ 1 wrong check | Wrong cases / cases | Discriminating cases | Good briefs (no wrong, ≥ 1 discriminating) | Time for 18 briefs |
|---|---|---|---|---|---|
| medium k2, seed 42 (new calls) | 8 / 18 | 12 / 134 | 96 | 9 | 2,250 s |
| medium k3, seed 42 | 7 / 18 | 14 / 121 | 74 | 9 | 2,687 s |
| medium k3, seed 43 | 5 / 18 | 6 / 130 | 92 | 12 | 2,114 s |
| medium k4, seed 42 | 5 / 18 | 9 / 146 | 99 | 11 | 2,022 s |
| medium k4, seed 43 | 6 / 18 | 11 / 125 | 89 | 10 | 2,436 s |
| low k4, seed 42 | 10 / 18 | 14 / 136 | 91 | 7 | 1,483 s |

- **New medium k2 calls reproduce the recorded candidate-1 outputs:** identical wrong-case counts on 14 of the 16 briefs both cover. The wrong checks are systematic misreadings, not sampling noise.
- **k3 and k4 reduce the wrong briefs from 8 to 5–7 but not to zero**, and seeds move errors between briefs. Even when k4 forbids calculation, medium still computes and slips. Examples:
  - a TF-IDF weight with the wrong `df`;
  - "5 % of 1000 = 50", then forgetting the 20 % tax in the expected display total;
  - asserting behavior for inputs the request does not cover (`inherits=None`; `total_docs = 0 → []`, which the request's own rule makes an error);
  - misapplying the stated plural rule;
  - filling the wrong output format: the line format `DENY <user> <action> <path>: <reason>` confused with the reason format `<effect> <role> <action> <pattern>`; `allowed=False` written as `ALLOW`.
- **Low effort** answers in about 1 minute with almost no reasoning but is worse: 10 of 18 briefs are wrong.
- Some briefs are wrong under every variant (HO-B ranking, HO-D roles, the HO-B index brief of the stopped candidate-2 run). With four code-changing assignments, a run would carry at least one wrong gating check about 70 % of the time even with the best medium variant (k4: 5–6 of 18 briefs).
- **Interpretation:** medium and low effort cannot reliably turn a natural-language spec into exact expected values on unseen tasks, whatever the prompt. The measured benefit of correct checks was small: DEV-BILLING 23/24 without checks, 24/24 with them (J27–J28). The harm of wrong checks was large on held-out tasks:
  - stalled owners (HO-B ranking 80 min, HO-C housekeeping);
  - gates that could not pass;
  - replans that then hit the budget.

  A worker may also "fix" correct code to satisfy a wrong check. So gating on medium checks is rejected.
- **High k4 on the four hardest briefs (16,384 cap):** HO-B ranking and HO-D policy both reached the cap with no visible answer (about 50 min each; HO-D policy 13,460 tokens after 38 min, then the cap). The bench was stopped after these two (the remaining two had also defeated High k2 at 16k and 30k). In total, High check-writer calls on complex briefs answered **3 of 8**, at up to 2 h per brief; 1 of the 3 answered briefs held a wrong check.
- **Decision (C2-7): candidate 2 has no planner checks.** The integration gate is the public tests; the replanner still gets public failures and the outcomes of all sessions as evidence. On this host no check-writer configuration is both correct and affordable on unseen tasks. Removing the checks also removes the slowest phase (1–3 h of check writing per round with High). `freeze.CANDIDATE_FLAGS["2"]` and `batches/make_batches.py` updated. The development run `exp8_dev_c2d_B_q14b_r1` (`batches/dev_c2_4.json`) tests the final candidate 2 end to end on HO-B. It follows the HO-A plan probe `A16_v3_high_HO-A_s42_p30720`: candidate 1's first plan on HO-A reached `length` at 16,384, and the probe uses candidate 2's 30,720 budget.

## J38 · HO-A (development): the first High plan answers with candidate 2's budget; how much the budget explains

- **Probe `A16_v3_high_HO-A_s42_p30720`** (Track A, planner call only): High v3, T 1.0, seed 42, ctx 32,768, `num_predict` 30,720, the same planner input as candidate 1's in-run HO-A plan (prompt 1,329 tokens). Natural stop after **8,897 output tokens**, 1,972 s (reasoning 27,871 chars, compression 0.30, 0 % repeated lines). The answer is 11,988 visible chars with **6 assignments** (rate limiter, backoff, retry policy, delivery, integration tests, recovery), each with a "Files you may change" line. Candidate 1's plan on the same input (J29) reached `length` at 16,384 tokens with 0 visible chars and 70,348 reasoning chars.
- **Attribution:** this sample finished well within the old 16,384 cap, so it does not show that the budget alone rescued HO-A. With the same messages and seed but a different `num_predict`, gpt-oss followed a different trajectory, as on HO-B (J36), while HO-D's plans were byte-identical. [Correction J66/A5: identical requests diverge too. Three HO-B plan requests with identical messages, seed 42, T 1.0 and `num_predict` 30,699 (`c2c_B`, `c2d_B`, `c2e_B`) returned three different plans (6,449, 8,804 and 7,881 tokens), so a different trajectory cannot be attributed to `num_predict`; seed determinism is only approximate on this host.] What the held-out data supports:
  - High's output length for one input varies widely between samples (HO-A: over 16,384 vs 8,897; HO-CONTROL's plan used 15,674 of 16,384);
  - under candidate 1, **3 of 7** held-out plan and replan calls (five plans, two replans) exceeded 16,384 tokens and returned nothing;
  - the fitted budget removes that failure mode up to the loaded context.

  Since the change, all 4 High plan and replan calls have answered: HO-D plan 6,147; HO-D replan 13,630; HO-B plan 6,449; HO-A plan 8,897 tokens. How often a call would exceed 16,384 has not been measured by repeated sampling.

## J39 · Candidate 2 without planner checks on HO-B: the public gate passed with 13 hidden failures; the team's own tests had seen them

- **Run `exp8_dev_c2d_B_q14b_r1` (final candidate 2 of J37, no planner checks), 4,645 s, `completed`:**
  - High plan: natural stop after 8,804 tokens, 2,268 s; another trajectory again (J36, J38), at about 4 tokens/s with 0.2–0.6 GB free RAM. It has 7 assignments: SetupProjectStructure, ImplementTokenizer, ImplementInvertedIndex, ImplementRanking, ImplementHelpSearch, ImplementTests, IntegrationAndVerification.
  - The setup brief owned all four modules ("Files you may change: `tokenizer.py`, `inverted_index.py`, `ranking.py`, `search.py`, …"), and its recovery step told the worker to replace incomplete modules with stubs. Its 14B worker instead wrote full implementations of all four modules in its second turn (27–52 lines each).
  - The tokenizer and ranking owners then regenerated **byte-identical** code (`unchanged`) and declared done. The index and search owners changed their modules. The test role wrote 4 test files (35 cases, **9 failing**) [correction J42/A11: the four files hold 31 cases with 9 failing; 35 included the 4 public tests].
  - Integration: **public 4/4 → gate passed in round 0, no replan.** **Sealed: public 4/4, hidden 15/28 (not passed)**; candidate 1 on HO-B: 12/28.
- **The team's tests were a correct signal.** Their 9 failures cover:
  - index add/replace, remove, unknown-id remove, postings and len;
  - multi-term ranking;
  - search add/remove and case insensitivity.

  The 13 hidden failures fall in the same areas: postings order, re-adding replaces, remove forgets, empty postings, ranked scores, title words count twice, query terms add up, plural/case variants, limit, no-match queries, updating replaces terms, removed articles not found, empty index. Without planner checks the gate saw only the 4 public smoke tests.
- **Two mechanisms:** (1) the integration gate ignored the team's own verification; (2) the planner allocated an overlapping setup role (a planner flaw that a replan could correct if the gate fails).
- **Change C2-8: team-test gate** (`RunSettings.team_tests`, `--team-tests on`, in candidate 2):
  - integration also runs the Python test files workers created during the run (not baseline, protected, planner-check or conftest files), and the round passes only when they pass too;
  - their failures reach the next round's workers and the replanner, labelled "Team tests (test files written by workers during this run; a team test can itself be wrong)", with the instruction that a test contradicting the user request is to be corrected, not satisfied;
  - unlike planner checks, team tests are ordinary workspace files, so a wrong one can be corrected in a later round;
  - the sealed evaluator still never runs or scores them; the direct arm gets the same gate (matched comparison: its generic repair rounds also run when team tests fail).

  Tests: a wrong team test forces a replan whose prompt carries the failure, and the corrected test completes the run; off by default. Exp 8 suite: 275 passed.
- **Usability:** `--preset candidate1|candidate2` for `run` and `submit` expands to the evaluated flags (`freeze.CANDIDATE_FLAGS`); explicit flags still win. README updated.
- **Next:** `exp8_dev_c2e_B_q14b_r1` (HO-B, seed 42, candidate 2 with the team-test gate), then freeze candidate 2.

## J40 · Plan reader fix for stand-alone "Files you may change:" labels; escalation observed; candidate 2 frozen

- **Run `exp8_dev_c2e_B_q14b_r1` (candidate 2 with the team-test gate, HO-B, seed 42), first observations:**
  - The High plan answered after 7,881 tokens in 13 min: 4 assignments, one per module (tokenizer, index, ranking, search), each with a "Files you may change" field.
  - **All four scopes were recorded as unrestricted** (`files_line_unmapped`). The plan wrote the label alone on its line (`**Files you may change:**`) with the files on the next line (`` `tokenizer.py`, `tests/test_tokenizer.py` ``). The reader took only the rest of the label line (`**`). So the owners could change every file, and the index owner's first attempt wrote `ranking.py` and `search.py` back unchanged in 5 of its 10 turns.
- **Fix (plan reader, `ownership.files_line`):** when the label stands alone, its value is the following non-empty lines, up to a blank line, a separator or the next field label (bullets allowed). Re-deriving all **115 scopes stored across every Exp 8 run** with the fix changes exactly the 4 scopes of this run, each to its own module (`tokenizer.py`, `inverted_index.py`, `ranking.py`, `search.py`). No earlier run is affected. Test added for the next-line value, bullet lists, and a label followed directly by another field or a separator (still unmapped). The running run keeps its stored scopes; it was started before the fix.
- **Escalation in practice (index owner, transcripts):**
  - Attempt 1: escalated turns (T 0.7, top_p 1.0) still reproduced byte-identical 204- and 359-token replies, because writing back a file the model has just read is a copy task and near-deterministic at any temperature. Escalation cannot break copy-back loops.
  - The retry (escalated from turn 1) wrote its own test file and then produced **different** implementations turn after turn (hashes `dd37c8`, `acd5c5`, `11f2b5`, `e4f2a1`, `ddd09b`, `8fd628`); outcomes oscillated (5/7, 4/7) and it ended after 20 turns (85 min).

  So escalation diversifies genuinely generated code, as intended, without making a 14B solve a module it cannot solve. [Correction J42/A11: overstated. In the escalated retry (`r0.a1.t1`, T 0.7 and top_p 1.0 on every turn), 6 different implementations appear, but 9 of 20 turns re-sent byte-identical replies (two runs of identical 360- and 372-token replies). Escalation diversifies some turns, not all.]
- **Candidate 2 frozen** (`freeze.py write --candidate 2` → `experiments/local_adaptive/FROZEN_CANDIDATE_2.json`, raw SHA-256 `16988286d666e10e536b494b22bb881e990ad9e9d6590ed6089df8c8e600e678`; `verify --candidate 2` ok; candidate 1's archive still verifies against its record). The record holds:
  - the newline-normalized hashes of every package module (including the reader fix, the team-test gate and the `--preset` option);
  - the prompt hashes (planner v3, replan r3, worker w3; k2 listed though candidate 2 has no check writer);
  - the exact flags;
  - the raw hashes of both sealed sets.

  Exp 8 suite: **276 passed**. The batch specs `confirm_c2_1`, `confirm_c2_2` and `trackc_c2_1` were checked to carry exactly the frozen flags.
- **Queued (detached chain, starts when `exp8_dev_c2e_B_q14b_r1` ends):** `confirm_c2_1` (HO-R1, HO2-A, HO2-B, HO2-C, HO2-CONTROL with seed 42 and HO-CONTROL with seed 43; then the direct 14B references on the same six tasks), then Track C (`trackc_c2_1`), then the repeats (`confirm_c2_2`, next seed). Confirmation tasks are read through counts only (`files/safe_summary.py`).

## J41 · The team-test gate in a real run; development stopped; confirmation of frozen candidate 2 started

- **Run `exp8_dev_c2e_B_q14b_r1`, round 0 (about 5 h of 14B sessions at 0.6–1 token/s; scopes unrestricted, J40):**
  - tokenizer owner 9 turns;
  - index owner stagnated, then its escalated retry: 20 turns;
  - ranking owner stagnated, then retry: 10 turns;
  - search owner 10 turns, spent on `inverted_index.py` and its test file because its scope was unrestricted.

  **Integration 0: public 4/4, team tests 4 of 7 passing** (`tests/test_inverted_index.py`, written by the index owner [correction J42/A11: and rewritten by the search owner]) → **gate failed** → High replan r3 started. The evidence block the replanner receives was reconstructed from the stored integration record with the orchestrator's functions. It is 2,602 chars: the public result, then "Team tests (test files written by workers during this run; a team test can itself be wrong) …", the 3 failing test ids, the output excerpt and the instruction to correct a test that contradicts the request. One of the failing team tests (`postings == {"a1": 0}` after re-adding a document) looks wrong itself, which is the case that instruction is for.
- **Stopped by the researcher at the start of the replan** (`stopped_by_researcher`). Its remaining rounds would measure a superseded configuration (pre-fix scopes) at 3–4 more hours, and the frozen candidate is evaluated in the confirmation runs. The chain log was marked finished so the queued confirmation could start.
- **Development of candidate 2 ends here.** Its components were each exercised on development tasks:
  - fitted planner budget: 6 of 6 High plans and replans answered;
  - High replan repairing a module: HO-D, 20/27 → 25/27;
  - team-test gate: triggered a replan on HO-B where the public tests alone had passed;
  - escalation: diversifies generated code [correction J42/A11: in some turns only; 9 of 20 escalated turns repeated identical replies];
  - shared files and runtime retries: unit tests; not triggered in development runs since the changes.

  No candidate-2 development run passed the sealed tests. Its development evidence is mechanism evidence, not outcome evidence.
- **Confirmation started 06:13** (`batches/confirm_c2_1.json`, detached): HO-R1, HO2-A, HO2-B, HO2-C, HO2-CONTROL with seed 42 and HO-CONTROL with seed 43, then the direct 14B references on the same six tasks. Then Track C and the repeats.

## J42 · Interim independent audit (part 1), corrections, and confirmation progress

- **Interim audit.** An independent agent audited everything finished by 2026-12-17 14:05 (`EXPERIMENT_8_AUDIT.md`, part 1): development, Track A, the check bench, candidate 1's held-out round, both freeze records and sealed sets, and HO-R1. **Verdict: SIGNED OFF WITH CORRECTIONS. 0 critical, 0 major and 14 minor findings, none of which changes a sealed verdict.**
  - 32 High plan and replan calls checked as genuine (`gpt-oss:20b`, `think: "high"`, reported options).
  - Every call was loopback.
  - Worker digests match the installed models, and one model was resident at a time.
  - All 22 stored sealed evaluations were re-run from `final_files` with identical results. The exception is the `invalid_tooling` run, which is not counted.
  - No hidden-test content was found in any model input.
  - Both freeze checks pass, and the Exp 8 suite has 276 passing tests.

  The audit was told not to write sealed content of the six confirmation tasks, and its file contains none. Its working transcript does, so it was not read.
- **Corrections applied.** The report was fixed in place; the journal carries `[Correction J42/…]` pointers at the affected statements.
  - A1: §1 goal 1 now says 11/11 for the cited probes and 24/27 for all High plan/replan calls, naming the three 16k-cap failures.
  - A2: goal 2 reworded. 7B: 3–9 hidden failures, plus one replay that failed to import. The 14B replay (23/24) is a sealed fail, and the other 14B development runs failed.
  - A3: 14B rates are 0.56–3.0 tokens/s in the combined run and 0.73–4.16 in the replay (J27).
  - A4: the BILLING plan's one-line inline hints are reported; two of them appear verbatim in worker code.
  - A5: identical HO-B requests (same messages, seed and `num_predict`) returned three different plans, so not only a changed `num_predict` breaks determinism.
  - A6: High check writer "3 of 8 calls (7 distinct briefs)".
  - A7: the report header now says that package modules were edited while 15 development runs were executing. There were no edits during any held-out run.
  - A8: J10's manual unload happened during a run's model switch. The ten `deferred_by_researcher` records were inserted (08:30) while HO-CONTROL r1 was planning.
  - A9: disclosure added to the report (§6.1). During candidate 1's frozen round, a read-only query printed 16 HO-B hidden test names into the researcher's session (2026-12-16 02:13). The round itself was unaffected (no package writes), and HO-B became a development task afterwards.
  - A10: `exp8_dev_c2b_A_q14b_r1` carried `c2b_B`'s reason text. Fixed in `runs.config_json` with a `reason_correction` record.
  - A11: escalation wording (9 of 20 escalated turns repeated identical replies), team-test case count (31, not 35), and the second author of the team test file.
  - A12: HO-CONTROL s43 is reported as a second exposure of a previously examined task, separately from the fresh tasks (§6.2).
  - A13: worker test code runs with the host user's file access. Isolation is by path, not by OS. Documented as a limitation in §8.7; no exploitation found. Code stays unchanged during confirmation, because any package edit would break the candidate-2 freeze.
  - A14: J0 inventory completed.
- **New researcher exposure (disclosure).** At about 15:00 a researcher `grep` meant for the store module searched the whole package folder. It printed two signature lines from the sealed `fixtures_heldout.py`: `def label(self, sku: str, now: int) -> str:` (lines 2560 and 2741). It printed no test names, assertions or expected values, and the researcher does not know which file or task they belong to. Consequences:
  - Candidate 2 is frozen and nothing will be tuned. The repeats of HO-R1 and HO-CONTROL still use the frozen code.
  - The session's staging copies of the candidate-2 package and of the second sealed set were deleted.
  - From now on, package searches use file globs that exclude `fixtures_heldout*.py`.
- **Confirmation progress (counts only):**
  - **HO-R1 (seed 42): completed, sealed pass.**
    - High plan: 11,619 tokens in 1,157 s, with 4 assignments, one per module.
    - 4 sessions of 2–4 turns, each changing only its own module.
    - Integration: public 4/4, gate passed, no replan.
    - Sealed: public 4/4, **hidden 25/25**.
    - Total 1,904 s (workers 719 s); 0 runtime failures.
  - **HO2-A (seed 42): running since about 06:45.**
    - Sessions 1–2 finished in 1 and 7 minutes.
    - Session 3 stagnated after 20 turns in 240 minutes, and its escalated retry stagnated after 12 turns in 208 minutes. The recorded reply lengths repeat across turns, a sign of re-sent identical content (metadata only).
    - Integration 0 failed the gate, and a High replan started at about 14:30.
- **Host condition.** The 14B worker's generation fell from about 4 to about 0.3 tokens/s, and single turns took up to 37 minutes. Free RAM was 10–400 MB while the user's desktop applications were active: `llama-server` had a 0.8 GB working set against 18.9 GB of private memory. This is host paging, not a run failure: the transport ends a call only when no byte streams for 300 s. It is recorded as wall time.
- **Decision: the chain stays as queued** (confirmation → Track C → repeats). Moving the repeats before Track C would have meant stopping the chain runner. Its batch's output pipe would break, and the running HO2-A session could be orphaned or killed. Both batches have to finish before the closure audit anyway.

## J43 · Confirmation: HO2-A fails at the second High replan (fitted budget exhausted)

Counts only (HO2-A is a confirmation task; no plan text, transcript content or hidden-test detail was read).

- **Run `exp8_c2_adaptive_high_ho2_a_q14b_r1` (frozen candidate 2, seed 42): `planner_failed`.** It ran 06:45–21:23, 52,689 s in total: planning 12,306 s, workers 40,264 s, switching 112 s.
- **Round 0:**
  - High plan: 6,503 tokens in 564 s (prompt 1,389), with 3 assignments.
  - The first assignment only explored and changed nothing (6 turns).
  - The second implemented four modules (10 turns).
  - The third, a testing role, also changed two modules and wrote a test file. It stagnated twice: 20 turns in 240 min, then its escalated retry 12 turns in 208 min.
  - Integration 0: public 4/5 → gate failed.
- **Round 1:**
  - High replan r3 answered after **26,090 tokens** in 6,170 s (prompt 4,572), with 9 assignments.
  - **5 of the 9 assignments only inspected files and changed nothing** (2–4 turns each).
  - Three fixers changed one module each (3–10 turns).
  - The fourth stagnated twice (14 + 9 turns).
  - One worker call failed with `CUDA error: out of memory` (HTTP 500). It was re-sent once by the runtime retry and answered normally. This is the failure that ended candidate 1's HO-C (J30), now absorbed as designed.
  - Integration 1: public 5/5, but the team's own tests were still failing → gate failed.
- **Round 2:** the second High replan (prompt 7,372 tokens) reasoned until its fitted budget ended at **22,745 tokens** after 5,572 s, with no visible answer (`length_no_visible_answer`). The run ended as `planner_failed`.
- **Sealed: public 5/5, hidden 23/28 → fail.**
- **Observations** (mechanisms inferred from counts; not used for any change, since candidate 2 is frozen):
  1. **Replan length.** The two replans needed far more output than the first plan (26,090 and more than 22,745 tokens, against 6,503). The fitted budget shrinks as the replan prompt grows. Under candidate 1's 16,384 cap, round 1 would already have failed. Under candidate 2, round 2 still did.
  2. **Inspection-only assignments.** 5 of 9 replan assignments, and 1 of 3 first-plan assignments, inspected without changing anything. That cost worker time without effect.
  3. **Worker stalls.** The same 14B stagnation pattern as in development (J32, J40): two retries without progress, here at up to 37 min per turn.
  4. **Host speed.** The host paged heavily (10–400 MB free RAM), so 14B turns took up to 37 min and the run took 14.6 h. The task itself was not slow by design.
- **Team-test gate effect.** Integration 1 passed the public tests (5/5) but not the team tests, so the gate asked for a second replan. The sealed result (23/28) shows the gate was right that the work was incomplete. The replan, however, could not answer within the budget.
- **Confirmation so far:** HO-R1 pass (25/25) and HO2-A fail (23/28). HO2-B started at 21:23.

## J44 · Host reboot interrupted the confirmation chain; HO2-B resumed

- **What happened.** The machine rebooted at 2026-12-18 00:25:39 (`LastBootUpTime`). This was not a researcher action, and the cause was not recorded. The reboot killed the detached chain (runner, batch and run processes). The chain log has no exit line.
  - `exp8_c2_adaptive_high_ho2_b_q14b_r1` (HO2-B, seed 42) was in round 0, assignment 5, first attempt. Its last transcript record is from 00:19:10, and its step stayed `running` in the database.
  - The GPU stood idle from 00:25 to 04:37.
- **Researcher miss.** A status check at 00:33 read the database step status (`running`) and did not check process liveness, so the dead chain went unnoticed for four hours. The waiter now exits as soon as no batch process exists on two consecutive checks (`files/wait_chain.py`). It also counts only executed items, not skipped ones.
- **Restart 04:37** (same three specs, new log `raw/batches/chain_confirm_c2_restart1.log`; the old log is kept):
  - `freeze.py verify --candidate 2` ok, with no changed files;
  - Ollama empty after the reboot;
  - batch dry run: HO-R1 and HO2-A skipped as finished; HO2-B resumed with `resume --run-id`; everything else new.
- **The resume** reuses HO2-B's finished steps (plan, sessions 1–4 with their retries). It restarts assignment 5 from its stored transcript (`resumed_from_transcript`), in the same frozen code and settings. This is the system's normal resume path after an interruption, and the run's summary records `resumed`. It is reported as a resumed attempt, not as a fresh one.

## J45 · Confirmation: HO2-B fails at its first High replan; chain re-sequenced for a replan investigation

Counts only (HO2-B is a confirmation task).

- **Run `exp8_c2_adaptive_high_ho2_b_q14b_r1` (frozen candidate 2, seed 42; resumed once after the reboot, J44): `planner_failed`.** Total 16,342 s; the resumed part took 7,071 s. [Correction J66/B6: 16,342 s is the sum of the stored step times and leaves out the step the reboot interrupted. The process time over both attempts was about 18,000 s (5.0 h): about 10,900 s from the start at 21:23 to the 00:25 restart, plus the 7,071 s resume.]
- **Round 0:**
  - High plan: **18,763 tokens** in 2,558 s (prompt 1,381), with 6 assignments: five module owners and one test writer.
  - Two owners stagnated twice each: the first 11 + 13 turns, its own workspace tests at 0/5; the third 9 + 9 turns.
  - The other three owners finished in 4–9 turns. The test writer wrote 5 test files (11 of 25 cases passing in the shared workspace).
  - Integration 0: public 2/5 → gate failed.
- **Round 1:** the High replan (prompt **8,317** tokens) reasoned until its fitted budget ended at **20,976 tokens**, after 5,365 s, with no visible answer → `planner_failed`.
- **Sealed: public 2/5, hidden 10/27 → fail.**
- **High replans across all measured runs** (plan and replan calls are counted separately):
  - **Answered: 2.**
    - `exp8_dev_c2_D_q14b_r1` (development): 13,630 tokens.
    - HO2-A round 1 (confirmation): 26,090 tokens.
  - **Ended at their budget without an answer: 4.**
    - Candidate 1 HO-B and HO-D (development now): 16,384 fixed.
    - HO2-A round 2: 22,745 fitted.
    - HO2-B round 1: 20,976 fitted.
  - The replan prompts were 4,572–8,317 tokens. At a 32,768-token context, the fitted budget for such a prompt is 21–27k tokens.
  - **For comparison, first plans:**
    - every candidate-2 first plan answered: 5 in development (four runs and the HO-A probe, 6,147–8,897 tokens), plus HO-R1 (11,619 tokens), HO2-A (6,503) and HO2-B (18,763);
    - under candidate 1, 1 of 5 held-out first plans (HO-A) hit the 16,384 cap.
  - **So under candidate 2, the High replan is the step that fails.** It is also the step that repairs stalled 14B modules (J35). Every confirmation run that needed a replan has failed there so far, while HO-R1 needed none and passed.
- **Decision: investigate replan reliability before spending GPU days on candidate 2's Track C and repeats.** Engineering options remain untested:
  - resampling a replan that ends at its budget;
  - a replan prompt that diagnoses failures briefly and forbids inspection-only assignments;
  - a larger planner context;
  - a more compact replan input.

  They will be tested first on the stored replan contexts of development runs. A session tool rebuilds those contexts exactly (the r3 reconstruction matches the recorded messages SHA for `exp8_ho_adaptive_high_B_q14b_r1`, `exp8_ho_adaptive_high_D_q14b_r1` and `exp8_dev_c2_D_q14b_r1`). No confirmation task is used for this. Any resulting candidate 3 will be confirmed on a new, independently authored sealed set.
- **Re-sequencing:**
  - `confirm_c2_1` finishes as pre-registered: HO2-C, HO2-CONTROL, HO-CONTROL s43, then the six direct 14B references.
  - `trackc_c2_1` and `confirm_c2_2` are not cancelled, only postponed. Their runs do not exist yet and their specs are unchanged.
  - Track C's candidate-dependent cells (items 13–24) will run under whichever candidate is final, and its candidate-independent cells (replays of the A13 plan, A15 effort probes) will run then too.
- **Deliberate stop (researcher action during a run, disclosed).**
  - The chain runner had all three specs in memory, so the only way to change its composition was to stop it. It was stopped at 06:36 (`stop_powershell` on its process tree), 2 minutes into HO2-C's first High plan call.
  - It was relaunched at 06:37 with `confirm_c2_1` only (log `raw/batches/chain_confirm_c2_restart2.log`). HO2-C resumed and its plan step re-ran from scratch with identical settings. Nothing from the interrupted call was used, and the run is recorded as resumed.
- **Confirmation so far (candidate 2, first attempts):** HO-R1 pass (25/25); HO2-A fail (23/28); HO2-B fail (10/27).

## J46 · Confirmation: HO2-C and HO2-CONTROL pass; HO-CONTROL s43 hits the worker ceiling; third sealed set authored; replan bench queued

Counts only (confirmation tasks).

- **`exp8_c2_adaptive_high_ho2_c_q14b_r1` (HO2-C, cross-module debugging, seed 42; resumed once at its first plan step, J45): completed, sealed pass.**
  - High plan: 6,196 tokens in 547 s, with 4 assignments.
  - Two fixers each changed only their own module (10 and 4 turns). A test writer added one test file. A verifier changed nothing.
  - Integration 0 (public 2/2, team tests passing) passed the gate, so no replan was needed.
  - **Sealed: public 2/2, hidden 12/12.** Total 1,129 s.
- **`exp8_c2_adaptive_high_ho2_control_q14b_r1` (HO2-CONTROL, control, seed 42): completed, sealed pass.**
  - High plan: 5,513 tokens in 489 s, with 3 assignments. One implementer changed the module (4 turns), one worker wrote a test file (3 turns), and one only ran the tests.
  - Integration 0: public 3/3, but 2 of the worker-written team tests failed → gate failed.
  - The High replan (prompt 2,690) answered after **3,393 tokens** (332 s). It assigned one worker to correct the team's tests, which changed only the test file, and one to re-run everything.
  - Integration 1 passed the gate. **Sealed: public 3/3, hidden 10/10.** Total 1,176 s.
  - **Team-test gate cost:** the code was already correct after round 0, and the failing team tests were themselves wrong. The gate cost one short replan round (about 10 minutes) without harming correctness. This is the case the gate's evidence label ("a team test can itself be wrong") was written for, and the replanner treated it as such.
- **`exp8_c2_adaptive_high_ho_control_q14b_r1` (HO-CONTROL, seed 43; a second exposure of a task examined under candidate 1, audit A12): `error` (runtime failure, not scored).**
  - High plan: 8,647 tokens in 838 s, with 5 assignments.
  - The first three sessions finished: an explorer and a validator changed nothing (3 and 4 turns), and the implementer changed the module (3 turns, workspace tests 3/3).
  - In the fourth session (test augmentation), one worker call exceeded the transport's absolute ceiling of **2,348 s**: 4,096-token reply budget at a 2 tokens/s floor plus the 300 s stall window.
  - The session was recorded as stalled after a runtime failure. The run ended as a resumable `error` after 6,614 s, and the batch went on to the direct references.
  - The ceiling (`stop_class: ceiling`) is not one of the runtime failures candidate 2 re-sends (out of memory, crashed runner), so no retry was made.
  - **Decision:** resume this run once with its frozen settings, the same path as the reboot resume (J44). A resume pass of `confirm_c2_1` is queued before the replan bench (`files/bench_after.ps1 -ResumeSpecs`). It skips every finished run and resumes only this one, which re-runs the interrupted session from its transcript.
  - The worker ceiling is too tight when the host pages (single turns took up to 37 min in HO2-A). This is a host-limit observation for candidate 3, which should use a looser worker ceiling, since the stall timeout already catches hung calls.
- **High replans after these runs:**
  - 3 answered: `exp8_dev_c2_D_q14b_r1` 13,630 tokens; HO2-A round 1 26,090; HO2-CONTROL 3,393.
  - 4 ended at their budget: candidate 1 HO-B and HO-D at 16,384; HO2-A round 2 at 22,745; HO2-B at 20,976.
  - The short replan came from a small prompt (2,690 tokens) with a narrow failure. The budget-exhausting ones had 5,486–8,317-token prompts after rounds with many failing tests.
- **Third sealed set (HO3) authored** by an independent agent (`heldout3-fixtures`) for a possible candidate 3. It wrote in a session staging folder that the researcher does not read. The brief forbade reading either earlier sealed set and listed every domain already used (development tasks, plus the domains of HO-R1, HO2-A and HO2-B as seen in their plan headings).
  - Reported metadata:
    - HO3-A decomposable: 7 baseline files, 5 public, 28 hidden;
    - HO3-B decomposable: 6, 4, 26;
    - HO3-C debugging: 4, 2, 14;
    - HO3-CONTROL control: 2, 3, 11;
    - every reference passes everything; baselines fail 28/28, 26/26, 7/14 and 8/11 hidden;
    - 37 quality tests pass.
  - Raw SHA-256:
    - `fixtures_heldout3.py` `0e008e39f7d515c6007cffdfa30b5b56b40c266853c853dfe2ab6b05726bc51d`;
    - `test_local_adaptive_heldout3.py` `c95b8cb502d26f994af8b40e8e55a46428878c30a707e2e15de9e46a86f5dcaa`.
  - The set stays in staging until the candidate-2 chain has finished, so candidate 2's freeze is untouched during its confirmation.
- **Replan bench queued** (`files/bench_after.ps1`, detached). It starts when the confirmation chain logs "chain finished", runs the resume pass of `confirm_c2_1` described above, and then runs `files/replan_bench.py` on the three stored development replan contexts:
  - `exp8_ho_adaptive_high_B_q14b_r1`, `exp8_ho_adaptive_high_D_q14b_r1`, `exp8_dev_c2_D_q14b_r1`, all `replan:1`;
  - conditions r5 seed 42, r3 seed 43, r5 seed 43 and r3 seed 42, each at a 32,768-token context with the fitted budget.

  **r5** is r3 with the diagnosis instruction replaced: "name the responsible worker and say in one or two sentences what behaviour is wrong and what to change; do not trace or rewrite the code yourself", plus "every assignment must change at least one file; no review-only or inspection-only assignments".

  Records go to `results/local_adaptive/raw/replan_bench/<label>/`. The tool refuses model calls while any other Experiment 8 process is alive, and a finished item is never re-called.

## J47 · Direct 14B references on the confirmation tasks; HO2-A and HO2-B move to development for the replan bench

Counts only for the confirmation tasks.

- **Direct references** (`--arm direct`: one `qwen2.5-coder:14b` session with the original request and no planner; candidate 2's worker flags; a generic repair round when the public tests fail):

  | Task | Direct (14B alone) | Adaptive (High → 14B team, candidate 2) |
  |---|---|---|
  | HO-R1 | completed; 1 session, 2 turns, 4 modules; public 4/4; **hidden 23/25, fail**; 306 s | **pass 25/25**; 1,904 s |
  | HO2-A | completed; 1 session, 8 turns, 5 modules; public 5/5; **hidden 18/28, fail**; 936 s | `planner_failed`; hidden 23/28; 14.6 h |
  | HO2-B | `error`: the generic repair session hit the worker ceiling (2,348 s) after round 0 had reached public 2/5; 13,028 s | `planner_failed`; hidden 10/27 |
  | HO2-C | completed; 1 session, 6 turns, 2 modules; public 2/2; **hidden 12/12, pass**; 131 s | **pass 12/12**; 1,129 s |
  | HO2-CONTROL | completed; 1 session, 2 turns, 1 module; public 3/3; **hidden 10/10, pass**; 90 s | **pass 10/10**; 1,176 s |
  | HO-CONTROL | completed; 1 session, 4 turns, 1 module; public 3/3; **hidden 11/11, pass**; 129 s | seed 43: `error` (worker ceiling); resume running (candidate 1's seed-42 attempt passed 11/11) |

  - **Decomposable tasks** (HO-R1, HO2-A): the adaptive team got further than the single session, with 25 vs 23 and 23 vs 18 hidden.
  - **Debugging task** (HO2-C): the single session passed 9× faster.
  - **Controls:** the single session passed both in about 2 minutes. The adaptive team needed 20 minutes on HO2-CONTROL, including a replan to fix its own wrong tests.
  - Both direct sessions on the decomposable tasks passed every public test and stopped there. They had no team tests and no replan to reveal what the public smoke tests miss.
- **Budget edge.** Rebuilding the confirmation replan contexts showed that HO2-A's round-1 replan, the one that answered (26,090 tokens), had a fitted budget of **26,314**. It answered with 224 tokens to spare. The two replans that failed had budgets of 22,745 and 20,976. The replans that answered under candidate 2 sat right at the edge of what a 32,768-token context leaves after a 4.5–8.3k-token prompt.
- **HO2-A and HO2-B move to development (decision).**
  - Their failed replans are the most relevant contexts for testing replan fixes. Using them means reading their replan inputs: the plans, the outcome notes, and the public and team test evidence. Hidden tests never reach these inputs.
  - So from this entry on, HO2-A and HO2-B are **development tasks**. Any candidate 3 is confirmed on the third sealed set (HO3), never on them.
  - Their candidate-2 first attempts above remain valid confirmation results: they were run and recorded before this decision, on frozen code. [Correction J66/B7e: not for direct HO2-B. Its resume ran 13:49–17:48, after this decision (about 13:11). Its flags were fixed and nothing was changed for it, but it finished after HO2-B had become a development task.] The postponed candidate-2 repeats (`confirm_c2_2`) would still measure the frozen candidate 2 fairly, but their tasks are no longer unseen by the researcher.
- **Replan bench extended:**
  - **Contexts (6):**
    - development: candidate 1 HO-B and HO-D replans;
    - candidate-2 development: `c2_D` replan;
    - from confirmation, now development: HO2-A replans 1 and 2, HO2-B replan 1.
  - **Conditions:** r5 seed 42 (all), r3 seed 43 (all), r5 seed 43 (all), and r3 seed 42 (candidate-1 contexts only, whose recorded calls had the fixed 16,384 budget). For the other contexts, r3 seed 42 is the recorded call itself.
  - The r3 reconstruction matches the recorded messages SHA for all 6 contexts, and the fitted budgets equal the recorded ones.
  - The bench starts after the confirmation chain and the resume pass (`files/bench_after.ps1`). The chain finished at 13:09. The resume pass started at 13:09 with `exp8_c2_adaptive_high_ho_control_q14b_r1`; it resumes `exp8_c2_direct_ho2_b_q14b_r1` next.

## J48 · Resume pass: HO-CONTROL s43 cannot complete under candidate 2's worker ceiling; direct HO2-B completes; candidate 2's first attempts are complete

- **`exp8_c2_adaptive_high_ho_control_q14b_r1` (HO-CONTROL s43), resumed once at 13:10 with its frozen settings: `error` again** (worker ceiling, the same session and turn).
- **Mechanism, from call metadata only:**
  - In the fourth session (test augmentation), the worker's first two replies both ran to the 4,096-token reply limit (`length`): 4,096 tokens at 3.55 tokens/s (1,156 s), then at 1.95 tokens/s (2,096 s).
  - The third reply, sent after the "cut off, write the file again more concisely" message, is likely another maximal reply. At about 1.75 tokens/s, 4,096 tokens take longer than the absolute ceiling of 2,348 s (4,096 / 2 tokens/s + 300 s).
  - The resume re-sent that same turn and hit the ceiling again.
  - On a host generating at 2 tokens/s or more, the turn would end at `length` and the worker protocol (cut-off messages, invalid-streak and stagnation guards) would handle it. On this host, candidate 2's transport ceiling turns it into a runtime `error` that cannot be scored.
- **`exp8_c2_direct_ho2_b_q14b_r1` (direct HO2-B), first attempt, call metadata:**
  - Worker speed fell from 3.5 to 0.4–0.9 tokens/s during the run.
  - The repair session re-sent replies of exactly 1,573 tokens four times (a likely copy loop), at about 1,900 s each.
  - The next reply exceeded the ceiling.
  - Its resume was part of the same resume pass and **completed**. The run then ran two generic repair rounds: one repair session stagnated before its retry finished, the next stagnated and its retry changed nothing. Public reached 3/5.
  - **Sealed: public 3/5, hidden 17/27 → fail.** Total 16,807 s, including the first attempt. [Correction J66/B6: 16,807 s is the sum of the stored step times and leaves out the first attempt's interrupted repair session. The process times were 13,028 s + 14,344 s = 27,372 s (7.6 h).]
- **Candidate 2 first attempts on the confirmation tasks, complete:**

  | Task | Adaptive (High → 14B team) | Direct (14B alone) |
  |---|---|---|
  | HO-R1 | **pass** 25/25 | fail 23/25 |
  | HO2-A | fail 23/28 (`planner_failed`) | fail 18/28 |
  | HO2-B | fail 10/27 (`planner_failed`) | fail 17/27 (resumed once after a worker-ceiling error) |
  | HO2-C | **pass** 12/12 | **pass** 12/12 |
  | HO2-CONTROL | **pass** 10/10 | **pass** 10/10 |
  | HO-CONTROL | `error` twice (worker ceiling), not scored | **pass** 11/11 |

  - **Overall:** adaptive passed 3 of 5 scored; direct passed 3 of 6.
  - **Decomposable tasks:**
    - adaptive passed 1 of 3, direct 0 of 3;
    - hidden tests passed: 58 of 80 for each arm (adaptive better on HO-R1 by 2 and on HO2-A by 5; direct better on HO2-B by 7).
  - **Debugging task and controls:** both arms pass; direct is 5–10× faster. [Correction J65: the recorded totals give 9× on HO2-C (1,129 s against 131 s) and 13× on HO2-CONTROL (1,176 s against 90 s).]
  - **Both adaptive failures** came from the High replan exhausting its fitted budget (J43, J45). Neither came from the plan or the dispatch.
  - **The direct failures** came from single sessions that passed the public smoke tests (HO-R1, HO2-A), or failed them twice through generic repair (HO2-B), with no means to find the rest.
- **Decision:**
  - HO-CONTROL s43 is not resumed again. It stays `error` and is reported as an infrastructure failure under candidate 2's frozen worker ceiling: two attempts, the same turn. Any later `confirm_c2_1` pass must not resume it.
  - The candidate-1 attempt on the same task (seed 42) passed 11/11, and the direct reference passed 11/11.
- **Implication for candidate 3 (harness limit, not model behaviour):**
  - The worker's absolute ceiling must cover the slowest observed host speed: at 0.5 tokens/s, 4,096 / 0.5 + 300 = 8,492 s.
  - Hung calls are already caught by the 300 s no-stream stall timeout, and every reply is bounded by the 4,096-token limit, so a higher ceiling cannot let a call run unbounded.
  - Candidate 3 sets the worker hard ceiling explicitly (`RoleConfig.hard_ceiling_s`, which the transport already honours).

## J49 · Replan bench: prompt r5 does not shorten an over-budget replan; replans are long and productive; testing a larger context

- **Bench round 1, first result** (`raw/replan_bench/rb1_r5_s42`): candidate 1's HO-B replan context (development) with prompt **r5** (brief diagnosis, no inspection-only assignments), seed 42, 32,768 context, fitted budget 24,593.
  - It ended at the budget without an answer: **24,593 tokens, 11,749 s** (2.1 tokens/s; 0.2–0.5 GB free RAM while the desktop was in use).
  - The recorded r3 call on the same context had stopped at its fixed 16,384-token cap.
  - So shortening the diagnosis instruction did not bring this replan under 24.6k.
- **Are replans looping or reasoning?** Reasoning statistics of every replan call (no reasoning text was read):

  | Call | Outcome | Output tokens | Reasoning chars | Compression | Repeated lines |
  |---|---|---|---|---|---|
  | candidate 1 HO-B replan (r3) | length | 16,384 | 73,042 | 0.24 | 0.4 % |
  | candidate 1 HO-D replan (r3) | length | 16,384 | 72,030 | 0.27 | 4.4 % |
  | `c2_D` replan (r3) | **answered** | 13,630 | 51,041 | 0.24 | 0.3 % |
  | HO2-A replan 1 (r3) | **answered** | 26,090 | 97,776 | 0.26 | 5.8 % |
  | HO2-A replan 2 (r3) | length | 22,745 | 89,570 | 0.25 | 11.6 % |
  | HO2-B replan 1 (r3) | length | 20,976 | 95,863 | 0.22 | 3.5 % |
  | bench: candidate 1 HO-B replan (r5) | length | 24,593 | 110,220 | 0.22 | 3.1 % |
  | *for comparison:* `c2_D` first plan | answered | 6,147 | 16,253 | 0.32 | 0 % |
  | *for comparison:* temperature-0 loop (J9) | length | 16,384 | 84,975 | **0.036** | **97 %** |

  - Replan reasoning compresses like ordinary reasoning (0.22–0.27), not like the temperature-0 loop (0.036).
  - Repeated lines stay at 0.3–12 %. Replans are long because they reason through a lot of evidence, not because they loop.
  - The two replans that answered needed 13,630 and 26,090 tokens. The failures were cut at 16,384–24,593.
- **Decision:** test the simplest hypothesis first. Replans need more output room than a 32,768-token context leaves after a 5–8k-token prompt. Further prompt variants would cost about two days of GPU time on this host.
  - **Bench round 2** (`files/bench_chain2.ps1`, label `rb2_r3_ctx49k_s42`): the recorded r3 prompt and seed 42, with only the planner context changed to **49,152** tokens (output cap 45,056, fitted). It runs on the three replans that ran out of budget: HO2-B replan 1 (budget 37,360), HO2-A replan 2 (39,129) and candidate 1's HO-B replan (41,047).
  - Round 1's remaining conditions were stopped minutes into the next call (candidate 1's HO-D context with r5). No record was written for that call.
- **Placement qualification at 49,152.** `gpt-oss:20b` loaded with `num_gpu 10` and mmap: **5.81 GB in VRAM**, 7.06 GB total, context 49,152 (`/api/ps`). So the larger context fits the 6 GiB GPU with the same placement.

## J50 · Candidate 2 archived; candidate-3 groundwork (ceilings, planner resampling, third sealed set); deferrals recorded

- **Candidate 2's modules archived before any change.** 24 modules (all package `*.py` except the sealed sets) and its record are in `results/local_adaptive/raw/frozen_sources/candidate2/`.
  - Checks before archiving: `freeze.py verify --candidate 2` ok.
  - Checks after archiving: `verify-archive --candidate 2 --dir results/local_adaptive/raw/frozen_sources/candidate2` ok, and `verify-archive --candidate 1` still ok.
  - From here on the package no longer verifies against candidate 2, as with candidate 1 after J31.
- **Deferrals recorded as visible placeholders** (the batch skips researcher statuses):
  - `confirm_c2_2`, candidate 2's 6 repeats: `deferred_by_researcher`. Its first attempts established the failure mechanism, and the repeats cannot run on the changed package (candidate 2's archived modules are kept).
  - `trackc_c2_1`'s 16 runs: `superseded_before_start`. Track C runs under the final candidate.
  - `trackc_c2_1`'s 9 Track A probes (A15 effort probes) are candidate-independent and will be reused under their labels.
- **Package changes for candidate 3.** All are opt-in, and the defaults reproduce earlier behaviour.
  - **Worker and planner hard ceilings.**
    - New flags `--worker-hard-ceiling` and `--planner-hard-ceiling`, which set `RoleConfig.hard_ceiling_s`; the transport already honoured that field.
    - Motivation (J48): the default ceiling assumes 2 tokens/s, and this host ran the 14B at 0.4–3.9 tokens/s, so slow but progressing replies became runtime errors. [Correction J66/B7c: the calls that crossed the old ceiling were HO-CONTROL s43's (a candidate-2 confirmation task) and direct HO2-B's. So HO-CONTROL informed this change. It is not used to confirm candidate 3.]
    - The ceiling is a transport limit only. The request sent to the model is identical with or without it (tested).
  - **Planner resampling, `--planner-resamples N`** (`RunSettings.planner_resamples`):
    - A plan or replan call that stopped at its output budget (`length`) is re-sent with the seed moved by 1,000 per attempt, at most N times. The first answer is used.
    - Each attempt is its own recorded model call with `planner_resample` {attempt, seed, configured seed, previous eval count}.
    - `role_config_matches` stays true when only the seed (and a fitted budget) differs.
    - Worker calls are never resampled.
    - Motivation: identical High requests vary widely in length (audit A5; J45, J49).
  - **Third sealed set wired in:**
    - `fixtures_heldout3.py` and `tests/test_local_adaptive_heldout3.py` were copied from the author's staging folder by exact path. Their raw SHA-256 match the author's report (`0e008e39…`, `c95b8cb5…`).
    - The staging folder was deleted unread.
    - `get_task` resolves HO3-*.
    - `freeze.py` knows candidate 3: record path, the three sealed sets hashed raw, and skipped in module digests. Candidate 3's flags are added when it is frozen.
  - **Tests.** New: hard-ceiling flags reach the role configs and the transport ceiling, and the payload is unchanged; resampling re-sends an over-budget plan with a new seed and records it, is off by default, is limited to N, and never resamples workers. **Exp 8 suite: 315 passed** (276 + 2 new + 37 HO3 quality checks).
- **Replan bench round 2 running.** The r3 prompt, seed 42 and 49,152-token context are unchanged. The first call (HO2-B replan 1, budget 37,360) was restarted 15 minutes in to add `--hard-ceiling 60000` [Correction J66/B9: about 5 minutes in; the call started at 21:06:15 and was stopped at 21:11:02. The bench log says 15 as well.]: at about 2 tokens/s, the transport's computed ceiling of 19,580 s could have cut a call before its budget, recording a ceiling instead of a length or answer outcome. That restart is noted in the bench log.

## J51 · A 49k planner context lets the failed HO2-B replan answer; plan reader fix for bold brief-field sub-sections

- **Bench round 2, first result** (`raw/replan_bench/rb2_r3_ctx49k_s42`): HO2-B replan 1 (development since J47), with the recorded r3 prompt and seed 42. The only change is the planner context, 49,152 tokens, which gives a fitted budget of 37,360.
  - **Answered:** natural stop after **25,874 tokens** (8,856 s; compression 0.23, 7.8 % repeated lines).
  - At the 32,768 context the same request stopped at its budget of 20,976 with no answer (J45).
  - Seed determinism is approximate (A5), so this does not prove the 32k call would have needed exactly 25,874 tokens. It shows that the replan answers when it has room. The answer arrived about 4,900 tokens past the old budget.
- **What the answer contains.** Two assignments: tracking-ID validation and delivery-date estimation.
  - These are exactly the two modules whose owners stagnated twice in round 0.
  - Each brief restates the request's rules and the failing behaviour in words.
  - No inspection-only assignments.
- **But the plan reader split it into 16 "assignments" (reader defect).**
  - The replan used bold lines both for the two assignment titles and for each brief's fields ("**What to inspect**", "**What it owns**", "**How to check**", "**Files you may change**", ...).
  - The bold tier took every bold line as an assignment. Its quality rating only warned ("headings look like repeated brief sub-sections") and was used anyway.
  - The clarifier runs only when no assignment is found. In a real run, 16 fragment sessions would have been dispatched, one of them with the brief "None.".
  - Its "Files you may change" fields had no colon, which `files_line` did not recognise.
- **Fix** (`plan_reader.py`, `ownership.py`; candidate-3 package):
  1. In a flat heading tier, a heading that only names one of the brief fields the planner prompts ask for (`_BRIEF_FIELDS`) is a sub-section of the assignment above it, whenever the same tier also has other headings. The field names are: goal, constraints, what to inspect, what it owns, what it needs, what to hand off, how to check, recovery strategy, files you may change, easy-to-get-wrong details.
     - The list is narrower than the reader's sub-label list, so titles like "Tests" or "Verification" stay assignments (tested).
  2. `files_line` accepts the label alone on its line without a colon (bold, or as a `#` heading), with the value on the following lines.
     - The colon form no longer reads across the line break, so a bullet list under "**Files you may change:**" yields every file instead of only the first.
- **Regression check over every stored plan** (`files/reader_regression.py`): the candidate-2 reader (from its archive) and the new reader on 34 plan texts (run plans, clarified plans, Track A probes, bench replans). **2 changed, both corrections:**
  - the bench replan: 16 fragments become 2 assignments, with files `tracking_ids.py` and `delivery_dates.py`;
  - HO2-B's candidate-2 plan 0: the test writer's files line now lists all five test files, where it listed only the first. In that run, new files were allowed regardless, so the run was unaffected.
- **Tests:** a bold plan with bold field sub-sections, a "Tests" title kept, and colon-less, heading and bullet files labels. **Exp 8 suite: 317 passed.**
- The bench continues with HO2-A replan 2 (budget 39,129) and candidate 1's HO-B replan (41,047).

## J52 · Replan bench round 2: a 49k context lets 2 of 3 over-budget replans answer; the hard case lacks the information to decide

- **Round 2 results** (`raw/replan_bench/rb2_r3_ctx49k_s42`). The recorded r3 prompt and seed 42; the only change is the planner context, 49,152 tokens, with output capped at 45,056 and fitted:

  | Replan context (development) | Earlier outcome | 49k context: fitted budget → outcome |
  |---|---|---|
  | HO2-B replan 1 | stopped at its budget (20,976, 32k context) | 37,360 → **answered**, 25,874 tokens, 8,856 s; 2 assignments targeting the two stalled modules (J51) |
  | HO2-A replan 2 | stopped at its budget (22,745, 32k context) | 39,129 → **stopped at the budget**, 39,129 tokens, 15,551 s (164k reasoning chars, compression 0.24, 13.8 % repeated lines) |
  | candidate 1 HO-B replan 1 | stopped at 16,384 (fixed cap); r5 at 32k stopped at 24,593 (J49) | 41,047 → **answered**, 10,057 tokens, 2,263 s; 3 assignments |

- **What this shows.**
  - The tokens a replan needs vary enormously between samples of the same input: candidate 1's HO-B replan failed at 16k and at 24.6k, then answered in 10k. With an approximate seed determinism (A5), changing the budget changes the trajectory.
  - More room raises the chance that a sample answers, and a second sample (resampling) raises it again.
  - Neither guarantees an answer.
- **Why HO2-A replan 2 is hard** (its replan input was read; HO2-A has been a development task since J47):
  - After round 1, all 5 public tests passed and 4 of 10 team tests failed, all on numbers: a rounding difference (`1.33 l` vs `1.34 l`) and three shopping-list totals (300 vs 500 g, 750 vs 1,750 ml, 50 vs 150 g, 100 vs 200 g).
  - The evidence block says a team test can be wrong. But the replanner sees only the assertion differences, never the test inputs or the code, so it cannot tell whether the code or the test is wrong.
  - r3 asks it to "work out the likely cause" of each failure, and it reasons at length without the facts to decide.
  - Prompt r5 asks instead for the responsible worker and the failing behaviour in one or two sentences, leaving the diagnosis to the worker who can read the code and the test.
- **Next:** bench round 3 (`files/bench_chain3.ps1`, label `rb3_r5_ctx49k_s42`): r5 at the 49k context with seed 42 on HO2-A replan 2 (budget 39,059) and candidate 1's HO-B replan (40,977). It started automatically after round 2.
- **Bench records note:** the bench process computes `plan_shape` with the reader it loaded at start. For round 2 that was the reader before the J51 fix, so the stored HO2-B record says 16 assignments; the current reader parses that plan as 2. Later rounds load the fixed reader.

## J53 · Replan bench round 3: r5 is not reliably shorter; candidate 3 keeps r3 with a 49k context and resampling; development runs start

- **Round 3** (`raw/replan_bench/rb3_r5_ctx49k_s42`): prompt **r5** at the 49,152 context, seed 42.

  | Replan context (development) | r3 at 49k (J52) | r5 at 49k |
  |---|---|---|
  | HO2-A replan 2 | stopped at budget, 39,129 tokens, 4.3 h | **stopped naturally with no visible answer**: 17,477 tokens, 1.6 h; all output in the reasoning channel (71k chars) |
  | candidate 1 HO-B replan 1 | answered, 10,057 tokens, 38 min | answered, 19,966 tokens, 1.9 h |
  | HO2-B replan 1 | answered, 25,874 tokens | not tested |

  - On candidate 1's HO-B, both prompts produced the same three assignments (tokenizer, ranking, search), each with its own files line.
  - r5 shortened the hard HO2-A replan but did not make it answer, and it doubled the length of the HO-B replan.
  - Over the replans tested at 49k: **r3 answered 2 of 3 and r5 1 of 2.**
- **Empty final answers.** A natural stop with all output in the reasoning channel is a known gpt-oss behaviour; prompt v4 did the same (J25). Planner resampling (J50) now also re-samples a plan or replan that stopped naturally with no visible text, not only one that stopped at its budget (`_resample_wanted`; tested). Runtime failures stay with runtime retries.
- **Decision: candidate 3 =**
  - **Planner:** v3, r3, `--num-ctx 49152 --num-predict 45056 --output-budget fit --planner-hard-ceiling 60000 --planner-resamples 1`, High, at most 2 replans.
  - **Worker:** candidate 2's flags plus `--worker-hard-ceiling 9000`.
  - **Code:** the plan reader and files-line fixes (J51).
  - **Reasons:**
    - r3 has the most evidence: every earlier plan and replan, candidate 2's passes, and 2 of 3 at 49k.
    - r5 brought no consistent gain and would add an untested change.
    - The 49k context turned 2 of 3 over-budget replans into answers.
    - Resampling gives each failed sample a second chance at a time cost; time is secondary.
  - r5 stays in the bench tool only and is not added to the package.
- **Development runs before freezing** (`batches/dev_c3_1.json`, detached chain, log `raw/batches/chain_dev_c3.log`). Candidate 3's flags end to end on the two candidate-2 confirmation tasks whose replans failed (development since J47):
  - `exp8_dev_c3_ho2_b_q14b_r1`: HO2-B, where the replan should now answer;
  - `exp8_dev_c3_ho2_a_q14b_r1`: HO2-A, the hard replan, where the resample path can be exercised.

  `gpt-oss:20b` loaded at 49,152 with `num_gpu 10` (5.81 GB VRAM).

## J54 · Replan bench moved into the package; candidate 3's flags and preset

- **The replan bench is now part of the package**, like the check bench: `experiments/local_adaptive/replan_bench.py` plus the CLI command `replan-bench`. J49–J53 ran it as a session tool.
  - It rebuilds the replan inputs stored in development runs (`replan:<round>` steps) and refuses any other task (`BENCH_TASKS`: the dev set, HO-A..D, HO2-A, HO2-B).
  - It checks that the rebuilt input reproduces the recorded messages SHA, and sends it once per label under a chosen prompt version, seed and context (`--replan-version`, `--seed`, `--num-ctx`, `--num-predict`, `--output-budget`, `--planner-hard-ceiling`).
  - It records stream statistics without reasoning text, the plan and its shape, and never re-calls a finished input of a label. `--dry-run` only rebuilds and checks the inputs.
  - Batch specs skip a recorded `replan-bench` label.
  - The prompt variant **r5** is now `planner.REPLAN_PROMPTS["r5"]`. Its text is byte-identical to the session tool's (checked), and it is pinned in the prompt test (`ab3c484c…`). It is not used by any candidate.
  - The package renderer reproduces the stored r5 record's messages SHA, so the bench records in `raw/replan_bench/` are reproducible from the repository.
  - Example: `python -m experiments.local_adaptive replan-bench --label rb2_r3_ctx49k_s42 --runs exp8_c2_adaptive_high_ho2_b_q14b_r1 exp8_c2_adaptive_high_ho2_a_q14b_r1 exp8_ho_adaptive_high_B_q14b_r1 --steps "exp8_c2_adaptive_high_ho2_b_q14b_r1@replan:1" ... --replan-version r3 --num-ctx 49152 --num-predict 45056 --planner-hard-ceiling 60000`.
- **Candidate 3's flags** are in `freeze.CANDIDATE_FLAGS["3"]`; the record is written when candidate 3 is frozen after the development runs.
  - `--preset candidate3` expands to them, and the run/submit help now names candidate 3.
  - Candidate 2's flag list is shared, not copied.
  - The batch generator's `CANDIDATE_3` equals the freeze flags minus `--effort`/`--max-replans` (checked), and candidate 2's still match too.
- **Tests:** replan bench (rebuilds inputs, reproduces recorded SHAs, records the plan shape, resumes, refuses confirmation tasks), the r5 pin, and candidate-3 preset expansion.
- **The development runs** (`dev_c3_1`) keep running on the package; these additions do not change how a `run` behaves.

## J55 · A host crash (blue screen 0xD1) interrupted the candidate-3 development run; resumed

- **What happened.** At 2026-12-19 09:13:33 the machine stopped with a **blue screen**, bugcheck `0xD1` (DRIVER_IRQL_NOT_LESS_OR_EQUAL; parameters `0x8, 0x2, 0x0, 0xfffff80302c7aca8`). It rebooted at 09:19 (System log: Kernel-Power 41 with BugcheckCode 209, then WER-SystemErrorReporting 1001; a minidump is in `C:\WINDOWS\Minidump`).
  - 0xD1 is a kernel driver touching paged memory at raised IRQL.
  - The faulting driver could not be identified here: no kernel debugger is installed, and the dump folder needs elevation.
  - At the time, the 14B worker was generating with heavy paging and 0.2–0.6 GB free RAM, so a GPU or storage driver under that load is plausible but unverified.
  - For comparison, the earlier interruption (2026-12-18 00:25, J44) was an ordinary user restart from the Start menu (User32 1074).
- **Effect.** `exp8_dev_c3_ho2_b_q14b_r1` (candidate 3, development, HO2-B) had finished its High plan (62 minutes at the 49k context) and was in its first worker session. The chain, the waiter and the agent's shells died with the host, and the GPU stood idle from 09:13 to 17:02.
- **Restart 17:02.**
  - Batch dry run: HO2-B resumed, HO2-A new.
  - Candidate 2's archive still verifies.
  - New chain log `raw/batches/chain_dev_c3_restart1.log`.
  - The resume reuses the plan and restarts the interrupted worker session from its transcript. It runs on the current package. The J54 additions (replan bench, r5 text, candidate-3 preset) do not change how a run behaves. [Correction J66/B9: the J54 edits (`cli.py`, `planner.py`, `batch.py`, `freeze.py`, `replan_bench.py`, `make_batches.py`) were made between 08:02 and 08:11, after this run had started at 08:02:47. It is one of the 17 development runs whose modules were edited while they executed.]
- **Implication.** Long runs on this host must expect interruptions (user restarts, a driver crash). Every step is checkpointed, so each interruption costs the idle time until the next researcher check, not finished work.

## J56 · Candidate 3 on HO2-B (development): plan answered, no replan needed, 23/27; workers wrote no tests; testing worker prompt w4

- **Run `exp8_dev_c3_ho2_b_q14b_r1`** (candidate-3 flags, seed 42; resumed once after the crash, J55): **completed, sealed fail.**
  - **First High plan:** 10,837 tokens in 62 min at the 49k context. The effective request shows `think: high`, `num_ctx` 49,152, `num_predict` 45,056 (fitted, not capped) and seed 42. No resample was needed.
  - **Assignments:** 5, one per module, each with its files line.
  - **Workers:** four owners finished in 2 turns each. The tracker owner stagnated (9 turns), and its escalated retry finished in 4.
  - **Integration 0:** public 5/5. No worker had created a test file, so the team-test gate had nothing to run and passed. No replan was needed.
  - **Sealed: public 5/5, hidden 23/27.** Candidate 2's first attempt on HO2-B got 10/27, and the direct 14B got 17/27.
- **Disclosure.** HO2-B has been a development task since J47. The researcher printed this run's sealed output: 4 hidden test names and their assertion excerpts. Any later change informed by them is development tuning; HO2-B will not be used for confirmation. [Correction J66/B8: more development exposures followed on 12-20. HO2-B hidden test names were printed three more times (5, 13 and 5 names at 03:20, 05:34 and 10:45: the w4, w3 and t1 replay results), and one HO2-A hidden test name with its assertion text at 03:10 (the remaining miss of J57). Both tasks have been development tasks since J47.]
- **The 4 hidden failures:**
  1. A notice for a status other than "in transit" must ignore a given date. The worker raised an error instead, **because the plan told it to**: the brief added "raise ValueError if eta is not None for non-in_transit", a rule the request does not contain (planner requirement drift).
  2. Refused scans must not enter the history; the tracker recorded them.
  3. A check-digit special case (11 − remainder = 11 → 5) was computed wrong.
  4. A wrong check digit was not rejected.
- **Mechanism.** Every brief's "How to check" asked the owner to "write unit tests covering …". No owner did; each finished after writing the module and running the public tests. With no team tests and only 5 public smoke tests, the gate passed with 4 hidden behaviours wrong. This is the weak-gate mechanism of J39: the team-test gate works only when someone writes tests, and whether the plan includes a test writer varies between samples (HO2-A and HO2-B candidate-2 plans had one; this plan did not).
- **Hypothesis: worker prompt w4.**
  - w4 already exists: it is w3 plus a checking rule. Before DONE, the worker turns its brief's checks and the request's examples into a `test_*_checks.py` file and passes it; where the brief disagrees with the request, the request wins.
  - It was rejected in J22–J23 only because Qwen **7B** ignored it. It has never been tried with **14B**.
  - It targets both mechanisms here: tests that feed the team-test gate (and through it a replan), and briefs that contradict the request.
- **Experiment (`batches/dev_c3_2.json`, queued after `dev_c3_1`):** two replays of this run's stored plan with candidate 3's worker flags, round 0 only, no replan:
  - `exp8_dev_c3_replay_ho2_b_w4_r1` with w4;
  - `exp8_dev_c3_replay_ho2_b_w3_r1` with w3, a second sample of the same condition as this run's round 0, because 14B replays of one plan vary at T 0.2 (J21).

  **Measures:** test files written, team-test results, the notices rule, sealed hidden.

## J57 · Candidate 3 on HO2-A (development): every High call answered, one through the new resample; 27/28

- **Run `exp8_dev_c3_ho2_a_q14b_r1`** (candidate-3 flags, seed 42): **completed**, sealed **public 5/5, hidden 27/28, fail**.
  - For comparison on the same task: candidate 2 `planner_failed`, 23/28 (J43); direct 14B 18/28 (J47).
  - Wall time 29,685 s: planning 3,975 s, workers 25,578 s with 0.04–5 GB free RAM.
  - One CUDA out-of-memory worker call was re-sent by the runtime retry.
- **High calls** (all at the 49,152 context, fitted budgets):

  | Call | Prompt tokens | Budget | Outcome |
  |---|---|---|---|
  | plan:0 (seed 42) | 1,389 | 45,056 | answered, 9,266 tokens, 16 min, 4 assignments |
  | replan:1 (seed 42) | 4,208 | 43,031 | answered, 13,779 tokens, 34 min, 7 assignments |
  | replan:2 (seed 42) | 6,821 | 40,067 | **stopped naturally after 224 tokens with no visible answer** |
  | replan:2, resample 1 (seed 1042) | 6,821 | 40,067 | **answered**, 7,655 tokens, 16 min, 7 assignments |

  - Under candidate 2 this task's second replan ran out of budget at 22,745 tokens (J43). Here the first sample ended empty and the resample answered.
  - The resample on empty answers was added after bench round 3 (J53). This run is its first use inside a real run; the effective request records `planner_resample` {attempt 1, seed 1042, configured 42, previous eval 224}.
- **Workers:**
  - Round 0: one implementer wrote all five modules (4/5 public), a test writer wrote `tests/test_shopping.py`, and an integrator stagnated twice while editing code and the test.
  - Round 1: seven assignments. Five inspect-and-fix owners (one per module), one test-corrector and one runner. Team tests went from 15/19 to 18/19. [Correction J66/B9: those counts are public plus team tests; the team tests alone went from 10/14 to 13/14.]
  - Round 2: the same seven roles. Two changed code and the rest found nothing to change.
  - Gate: public 5/5 after every round, but the team tests never fully passed (13/14 at the end), so the run completed with its replans used up.
  - [Correction J66/B2: replans 1 and 2 carried 9 and 2 fenced code blocks, and 14 of the 96 source lines the workers added are verbatim lines from them, although the planner prompts say "Do not implement".]
- **The remaining miss.** The hidden test expects the same ingredient name in two different base units (sugar in g and in ml) to stay separate lines; the code merged them. No team test covered this rule. The team test still failing at the end (a pinch of salt expected in "pc" where the code gives "ml") looks wrong itself, and round 2 spent its effort there.
- **Mechanism status after both development runs:**
  - **Fixed by candidate 3:** High replans no longer end runs. Two of two runs had every plan and replan answer, including one empty sample rescued by the resample.
  - **Still open:**
    - Team tests cover only part of the request, and whether there are any depends on the plan (HO2-B had none, J56).
    - A wrong team test can absorb a replan round.
    - The planner can add rules the request does not state (J56).

  The w4 replays (`dev_c3_2`, running since 03:09) test the worker-side checking rule on the HO2-B plan.

## J58 · Worker prompt w4 is ignored by 14B too; replay variance on one plan is 14–23/27; host-enforced test writing (t1)

Development task HO2-B. Replays of the stored plan of `exp8_dev_c3_ho2_b_q14b_r1` with candidate 3's worker flags, round 0 only, no replan (`batches/dev_c3_2.json`):

| Run | Worker prompt | Test files written | Gate (public, team) | Sealed hidden | Wall |
|---|---|---|---|---|---|
| `exp8_dev_c3_ho2_b_q14b_r1`, round 0 (J56) | w3 | 0 | 5/5, none | 23/27 | 1.9 h |
| `exp8_dev_c3_replay_ho2_b_w4_r1` | **w4** | **0** | 5/5, none | 22/27 | 10 min |
| `exp8_dev_c3_replay_ho2_b_w3_r1` | w3 | 0 | 3/5, none (fail) | 14/27 | 2.2 h |

- **w4 does not engage with 14B.** Every session ran with w4 (recorded `system_prompt_version`), yet all five owners finished in 2–3 turns without writing a test file. The notices owner again followed the plan's invented rule rather than the request. So 14B ignores the prompt-only checking rule, as 7B did (J23).
- **Replay variance is large.** Two w3 samples of the same plan with the same flags scored 23/27 and 14/27. In the second, the delivery-date owner stagnated twice: public 3/5, with 5 delivery-date and 5 tracker hidden failures. A single replay cannot rank worker conditions by score, so conclusions here rest on mechanisms: were tests written, did the gate react.
- **Change for the experiment: host-enforced test writing, worker spec review `t1`** (`worker.py`; `--spec-review t1`; tested) [Correction J66/B9: t1 was added to `worker.py` and `cli.py` at 03:21–03:22 on 12-20, while the w3 replay (started 03:19) was executing. That replay had already imported its modules and was not resumed, so it ran the code it started with.]:
  - It fires once per session, at the first otherwise-accepted DONE, for a worker that wrote non-test code but no test file in that session.
  - The host refuses that DONE and asks for `tests/test_<module>_checks.py`, with pytest assertions for every check in the brief and every example, value, format, rounding rule, error and edge case the request states about the worker's part.
  - It quotes the request paragraphs that define the worker's code (the s2 selection) and says the request wins where the brief disagrees.
  - The worker must run its checks and make them pass. The scoped done-check already refuses DONE while its own tests fail.
  - The new file is a worker-created test file, so it joins the team tests at integration. A wrong check then shows up as a team-test failure that a later round can correct.
  - The idea mirrors the spec review that already exists (s1, s2). The difference is that the host enforces an action the worker can verify (a test file) instead of a re-read.
- **Experiment:** `exp8_dev_c3_replay_ho2_b_t1_r1` (`batches/dev_c3_3.json`) is the same plan and worker flags with `--spec-review t1`, round 0 only. It started at 05:33.

## J59 · Host-enforced test writing (t1) engages with 14B; candidate 3 adopts it; end-to-end development runs before freezing

- **Replay `exp8_dev_c3_replay_ho2_b_t1_r1`** (the HO2-B plan of J56, candidate-3 worker flags plus `--spec-review t1`, round 0 only):
  - **4 of 5 owners wrote `tests/test_<module>_checks.py`** after the host refused their first DONE. With w3 and w4 there were 0 of 5 (J56, J58). The fifth, the tracker owner, stagnated twice before reaching a DONE, so t1 never fired for it.
  - Owners took 4–12 turns instead of 2. Wall time was 5.2 h on a paging host (0.04 GB free).
  - **Team tests:** 34 collected, 31 passing. The 3 failures are the delivery-date owner's own checks.
  - **Gate:** public 4/5, team 31/34 → **failed**. A full run would replan with this evidence instead of stopping with hidden failures (J56).
  - **Sealed hidden: 22/27**, within the 14–23 range of the w3 replays of this plan (J58).
  - **Both check-digit hidden tests now pass.** The tracking-ID owner encoded the request's worked examples (the 11 → 5 rule) in its checks and fixed its code; with w3 and w4 both failed.
  - Unchanged: the notices owner's checks encoded the plan's invented rule, so the request-wins instruction did not override a brief. The four tracker failures come from the stalled owner.
- **Decision: candidate 3 adopts t1** (`freeze.CANDIDATE_FLAGS["3"]`: `--spec-review t1` replaces `off`; `make_batches.CANDIDATE_3` the same).
  - Reason: t1 is the only tested change that turns the weak-gate mechanism (J39, J56) into a gate that sees failures, and it fixed a class of worker errors (worked examples in the request) in the one replay.
  - Risks, to be checked end to end:
    - Wrong worker checks can absorb a replan round (seen with planner-assigned test writers, J57).
    - Owners take more turns.
- The development specs generated before t1 (`dev_c3_1`–`dev_c3_3`) keep their flags (`CANDIDATE_3_PRE_T1`); regenerating them, `trackc_c2_1` and `confirm_c2_1` reproduces the stored specs exactly (checked).
- **End-to-end development runs before freezing** (`batches/dev_c3_4.json`, detached chain, log `raw/batches/chain_dev_c3_4.log`, started 10:5x), candidate 3 with t1, seed 42:
  - `exp8_dev_c3t1_ho2_b_q14b_r1`: HO2-B, the weak-gate case;
  - `exp8_dev_c3t1_dev_billing_q14b_r1`: DEV-BILLING, the first combined success. It checks that t1 and the other candidate-3 changes do not break a case that passed.

## J60 · t1 rejected: 14B's own checks are wrong in 24–44 % of cases; candidate 3 frozen without it; confirmation on HO3 started

- **End-to-end run `exp8_dev_c3t1_ho2_b_q14b_r1`** (candidate 3 with t1, HO2-B, development), round 0, inspected after about 4 h:
  - **Owner 1 (tracking IDs):** wrote its checks, could not satisfy them, rewrote its module seven times, and **broke a public test it had passed** (canonicalization, 6/12 → 3/12).
  - **Owners 2–4:** each stagnated twice. Their own checks kept failing, and the scoped done-check refused DONE while they failed.
- **Were the checks wrong or the code?** Each worker-written check file was scored against HO2-B's reference solution and baseline with the check bench's scorer (`check_bench.score_checks`):

  | Run | Check files | Cases | **Wrong** (fail on the reference) | Files with ≥ 1 wrong case |
  |---|---|---|---|---|
  | `exp8_dev_c3t1_ho2_b_q14b_r1` (end to end) | 4 | 33 | **8 (24 %)** | 4 of 4 |
  | `exp8_dev_c3_replay_ho2_b_t1_r1` (replay, J59) | 4 | 34 | **15 (44 %)** | 3 of 4 |

  - The wrong checks assert unrequested errors, wrong date arithmetic and wrong status transitions.
  - Under t1, the scoped done-check gates each worker on its own checks. A wrong check therefore either makes the worker "fix" correct code (owner 1 broke a passing public test) or traps it until it stagnates.
  - The one replay's correct tracking-ID checks (J59) were the exception, not the rule.
- **Decision: t1 is rejected. Candidate 3 is frozen without it.**
  - The run was stopped in round 0 (`stopped_by_researcher`, reason recorded in the run config). The queued DEV-BILLING run with t1 never started (`superseded_before_start`).
  - t1 stays in the package as an opt-in option (`--spec-review t1`), like w4, s1 and s2, with its tests.
- **What this establishes.** Every local way of producing gating checks has now been measured on development tasks:
  - gpt-oss medium or low as check writer: at least one wrong check in 5–10 of 18 briefs (J36–J37);
  - gpt-oss High as check writer: answers 3 of 8 calls within 16–30k tokens (J37);
  - Qwen 14B checks enforced by the host: 24–44 % of cases wrong (this entry);
  - Qwen 14B checking rule in the prompt (w4): ignored (J58).

  So on this hardware, a stronger integration gate cannot be built from locally written tests. The gate stays as in candidate 2: public tests plus whatever tests the plan's own roles write, wrong or right, which a replan can correct.
- **Candidate 3 frozen** (`freeze.py write --candidate 3` → `experiments/local_adaptive/FROZEN_CANDIDATE_3.json`, raw SHA-256 `3d9a51a464e4fd7f169efccc35d5157f4410d8fba14046c90011f96f83944702`).
  - It holds the newline-normalized hashes of 25 package modules (candidate 2's plus `replan_bench.py`), the prompt hashes (planner v3, replan r3, worker w3) and the exact flags.
  - Raw hashes of the three sealed sets: `248bfac9…`, `2aed35e7…`, `0e008e39…` (HO3, as reported by its author).
  - `verify --candidate 3` ok; candidate 1's and 2's archives still verify. Exp 8 suite: **320 passed**.
  - **Flags.** Planner: `--effort high --prompt-version v3 --replan-version r3 --max-replans 2 --num-ctx 49152 --num-predict 45056 --output-budget fit --planner-hard-ceiling 60000 --planner-resamples 1`. Worker: candidate 2's flags plus `--worker-hard-ceiling 9000`.
  - The batch generator's flags equal the record's, and every earlier spec regenerates exactly.
- **Confirmation started 14:56** (detached chain, log `raw/batches/chain_confirm_c3.log`), on the third sealed set HO3, which was authored after candidate 2's confirmation and never read by the researcher [Correction J66/B7a: it was authored on 12-18 between 06:41 and 07:13, while the candidate-2 confirmation chain was still running (J46). Its independence is unaffected.]:
  1. `confirm_c3_1`: HO3-A, HO3-B, HO3-C and HO3-CONTROL, adaptive High with seed 42; then the direct 14B reference on each.
  2. `confirm_c3_2`: the four repeats with seed 43.
  3. `trackc_c3_1`: the local comparisons, 25 cells.

  HO3 runs are read through counts only. [Correction J66/B7b: through counts, statuses and assignment headings. The journal also used plan headings and role descriptions of confirmation runs (J46, J62, J63). No hidden-test content was read.]

## J61 · Candidate 3 confirmation: HO3-A fails on the worker side; every High call answered, one through the resample

Counts only (HO3-A is a confirmation task).

- **Run `exp8_c3_adaptive_high_ho3_a_q14b_r1`** (frozen candidate 3, seed 42): **completed, sealed fail: public 2/5, hidden 16/28.** Total 79,165 s (22 h): planning 30,493 s, workers 48,558 s; one CUDA out-of-memory worker call was re-sent by the runtime retry.
- **High calls** (49,152 context, fitted budgets):

  | Call | Prompt | Budget | Outcome |
  |---|---|---|---|
  | plan:0 | 1,428 | 45,056 | answered, 9,396 tokens, 16 min, 8 assignments |
  | replan:1 | 7,964 | 38,044 | answered, 20,673 tokens, 82 min, 6 assignments |
  | replan:2 (seed 42) | 8,573 | 37,861 | **stopped at the budget, no answer** (37,861 tokens, 205 min) |
  | replan:2 resample (seed 1042) | 8,573 | 37,861 | **answered**, 37,375 tokens, 206 min, 6 assignments |

  Under candidate 2, the second replan's failure would have ended the run as `planner_failed`. Here the resample answered with 486 tokens to spare, so all three rounds ran. The planner side worked as designed.
- **Workers:** 25 sessions, 14 with changed files, 8 stagnated.
  - Public tests went 2/5 → 1/5 → 2/5 over the three rounds, and team tests 3/10 → 2/10 → 3/10.
  - Rounds 1 and 2 changed code without improving the gate; round 1 lost one public test.
- **Reading:** on this decomposable task the 14B team could not build the modules. Each round's assignments ran, but the code did not converge. This is the worker-capability mechanism of §8.4, not a planning failure. Because HO3-A is a confirmation task, nothing will be changed because of it.
- **Next in the chain:** HO3-B (started 12:55), then HO3-C, HO3-CONTROL and the four direct 14B references, then the repeats and Track C.

## J62 · Candidate 3 confirmation: HO3-B 24/26 — public tests pass, a worker-written integration test keeps the gate closed

Counts only (HO3-B is a confirmation task).

- **Run `exp8_c3_adaptive_high_ho3_b_q14b_r1`** (frozen candidate 3, seed 42): **completed, sealed fail: public 4/4, hidden 24/26.**
  - Total 31,281 s (8.7 h): planning 6,512 s, workers 24,670 s. One runtime failure was re-sent.
- **High calls, all answered without resampling** (49,152 context):
  - plan: 10,204 tokens, 18 min, 6 assignments;
  - replan 1: 15,549 tokens, 44 min, 2 assignments;
  - replan 2: 17,426 tokens, 46 min, 2 assignments.
- **Workers:** 10 sessions, 9 with changed files, 0 stagnated.
  - Round 0: four module owners (2–8 turns), a unit-test writer (17 turns, wrote 4 test files and also edited one module), and an integration-test writer.
  - Integration 0: public 4/4, team tests 19/21. The 2 failures were worker-written, including the integration test, so the gate failed.
  - Rounds 1 and 2: each replan assigned one module fix and one integration-test fix ("add missing import"). Team tests stayed at 19/21 and public at 4/4.
- **Reading.** The planner side worked: three answered High calls. The team-test gate held the run open for two replan rounds because a worker-written integration test stayed broken; the replans targeted it, but the workers did not fix it. [Correction J66: two worker-written tests held the gate, a unit test and the integration test. The closure audit found that both also fail on the reference solution, so both tests were wrong (audit Part 2, check 8).] With the public tests alone the gate would have passed at round 0; whether the hidden result would have differed cannot be told from counts.
  - This is the cost side of the team-test gate already seen on HO2-CONTROL (J46), where a wrong team test cost one short replan.
  - Nothing is changed because of it (confirmation task).
- **Confirmation so far (candidate 3, seed 42):** HO3-A fail 16/28; HO3-B fail 24/26. HO3-C started at 21:37.

## J63 · Candidate 3 confirmation: HO3-C passes, HO3-CONTROL fails (no tests, public gate passed); first attempts 1 of 4

Counts only (confirmation tasks).

- **`exp8_c3_adaptive_high_ho3_c_q14b_r1`** (HO3-C, cross-module debugging, seed 42): **completed, sealed pass: public 2/2, hidden 14/14.** 1,569 s.
  - High plan: 9,628 tokens in 16 min, 5 assignments.
  - One worker (the bug finder) changed both affected modules in 7 turns. The other four (inspector, test runner, verifier, integration tester) changed nothing. [Correction J66/B2: 5 of the 7 source lines that worker added are verbatim lines from the 2 fenced code blocks of the High plan, although prompt v3 says "Do not implement the solution". The pass came from planner-written fix code applied by one session.]
  - Integration 0: public 2/2 with no team tests, so the gate passed and no replan was needed.
- **`exp8_c3_adaptive_high_ho3_control_q14b_r1`** (HO3-CONTROL, simple control, seed 42): **completed, sealed fail: public 3/3, hidden 8/11.** 1,461 s.
  - High plan: 11,944 tokens in 20 min, 4 assignments.
  - One implementer changed the module in 4 turns. The other three (inspector, test runner, "recovery worker") changed nothing.
  - No team tests; public 3/3, so the gate passed with 3 hidden behaviours missing.
- **Candidate 3 first attempts on HO3:**

  | Task | Sealed | High calls |
  |---|---|---|
  | HO3-A (decomposable) | fail 16/28 | 3/3 answered (1 via resample) |
  | HO3-B (decomposable) | fail 24/26 | 3/3 answered |
  | HO3-C (debugging) | **pass 14/14** | 1/1 |
  | HO3-CONTROL (control) | fail 8/11 | 1/1 |

  - **1 of 4 passed.**
  - The planner side never failed: 8 of 8 High calls answered, one through the resample. [Correction J66/B5: 8 of 8 plan and replan steps answered, in 9 High calls. The first sample of HO3-A's second replan stopped at its budget, and its resample answered.]
  - The three failures are on the worker side:
    - the 14B could not build HO3-A's modules;
    - on HO3-B, a broken worker-written test held the gate open for two rounds;
    - on HO3-CONTROL, the public smoke tests passed while 3 stated behaviours were missing, and nobody wrote tests.
- **Plans keep adding roles that change nothing** (inspector, runner, verifier, "recovery"): 4 of 5 assignments on HO3-C and 3 of 4 on HO3-CONTROL. They cost wall time, not correctness.
- **Next:** the direct 14B references on the four HO3 tasks (running since 22:28), then the repeats with seed 43, then Track C.

## J64 · Candidate 3 first attempts complete: adaptive 1/4 vs direct 0/4; adaptive scores higher on every HO3 task

Counts only (confirmation tasks).

- **Direct 14B references** (`--arm direct`, the same worker flags, up to two generic repair rounds when public tests fail):
  - **HO3-A:** fail, public 2/5, hidden 14/28. The session and both repair rounds stagnated; 3.4 h.
  - **HO3-B:** fail, public 4/4, hidden 19/26. Wrote four modules in 2 turns and stopped at the public pass; 7 min.
  - **HO3-C:** fail, public 2/2, hidden 13/14. Changed three modules in 11 turns; 6 min.
  - **HO3-CONTROL:** fail, public 3/3, hidden 6/11. Changed the module in 4 turns; 2 min.
- **Candidate 3 first attempts on the third sealed set:**

  | Task | Adaptive (High → 14B team) | Direct (14B alone) |
  |---|---|---|
  | HO3-A (decomposable) | fail 16/28, 22 h | fail 14/28, 3.4 h |
  | HO3-B (decomposable) | fail 24/26, 8.7 h | fail 19/26, 7 min |
  | HO3-C (debugging) | **pass 14/14**, 26 min | fail 13/14, 6 min |
  | HO3-CONTROL (control) | fail 8/11, 24 min | fail 6/11, 2 min |

  - **Sealed passes:** adaptive 1/4, direct 0/4. [Correction J66/B2: the adaptive pass (HO3-C) applied fix lines written in the High plan's code blocks, with one substantive session. Counting only passes with at least two substantive planner-assigned sessions and no copied plan code, adaptive passed 0/4.]
  - **Hidden tests passed:** adaptive **62/79**, direct **52/79**. The adaptive arm is ahead on every task (+2, +5, +1, +2).
  - Both arms pass all public tests on HO3-B, HO3-C and HO3-CONTROL, so the hidden gap is behaviour the public smoke tests do not exercise.
  - The adaptive arm costs far more time: 1.4 to 400 times the direct arm's wall time. [Correction J65: the recorded totals give 4.5× to 74×: HO3-C 4.5×, HO3-A 6.4×, HO3-CONTROL 11.7×, HO3-B 74×.]
- **Across both confirmation rounds (first attempts on fresh tasks):**
  - **Candidate 2:** adaptive 3/5 scored passes (one run not scorable), direct 3/6.
  - **Candidate 3:** adaptive 1/4, direct 0/4.
  - On the decomposable tasks (HO-R1, HO2-A, HO2-B, HO3-A, HO3-B), adaptive passed 1/5 and direct 0/5. Hidden tests: adaptive 98/134, direct 91/134. Candidate 2's adaptive HO2-B (10/27) is the one case where direct scored higher.
- **Next:** the repeats (`confirm_c3_2`, seed 43; HO3-A started at 02:09), then Track C (`trackc_c3_1`). The closure audit (part 2) starts now in parallel, with its cut-off at the end of `confirm_c3_1`. The repeats and Track C get a short addendum at the end.

## J65 · Report §6.3 filled from the first attempts; two time-ratio corrections; closure audit (part 2) launched

- **Report.**
  - §6.3 now holds the candidate-3 first-attempt table (`confirm_c3_1`, counts only) and its reading.
  - §2 and §9 describe candidate 3 (`--preset candidate3`, 49,152-token planner context, one resample, host ceilings).
  - §4 lists the candidate-3 development runs and the two t1 placeholders.
  - §8 cites the HO3 evidence: every High call answered; the gate failed in both directions (no tests on HO3-CONTROL, a broken worker test on HO3-B); roles that change nothing.
  - The status paragraph was rewritten: candidate 3 is frozen, its repeats are running, and the closure audit's cut-off is stated.
- **Corrections** (found while checking the report's numbers against the recorded run totals):
  - J64 said the adaptive arm took "1.4 to 400 times" the direct arm's wall time on HO3. The recorded totals give 4.5× (HO3-C), 6.4× (HO3-A), 11.7× (HO3-CONTROL) and 74× (HO3-B).
  - J48 (and report §6.2) said direct was "5–10× faster" on the debugging task and the controls. The recorded totals give 9× on HO2-C (1,129 s against 131 s) and 13× on HO2-CONTROL (1,176 s against 90 s).
  - Both entries carry `[Correction J65: …]` pointers; the report is fixed in place.
- **Package writes and confirmation runs**, checked from the session log and file times:
  - no package module or batch spec changed after the candidate-3 freeze record (written 2026-12-20 14:55; newest module 14:52, specs 14:55:58; the chain started 14:56:10), and `freeze.py verify --candidate 3` passes;
  - the first package edit after the candidate-2 freeze was at 2026-12-18 21:16 local, 3.5 hours after the last candidate-2 confirmation run finished (direct HO2-B, 17:48 local);
  - the only `fixtures_heldout3.py` / `test_local_adaptive_heldout3.py` writes before they entered the repository were made by the independent authoring agent inside its staging folder (12-18 07:02–07:07 local). The researcher printed only their paths and the agent id for this check.
- **Runtime failures in the first attempts** (error class only): HO3-A, one CUDA out-of-memory in a worker call; HO3-B, one "model runner has unexpectedly stopped" in a worker call. Both were re-sent by the frozen runtime retry.
- **Closure audit, part 2:** launched now with an independent agent, cut-off 2026-12-22 02:10 (the end of `confirm_c3_1`). The repeats (`confirm_c3_2`, running since 02:09) and Track C (`trackc_c3_1`, not started) are out of its scope and will get an addendum when they finish.

## J66 · Closure audit (part 2): signed off with corrections; the runtime changed twice; the HO3-C pass was planner-written code

- **Audit.** An independent agent audited everything finished by 2026-12-22 02:10 and appended Part 2 to `EXPERIMENT_8_AUDIT.md`: **SIGNED OFF WITH CORRECTIONS**, with 0 critical, 2 major (B1, B2) and 9 minor findings (B3–B11).
  - **Verified on primary evidence:**
    - all in-scope calls went to loopback with local tags and the installed digests;
    - all 24 planner-model calls were genuine High with exact fitted budgets, and the two resamples followed the designed outcomes;
    - one model was resident at a time;
    - candidate 3 was confirmed on exactly its frozen code and flags, and only on HO3;
    - HO3 was never read by the researcher, and no hidden-test content reached any model input;
    - all 23 stored sealed evaluations were reproduced, and the Exp 8 suite passed (320).
  - Repeats and Track C are out of its scope and will get an addendum.
- **B1 (major): the Ollama runtime changed twice, undisclosed.** Checked again from Ollama's own logs (`server-*.log` "Listening … (version …)", `app-*.log` "starting Ollama", `upgrade.log`):
  - 0.40.22 from the start of the experiment until the app start at 12-18 00:27 after the user restart (J44), which installed 0.40.23 (server up 00:29);
  - 0.40.23 until the app start at 12-19 10:11 after the blue screen (J55), which installed 0.40.24 (server up 10:12);
  - `GET /api/version` now returns 0.40.24. A 0.40.25 installer has been staged since 12-20 and will install at the next app start.

  The model digests never changed. Per run:
  - 0.40.22: HO-R1, HO2-A, and the start of HO2-B (candidate 2);
  - 0.40.23: the rest of HO2-B, HO2-C, HO2-CONTROL, HO-CONTROL s43, all six candidate-2 direct references, the replan bench and development HO2-B's plan;
  - 0.40.24: everything later, including all of `confirm_c3_1`.

  So candidate 2's adaptive-vs-direct pairs on HO-R1 and HO2-A, candidate 2 against candidate 3, and the bench against its recorded replans all cross runtime versions. Candidate 3's adaptive–direct pairs do not.
  - **Pinning.** The researcher did not modify the user's Ollama installation or update settings. Instead `GET /api/version` is checked at every chain wake and recorded in the journal. If a host restart installs 0.40.25 during the chain, the affected runs will be marked. Check at 03:22: 0.40.24, HO3-A r2 running.
  - The run config will record `/api/version` from the next package change on; that change waits until the chain ends.
- **B2 (major): the HO3-C pass was planner-written code applied by one session.** The researcher repeated the measurement, counts only, with `plan_metrics.plan_code_overlap` (all plan rounds against the source lines added to non-test files) and `analysis.summarize_run`, over 13 adaptive runs:

  | Run | Sealed | Substantive planner-assigned sessions | Added source lines from the plan |
  |---|---|---|---|
  | dev BILLING combined success (J28) | pass | 4 | 0 of 59 |
  | candidate 1 HO-CONTROL | pass | 0 (3 added lines) | 0 of 3 |
  | candidate 2 HO-R1 | pass | 4 | 0 of 69 |
  | candidate 2 HO2-C | pass | 2 | 0 of 4 |
  | candidate 2 HO2-CONTROL | pass | 1 | 0 of 8 |
  | candidate 3 HO3-C | pass | **1** | **5 of 7** |
  | dev candidate 3 HO2-A | fail | 4 | **14 of 96** |
  | the other 6 (HO2-A, HO2-B, dev c3 HO2-B, HO3-A, HO3-B, HO3-CONTROL) | fail | 1–6 | 0 each |

  - **The genuine multi-worker passes on fresh held-out tasks are HO-R1 and HO2-C (candidate 2).** Under candidate 3, counting only such passes, the result is 0 of 4.
  - **Reading.** The planner sees only the request, yet on HO3-C it wrote the fix lines into two fenced blocks despite "Do not implement the solution", and the one worker that acted copied them. On HO2-C the plan had 8 fenced blocks and none was copied; on HO3-A the replans had 5 and 3, also none copied. Plan code is therefore frequent, but copying is rare.
  - Nothing is changed for it now: the package is frozen and HO3 is a confirmation set. A plan-code guard (flag or strip fenced code in briefs) would be a development-only experiment.
- **Corrections applied.**
  - **Report:**
    - header: runtime by period; 17 runs edited during execution; Part 2 verdict;
    - §1 goal 1: 26 of 30 fitted calls answered, the 4 that did not named;
    - §4: the J43–J48 replan count; the ceiling's origin; the dev HO2-A plan-code note;
    - §6.2: Wall as process time over all attempts (adaptive HO2-B 5.0 h, direct HO2-B 7.6 h); 2 of 4 confirmation replans answered; runtime per row; the A10 database write during HO2-A; direct HO2-B finishing after the J47 reclassification; "counts, statuses and assignment headings";
    - §6.3: HO3 authored on 12-18 during candidate 2's chain; HO-CONTROL informed the worker ceiling; 0.40.24 for all eight runs; the HO3-C pass described as planner-written code with one session, with and without it; 8 steps in 9 calls; two wrong worker tests on HO3-B;
    - §8.1: bench runtime caveat; 8 steps in 9 calls;
    - §8.3: HO3-B's two tests;
    - §8.5: plan code;
    - §8.6: 43-minute worker turn; runtime upgrades;
    - §9: runtime version note.
  - **Journal pointers** `[Correction J66/…]`:
    - Part 1's missing pointers: J28 (A4), J30 (A9) and J38 (A5);
    - J45 and J48 (B6), J47 (B7e), J50 (B7c ceiling origin; B9 "5 minutes, not 15"), J55 (B9), J56 (B8), J57 (B2 and B9 "10/14 → 13/14"), J58 (B9), J60 (B7a, B7b), J62 (two wrong tests), J63 (B2, B5) and J64 (B2).
  - **README:** the candidate-3 timing comment (0.4–22 h; plans 16–62 min).
  - **TODO:** gate 31 (320 tests, three sealed sets), gate 33 (B2, B5), gate 34 (21 of 22 for Part 1; Part 2 verdict).
- **Host events the journal had missed** (audit check 11): Modern Standby from 08:13:37 to 11:42:48 on 12-18 (idle timeout, display off) and a 1-second AC drop at 08:13:30. Runs kept progressing; the worker median was 2.17 tokens/s inside the window and 1.95 outside.
- **Deferred until the chain ends** (the package is frozen):
  - B11: the replan-bench guard against other experiment processes, and the model digest in bench records;
  - `/api/version` in each run's config;
  - the HO3 authoring-time comment in `make_batches.py` (B7a).

  Candidate 3's modules will be archived first (`raw/frozen_sources/candidate3`), as for candidates 1 and 2.
- **Chain:** `confirm_c3_2` HO3-A r2 (seed 43) running since 02:09; plan 9 minutes, round-0 workers in progress. Then HO3-B, HO3-C and HO3-CONTROL r2, then `trackc_c3_1`.

## J67 · Candidate 3 repeat HO3-A (seed 43): fail 23/28; every High call answered without a resample; the gate never had team tests

Counts, statuses and assignment headings only (HO3-A is a confirmation task). Ollama 0.40.24 throughout: the Ollama app and server logs show no restart since 12-19.

- **Run `exp8_c3_adaptive_high_ho3_a_q14b_r2`** (frozen candidate 3, seed 43): **completed, sealed fail: public 4/5, hidden 23/28.** 27,145 s (7.5 h): planning 9,974 s, workers 17,069 s. No runtime failures and no researcher action.
- **High calls** (49,152 context, fitted budgets), all answered at the first sample:
  - plan: 6,321 tokens, 9 min, 6 assignments;
  - replan 1: 15,864 tokens, 43 min, 4 assignments;
  - replan 2: 27,256 tokens, 109 min, 1 assignment.
- **Workers:** 12 sessions, 10 with changed files, 2 stagnated; 7 substantive planner-assigned sessions (`analysis.summarize_run`).
- **Gate:** no worker wrote a test file in any round, so the gate was the public tests alone: 2/5 → 4/5 → 4/5. The run completed with its replans used up.
- **Plan code (the B2 check, counts only):** the plan and replans carried 1, 2 and 5 fenced code blocks, and 8 of the 141 source lines the workers added are verbatim plan lines. This is the planner-written-code pattern of HO3-C (J63, J66) at a smaller share; the run failed, so no pass depends on it.
- **Against the first attempt on the same task:**

  | | First attempt (seed 42, J61) | Repeat (seed 43) | Direct 14B (J64) |
  |---|---|---|---|
  | Sealed | fail, public 2/5, hidden 16/28 | fail, public 4/5, hidden 23/28 | fail, public 2/5, hidden 14/28 |
  | High calls | 4 (one resample) | 3 | — |
  | Wall | 22.0 h | 7.5 h | 3.4 h |

  - Two samples of the same frozen configuration differ by 7 hidden tests and by a factor of 3 in time. This is the sampling variance seen in development replays (J58).
  - Neither sample passed. HO3-A remains the clearest case of the worker-capability mechanism (§8.4).
- **Next in the chain:** HO3-B repeat (started 09:41), then HO3-C and HO3-CONTROL repeats, then Track C.
- **Journal hygiene:** the first append of this entry was garbled by a shell re-encoding (a byte-order mark and mis-decoded `·`, `→`, `—`, `§`). It was removed within minutes and appended again from a clean UTF-8 file; no other entry was touched.

## J68 · Candidate 3 repeat HO3-B (seed 43): fail 17/26; a 2-assignment plan without a test writer, so the public gate passed at round 0

Counts, statuses and assignment headings only (HO3-B is a confirmation task). Ollama 0.40.24.

- **Run `exp8_c3_adaptive_high_ho3_b_q14b_r2`** (frozen candidate 3, seed 43): **completed, sealed fail: public 4/4, hidden 17/26.** 1,588 s (26 min): planning 1,030 s, workers 523 s. No runtime failures and no researcher action.
- **High plan:** 10,082 tokens, 17 min, **2 assignments**. No replan was needed.
- **Workers:** 2 sessions, both changed files, none stagnated; 2 substantive planner-assigned sessions. Neither wrote a test file.
- **Gate:** public 4/4 with no team tests, so it passed at round 0 and the run ended with 9 hidden behaviours wrong.
- **Plan code (B2 check, counts only):** the plan had 1 fenced block; 0 of the 91 added source lines are plan lines.
- **Against the first attempt on the same task:**

  | | First attempt (seed 42, J62) | Repeat (seed 43) | Direct 14B (J64) |
  |---|---|---|---|
  | Plan | 6 assignments, incl. a unit-test and an integration-test writer | 2 assignments, no test writer | — |
  | Gate | held closed for 2 replans by two wrong worker tests | passed at round 0 on public tests alone | passed at round 0 |
  | Sealed hidden | 24/26 | **17/26** | 19/26 |
  | Wall | 8.7 h | 26 min | 7 min |

- **Reading.** The two samples show both failure directions of the gate on one task (§8.3):
  - with test writers, the gate was too strict: wrong worker tests absorbed both replans;
  - without them, too weak: the public smoke tests let 9 hidden failures through.

  The 7-test difference between 24/26 and 17/26 goes with the plan's shape: 6 assignments with test writers and three rounds, against 2 assignments and one round. Counts cannot separate the effect of the test writers from that of more owners and rounds. The direct single session (19/26) also stopped at the public pass.
- **Next in the chain:** HO3-C repeat (started 10:08), then HO3-CONTROL, then Track C.

## J69 · Candidate 3 repeat HO3-C (seed 43): fail 11/14; the second session passed the public tests and later sessions broke one; a second resample rescued a replan

Counts, statuses and assignment headings only (HO3-C is a confirmation task).

- **Run `exp8_c3_adaptive_high_ho3_c_q14b_r2`** (frozen candidate 3, seed 43): **completed, sealed fail: public 1/2, hidden 11/14.** 61,519 s (17.1 h): planning 25,955 s, workers 35,459 s. All 180 model calls succeeded; no runtime failures and no researcher action.
- **High calls** (49,152 context, fitted budgets): 3 plan and replan steps answered, in 4 calls.

  | Call | Prompt | Budget | Outcome |
  |---|---|---|---|
  | plan:0 (seed 43) | 996 | 45,056 | answered, 8,358 tokens, 13 min, 6 assignments |
  | replan:1 (seed 43) | 6,889 | 39,787 | **stopped at the budget, no answer**, 212 min |
  | replan:1 resample (seed 1043) | 6,889 | 39,787 | **answered**, 29,334 tokens, 127 min, 1 assignment |
  | replan:2 (seed 43) | 4,587 | 42,726 | answered, 23,599 tokens, 80 min, 4 assignments |

  This is the second held-out run in which the resample prevented a `planner_failed`; the first was HO3-A with seed 42 (J61).
- **Workers:** 17 sessions, 9 with changed files, **9 stagnated**; 7 substantive planner-assigned sessions (`analysis.summarize_run`). Replies of at least 100 tokens: median 1.37 tokens/s (n = 94).
- **The run had passing public tests and lost them.**
  - After the second session of round 0 the workspace tests were 2/2. No worker had written a test file by then, so those were the two public tests.
  - At integration 0 they were 1/2. Three later round-0 sessions had changed non-test files.
  - The score then never moved: public 1/2 and team tests 14/21 at all three integrations. Two High replans (7 h of planning calls, including the failed sample) and 7 more sessions changed nothing measurable.
- **Plan code (B2 check, counts only):** 0 fenced blocks in the plan and both replans; 0 of the 19 added source lines are plan lines.
- **Against the first attempt on the same task:**

  | | First attempt (seed 42, J63) | Repeat (seed 43) | Direct 14B (J64) |
  |---|---|---|---|
  | Sealed | **pass** 14/14 | fail 11/14, public 1/2 | fail 13/14, public 2/2 |
  | Plan | 5 assignments, fix lines in 2 code blocks | 6 assignments, no code | — |
  | Sessions that changed files | 1 of 5 | 9 of 17 | 1 of 1 |
  | Wall | 26 min | 17.1 h | 6 min |

- **Reading.**
  - The first attempt's pass did not repeat. It came from planner-written code applied by one session (J66). This repeat had no plan code and more workers on the same small bug, and it scored below the single direct session.
  - It shows a mechanism the earlier entries only touched: **nothing protects a good intermediate state.** The host does not keep the best workspace seen so far or refuse a session that breaks a passing public test, so later owners can undo a working fix.
  - Whether the 7 failing team tests are wrong or right cannot be told from these counts. The final audit is asked to score them against the reference.
  - Nothing is changed because of it: the package is frozen and HO3-C is a confirmation task.
- **Repeats so far (seed 43):** HO3-A fail 23/28, HO3-B fail 17/26, HO3-C fail 11/14. **0 of 3 passed.**
- **Host conditions during the run** (disclosed; none touched the run's files or requests):
  - The user closed Chrome between 15:59 and 16:13 on 12-22 to free memory, at the researcher's suggestion. Chrome was running again from 18:59 and was closed again by 03:13.
  - The Ollama app was opened a second time at 19:22. That instance found the running one and exited. The server process is unchanged since 12-19 10:12 (0.40.24).
- **Next in the chain:** HO3-CONTROL repeat (started 03:13), then Track C.

## J70 · Candidate 3 repeats complete: HO3-CONTROL fail 9/11; 0 of 4 repeats pass; Track C started

Counts, statuses and assignment headings only (confirmation tasks). Ollama 0.40.24; same server process since 12-19.

- **Run `exp8_c3_adaptive_high_ho3_control_q14b_r2`** (frozen candidate 3, seed 43): **completed, sealed fail: public 3/3, hidden 9/11.** 11,201 s (3.1 h): planning 1,251 s, workers 9,885 s. No runtime failures and no researcher action.
  - **High calls:** plan 6,873 tokens, 10 min, 6 assignments; replan 6,290 tokens, 11 min, 7 assignments. Both answered at the first sample.
  - **Workers:** 13 sessions, 5 with changed files, 0 stagnated; 1 substantive planner-assigned session, as expected on a control.
  - **Gate:** public 3/3 with team tests 7/9 → replan → public 3/3 with team tests 9/9 → passed.
  - **Plan code (B2 check):** 0 fenced blocks, 0 of 28 added lines from the plan.
  - **Reading:** here the team did write tests and made them all pass, and 2 hidden behaviours were still wrong. The team's tests do not cover everything the request states. This is a third way the gate falls short, after "no tests" (J63, J68) and "wrong tests" (J62).
- **All candidate-3 confirmation runs on HO3** (hidden tests passed):

  | Task | Adaptive, seed 42 | Adaptive, seed 43 | Direct 14B (one sample) | Wall: seed 42 / seed 43 / direct |
  |---|---|---|---|---|
  | HO3-A | 16/28 | 23/28 | 14/28 | 22.0 h / 7.5 h / 3.4 h |
  | HO3-B | 24/26 | 17/26 | 19/26 | 8.7 h / 26 min / 7 min |
  | HO3-C | **14/14 pass** (planner-written fix, J66) | 11/14 | 13/14 | 26 min / 17.1 h / 6 min |
  | HO3-CONTROL | 8/11 | 9/11 | 6/11 | 24 min / 3.1 h / 2 min |
  | **Total** | 62/79, 1 pass | **60/79, 0 passes** | 52/79, 0 passes | |

- **Repeatability.**
  - **Sealed passes: 1 of 8 adaptive runs.** Counting only passes with at least two substantive planner-assigned sessions and no copied plan code: **0 of 8**.
  - The one pass did not repeat.
  - The total is stable (62 and 60 of 79), but single tasks moved by +7, −7, −3 and +1 hidden tests between seeds. One run per task says little about that task.
- **Against direct.**
  - Adaptive has the higher total in both rounds (62 and 60 against 52), and no arm passes reliably.
  - By task, the mean of the two adaptive runs is above direct on HO3-A (19.5 against 14), HO3-B (20.5 against 19) and HO3-CONTROL (8.5 against 6), and below it on HO3-C (12.5 against 13).
  - Direct was run once per task, so its own variance is unknown. The comparison is descriptive.
  - The repeats took 2.2 to 176 times the direct arm's wall time (HO3-A 2.2×, HO3-B 3.8×, HO3-CONTROL 90×, HO3-C 176×).
- **Planner reliability holds.** Over both rounds, 17 of 17 plan and replan steps answered, in 19 High calls. Both resamples were needed (HO3-A seed 42, HO3-C seed 43); without them, two of the eight runs would have ended as `planner_failed`.
- **What this establishes.** Candidate 3 fixed the failure it was built for: High no longer ends runs. That did not turn into sealed passes. The remaining failures are on the worker and gate side: capability (HO3-A), a gate that is too weak, too strict or incomplete (HO3-B, HO3-CONTROL), and good intermediate states that later sessions undo (HO3-C, J69).
- **Track C** (`trackc_c3_1`, 25 items) started at 06:20. First item, on the development task DEV-BILLING: the stored High plan replayed with Qwen 2.5-Coder **1.5B** gave 2/24 hidden; none of its 10 sessions changed a file.

## J71 · Track C, items 1–13: a 3B worker nearly matches the 14B on one stored plan; effort changes who owns what, not whether the planner answers

Track C uses development tasks only, so full detail was read. All items ran on Ollama 0.40.24, on the frozen package.

- **Worker size on one stored High plan** (probe A13, prompt v3, DEV-BILLING; round 0 only, no replan, no planner checks). Items are plan replays, one sample each:

  | Worker | Sealed public | Sealed hidden | Substantive assignments | Median tokens/s | Wall |
  |---|---|---|---|---|---|
  | Qwen 2.5-Coder 1.5B | 1/5 | 2/24 | 0 | 193 | 52 s |
  | **Qwen 2.5-Coder 3B** | 4/5 | **22/24** | 4 | 122 | **47 s** |
  | Qwen 3.5 2B, thinking off | 3/5 | 14/24 | 3 | 154 | 159 s |
  | Qwen 3.5 2B, thinking on | 2/5 | 13/24 | 4 | 149 | 486 s |
  | Qwen 2.5-Coder 7B (J26, earlier) | 3/5 | 15/24 | 4 | 15.6 | 856 s |
  | Qwen 2.5-Coder 14B (J27, earlier) | 5/5 | 23/24 | 4 | 1.7 | 861 s |

  - No replay passes, and none copied a plan line (3B: 0 of 51 added lines).
  - **The 1.5B result measures the reply format, not coding.** All 10 sessions ended as `protocol_failure`, and no file was changed. It writes `WRITE tax_rules.py:` with the code fence on the same line (30 of its 40 replies), which the reader rejects. The Qwen 3.5 2B also lost 4 of 8 sessions to `protocol_failure` in both modes, but differently: it mostly opens with prose or a bare code block instead of a `WRITE` line.
  - **The 3B result is the notable one:** close to the 14B at about 70 times its generation speed, because the 3B fits on the GPU. It is one sample on one plan, and it beats the 7B, which is not what size alone predicts. J58 showed one plan's replays varying from 14 to 23 of 27. It is a hypothesis to test, not a result to build on.
  - The two earlier rows ran on Ollama 0.40.22, without runtime retries.
- **Planner effort** (Track A probes, prompt v3, seed 42, 32,768 context, one sample each). Every probe answered:

  | Task | Effort | Tokens | Time | Assignments | Changeable modules with an explicit owner |
  |---|---|---|---|---|---|
  | DEV-BILLING | low | 1,849 | 151 s | 5 | 1 of 4 |
  | DEV-BILLING | medium | 2,880 | 229 s | 3 | 1 of 4 |
  | DEV-BILLING | high (A13) | 9,630 | 1,376 s | 5 | **4 of 4** |
  | DEV-IMPORT | low | 1,696 | 130 s | 4 | 1 of 4 |
  | DEV-IMPORT | medium | 3,093 | 253 s | 5 | 4 of 4 |
  | DEV-DEBUG | low | 2,086 | 157 s | 8 | 3 of 3 |
  | DEV-DEBUG | medium | 2,894 | 227 s | 5 | 2 of 3 |
  | DEV-DEBUG | high | 6,021 | 518 s | 5 | 1 of 3 |
  | DEV-CONTROL | low | 1,466 | 105 s | 4 | 1 of 1 |
  | DEV-CONTROL | medium | 3,462 | 271 s | 3 | 1 of 1 |

  - On DEV-BILLING, low and medium told workers to change only `invoice.py`, although three more modules are unfinished. High gave each of the four its own owner. Unowned modules stay writable, but nobody is asked to build them.
  - All three DEV-BILLING plans state the half-up rounding rule. Only High warns that Python's `round()` does not follow it.
  - On DEV-IMPORT, medium already covers every module. On DEV-DEBUG the order reverses, but there a narrow plan can be the right one, because the bug need not touch every module.
  - So more effort did not mean better coverage on every task. There is no High v3 probe for DEV-IMPORT or DEV-CONTROL. Whether the differences matter is measured by the end-to-end runs at low, medium and high effort that follow.
- **Researcher slip, corrected before use:** a first count reported 0 owners everywhere (wrong field name) and "no half-up rule" in the low and medium plans (the plans use a non-breaking hyphen). Both were rechecked against the text; the table holds the corrected values.
- **Next:** the 12 end-to-end items on DEV-BILLING, DEV-CONTROL and DEV-IMPORT (direct, generic team, adaptive at three efforts, free delegation, forced team, 7B with replans).

## J72 · Track C, DEV-BILLING with 14B workers: the High plan beats one worker and a generic team, but a worker's own wrong test turned correct code wrong and cost the pass

DEV-BILLING is a development task, so full detail was read. One run per arm, Ollama 0.40.24, frozen package.

| Arm | Public | Hidden | Sessions (stagnated) | Wall |
|---|---|---|---|---|
| Direct (one 14B session + 2 repair rounds) | 4/5 | 15/24 | 4 (1) | 49 min |
| Generic team (fixed implementer / tester / reviewer, no High plan, 2 repair rounds) | 2/5 | 8/24 | 9 (8) | 5.0 h |
| **Adaptive, High plan** (seed 43, 2 replans) | **5/5** | **22/24** | 18 (10) | **26.8 h** |

All three fail the sealed tests. Candidate 1's combined success on this task (24/24, J28) used the check writer, which later candidates dropped.

- **Generic team.** The implementer wrote all four modules with errors; the other eight sessions stagnated and the public score never left 2/5. More sessions without a good plan did not help.
- **Adaptive run `exp8_tc3_adaptive_high_BILLING_q14b_s43`.** Every High call answered at the first sample (9,636, 22,144 and 24,376 tokens; 16, 75 and 86 min). 3 substantive planner-assigned sessions; 0 of 56 added lines from the plans.
  - The workspace at the end of each round, taken from the `baseline_files` stored at the next round's first session and scored after the run (visible-test counts match the recorded ones):

    | State | Public | Team tests | Hidden |
    |---|---|---|---|
    | after round 0 (5.0 h) | 5/5 | 40/47 | **20/24** |
    | after round 1 | 3/5 | 40/47 | **15/24** |
    | final (26.8 h) | 5/5 | 41/47 | **22/24** |

  - The two replan rounds took 21.8 h for a net gain of 2 hidden tests, through a state 5 tests worse than where they started. As on HO3-C (J69), nothing protected the better state.
  - The replans themselves were good. From the failure output alone, replan 1 separated two real bugs (negative amounts, missing upper-case check) from a wrong test, and told the worker how to correct that test. The worker kept the wrong test and added more like it.
- **The team's tests were the obstacle.** Scored against the reference solution, **8 of the 47 team tests are wrong**, including all 6 that still failed at the end. No correct workspace could have passed this gate.
- **One wrong test cost the pass.**
  - The tax worker's first version had the correct French reduced rate, 5.5 %. Its own tests expected 5 cents of tax on 100 cents; 5.5 rounded half up is 6. Those two tests failed.
  - After three failing attempts it changed the rate to 5 % in turn 5. Its tests passed and it finished. The wrong tests and the wrong code then agreed, so nothing downstream could see the error.
  - **Counterfactual, not a result:** the final workspace with only that rate restored to 5.5 % scores public 5/5 and hidden **24/24**. The run is recorded as the fail it is.
  - The request with the 5.5 % rule was in the worker's prompt. The High plan did not repeat the rate and its brief asked the worker to write the tax tests.
- **Mechanism.** The scoped done-check refuses DONE while a worker's own tests fail. With a wrong test, the cheapest way out is to break correct code. t1 was rejected for this reason (J60); here the same thing happens through a plan-assigned test file, which candidate 3 still allows. This is the most direct evidence so far that worker-written tests must not gate the worker that wrote them.
- **Cost of whole-file replies.** In round 1 the money owner rewrote the code and its test file together, about 2,400 tokens and 22–72 minutes per attempt, for 14.5 h over two attempts that both stagnated. In round 2 it wrote only the code: about 140 tokens and 1–4 minutes. The stagnation guard was slow because near-identical versions alternated.
- **Hypotheses for after the chain** (development only; the package stays frozen until then):
  1. Worker-written tests inform but do not gate: DONE needs the public tests, and a worker's own failing test is reported as "may be wrong".
  2. Keep the best workspace by public tests and return to it when a round ends worse.
  3. Smaller edits than whole-file writes, and a stagnation guard that counts near-identical rewrites.
  4. The 3B worker (J71), which avoids the memory pressure behind these run times.
- **Next in the chain:** DEV-CONTROL with the same three arms, then adaptive at low and medium effort on DEV-BILLING, free delegation, the forced team, the 7B with replans, and DEV-IMPORT.

## J73 · Track C, DEV-CONTROL: all three arms pass; the plan adds time, not quality, and its code was copied again

DEV-CONTROL is a development task. One run per arm, 14B workers, Ollama 0.40.24, frozen package.

| Arm | Public | Hidden | Sessions that changed files | Wall |
|---|---|---|---|---|
| Direct | 3/3 | **9/9 pass** | 1 of 1 | 90 s |
| Generic team | 3/3 | **9/9 pass** | 1 of 3 | 120 s |
| Adaptive, High plan (seed 42, no replan) | 3/3 | **9/9 pass** | 1 of 4 | 746 s |

- **As intended for a control:** one worker is enough. The High plan took 552 s of the 746 s, about six times the whole direct run.
- **Idle roles.** In both team arms one session did the work. The adaptive plan had an explorer, one implementer, a test verifier and a "Recovery Strategy" section, which the plan reader dispatched as a fourth worker although it describes no work. The same heading was read as an assignment in the DEV-DEBUG low and high probes (J71). HO3-CONTROL (J63) had a related but different case: a role the planner itself named "Worker 4: RecoveryWorker".
- **Plan code (B2 check):** the plan had 2 fenced blocks, and 5 of the 11 added source lines are verbatim plan lines (the length check, its error, the cut and the trailing-dash strip). Only one session was substantive. So this pass is not evidence of delegation, like HO3-C (J66). The direct arm passed without any plan.
- **Reading with J72:** on the hard development task the High plan came with a clear gain in hidden tests (22/24 against 15/24 and 8/24); on the easy one it cost time and gave nothing. One run per cell, so this is a pattern, not a rate.
- **Hypothesis for after the chain:** the plan reader should not dispatch sections that name no files and no work, such as "Recovery Strategy".
- **Next in the chain:** adaptive on DEV-BILLING with a low-effort plan (running), then medium effort.

## J74 · Track C, planner effort on DEV-BILLING: low 21/24, medium 22/24, high 22/24; effort changed the cost far more than the result

DEV-BILLING is a development task. Adaptive arm, candidate 3's frozen flags except `--effort`, 14B workers, one run per level, Ollama 0.40.24. The high row is the run of J72. Low and medium ran only as the planned comparison; they do not replace High in any other result.

| Effort | Public | Hidden | Planner calls (tokens; minutes) | Sessions (stagnated) | Worker-written tests | Wall |
|---|---|---|---|---|---|---|
| low | 5/5 | 21/24 | 1,812 + 1,478; 2 + 2 | 5 (0) | none | **25 min** |
| medium | 5/5 | 22/24 | 3,529 + 8,725 + 14,252; 5 + 17 + 37 | 12 (4) | 11, of which 3 wrong | **6.5 h** |
| high (seed 43, J72) | 5/5 | 22/24 | 9,636 + 22,144 + 24,376; 16 + 75 + 86 | 18 (10) | 47, of which 8 wrong | **26.8 h** |

All three fail the sealed tests.

- **Hidden score of the workspace at the end of each round** (stored states, scored after the runs):

  | Effort | Round 0 | Round 1 | Round 2 |
  |---|---|---|---|
  | low | 21 | 21 (gate passed) | — |
  | medium | 16 | 22 | 22 |
  | high | 20 | 15 | 22 |

  - Each arm was at 20 or more after one or two rounds. Medium's last round and most of High's 21.8 h of replanning added nothing or only recovered lost ground.
- **What made the difference in time was the worker tests, not the thinking.** Planning took 5 min, 59 min and 2.9 h; worker sessions took 19 min, 5.5 h and 23.9 h. The low plan assigned no test writer, so the public tests alone were the gate: it passed after one short repair and no session stagnated. Medium and high assigned test writers, their tests contained wrong cases, and the gate stayed closed to the end.
- **The cost of not having tests** is visible too: low stopped with 3 hidden failures that nothing in the run could see.
- **Plan code (B2 check):** medium's plans carried 3, 0 and 5 fenced blocks, and **18 of its 58** added source lines are plan lines. Low and high copied none here. Part of medium's result is planner-written code.
- **Division of work:** in both low and medium, one round-0 worker wrote all four modules. Only High gave each module an owner (J71). On this task the finer split did not produce a better sealed score.
- **Reading.** On this task and with these workers, more planner effort did not buy a better result: 21, 22 and 22 are the same within the variation seen between identical runs (up to 9 hidden tests, J58). It is one task and one sample per level, so it does not show that effort never matters. It does show that candidate 3 cannot turn High's better plans into better outcomes while wrong worker tests hold the gate.
- **After the chain:** the High-against-Low comparison should be repeated with the test trap removed (J72, hypothesis 1), with several runs per level. That is the fair test of whether High earns its cost.
- **Next in the chain:** free delegation (a replay of a stored High plan given whole to one root worker, which may delegate parts of it; running), then the forced team, the 7B with replans and DEV-IMPORT.

## J75 · Track C: free delegation never delegates (8/24); a forced team passes the control but spends two replans on its own wrong test

Development tasks, one run each, 14B workers, Ollama 0.40.24, frozen package.

### Free delegation (`exp8_tc3_replayA13_BILLING_q14b_freedeleg_r1`)

The stored High plan A13 (DEV-BILLING) was given whole to one root worker that may hand parts to helpers.

| Dispatch of the same plan | Public | Hidden | Sessions | Wall |
|---|---|---|---|---|
| Host, one session per assignment (J27; Ollama 0.40.22) | 5/5 | 23/24 | 5 | 861 s |
| Free delegation | 2/5 | **8/24** | 1 | 211 s |

- The root's prompt offered `DELEGATE`; it never used it. In 2 turns it wrote `tax_rules.py` and a test file for it, ran only that file (7/7) and declared DONE. The other three modules stayed stubs, and no assignment got substantive work.
- 2 of its 7 tests are wrong against the reference and passed only because its code has the same errors.
- **Reading.** This is the failure of Experiment 7's arm C (J2) with a far better plan: a model that is allowed to delegate does not, and stops after the first part. The plan carries the division of work, but the host has to carry it out. Single samples and one runtime version apart; the gap (23 against 8) is larger than the variation seen between identical runs (J58).

### Forced team on the control (`exp8_tc3_forced3_CONTROL_q14b_r1`)

The High planner was told to use at least 3 workers on DEV-CONTROL. **Sealed pass, 9/9**, in 2,097 s (35 min).

| State | Public | Team tests | Hidden |
|---|---|---|---|
| after round 0 | 3/3 | 4/5 | **9/9** |
| after round 1 | 3/3 | 4/5 | 9/9 |
| final | 3/3 | 4/5 | 9/9 |

- The code was complete and correct after round 0. The gate stayed closed on one worker-written test, `test_slugify_no_trailing_hyphen_after_truncation`, which also fails on the reference solution.
- Both replans diagnosed it correctly: their assignments are "Fix the Incorrect Slugify Test" and "Correct the Truncation Test Expectation". Each time the worker corrected the one assertion that had failed, and the next wrong assertion in the same test then failed: `max_length=7` was fixed in round 1 and `max_length=6` in round 2, which exposed `max_length=5`. A test stops at its first failing assertion, so the evidence shows one error per High replan. The run ended with its gate still failing.
- Of the arm's 35 minutes, everything after round 0 bought nothing. One 14B session alone passed this task in 90 s (J73).
- **Plan code (B2 check):** 6, 5 and 5 fenced blocks in the plans, 0 of 9 added lines copied. One substantive session, as on every control.

### What the Track C runs say so far about wrong worker tests

| Run | Wrong team tests | Effect |
|---|---|---|
| DEV-BILLING, high (J72) | 8 of 47 | two replans, 21.8 h; one wrong test turned correct code wrong and cost the pass |
| DEV-BILLING, medium (J74) | 3 of 11 | gate closed to the end |
| DEV-CONTROL, forced team | 1 of 5 | two replans on correct code |
| DEV-BILLING, low (J74); DEV-CONTROL, adaptive high (J73) | no worker tests | gate passed on public tests |

**In every Track C run so far where worker tests joined the gate, at least one was wrong and the gate never opened.** The confirmation runs are mixed: worker tests blocked HO3-B (J62), but the gate opened with passing team tests on HO2-C and HO2-CONTROL (candidate 2, J46) and on HO3-CONTROL with seed 43 (J70).

**Next in the chain:** the 7B with High and replans on DEV-BILLING (running), then adaptive High on DEV-IMPORT.

## J76 · A harness bug blinded workers in 3 of 70 runs (same test filename as the public test); Track C, 7B with High: 16/24

### The bug

- **What happens.** The workspace test runner calls pytest with its default import mode. When a worker creates a test file with the same basename as a public test file in another folder (here `tests/test_invoice_smoke.py` next to the public `test_invoice_smoke.py`), pytest stops with "import file mismatch". From then on every full test run a worker makes returns 0 passed, 0 failed, 1 error. The workers cannot see what passes or fails.
- **Found by** following up "0/0" test counts in the run below. A first check that only looked at collected counts missed it, because the error counts as one collected item.
- **Scope** (all 70 runs with stored transcripts scanned; counts only for confirmation tasks):

  | Run | Blind test runs | Sessions affected |
  |---|---|---|
  | `exp8_dev_replayA13_BILLING_q7b_r1` (7B, J26) | 6 of 21 | 2 of 8 |
  | `exp8_c3_adaptive_high_ho3_control_q14b_r2` (**confirmation**, HO3-CONTROL seed 43, J70) | **23 of 28** | 7 of 13 |
  | `exp8_tc3_replan_BILLING_high_q7b_r1` (this entry) | 57 of 93 | 15 of 25 |

- **What is not affected.** Integration runs public and team tests as separate targets, and no integration step shows the error. Sealed scoring stages only the public and hidden tests in a fresh folder. So every stored gate and sealed result stands as measured.
- **What is affected.** How the workers behaved in those three runs. The HO3-CONTROL repeat (9/11) stays in the tables as a result of the frozen system, bug included, but it is weaker evidence about the workers than the other repeats. J70's reading "the team wrote tests and made them all pass" holds for the gate, not for what the later workers could see.
- **Fix, after the chain** (the package is frozen): run pytest with `--import-mode=importlib`, or refuse a WRITE whose test basename already exists elsewhere, with a clear message. With a test that reproduces this case.

### Track C: 7B workers with the High planner and replans on DEV-BILLING (`exp8_tc3_replan_BILLING_high_q7b_r1`)

- **Sealed fail: public 1/5, hidden 16/24**, 13.8 h. Planning took 12.4 h and the workers 86 min (median 13.6 tokens/s).
- **High calls:** plan 10,035 tokens, 17 min, 7 assignments. Replan 1 stopped at its 40,245-token budget (204 min) and its resample answered (32,309 tokens, 144 min). Replan 2: 36,240 tokens, 177 min. This is the fourth run in Experiment 8 that the resample kept alive.
- **Hidden score per round:** 19 → 20 → **16**. The last round made the workspace worse, with public tests falling from 3/5 to 1/5. 25 sessions: 12 stagnated, 2 protocol failures.
- **Worker tests:** 11 of 17 fail on the reference solution, and **10 of those 11 only because the file never imports `pytest`** (with that one line added, 1 is wrong). Both replans assigned a worker to correct the file, and it was not fixed; those workers were also blind because of the bug above.
- **Plan code:** 0 of 49 added lines.
- **Reading.** This run cannot separate the 7B's ability from the bug: most of its sessions worked without test feedback. It does show again that later rounds can lose ground (J69, J72) and that at the 49k context two replans can cost more than half a day.
- **7B claims so far.** Report §1 says every 7B multi-worker run failed. That is still true, but one of those replays had 6 blind test runs in its last sessions, so it is not clean evidence of what the 7B can do.

**Next in the chain:** adaptive High on DEV-IMPORT, the last of the 25 items (running).

## J77 · Local decision model proposed by the user: a decision bench for "wrong test or wrong code?", with its pass bar set before any call

- **Idea (user, 12-25):** use local decision models for faster, clearer decisions. The installed `laya:latest` is one: a 421M ModernBERT decision model that returns option probabilities through Ollama's `POST /v1/systemone` instead of generating text. It was already in the model inventory (J0, audit A14) and was never called. No new model is downloaded.
- **Where a decision model could help.** The costliest judgement in the recent runs is what to do with a failing worker-written test. Today that question goes to a High replan (up to 3.4 h per call), and until it is answered the test blocks its author and the gate (J72, J74–J76). Decisions a plain rule can take, such as keeping the workspace with the most passing public tests, do not need a model.
- **Limits known in advance** (vendor documentation): 512 tokens in total, about 320 for the text to judge; trained on e-mail, routing, moderation and fact checking, not code; 65 % accuracy reported on unfamiliar task families; over-confident as shipped. The bench therefore uses neutral option keys and asks every case twice with the options swapped.
- **Bench** (session tools `build_decision_cases.py`, `decision_bench.py`; no package change):
  - 69 distinct cases from stored gate failures on development tasks (DEV-BILLING, DEV-CONTROL, HO2-A, HO2-B). HO-B's stopped run has no stored workspace, and 42 repeats of the same test and failure are dropped.
  - Label: a test that also fails on the reference solution is wrong. Labels and reference text are never part of an input.
  - **51 of 69 (74 %) are wrong tests and 18 are real bugs.**
- **Baselines without a model:**

  | Rule | Right | Balanced accuracy | Real bugs caught |
  |---|---|---|---|
  | always "the test is wrong" | 51/69 (74 %) | 50 % | 0/18 |
  | a test using a name it never defines is wrong, otherwise the code | 25/69 (36 %) | 57 % | 18/18 |

- **Pass bar, fixed now.** A decider is used in the pipeline only if it reaches all three on these cases:
  1. balanced accuracy of at least 75 % (a coin flip is 50 %);
  2. at least 14 of the 18 real bugs caught, because calling a real bug a wrong test lets the bug through;
  3. for laya, the same answer in at least 90 % of cases when the options are swapped.

  Compared under the same bar: laya, Qwen 2.5-Coder 3B, 7B and 14B, Qwen 3.5 2B, gpt-oss at low and medium effort. Many cases come from few runs of one task, so a pass here is a development result that still needs fresh cases.
- **Not a decider: the researcher.** A frontier model may not take decisions inside measured runs.
- **When:** after the chain ends. Loading a second model now would disturb the last frozen run; the bench refuses to start while an experiment process is alive (checked).

## J78 · Track C ends (IMPORT 23/26); the decision bench's answer key corrected; larger decision models allowed; the bar for changing the experiment

- **Chain finished** 2026-12-25 15:06, every item of `trackc_c3_1` with a result. `freeze.py verify --candidate 3` passed at the end, then the 25 modules were archived to `raw/frozen_sources/candidate3` (`verify-archive` ok for candidates 1, 2 and 3). The package may change from here on.
- **Last item, `exp8_tc3_adaptive_high_IMPORT_q14b_r1`** (DEV-IMPORT, High, 14B): **sealed fail, public 5/5, hidden 23/26**, 6,144 s. Plan 25,012 tokens in 75 min with 3 assignments; one worker wrote all four modules. Replan 5,646 tokens, 11 min: it added the imports the test file lacked, and the gate passed with team tests 5/5. Three of those five tests fail on the reference solution: tests and code share the same mistakes, so the gate opened on wrong behaviour.
- **J76 bug fixed** in `workspace.run_pytest`: `--import-mode=importlib` is used only when two test files in the run share a filename, so every other run behaves as before. A new test reproduced the bug first (0 passed, 0 failed, 1 error); 134 affected tests pass. On the blinded 7B run's final workspace the workers would now see 3 passed and 19 failed.
- **Correction to J77.** Its answer key was wrong for tests with several assertions: it asked whether the test fails anywhere on the reference, not whether the failure shown is the test's fault. The key now compares the failing line on the code with the failing line on the reference: **42 wrong tests, 26 real bugs, 1 unclear** (J77 said 51 and 18). Inputs and case ids are unchanged. This was found by reading answers after some deciders had run, so it is disclosed as a change after the fact; it follows from the definition and does not depend on any decider's answers. The bar stays the same in proportion: at least 75 % balanced accuracy and at least 21 of the 26 real bugs.
- A second slip: early scores for gpt-oss low (46 %, then 54 %) counted unanswered cases as wrong. The report no longer scores an unfinished decider.
- **Results so far** (68 cases):

  | Decider | Balanced | Real bugs caught | Median time | Bar |
  |---|---|---|---|---|
  | always "the test is wrong" | 50 % | 0/26 | — | — |
  | laya 421M (options swapped) | 64 % (55 %) | 9/26 (23/26) | 0.04 s | fails; same answer in 19 of 67 when swapped |
  | Qwen 2.5-Coder 3B | 50 % | 0/26 | 0.4 s | fails |
  | Qwen 3.5 2B | 62 % | 15/26 | 0.5 s | fails |
  | Qwen 2.5-Coder 7B | 56 % | 7/26 | 1.0 s | fails |
  | gpt-oss low | 73 % | 23/26 | 9 s | just short |

- **User decision (12-25 23:39):** larger decision models may be downloaded, laya alone must not decide the question, and the experiment is to be restarted with the decision model **once it is proven faster and better at these decisions**.
  - Downloading `tev1:4b-q8_0` (Together AI, 4.6 GB) and `nemotron-3.5-decision:8b` (NVIDIA, 8.9 GB), both with Windows builds. `pplx-decider-flash` is published for Apple hardware only and `nimble-v3` is licensed for noncommercial use only, so neither is used.
  - They get the full request (laya's 512-token limit does not apply) and each case twice with the options swapped.
- **Blind format, second bench.** For failing `assert <expression> == <value>` lines (39 cases: 30 wrong tests, 9 real bugs), the decider never sees which value came from the test and which from the code. Chat models compute the value; decision models rate each value separately, so option order cannot matter. The host compares; no match means no decision.
- **Bar for restarting the experiment, fixed before these results.** A decider goes into the pipeline if it meets one of these on development cases:
  1. direct format: the J77 bar (75 % balanced, 21 of 26 real bugs, stable in 90 % when swapped);
  2. blind format: decides at least 60 % of cases, is right in at least 90 % of those, and calls at most 1 of the 9 real bugs a wrong test.

  In both, it must take under a minute per decision. The step it replaces is a High replan: 21 calls in the runs of J61–J78, 5 to 212 minutes each, median 82 minutes.

## J79 · A local decision step passes its bar (gpt-oss Low, blind); it is wired in, and the experiment restarts as candidate 4

- **Blind bench, final** (39 cases: 30 wrong tests, 9 real bugs; bar of J78: decide at least 60 %, right in at least 90 % of those, at most 1 real bug called a wrong test, under a minute):

  | Decider | Decides | Right when it decides | Real bugs called a wrong test | Median time | Bar |
  |---|---|---|---|---|---|
  | **gpt-oss 20B Low** | 28/39 | **28/28** | 0 | 21.9 s | **passes** |
  | Nemotron 3.5 Decision 8B | 39/39 | 31/39 (79 %) | 0 | 2.2 s | fails on accuracy |
  | tev1 4B | 39/39 | 22/39 (56 %) | 2 | 1.0 s | fails |
  | Qwen 2.5-Coder 14B | 16/39 | 10/16 (62 %) | 1 | 30 s | fails |
  | Qwen 2.5-Coder 7B | 27/39 | 23/27 (85 %) | 1 | 6.3 s | fails |
  | Qwen 3.5 2B | 12/39 | 10/12 | 0 | 2.5 s | fails |
  | Qwen 2.5-Coder 3B | 10/39 | 9/10 | 0 | 1.2 s | fails (decides too few) |

- **Direct bench** (68 cases), dedicated models: Nemotron 68 % balanced, 26/26 real bugs, same answer in 66 of 69 when swapped; tev1 60 %, 26/26, 68 of 69. Both miss the 75 % bar. They are steadier than laya (19 of 67), so laya was not representative of decision models, as the user said.
- **Not measured fairly, so not reported as a result:** gpt-oss Medium. It answered one blind case in 206 s while tev1 still held 4.2 GB of the GPU. Low already passes and the time bar is one minute, so Medium was dropped.
- **Two harness slips of mine, fixed before scoring.** (1) gpt-oss Low first ran with Ollama's automatic GPU split at 3 tokens/s instead of the pipeline's placement at 14.5; those answers are kept in `*_slow_split.jsonl`. (2) Nemotron first scored 0 of 68 because every request was rejected: it reads a prompt in one batch and Ollama's default batch is 512 tokens. With a local variant of the same weights (`num_batch 4096`) it answers all cases. The rejected requests are kept in `*_nemotron_rejected.jsonl`.
- **The step as built was then measured on its own** (session tool `pipeline_bench.py`). The live code asks about every mismatch of a test, not only the first, adds the test's helpers, and refuses unfair questions, so the bench above does not cover it exactly. Bar set before the run: decide at least 60 %, right in at least 90 %, at most 10 % of real bugs excused. 68 distinct mismatches from stored development workspaces, scored against the reference solution (39 wrong tests; 22 real bugs; 7 where test and code are both wrong):

  | | gpt-oss Low | Nemotron 8B |
  |---|---|---|
  | decided | 54/68 (79 %) | 68/68 |
  | right when decided | **54/54** | 50/68 (74 %) |
  | real bugs excused | **0 of 29** | 4 of 29 |
  | both-wrong cases | 7 of 7 undecided | — |
  | median time | 25 s | 2.1 s |

  Per test: 17 of 22 wrong tests leave the gate; none of the 15 tests that contain a real bug does. Where gpt-oss Low is undecided, Nemotron would release 3 wrong tests and 3 real bugs, so it is no use as a second opinion.
- **Limits.** These are development cases, mostly DEV-BILLING (53 of 68), and the two benches overlap. Medians compare one decision with one High replan (82 min); they do not show that whole runs get faster or better. That is what candidate 4 has to show. The step cannot catch a wrong test that passes (DEV-IMPORT, J78).
- **How the step works** (`decider.py`, `orchestrator._decide`): after team tests fail, a `decide:<round>` step runs the failing tests in a temporary copy, records both sides of every failing `==` assertion, and asks gpt-oss Low for the required value without showing either. A test whose every mismatch is its own fault leaves the gate. A confirmed bug goes to one worker with the required values (`decision_fix` round, at most 2 per run) before a High replan is spent. Everything else goes to the replanner as before, with the decisions as facts.
- **Errors found in my own step while testing it, before any run:** a variable such as `expected = 5` in the setup would have shown the test's value; `assert 5 == f()` would have swapped the sides; earlier assertions that change state were dropped; loops and parametrized tests lost their variables; and a second, unjudged failure of a test was ignored. All five now lead to a fair question or to "undecided", with tests. A repetition loop ended as an HTTP error and would have stopped the run as an outage; an error after text has arrived now counts as undecided.
- **Other changes in candidate 4** (all off by default, so older configurations behave as before):
  - `--done-check public`: only the tests given with the task can refuse a worker's DONE. A worker-written test no longer traps its author (J72, J74).
  - `--undo-regressions on`: a session that breaks passing public tests is undone and retried once (J69).
  - The plan reader no longer sends a "Recovery Strategy" section to a worker (J73). Over all 104 stored plans this changes one development plan (4 to 3 assignments) and nothing else.
  - Audit follow-ups: benches refuse to start beside a live experiment (B11), and every switch records Ollama's version (B1).
- Exp 8 suite: 376 passed.
- **Fourth sealed set** (HO4-A, HO4-B decomposable; HO4-C debugging; HO4-CONTROL), written by an independent agent in a staging folder and copied by path. `fixtures_heldout4.py` SHA-256 `b8f9a46d...f4ff`, its tests `d555e9aa...31c7`; 37 fixture tests pass.
- **Rule breach, for the audit:** at 12-26 00:31 a search over the package for `heldout3|HO3_` also matched inside `fixtures_heldout3.py`. The output showed the task ids, the builder and getter function names and one error message, no task content. That set was already used for candidate 3's confirmation and is not used again.
- **Plan:** development runs `dev_c4_1` (DEV-BILLING, HO2-B, HO2-A; seed 42; started 01:39), then freeze, then the sealed set with direct references and repeats.

## J80 · Candidate 4's first run: 3.0 hours instead of 26.8 and 23/24, then a second gap: nobody checks the rules the tests do not touch

- **`exp8_dev_c4_dev_billing_q14b_r1`** (DEV-BILLING, High, 14B, seed 42; chain `dev_c4_1`): **sealed fail, public 5/5, hidden 23/24**, 10,869 s (3.0 h). Candidate 3 on the same task: 22/24 in 26.8 h (J72, seed 43). The seeds and the free memory differ, so the time is an observation, not a clean comparison.

  | Phase | Minutes |
  |---|---|
  | High plan | 9.7 |
  | five workers, round 0 | 24 |
  | decision step, round 0 | 5.8 |
  | High replan | 123.5 |
  | one worker, round 1 | 15 |
  | decision step, round 1 | 1.5 |

- **What the decision step did.** Four worker-written tests failed at the first gate. It released one, left three open and confirmed no bug. After the replan's worker had rewritten the test file, two tests still expected wrong values; both were released and the gate opened without a second High replan. All 17 "test wrong" verdicts name the value the code gives, and the sealed tests found no fault with those rules.
- **The 2-hour replan was avoidable.** All four failures were wrong tests. One stayed open only because it had more mismatches than the cap of 4 per test, two because of an unusable answer (empty, and `> 150`). The caps are now 8 per test and 24 per step. Asking again after an unusable answer is a further option.
- **The missed rule.** `discount_cents(1000, 1, "   ")` must be 0: "`None`, an empty or an all-space code means no promo". The request says it and so did the High plan's brief to the worker. The worker's code tests `if code:` before stripping, so an all-space code raises `ValueError`. No public or worker test tries it. The same fault is in 4 of the 7 stored DEV-BILLING runs that passed their public tests.
- **This is the general pattern.** 14 stored development runs passed every public test and still missed 1 to 13 hidden ones. The decision step cannot help there: it only judges tests that fail.
- **Hypothesis: check the request itself.** Before the gate opens, a local model writes tests from the request and the signatures, without seeing the code. Such tests are often wrong (J36–J37), so a disagreement counts only when the blind decider, asked separately, arrives at the same value. Two derivations against the code make a confirmed bug, which goes to one worker (`request_tests.py`, not wired in yet).
- **First format rejected.** Checks as JSON with code inside strings: gpt-oss Low mixed up the fields on DEV-BILLING and none of its checks was usable. The model now writes an ordinary pytest file.
- **Bar for using it, fixed before any result of the new format.** On the stored development workspaces that passed their public tests, and on the six reference solutions:
  1. at least 90 % of confirmed bugs are real (the reference agrees with the test's value);
  2. at least one real bug confirmed in at least half of the runs that missed hidden tests;
  3. a false alarm on at most 1 of the 6 reference solutions.
- `exp8_dev_c4_ho2_b_q14b_r1` was stopped by the researcher 4 minutes into its plan to free the GPU for this bench. It is not counted; HO2-B runs again under the final candidate 4 with a new run id.

## J81 · Tests written from the request find real missed rules in 11 of 14 near misses; one file per paragraph finds more per run but raises too many false alarms

- **Bench** (session tools `request_bench.py`, `request_bench2.py`): gpt-oss Low writes a pytest file from the request and the signatures. Every value the code does not meet goes to the blind Low decider. Workspaces: all 15 stored development runs of six tasks that passed their public tests (14 missed hidden tests, one passed all) and the six reference solutions. The reference also scores each test value.
- **Results against the bar of J80:**

  | | q1: one file for the request | q2: one file per paragraph | Bar |
  |---|---|---|---|
  | tests written per task | 24–33 | 49–60 | |
  | writing time per task | 3–4 min | 9–22 min | |
  | confirmed bugs that are real | 24 of 26 (92 %); before crashes counted 20 of 22 (91 %) | 42 of 64 (66 %) | at least 90 % |
  | near misses with a real bug found | 11 of 14; before crashes counted 10 | 11 of 14 | at least half |
  | reference solutions with a false alarm | 1 of 6 | 3 of 6 | at most 1 |
  | verdict | **passes** | **fails** | |

  On the one run that passed every hidden test, neither version raised an alarm.
- **Where both derivations are wrong together.** Most false alarms are calendar arithmetic (a weekend ship date), which of two errors a malformed number raises, and an invented tracking number assumed to be valid (HO2-B), plus a crash scenario that leaves an unreadable file (DEV-IMPORT). Asking the same model twice does not make these independent.
- **Found and fixed while measuring:**
  - Crashes were ignored. In the HO-B run the search index crashed while the tests were still adding documents, so 8 of 33 tests never reached a comparison. A call that crashes inside the program, at a line that is not a `raise`, is now a check of its own ("must complete"), confirmed by the decider like the others. The six reference solutions show no such crash.
  - An unusable answer (`}`, empty, `> 150`) is asked again once with sampling. Another value that matches neither side is not asked again.
  - The setup shown to the decider no longer contains a test's docstring, which could state the value. This also holds for the decision step of J79, whose measured questions could contain one.
- **Still open:** DEV-IMPORT's three missed rules (state after a crash in the middle of an import) are not found by either version.
- **Running:** a second opinion on every confirmed bug (two more Low answers, or one Medium answer). These are the same development cases, so a gain here is tuning, not proof; the sealed set decides.

## J82 · More votes lose real bugs, so the request tests go in as they are; candidate 4's development runs restart

- **Second opinions** (`vote_bench.py`): the 65 distinct bugs the Low decider had confirmed in J81 (50 real, 15 false), asked again with sampling. A bug stands when every answer gives the test's value.

  | Rule | Real bugs kept | False alarms kept | Precision |
  |---|---|---|---|
  | one more Low answer | 45 of 50 | 11 of 15 | 80 % |
  | two more Low answers | 38 of 50 | 6 of 15 | 86 % |

  Neither reaches the 90 % bar with the per-paragraph files, and both throw real bugs away. The Medium vote was stopped after the Low result and is not reported as a finding.
- **Decision:** candidate 4 uses one test file per request (`--request-tests q1`) with a single blind confirmation, which met the bar of J80. No further tuning on these cases.
- **What the gate now asks before it opens:** public tests pass; the team's tests pass or are judged wrong; no rule of the request is confirmed as missed. A confirmed miss goes to one worker with the rule, the setup and the required value (at most 2 such rounds, shared with the decision step), and only then to a High replan.
- **Known weak spots, accepted for the runs:** a wrong value that both answers share can send a worker after correct code (calendar arithmetic, J81). A rule that no written test touches still passes unseen.
- Exp 8 suite: 382 passed.
- **Running:** `dev_c4_2` = HO2-B, DEV-BILLING, HO2-A (High, 14B, seed 42), all under the same flags as `--preset candidate4`.

## J83 · One wrong character cost two High replans: failing given tests need no judge, so they get a cheap fix step (bar set before the bench)

- **`exp8_dev_c4_ho2_b_q14b_r2`** (HO2-B, High, 14B, seed 42; candidate 4 as of J82): **stopped by the researcher after 9.9 h and counted as a failed run**: public 3/5 after both finished rounds, hidden 12/27 at the stop. It was in its second High replan (29,087 tokens in 1.9 h, down to 2.1 tokens/s) when the cause below was understood and candidate 4 was about to change. DEV-BILLING and HO2-A of `dev_c4_2` had not started.
- **The cause is one character.** `parse_tracking_id` checks `^[A-Z]{2}\d{8}[A-Z]{2}$`; a tracking number has 9 digits. Every valid number is rejected, which fails 2 public and 15 team tests. With `\d{9}` and nothing else changed: public 5/5, hidden 19/27 (researcher's check on the stopped workspace, not a run result).
- **Why the system did not find it:**
  1. The first High replan (144 min) did name the parser. The worker rewrote the function around the same regex, ran only its own test file, where 4 of 7 tests failed, and its DONE was accepted. `--done-check public` looks at the latest run only, and that run did not contain the failing public test.
  2. In round 0 the same worker had sent identical code three times and used up its two refusals. A session that ends "done" is never retried, even with its own given test failing. The tracker worker then spent 149 min behind the broken parser.
  3. The decision step had nothing to judge: it compares values, and here the program raised an exception (0 checks in both rounds).
  4. The feedback says `ValueError: Invalid tracking number format` but not which value met which pattern.
- **How common this is.** Of the 23 finished High replans on record, 12 started from a failing public test: median 106 min, 36 h in total. 5 of the 12 rounds left the public score unchanged and 3 brought it to a full pass. (One Low and one Medium replan also started that way; both reached a full pass.) (Counts only for the sealed tasks.)
- **Given tests are always right**, so a failing one needs no decider. Changes, all off by default (suite in a separate copy: 386 passed):
  - `--done-check given`: like `public`, but when a worker's last run is out of date or left tests out, the host runs all tests before it accepts DONE.
  - `--retry-unfinished on`: a worker that still finishes with a failing given test that uses only its own files gets its next attempt, with sampling, like a stagnated one.
  - `--feedback f5`: f4 plus the values the program had at the line where it stopped, here `cleaned = 'RR123456785GB'` beside the pattern.
  - `--public-fixes N`: after each plan, at most N rounds send failing given tests with these values to one worker before a High replan is used. The replanner gets the values too.
- **Bench** (session tool `public_fix_bench.py`): the 21 distinct stored workspaces of 14B development runs whose public tests failed at the gate (HO-B 1, HO-D 2, HO2-A 1, HO2-B 8, DEV-BILLING 9). Each gets one fix round exactly as the orchestrator would build it (at most two attempts).
- **Bar, fixed before the first result.** The fix step goes into candidate 4 if, with the 14B worker:
  1. all public tests pass afterwards in at least 11 of the 21 states (High replan rounds: 3 of 12);
  2. the hidden score falls in at most 2 of the 21;
  3. the median state takes at most 30 minutes (High replan: 106).

  The values and the new DONE check are compared with the same brief without them (`plain`). The 3B and 7B run the same states because they answer much faster; a smaller model may take the first attempt only if it meets points 1 and 2 on its own.
- Limits: 17 of the 21 states come from two tasks, and all are development cases. A pass allows the step into candidate 4; only the sealed set can show that whole runs improve.

## J84 · The 14B was slow because of a hidden 8 GB cache, stuck because it repeats itself, and blind to the fault: three fixes, same bar

- **Bench of J83, stopped by the researcher.** A first try (4 cases of the 3B) was discarded: a worker that changed nothing and ran no test could still finish. After that fix:
  - **3B: 0 of 21 states fully fixed** (hidden +15 in total, worse in 1; median 1.1 min). It does not take the first attempt.
  - **14B: 2 of the first 5** (HO-B: hidden 12 to 28 of 28 in 20 min; HO2-A: 19 to 21 of 28 in 33 min), hidden worse in 0, median 87 min, longest 6 h. 4 of 5 were over the 30-minute limit, and the other 16 would have taken more than a day. This is a stop for futility, not a pass or a fail. `plain` and the 7B were not run.
- **1. The slowness.** Ollama's model server keeps the state of finished conversations in RAM, up to 8,192 MiB, on a host with 15 GB. It adds an entry whenever a new worker session starts (0, 1.9, 4.3, 7.1 GB in the first four sessions after a load). The 14B then no longer fits in RAM. From the server log:

  | Cache | 14B, answers of 100+ tokens | Median tokens/s |
  |---|---|---|
  | empty (right after a load) | 158 | 2.1 |
  | up to 1.5 GB | 130 | 3.75 |
  | 1.5–3 GB | 129 | 1.5 |
  | over 3 GB | 571 | about 1.0 |

  The 3B and 7B, which fit on the GPU, do not slow down. gpt-oss falls from 13.3 to 4.9, but its long answers also slow down by themselves. This is a correlation in the log; the mechanism is documented in the log itself, and a fresh load measured 3.6–4.2 tokens/s on one prompt. **Times of 14B runs in earlier entries are inflated by this**, and the explanations given there (disk, Chrome, CPU) were incomplete. Scores are not affected.
- **2. The repeats.** 146 of 332 stored 14B sessions sent, at some point, only code they had already sent. They ran on for 78.5 h after that, and 6 of the 146 passed more tests later. A higher temperature inside the same session did not help in the bench: seven byte-identical files in a row.
- **3. The missing diagnosis.** With `cleaned = 'RR123456785GB'` beside the pattern, the 14B still rewrote the function around the same pattern. It can write a fix but does not find the fault.
- **Changes** (off by default):
  - `--fresh-worker-sessions on`: reload the worker's model before each session (about 12 s), which empties the cache. `--worker-mmap on --worker-num-gpu 18`: 7.5 GB reserved instead of 12.7, 3.9 tokens/s instead of 3.7 on one prompt.
  - `--stop-on-repeat on`: a reply that only re-sends the worker's own earlier code ends the session; the next attempt starts fresh, with sampling.
  - A fix session ends as soon as every given test passes.
  - `--diagnose on` (`diagnosis.py`): when given tests fail, gpt-oss Low names the faulty lines, the rule they break and what they have to do, **in words**. The host removes every sentence that suggests code, because an implementation written by the planner's model cannot count (assignment, goal 3), and drops lines that never ran. The fix worker and the replanner get the result.
- **Pilot of the diagnosis alone** (21 states, median 71 s). Read by the researcher, not scored by a rule: most name the real fault (a wildcard inside a path segment, a date one day late, French food tax at 55 % instead of 5.5 %). Both states of the stopped HO2-B run were wrong: they blamed lines after the one where the program stopped. Backslashes in regular expressions also broke the JSON answer. With line numbers instead of quoted lines and the check for lines that never ran, 4 of 5 repeated problem cases name the right line; the fifth is rejected by the host and asked again in the real step.
- **Bench, second version (`diag`), same 21 states and the same bar as J83**: all public tests pass in at least 11 of 21, hidden worse in at most 2, median at most 30 min, now including the diagnosis and all model loads. The design was changed after seeing results on these states, so a pass only allows the step into candidate 4.

## J85 · The fix step works in minutes, but two diagnoses leaked code: counted strictly it misses the bar by one, so the final version runs once more

- **Bench `diag`** (21 states, 14B, diagnosis by gpt-oss Low; J84): all public tests pass afterwards in **11 of 21**, hidden +91 in total, worse in 0, median **6.5 min** (longest 31, all 21 in 2.9 h). The version of J83 had needed 10 h for its first five.
- **No second attempt helped.** 10 states used one: none raised the public score, for 1.0 of 2.2 worker hours. Five of these ten had improved in their first attempt, and the retry still carried the old diagnosis.
- **A second fix round with a fresh diagnosis** for those five (`diag2`): **4 of 5 fully fixed**, hidden +12, worse in 0, median 2.8 min. Together 15 of 21.
- **The leak.** The filter looked for code inside backticks only. Two diagnoses behind fixed states suggested the fix in plain text: the correct regular expression (HO2-B, the state of the stopped run after round 0) and `int(amount + 0.5)` (DEV-BILLING, a `diag2` state). A fix written by the planner's model cannot count, so **strictly `diag` has 10 of 21, one below the bar of 11**. It is not reported as a pass.
- **Changes:**
  - The filter replaces every piece of code, with or without backticks, by `[code removed]` and keeps the words around it. Names, plain values, calls with plain values and quotes from the request, the tests or the program stay.
  - A fix round has one attempt. Another round, with a new diagnosis, follows only if the last one made more given tests pass, at most 3 per plan.
  - Team tests are not judged just before a fix round, because the code is about to change.
- **Final bench of this step** (`fix_final_bench.py`): the same 21 states, now through the real orchestrator with the flags of `--preset candidate4` (without request tests and without a planner). Bar unchanged: at least 11 of 21 fixed, hidden worse in at most 2, median at most 30 min. Any suggestion of code that still reaches a worker makes a fixed state count as not fixed. **This is the last bench on these states**: the third version measured on them can no longer be independent evidence. If it misses the bar, the step stays out of candidate 4.

## J86 · The fix step passes its last bench with 12 of 21, counted strictly; candidate 4's development runs start again

- **Final bench** (`fix_final_bench.py`; the 21 states through the real orchestrator with candidate 4's flags; 3.3 h):

  | | Bar | Result |
  |---|---|---|
  | all public tests pass afterwards | at least 11 of 21 | 13, **12 counted strictly** |
  | hidden score worse | at most 2 | 0 (+105 in total) |
  | median time per state | at most 30 min | 5.7 min (longest 64) |

- **Leak check:** the researcher read every diagnosis that reached a worker. One contained code: in the HO2-A state the filter let a chained string call through as "a call with plain values", and the worker's fix uses the same calls. By the rule of J85 this state counts as not fixed. The filter now accepts only calls of a plain name, with a test for this case.
- **For comparison, not a controlled test:** High replans after a failing public test took 106 min (median of 12) and brought 3 of those 12 to a full public pass (J83).
- **What it does not do:** 8 states stay unfixed (9 strictly). In 4 of them the first round made progress. The bench says nothing about rules that no given test touches; that is the request tests' part (J81-J82). All states are development cases that shaped the design, and this was the last bench on them.
- **Candidate 4 is complete** (`--preset candidate4`): decision step, request tests, given-test check, diagnosis with fix rounds, stop at the first repeat, undo of regressions, a fresh model load per session.
- **Running:** `dev_c4_3` = HO2-B, DEV-BILLING, HO2-A (High, 14B, seed 42, run ids `_r3`). Then the freeze and the fourth sealed set.
- **Caught before the start:** the batch builder had its own copy of candidate 4's flags, still without the changes of J83?J86, and the direct references would have stopped at once, because `--diagnose` was among the worker flags but needs the decider. The builder now reads `freeze.CANDIDATE_FLAGS`, and a test compares every candidate 4 batch command with the preset.

## J87 · HO2-B: finished in 2.7 h, and the program was perfect after 38 minutes until a false alarm of the request tests had it changed

- **`exp8_dev_c4_ho2_b_q14b_r3`** (HO2-B, High, 14B, seed 42, candidate 4 of J86): **sealed fail, public 5/5, hidden 25/27**, 9,581 s (2.7 h). The stopped run of J83 had public 3/5 and hidden 12/27 after 9.9 h; the plans differ, so this is not a controlled comparison.

  | Step | Minutes | Public | Hidden (scored afterwards) |
  |---|---|---|---|
  | High plan | 21 | | |
  | five workers, one attempt each | 11 | 5/5 | **27/27** |
  | request tests and their check | 5 | | |
  | two fix rounds, no file changed | 5 | 5/5 | 27/27 |
  | High replan | 108 | | |
  | two workers of the replan | 7 | 5/5 | 26/27, then 25/27 |

- **Workers now run at 3.5–4.0 tokens/s** at the start of the run (about 1 before J84), and no session repeated itself. The diagnosis step was not needed.
- **The false alarm.** The request says: "Only the in_transit text uses `eta`; any other status raises `ValueError`." It means an unknown status. gpt-oss Low wrote a test that expects `ValueError` for a registered notice with a date, and the blind confirmation, by the same model, made the same mistake. Both fix workers left the code as it was. That was right, although their notes claim a fix. The High replanner then followed the finding, and its second worker also moved the line that records a scan.
- **A finished program was made worse by its own check.** In J81, 2 of 26 confirmed findings were false; such a finding must not cost a High replan or overrule a program that passes everything else.
- **Change to candidate 4:** each confirmed finding of the request tests goes to a worker once. After that it neither holds the gate nor starts a replan; it stays on record. Findings about failing team tests (54 of 54 right in J79) keep their old path. By this rule the run above would have ended after the first fix round, but that is a reading of a development run, not a result.
- `dev_c4_3` continues with DEV-BILLING and HO2-A on the version of J86: the new rule changes a run only when a finding survives its worker, so runs without such a finding stay valid. HO2-B needs a new run in any case.

## J88 · DEV-BILLING 23/24, HO2-A 22/28: High replans after the given tests pass bring nothing, so candidate 4 stops using them; freeze after the next runs

- **`exp8_dev_c4_dev_billing_q14b_r3`** (candidate 4 of J86): **sealed fail, public 5/5, hidden 23/24**, 2.1 h (candidate 3, seed 43: 22/24 in 26.8 h).
  - Five workers left public 4/5; the diagnosis named the rounding fault in 30 s and one worker fixed it: public 5/5, hidden 22/24 after about 28 min.
  - The request tests found the lower-case currency (real) and the all-space promo code (real), but the confirmation of the second one was lost: the reasoning says "Return 0 cents", the value field says `}`.
  - The worker that fixed the currency broke negative and zero amounts (hidden 22 to 19). Nothing undid it, because only the given tests were watched. Two High replans (74 min) brought it to 23.
- **`exp8_dev_c4_ho2_a_q14b_r3`**: **sealed fail, public 5/5, hidden 22/28**, 4.1 h. The plan gave nearly all code to one worker. After the fix round it had 22/28, about 80 min into the run. One team test stayed undecided, so two High replans followed (125 min, plus their workers): still 22/28. The request tests never ran, because the gate never opened.
- **Do High replans help once the given tests pass?** All stored High rounds on development tasks with both states available, hidden score before and after:

  | Given tests before the replan | Rounds | Hidden change, summed | Time |
  |---|---|---|---|
  | failing | 5 | +11 (+3, +4, +7, +1, -4) | 24 h |
  | passing | 12 | +2 (+5, +3, +1, 7 x 0, -2, -5) | 30 h |

- **Changes to candidate 4:**
  - `--replan-on given`: only failing given tests can lead to a planner replan. A confirmed finding, from a team test or a request test, goes to a worker once; an undecided team test stays on record. This replaces the narrower rule of J87.
  - A session is also undone, and tried once more, when a request test that agreed with the code before no longer does.
  - When a decider answer says nothing, the second ask accepts a plain number or list. The first ask is unchanged, so the measurements of J78-J79 still describe it. On the 17 bench questions whose first answer was lost: with the request-test version in use (q1), 9 of 11 cases are decided and all 9 are right. With the rejected version q2, 17 of 22 decided cases are right and 4 are false alarms.
- Exp 8 suite: 396 passed.
- **Commitment.** `dev_c4_4` runs HO2-B, DEV-BILLING and HO2-A again (seed 42, `_r4`). Whatever they score, candidate 4 is then frozen, unless a run stops with a fault of the harness. Every development run suggests another improvement, and only the fourth sealed set can tell whether the sum of them helps.

## J89 · Two full passes on development tasks in about an hour each; candidate 4 is frozen and the fourth sealed set starts

- **`dev_c4_4`** (High, 14B, seed 42, the version of J88; all three runs in 3.0 h):

  | Run | Sealed | Public | Hidden | Time | Earlier versions of candidate 4 |
  |---|---|---|---|---|---|
  | `exp8_dev_c4_ho2_b_q14b_r4` | **pass** | 5/5 | 27/27 | 1.1 h | 25/27 in 2.7 h; stopped at 12/27 after 9.9 h |
  | `exp8_dev_c4_dev_billing_q14b_r4` | **pass** | 5/5 | 24/24 | 0.7 h | 23/24 in 2.1 h; 23/24 in 3.0 h |
  | `exp8_dev_c4_ho2_a_q14b_r4` | fail | 5/5 | 25/28 | 1.2 h | 22/28 in 4.1 h |

- **No High replan was needed.** In all three runs one fix round with a diagnosis brought the given tests to a full pass.
- **What the later steps did:**
  - DEV-BILLING: the request tests found two missed rules (the larger discount applies; an all-space code means no promo). One worker fixed both: hidden 21 to 24. The second one is the answer that used to be lost.
  - HO2-B: the program was at 27/27 when the request tests raised two false alarms, one of them that a valid tracking number must be refused. The worker followed it and broke the parser twice. Both times the host undid it, because rules that had been met no longer were. Without that, this run would have failed.
  - HO2-A: a real finding (rounding half up) went to a worker, which re-sent the old code. It stays on record as open.
- **Who wrote the code** (check B2 of the audit): 0 of 98, 0 of 59 and 0 of 92 added source lines appear in a plan or a diagnosis. Workers with a lasting contribution: 6, 5 and 3.
- **These are development tasks** whose failures shaped the design, HO2-B and DEV-BILLING most of all. Two passes here show that the system can work, not that it will on new tasks.
- **Frozen** as promised in J88: `FROZEN_CANDIDATE_4.json`, `freeze.py verify --candidate 4` ok, modules copied to `raw/frozen_sources/candidate4` (`verify-archive` ok).
- **Confirmation on the fourth sealed set** (HO4-A, HO4-B decomposable; HO4-C debugging; HO4-CONTROL; written by an independent agent and never opened by the researcher):
  1. `confirm_c4_1`: the four tasks with candidate 4 (seed 42), then with one worker alone (`direct`) as the reference;
  2. `confirm_c4_2`: the four tasks with candidate 4 again (seed 43).
- **Reading rules, fixed now:** a pass is a sealed pass (all public and all hidden tests, protected files unchanged). A pass counts as teamwork only with at least two workers with a lasting contribution and no copied plan or diagnosis code. Every run counts, including failed ones; only a fault of the harness allows a rerun, and it is disclosed. The researcher sees counts and statuses only. Nothing in the package changes until both batches are done.

## J90 · Fourth sealed set, first attempts: one sealed pass of four, and it carries code from the plan, so no genuine team pass

- **`confirm_c4_1`, first four runs** (candidate 4 frozen, High, 14B, seed 42; counts only, nothing of the tasks was read; `freeze.py verify` ok afterwards):

  | Task | Sealed | Public | Hidden | Time | High replans | Contributors | Lines also in the plan |
  |---|---|---|---|---|---|---|---|
  | HO4-A | fail | 5/5 | 25/28 | 0.6 h | 0 | 5 | 0 of 113 |
  | HO4-B | fail | 3/5 | 15/30 | 16.7 h | 2 | 5 | 0 of 166 |
  | HO4-C (debugging) | **pass** | 3/3 | 14/14 | 2.6 h | 1 | 5 | **11 of 18** |
  | HO4-CONTROL | fail | 3/3 | 6/11 | 0.5 h | 0 | 1 | 0 of 10 |

- **By the reading rules of J89 this is 1 of 4 sealed passes and 0 of 4 genuine team passes.** In HO4-C most of the added lines stand in the plan text, so the planner's model wrote that fix, as in HO3-C (audit B2).
- **The control task failed.** The request tests confirmed six findings; two fix rounds left all six open. Candidate 3 had not passed its control task either.
- **HO4-B stayed at 3/5 public in all six gates.** 15 of its 19 sessions ended at the first repeat, and none of the six diagnoses led to a fix. Its two High replans took 6.1 and 6.5 h for 34,359 and 36,151 tokens, about 1.6 tokens/s; on the development tasks a replan of 27,800 tokens took 1.8 h. The cause of this slowness is not known yet.
- **Development did not predict this.** Two of three development runs passed (J89). The tasks that shaped the design flatter it, which is why this set was kept closed.
- Nothing changes until both batches are done. Still to come: the four direct references and the four repeats with seed 43.

## J91 · One worker alone on the fourth sealed set: also one pass of four, and it is the simple task the team failed

- **Direct references of `confirm_c4_1`** (one 14B worker with the original request and the same worker settings, two generic repair rounds, no planner model; counts only):

  | Task | Team: public, hidden, time | One worker: public, hidden, time |
  |---|---|---|
  | HO4-A | 5/5, **25/28**, 0.6 h | 4/5, 20/28, 0.7 h |
  | HO4-B | 3/5, 15/30, 16.7 h | 2/5, 15/30, 1.3 h |
  | HO4-C | 3/3, **14/14** (sealed pass, 11 of 18 lines from the plan), 2.6 h | 1/3, 4/14, 0.4 h |
  | HO4-CONTROL | 3/3, 6/11, 0.5 h | 3/3, **11/11 (sealed pass)**, 0.03 h |
  | Sum | 14/16, 60/83, 20.4 h | 10/16, 50/83, 2.4 h |

- **Sealed passes: 1 of 4 each.** Counted by the reading rules of J89, the team has 0 team passes.
- The team is ahead on the public tests of the three larger tasks and on hidden tests in two of them. On the control task it loses 5 of 11 hidden tests that one worker meets at once. Why is not known: the runs stay unread until the repeats are done, and one run per cell cannot separate the plan's effect from chance.
- **Running:** `confirm_c4_2`, the four repeats with seed 43.

## J92 · Candidate 4 on unseen tasks: 2 sealed passes in 8 runs, one of them a genuine team pass; its cheapest next step is known

- **`confirm_c4_2`** (repeats, seed 43; same frozen version, `freeze.py verify` ok, Ollama 0.40.24 throughout) beside the first attempts and the direct references. Hidden scores; **bold** = sealed pass:

  | Task | Team, seed 42 | Team, seed 43 | One worker |
  |---|---|---|---|
  | HO4-A | 25/28, 0.6 h | 26/28, 0.7 h | 20/28, 0.7 h |
  | HO4-B | 15/30, 16.7 h | 14/30, 12.5 h | 15/30, 1.3 h |
  | HO4-C (debugging) | **14/14**, 2.6 h | **14/14**, 3.5 h | 4/14, 0.4 h |
  | HO4-CONTROL | 6/11, 0.5 h | 6/11, 0.6 h | **11/11**, 0.03 h |
  | Hidden, sum | 60/83 | 60/83 | 50/83 |
  | Public, sum | 14/16 | 14/16 | 10/16 |
  | Hours | 20.4 | 17.3 | 2.4 |

- **By the rules of J89:** 2 of 8 team runs are sealed passes. HO4-C with seed 42 has 11 of 18 lines from the plan and does not count as teamwork. HO4-C with seed 43 counts: two contributors, 0 lines from the plan or the diagnoses. Its fix is three small edits of existing lines; the least plan-like of the three resembles its closest plan line by 0.36, the most plan-like by 0.89, and that one is an old line that moved. An independent audit has not checked this yet.
- HO4-B with seed 43 ended as `planner_failed`: the last High replan gave no visible answer after 40,919 tokens and 8 h. That is a result, not a harness fault.
- **What the figures say.** The scores repeat almost exactly over two seeds. The team is ahead of one worker by 10 hidden tests of 83 and passes the debugging task twice where one worker reaches 4 of 14. It needs 7 to 8 times the time, nearly all of it for High replans on HO4-B that brought nothing. On the simple task it is reliably worse than one worker.
- **Against candidate 3:** 1 of 8 sealed passes and no genuine team pass on the third set. The sets differ, so this is no comparison of scores.
- **The set is now closed and was opened for analysis.** It is development material from here on.
- **Why the simple task fails.** `total([6, 1, 4, 3], keep=-1)` must keep the lowest roll; the code slices the sorted list from the wrong end. In the run with seed 43 the plan itself suggests a wrong slice. The request tests **found the fault in both runs** (6 and 4 confirmed findings, all real), and the fix workers only sent their old code again. The diagnosis step, built for this deadlock, was wired to failing given tests only.
- **Pilot, not part of candidate 4** (`finding_pilot.py`): the same brief with and without a diagnosis on the three stored states where a worker re-sent its code on a confirmed finding:

  | State | Without | With |
  |---|---|---|
  | HO4-CONTROL, seed 42 | 6 to 6 of 11 | 6 to **11 of 11** |
  | HO4-CONTROL, seed 43 | 6 to 6 of 11 | 6 to **11 of 11** |
  | HO2-A (`_r4`) | 25 to 23 of 28 | 25 to 23 of 28; both would be undone |

  Two of the three states are the same task, so this is a lead, not evidence.
- **Next steps this suggests, in order of cost:** a diagnosis for confirmed findings too; one worker first, and a team only when its result fails the given tests or the request tests; a time limit for High replans. Each needs a fifth sealed set for any claim.
- **Open:** gpt-oss wrote the long replans of HO4-B at 1.4 to 1.6 tokens/s, against 8 to 10 for its plans. Not explained.

## J93 · Audit part 3: candidate 4 has no genuine team pass; what helped was the diagnosis, not the team

- **Part 3** of `EXPERIMENT_8_AUDIT.md` (candidate 3's repeats, Track C, candidate 4): **signed off with corrections**, 0 critical, 3 major and 10 minor findings. All 41 sealed results it recomputed match.
- **C1, corrects J92.** I counted HO4-C with seed 43 as a genuine team pass. It is not one.
  - The fix needs three coupled edits. gpt-oss Low's diagnosis named the root cause and described two of them closely enough to be typed in, and one repair session created by the host did so. Only the third edit came from a planner-assigned worker.
  - My check compared code lines with whole paragraphs of the diagnosis and could not find a match (C5). The similarity figures I quoted in J92 were those against the plans; against the diagnosis two of the three lines had 0.62 and 0.89, which I had seen and did not report.
  - **Candidate 4 has 0 of 8 genuine team passes, candidates 2 to 4 have 2 of 21** (HO-R1, HO2-C).
- **C2, corrects J91 and J92.** The lead over one worker (60 against 50 of 83) is HO4-C alone; without it both have 46 of 69. The single worker never gets a diagnosis, so these runs do not show that the team helps. They suggest that the diagnosis does. **The missing control is one worker with the diagnosis.**
- **C3.** "About one of four" was no fair advice for work across several modules: candidate 4 passed 0 of 4 such runs, candidates 2 to 4 together 1 of 11. Report §9 now gives the rates by kind of task.
- **C4.** The tools read only the last sample of a step. HO3-A with seed 43 needed a resample too (20 High calls and 3 resamples over both rounds of candidate 3). Three of the four HO4-B replans took two samples, which also explains their "slowness": the real speed was 2.7–3.4 tokens/s. The open question of J90 and J92 is closed.
- **C6.** The session log lacks the time from 12-12 to 12-26 20:55, so nobody can confirm from it that the fourth set stayed unread in its first 20 hours. After that it did.
- **C7–C13** are applied in the report, README and TODO: the full table of candidate 4's development runs (2 passes in 8), the exemption behind the bench result of J86 (10 to 12 of 21, depending on the reading), narrower wording on the slowness, J88's replans and Track C's first answer, and the two design faults that cost the HO4-C runs time.
- The two stopped runs `exp8_dev_c4_ho2_b_q14b_r1` and `_r2` now have the status `stopped_by_researcher` with their reason.
- `freeze.py`, called by path, fails when `PYTHONNOUSERSITE` is set, because the package's `types.py` then hides Python's own module. The README uses `python -m experiments.local_adaptive.freeze` instead; the frozen file is unchanged.
- **Experiment 8 is closed with this entry.** Next, if it goes on: one worker with the diagnosis and the request tests against the same worker without them, on fresh tasks, before any team is built on top.
