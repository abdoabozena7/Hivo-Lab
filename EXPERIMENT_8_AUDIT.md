# Experiment 8 · Independent audit · Part 1 (interim)

**Part 2 · Closure audit** (cut-off 2026-12-22 02:10 +02:00) is appended at the end of this file: **SIGNED OFF WITH CORRECTIONS**, with 0 critical, 2 major (B1, B2) and 9 minor findings.

**Part 3 · Candidate 3's repeats, Track C and candidate 4** (2026-12-29) follows Part 2: **SIGNED OFF WITH CORRECTIONS**, with 0 critical, 3 major (C1–C3) and 10 minor findings. Candidate 4's claimed genuine team pass is not upheld.

**Auditor:** independent agent that did not build, run or tune Experiment 8.
**Cut-off:** 2026-12-17 14:05 +02:00. Only material that had finished before this time is judged.
**Audit work:** 2026-12-17 14:05–15:00 +02:00. All access to evidence was read-only.
**Interim verdict (in-scope material only):** **SIGNED OFF WITH CORRECTIONS** (§6). There are 0 critical and 0 major findings, and 14 minor findings (§3).

All clock times in this file are local (+02:00) unless they are marked UTC (Z).

## 1. Scope

**In scope (finished before the cut-off)**
- All development runs, all Track A probes (`results/local_adaptive/raw/track_a/*.json`, 17 records) and the check bench (`raw/check_bench/`, 9 labels).
- Candidate 1's held-out round (`batches/heldout_1.json`): HO-A, HO-B, HO-C, HO-D and HO-CONTROL with seed 42, plus the ten `deferred_by_researcher` records.
- Both freeze records (`FROZEN_CANDIDATE.json`, `FROZEN_CANDIDATE_2.json`), candidate 1's archive and both sealed sets.
- From candidate 2's confirmation: only `exp8_c2_adaptive_high_ho_r1_q14b_r1` (HO-R1, seed 42).

**Out of scope (listed, not judged)**
- `exp8_c2_adaptive_high_ho2_a_q14b_r1` (status `running` at the cut-off).
- All items of `confirm_c2_1.json`, `trackc_c2_1.json` and `confirm_c2_2.json` that have not started (§5.3).
- Report sections marked *pending* (§4 goal 4, §6.2, §7, §9).

**Sealed-content rule.** HO-R1, HO-CONTROL, HO2-A, HO2-B, HO2-C and HO2-CONTROL are still used for confirmation. For these six tasks this file reports only counts, hashes, record paths and pass/fail verdicts. HO-A to HO-D are development tasks now and are cited normally.

## 2. Method

1. **Documents.** I read `EXPERIMENT_8_COPILOT_PROMPT.md`, `EXPERIMENT_8_REPORT.md` and `EXPERIMENT_8_JOURNAL.md` (J0–J41) in full.
2. **Code.** I read the code paths that carry the claims:
   - `transport.py`, `types.py`, `residency.py`;
   - in `orchestrator.py`: the chat wrapper, dispatch, the session step, protected-file restore, integration, team tests and evaluation;
   - in `worker.py`: escalation, the streak counter and retries;
   - `evaluator.py`, `workspace.py`, `planner.py`, `check_bench.py`, `freeze.py`, `cli.py`, `analysis.py`, `plan_metrics.py` and `track_a.py`;
   - the batch specs and `make_batches.py`.
3. **Database.** I opened `results/local_adaptive/exp8.db` only with `file:…?mode=ro`. At about 14:50 it held 44 runs, 383 steps and 1,141 model calls. **371 steps and 1,092 calls belong to runs that had finished**; the rest belong to the running HO2-A run. I also read the raw run folders, session transcripts, batch logs and chain logs.
4. **Recomputation.** I made no model calls; every recomputation used package functions or pytest only:
   - **Sealed evaluation:** re-run for all 22 runs that have an `evaluation` step, from `summary.final_files`, in a fresh workspace and staging folder outside the checkout, with `experiments.local_adaptive.evaluator.evaluate_sealed`;
   - **Fixtures:** `validate_fixture` for all 10 sealed tasks;
   - **Configs:** rebuilt from the frozen flags through the CLI's own parser and compared with the stored configs;
   - **Prompts:** re-rendered and compared with the stored messages;
   - **Write scopes:** the 114 stored round-0 scopes re-derived with the current reader;
   - **Combined runs:** plan metrics, contribution analysis and plan/code overlap;
   - **Check bench:** all summaries recomputed and 34 briefs re-scored against reference and baseline.
5. **Leak search.** From every hidden test file of all 14 fixture tasks I extracted four kinds of strings that are absent from the task's public view (request plus baseline files):
   - test-function names;
   - hidden file names;
   - string literals of at least 12 characters;
   - code lines of at least 30 characters.

   I searched for them in every planner, replanner, check-writer and clarifier prompt and output, every transcript record (session start, host observation, model reply, test result), the integration payloads, `final_files`, the sandbox workspaces, the Track A records, the check-bench records and the batch logs. For each hit I then found where the string first appeared in the run: in a model output, or in a host input.
6. **Ollama.** I used only read-only endpoints: `GET /api/tags`, `/api/ps` and `/api/version`. I made no `/api/generate` or `/api/chat` call and did not load or unload any model. The live run kept making progress throughout the audit.
7. **Other logs (read-only).** For check 9 and for researcher actions during runs, I read the researcher's Copilot session event log (`%USERPROFILE%\.copilot\session-state\465b6057-…\events.jsonl`; I analysed only events before 12:05Z, when this audit started) and report counts only. I also read the Ollama server log (`%LOCALAPPDATA%\Ollama\server.log`) for out-of-memory and sampler-chain lines.
8. **Hygiene.**
   - Every command that imported repository code ran with `PYTHONNOUSERSITE` removed and `PYTHONPATH` set to the repository root. I also set `PYTHONDONTWRITEBYTECODE=1`, so no `.pyc` file was written into the checkout.
   - Scratch files were kept in the session's `files\exp8_audit_scratch` folder, outside the repository, and deleted at the end.
   - `git status` is unchanged. The only repository file I wrote is this one.
   - The evaluator and the test suite create and remove their own temporary folders (junit temp folders and `_hivo_exp8_sandbox\_pytest_*`).

   **Caution:** I read the sealed files programmatically. My working transcript (not this file) contains fragments of them, for example import lines. It should not be shown to the researcher.

## 3. Findings

No finding below changes a sealed verdict, a configuration or the validity of the held-out material. They are corrections of statements, counts and disclosures.

| ID | Sev. | Finding | Evidence | Correction requested |
|---|---|---|---|---|
| A1 | minor | §1 goal 1 says "10/10 High answers at T 1.0 with prompts v1–v3 (J6–J15, J26)". The probes cited are 11 (A4, A5, A7, A8, A9 ×4, A10 ×2, A13), all answered. Across all in-scope High plan/replan calls at T 1.0 with v1–v3/r3, **24 of 27 answered**. The 3 failures are candidate 1's 16,384-token-cap failures on held-out tasks (HO-A plan, HO-B and HO-D replans), which §1 does not mention (they are in §6.1/§8). | `raw/track_a/*.json`; `model_calls` (table in check 1) | State 11/11 for the cited probes and 24/27 overall, naming the three cap failures in §1. |
| A2 | minor | §1 goal 2: "7B … owners stay in scope but every run left 1–9 hidden failures". In the 7B runs whose hidden suite was collected, failures range from **3 to 9**. `exp8_dev_replayA13_BILLING_q7b_ck2med_r1` collected only 2 hidden items, both collection errors (import failure), which is a total failure. "Owners stay in scope" holds only for the scoped runs (not `replayA9 … w2`). The evidence cell cites the 14B replay (23/24), which is a sealed **fail**. The only 14B development pass is the goal-3 run; the other 14B development runs failed (23/24, 25/27, 15/28). | per-attempt table §5.1 | Reword the evidence cell. |
| A3 | minor | §5 step 4 says the 14B ran at "3–4 tokens/s". The recorded worker rates in that run are **0.56–3.0 tok/s** (median 1.07, aggregate 1.18). J27's "3–4 tokens/s" for the replay: 0.73–4.16, median 1.7, aggregate 1.93. | `model_calls.response_json.eval_tps` | Correct the number (diagnostic only). |
| A4 | minor | §5 step 2 / J28: "The plan contains no implementation … 0 of the 59 implementation lines the workers added appear in it." Re-measured: 59 added lines and 0 copied lines (correct), 1 fenced block (an acceptance example) and 0 code-like lines. However, the BILLING plan also carries **inline expression hints**: a half-up rounding call, the per-line formula written as assignments, a strip/upper normalisation and a three-letter currency predicate. **Two of these expressions appear verbatim in the workers' code** (`code.strip().upper()` in `discounts.py`; the currency predicate in `money.py`). These are one-line hints, not module implementations, and the line-level metric does not capture them. HO-R1 has none: its 7 code spans that occur in the final source all come from the public request, its 2 fenced blocks are one-line shell commands, and 0 of 69 added lines appear in the plan. | `raw/exp8_dev_e2e_BILLING_high_q14b_ck2_r1/plan_0.md`; `summary.final_files` | Qualify the "no implementation" sentence and report the two copied expressions. |
| A5 | minor | §8.1 attributes the different outputs for the same messages and seed to `num_predict` ("a different num_predict can change the trajectory (HO-A, HO-B)"). Three HO-B plan requests with **identical** messages SHA (`95d09f1c…`), seed 42, T 1.0 **and** `num_predict` 30,699 (`c2c_B`, `c2d_B`, `c2e_B`) returned three different plans (6,449 / 8,804 / 7,881 tokens). Determinism held only for some pairs: HO-D candidate 1 vs `c2_D`; A10 vs `e2e_q7b`; A13 vs `e2e_ck2`. | `model_calls` for those runs | State that identical requests also diverge. |
| A6 | minor | §4 table (J36–J37) and §8.2 say "High answered only 3 of 8 complex briefs". The 8 are **calls** on **7 distinct briefs**: 5 recorded High k2, 1 `c2c_B` High k2 and 2 bench High k4. The HO-D policy brief is counted twice. | `raw/check_bench/recorded_high_k2`, `bench_high_k4_s42_hard4`; `model_calls` | Say "3 of 8 calls (7 briefs)". |
| A7 | minor | The report header says code and prompts were changed "only between trials". The session log shows **writes to package modules while 15 development runs were executing**. Examples: `worker.py`, `orchestrator.py`, `cli.py`, `freeze.py` and `ownership.py` during `exp8_dev_c2_D_q14b_r1`, which was then resumed on the edited code (disclosed in J34); `ownership.py` during `exp8_dev_c2e_B_q14b_r1` (J40); builder agents editing `orchestrator.py` and `analysis.py` during `exp8_dev_direct_CONTROL_q7b_r1`; `planner.py` during `exp8_dev_e2e_BILLING_high_q7b_r1`. Running processes had already imported their modules, so an effect is expected only for resumed runs. There were **0 writes** during candidate 1's held-out round, during the BILLING combined run, and between the candidate-2 freeze and the end of HO-R1. | `events.jsonl` (edit/create tool calls on `experiments/local_adaptive/*.py`) vs step windows | Qualify the header sentence for development runs. |
| A8 | minor | Researcher actions during runs. J10 says the leftover `gpt-oss:20b` was "Unloaded manually between trials". In fact the researcher unloaded it with `curl … /api/generate keep_alive 0` at 12:00:19Z, while `exp8_dev_direct_CONTROL_q7b_r1`'s residency switch was waiting on it (`foreign_wait_s` 165.1). Separately, the ten `deferred_by_researcher` records were inserted at 08:30, while HO-CONTROL r1 was planning. Neither action touched the task or the running trial's process. | switch payload of that run; `events.jsonl`; `runs.created_at` | Correct J10 and note both actions. |
| A9 | minor | **Undisclosed exposure.** At 02:13 on 12-16 (00:13:37Z) a read-only query on `exp8_ho_adaptive_high_B_q14b_r1` printed **16 HO-B hidden test names** into the researcher's session. At that time HO-B was still a held-out task and candidate 1's frozen round was still running. J32 discloses HO-D, and J39 the later HO-B development comparison, but not this one. HO-B was moved to development and no package module was written during the round, so confirmation validity is unaffected. | `events.jsonl` (main-agent tool output) | Add the disclosure to J30/J32. |
| A10 | minor | `exp8_dev_c2b_A_q14b_r1` (status `superseded_before_start`, never started) stores the reason text of `exp8_dev_c2b_B_q14b_r1` ("stopped by the researcher 6 minutes into its first plan…"). The status is right; the reason is wrong. | `runs.config_json` | Fix the label text. |
| A11 | minor | Journal slips. (a) J40/J41 say "escalation diversifies genuinely generated code". In the escalated retry `exp8_dev_c2e_B_q14b_r1.r0.a1.t1` (T 0.7, top_p 1.0 on every turn) 6 different implementations appear, but 9 of 20 turns re-send byte-identical replies (two runs of identical 360- and 372-token replies). (b) J39's "4 test files (35 cases, 9 failing)": the four files hold **31** cases with 9 failing; 35 includes the 4 public tests. (c) J41 says the team test was "written by the index owner"; the search owner also rewrote it. | transcripts; re-run of the team files on `final_files` | Correct the wording. |
| A12 | minor | HO-CONTROL is in the confirmation set although its candidate-1 trace was examined (J33: plan, sessions, files) and is cited as supporting evidence for the budget change (J38, §6.1, §8.1). The change itself had been registered earlier (J29), so no change was *informed* by it. Also, candidate 1's medium check writer, working only from the public request, wrote 1 test-function name and 5 assertion lines identical to HO-CONTROL hidden content (first seen in its own output `checkwrite:0:1`; this is not a leak, and candidate 2 has no check writer). | `model_calls` / steps of `exp8_ho_adaptive_high_CONTROL_q14b_r1`; leak search | Report HO-CONTROL s43 as a second exposure of a previously evaluated held-out task. |
| A13 | minor | Design limitation. Workspace isolation is by path: `safe_relpath` and `resolve_in` confine READ/WRITE. Code that workers write and execute via RUN_TESTS, however, runs with the host user's file access, so it could read the sealed fixtures in the checkout. The docstrings in `workspace.py` and `types.py` say agents "cannot reach fixtures". **No exploitation found:** 0 worker replies or final files mention fixture paths, the sandbox root, the repository path, parent traversal, directory listing or absolute-path opens, and no sealed string appears in any model input. | `workspace.py`; transcript search | Document the limitation, or run worker tests in an OS-level sandbox. |
| A14 | minor | J0's model inventory lists the 6 models relevant to the experiment. `/api/tags` also shows `laya:latest`, `gemma4:e4b` and `nomic-embed-text:latest`. None was used: all 1,092 in-scope calls use `gpt-oss:20b`, `qwen2.5-coder:7b` or `qwen2.5-coder:14b`. | `GET /api/tags` | Complete the inventory. |

## 4. Per-check verdicts

### Check 1 · Genuine High — **VERIFIED** (count correction A1)

Every High planner and replanner call recorded in scope has these values in its recorded request:
- `model` = `gpt-oss:20b`, `think` = `"high"`, URL `http://127.0.0.1:11434/api/chat`;
- options `num_gpu 10`, `use_mmap true`, `temperature 1.0`, `seed 42`, `num_ctx 32768`.

The exceptions are labelled diagnostics:
- A5 uses seed 43;
- A6 uses T 0;
- A8 adds top_p 1.0;
- the positive control (`pc_exact_r1`, Exp 7 code path) uses ctx 16,384 / predict 8,192.

`num_predict` is 16,384, 30,720, or the fitted value shown below. The transport builds the effective-request record from the same payload object it sends (`transport.build_chat_payload` → `effective_request_record`). For the BILLING combined run, the planner's 1,043 s stream shows thinking chunks growing over time, so the call was a real generation.

| Record | Prompt | think | T | seed | ctx | num_predict | stop | output tok | prompt tok | visible chars | usable | wall s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| track_a/pc_exact_r1 | Exp 7 AP-D03 | high | 1.0 | 42 | 16,384 | 8,192 | stop | 6,080 | 1,115 | 2,122 | yes | 805 |
| track_a/A4_v1_high_APD03_s42 | v1 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 3,512 | 515 | 8,205 | yes | 327 |
| track_a/A5_v1_high_APD03_s43 | v1 | high | 1.0 | 43 | 32,768 | 16,384 | stop | 3,880 | 515 | 7,745 | yes | 359 |
| track_a/A6_v1_high_APD03_s42_T0 | v1 | high | **0.0** | 42 | 32,768 | 16,384 | length | 16,384 | 515 | 0 | no (length) | 2,694 |
| track_a/A7_v1_high_APD01_s42 | v1 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 3,930 | 403 | 7,146 | yes | 404 |
| track_a/A8_v1_high_APD03_s42_topp1 | v1 | high | 1.0 (top_p 1.0) | 42 | 32,768 | 16,384 | stop | 5,347 | 515 | 6,642 | yes | 536 |
| track_a/A9_v1_high_DEV-CONTROL_s42 | v1 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 3,355 | 488 | 5,337 | yes | 287 |
| track_a/A9_v1_high_DEV-DEBUG_s42 | v1 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 6,505 | 687 | 6,883 | yes | 602 |
| track_a/A9_v1_high_DEV-IMPORT_s42 | v1 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 6,412 | 1,137 | 11,532 | yes | 576 |
| track_a/A9_v1_high_DEV-BILLING_s42 | v1 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 5,929 | 900 | 7,767 | yes | 540 |
| track_a/A10_v2_high_DEV-IMPORT_s42 | v2 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 7,565 | 1,180 | 7,920 | yes | 769 |
| track_a/A10_v2_high_DEV-BILLING_s42 | v2 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 9,831 | 943 | 9,579 | yes | 987 |
| track_a/A11_v4_high_DEV-BILLING_s42 | v4 | high | 1.0 | 42 | 32,768 | 16,384 | length | 16,384 | 1,086 | 0 | no (length) | 2,476 |
| track_a/A12_v4_high_DEV-BILLING_s42_np30k | v4 | high | 1.0 | 42 | 32,768 | 30,720 | stop | 20,140 | 1,086 | 0 | no (empty) | 3,581 |
| track_a/A13_v3_high_DEV-BILLING_s42 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 9,630 | 1,004 | 10,302 | yes | 1,376 |
| track_a/A16_v3_high_HO-A_s42_p30720 | v3 | high | 1.0 | 42 | 32,768 | 30,720 | stop | 8,897 | 1,329 | 11,988 | yes | 1,972 |
| `exp8_dev_e2e_BILLING_high_q7b_r1` plan:0 | v2 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 9,831 | 943 | 9,579 | yes | 1,012 |
| `exp8_dev_e2e_BILLING_high_q14b_ck2_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 9,630 | 1,004 | 10,302 | yes | 1,043 |
| `exp8_ho_adaptive_high_A_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | length | 16,384 | 1,329 | 0 | no (length) | 2,447 |
| `exp8_ho_adaptive_high_B_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 8,543 | 1,148 | 9,215 | yes | 901 |
| `exp8_ho_adaptive_high_B_q14b_r1` replan:1 | r3 | high | 1.0 | 42 | 32,768 | 16,384 | length | 16,384 | 5,486 | 0 | no (length) | 2,788 |
| `exp8_ho_adaptive_high_C_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 8,696 | 837 | 13,180 | yes | 832 |
| `exp8_ho_adaptive_high_D_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 6,147 | 1,220 | 11,085 | yes | 520 |
| `exp8_ho_adaptive_high_D_q14b_r1` replan:1 | r3 | high | 1.0 | 42 | 32,768 | 16,384 | length | 16,384 | 6,919 | 0 | no (length) | 2,969 |
| `exp8_ho_adaptive_high_CONTROL_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 16,384 | stop | 15,674 | 646 | 7,425 | yes | 1,765 |
| `exp8_dev_c2_D_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 30,569 (fit) | stop | 6,147 | 1,220 | 11,085 | yes | 536 |
| `exp8_dev_c2_D_q14b_r1` replan:1 | r3 | high | 1.0 | 42 | 32,768 | 24,728 (fit) | stop | 13,630 | 5,507 | 3,939 | yes | 2,361 |
| `exp8_dev_c2c_B_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 30,699 (fit) | stop | 6,449 | 1,148 | 11,436 | yes | 577 |
| `exp8_dev_c2d_B_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 30,699 (fit) | stop | 8,804 | 1,148 | 9,491 | yes | 2,268 |
| `exp8_dev_c2e_B_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 30,699 (fit) | stop | 7,881 | 1,148 | 11,956 | yes | 790 |
| `exp8_c2_adaptive_high_ho_r1_q14b_r1` plan:0 | v3 | high | 1.0 | 42 | 32,768 | 30,720 (fit, not capped) | stop | 11,619 | 1,137 | 9,132 | yes | 1,157 |

- **Totals:** 32 High plan and replan calls in scope (17 Track A, 12 run plans, 3 replans); 26 answered. At T 1.0 with v1–v3/r3, 24 of 27 answered. Every number in J4–J38 and §5/§6.1 that I compared matches, except those in A1 and A3. The reasoning statistics quoted in the journal also match the records: for example, A6 has compression 0.0361 and 97.22 % repeated lines; HO-A has 70,348 reasoning characters.
- **Not counted as High:** `A3_qual_ctx32k_ngpu10` (placement qualification, `think: low`, 256 tokens) and `exp8_dev_adaptive_IMPORT_low_q7b_r1` plan:0 (`think: low`, labelled Low in J11).
- **Check writer is a separate role.** All 31 check-writer calls in the database are recorded with `host_role: check_writer`:
  - 25 calls with `think: medium` in runs whose config label is `check_writer_medium` (4 with k1, 21 with k2);
  - 6 calls with `think: high` and label `check_writer_high`.

  The 110 bench calls carry the effort of their label. No check-writer output is counted as a plan anywhere in the report. No Medium or Low call is labelled High.

### Check 2 · Output budget — **VERIFIED**

Every planner-model call of the in-scope runs configured with `output_budget: fit` records an `output_budget` object. These runs are `c2_D`, `c2c_B`, `c2d_B`, `c2e_B` and HO-R1: 12 calls in total, comprising 6 plans/replans and 6 High check-writer calls. `c2b_B` has the setting but recorded no call; it was stopped inside its first plan. In all 12 calls:
- the sent `num_predict` equals `output_budget.num_predict` and equals `min(configured, max(1024, num_ctx − estimated_prompt − 384))`;
- prompt tokens + `num_predict` ≤ 32,768 (largest: 1,137 + 30,720 = 31,857 for HO-R1; the `c2_D` replan used 5,507 + 24,728 = 30,235);
- `role_config_matches` is true, and every option other than `num_predict` equals the run's configured planner or check-writer options exactly. The code sets the flag through `replace(cfg, num_predict=expected.num_predict) == expected`.

HO-R1's call was not capped (30,759 ≥ 30,720), so the request it sent was identical to its configuration.

### Check 3 · Zero hosted inference inside Hivo — **VERIFIED**

- **Recorded calls.** All 1,092 in-scope database calls, all 17 Track A records and all 110 bench call records target `http://127.0.0.1:11434/api/chat`. The only models used are `gpt-oss:20b`, `qwen2.5-coder:7b` and `qwen2.5-coder:14b`, all local tags. `/api/tags` reports no `remote_host` for them; Ollama is 0.40.22.
- **Code.** `types.assert_local_url` refuses any host other than 127.0.0.1, localhost or ::1. `RoleConfig.__post_init__` validates the URL and refuses cloud tags. Every `ollama_get`, `ollama_post` and `stream_chat` call goes through the assertion. `residency.assert_local_weights` refuses models whose `/api/show` reports a remote host.
- **Other network paths.** The package has no other network modules. Its only subprocesses are `git` (preflight), `nvidia-smi` (telemetry), the Python/pytest runner and the batch CLI. The `https://example.test` strings in `fixtures_heldout.py` are fixture data.
- **No fallback.** Planner failures end the run as `planner_failed`; there is no substitute model or hard-coded team (HO-A ran no workers).
- **Positive control.** `pc_exact_r1` used the Experiment 7 code path (`results/local_adaptive/raw/track_a/pc_exact_replay.py`) with `base_url http://127.0.0.1:11434`. Its recorded effective URL is loopback.

### Check 4 · Worker identities, residency, sampling — **VERIFIED**

- **Identities.** 134 finished worker sessions record the configured model and the installed digest: 7B `dae161e27b0e…`, 14B `9ec8897f747e…`, the same values as `/api/tags`. 3 more sessions were still in progress when their runs were stopped. All 1,092 calls record the installed digest. Every worker request equals the run's configured worker options (T 0.2, top_p 0.9, ctx 16,384, predict 4,096, no `think`) except the escalated calls below.
- **Residency.** Every switch event in scope shows exactly one resident model afterwards, and planner→worker switches report the unload of `gpt-oss:20b` with `ok: true`. Across 5,327 `/api/ps` telemetry samples taken during in-scope calls, no sample shows a second model or a model other than the call's. A8 covers the one foreign-model wait (direct CONTROL run).
- **Sampling escalation.** There are 64 escalated calls in scope: `c2_D` 8 (T 0.7, top_p 0.9, the pre-fix configuration), `c2d_B` 6 and `c2e_B` 50 (T 0.7, top_p 1.0). Each differs from the configured worker request **only** in temperature/top_p. The transcripts hold exactly 64 escalated turns, matching the database call by call.
  - 34 escalated turns are in first attempts, and each follows a recorded no-progress streak ≥ 2.
  - 30 are in two retry sessions, which by design start escalated (`escalation_after = 0`, orchestrator line ~1266; disclosed in J32).
  - No non-escalated turn followed a streak at or above the threshold.
- **Escalation mechanism (J34).** The `c2_D` patterns owner's turns 1–4 are byte-identical (349 tokens), turn 4 included, which ran at T 0.7. The Ollama server log shows the runner's sampler chain with `top-k → … → top-p → … → temp`.
- **Runtime retries.** None occurred: no call carries `runtime_retry`, and no transcript turn has `attempts > 1`. The only runtime failure in scope is HO-C's `HTTP 500 … CUDA error: out of memory` (candidate 1, retries off). It ended that run as `error`. The Ollama log shows "runtime OOM detected" at 03:28:28 on 12-16, matching the call's timestamp.

### Check 5 · The combined claims — **VERIFIED** for both runs (qualification A4 for BILLING)

| | `exp8_dev_e2e_BILLING_high_q14b_ck2_r1` | `exp8_c2_adaptive_high_ho_r1_q14b_r1` (counts only) |
|---|---|---|
| Fresh High call inside the run | yes: 1,043 s live stream, 9,630 tokens. Its text is byte-identical to probe A13 (same messages SHA `2738b5f3…`), but the timings differ, so it was not a replay (`replay_plan_sha256` null). | yes: 1,157 s live stream, 11,619 tokens, first byte at 7.9 s (no queueing) |
| Planner prompt | exactly prompt v3 rendered with the public request | exactly prompt v3 rendered with the public request |
| Generated = dispatched plan SHA | `5cbbcf167f78…` = parsed = dispatched = `plan_0.md` | `6b608f255bc0…` = parsed = dispatched = `plan_0.md` |
| Sessions ↔ assignments | 5 assignments → 5 sessions; each delivered brief SHA = the planner's brief (`brief_is_original`) | 4 → 4; same |
| Substantive surviving work (`analysis.summarize_run`) | 4 planner-authored owners (13/15/10/27 surviving lines), 1 idle integration role; `multi_worker_success = True` | 4 owners (12/19/8/31 lines), 0 idle; `multi_worker_success = True` |
| Planner-written code | 1 fenced acceptance example; 0 code-like lines; 0 of 59 added lines copied. **Two planner-originated inline expressions were copied (A4)**, and the brief names the rounding call to use. | 2 fenced one-line shell commands; 0 code-like lines; 0 of 69 added lines; 0 planner-originated expressions copied |
| Scope | each owner changed only its module | each owner changed only its own module; 0 shared files |
| Researcher action during the run | none: 18 contiguous steps (21:11:45–21:59:13), no resume; researcher activity limited to journal appends and read-only DB polling (`events.jsonl`) | none: 12 contiguous steps (06:13:02–06:44:46), no resume. The previous run `c2e_B` had been stopped at 06:12:42. Its `gpt-oss` instance (same load options) was reused, with no contention. |
| Sealed result (stored) | public 5/5, hidden 24/24, pass, protected files intact | public 4/4, hidden 25/25, pass, protected files intact |
| Sealed result (recomputed by the auditor) | identical | identical |
| Stored `final_files` vs sandbox workspace | identical | identical |

The §5 walkthrough details are otherwise correct: switch times of 17 s and 21 s; check writer at 453 s, with 7/6/2/2 functions and 30 collected cases; session turns 2/3/2/3/2 with workspace tests 9, 16, 29, 35 and 35 of 35; phase times 1,043/453/1,303/43 s, total 2,847 s; identifier preservation 32/33. The exception is "3–4 tokens/s" (A3).

### Check 6 · Fair scoring and no hidden-test leakage — **VERIFIED**

**Leak search** (strings and sources as in §2). Every match is a model-generated coincidence: in each run, every matching string first appears in a model output and never first in a host input.

| Task | Runs with matches (distinct hidden strings) | Where they first appear |
|---|---|---|
| HO-R1, HO2-A, HO2-B, HO2-C, HO2-CONTROL, HO-A | **none**, in any in-scope run, Track A record, bench record or batch log (the running HO2-A run was not searched) | — |
| HO-CONTROL | `exp8_ho_adaptive_high_CONTROL_q14b_r1`: 6 (1 function name, 5 assertion lines) | candidate 1's medium check-writer output (`checkwrite:0:1`), from the public request |
| DEV-IMPORT | `replayA10_IMPORT_w3_r1`: 2; `…_w3_r2`: 1 | worker replies |
| DEV-BILLING | `ckmed`: 2; `ck2med`: 7; `replayA13_q14b`: 2; `e2e_ck2`: 7 | plan, check-writer or worker outputs |
| HO-B | `ho_B_r1`: 1; `c2d_B`: 1; bench: 2 (a generic test name written by medium check writers) | model outputs |
| HO-C | `ho_C_r1`: 1 | model output |
| HO-D | `ho_D_r1`: 3; `c2_D`: 2 (e.g. a policy line written by the tests worker) | model outputs |

No hidden file name occurs in any workspace or prompt. The sealed staging folder `_hivo_exp8_sandbox\_sealed` holds no leftover stage.

**Scoring.**
- `evaluator._evaluate_files` runs exactly the fixture's public-test paths and hidden tests. Agent-written tests, host-written `plan_checks/`, agent `conftest.py`/ini files and pytest-shadowing modules are never collected or staged.
- In all 22 stored evaluations, the public and hidden targets equal `task.public_test_paths` and `sorted(task.hidden_tests)`.
- No session ended with a protected or public file changed: 0 `protected_violations` in 134 sessions. The worker tool rejected 24 attempted WRITEs to protected paths. All 22 evaluations report `protected_ok = true`, and the evaluator stages fixture originals regardless.

**Recomputation.** I recomputed all 22 evaluated runs, not just a sample. This covers both candidate-1 held-out runs with failing results (HO-A 3/29, HO-B 12/28, HO-D 20/27), HO-CONTROL r1, HO-R1, the combined run and failed runs such as `exp8_dev_e2e_BILLING_high_q7b_r1` 17/24. All are identical to the stored verdicts, counts and failing hidden test ids. The only stored verdict that differs is `exp8_dev_replayA10_IMPORT_q7b_w3_r1` (`invalid_tooling`; stored 0/0 because pytest could not start). Recomputed it gives public 3/5 and hidden 14/26. It is not counted anywhere.

### Check 7 · Held-out validity — **VERIFIED** (notes A9, A12)

1. **Candidate 1's flags and code.** The stored configs of the five candidate-1 held-out runs equal configs rebuilt from `FROZEN_CANDIDATE.json` flags + seed 42 through the CLI parser, with **0 differences**. The only absent keys are settings added later (`output_budget`, `team_tests`, `runtime_retries`, `escalation_*`), whose defaults reproduce candidate 1. The `heldout_1.json` argv equals the frozen flags.

   The recorded prompts match the frozen prompt hashes, which still equal the current templates:
   - planner prompts are exactly v3;
   - all 13 check-writer prompts are exactly k2 with the planner's own heading and brief;
   - both replan prompts contain the r3 template in order;
   - every worker session uses w3 with the frozen hash.
2. **Archive and freeze timeline.**
   - `freeze.py verify-archive --candidate 1 --dir results/local_adaptive/raw/frozen_sources/candidate1` → `{"ok": true}`.
   - The archive was created at 09:04:13 on 12-16 by `apply_candidate2.ps1`. The script first ran `freeze.py verify` (ok, per the session log), then copied the package modules. The copies keep their modification times, all ≤ 12-15 22:00:08, before the freeze at 22:02:12.
   - The session log shows `freeze.py verify` → ok at 22:02 on 12-15 and at **05:21 on 12-16** (during HO-D), as the report states.
   - It also shows **0 writes to package modules between HO-A's start (22:02) and HO-CONTROL's end (09:02:47)**.
   - `fixtures_heldout2.py` entered the package at 09:04:13, after the round.
3. **Candidate 2 and HO-R1.**
   - HO-R1's config equals the `FROZEN_CANDIDATE_2.json` flags + seed 42, with 0 differences; its batch argv equals the frozen flags.
   - `freeze.py verify --candidate 2` passes now (`{"ok": true, "changed_files": [], "changed": []}`).
   - `FROZEN_CANDIDATE_2.json` (written 04:11:11, SHA-256 `16988286…`, as in J40) predates HO-R1 (06:13). Every package module's mtime is ≤ 01:21:19, and the session log shows 0 module writes between the freeze and the end of HO-R1.
   - `freeze.py verify --candidate 1` against the current package fails on 8 changed modules, as the freeze docstring documents; the archive is the reference.
4. **Sealed sets.**
   - `fixtures_heldout.py`: raw SHA-256 `248bfac9…`, equal to both records and J19; unmodified since 12-15 16:35.
   - `fixtures_heldout2.py`: `2aed35e7…`, equal to the candidate-2 record and J31.
   - `tests/test_local_adaptive_heldout2.py`: `eb8b2710…`, as in J31.
   - `validate_fixture` on all 10 sealed tasks: references pass, baselines fail, and the counts (baseline files, public tests, hidden tests, baseline hidden failures) equal the J19 and J31 tables exactly. Both test modules pass (check 11).
5. **Task moves.**
   - HO-A to HO-D are development tasks in the code (`check_bench.BENCH_TASKS`, the Track A probe filter), in every candidate-2 development run (HO-A, HO-B, HO-D) and in the bench (HO-B, HO-C, HO-D).
   - No run, batch spec, probe or bench record uses HO-R1, HO2-* or HO-CONTROL for development. These tasks appear only in `heldout_1` (HO-CONTROL under candidate 1) and in `confirm_c2_1`/`confirm_c2_2`.
   - The second set's author (`heldout2-fixtures`) never had set-1 hidden content in its session events.
   - HO-CONTROL informed no change, but see A12.
6. **Labelled runs.** None produced a measured outcome that the report counts:

| Run | Label | What it produced |
|---|---|---|
| `exp8_dev_adaptive_IMPORT_low_q7b_r1` | `aborted_by_researcher` | Low plan; 5 sessions finished, 6th in progress; no evaluation (diagnostics J11–J12) |
| `exp8_dev_replayA10_IMPORT_q7b_w3_r1` | `invalid_tooling` | stored evaluation 0/0 (runner error); not scored |
| `exp8_c_direct_BILLING_q7b_r1` | `superseded_before_measurement` | 1 session in progress (9 worker calls); no evaluation |
| `exp8_dev_replayA10_BILLING_q7b_ckmed_r1` | `aborted_by_researcher` | 4 check-writer calls (k1, medium) and 2 sessions finished, a 3rd in progress; no evaluation (diagnostics J26) |
| `exp8_ho_*_q14b_r2`, `exp8_ho_direct_*_q14b_r1` (10) | `deferred_by_researcher` | nothing (0 steps); reasons stored |
| `exp8_dev_c2_B/A_q14b_r1`, `exp8_dev_c2b_A_q14b_r1`, `exp8_dev_c2c_A_q14b_r1` | `superseded_before_start` | nothing (0 steps); A10 for `c2b_A`'s reason text |
| `exp8_dev_c2b_B_q14b_r1` | `superseded_by_researcher` | workspace and switches only; plan stopped, no call recorded |
| `exp8_dev_c2c_B_q14b_r1` | `stopped_by_researcher` | High plan (6,449) and a High check-writer `length` at 30,280; used as mechanism evidence (J36, §8.1–8.2) and as one bench brief; no sealed outcome |
| `exp8_dev_c2e_B_q14b_r1` | `stopped_by_researcher` | High plan (7,881), 6 sessions, integration 0: public 4/4, team tests 4/7; replan stopped at start; mechanism evidence only (J40–J41, §8.4–8.5); no sealed outcome |

### Check 8 · Per-attempt outcomes and arithmetic — **VERIFIED**, with incorrect statements A1–A3, A5, A6

- **Report tables.** Every number in the finished report tables matches the database or a recomputation:
  - §4 development table: all 14 rows for public, planner checks, hidden and sealed;
  - the four "invalid or stopped" runs listed under §4;
  - §5;
  - §6.1 table: statuses, plan/replan tokens and prompts, assignment and session counts, hidden 3/29, 12/28, 20/27 and 11/11; "1/5 sealed passes, 0/4 complex"; "96 %".
- **§8 statements.**
  - "3 of 7 held-out calls" ✓.
  - "6 of 6, 6,147–13,630" ✓.
  - Bench numbers ✓.
  - HO-B 4/4 and 15/28 ✓.
  - "115 stored scopes" ✓ (115 scopes in 22 runs; re-deriving the 114 round-0 scopes changes exactly the 4 `c2e_B` scopes).
  - Byte-identical 14B rewrites (J32, J40) ✓.
  - HO-C OOM ✓.
- **Omitted attempts.** No attempt is omitted from the report or journal, apart from the bookkeeping slip A10. The full table is §5.

### Check 9 · Researcher disclosures — **VERIFIED within the session log**, one omission (A9)

- **J32 (HO-D hidden test names printed) is true.** A main-agent query at 08:28 on 12-16 printed 7 HO-D hidden test names, after HO-D r1 ended. HO-D was then moved to development.
- **J39 is true.** At 00:31 on 12-17 a query on `c2d_B` printed 13 HO-B hidden test names. The areas the journal lists match the stored failing ids. Separately, running the team's 4 test files on `c2d_B`'s final files gives 9 failures out of 31 cases (A11b).
- **Omission:** the HO-B exposure on 12-16 at 02:13 during candidate 1's frozen round (A9).
- **"Confirmation tasks inspected through counts only."** In the session log before 12:05Z:
  - **0 main-agent events** contain any hidden-test function name, hidden file name or long literal of HO-R1, HO-CONTROL, HO2-A, HO2-B, HO2-C or HO2-CONTROL, and none contains a task-specific hidden assertion line. The only hidden-test line in main-agent events is a generic pytest exception-assertion line that occurs in several tasks.
  - Such strings occur only in the events of the two authoring agents (`heldout-fixtures`, `heldout2-fixtures`).
  - The main agent never used `view` or `grep` on the sealed files; it only named them (hashing, test runs, code/doc edits).
  - The researcher's `files/safe_summary.py` prints counts only.
  - Batch logs print plan headings and changed files for confirmation runs but no hidden content.
- **Cannot be verified:** anything outside this session log, such as other sessions, manual reading outside the agent, or memory.

### Check 10 · Check bench and team tests — **VERIFIED** (replanner-prompt part only by code and reconstruction)

**Bench**
- **Tasks.** The 9 labels (131 per-brief records: 110 calls and 21 recorded) contain only DEV-BILLING, HO-B, HO-C and HO-D briefs. The briefs come from `e2e_ck2`, `ho_B_r1`, `ho_C_r1`, `ho_D_r1`, `c2_D` and `c2c_B`; the HO-CONTROL brief was never benched. `BENCH_TASKS` refuses confirmation tasks.
- **Prompts.** For all 110 call records, the prompt re-rendered from the public request plus the source run's heading and brief reproduces the recorded `messages_sha256`. 0 distinctive reference-solution lines appear in any prompt; reference files are used only in `_run_checks`. The effective requests are local `gpt-oss:20b` with the labelled effort.
- **Summaries.** Recomputed from the per-brief records, all 8 stored summaries match, including the "good briefs" counts 9/9/12/11/10/7 of J37.
- **Re-scoring.** I re-scored `bench_medium_k4_s42` (18 briefs) and `recorded_medium_k2` (16 briefs) against reference and baseline in my scratch folder. All 34 give identical cases, wrong and discriminating counts.
- **J36.** "0/4 DEV-BILLING; 8/12 held-out-derived" ✓.

**Team-test gate**
- **`exp8_dev_c2e_B_q14b_r1`.**
  - Integration 0 ran exactly 1 team file. It is not a baseline, protected or plan-check file, and it was written by sessions `r0.a1.t1` and `r0.a3.t0`. Result: 4 of 7 passed, so the gate failed.
  - The run was stopped before any sealed evaluation. In the 10 of 22 evaluated workspaces that contain agent-written test files, the evaluator lists them as "present but not run".
  - Rebuilding the replanner evidence from the stored integration record with `orchestrator.team_tests_evidence_text` gives 2,602 characters, as J41 says. It carries the worker-written label and the instruction to correct tests that contradict the request. The replan prompt that was actually sent was **not stored**, because the run was stopped mid-call. That part is therefore UNVERIFIABLE from records.
- **HO-R1.** `team_tests` was on but no worker created a test file, so the gate was public only (4/4) and nothing was scored beyond public and hidden.

### Check 11 · Tests — **VERIFIED**

`python -m pytest -q -p no:cacheprovider tests/test_local_adaptive_fixtures.py tests/test_local_adaptive_worker.py tests/test_local_adaptive_orchestration.py tests/test_local_adaptive_evaluation.py tests/test_local_adaptive_ownership.py tests/test_local_adaptive_heldout.py tests/test_local_adaptive_heldout2.py`

- **Result:** **276 passed in 192.41 s**, exit 0. This is a single process, run once with `PYTHONNOUSERSITE` removed, `PYTHONPATH` set to the repository root and `PYTHONDONTWRITEBYTECODE=1`.
- **Live-model check:** every `run_task` call in the tests passes fake chat and switcher objects and temporary stores; no test contacted a live model.

## 5. Per-attempt table

### 5.1 Every run in `exp8.db` (44)

Integration shows public passed/collected, followed by planner checks (`· x/y`) or team tests (`team x/y`) where those ran. Sealed shows public · hidden · verdict. The "recomputed" check (§4, check 6) matched every stored sealed result except #4.

| # | Run | Task | Arm · planner · worker | Status / label | First plan | Replan | Sessions | Integration | Sealed | Local time |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `exp8_dev_direct_CONTROL_q7b_r1` | DEV-CONTROL | direct · – · 7B | completed | – | – | 1 | 3/3 | 3/3 · 9/9 · **pass** | 12-15 13:57→14:01 |
| 2 | `exp8_dev_adaptive_IMPORT_low_q7b_r1` | DEV-IMPORT | adaptive · **Low** · 7B | aborted_by_researcher | stop 1,757 (Low) | – | 6 | – | none | 14:03→14:26 |
| 3 | `exp8_dev_replayA9_IMPORT_q7b_w2_r1` | DEV-IMPORT | replay A9 · 7B | completed | replay | – | 6 | 4/5 | 4/5 · 21/26 · fail | 15:05→15:16 |
| 4 | `exp8_dev_replayA10_IMPORT_q7b_w3_r1` | DEV-IMPORT | replay A10 · 7B | invalid_tooling | replay | – | 7 | 0/0 | 0/0 · 0/0 (runner error; recomputed 3/5 · 14/26) | 15:48→15:53 |
| 5 | `exp8_dev_replayA10_IMPORT_q7b_w3_r2` | DEV-IMPORT | replay A10 · 7B | completed | replay | – | 8 | 4/5 | 4/5 · 17/26 · fail | 16:00→16:20 |
| 6 | `exp8_dev_replayA10_BILLING_q7b_w3_r1` | DEV-BILLING | replay A10 · 7B | completed | replay | – | 5 | 4/5 | 4/5 · 19/24 · fail | 16:21→16:28 |
| 7 | `exp8_dev_replayA10_BILLING_q7b_w3f3_r1` | DEV-BILLING | replay A10 · 7B | completed | replay | – | 5 | 3/5 | 3/5 · 18/24 · fail | 16:33→16:39 |
| 8 | `exp8_dev_replayA10_BILLING_q7b_w3f4_r1` | DEV-BILLING | replay A10 · 7B | completed | replay | – | 6 | 4/5 | 4/5 · 19/24 · fail | 16:41→16:46 |
| 9 | `exp8_dev_replayA10_BILLING_q7b_w3f4sr_r1` | DEV-BILLING | replay A10 · 7B | completed | replay | – | 6 | 4/5 | 4/5 · 21/24 · fail | 16:46→16:53 |
| 10 | `exp8_dev_replayA10_BILLING_q7b_w3f4s2_r1` | DEV-BILLING | replay A10 · 7B | completed | replay | – | 5 | 3/5 | 3/5 · 17/24 · fail | 16:55→17:02 |
| 11 | `exp8_dev_e2e_BILLING_high_q7b_r1` | DEV-BILLING | adaptive · High v2 · 7B | completed | stop 9,831 | – | 5 | 5/5 | 5/5 · 17/24 · fail | 17:02→17:23 |
| 12 | `exp8_dev_replayA10_BILLING_q7b_w4f4_r1` | DEV-BILLING | replay A10 · 7B | completed | replay | – | 6 | 3/5 | 3/5 · 18/24 · fail | 17:25→17:33 |
| 13 | `exp8_c_direct_BILLING_q7b_r1` | DEV-BILLING | direct · 7B | superseded_before_measurement | – | – | 1 (in progress) | – | none | 19:47 |
| 14 | `exp8_dev_replayA10_BILLING_q7b_ckmed_r1` | DEV-BILLING | replay A10 + cw medium k1 · 7B | aborted_by_researcher | replay | – | 3 | – | none | 19:49→20:03 |
| 15 | `exp8_dev_replayA13_BILLING_q7b_r1` | DEV-BILLING | replay A13 · 7B | completed | replay | – | 8 | 3/5 | 3/5 · 15/24 · fail | 20:21→20:35 |
| 16 | `exp8_dev_replayA13_BILLING_q7b_ck2med_r1` | DEV-BILLING | replay A13 + cw medium k2 · 7B | completed | replay | – | 6 | 0/1 · 0/2 | 0/1 · 0/2 · fail | 20:35→20:55 |
| 17 | `exp8_dev_replayA13_BILLING_q14b_r1` | DEV-BILLING | replay A13 · 14B | completed | replay | – | 5 | 5/5 | 5/5 · 23/24 · fail | 20:56→21:11 |
| 18 | `exp8_dev_e2e_BILLING_high_q14b_ck2_r1` | DEV-BILLING | adaptive · High v3 + cw medium · 14B | completed | stop 9,630 | – | 5 | 5/5 · 30/30 | 5/5 · 24/24 · **pass** | 21:11→21:59 |
| 19 | `exp8_ho_adaptive_high_A_q14b_r1` | HO-A | cand. 1 | planner_failed | length 16,384, 0 visible | – | 0 | – | 0/4 · 3/29 · fail | 22:02→22:43 |
| 20 | `exp8_ho_adaptive_high_B_q14b_r1` | HO-B | cand. 1 | planner_failed | stop 8,543 | length 16,384 | 5 | 2/4 · 15/23 | 2/4 · 12/28 · fail | 22:43→12-16 02:08 |
| 21 | `exp8_ho_adaptive_high_C_q14b_r1` | HO-C | cand. 1 | error (CUDA OOM) | stop 8,696 | – | 4 | – | none | 02:08→03:28 |
| 22 | `exp8_ho_adaptive_high_D_q14b_r1` | HO-D | cand. 1 | planner_failed | stop 6,147 | length 16,384 | 7 | 3/4 · 24/34 | 3/4 · 20/27 · fail | 03:28→08:25 |
| 23 | `exp8_ho_adaptive_high_CONTROL_q14b_r1` | HO-CONTROL | cand. 1 | completed | stop 15,674 | – | 4 | 3/3 · 6/6 | 3/3 · 11/11 · **pass** | 08:25→09:02 |
| 24–28 | `exp8_ho_adaptive_high_{A,B,C,D,CONTROL}_q14b_r2` | HO-* | cand. 1, seed 43 | deferred_by_researcher | – | – | 0 | – | none | not run |
| 29–33 | `exp8_ho_direct_{A,B,C,D,CONTROL}_q14b_r1` | HO-* | direct · 14B | deferred_by_researcher | – | – | 0 | – | none | not run |
| 34 | `exp8_dev_c2_D_q14b_r1` | HO-D (dev) | cand. 2 as started (cw High, no top_p fix) | completed (resumed once, J34) | stop 6,147 | stop 13,630 | 6 | r0 3/4 · 17/21; r1 4/4 | 4/4 · 25/27 · fail | 09:06→15:02 |
| 35–36 | `exp8_dev_c2_{B,A}_q14b_r1` | HO-B/HO-A | – | superseded_before_start | – | – | 0 | – | none | not run |
| 37 | `exp8_dev_c2b_B_q14b_r1` | HO-B | cand. 2 (cw High 16k) | superseded_by_researcher | started, stopped | – | 0 | – | none | 13:05→15:02 (resume, then stopped) |
| 38 | `exp8_dev_c2b_A_q14b_r1` | HO-A | – | superseded_before_start (reason text wrong, A10) | – | – | 0 | – | none | not run |
| 39 | `exp8_dev_c2c_B_q14b_r1` | HO-B | cand. 2 (cw High 30k) | stopped_by_researcher | stop 6,449 | – | 0 | – | none | 15:09→17:13 |
| 40 | `exp8_dev_c2c_A_q14b_r1` | HO-A | – | superseded_before_start | – | – | 0 | – | none | not run |
| 41 | `exp8_dev_c2d_B_q14b_r1` | HO-B | cand. 2, no checks, no team tests | completed | stop 8,804 | – | 7 | 4/4 | 4/4 · 15/28 · fail | 23:13→12-17 00:31 |
| 42 | `exp8_dev_c2e_B_q14b_r1` | HO-B | cand. 2 + team tests (pre-fix scopes) | stopped_by_researcher | stop 7,881 | started, stopped | 6 | 4/4 · team 4/7 | none | 00:38→06:11 |
| 43 | `exp8_c2_adaptive_high_ho_r1_q14b_r1` | HO-R1 | frozen cand. 2 | completed | stop 11,619 | – | 4 | 4/4 | 4/4 · 25/25 · **pass** | 06:13→06:44 |
| 44 | `exp8_c2_adaptive_high_ho2_a_q14b_r1` | HO2-A | frozen cand. 2 | **running: in progress, not judged** | – | – | – | – | – | started 06:44 |

Dates: rows 1–18 on 12-15, 19–42 as shown, 43–44 on 12-17.

### 5.2 Track A probes and the check bench

- **Track A:** 17 records, all in the check 1 table (A3 is a placement qualification at Low). No probe used a confirmation task.
- **Check bench:**

| Label | Mode | Briefs | Answered | Wrong / cases | Briefs with wrong checks | Discriminating | Good briefs | Wall s |
|---|---|---|---|---|---|---|---|---|
| `recorded_medium_k2` | recorded | 16 | 16 | 10 / 120 | 8 | 84 | 7 | 1,970 |
| `recorded_high_k2` | recorded | 5 | 3 | 1 / 21 | 1 | 20 | 2 | 6,630 |
| `bench_medium_k2_s42` | call | 18 | 18 | 12 / 134 | 8 | 96 | 9 | 2,250 |
| `bench_medium_k3_s42` | call | 18 | 18 | 14 / 121 | 7 | 74 | 9 | 2,687 |
| `bench_medium_k3_s43` | call | 18 | 18 | 6 / 130 | 5 | 92 | 12 | 2,114 |
| `bench_medium_k4_s42` | call | 18 | 18 | 9 / 146 | 5 | 99 | 11 | 2,022 |
| `bench_medium_k4_s43` | call | 18 | 18 | 11 / 125 | 6 | 89 | 10 | 2,436 |
| `bench_low_k4_s42` | call | 18 | 18 | 14 / 136 | 10 | 91 | 7 | 1,483 |
| `bench_high_k4_s42_hard4` | call (stopped) | 2 | 0 | – | – | – | – | 6,210 (2 × `length` 16,384) |

### 5.3 In progress or not yet run at the cut-off (not judged)

- **`confirm_c2_1`:** HO2-A adaptive (running). Not started: HO2-B, HO2-C and HO2-CONTROL adaptive (seed 42); HO-CONTROL adaptive (seed 43); direct 14B references for HO-R1, HO2-A, HO2-B, HO2-C, HO2-CONTROL and HO-CONTROL.
- **`trackc_c2_1`:** 25 items, all on development tasks:
  - replays of the A13 plan with 1.5B, 3B and Qwen3.5 2B (think and no-think);
  - 9 A15 Low/Medium/High probes;
  - direct, generic and adaptive arms on BILLING and CONTROL;
  - Low and Medium planners on BILLING;
  - a free-delegation replay;
  - a forced team on CONTROL;
  - a 7B replan demonstration;
  - adaptive High on IMPORT.
- **`confirm_c2_2`:** 6 repeats (HO-R1, HO2-A, HO2-B, HO2-C and HO2-CONTROL with seed 43; HO-CONTROL with seed 44).

## 6. Interim verdict — **SIGNED OFF WITH CORRECTIONS**

For the material finished before 14:05, the core claims hold on primary evidence:
- **Genuine High.** High planning is genuine, and a gpt-oss High call returns usable plans at T 1.0.
- **Local inference only.** Every model call is local.
- **Workers.** Worker identities and sampling are what the records say.
- **Combined runs.** The combined BILLING run and the HO-R1 confirmation run each show the following:
  - a fresh High plan whose SHA was dispatched, 4 substantive planner-assigned owners, no researcher action and no hidden-test leakage;
  - a sealed pass that I reproduced from the stored files.
- **Held-out material.** Candidate 1's held-out round ran on the frozen flags and code. HO-R1 ran on frozen candidate 2. The sealed sets are intact and valid.

The corrections listed in §3 are minor:
- counts and wording (A1–A3, A5, A6, A11, A14);
- qualifying the "no implementation" sentence with the two copied inline expressions (A4);
- process statements about development runs and researcher actions (A7, A8, A10);
- one missing disclosure (A9);
- labelling HO-CONTROL's confirmation run as a second exposure (A12);
- the worker-test sandbox limitation (A13).

None of them changes a sealed verdict or a goal verdict. Goal 4 and the candidate-2 confirmation are still pending, and this sign-off makes no judgement about them.

## 7. What part 2 must check

1. **Completion.** Every item of `confirm_c2_1`, `trackc_c2_1` and `confirm_c2_2` finished or is labelled, including HO2-A, which was running here. Every attempt, retry, error and stop appears in the report.
2. **Freeze and sealed sets.** `freeze.py verify --candidate 2` passes after the chain, and there were no module writes during the chain (mtimes and session log). The sealed-set hashes are unchanged.
3. **Configs.** Each confirmation and direct run's config equals the frozen flags (direct runs: the worker flags), and seeds are as specified (42/43, HO-CONTROL 43/44).
4. **Calls and sampling.** Repeat checks 1–4 on every new call:
   - High planner and replanner effective requests, and fit budgets (prompt + `num_predict` ≤ ctx);
   - loopback only and digests;
   - one resident model at a time;
   - escalation only after a streak ≥ 2, or at the start of retries;
   - any `runtime_retry` must be an identical re-send after a recorded retryable failure.
5. **Leaks and scoring.** Run the leak search on all HO2-*/HO-R1/HO-CONTROL runs. Re-run the sealed evaluation of every new run from `final_files`, and confirm team-test files were never scored.
6. **Team-test gate.** Wherever it fires: only worker-created files are run, and the replanner prompt (stored on completion) carries the worker-written label.
7. **Track C.** Runs use development tasks only; matched settings per comparison cell; replays labelled as such and never pooled with fresh end-to-end runs; Qwen3.5 thinking controls verified on the wire.
8. **Report.**
   - The pending sections (goal 4, §6.2, §7, §9) and the Egyptian Arabic summary match the database.
   - The corrections A1–A14 are applied.
   - HO-CONTROL s43/s44 are reported as repeated exposure.
   - No sealed content of the six confirmation tasks appears in the report.
9. **Disclosures.** Re-check the researcher session log for any new exposure of hidden content from the confirmation tasks.

## Appendix A · Hashes and record paths

| Item | SHA-256 |
|---|---|
| `experiments/local_adaptive/FROZEN_CANDIDATE.json` (and its archived copy) | `0bb68c2ff38366f17bb7a16bf8005ab63e480c65ada96382df9fc7ca75904447` |
| `experiments/local_adaptive/FROZEN_CANDIDATE_2.json` | `16988286d666e10e536b494b22bb881e990ad9e9d6590ed6089df8c8e600e678` |
| `experiments/local_adaptive/fixtures_heldout.py` (raw) | `248bfac99705d8b1befc273c0dcdff5de59e88b4255a5ae829d239044961b87f` |
| `experiments/local_adaptive/fixtures_heldout2.py` (raw) | `2aed35e739dc44a8eeb70e5a2fce602773d66c2151a1b34e3841115c2d9cb05a` |
| `tests/test_local_adaptive_heldout.py` | `27a54a14c2806cd3b84648c8cbcb910ccb4f6c6f962f5da9c05a984401d4abe7` |
| `tests/test_local_adaptive_heldout2.py` | `eb8b2710d82b55da011e629757c7425f2067d3fe90d2a75e9e985a31a3f559ec` |
| `raw/exp8_dev_e2e_BILLING_high_q14b_ck2_r1/plan_0.md` (= plan SHA) | `5cbbcf167f783c3712aa5da54c9894e48db1c09ed33195ec41c6819ef529120d` |
| `raw/exp8_dev_e2e_BILLING_high_q14b_ck2_r1/summary.json` | `afb733a05ad6ae701a374b97ae325cf5929b776f7f040333b45d06ebeac278ad` |
| `raw/exp8_c2_adaptive_high_ho_r1_q14b_r1/plan_0.md` (= plan SHA) | `6b608f255bc0fcc04e2c6a3d2169c564ecfe724de475d08a6f8f4120b0316270` |
| `raw/exp8_c2_adaptive_high_ho_r1_q14b_r1/summary.json` | `1c135a0a1e9496ebbd2499be847a7edf5259221b69733e5e309f57f787d7e0e7` |
| `raw/track_a/A13_v3_high_DEV-BILLING_s42.json` | `27c667b5e4b5bfb11e599773e70ebef1dfd638a7db38bcc3b840f277319635d6` |
| `raw/check_bench/bench_medium_k4_s42/summary.json` | `a5607ebc2d58404fc9c55be1f9b8325966e7fcdbe35fac0a39c7d14e0c8f4741` |
| `raw/check_bench/recorded_medium_k2/summary.json` | `ef96ada99fffbeb4aa02e016238f3561dbc38e1c1ac316dac17204389167ad69` |

Installed digests (`/api/tags`, read 14:2x):
- `gpt-oss:20b` `f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe`;
- `qwen2.5-coder:14b` `9ec8897f747e246e970bc5cfdda85d22f1123dc2e3d34978a010a75968716849`;
- `qwen2.5-coder:7b` `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364`.

Evidence locations: `results/local_adaptive/exp8.db` (tables `runs`, `steps`, `model_calls`), `results/local_adaptive/raw/<run_id>/` (plans, `sessions/*.jsonl`, `summary.json`), `raw/track_a/`, `raw/check_bench/`, `raw/batches/` (chain logs and status files), `raw/frozen_sources/candidate1/`, sandbox workspaces `D:\projects\Ai\_hivo_exp8_sandbox\<run_id>\workspace`, the researcher session log `%USERPROFILE%\.copilot\session-state\465b6057-8baa-41af-bab1-b5d2f3f559fb\events.jsonl`, and the Ollama log `%LOCALAPPDATA%\Ollama\server.log`.

---

# Part 2 · Closure audit

**Auditor:** an independent agent that did not build, run or tune Experiment 8 and did not write Part 1.
**Cut-off:** 2026-12-22 02:10 +02:00. Everything that finished between Part 1's cut-off (2026-12-17 14:05) and this cut-off is judged. The report, the journal (J42–J65), the README and the TODO are judged as they stood at 02:20, because they describe only pre-cut-off evidence.
**Audit work:** 2026-12-22 02:20–03:15 +02:00. All access was read-only, while the `confirm_c3_2` chain was running.
**Verdict:** **SIGNED OFF WITH CORRECTIONS** (§P2.6). There are 0 critical, 2 major (B1, B2) and 9 minor findings (B3–B11). No finding changes a stored sealed result. B1 and B2 change how results must be described.

All times are local (+02:00) unless marked Z.

**Sealed-content rule.** HO3-A, HO3-B, HO3-C, HO3-CONTROL, HO-R1, HO-CONTROL, HO2-C and HO2-CONTROL are still confirmation tasks or were confirmation tasks. For them, this part reports only counts, hashes, record paths and verdicts. HO-A to HO-D, HO2-A and HO2-B are development tasks.

## P2.1 Scope

**In scope (finished by the cut-off)**
- The `confirm_c2_1` completions, runs #44–#54 (numbering as in Part 1 §5.1), including every resume:
  - HO2-A (still running at Part 1's cut-off), HO2-B, HO2-C and HO2-CONTROL with seed 42;
  - HO-CONTROL with seed 43;
  - the six direct 14B references.
- Placeholders:
  - #55–#60 (`confirm_c2_2`, `deferred_by_researcher`);
  - #61–#76 (the 16 run cells of `trackc_c2_1`, `superseded_before_start`);
  - #83 (`superseded_before_start`).
- The replan bench:
  - `raw/replan_bench/rb1_r5_s42`, `rb2_r3_ctx49k_s42` and `rb3_r5_ctx49k_s42` (6 records, 2 summaries);
  - the two bench calls that were stopped before writing a record;
  - the session tool `files/replan_bench.py` and the package command `replan-bench`.
- Candidate 3:
  - package changes J50–J60;
  - development runs #77–#82;
  - `FROZEN_CANDIDATE_3.json`;
  - the candidate-1 and candidate-2 archives.
- `confirm_c3_1`: runs #84–#91.
- The documents: `EXPERIMENT_8_REPORT.md` (all sections), journal J42–J65, the README's Exp 8 section and TODO gates 30–34.
- Part 1's corrections A1–A14.

**Out of scope (listed, not judged)**
- #92 `exp8_c3_adaptive_high_ho3_a_q14b_r2`: `running` since 02:08:55.
- The other `confirm_c3_2` items (HO3-B, HO3-C and HO3-CONTROL with seed 43): not started.
- `trackc_c3_1`: 25 items (11 runs, 5 plan replays, 9 Track A effort probes), not started.

**Report parts still pending** (listed only; their absence is not a finding): §1 goal 4, the §6.3 repeats, §7 (Track C), §9's expected success rate, the Egyptian Arabic summary, and the open items of TODO gates 33–34.

## P2.2 Method

1. **Documents.** I read the following:
   - the assignment, the report, journal J42–J65 (and the earlier entries they cite), the README's Exp 8 section, TODO gates 30–34 and Part 1;
   - the code behind each claim:
     - in `orchestrator.py`: `_chat`, `fit_output_budget`, `_resample_wanted`, `_team_test_files` and resume;
     - in `transport.py`: the ceiling and the effective request;
     - in `worker.py`: `_turn_cfg`;
     - `evaluator.py`, `replan_bench.py`, `freeze.py`, `batch.py`, `cli.py` (`replan-bench` and the preset) and `make_batches.py`;
     - the researcher's session tool `files/replan_bench.py`.
2. **Database.** I opened `results/local_adaptive/exp8.db` only as `file:…?mode=ro`.
   - At 02:2x it held 92 runs, 759 steps and 2,113 model calls.
   - In scope: 48 runs (#44–#91). 25 of them made model calls: 1,015 calls (24 planner/replanner, 991 worker), 149 session transcripts and 987 turns.
3. **Recomputation.** I made no model calls. Every recomputation used package functions:
   - **Calls:** for every in-scope call, the sent options and the role-config SHA, rebuilt from the run's stored config. Where they apply, I added the fitted budget, the resample seed or the escalated sampling. I also checked:
     - the fit formula;
     - prompt + budget ≤ context;
     - the cause of every resample and runtime retry.
   - **Prompts:**
     - 12 plan and 12 replan prompts, re-rendered (v3/r3) and compared with the recorded messages SHA;
     - all bench inputs, rebuilt with `replan_bench.bench_items` through a read-only store adapter.
   - **Configs and specs:**
     - configs rebuilt from the batch argv through the CLI parser;
     - every batch spec regenerated in memory from `make_batches.py`.
   - **Sealed evaluation:** for 24 runs, from `summary.final_files`, in fresh folders under `%TEMP%\exp8_audit_part2`. I also ran `validate_fixture` on the four HO3 tasks.
   - **Development checks:**
     - the t1 worker checks re-scored with `check_bench.score_checks`, with its sandbox redirected to the scratch folder;
     - the plan-reader regression (counts only);
     - `analysis.summarize_run` and `plan_metrics.plan_code_overlap` on the adaptive runs.
4. **Leak search.** From the hidden tests of all 14 sealed tasks (three sets) I took the strings that are absent from the task's public view and from the development fixtures:
   - 290 test-function names;
   - 41 hidden file names;
   - 175 literals of at least 12 characters;
   - 1,175 code lines of at least 30 characters.

   I searched for them in:
   - every plan, replan input (outcomes and evidence), worker first message, worker reply, host observation, final file and workspace of the 25 runs;
   - the bench records and every batch and chain log.

   For each match I located the first item that contains it.
5. **Session log.** I streamed `events.jsonl` (62,830 lines) and extracted:
   - the 2,016 main-agent events after 12:05Z on 12-17: tool arguments and results, assistant messages, notifications and compaction summaries. Sub-agent replies reach the researcher as tool results, so they are included;
   - the events of the HO3 author `a259eb91…`.

   I searched them for:
   - the strings above, plus 363 reference-solution lines;
   - reads of sealed files and package writes;
   - stops and database writes.
6. **Host logs (read-only).**
   - The Windows System log: restarts, the bugcheck and power events.
   - The Ollama app and upgrade logs (`%LOCALAPPDATA%\Ollama\app*.log`, `upgrade.log`). `server.log` has been empty since 12-19 10:12.
7. **Ollama.** I called only `GET /api/tags`, `/api/ps` and `/api/version`.
8. **Hygiene.**
   - Every command that imported repository code ran with `PYTHONNOUSERSITE` removed, `PYTHONPATH` set to the repository root and `PYTHONDONTWRITEBYTECODE=1`. No `__pycache__` was written.
   - I ran the test suite once. The evaluator and the scorer start their own pytest subprocesses; they ran one at a time, never alongside the suite.
   - The only repository file I wrote is this one. I wrote nothing into the live run's workspace, database rows or logs.
   - The shared sandbox root received only the test suite's own temporary folder, which is empty again.
   - The scratch folder was deleted at the end.

   **Caution:** my working transcript, which is not this file, contains fragments of sealed files. It should not be shown to the researcher.

## P2.3 Findings

| ID | Sev. | Finding | Evidence | Correction requested |
|---|---|---|---|---|
| B1 | **major** | **The runtime changed twice, and this was not disclosed.** Ollama updated itself at two app starts:<br>• 0.40.22 → 0.40.23 after the 12-18 00:25 restart (upgrade 00:27:19, new server 00:28:58);<br>• 0.40.23 → 0.40.24 after the 12-19 crash (upgrade 10:11:13, installed 10:12:44).<br>`/api/version` reports 0.40.24 now. 0.40.25 was downloaded on 12-20 at 00:22 and will install at the next app start. Runs record no runtime version, and the session log never mentions an upgrade. The report header says "Ollama 0.40.22" for every measured run.<br>Which runs ran on which version:<br>• 0.40.22: HO-R1, HO2-A, and HO2-B's plan and first six sessions;<br>• 0.40.23: HO2-B's last two sessions and its failing replan; HO2-C, HO2-CONTROL, HO-CONTROL s43, all six direct references, the whole replan bench, and dev HO2-B's plan;<br>• 0.40.24: everything later, including all of `confirm_c3_1`.<br>The weights are unchanged (same digests), so the local-only and genuine-High results stand. However, these comparisons now cross runtime versions:<br>• the adaptive-vs-direct pairs on HO-R1 and HO2-A;<br>• the bench vs the recorded replans;<br>• candidate 2 vs candidate 3. | `%LOCALAPPDATA%\Ollama\app-4.log`, `app-3.log`, `app-2.log`, `app.log`, `upgrade.log`; `GET /api/version`; report header | State the version by period (header, §6.2, §6.3, §8). Caveat the cross-version comparisons. Record `/api/version` in each run's config. Pin or check the version before the repeats and Track C continue. |
| B2 | **major** | **HO3-C, candidate 3's only adaptive pass, was a fix written by the planner and applied by one worker.** In `exp8_c3_adaptive_high_ho3_c_q14b_r1`:<br>• 5 of the 7 source lines the workers added are verbatim lines from fenced code blocks of the High plan (`plan_code_overlap`; lines of at least 12 characters, non-test files), and none of them occurs in the request;<br>• one session changed code (7 turns) and four changed nothing (`summarize_run`: 1 substantive session, `multi_worker_success` false).<br>The report does not say this: §6.3 counts it as "Adaptive (High → 14B team): 1 of 4 passed" and says the adaptive arm "scored higher on every task", and J63 is also silent. Yet prompt v3 says "Do not implement the solution", and the assignment excludes planner-written implementation from the combined-system claim.<br>The same pattern appears in development: dev HO2-A's replans carried 9 and 2 fenced blocks, and 14 of its 96 added lines are plan lines (J57 does not say so). The other in-scope adaptive runs copied no plan lines. HO2-C copied 0 of 4 lines, plus one 12-character inline expression. | `raw/exp8_c3_adaptive_high_ho3_c_q14b_r1/plan_0.md` (SHA `a898d51f…`), `summary.json`; `plan_metrics.plan_code_overlap`; `analysis.summarize_run` | Disclose this in §6.3, §8.5, J57 and J63. Describe HO3-C as a pass through planner-written code with one substantive session. Account for it in goal 4, for example by giving the comparison with and without it. |
| B3 | minor | §1 goal 1 says that "with the budget fitted to the context, every later call answered". This is incorrect:<br>• Of the 30 fitted High plan/replan calls recorded in runs, 4 did not answer: candidate 2's HO2-A replan 2 and HO2-B replan 1 (`length`); and in candidate 3, dev HO2-A replan 2 (empty) and HO3-A replan 2 (`length`). The last two were rescued by the resample.<br>• 3 of the 6 bench calls did not answer. | check 1 table; `model_calls`; bench records | Give the counts. |
| B4 | minor | §6.2 says "The only confirmation replan that answered, HO2-A round 1"; the §4 row J43–J48 says the same. This is incorrect: HO2-CONTROL's confirmation replan also answered (3,393 tokens; budget 28,773). J45 was right when it was written, and J46 updated the count, but the report was not updated. | `model_calls` `exp8_c2_adaptive_high_ho2_control_q14b_r1` `c00011` | "2 of the 4 confirmation replans answered". |
| B5 | minor | "All 8 High calls answered" (§6.3; also §8.1 "every High call answered", J63 "8 of 8" and TODO gate 33). In fact 9 High calls were made on HO3, and 8 answered. The ninth, HO3-A's replan 2 with seed 42, stopped at its 37,861-token budget; its resample answered. | `exp8_c3_adaptive_high_ho3_a_q14b_r1` `c00167`, `c00168` | "All 8 plan and replan steps answered (9 calls, one resample)". |
| B6 | minor | **The wall time of resumed runs is understated and measured inconsistently.** §6.2's Wall column and J45/J48 sum the stored step durations, which drops the time of the interrupted step:<br>• direct HO2-B is given as "4.7 h" (16,807 s). Its process times were 13,028 s + 14,344 s = 7.6 h, and the 2.9-hour repair session of the first attempt is missing. J48's "Total 16,807 s, including the first attempt" is therefore incorrect;<br>• adaptive HO2-B's "4.5 h" leaves out about 0.5 h;<br>• HO-CONTROL s43, by contrast, is given as process times (1.8 h + 0.7 h).<br>Time is a diagnostic here, and no ratio in the report uses these runs. | `summary.total_wall_s`; `steps`; `chain_confirm_c2_restart2.log`; `replan_bench_1.log` | Use one measure and say which. |
| B7 | minor | **Held-out bookkeeping wording.**<br>(a) §6.3, J60 and the `make_batches.py` comment say HO3 was authored "after candidate 2's confirmation". It was authored on 12-18 between 06:41 and 07:13, while the candidate-2 chain was running, as J46 says. Its independence is not affected.<br>(b) "Read through counts only" (§6.2, §6.3, J60): the journal also used plan headings and role descriptions of confirmation runs (J46, J62, J63). These are not hidden content.<br>(c) Candidate 3's worker ceiling was informed by HO-CONTROL s43's call timings (J46, J48). HO-CONTROL does not confirm candidate 3, but it should be listed among the tasks that informed a change.<br>(d) A10's database fix was written at 14:59:30 on 12-17, while HO2-A's confirmation run was executing. It touched a different row and had no effect, but §6.2's list of researcher actions omits it.<br>(e) The direct HO2-B reference finished (resume 13:49–17:48) after HO2-B had become a development task (J47, about 13:11). J47's "run and recorded before this decision" does not hold for that one run. | sub-agent events `a259eb91…` (04:41–05:13Z on 12-18); main-agent event 12:59:30Z on 12-17; `runs.config_json` of `exp8_dev_c2b_A_q14b_r1` | Fix the wording. |
| B8 | minor | **Development exposures not disclosed one by one.** J56 discloses one print: 4 HO2-B hidden test names with 3 assertion lines on 12-19 at 18:55. The session log shows more:<br>• HO2-B hidden test names printed three more times on 12-20 (5, 13 and 5 names, at 03:20, 05:34 and 10:45; these were the w4, w3 and t1 replay results);<br>• one HO2-A hidden test name with its assertion text on 12-20 at 03:10 (the "remaining miss" of J57).<br>Both tasks have been development tasks since J47, so no confirmation is affected. | `events.jsonl` (main-agent tool results) | Add one disclosure line in J56/J57. |
| B9 | minor | **Stale or inaccurate numbers:**<br>• The header's "15 runs" (package edits during a development run) is now 17: dev HO2-B was resumed on edited code (J55), and t1 was added to `worker.py`/`cli.py` during the w3 replay on 12-20 at 03:21–03:22, which was not disclosed.<br>• §8.6 says "up to 37 minutes per worker turn". The longest in scope took 2,598 s (43 min), on HO3-B; only candidate 3's higher ceiling allows that.<br>• J50 and `replan_bench_2.log` say the bench was "restarted 15 minutes in". The call started at 21:06:15 and was stopped at 21:11:02, about 5 minutes in.<br>• J57 says team tests went "15/19 → 18/19". Those are public plus team tests; the team tests alone went 10/14 → 13/14.<br>• The README's candidate-3 comment says "0.5-15 h … High plans take 10-40 min". Candidate 3 took 0.4–22 h, with 16–62-minute plans (§9).<br>• TODO gate 31 says "276 passing tests" and "two sealed sets"; there are 320 tests and three sets.<br>• TODO gate 34 says "All 22 stored sealed evaluations were reproduced". 21 were identical; the `invalid_tooling` run's stored result differs and is not counted (Part 1, check 6). | as listed | Update. |
| B10 | minor | **Part 1 corrections: three journal pointers are missing.** All 14 corrections are applied in the report or the database. J42 promises `[Correction J42/…]` pointers in the journal, but three are missing:<br>• A4 at J28 ("no planner-written implementation");<br>• A5 at J38 (the different trajectory attributed to `num_predict`);<br>• A9 at J30/J32. | `EXPERIMENT_8_JOURNAL.md` | Add them. |
| B11 | minor | **Replan-bench tooling.**<br>• The package command `replan-bench` (J54) does not enforce the rule in its docstring that no other Exp 8 process may run. The session tool used for J49–J53 did enforce it. Without the guard, the command's `ModelSwitcher` would unload a running run's Hivo-owned model.<br>• Bench records store no model digest, so the weights are inferred from the unchanged installed digest, not recorded.<br>No recorded bench call is affected. | `cli.cmd_replan_bench`; `replan_bench.py`; `files/replan_bench.py` (`other_experiment_processes`) | Add the guard and record the digest. |

## P2.4 Per-check verdicts

### Check 1 · Genuine High — **VERIFIED**

All 24 in-scope planner-model calls (12 plans, 12 replans, 2 of them resamples) have these values in the recorded request:
- `model` `gpt-oss:20b`, `think` `"high"`, URL `http://127.0.0.1:11434/api/chat`;
- `num_gpu` 10, `use_mmap` true, temperature 1.0;
- seed 42, except 43 for HO-CONTROL s43 and 1042 for the two resamples;
- `num_ctx` 32,768 (candidate 2) or 49,152 (candidate 3);
- `num_predict` equal to the fitted budget.

For every call, the role-config SHA rebuilt from the stored config equals the recorded one. That config includes the 60,000 s planner ceiling of candidate 3.

**Resamples:** there are 2, and both meet the rules:
- Each follows a first sample with the identical messages SHA. That sample ended at `length` (HO3-A replan 2, 37,861 = budget) or at `stop` with no visible text (dev HO2-A replan 2, 224 tokens).
- In both, `attempt` is 1, which equals `planner_resamples`, and the seed is the configured seed + 1,000.
- Nothing else in the request changed.
- No candidate-3 plan or replan that ended at `length` or empty went without its resample.

| Run · step | ctx | budget | prompt tok | output tok | outcome | wall s |
|---|---|---|---|---|---|---|
| c2 HO2-A plan:0 | 32,768 | 30,474 | 1,389 | 6,503 | stop | 564 |
| c2 HO2-A replan:1 | 32,768 | 26,314 | 4,572 | 26,090 | stop | 6,170 |
| c2 HO2-A replan:2 | 32,768 | 22,745 | 7,372 | 22,745 | **length**, 0 visible | 5,572 |
| c2 HO2-B plan:0 | 32,768 | 30,370 | 1,381 | 18,763 | stop | 2,558 |
| c2 HO2-B replan:1 | 32,768 | 20,976 | 8,317 | 20,976 | **length**, 0 visible | 5,365 |
| c2 HO2-C plan:0 | 32,768 | 30,720 | 815 | 6,196 | stop | 547 |
| c2 HO2-CONTROL plan:0 | 32,768 | 30,720 | 651 | 5,513 | stop | 489 |
| c2 HO2-CONTROL replan:1 | 32,768 | 28,773 | 2,690 | 3,393 | stop | 332 |
| c2 HO-CONTROL s43 plan:0 | 32,768 | 30,720 | 646 | 8,647 | stop | 838 |
| dev c3 HO2-B plan:0 | 49,152 | 45,056 | 1,381 | 10,837 | stop | 3,746 |
| dev c3 HO2-A plan:0 | 49,152 | 45,056 | 1,389 | 9,266 | stop | 951 |
| dev c3 HO2-A replan:1 | 49,152 | 43,031 | 4,208 | 13,779 | stop | 2,019 |
| dev c3 HO2-A replan:2 | 49,152 | 40,067 | 6,821 | 224 | **stop, 0 visible** | 44 |
| dev c3 HO2-A replan:2 (resample, seed 1042) | 49,152 | 40,067 | 6,821 | 7,655 | stop | 961 |
| dev c3 + t1 HO2-B plan:0 | 49,152 | 45,056 | 1,381 | 16,891 | stop | 2,070 |
| HO3-A plan:0 | 49,152 | 45,056 | 1,428 | 9,396 | stop | 934 |
| HO3-A replan:1 | 49,152 | 38,044 | 7,964 | 20,673 | stop | 4,900 |
| HO3-A replan:2 | 49,152 | 37,861 | 8,573 | 37,861 | **length**, 0 visible | 12,322 |
| HO3-A replan:2 (resample, seed 1042) | 49,152 | 37,861 | 8,573 | 37,375 | stop | 12,337 |
| HO3-B plan:0 | 49,152 | 45,056 | 1,393 | 10,204 | stop | 1,068 |
| HO3-B replan:1 | 49,152 | 40,810 | 5,969 | 15,549 | stop | 2,660 |
| HO3-B replan:2 | 49,152 | 43,020 | 4,240 | 17,426 | stop | 2,783 |
| HO3-C plan:0 | 49,152 | 45,056 | 996 | 9,628 | stop | 936 |
| HO3-CONTROL plan:0 | 49,152 | 45,056 | 685 | 11,944 | stop | 1,225 |

**Bench:** the 6 bench records have the same values: `gpt-oss:20b`, `think` `"high"`, T 1.0, seed 42, `num_gpu` 10 with mmap, and a fitted `num_predict`, with a context of 32,768 (rb1) or 49,152 (rb2, rb3). Table in check 10.

### Check 2 · Output budget — **VERIFIED**

- **Budgets:** in all 24 planner-model calls, the sent `num_predict` = `output_budget.num_predict` = `min(configured, max(1024, ctx − estimated prompt − 384))`, and the `capped` flag is consistent with it.
- **Room:** prompt tokens + `num_predict` ≤ `num_ctx` in every call. The largest sums are 31,863 of 32,768 (candidate 2) and 47,260 of 49,152 (candidate 3).
- **`role_config_matches`:** true in all 1,015 in-scope calls. Each call's recomputed role-config SHA equals the run's configured role, apart from exactly one documented difference: the fitted `num_predict`, the resample seed, or the escalated temperature/top_p.

### Check 3 · Zero hosted inference — **VERIFIED**

- **Recorded calls:** all 1,015 database calls and all 6 bench records target `http://127.0.0.1:11434/api/chat`.
- **Models:** only `gpt-oss:20b` (24 calls) and `qwen2.5-coder:14b` (991). Both are local tags, and `/api/tags` lists no remote host for them.
- **Bench transport:** the bench tool imports the package's `transport.stream_chat` and `ModelSwitcher`, so the bench used the same transport.

The runtime-version change (B1) concerns which local runtime served the calls, not where they were served.

### Check 4 · Workers, residency, sampling, ceilings — **VERIFIED** (B1, B11)

- **Digests.** Every in-scope call records the installed digest (`gpt-oss:20b` `f38aa0c5…`, `qwen2.5-coder:14b` `9ec8897f…`), the same as `/api/tags` today and as Part 1 read. Bench records carry no digest (B11).
- **Worker options.** All 991 worker calls equal the configured worker request (T 0.2, top_p 0.9, ctx 16,384, predict 4,096, no `think`) or its escalated form (T 0.7, top_p 1.0), which carries `sampling_escalation`.
- **Escalation.** There are 483 escalated calls: 481 escalated transcript turns plus 2 runtime re-sends of escalated turns.
  - 243 of the turns are in first attempts, each after a recorded no-progress streak of at least 2.
  - 238 are in retry sessions, which by design start escalated.
  - There are 0 violations. The one apparent violation is an artefact: a `stalled` record without a streak value, in the resumed direct HO2-B session; the real preceding streak is 5.
  - No worker-level connection retry occurred.
- **Runtime retries.** There are 4: in c2 HO2-A, dev HO2-A and HO3-A (each after CUDA out of memory) and in HO3-B (runner stopped). Each re-sends the same messages SHA and options after a recorded retryable HTTP 500, as J43, J57, J61, J62 and J65 state.
- **Ceilings.**
  - Every candidate-3 role config carries `hard_ceiling_s` 9,000 (worker) and 60,000 (planner), confirmed through the recorded role-config SHA. The transport uses that field (`derive_ceiling_s`).
  - Candidate 2 has none, so its ceiling is derived: 2,348 s. Its 3 `ceiling` stops came at 2,348–2,350 s.
  - Under candidate 3, two HO3-B worker calls ran 2,598 s and 2,545 s and completed normally.
- **Residency.**
  - 64 in-scope switch events: each `ok`, with exactly the target model resident afterwards and no foreign wait.
  - 12,101 `/api/ps` samples taken during calls show no second model. 6 samples show no model at all; they were taken right after the three out-of-memory runner crashes, before the reload.
- **No overlap.** I checked 1,084 call intervals since 12-17 (the database plus the bench). There are 0 overlaps between different runs or between a run and the bench, and no database call falls inside the bench window (12-18 17:48 to 12-19 08:02). The two stopped bench calls (about 21:04–21:05 and 21:06–21:11 on 12-18) also fall inside that window.

### Check 5 · Combined claims of the sealed passes — **VERIFIED for HO2-C and HO2-CONTROL; HO3-C is mis-described (B2)**

The report counts three adaptive sealed passes in this period. The direct passes (HO2-C, HO2-CONTROL, HO-CONTROL) have no plan and so make no combined claim; their sealed results are in check 6.

| | `exp8_c2_adaptive_high_ho2_c_q14b_r1` | `exp8_c2_adaptive_high_ho2_control_q14b_r1` | `exp8_c3_adaptive_high_ho3_c_q14b_r1` |
|---|---|---|---|
| Fresh High call in the run | yes: `c00001`, 547 s live stream, 3,435 reasoning chunks. It is the plan step re-run after the J45 stop; the stopped call left no record. `replay_plan_sha256` is null. | yes: plan 489 s, replan 332 s; not a replay | yes: 936 s, 7,513 reasoning chunks; not a replay |
| Prompt | exactly v3 | exactly v3; replan exactly r3 | exactly v3 |
| Generated = dispatched plan SHA | `4ffb58db…` = dispatched = `plan_0.md` | `2a9505ee…` and `5eca7f69…` = dispatched = `plan_0.md`, `plan_1.md` | `a898d51f…` = dispatched = `plan_0.md` |
| Sessions ↔ assignments | 4 ↔ 4; headings match; briefs original | 3 ↔ 3 and 2 ↔ 2; same | 5 ↔ 5; same |
| Substantive surviving work | 2 planner-assigned owners (`multi_worker_success` true) | 1 implementer, plus test-only work; the report claims no more for this control | **1 session**; 4 idle (B2) |
| Planner-written code | 0 of 4 added lines copied; one 12-character inline expression | 0 of 8 | **5 of 7 added lines copied from fenced plan code** (B2) |
| Researcher action during the run | the J45 stop and resume, disclosed | none. The HO3 author agent ran its own fixture tests on the same host from 06:41 to 07:13, with no interaction with the run. | none |
| Sealed (stored = recomputed) | public 2/2, hidden 12/12, pass | 3/3, 10/10, pass | 2/2, 14/14, pass |

HO2-CONTROL's round 1 changed only the team's test file. So the module that passed is the one from round 0, as J46 states.

### Check 6 · Fair scoring and no leakage — **VERIFIED**

**Leak search**
- **Hidden names:** 0 hidden-test function names and 0 hidden file names occur anywhere in scope.
- **Lines and literals that coincide with hidden-test content.** In every case the string first appears in a model output (a plan or a worker reply), never first in a host input. None comes from another task's sealed set.

| Run | Matches |
|---|---|
| c2 HO2-B | 9 |
| HO2-C | 3 |
| HO-CONTROL s43 | 2 |
| HO2-CONTROL | 1 |
| direct HO-R1 | 1 |
| direct HO2-B | 1 |
| dev c3 HO2-A | 7 |
| t1 replay | 6 |
| dev c3 + t1 HO2-B | 8 |
| HO3-A | 2 |
| HO3-B | 2 |
| HO3-CONTROL | 1 |
| bench rb2 HO2-B plan | 2 |

- **Logs:** batch and chain logs contain 0 matches.
- **Sandbox escape:** 0 worker replies or final files mention fixture paths, the sandbox root, the repository path, parent traversal, directory listings or absolute paths (A13 still holds).

**Sealed evaluation, recomputed for 24 runs**
- **Stored results:** all 23 stored evaluations are identical in verdict, public and hidden counts, failing-test ids and the protected flag.
- **HO-CONTROL s43:** it ended in `error` and has no stored evaluation. Its final files, recomputed, give public 3/3 and hidden 11/11. Not scoring it follows the protocol; the result is information only.
- **Files and targets:**
  - in all 24 runs the stored `final_files` equal the sandbox workspace;
  - in all 23 stored evaluations the targets are the fixture's public tests and its sorted hidden tests;
  - protected files are intact in every final file set;
  - 0 of the 148 session steps ended with a protected violation.
- **Worker tests:** all 8 runs with worker-created tests list them as "present but not run".

**Team-test gate**
- The integration gate ran 35 team-test targets. None is a baseline, protected, hidden or plan-check file.
- All 12 replans that followed a team-test integration carry the "written by workers … can itself be wrong" label.

**HO3 fixtures**
- `validate_fixture` reproduces J46's metadata for all four tasks:
  - files 7, 6, 4, 2; public tests 5, 4, 2, 3; hidden tests 28, 26, 14, 11;
  - the references pass everything;
  - the baselines fail 28/28, 26/26, 7/14 and 8/11 hidden tests.

### Check 7 · Held-out validity — **VERIFIED** (wording points in B7)

1. **Candidate 3's flags and code.**
   - All 8 `confirm_c3_1` configs (settings, planner, worker) equal configs rebuilt from the chain's argv through the CLI parser.
   - Each argv contains `freeze.CANDIDATE_FLAGS["3"]` exactly: the worker block contiguously, the planner options with equal values, seed 42, and no planner flags for the direct runs.
   - Every batch spec in scope (`confirm_c2_1`, `confirm_c2_2`, `trackc_c2_1`, `dev_c3_1`–`dev_c3_4`, `confirm_c3_1`, `confirm_c3_2`, `trackc_c3_1`), regenerated from `make_batches.py`, equals the stored JSON.
   - `freeze.py verify --candidate 3` → `{"ok": true, "changed_files": [], "changed": []}`.
   - `FROZEN_CANDIDATE_3.json` has raw SHA-256 `3d9a51a4…44702` (J60) and was written at 14:55:36. The newest module is `freeze.py` at 14:52:20.
   - After the record was written, the session log shows no package write except the generation of the three specs at 14:55:57. The chain started at 14:56:10.
2. **Candidate 2.**
   - The `confirm_c2_1` configs equal rebuilt configs. The only difference is `planner_resamples`, a key added later whose default 0 reproduces candidate 2.
   - No package write occurred between the candidate-2 freeze and the end of the last candidate-2 run (17:48 on 12-18). The first edit came at 21:16 on 12-18, as J65 states.
   - `verify-archive --candidate 1` and `--candidate 2` → ok. The candidate-2 archive (24 modules, copied 12-18 21:15:03; module times ≤ 12-17 04:11) was taken after `verify --candidate 2` returned ok.
3. **Sealed hashes.** The HO3 files are `0e008e39…` (fixtures) and `c95b8cb5…` (tests), as in the brief. The other sets are unchanged (Appendix B).
4. **The researcher never read HO3 content.**
   - The author agent `a259eb91…` worked only in `files\heldout3_staging` (12-18 06:41–07:13). It excluded `fixtures_heldout.py` and `fixtures_heldout2.py` from its listing and its copy.
   - The researcher's only operations on HO3 were:
     - `Copy-Item` of the two exact paths plus `Get-FileHash` (21:18:25, both hashes true);
     - `Remove-Item -Recurse` of the staging folder (21:18:38, "staging removed: True");
     - pytest runs that print counts;
     - the freeze write;
     - the J65 path-only log scan.
   - No `view`, `grep` or content-printing command touched an HO3 file or the staging folder.
   - No HO3 hidden string occurs in any main-agent event or sub-agent reply. The only HO3 match is a generic code line in a 12-18 04:47 grep of `cli.py`, made before HO3 existed; that line also occurs in `cli.py` and `track_a.py`.
5. **Candidate 3 was confirmed only on HO3.** `confirm_c3_1` and `confirm_c3_2` contain only HO3 tasks.
6. **Tasks moved before they informed changes.**
   - HO2-A and HO2-B became development tasks in J47 (12-18 about 13:11). The first bench call on their contexts started at 21:06 and the first package edit came at 21:16.
   - Before J47, the only access to their replan inputs was the bench dry-run at 13:06, which prints metadata only.
   - HO-A to HO-D were already development tasks.
   - HO-CONTROL s43's call timings informed the worker ceiling (B7c).

### Check 8 · Per-attempt outcomes and arithmetic — **VERIFIED**, with incorrect statements B3–B6 and B9

- **Table.** The per-attempt table is §P2.5. Runs #1–#43 were re-read and their statuses are unchanged from Part 1 §5.1. #38 now carries the corrected reason (A10).
- **Numbers that match the records or my recomputation:**
  - every cell of the §6.2 and §6.3 tables: statuses, plan and replan tokens, minutes, assignments, sessions (changed, stagnated), integration rounds, sealed counts, wall times (except B6) and runtime failures;
  - the §6.2 reading:
    - 3/5 and 3/6;
    - 1/3 against 0/3 on decomposable tasks;
    - 58/80 for each arm, with +2, +5 and +7;
    - 9× and 13×;
  - the §6.3 reading:
    - 1/4 against 0/4;
    - 62/79 against 52/79, with +2, +5, +1 and +2;
    - 486 spare tokens;
    - 4.5×–74× (79,166/12,386; 31,282/423; 1,570/350; 1,461/125);
    - 98/134 against 91/134;
  - the new §4 rows, including t1's 24 % and 44 %, which I re-scored: 8 of 33 and 15 of 34 cases, with 4 of 4 and 3 of 4 files containing a wrong case;
  - §8.1–§8.6: 10 of 10 first plans, up to 18,763 tokens; 3 of 5 replans; compression 0.22–0.27; 2 of 3 at 49k; 39,129; 23/27 against 14/27; 34 plans with 2 parse changes (re-run); 4.3 h;
  - §9: 16–62 min; 3.4 h + 3.4 h; 0.4–22 h; 23/28;
  - TODO gates 33–34 (apart from B5 and B9);
  - every count and time in J43–J64 that I compared, including the J49 table and J65's corrections.
- **HO3-B's gate.** Both team tests that held HO3-B's gate closed (one unit test, one integration test) also fail on the reference solution. This supports J62's reading that the failing tests were wrong; there were two of them, not one.

### Check 9 · Researcher disclosures — **VERIFIED**, development omissions in B8

- **J42 is true.**
  - The grep at 14:58:52 on 12-17 printed exactly two lines from `fixtures_heldout.py`.
  - Both are the same public baseline signature of one first-set task; the line also appears in that task's reference. It is not hidden-test content.
  - After that grep, there was no package search without a glob that excludes the sealed files.
- **J56 is true.** It printed 4 HO2-B hidden test names, 3 assertion lines and 1 literal (12-19 18:55); HO2-B is a development task.
- **No exposure of confirmation-task hidden content.** After the Part 1 cut-off, no main-agent event and no sub-agent reply contains a hidden-test name, hidden file name, distinctive literal, hidden code line or distinctive reference line of HO3-A–HO3-CONTROL, HO-R1, HO-CONTROL, HO2-C or HO2-CONTROL. The single HO3 match is the generic line described in check 7.4.
- **The HO3 author's own events contain no earlier-set content:**
  - one test name that also occurs in non-sealed repository files the author had viewed;
  - one code line that the author wrote itself.
- **Not verifiable:** anything outside this session log.

### Check 10 · Replan bench — **VERIFIED** (B9, B11)

| Label | Context (development) | Prompt | ctx | Budget (recomputed) | Outcome | Output tok | Wall s | Reasoning chars · compression · repeated |
|---|---|---|---|---|---|---|---|---|
| `rb1_r5_s42` | HO-B (candidate 1) replan 1 | r5 | 32,768 | 24,593 | length, no answer | 24,593 | 11,749 | 110,220 · 0.22 · 3.1 % |
| `rb2_r3_ctx49k_s42` | HO2-B replan 1 | r3 | 49,152 | 37,360 | **answered** | 25,874 | 8,856 | 106,734 · 0.23 · 7.8 % |
| `rb2_r3_ctx49k_s42` | HO2-A replan 2 | r3 | 49,152 | 39,129 | length, no answer | 39,129 | 15,551 | 164,049 · 0.24 · 13.8 % |
| `rb2_r3_ctx49k_s42` | HO-B (candidate 1) replan 1 | r3 | 49,152 | 41,047 | **answered** | 10,057 | 2,263 | 35,292 · 0.30 · 0.6 % |
| `rb3_r5_ctx49k_s42` | HO2-A replan 2 | r5 | 49,152 | 39,059 | stop, empty | 17,477 | 5,610 | 71,491 · 0.25 · 9.6 % |
| `rb3_r5_ctx49k_s42` | HO-B (candidate 1) replan 1 | r5 | 49,152 | 40,977 | **answered** | 19,966 | 6,688 | 80,317 · 0.25 · 8.1 % |

- **Tasks.** Only development tasks: HO-B, HO2-A and HO2-B, the latter two benched after J47. The tool's `BENCH_TASKS` refuses any other task.
- **Inputs.** All six inputs rebuild exactly, and the dry-run claim covers all 6 contexts:
  - r3 renders to the recorded call's messages SHA;
  - the record's own version (r5 or r3) renders to the record's messages SHA;
  - the fitted budgets, options and role-config SHA are recomputed equal;
  - the J47 dry-run claim also holds for the three contexts that were never benched (candidate 1 HO-D, `c2_D`, HO2-A replan 1): the r3 SHA matches, and the fitted budgets 24,728 and 26,314 are reproduced.
- **Outcomes.** They match J49–J53, including 2 of 3 answers at 49k with r3 and 1 of 2 with r5. The candidate-1 and `c2_D` rows of the J49 table match `model_calls`.
- **r5 text.**
  - `planner.REPLAN_PROMPTS["r5"]` has SHA-256 `ab3c484c68c0…` and is identical to the session tool's construction of r5.
  - The package renderer reproduces both stored r5 records.
  - Both r5 records of HO-B (rb1 and rb3) have the same messages SHA, so the tool's later edit (12-18 21:10) did not change r5.
- **Concurrency.** None (check 4). The tool refused calls while any `experiments.local_adaptive` process was alive.
- **Stopped calls, both disclosed.**
  - Round 1's remaining conditions were stopped at 21:05:29, about 1 minute into the HO-D r5 call, which left no record.
  - Round 2 was stopped at 21:11:02, about 5 minutes after its 21:06:15 start, not 15 minutes (B9). It was relaunched at 21:11:36 with `--hard-ceiling 60000`.

### Check 11 · Interruptions and resumes — **VERIFIED** (B6)

| Event | Primary evidence | Run affected | Resume |
|---|---|---|---|
| J44 user restart | System 1074 at 00:25:12 on 12-18 (StartMenuExperienceHost, user A-plus, "Other (Unplanned)"); boot 00:25:39 | c2 HO2-B in session 5 | 04:37:25: 11 finished steps reused; session 5 re-run from its transcript; one evaluation |
| J45 deliberate stop | `stop_powershell exp8_chain_restart1` at 06:36:52 | c2 HO2-C, about 1.4 min into the plan call (no record) | 06:37:16: workspace and switch reused; plan re-ran from scratch (06:37:17–06:46:24) |
| J46/J48 worker ceiling | `c00015` 2,348 s and `c00016` 2,349 s, same messages SHA | HO-CONTROL s43 | 13:10: 8 steps reused; same turn re-sent; `error` again; not scored |
| J48 worker ceiling | `c00018` 2,350 s | direct HO2-B | 13:49: 7 steps reused; repair session re-run from transcript; completed |
| J55 blue screen | WER 1001 bugcheck 0xD1 (0x8, 0x2, 0x0, 0xfffff80302c7aca8), Kernel-Power 41 (BugcheckCode 209), 6008 at 09:13:33 on 12-19 | dev c3 HO2-B in its first worker session | 17:02:18: plan reused; session re-run from transcript |

- **No double counting.** Every resumed step is marked `resumed_from_transcript`, and each run has exactly one evaluation, so no outcome is counted twice.
- **Disclosure.** The report discloses each event (§6.2, the §4 development table, §8.6).
- **Host events not in the journal:**
  - Modern Standby from 08:13:37 to 11:42:48 on 12-18 (idle timeout, display off, no deep-idle residency), and a 1-second AC drop at 08:13:30. Runs kept progressing: the worker median was 2.17 tok/s inside the window and 1.95 outside.
  - The two Ollama upgrades (B1).

### Check 12 · Tests — **VERIFIED**

`python -m pytest -q -p no:cacheprovider tests/test_local_adaptive_fixtures.py tests/test_local_adaptive_worker.py tests/test_local_adaptive_orchestration.py tests/test_local_adaptive_evaluation.py tests/test_local_adaptive_ownership.py tests/test_local_adaptive_heldout.py tests/test_local_adaptive_heldout2.py tests/test_local_adaptive_heldout3.py`

- **Result:** **320 passed in 195.70 s**, exit 0, at 02:22:53–02:26:10. It ran once, as a single process.
- **Count:** it matches J60's 320.
- **No live model:** the tests use fake chat and switcher objects and temporary stores.

### Check 13 · Part-1 corrections — **VERIFIED**, with gaps B3, B9 and B10

| Item | Status |
|---|---|
| A1 | applied (§1: 11/11, 24/27, the three cap failures named); the clause added at the same place is now wrong (B3) |
| A2, A3, A6, A12, A13, A14 | applied (A3 also at J27; A13 in §8.7, and no escape found in Part 2's material; A14 at J0) |
| A4, A5, A9 | applied in the report (§5, §8.1, §6.1) and J42; the promised journal pointers at J28, J38 and J30/J32 are missing (B10) |
| A7 | applied; the count is now 17 runs (B9) |
| A8 | applied (pointer at J10; J42) |
| A10 | applied: the reason was replaced and a `reason_correction` record added at 14:59:31 on 12-17 (written while HO2-A was running, B7d) |
| A11 | applied (pointers at J39, J40, J41) |

All nine items of Part 1 §7 are covered above. Track C has not run.

## P2.5 Per-attempt table

Runs #1–#43 are unchanged from Part 1 §5.1. Columns:
- Integration: public passed/collected per round, with team tests where they ran.
- Sealed: public · hidden · verdict.

All stored sealed results were reproduced by the auditor.

| # | Run | Task | Arm · candidate | Status | First plan | Replans | Sessions | Integration | Sealed | Local time |
|---|---|---|---|---|---|---|---|---|---|---|
| 44 | `exp8_c2_adaptive_high_ho2_a_q14b_r1` | HO2-A | adaptive · c2 | planner_failed | stop 6,503 | r1 stop 26,090; r2 length 22,745 | 14 | r0 4/5 team 6/10; r1 5/5 team 6/10 | 5/5 · 23/28 · fail | 12-17 06:44→21:22 |
| 45 | `exp8_c2_adaptive_high_ho2_b_q14b_r1` | HO2-B | adaptive · c2 | planner_failed (resumed, J44) | stop 18,763 | r1 length 20,976 | 8 | r0 2/5 team 9/20 | 2/5 · 10/27 · fail | 12-17 21:22→12-18 06:35 |
| 46 | `exp8_c2_adaptive_high_ho2_c_q14b_r1` | HO2-C | adaptive · c2 | completed (resumed, J45) | stop 6,196 | – | 4 | r0 2/2 team 10/10 | 2/2 · 12/12 · **pass** | 12-18 06:35→06:55 |
| 47 | `exp8_c2_adaptive_high_ho2_control_q14b_r1` | HO2-CONTROL | adaptive · c2 | completed | stop 5,513 | r1 stop 3,393 | 5 | r0 3/3 team 4/6; r1 3/3 team 6/6 | 3/3 · 10/10 · **pass** | 06:55→07:15 |
| 48 | `exp8_c2_adaptive_high_ho_control_q14b_r1` | HO-CONTROL s43 | adaptive · c2 | error (worker ceiling ×2; resumed once) | stop 8,647 | – | 4 | – | none (recomputed from final files: 3/3 · 11/11; not scored) | 07:15→09:05; 13:10→13:49 |
| 49 | `exp8_c2_direct_ho_r1_q14b_r1` | HO-R1 | direct · c2 | completed | – | – | 1 | r0 4/4 | 4/4 · 23/25 · fail | 09:05→09:10 |
| 50 | `exp8_c2_direct_ho2_a_q14b_r1` | HO2-A | direct · c2 | completed | – | – | 1 | r0 5/5 | 5/5 · 18/28 · fail | 09:10→09:26 |
| 51 | `exp8_c2_direct_ho2_b_q14b_r1` | HO2-B | direct · c2 | completed (resumed, J48) | – | generic repair ×2 | 5 | r0 2/5; r1 3/5; r2 3/5 | 3/5 · 17/27 · fail | 09:26→13:03; 13:49→17:48 |
| 52 | `exp8_c2_direct_ho2_c_q14b_r1` | HO2-C | direct · c2 | completed | – | – | 1 | r0 2/2 | 2/2 · 12/12 · **pass** | 13:03→13:05 |
| 53 | `exp8_c2_direct_ho2_control_q14b_r1` | HO2-CONTROL | direct · c2 | completed | – | – | 1 | r0 3/3 | 3/3 · 10/10 · **pass** | 13:05→13:07 |
| 54 | `exp8_c2_direct_ho_control_q14b_r1` | HO-CONTROL | direct · c2 | completed | – | – | 1 | r0 3/3 | 3/3 · 11/11 · **pass** | 13:07→13:09 |
| 55–60 | `exp8_c2_adaptive_high_{ho_r1,ho2_a,ho2_b,ho2_c,ho2_control,ho_control}_q14b_r2` | repeats | adaptive · c2 | deferred_by_researcher (reason stored; 0 steps) | – | – | 0 | – | none | not run |
| 61–76 | `exp8_tc_*` (16 run cells of `trackc_c2_1`) | DEV-* | Track C · c2 | superseded_before_start (reason stored; 0 steps) | – | – | 0 | – | none | not run |
| 77 | `exp8_dev_c3_ho2_b_q14b_r1` | HO2-B (dev) | adaptive · c3 flags | completed (resumed, J55) | stop 10,837 | – | 6 | r0 5/5 | 5/5 · 23/27 · fail | 12-19 08:02→09:13; 17:02→18:54 |
| 78 | `exp8_dev_c3_ho2_a_q14b_r1` | HO2-A (dev) | adaptive · c3 flags | completed | stop 9,266 | r1 stop 13,779; r2 empty 224 → resample stop 7,655 | 20 | r0 5/5 team 10/14; r1 5/5 team 13/14; r2 5/5 team 13/14 | 5/5 · 27/28 · fail | 12-19 18:54→12-20 03:09 |
| 79 | `exp8_dev_c3_replay_ho2_b_w4_r1` | HO2-B (dev) | replay · w4 | completed | replay | – | 5 | r0 5/5 | 5/5 · 22/27 · fail | 03:09→03:19 |
| 80 | `exp8_dev_c3_replay_ho2_b_w3_r1` | HO2-B (dev) | replay · w3 | completed | replay | – | 6 | r0 3/5 | 3/5 · 14/27 · fail | 03:19→05:33 |
| 81 | `exp8_dev_c3_replay_ho2_b_t1_r1` | HO2-B (dev) | replay · w3 + t1 | completed | replay | – | 6 | r0 4/5 team 31/34 | 4/5 · 22/27 · fail | 05:33→10:45 |
| 82 | `exp8_dev_c3t1_ho2_b_q14b_r1` | HO2-B (dev) | adaptive · c3 + t1 | stopped_by_researcher (J60) | stop 16,891 | – | 8 (round 0; stopped during the 5th owner) | – | none | 10:47→14:51 |
| 83 | `exp8_dev_c3t1_dev_billing_q14b_r1` | DEV-BILLING | adaptive · c3 + t1 | superseded_before_start | – | – | 0 | – | none | not run |
| 84 | `exp8_c3_adaptive_high_ho3_a_q14b_r1` | HO3-A | adaptive · frozen c3 | completed | stop 9,396 | r1 stop 20,673; r2 length 37,861 → resample stop 37,375 | 25 | r0 2/5 team 3/10; r1 1/5 team 2/10; r2 2/5 team 3/10 | 2/5 · 16/28 · fail | 12-20 14:56→12-21 12:55 |
| 85 | `exp8_c3_adaptive_high_ho3_b_q14b_r1` | HO3-B | adaptive · frozen c3 | completed | stop 10,204 | r1 stop 15,549; r2 stop 17,426 | 10 | r0–r2 4/4 team 19/21 | 4/4 · 24/26 · fail | 12-21 12:55→21:36 |
| 86 | `exp8_c3_adaptive_high_ho3_c_q14b_r1` | HO3-C | adaptive · frozen c3 | completed | stop 9,628 | – | 5 | r0 2/2 | 2/2 · 14/14 · **pass** (planner-written fix, B2) | 21:36→22:03 |
| 87 | `exp8_c3_adaptive_high_ho3_control_q14b_r1` | HO3-CONTROL | adaptive · frozen c3 | completed | stop 11,944 | – | 4 | r0 3/3 | 3/3 · 8/11 · fail | 22:03→22:27 |
| 88 | `exp8_c3_direct_ho3_a_q14b_r1` | HO3-A | direct · frozen c3 | completed | – | generic repair ×2 | 6 | r0–r2 2/5 | 2/5 · 14/28 · fail | 12-21 22:27→12-22 01:53 |
| 89 | `exp8_c3_direct_ho3_b_q14b_r1` | HO3-B | direct · frozen c3 | completed | – | – | 1 | r0 4/4 | 4/4 · 19/26 · fail | 01:53→02:00 |
| 90 | `exp8_c3_direct_ho3_c_q14b_r1` | HO3-C | direct · frozen c3 | completed | – | – | 1 | r0 2/2 | 2/2 · 13/14 · fail | 02:01→02:06 |
| 91 | `exp8_c3_direct_ho3_control_q14b_r1` | HO3-CONTROL | direct · frozen c3 | completed | – | – | 1 | r0 3/3 | 3/3 · 6/11 · fail | 02:06→02:08 |
| 92 | `exp8_c3_adaptive_high_ho3_a_q14b_r2` | HO3-A s43 | adaptive · frozen c3 | **running: out of scope, not judged** | – | – | – | – | – | started 02:08:55 |

**Runtime per row (B1):**
- 0.40.22: #44 and the first part of #45;
- 0.40.23: the rest of #45, #46–#54, the replan bench and #77's plan;
- 0.40.24: the rest of #77 and #78–#92.

## P2.6 Final verdict for the whole experiment — **SIGNED OFF WITH CORRECTIONS**

**What holds on primary evidence**

Together with Part 1, the core claims hold for everything that finished by 2026-12-22 02:10:
- **Local inference only.** All 1,015 in-scope calls and the 6 bench calls went to loopback, with local tags and the installed digests.
- **Genuine High.**
  - Every planner and replanner call was genuine `gpt-oss:20b` High, with the reported options and exact fitted budgets.
  - The two resamples occurred only after the designed outcomes.
- **Workers and residency.**
  - Workers, escalation, runtime retries and ceilings behaved as documented.
  - One model was resident at a time, and no bench call overlapped a run.
- **Frozen code.**
  - Candidate 2's confirmation ran on frozen code.
  - Candidate 3 was frozen before its confirmation and verifies now. Its confirmation ran on exactly its frozen flags, only on HO3.
- **HO3 integrity.** HO3 was authored independently, copied by path with matching hashes, and its staging folder was deleted unread. The researcher never saw HO3 content.
- **Scoring.**
  - No hidden-test content reached any model input.
  - Team tests were never scored.
  - All 23 stored sealed results were reproduced.
- **Arithmetic and tests.**
  - The arithmetic of the confirmation tables is correct.
  - The 320 tests pass.

**Corrections required**

- **Before goal 4 and §9 are written:**
  - **B1:** the runtime versions and their caveat;
  - **B2:** the nature of the HO3-C pass and the comparisons that include it.
- **The rest:** B3–B11 are corrections to wording, counts and disclosures. None of them changes a verdict.

**Not covered**

This sign-off does not cover:
- the running repeats (`confirm_c3_2`);
- Track C;
- §1 goal 4, §7 and §9's expected success rate;
- the Egyptian Arabic summary.

The experiment is not complete until they exist and an addendum has audited them. The addendum should also:
- record the Ollama version actually used (0.40.25 is staged to install);
- repeat the plan-code check of B2 on every new pass.

## Appendix B · Hashes and record paths (Part 2)

**Freeze records and sealed sets**

| Item | SHA-256 |
|---|---|
| `experiments/local_adaptive/FROZEN_CANDIDATE_3.json` | `3d9a51a464e4fd7f169efccc35d5157f4410d8fba14046c90011f96f83944702` |
| `experiments/local_adaptive/FROZEN_CANDIDATE.json` / `FROZEN_CANDIDATE_2.json` (unchanged) | `0bb68c2f…4447` / `16988286…e678` |
| `experiments/local_adaptive/fixtures_heldout3.py` (raw) | `0e008e39f7d515c6007cffdfa30b5b56b40c266853c853dfe2ab6b05726bc51d` |
| `tests/test_local_adaptive_heldout3.py` | `c95b8cb502d26f994af8b40e8e55a46428878c30a707e2e15de9e46a86f5dcaa` |
| `fixtures_heldout.py` / `fixtures_heldout2.py` (raw, unchanged) | `248bfac9…b87f` / `2aed35e7…cb05a` |
| `tests/test_local_adaptive_heldout.py` / `…heldout2.py` (unchanged) | `27a54a14…4abe7` / `eb8b2710…59ec` |

**Batch specs and prompts**

| Item | SHA-256 |
|---|---|
| `batches/confirm_c3_1.json` / `confirm_c3_2.json` / `confirm_c2_1.json` | `c3efa900…1fd73` / `7c8516a9…2ab3c` / `c0ec78e2…49bcb` |
| `planner.REPLAN_PROMPTS["r5"]` (text) | `ab3c484c68c06fff1c9102ff75600caaecb7f63e1bef0b07dce16a69a4535923` |

**Run and bench records**

| Item | SHA-256 |
|---|---|
| `raw/exp8_c3_adaptive_high_ho3_c_q14b_r1/plan_0.md` (= plan SHA) / `summary.json` | `a898d51facb6c546d6934d193c36a19efea6f8d7ac1acf36a4dbb2ddd5d6fd47` / `d68f70eec997bd397597e5cac9e982e796dabba8366b40c4b40e1c1fb585f346` |
| `raw/exp8_c2_adaptive_high_ho2_c_q14b_r1/plan_0.md` / `summary.json` | `4ffb58db86f40c667c87fd259a28e9e177ffc5147fcd8deb493353af30ee4812` / `0f1d0044a9a0693af8345d023620cbbdc2d5eec1e02f930cd3a5b08008bfadbb` |
| `raw/exp8_c2_adaptive_high_ho2_control_q14b_r1/plan_0.md` / `summary.json` | `2a9505eedecc41a584712dac07fdff6bcc55301956bc6afc1a27f4df05690753` / `45b7cf224ef93ffc140a93dc033106f5d909650e37736473a07be72a683d3bcf` |
| `raw/replan_bench/rb2_r3_ctx49k_s42/summary.json` / `rb3_r5_ctx49k_s42/summary.json` | `42a61dd9…12ab` / `17175a38…6f22` |

**Runtime and installed digests** (02:2x on 12-22)
- Ollama `/api/version` 0.40.24, with 0.40.25 staged.
- `gpt-oss:20b` `f38aa0c53da5…`, `qwen2.5-coder:14b` `9ec8897f747e…`, `qwen2.5-coder:7b` `dae161e27b0e…` (unchanged).

**Evidence locations (in addition to Part 1's)**
- `raw/replan_bench/`, `raw/frozen_sources/candidate2/`;
- `raw/batches/chain_confirm_c2*.log`, `chain_confirm_c3.log`, `chain_dev_c3*.log`, `replan_bench_[123].log`;
- `%LOCALAPPDATA%\Ollama\app*.log` and `upgrade.log`;
- the Windows System log (events 1074, 41, 1001, 6008, 506/507, 105).


---

# Part 3 · Candidate 3's repeats, Track C and candidate 4

**Auditor:** an independent agent that did not build, run or tune Experiment 8 and did not write Parts 1 and 2.
**Period judged:** 2026-12-22 02:10 to 2026-12-29 20:47 +02:00 (journal J65–J92; report §1, §2, §6.3 repeats, §6.4, §7, §8, §9; TODO gates 33–34; README Exp 8 section).
**Audit work:** 2026-12-29 20:48–21:14 +02:00, read-only.
**Verdict:** **SIGNED OFF WITH CORRECTIONS** (§P3.6): 0 critical, 3 major (C1–C3) and 10 minor findings (C4–C13). Every stored sealed result was reproduced. **The claimed genuine team pass of candidate 4 is not upheld** (C1).

All times are local unless marked Z. HO3-*, HO-R1, HO-CONTROL, HO2-C and HO2-CONTROL are reported through counts, hashes and verdicts only. HO4 is closed and may be named.

## P3.1 Scope

- Candidate 3's repeats (`confirm_c3_2`, 4 runs) and Track C (`trackc_c3_1`, 25 items).
- Candidate 4's development: `exp8_dev_c4_*` (9 rows) and the benches in the researcher's `files` folder.
- Candidate 4's confirmation on HO4: `confirm_c4_1` and `confirm_c4_2` (12 runs, 457 model calls, 106 sessions).

## P3.2 Method

- **Database and transcripts** were opened with `mode=ro`. No model was called; Ollama was only read through its log files.
- **Sealed evaluation** recomputed from `summary.final_files` in fresh folders for all 41 finished runs created since 12-22 00:00, plus the 21 final bench states. For the eight HO4 team runs I also scored the workspace before every round.
- **Configs** rebuilt from `CANDIDATE_FLAGS` and from the batch argv through the CLI parser. All 23 plan and replan prompts of the 16 confirmation runs re-rendered.
- **HO4-C, seed 43:** both plans, all three diagnoses, all briefs and diffs read; each surviving edit removed and rescored (all 8 combinations).
- **Session log** `events.jsonl` streamed up to 12-29 20:47, with 1,039 strings that occur only in HO4. The same strings were searched in every other run since 12-26, the benches, the documents and the batch logs.
- **Ollama logs:** `server.log` (from 12-19 10:12), `server-2.log` and `server-4.log` (12-12 to 12-18).
- **Hygiene:** scratch only under `%TEMP%\exp8_audit_part3`, deleted at the end. This file is the only repository file changed.

## P3.3 Findings

| ID | Sev. | Finding | Evidence | Correction requested |
|---|---|---|---|---|
| C1 | **major** | **`exp8_c4_adaptive_high_ho4_c_q14b_r2` is a sealed pass but not a genuine team pass.**<br>• The package's own test, `summarize_run.multi_worker_success`, is **False**: 1 planner-assigned owner, not 2. The other contributor is the host's repair session "Fix the failing given tests". Report §1 goal 3 introduces its list with "at least 2 planner-assigned sessions did substantive work"; that is false for this run.<br>• That session made 2 of the 3 surviving edits, and gpt-oss had already decided both in its diagnosis. Root cause (`bank_export.py`): "convert the string to a float (preserving the sign) and multiply by 100, then round". `account.py`: "`_change` should simply return `transaction.amount_cents`". The worker's lines are `return round(float(amount) * 100)` and `return transaction.amount_cents`.<br>• So "no line comes from the plan or a diagnosis" (§6.4, J92) is incorrect. The second line stands in the diagnosis twice. J89's rule ("no copied plan or diagnosis code") and J85's rule ("any suggestion of code that still reaches a worker") both exclude the run.<br>• J92 reports similarity to the plans only (0.36 to 0.89). The same output showed 0.62 (root-cause line) and 0.89 (account line) against the diagnosis. | `diagnose:2` step; `sessions/…r3.a0.t0.jsonl`; `analysis.summarize_run`; session log 12-29 19:57:33; check 1 | §1 goals 3 and 4, §6.4, J92, TODO gate 33: candidate 4 has **0 of 8** genuine team passes, and candidates 2–4 have **2 of 21** (HO-R1, HO2-C). Use one written standard for all passes. |
| C2 | **major** | **Candidate 4's whole advantage over one worker is HO4-C, and it came from the diagnosis, not from the team.**<br>• Without HO4-C the hidden scores are equal: team 46/69 in both rounds, one worker 46/69.<br>• Before the last fix round the two HO4-C teams stood at 5/14 and 4/14; the single worker ended at 4/14. Both reached 14/14 in the one host fix session that followed the first diagnosis naming `bank_export.py`.<br>• The direct arm gets no diagnosis and no request tests, so "team against one worker" also compares "with diagnosis against without". No run separates the two. | per-round rescoring (check 2); configs of the direct runs (`diagnose` false, `request_tests` off) | Say this in §1 goal 4 and §6.4. Call the comparison "whole system against one worker". One worker plus the diagnosis is the missing control. |
| C3 | **major** | **§9's advice overstates success for the work it recommends.** It says to use candidate 4 "for work across several modules, or a bug that one worker does not find" and to expect a complete result "in about one of four such runs". The 2 of 8 includes the control runs, and both passes are the same debugging task. On decomposable tasks candidate 4 passed **0 of 4**, and candidates 2–4 together **1 of 11**. | §P3.5; Part 2 §P2.5 | Give the rates by kind of task. For several modules: 1 of 11 so far, 0 of 4 with candidate 4. |
| C4 | minor | **Resamples are under-reported**, because the tools read only the last sample of a step.<br>• HO3-A seed 43, replan 1: the first sample was empty (2,945 tokens) and the resample answered. So J67's "without a resample", §6.3's and §8.1's "19 High calls" and "two resamples", and J70 are wrong: **20 calls, 3 resamples, and 3 of 8 runs** would have ended as `planner_failed`. §1 goal 1's "35 of 40" is **35 of 41**.<br>• J76 omits the first sample of the 7B run's replan 2 (39,401 tokens, `length`).<br>• HO4-B: three of its four replans used two samples (38,884 + 34,359; 41,137 + 36,151; 40,919 + 40,919 tokens). The "unexplained" 1.4–1.6 tokens/s of J90 and J92 divides one sample by the time of two. The real speed is 2.7–3.4 tokens/s, normal for answers above 33,000 tokens (median 3.3 over the experiment). | `model_calls` c00047/c00048 (HO3-A r2), c00227/c00228 (7B), c00031/32, c00053/54 (HO4-B r1), c00063/64 (r2) | Fix the counts, drop the open question, and mention the HO4-B resamples in §6.4. |
| C5 | minor | **The "0 lines from a diagnosis" figures of J89, J90 and J92 cannot detect copying.** The tool compares each code line with whole paragraphs, so a match is impossible. HO4-C seed 42 has two diagnosis lines in its final code and was also reported as 0. Lines that already existed somewhere in the file (the `account.py` edit) are not counted at all. With a containment test the three `_r4` development runs do have 0. | `files/confirm_counts.py`; `plan_metrics.plan_code_overlap` | Withdraw the metric or replace it by containment. |
| C6 | minor | **Part of "HO4 stayed unread" cannot be checked.** `events.jsonl` now jumps from 12-12 to 12-26 20:55 (Part 2 could still read that period). Missing are HO4's authoring and copying (12-26 00:33–00:57), the disclosed HO3 search of 00:31 and the following 20 hours. | session log; local session store (both HO4 files first created in `heldout4_staging` at 00:43) | Say so in §6.4. Archive the log with the evidence. |
| C7 | minor | **Candidate 4's development history is missing from the report.** §4 has no row or run for J77–J89. §6.4 names only the last version (2 of 3). The full count is 2 passes in 8 counted runs, with HO2-B `_r2` stopped after 9.9 h and counted as failed (J83). `_r1` and `_r2` still have status `running` with no reason stored. | `runs`; J80, J83, J87–J89 | Add the runs to §4; label both rows `stopped_by_researcher`. |
| C8 | minor | **The fix-step bench passes only through an exemption.** 13 fixed and 12 strict are correct under J85's written exception for quotes from the program. In a further fixed state the diagnosis says to "simply use `parcel["expected"]`", and that is the fix (11, exactly the bar). In another, "add 0.5 before truncating to an integer" was transcribed; the same fix written as code had counted as a leak in J85 (10). | `fix_final.db`, states `118fe46c865d`, `1813b3b7f3bf`, `5fae7bbbcc30` | State the exemption and the range 10–12. This exemption let C1's line through. |
| C9 | minor | **Slowness (§8.6).** The table is right and "main cause" is justified (check 7). Omitted: the empty-cache median of 2.1 tokens/s, and that the reload was introduced together with a new GPU placement. "All 14B wall times before candidate 4" is too broad: short one-session runs are not affected, and candidate 4's first two runs still ran without the reload. | server logs; J84 | Adjust the wording. |
| C10 | minor | **J88's "bring nothing"** rests on 12 rounds of which 3 started at a perfect hidden score and could not gain, and one round used 17 of the 30 hours. Three rounds gained (+5, +3, +1). | recomputed table (check 6) | Say "+2 net in 12 rounds, 9 with room to gain". |
| C11 | minor | **§7 answer 1** says planning helps, "yes", from 22/24 against 15/24, one run each. The section itself gives up to 9 tests of variation between identical runs. | §7 | "Not shown; the gap is within run-to-run variation." |
| C12 | minor | **Two design faults cost the HO4-C runs time; neither affects validity.** The undo rule compares the number of passing given tests, so in a bug that needs three coupled edits it removed a correct `account.py` edit five times (seed 43; each of the five gives 14/14 with the other two edits). After an undo the diagnosis sees the same input at T 0 and returns the same text (`diagnose:0` = `diagnose:1` in both runs). | `_undo_regression`, `_diagnose`; steps of both runs | Record in §8.9. |
| C13 | minor | **Stale or inexact wording.** "7 to 8 times" the wall time is 7.2 and 8.5 times. The header and TODO gate 34 say B11 is open, but the package has the guard and the digest. §8.6 says runs do not record the runtime version; candidate 4 does. §9's "Expected success rate" stops at candidate 3. J92 calls the team "reliably worse" on the control from one direct run. §8.10's sentence on the 11 tests is garbled. The README says gates 0–29. | as listed | Update. |

## P3.4 Per-check verdicts

### Check 1 · The claimed genuine team pass — **sealed pass VERIFIED; "genuine team pass" INCORRECT** (C1)

The task needs three coupled one-line edits: keep the sign in `bank_export._cents`, subtract instead of add in `budget.py`, and return the signed amount in `account._change`.

| Surviving edit | Session | Who determined it | Hidden score without it |
|---|---|---|---|
| `budget.py`: `+` becomes `-` | `r2.a0.t1` (High replan's assignment) | The worker. The plan gives the rule in words, as the request does. An equivalent edit existed after round 0, before any diagnosis. | 9/14 |
| `bank_export.py`: `abs` removed (root cause) | `r3.a0.t0` (host fix round) | gpt-oss Low in `diagnose:2`: file, line, the faulty `abs(float(amount))` and the replacement step by step. No plan mentions it, and none of the 12 earlier sessions touched the file, although every worker was shown it and could write it. | 5/14 |
| `account.py`: returns the signed amount | `r3.a0.t0` | Stated in the diagnosis and, as a formula for `closing_balance`, in the High plan. Two planner-assigned sessions had written it before any diagnosis; the host undid them. | 8/14 |

- **Do two sessions matter?** Yes. The fix session's edits alone give 9/14 and the budget edit alone 4/14; all three are needed.
- **What the High planner did.** Both plans aimed at the two symptom modules and missed the cause. The 2.5-hour replan changed nothing that counts: with round 0's `budget.py` the final program still passes 14/14.
- **Same standard?** No. HO-R1 and HO2-C have 4 and 2 planner-assigned owners (`multi_worker_success` true), one round, no diagnosis and no host fix round. HO-R1's plan does contain one numbered procedure with inline calls (one of four briefs); the other briefs state behaviour. The seed-42 run is the reverse case: 4 planner-assigned owners, but 11 of 18 lines from the plan and the same diagnosis for the root cause. Excluding it is right.
- **In the researcher's favour:** the reading rule was fixed before the runs, the report says the claim is unaudited, and J92 calls the fix "three small edits".

### Check 2 · Sealed results — **VERIFIED**
All 41 recomputed evaluations equal the stored ones (verdict, counts, failing tests, protected files), and all final files equal the sandbox workspaces. This covers the 12 `exp8_c4_*`, the 4 `exp8_c3_*_r2` and the 6 `_r3`/`_r4` runs. Every score and hour in the §6.4 table and in J90–J92 is correct, apart from C4 and C13. All 7 confirmed request-test findings on HO4-A and all 10 on HO4-CONTROL are real, as J92 says. The four HO4 fixtures are valid (hidden baseline failures 28/28, 30/30, 11/14, 9/11).

### Check 3 · Frozen code — **VERIFIED**
`freeze.py verify --candidate 4` and `verify-archive` for candidates 1–4 pass. The newest module dates from 12-28 00:41:51, the record from 03:48:44; the runs lasted from 03:49:18 to 12-29 19:56:46. The session log has no package or batch write in between. All 12 stored configs equal `CANDIDATE_FLAGS["4"]` (direct runs: the worker flags) with 0 differences. The candidate-3 repeats equal `["3"]`, apart from settings added later.

### Check 4 · Held-out validity — **VERIFIED from 12-26 20:55; UNVERIFIABLE before** (C6)
- The first HO4 content in the log appears at 12-29 19:57:53, 67 seconds after the last run ended (HO4-CONTROL). Earlier reports printed counts only.
- No HO4 string occurs in any other run or bench, except the disclosed pilot of J92, made after the set was closed.
- In the 16 confirmation runs no hidden-test string first appears in a host input, and no hidden name or file name appears at all.
- Hashes: `fixtures_heldout4.py` `b8f9a46d…f4ff`, its tests `d555e9aa…31c7`, as in J79 and the freeze record.

### Check 5 · Genuine effort, local only — **VERIFIED** (C4)
All 457 calls went to `127.0.0.1:11434` with the installed digests (`f38aa0c5…`, `9ec8897f…`). The 17 planner and replanner calls have `think: high`, T 1.0, a 49,152 context and the configured seeds (+1,000 for resamples); 13 answered and 4 stopped at the budget. The 48 diagnosis, request-test and decider calls have `think: low`. One model was resident at a time, every switch recorded 0.40.24, and there were no runtime failures.

### Check 6 · Bench claims — **VERIFIED**, with C8 and C10
- **Fix step:** 13 of 21, hidden +105, 0 worse, median 5.7 min, longest 64 min; all rescored.
- **Earlier benches:** the discarded first try (4 cases), the 3B (0 of 21), the stopped 14B version (2 of 5) and the second version (11 of 21, strictly 10) are in J84–J85 with the right numbers. The bar never changed; the design changed twice on the same states, which J84 and J85 say.
- **Decision step:** 54 of 54 right, 0 of 29 real bugs excused.
- **High replans after passing given tests:** 12 rounds, +2, 30.0 h; after failing ones 5 rounds, +11, 24.3 h.
- **Pilot of J92:** all six results match, and it is labelled a lead, not evidence.

### Check 7 · The slowness finding — **VERIFIED** (C9)
I reproduced the table (159/130/129/571 answers; medians 2.12, 3.75, 1.48, 0.97). It is more than a correlation:
- within one model load the 14B was slower above 3 GB of cache in 19 of 19 loads (median ratio 0.35);
- the older logs, which J84 did not use, show the same (0.94 tokens/s above 3 GB, 196 answers);
- with fresh loads the median rose from 1.3 to 3.5 tokens/s.

Remaining confounders are the new placement and prompts that grow together with the cache.

### Check 8 · Track C and candidate 3's repeats — **VERIFIED** (C4, C11)
All 25 items finished and appear with their real results: 11 fresh runs, 5 replays, 9 probes, with replays in a separate table. The blinded-worker bug affects exactly the three runs named (6 of 21, 23 of 28 and 57 of 93 test runs; 91 runs scanned) and is disclosed where they are used. **Answer to J69's question:** 6 of the 7 failing team tests on HO3-C seed 43 also fail on the reference solution, so that gate could not have opened.

### Check 9 · Verdicts and advice — **NOT VERIFIED as written** (C1–C3)
Goal 3's "yes" stands on DEV-BILLING, HO-R1 and HO2-C; candidate 4 adds nothing to it. Goal 4's "not repeatable; partial and expensive" follows from the evidence once its counts are corrected. The advice to use one worker for a small change is reasonable. "About one of four" is not supported for work across several modules. The README text follows from the evidence.

### Check 10 · Stopped runs — **VERIFIED in the journal, missing in the report** (C7)
Stopping `_r1` after 4 minutes and not counting it is fair. Counting `_r2` as a failed run is fair.

### Check 11 · Tests and code — **VERIFIED** (C12)
`python -m pytest -q -p no:cacheprovider` on the ten `tests/test_local_adaptive_*.py` files: **396 passed in 256 s**, exit 0, run once. I found no fault in `diagnosis.py`, the fix rounds, the request-test undo or `_to_send` that changes a sealed result. The word filter works as written, but it lets any piece of the program through, even when the diagnosis names it as the fix.

## P3.5 The 12 confirmation runs of candidate 4

Owners: planner-assigned + host rounds with substantive surviving work. "→" joins a sample that stopped at its budget and its resample.

| Run (`exp8_c4_…`) | Status | High plan; replans (tokens) | Sessions (undone) | Given tests per gate | Sealed: public · hidden | Owners | Plan lines | Hours |
|---|---|---|---|---|---|---|---|---|
| `adaptive_high_ho4_a_q14b_r1` | completed | 9,883 | 6 | 5, 5 of 5 | 5/5 · 25/28 fail | 4 + 1 | 0/113 | 0.63 |
| `adaptive_high_ho4_b_q14b_r1` | completed | 26,459; 38,884 → 34,359; 41,137 → 36,151 | 19 | 3 of 5, six times | 3/5 · 15/30 fail | 5 + 0 | 0/166 | 16.67 |
| `adaptive_high_ho4_c_q14b_r1` | completed | 9,243; 17,129 | 17 (6) | 1, 1, 1, 3 of 3 | 3/3 · 14/14 **pass**, plan code | 4 + 1 | 11/18 | 2.58 |
| `adaptive_high_ho4_control_q14b_r1` | completed | 3,903 | 6 | 3, 3, 3 of 3 | 3/3 · 6/11 fail | 1 + 0 | 0/10 | 0.53 |
| `direct_ho4_a_q14b_r1` | completed | – | 6 | 4, 4, 4 of 5 | 4/5 · 20/28 fail | – | – | 0.66 |
| `direct_ho4_b_q14b_r1` | completed | – | 6 | 2, 2, 2 of 5 | 2/5 · 15/30 fail | – | – | 1.32 |
| `direct_ho4_c_q14b_r1` | completed | – | 6 (2) | 1, 1, 1 of 3 | 1/3 · 4/14 fail | – | – | 0.38 |
| `direct_ho4_control_q14b_r1` | completed | – | 1 | 3 of 3 | 3/3 · 11/11 **pass** | – | – | 0.03 |
| `adaptive_high_ho4_a_q14b_r2` | completed | 13,819 | 6 | 5, 5 of 5 | 5/5 · 26/28 fail | 4 + 0 | 0/72 | 0.71 |
| `adaptive_high_ho4_b_q14b_r2` | planner_failed | 18,395; 22,554; 40,919 → 40,919 (no answer) | 15 (1) | 2, 3, 3, 3, 3 of 5 | 3/5 · 14/30 fail | 6 + 1 | 0/151 | 12.52 |
| `adaptive_high_ho4_c_q14b_r2` | completed | 5,408; 31,275 | 13 (5) | 1, 1, 1, 3 of 3 | 3/3 · 14/14 **pass**, fix from the diagnosis (C1) | **1 + 1** | 0/2 | 3.51 |
| `adaptive_high_ho4_control_q14b_r2` | completed | 9,563 | 5 | 3, 3 of 3 | 3/3 · 6/11 fail | 1 + 0 | 0/7 | 0.57 |

## P3.6 Final verdict for the whole experiment — **SIGNED OFF WITH CORRECTIONS**

The evidence is sound: local models only, genuine High, frozen code, no hidden-test leakage found, and every stored sealed result reproduced across the three parts, except the uncounted `invalid_tooling` run of Part 1. What the evidence supports for each goal:

1. **High can plan: yes.** First plans have answered on every held-out task since candidate 2. Long replans still fail now and then, also with the resample (HO4-B seed 43).
2. **Adaptive execution works: yes with the 14B, not reliably.**
3. **The combined system works: yes**, shown by three runs: DEV-BILLING (development), HO-R1 and HO2-C, the last two with candidate 2. **Neither candidate 3 nor candidate 4 has produced a genuine team pass on a fresh task.**
4. **Repeatability and advantage: not shown.** Candidates 2–4 have 6 sealed passes in 21 scored adaptive runs, 2 of them genuine team passes. Candidate 4 scores more hidden tests than one worker only on HO4-C, where the local diagnosis found the bug. On the simple control one worker was better.

**Required before the report is final:** C1, C2 and C3 in §1, §6.4 and §9, the journal, and TODO gate 33. C4–C13 correct counts, wording and disclosure and change no sealed result.

**Cannot be verified:** the researcher's session between 12-22 and 12-26 20:55 (C6), and anything outside the logs.
