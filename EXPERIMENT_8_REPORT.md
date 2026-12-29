# Hivo Lab · Experiment 8 Report · Local GPT-OSS High planning → sequential local Qwen workers

**Status:** final for candidates 1 to 4, with the corrections of all three audit parts applied (J42, J66, J93).
- Candidate 2's first attempts on fresh tasks are complete (§6.2).
- Candidate 3, frozen after a replan-reliability investigation, has completed its first attempts and its repeats on a third sealed set (§6.3) and the local comparisons (§7).
- Candidate 4, with a local decision model, a diagnosis step and cheap fix rounds, has completed its first attempts, its repeats and its direct references on a fourth sealed set (§6.4). Audit part 3 reproduced every result and rejected the one team pass first claimed for it.

All model calls in every measured Hivo run went to local Ollama on `127.0.0.1` (RTX 3060 Laptop 6 GiB, 15.25 GiB RAM). No hosted planner, worker, reviewer or judge was used. The model weights never changed (same digests throughout), but the Ollama runtime did. The Ollama app updated itself at the two app starts that followed host restarts:
- 0.40.22 until 2026-12-18 00:27;
- 0.40.23 until 2026-12-19 10:12;
- 0.40.24 since then (0.40.25 is staged for the next app start).

Runs before candidate 4 do not record the runtime version; it is reconstructed from Ollama's own logs (audit B1). Candidate 4 records it at every model load. §6.2 to §6.4 state which version served which run, and comparisons across versions are marked.

The researcher (Copilot) changed code and prompts only between trials for every held-out run. There were no package writes during candidate 1's held-out round, during candidate 2's confirmation runs, or after the candidate-3 freeze: the first package edit after the candidate-2 freeze came 3.5 hours after the last candidate-2 confirmation run finished, and `freeze.py verify --candidate 3` passed until its last run ended. The same holds for candidate 4 and its 12 confirmation runs. During development, package modules were sometimes edited while a development run was executing (17 runs; audits A7 and B9). A running process keeps the modules it imported at start, so only the resumed runs used edited code (disclosed in J34, J40 and J55).

The running log of every attempt is `EXPERIMENT_8_JOURNAL.md` (J0–J92). The independent audit is `EXPERIMENT_8_AUDIT.md`:
- part 1, an interim audit of everything finished by 2026-12-17 14:05, was signed off with corrections;
- part 2, the closure audit of everything finished by 2026-12-22 02:10, was also signed off with corrections: 0 critical, 2 major (B1, B2) and 9 minor findings;
- part 3, on candidate 3's repeats, Track C and candidate 4, was signed off with corrections as well: 0 critical, 3 major (C1–C3) and 10 minor findings.

All corrections are applied here (B11 with candidate 4's package; Part 3 in J93).

## 1. Verdicts

| Goal | Verdict | Evidence |
|---|---|---|
| 1. High can plan | **Yes.** A verified High request returns a complete, task-specific, actionable plan on this host — at temperature 1.0 (the model's own default). At temperature 0 it loops and never answers. | The cited Track A probes at T 1.0 with prompts v1–v3 answered 11/11 (J6–J15, J26). Across all High plan and replan calls at T 1.0 with v1–v3/r3 before the candidate-2 confirmation, 24 of 27 answered. The 3 failures are candidate 1's 16,384-token cap on held-out tasks (HO-A plan, HO-B and HO-D replans; §6.1, §8.1). With the budget fitted to the context, 35 of the 41 plan and replan calls recorded in runs up to the end of candidate 3's repeats answered. The 6 that did not were candidate 2's HO2-A replan 2 and HO2-B replan 1 (`length`), and, under candidate 3, development HO2-A replan 2 (an empty answer), HO3-A replan 2 and HO3-C's seed-43 replan 1 (both `length`) and HO3-A's seed-43 replan 1 (an empty answer); candidate 3's resample answered the last four (audit C4). On the replan bench, 3 of 6 calls answered (§8.1). T 0 on the same input: `length`, 0 visible chars, 97 % repeated reasoning lines (J9). Prompt v4 (plan + test code in one call) failed 0/2 (J24–J25). |
| 2. Adaptive execution works | **Yes with Qwen 2.5-Coder 14B, though not reliably; not with 7B.** Different tasks get different divisions of work, and ≥ 2 independent sessions do substantive work. With 14B the integrated result has passed the sealed tests, but not in every run. | Work division by task (J13, J15). 7B: with host write scopes, owners stay in their files. But every 7B multi-worker run (plan replays and the fresh end-to-end run) failed the sealed tests: 3–9 hidden failures where the suite was collected (best 21/24 and 21/26), and one replay did not even import (J14–J27). One of these replays (`exp8_dev_replayA13_BILLING_q7b_r1`) had 6 of its 21 worker test runs blinded by a harness bug (§8.8), so it is not clean evidence about the 7B. The only 7B pass is the single-session direct smoke run on the control (9/9, J10). 14B is better but not reliable. The replay of the same plan reached 23/24, a sealed fail (J27). The only 14B development pass is the goal-3 run; the other 14B development runs failed (HO-D 25/27, HO-B 15/28; J34–J39). |
| 3. The combined system works | **Yes, on a development task and on two fresh held-out tasks.** Each was a fresh run with no manual rescue: the High plan caused the dispatch, at least 2 planner-assigned sessions did substantive work, no planner-written implementation was copied, and the sealed tests passed. | **Development:** `exp8_dev_e2e_BILLING_high_q14b_ck2_r1`: High v3 plan → check writer (medium) → 5 Qwen 14B sessions → public 5/5, planner checks 30/30 → **sealed hidden 24/24** (§5).<br>**Held-out, candidate 2 (§6.2; audit Part 1 check 5 and Part 2 check 5):**<br>• HO-R1: 25/25; 4 substantive sessions; 0 of 69 added source lines from the plan;<br>• HO2-C: 12/12; 2 sessions; 0 of 4.<br>Candidate 3's only held-out pass, HO3-C, does not qualify: the fix came from code in the plan and was applied by one session (§6.3, audit B2).<br>**Candidate 4 adds none.** It passed HO4-C twice, but the seed-42 fix came mostly from the plan, and in the seed-43 run gpt-oss's diagnosis named the root cause and two of the three edits, which one repair session typed in (§6.4, audit C1). |
| 4. Repeatability and comparative advantage | **Not repeatable; an advantage of the team itself is not shown.** The adaptive system scores more hidden tests than a single 14B worker on most harder tasks, but it seldom reaches a full pass, and passes do not repeat reliably. | **Held-out sealed passes** (§6): candidate 2, adaptive 3 of 5 scored runs against direct 3 of 6; candidate 3, adaptive 1 of 8 (0 of 4 in the repeats) against direct 0 of 4; candidate 4, adaptive 2 of 8 against direct 1 of 4. Genuine team passes, by one standard for all (at least two planner-assigned sessions with lasting work, and no fix taken from a plan or a diagnosis): **2 of 21** adaptive runs, HO-R1 and HO2-C, both candidate 2; candidates 3 and 4 have 0 of 8 each. **Hidden tests:** candidate 3 passed 62/79 and 60/79 in its two rounds against 52/79 for direct; candidate 4 passed 60/83 twice against 50/83. That whole lead is one debugging task, HO4-C; without it both have 46/69. There the diagnosis step found the bug, and the single worker never gets a diagnosis, so the comparison is "whole system against one worker", not "team against one worker" (audit C2). On the simple control task one worker was better than both of candidate 4's runs. **Track C** (§7, development): High plan 22/24 against 15/24 direct and 8/24 generic team on DEV-BILLING; no advantage on the control. **Cost:** 2 to 176 times the direct wall time on the third held-out set, 8.5 and 7.2 times in sum on the fourth. |

## 2. What the system does

`python -m experiments.local_adaptive run --task <task> --arm adaptive --preset candidate4` executes the steps below, resumably. They describe candidates 1 to 3; what candidate 4 adds follows after them.

1. **Plan** — load `gpt-oss:20b` (one model on the GPU at a time; only Hivo-owned models are unloaded; foreign models are waited on), send the task-only planner prompt with `think: "high"`, temperature 1.0 and a 49,152-token context (32,768 in candidates 1 and 2). The output budget is 16,384 tokens in candidate 1. Candidates 2 and 3 use the context left after the prompt, at most 30,720 and 45,056 tokens. Candidate 3 also re-samples once, with a new seed, a plan or replan that stops at its budget or ends without a visible answer. The planner sees the user request and the workers' real capabilities, never repository source.
2. **Parse** — a tolerant reader keeps the planner's headings and briefs verbatim; each brief ends with "Files you may change: …", which the host turns into write scopes. In candidates 2 and 3, baseline files that no assignment owns stay writable for everyone.
3. **Check writer** (candidate 1 only) — the same resident model, at medium effort, writes one pytest block per code-changing assignment from the user request (`k2`); the host saves them read-only under `plan_checks/`. Candidates 2 and 3 have no check writer (§8.2).
4. **Dispatch** — unload GPT-OSS, load the Qwen worker, and run one fresh session per assignment in plan order. Workers use a plain-text protocol (READ / WRITE whole file / RUN_TESTS / DONE). Each receives the request, its brief, the team roster and the handoff notes of earlier sessions, and may change only the files its brief allows. Candidates 2 and 3 additionally:
   - re-send a model call after a transient runtime failure, at most twice;
   - sample a stuck worker at T 0.7 and top_p 1.0.

   Candidate 3 also sizes the absolute transport ceilings for this host: 9,000 s per worker call and 60,000 s per planner call.
5. **Integrate** — run the public tests, plus the planner checks (candidate 1) or the test files the workers wrote (candidates 2 and 3). If any fail and replans remain, switch back to GPT-OSS High with the evidence and the completed work, and dispatch the revised assignments.
6. **Evaluate** — a sealed evaluator stages only the workspace's source with frozen public tests plus hidden acceptance tests that never reached a model or workspace. Worker- and planner-written tests are never scored.

**Candidate 4 adds** (J77–J88):
- **Decision step:** when a worker-written test fails, gpt-oss Low works out the required value without seeing the test's or the code's value. A test judged wrong leaves the gate; a confirmed bug goes to one worker.
- **Diagnosis and fix rounds:** when given tests fail, gpt-oss Low names the faulty line and the broken rule in words. The host removes code from the answer, and one worker gets it with the values at the failing line. Another round follows only after progress, at most three per plan.
- **Request tests:** once the given tests pass, gpt-oss Low writes tests from the request alone. A difference that the blind decision step confirms goes to a worker once.
- **High replans only while given tests fail.** In 12 stored rounds that began with a High replan after the given tests had passed, the hidden score rose by 2 net, for 30 hours; 9 of them had room to gain, and 3 did (J88, audit C10).
- **Guards:** a session that breaks a given test, or a request test that agreed with the code, is undone; a session that only repeats its own code ends; the host runs all tests before it accepts DONE.
- **A fresh model load before every worker session,** which empties the model server's prompt cache (§8.6).

Every step, model call (effective request, model digest), transcript, diff and test result is stored in `results/local_adaptive/exp8.db` and `results/local_adaptive/raw/`.

## 3. Starting point: why Experiment 7 failed

- **First broken step (AP-H08 arm C, J2):** the planner and executor shared one profile; the executor had to call `delegate_agent` on its own, delegated one one-line subtask, and the child's per-call output cap was derived from a cumulative 16k-token ledger that counted re-sent input — 1,119 → 614 → **45 tokens**. Every edit tool call was truncated → HTTP 500 → 5 turns, 0 files changed. Experiment 8 separates planner and worker identities, dispatches from the host, gives each session its own turn allowance without a shared ledger, and moves code out of JSON tool arguments into fenced blocks.
- **Why High never answered:** the inherited `ModelConfig` defaulted to **temperature 0** (and 512–2,048-token caps, 120–150 s deadlines, [600, 900] s clamps; J1). On the same input, T 0 loops (reasoning compression 0.036, 97 % repeated lines, `length`, nothing visible) while T 1.0 answers in 3.5–5.3k tokens (J6, J9).

## 4. How the working configuration was found

Each row changed one thing between trials; full reasoning is in the journal.

| Journal | Observation (first broken step) | Change | Outcome |
|---|---|---|---|
| J11 | Low plan assigned verification only; a "discover layout" worker implemented everything | team roster + "do your own assignment" (w2) | not enough (J14) |
| J14 | High plan dispatched correctly, but one 7B owner still wrote all modules; another blamed a protected file | host write scopes from the plan's own "Files you may change" line (planner v2); w3 testing rules; done-check | owners stay in their files (J17) |
| J16 | 0 tests collected: `PYTHONNOUSERSITE=1` hid pytest from every test subprocess | fail-fast runner check; tooling errors end the run as resumable `error` | run relabelled `invalid_tooling` |
| J17–J18 | owners left with their own failing test, blaming other owners whose modules were still stubs | host failure attribution (f3) → focused feedback that details only the worker's own failures (f4); scoped done-check | out-of-scope attempts stop (J19) |
| J19–J21 | remaining misses are spec details the public smoke tests never exercise; replays of one plan vary 17–21/24 | spec review at DONE (s1/s2) | not distinguishable from noise |
| J22 | fresh High → 7B run: public 5/5 but sealed 17/24; 6 of 7 misses violated checks written in the workers' own briefs | natural-language checking rule (w4) | ignored by 7B (J23) |
| J23–J25 | asking High to put test code in the plan (v4) → `length` at 16k, then 20k tokens with an empty answer | separate check-writer role; v3 asks the planner to name easy-to-get-wrong details | v3 viable; v3 briefs name every trap (J26) |
| J26 | check writer k1 copied a wrong plan example and contradicted itself | k2: the request is the only source of expected values; outcome-revisit stagnation guard | k2 checks correct (J27) |
| J27 | 7B fails even with correct briefs and checks; 14B replay of the same plan 23/24 | worker = Qwen 2.5-Coder 14B | combined success (J28) |
| J29–J33 | candidate 1 on held-out tasks: every High plan or replan that needed more than 16,384 tokens returned nothing (HO-A plan; HO-B, HO-D replans); wrong medium checks stalled owners; an unallocated module was locked; a 14B owner re-sent identical code; one CUDA out-of-memory error | candidate 2: output budget fitted to the loaded context (30,720 max), files no assignment owns stay writable, runtime retries, sampling escalation for stuck workers | — |
| J34–J35 | HO-D (now development): with the fitted budget the High replan answered (13,630 tokens), reassigned only the failing module, and a 14B fixed it in 3 turns (hidden 20/27 → 25/27); escalation to T 0.7 changed nothing because top-p is applied before temperature | escalate top_p as well; share only baseline files that no earlier round owned (repair rounds cannot rewrite completed work); resume guard accepts later-added worker settings | replan path works |
| J36–J37 | check writer measured alone on a check bench (18 development briefs scored against reference solutions): medium/low write wrong checks in 5–10 of 18 briefs under every prompt (k2, k3, k4); High answered only 3 of 8 calls (on 7 distinct complex briefs) within 16k–30k tokens, at up to 2 h each | **no planner checks** in candidate 2 | HO-B without checks: gate passed on 4 public tests, hidden 15/28 (J39) |
| J39 | the team's own tests (written by a worker from the request) failed exactly where the hidden tests failed, but the gate ignored them; an overlapping setup role implemented every module first | **team-test gate**: integration also runs the workers' test files (editable, never scored) | candidate 2 final |
| J43–J48 | candidate 2 on fresh tasks: every first plan answered, but both failures were High replans that reasoned past their fitted budget (20,976 and 22,745 tokens) without an answer; 2 of the 4 confirmation replans answered, HO2-A round 1 with 26,090 of its 26,314 tokens and HO2-CONTROL's in 3,393; a slow host turned maximal worker replies into transport-ceiling errors | replan investigation on development replan inputs (HO2-A, HO2-B become development) | §6.2 |
| J49–J53 | replan bench: replans reason like ordinary plans (compression 0.22–0.27), not in loops; a briefer diagnosis prompt (r5) was not reliably shorter; at a 49,152-token context the unchanged r3 replan answered 2 of 3 replans that had run out of budget; one replan ended naturally with an empty answer | **candidate 3**: 49k planner context, one resample of an over-budget or empty plan/replan, hard ceilings sized for this host (the worker ceiling from the calls that crossed the old one on HO-CONTROL s43 and direct HO2-B, so HO-CONTROL informed this change; audit B7c), plan-reader fix for bold brief-field sub-sections (J51) | §6.3 |
| J56–J57 | candidate 3 on the two failed tasks (now development): HO2-A, every plan and replan answered (one replan through the resample after an empty first sample), 23/28 → 27/28; HO2-B, the plan assigned no test writer, the public gate passed, 23/27 | — | candidate 3's replan fix works; the weak gate remains |
| J58–J60 | workers never wrote the tests their briefs asked for, even with a prompt rule (w4); a host-enforced test file at the first DONE (t1) made them write checks, but 24–44 % of those check cases were wrong against the reference, and owners rewrote correct code to satisfy them or stagnated | t1 **rejected**; candidate 3 frozen without it | locally written gating tests are unreliable on this hardware |

Development runs (sealed hidden passes / collected; all local):

| Run | Arm | Planner | Worker | Public | Planner checks | Hidden | Sealed |
|---|---|---|---|---|---|---|---|
| `exp8_dev_direct_CONTROL_q7b_r1` | direct | — | 7B | 3/3 | — | 9/9 | pass |
| `exp8_dev_replayA9_IMPORT_q7b_w2_r1` | replay of High v1 plan | — | 7B | 4/5 | — | 21/26 | fail |
| `exp8_dev_replayA10_IMPORT_q7b_w3_r2` | replay of High v2 plan | — | 7B | 4/5 | — | 17/26 | fail |
| `exp8_dev_replayA10_BILLING_q7b_w3_r1` | replay of High v2 plan | — | 7B (f2) | 4/5 | — | 19/24 | fail |
| `exp8_dev_replayA10_BILLING_q7b_w3f3_r1` | 〃 | — | 7B (f3) | 3/5 | — | 18/24 | fail |
| `exp8_dev_replayA10_BILLING_q7b_w3f4_r1` | 〃 | — | 7B (f4) | 4/5 | — | 19/24 | fail |
| `exp8_dev_replayA10_BILLING_q7b_w3f4sr_r1` | 〃 | — | 7B (f4 + s1) | 4/5 | — | 21/24 | fail |
| `exp8_dev_replayA10_BILLING_q7b_w3f4s2_r1` | 〃 | — | 7B (f4 + s2) | 3/5 | — | 17/24 | fail |
| `exp8_dev_replayA10_BILLING_q7b_w4f4_r1` | 〃 | — | 7B (w4) | 3/5 | — | 18/24 | fail |
| `exp8_dev_e2e_BILLING_high_q7b_r1` | **fresh end-to-end** | High v2 | 7B | 5/5 | — | 17/24 | fail |
| `exp8_dev_replayA13_BILLING_q7b_r1` | replay of High v3 plan | — | 7B | 3/5 | — | 15/24 | fail |
| `exp8_dev_replayA13_BILLING_q7b_ck2med_r1` | 〃 + k2 checks | — | 7B | 0/1 (import error) | 0/2 | 0/2 | fail |
| `exp8_dev_replayA13_BILLING_q14b_r1` | replay of High v3 plan | — | **14B** | 5/5 | — | 23/24 | fail |
| `exp8_dev_e2e_BILLING_high_q14b_ck2_r1` | **fresh end-to-end** | **High v3 + k2 checks** | **14B** | 5/5 | 30/30 | **24/24** | **pass** |
| `exp8_dev_c2_D_q14b_r1` (HO-D) | fresh end-to-end, candidate-2 changes | High v3, fit budget, 1 replan (r3) | 14B | 4/4 | High k2: 3 of 5 check-writer calls answered | 25/27 | fail |
| `exp8_dev_c2d_B_q14b_r1` (HO-B) | fresh end-to-end, no planner checks | High v3, fit budget | 14B | 4/4 | — | 15/28 | fail |
| `exp8_dev_c3_ho2_b_q14b_r1` (HO2-B) | fresh end-to-end, candidate-3 flags (resumed once after the crash, J55) | High v3, 49k context; no replan (public gate passed, no team tests) | 14B | 5/5 | — | 23/27 | fail |
| `exp8_dev_c3_ho2_a_q14b_r1` (HO2-A) | fresh end-to-end, candidate-3 flags | High v3 + 2 r3 replans, all answered (one after an empty first sample); 14 of the 96 added source lines are verbatim from code blocks in the replans (audit B2) | 14B | 5/5 | — | 27/28 | fail |
| `exp8_dev_c3_replay_ho2_b_w4_r1` | replay of the c3 HO2-B plan, round 0 | — | 14B (w4) | 5/5 | — | 22/27 | fail |
| `exp8_dev_c3_replay_ho2_b_w3_r1` | 〃 | — | 14B (w3) | 3/5 | — | 14/27 | fail |
| `exp8_dev_c3_replay_ho2_b_t1_r1` | 〃 | — | 14B (w3 + t1) | 4/5 | — | 22/27 | fail |

**Candidate 4's development runs** (High, 14B, seed 42; every version, J80–J89): 2 sealed passes in 8 counted runs.

| Run | Public | Hidden | Sealed | Hours |
|---|---|---|---|---|
| `exp8_dev_c4_dev_billing_q14b_r1` | 5/5 | 23/24 | fail | 3.0 |
| `exp8_dev_c4_ho2_b_q14b_r2` | 3/5 | 12/27 | stopped by the researcher, counted as failed (J83) | 9.9 |
| `exp8_dev_c4_ho2_b_q14b_r3` | 5/5 | 25/27 | fail | 2.7 |
| `exp8_dev_c4_dev_billing_q14b_r3` | 5/5 | 23/24 | fail | 2.1 |
| `exp8_dev_c4_ho2_a_q14b_r3` | 5/5 | 22/28 | fail | 4.1 |
| `exp8_dev_c4_ho2_b_q14b_r4` | 5/5 | 27/27 | **pass** | 1.1 |
| `exp8_dev_c4_dev_billing_q14b_r4` | 5/5 | 24/24 | **pass** | 0.7 |
| `exp8_dev_c4_ho2_a_q14b_r4` | 5/5 | 25/28 | fail | 1.2 |

Invalid or stopped runs stay in the database with their reasons:
- `exp8_dev_c4_ho2_b_q14b_r1` (stopped 4 minutes into its plan to free the GPU, not counted; J80);
- `exp8_dev_adaptive_IMPORT_low_q7b_r1` (stopped while stagnating, J12);
- `exp8_dev_replayA10_IMPORT_q7b_w3_r1` (`invalid_tooling`, J16);
- `exp8_dev_replayA10_BILLING_q7b_ckmed_r1` (stopped: wrong checks, J26);
- `exp8_c_direct_BILLING_q7b_r1` (superseded before measurement);
- `exp8_dev_c2b_B_q14b_r1` (superseded 6 minutes into its first plan, J35);
- `exp8_dev_c2c_B_q14b_r1` (stopped after a 114-minute High check-writer call that ended at the budget, J35);
- `exp8_dev_c2e_B_q14b_r1` (team-test gate exercised, stopped at the replan, J41);
- `exp8_dev_c2_{A,B}`, `exp8_dev_c2b_A` and `exp8_dev_c2c_A` (`superseded_before_start`, never started);
- `exp8_dev_c3t1_ho2_b_q14b_r1` (stopped after round 0 was inspected: 24 % of the forced worker checks were wrong, J60);
- `exp8_dev_c3t1_dev_billing_q14b_r1` (`superseded_before_start` when t1 was rejected, J60).

## 5. Walkthrough of the successful High → Qwen run (`exp8_dev_e2e_BILLING_high_q14b_ck2_r1`)

**Task (DEV-BILLING, development):** "Our invoices are wrong for most customers: `invoice.build_invoice` charges a flat 20% tax in every region, ignores discounts and prints totals without thousands separators…" — regional tax rules with half-up rounding (`tax_rules.tax_cents`), bulk/promo discounts rounded down (`discounts.discount_cents`), money formatting (`money.format_money`), the invoice builder, and a protected `models.py`. Public smoke tests: 5; sealed hidden tests: 24.

1. **Switch → planner.** `gpt-oss:20b` (digest `f38aa0c53da5…`) loaded in 17 s with `num_gpu 10`, mmap, 32,768 context.
2. **High plan.** Effective request: `think: "high"`, `temperature 1.0`, `seed 42`, `num_ctx 32768`, `num_predict 16384`. Natural stop after 9,630 tokens (1,043 s). Plan SHA-256 `5cbbcf167f78…` (the dispatched plan). Five assignments: **TaxRulesWorker**, **DiscountsWorker**, **MoneyWorker**, **InvoiceWorker**, **IntegrationWorker**, each a self-contained brief (goal, constraints, what to inspect, what it owns, needs, hand-off, how to check, recovery) ending with its files line — `tax_rules.py`, `discounts.py`, `money.py`, `invoice.py`, and new files only for the integration role. The tax brief's *Easy-to-get-wrong details* include: "Python's `round()` rounds ties to even; use `Decimal(...).quantize(Decimal('1'), rounding=ROUND_HALF_UP)` or a manual half-up formula." The plan contains no module implementation. Its only fenced block is an acceptance example (inputs, a `build_invoice` call and the expected dict), and 0 of the 59 implementation lines the workers added appear in it. It does carry one-line inline hints, though: the half-up rounding call above, the per-line formula written as assignments, a strip/upper normalisation and a three-letter currency predicate. Two of these expressions appear verbatim in the workers' code: `code.strip().upper()` in `discounts.py` and the currency predicate in `money.py` (audit A4). Identifier preservation 32/33.
3. **Check writer.** Same resident model (`think: "medium"`, 8,192 tokens): four calls in 453 s wrote 7 / 6 / 2 / 2 pytest functions — e.g. `tax_cents(150, "food", "DE") == 11`, `discount_cents(1000, 5, "   ") == 0`, invalid currencies `usd` / `US` / `US1` / `GBP1`, and the invoice example's expected lines.
4. **Switch → worker.** GPT-OSS unloaded; `qwen2.5-coder:14b` (digest `9ec8897f747e…`) loaded in 21 s (auto placement; 12.4 GB resident, 4.1 GB in VRAM; 0.56–3.0 tokens/s, median 1.07).
5. **Workers, one at a time** (each sees only its own failing tests in detail; other owners' failures are listed by owner):
   - TaxRulesWorker (2 turns) wrote `tax_rules.py` with a per-region rate table and `Decimal(...).quantize(..., rounding=ROUND_HALF_UP)`; tests 9/35 (the rest belonged to stub modules); DONE.
   - DiscountsWorker (3 turns): `code.strip().upper()`, bulk vs promo `max`, floor division; 16/35.
   - MoneyWorker (2 turns): three upper-case letters check, sign after the currency code, `f"{units:,}"`; 29/35.
   - InvoiceWorker (3 turns): validation, the per-line order gross → discount → net → tax → total, aggregates, `format_money`; **35/35**.
   - IntegrationWorker (2 turns): ran everything, changed nothing.
6. **Integration.** Public 5/5 and planner checks 30/30 → gate passed → no replanning; all Hivo-owned models released.
7. **Sealed evaluation.** Public 5/5, **hidden 24/24 → pass**; protected files intact; 4 distinct planner-authored assignments with substantive surviving work (`multi_worker_success = True`); 0 help requests, 0 interventions. Wall time 2,847 s: planning 1,043 s, check writing 453 s, workers 1,303 s, switching 43 s.

The closest 7B attempt with the same planner family, `exp8_dev_e2e_BILLING_high_q7b_r1` (High v2 → 7B), passed the public smoke tests but failed 7 of 24 hidden tests (wrong rate table, missing minus sign, unvalidated currency, all-space promo code). The difference between the two runs is the worker model, planner prompt v3 and the check writer — attributed separately in J26–J27.

## 6. Held-out evaluation

### 6.1 Candidate 1 (frozen after the development success)

Frozen candidate (`experiments/local_adaptive/FROZEN_CANDIDATE.json`; its modules are archived in `results/local_adaptive/raw/frozen_sources/candidate1/` and `freeze.py verify-archive --candidate 1` checks them): planner `gpt-oss:20b` High, prompt v3, replan r3 (≤ 2 replans), T 1.0, 32,768 / 16,384; check writer medium, prompt k2; worker `qwen2.5-coder:14b`, w3, f4, scoped done-check, stagnation 3 with content and outcome revisits, plan-owned write scopes. Held-out tasks were written by an independent agent (`fixtures_heldout.py`, SHA-256 `248bfac9…`) and were not read by the researcher. `freeze.py verify` passed while these runs executed (checked 05:21 during HO-D and before the candidate-2 changes were applied).

| Task | Status | First plan (High) | Replan (High) | Workers (14B) | Sealed hidden |
|---|---|---|---|---|---|
| HO-A (decomposable) | `planner_failed` | `length` at 16,384 tokens, 0 visible chars (2,447 s) | — | none | 3/29 (baseline workspace, unchanged) |
| HO-B (decomposable) | `planner_failed` | 8,543 tokens, 4 assignments | `length` at 16,384 (prompt 5,486) | 5 sessions; ranking owner stalled twice on two wrong planner checks; tokenizer module owned by nobody | 12/28 |
| HO-C (debugging) | `error` | 8,696 tokens, 6 assignments | — | 3 sessions, then CUDA out of memory at the start of the 4th (398 MB RAM free) | none (run not finished; not resumed) |
| HO-D (decomposable) | `planner_failed` | 6,147 tokens, 5 assignments | `length` at 16,384 (prompt 6,919) | 7 sessions; patterns owner re-sent byte-identical code (2 stagnations) | 20/27 |
| HO-CONTROL (control) | `completed` | 15,674 tokens, 4 assignments | — | 4 sessions (one implementer, one test writer, two without changes) | **11/11, pass** |

**Result: 1/5 sealed passes (the control), 0/4 on complex tasks.** High answered the first plan on 4 of 5 tasks, but every held-out plan or replan that needed more than 16,384 output tokens failed. That was HO-A's plan and the only two replans attempted (HO-B, HO-D). Even the control's plan used 96 % of the budget. The second failure mode on complex tasks was the worker side. Seen there:
- a medium check writer's reasoning slips (HO-B);
- an unallocated module (HO-B);
- a 14B owner that repeats identical code at temperature 0.2 (HO-D).

Not run: the planned repeats (seed 43) and direct references for these tasks, deferred in favour of candidate 2 and recorded as `deferred_by_researcher` (journal J33). HO-A, HO-B, HO-C and HO-D informed candidate 2 and are development tasks from then on.

Disclosure (audit A9): during this round, a read-only researcher query on `exp8_ho_adaptive_high_B_q14b_r1` printed 16 HO-B hidden test names into the researcher's session (2026-12-16 02:13). No package file was written during the round, and HO-B became a development task afterwards. So this exposure did not affect the round or the confirmation set.

### 6.2 Candidate 2 (frozen after development; confirmed on fresh tasks)

Candidate 2 = candidate 1 with these changes (journal J30–J39):
- (1) `--num-predict 30720 --output-budget fit`: each planner-model call gets the context left after its prompt;
- (2) **no planner checks**: the check bench showed no check-writer configuration that is both correct and affordable on unseen tasks;
- (3) `--team-tests on`: instead, the integration gate also runs the test files the workers wrote. Those are ordinary workspace files that a later round can correct, and they are never scored;
- (4) `--scope-policy plan_owns_shared`: baseline files that no assignment owns stay writable;
- (5) `--runtime-retries 2`: out-of-memory and crashed-runner errors are re-sent unchanged;
- (6) `--escalate-temperature 0.7 --escalate-top-p 1.0`: a worker without progress samples at Qwen's recommended settings.

Development runs:
- `exp8_dev_c2_D_q14b_r1` (HO-D, hidden 25/27);
- the HO-A plan probe;
- `exp8_dev_c2d_B_q14b_r1` (HO-B without team tests, 15/28; the team's own failing tests had found the real bugs);
- `exp8_dev_c2e_B_q14b_r1` (HO-B with the team-test gate).

Confirmation, never used for tuning, runs on:
- HO-R1;
- the second sealed set HO2-A / HO2-B / HO2-C / HO2-CONTROL (`fixtures_heldout2.py`, SHA-256 `2aed35e7…`, authored independently after candidate 1's round);
- HO-CONTROL with a new seed. This is a **second exposure** of a task whose candidate-1 trace the researcher examined (J33) and cited as supporting evidence for the budget change. It informed no change, because the budget change was registered in J29, but it is reported separately from the fresh tasks (audit A12);

plus direct references and repeats.

**First attempts** (`batches/confirm_c2_1.json`; candidate 2's frozen flags; direct = one `qwen2.5-coder:14b` session with the original request, the same worker flags, and up to two generic repair rounds when the public tests fail). Confirmation tasks were read through counts, statuses and assignment headings only; no hidden-test content was read (audit B7b). Wall is the process time summed over all attempts of a run, including interrupted ones (audit B6).

| Task | Arm | Seed | Status | First plan (High) | Replans (High) | Sessions | Integration gate | Sealed public | Sealed hidden | Sealed | Wall, runtime failures |
|---|---|---|---|---|---|---|---|---|---|---|---|
| HO-R1 | adaptive | 42 | completed | 11,619 tok, 19 min, 4 asg | - | 4 (4 changed, 0 stagnated) | r0: pub 4/4 ok | 4/4 | 25/25 | **pass** | 0.5 h, 0 |
| HO2-A | adaptive | 42 | planner_failed | 6,503 tok, 9 min, 3 asg | 26,090 tok, 103 min, 9 asg; **length, no answer** at 22,745 tok, 93 min | 14 (7 changed, 4 stagnated) | r0: pub 4/5, team 6/10 fail<br>r1: pub 5/5, team 6/10 fail | 5/5 | 23/28 | fail | 14.6 h, 1 (OOM, retried) |
| HO2-B | adaptive | 42 | planner_failed | 18,763 tok, 43 min, 6 asg | **length, no answer** at 20,976 tok, 89 min | 8 (7 changed, 4 stagnated) | r0: pub 2/5, team 9/20 fail | 2/5 | 10/27 | fail | 5.0 h, 0 |
| HO2-C | adaptive | 42 | completed | 6,196 tok, 9 min, 4 asg | - | 4 (3 changed, 0 stagnated) | r0: pub 2/2, team 10/10 ok | 2/2 | 12/12 | **pass** | 0.3 h, 0 |
| HO2-CONTROL | adaptive | 42 | completed | 5,513 tok, 8 min, 3 asg | 3,393 tok, 6 min, 2 asg | 5 (3 changed, 0 stagnated) | r0: pub 3/3, team 4/6 fail<br>r1: pub 3/3, team 6/6 ok | 3/3 | 10/10 | **pass** | 0.3 h, 0 |
| HO-CONTROL | adaptive | 43 | error (not scored) | 8,647 tok, 14 min, 5 asg | - | 4 (1 changed) | - | - | - | - | 1.8 h + 0.7 h, 2 (worker ceiling) |
| HO-R1 | direct | - | completed | - | - | 1 | r0: pub 4/4 ok | 4/4 | 23/25 | fail | 0.1 h, 0 |
| HO2-A | direct | - | completed | - | - | 1 | r0: pub 5/5 ok | 5/5 | 18/28 | fail | 0.3 h, 0 |
| HO2-B | direct | - | completed | - | generic repair ×2 (no planner) | 5 (3 changed, 2 stagnated) | r0: pub 2/5 fail<br>r1: pub 3/5 fail<br>r2: pub 3/5 fail | 3/5 | 17/27 | fail | 7.6 h, 1 (worker ceiling; resumed) |
| HO2-C | direct | - | completed | - | - | 1 | r0: pub 2/2 ok | 2/2 | 12/12 | **pass** | 0.0 h, 0 |
| HO2-CONTROL | direct | - | completed | - | - | 1 | r0: pub 3/3 ok | 3/3 | 10/10 | **pass** | 0.0 h, 0 |
| HO-CONTROL | direct | - | completed | - | - | 1 | r0: pub 3/3 ok | 3/3 | 11/11 | **pass** | 0.0 h, 0 |

**Reading:**
- **Adaptive (High → 14B team): 3 of 5 scored first attempts passed** (HO-R1, HO2-C, HO2-CONTROL). The High planner answered all 6 first plans. HO-CONTROL s43 could not be scored. Twice, the original attempt and one resume, a test-writing session produced maximal 4,096-token replies at under 2 tokens/s and crossed the worker's absolute ceiling of 2,348 s (J48).
  - The passes on HO-R1 and HO2-C are multi-worker results without planner-written code. They had 4 and 2 substantive planner-assigned sessions, and 0 of their 69 and 4 added source lines appear in the plan.
  - HO2-CONTROL's pass came from one implementer, as expected on a control (`analysis.summarize_run`, `plan_metrics.plan_code_overlap`; audit B2 check).
- **Direct (14B alone): 3 of 6 passed** (HO2-C and both controls).
- **On decomposable tasks:**
  - adaptive passed 1 of 3, direct 0 of 3;
  - hidden tests passed: 58 of 80 for each arm (adaptive +2 on HO-R1 and +5 on HO2-A; direct +7 on HO2-B);
  - the direct sessions on HO-R1 and HO2-A stopped once the public smoke tests passed. The adaptive teams' own tests and the team-test gate kept working past that point.
- **On the debugging task and the controls,** both arms pass. Direct is 9× (HO2-C) and 13× (HO2-CONTROL) faster. On HO2-CONTROL the team's own wrong tests cost one short replan.
- **Both adaptive failures are the same mechanism:** the High replan reasoned past its fitted budget (22,745 and 20,976 tokens) without an answer (J43, J45).
  - Two of the four confirmation replans answered: HO2-A round 1, which used 26,090 of its 26,314 tokens, and HO2-CONTROL's short replan (3,393 tokens).
  - On these tasks, first plans are reliable and replans are not.
- **Runtime (audit B1).**
  - Ollama 0.40.22 served HO-R1, HO2-A, and HO2-B's plan and first six sessions.
  - 0.40.23 served the rest of HO2-B (its last two sessions and the failing replan) and every other row, including all six direct references.

  So the adaptive-vs-direct pairs on HO-R1 and HO2-A ran on different runtime versions of the same weights.
- **Researcher actions during these runs** (all disclosed; none touched a task or its scoring):
  - HO2-B resumed after a host reboot (J44);
  - HO2-C's first plan call stopped at minute 2 to re-sequence the chain and re-ran on resume (J45);
  - HO-CONTROL s43 and direct HO2-B resumed once each after a worker-ceiling error (J46, J48);
  - a database label correction on another run's row (A10) was written at 14:59 on 12-17, while HO2-A was executing (audit B7d);
  - direct HO2-B finished (its resume ran 13:49–17:48 on 12-18) after HO2-B had become a development task in J47 (about 13:11). Its flags were fixed, and nothing was changed for it (audit B7e).
- **Not run:** the repeats (`confirm_c2_2`). They were postponed in favour of the replan investigation (J45). HO2-A and HO2-B became development tasks for that investigation (J47).

### 6.3 Candidate 3 (frozen after the replan investigation; confirmed on a third sealed set)

Candidate 3 = candidate 2 plus these changes (journal J49–J60; `FROZEN_CANDIDATE_3.json`, raw SHA-256 `3d9a51a4…44702`):
- a 49,152-token planner context, with the output budget fitted to the room after the prompt (up to 45,056);
- one resample of a plan or replan that stops at its budget or ends without a visible answer;
- worker and planner hard ceilings sized for this host (9,000 s and 60,000 s). The worker ceiling comes from the calls that crossed the old one on HO-CONTROL s43, a candidate-2 confirmation task, and direct HO2-B. So HO-CONTROL informed a change; it is not used to confirm candidate 3 (audit B7c);
- the plan-reader fix for bold brief-field sub-sections.

Development evidence:
- the replan bench (§8.1): r3 at the 49k context answered 2 of 3 replans that had run out of budget;
- HO2-A: every plan and replan answered, one through the resample, 23/28 → 27/28;
- HO2-B: 23/27, where the plan assigned no test writer.

Host-enforced test writing (t1) was tried and rejected (J58–J60).

Confirmation runs on the third sealed set HO3-A, HO3-B, HO3-C and HO3-CONTROL (`fixtures_heldout3.py`, SHA-256 `0e008e39…`). It was authored by an independent agent on 2026-12-18 between 06:41 and 07:13, while candidate 2's confirmation chain was still running, and was never read by the researcher (audit B7a). Each task is run with seed 42, then with the direct 14B reference, then repeated with seed 43.

**First attempts** (`batches/confirm_c3_1.json`; candidate 3's frozen flags; direct as in §6.2; Wall as in §6.2). The chain ran from 2026-12-20 14:56 to 2026-12-22 02:08 with no researcher action on its runs. No package module or batch spec changed after the freeze record was written (14:55), and `freeze.py verify --candidate 3` passes. All eight runs used Ollama 0.40.24, so each adaptive–direct pair ran on the same runtime. The runs were read through counts, statuses and assignment headings only.

| Task | Arm | Seed | Status | First plan (High) | Replans (High) | Sessions | Integration gate | Sealed public | Sealed hidden | Sealed | Wall, runtime failures |
|---|---|---|---|---|---|---|---|---|---|---|---|
| HO3-A | adaptive | 42 | completed | 9,396 tok, 16 min, 8 asg | 20,673 tok, 82 min, 6 asg; 37,375 tok, 206 min, 6 asg (**resample**: the first sample stopped at its 37,861-token budget after 205 min) | 25 (14 changed, 8 stagnated) | r0: pub 2/5, team 3/10 fail<br>r1: pub 1/5, team 2/10 fail<br>r2: pub 2/5, team 3/10 fail | 2/5 | 16/28 | fail | 22.0 h, 1 (OOM, retried) |
| HO3-B | adaptive | 42 | completed | 10,204 tok, 18 min, 6 asg | 15,549 tok, 44 min, 2 asg; 17,426 tok, 46 min, 2 asg | 10 (9 changed, 0 stagnated) | r0: pub 4/4, team 19/21 fail<br>r1: pub 4/4, team 19/21 fail<br>r2: pub 4/4, team 19/21 fail | 4/4 | 24/26 | fail | 8.7 h, 1 (runner stopped, retried) |
| HO3-C | adaptive | 42 | completed | 9,628 tok, 16 min, 5 asg | - | 5 (1 changed, 0 stagnated) | r0: pub 2/2 ok | 2/2 | 14/14 | **pass** (planner-written fix, one substantive session; see reading) | 0.4 h, 0 |
| HO3-CONTROL | adaptive | 42 | completed | 11,944 tok, 20 min, 4 asg | - | 4 (1 changed, 0 stagnated) | r0: pub 3/3 ok | 3/3 | 8/11 | fail | 0.4 h, 0 |
| HO3-A | direct | - | completed | - | generic repair ×2 (no planner) | 6 (3 changed, 6 stagnated) | r0: pub 2/5 fail<br>r1: pub 2/5 fail<br>r2: pub 2/5 fail | 2/5 | 14/28 | fail | 3.4 h, 0 |
| HO3-B | direct | - | completed | - | - | 1 (1 changed, 0 stagnated) | r0: pub 4/4 ok | 4/4 | 19/26 | fail | 0.1 h, 0 |
| HO3-C | direct | - | completed | - | - | 1 (1 changed, 0 stagnated) | r0: pub 2/2 ok | 2/2 | 13/14 | fail | 0.1 h, 0 |
| HO3-CONTROL | direct | - | completed | - | - | 1 (1 changed, 0 stagnated) | r0: pub 3/3 ok | 3/3 | 6/11 | fail | 0.0 h, 0 |

**Reading:**
- **Adaptive (High → 14B team): 1 of 4 passed** (HO3-C, the cross-module debugging task). **Direct (14B alone): 0 of 4.**
- **The one adaptive pass was not a team result** (audit B2).
  - On HO3-C, 5 of the 7 source lines the workers added are verbatim lines from the 2 fenced code blocks of the High plan, although prompt v3 says "Do not implement the solution". None of those lines occurs in the request.
  - Only one of the five sessions changed anything.
  - The planner never sees repository source, yet it wrote the fix from the request's description, and one worker applied it. That is a pass of the system, but not evidence of adaptive delegation.
  - Counting only passes with at least two substantive planner-assigned sessions and no copied plan code, candidate 3 passed **0 of 4**.
  - In the other three HO3 adaptive runs, 0 of their 199, 94 and 29 added source lines came from the plans.
- **The planner side never failed.** All 8 plan and replan steps answered (4 first plans and 4 replans) in 9 High calls.
  - The first sample of HO3-A's second replan stopped at its fitted budget. Its one resample answered with 486 tokens to spare.
  - Under candidate 2 the same outcome would have ended the run as `planner_failed`, as on HO2-A and HO2-B (§6.2).
- **Hidden tests: adaptive 62/79, direct 52/79.** The adaptive arm scored higher on every task (+2, +5, +1, +2), on HO3-C through the planner-written fix. Both arms passed every public test on HO3-B, HO3-C and HO3-CONTROL, so the gap is behaviour the public smoke tests do not exercise.
- **The three adaptive failures are on the worker and gate side** (J61–J63):
  - **HO3-A:** the 14B team could not build the modules in three rounds. Public tests went 2/5 → 1/5 → 2/5, and 8 of 25 sessions stagnated. The direct session and both of its repair rounds stagnated too (14/28).
  - **HO3-B:** the public tests passed at round 0, but two worker-written tests, a unit test and an integration test, held the team-test gate closed. The closure audit found that both also fail on the reference solution, so the tests were wrong. Each replan assigned a module fix and an integration-test fix, and the failures stayed.
  - **HO3-CONTROL:** nobody wrote tests, the public smoke tests passed, and 3 stated behaviours were missing.
- **Plans add roles that change nothing** (inspector, test runner, verifier, "recovery"): 4 of 5 assignments on HO3-C and 3 of 4 on HO3-CONTROL. They cost wall time, not correctness.
- **Cost:** the adaptive arm took 4.5 to 74 times the direct arm's wall time: HO3-C 4.5×, HO3-A 6.4× (22 h against 3.4 h), HO3-CONTROL 11.7×, HO3-B 74× (8.7 h against 7 min).
- **Both confirmation rounds together** (first attempts on fresh tasks):
  - candidate 2: adaptive 3/5 scored passes, of which HO-R1 and HO2-C were multi-worker passes without plan code; direct 3/6;
  - candidate 3: adaptive 1/4 (0/4 without the planner-written fix), direct 0/4;
  - on the five decomposable tasks (HO-R1, HO2-A, HO2-B, HO3-A, HO3-B), adaptive passed 1/5 and direct 0/5, with hidden tests adaptive 98/134 and direct 91/134. Candidate 2's adaptive HO2-B (10/27, ended by the replan budget) is the only task where direct scored higher;
  - the two rounds ran on different Ollama versions (0.40.22–0.40.23 against 0.40.24), so differences between the candidates also mix a runtime change (audit B1).

**Repeats** (`batches/confirm_c3_2.json`: the same four tasks and frozen flags with seed 43; 2026-12-22 02:09 to 2026-12-23 06:20; Ollama 0.40.24 throughout; no researcher action on the runs; journal J67–J70). These runs finished after the closure audit's cut-off and are checked in the audit addendum.

| Task | Arm | Seed | Status | First plan (High) | Replans (High) | Sessions | Integration gate | Sealed public | Sealed hidden | Sealed | Wall, runtime failures |
|---|---|---|---|---|---|---|---|---|---|---|---|
| HO3-A | adaptive | 43 | completed | 6,321 tok, 9 min, 6 asg | 15,864 tok, 43 min, 4 asg (**resample**: the first sample ended empty after 2,945 tokens); 27,256 tok, 109 min, 1 asg | 12 (10 changed, 2 stagnated) | r0: pub 2/5 fail<br>r1: pub 4/5 fail<br>r2: pub 4/5 fail | 4/5 | 23/28 | fail | 7.5 h, 0 |
| HO3-B | adaptive | 43 | completed | 10,082 tok, 17 min, 2 asg | - | 2 (2 changed, 0 stagnated) | r0: pub 4/4 ok | 4/4 | 17/26 | fail | 0.4 h, 0 |
| HO3-C | adaptive | 43 | completed | 8,358 tok, 13 min, 6 asg | 29,334 tok, 127 min, 1 asg (**resample**: the first sample stopped at its 39,787-token budget after 212 min); 23,599 tok, 80 min, 4 asg | 17 (9 changed, 9 stagnated) | r0: pub 1/2, team 14/21 fail<br>r1: pub 1/2, team 14/21 fail<br>r2: pub 1/2, team 14/21 fail | 1/2 | 11/14 | fail | 17.1 h, 0 |
| HO3-CONTROL | adaptive | 43 | completed | 6,873 tok, 10 min, 6 asg | 6,290 tok, 11 min, 7 asg | 13 (5 changed, 0 stagnated) | r0: pub 3/3, team 7/9 fail<br>r1: pub 3/3, team 9/9 ok | 3/3 | 9/11 | fail | 3.1 h, 0 |

**Reading of both rounds:**
- **Repeats: 0 of 4 passed.** Over both rounds candidate 3 passed **1 of 8** adaptive runs. Counting only passes with at least two substantive planner-assigned sessions and no copied plan code, it passed **0 of 8**. The one pass, HO3-C with seed 42, did not repeat.
- **The total is stable, single tasks are not.** Hidden tests were 62/79 and 60/79. Between seeds, HO3-A moved by +7, HO3-B by −7, HO3-C by −3 and HO3-CONTROL by +1.
- **Against direct (52/79, one sample per task):** the adaptive total is higher in both rounds. By task, the mean of the two adaptive runs is above direct on HO3-A, HO3-B and HO3-CONTROL and slightly below it on HO3-C (12.5 against 13). Direct was not repeated, so its own variance is unknown and the comparison is descriptive. The repeats took 2.2 to 176 times the direct arm's wall time.
- **Planner reliability holds.** Over both rounds, all 17 plan and replan steps answered, in 20 High calls. Without the three resamples, three of the eight runs would have ended as `planner_failed` (audit C4).
- **The failures are on the worker and gate side:**
  - **HO3-B:** a 2-assignment plan had no test writer. The public gate passed at round 0 with 9 hidden failures.
  - **HO3-CONTROL:** the team wrote tests and the gate passed all of them, and 2 hidden behaviours were still wrong. A harness bug left 23 of this run's 28 worker test runs without feedback (§8.8), so it is weaker evidence about the workers than the other repeats. Its gate and sealed result are not affected.
  - **HO3-C:** both public tests passed after the second session, then a later round-0 session broke one. Two replans and 7 more sessions did not recover it. The host does not protect a good intermediate state (J69).
- **Plan code:** 8 of 141 added source lines on HO3-A came from code blocks in its plans, and none on the other three.

### 6.4 Candidate 4 (decision model, diagnosis, cheap fix rounds; confirmed on a fourth sealed set)

Candidate 4 (`FROZEN_CANDIDATE_4.json` `ed53c521…`, frozen 2026-12-28) is candidate 3 plus the changes of J77–J88 (§2). It was developed on DEV-BILLING, HO2-A and HO2-B, where its last version passed 2 of 3 runs (HO2-B 27/27 in 1.1 h, DEV-BILLING 24/24 in 0.7 h, HO2-A 25/28 in 1.2 h; J89). Over all its versions it passed 2 of 8 counted development runs (table in §4). The fourth sealed set was written by an independent agent and stayed unread until all 12 runs were done. The session log confirms this from 2026-12-26 20:55 on; for the 20 hours before, in which the set was written and copied, that log is no longer available (audit C6). All of them ran on Ollama 0.40.24; `freeze.py verify --candidate 4` passed before and after (journal J89–J92). Audit part 3 reproduced all 12 results.

| Task | Adaptive, seed 42 | Adaptive, seed 43 | Direct, one 14B worker |
|---|---|---|---|
| HO4-A | 5/5, 25/28, 0.6 h | 5/5, 26/28, 0.7 h | 4/5, 20/28, 0.7 h |
| HO4-B | 3/5, 15/30, 16.7 h | 3/5, 14/30, 12.5 h (`planner_failed`) | 2/5, 15/30, 1.3 h |
| HO4-C (debugging) | 3/3, **14/14 pass**, 2.6 h | 3/3, **14/14 pass**, 3.5 h | 1/3, 4/14, 0.4 h |
| HO4-CONTROL | 3/3, 6/11, 0.5 h | 3/3, 6/11, 0.6 h | 3/3, **11/11 pass**, 0.03 h |
| Sum | 14/16, 60/83, 20.4 h | 14/16, 60/83, 17.3 h | 10/16, 50/83, 2.4 h |

(Public tests, hidden tests, wall time.)

- **2 of 8 adaptive runs are sealed passes, and none is a genuine team pass.** HO4-C with seed 42 has 11 of 18 added lines from the plan. With seed 43 the task needs three coupled edits. gpt-oss Low's diagnosis named the root cause, which no plan and none of the 12 earlier sessions had found, and described two of the edits closely enough to be typed in; one host-created repair session did so. Only the third edit came from a planner-assigned worker (audit C1). J92 had first counted this run as a team pass.
- **The result repeats.** Both rounds give 14/16 public and 60/83 hidden tests, with the same task passed.
- **Whole system against one worker:** 10 more hidden tests of 83, all from HO4-C. Without that task both have 46 of 69. Before the diagnosis named the faulty file, the two HO4-C teams stood at 5 and 4 of 14, where the single worker ended at 4. **What helped is the diagnosis, not the team, as far as these runs show.** One worker with the diagnosis is the missing control (audit C2). On the control task the system is worse in both runs, 6 of 11 against 11 of 11. It takes 8.5 and 7.2 times the wall time.
- **Why the control fails:** one slice takes the wrong end of a sorted list. The request tests found the fault in both runs, but the fix workers only re-sent their code, because the diagnosis step serves failing given tests, not these findings. In a pilot outside candidate 4 the same brief with a diagnosis fixed both runs, 6 to 11 of 11 (J92).
- **Why HO4-B fails:** the public tests never passed. No diagnosis led to a complete fix, and four High replans (6.1, 6.5, 1.5 and 8.0 h) changed little. Three of them needed a second sample after the first had stopped at its budget, and one of those gave no answer either.
- **Development overstated it.** 2 of 3 development runs passed, against 2 of 8 here.

## 7. Local comparisons (Track C)

All items of `batches/trackc_c3_1.json` finished between 2026-12-23 06:20 and 2026-12-25 15:06 on Ollama 0.40.24, on candidate 3's frozen package (journal J71–J78). They use development tasks only, one run per cell. Differences of a few hidden tests are within the variation seen between identical runs (up to 9 of 27, J58), so these are observations, not rates. Plan replays are listed apart from fresh runs.

**Fresh end-to-end runs** (worker `qwen2.5-coder:14b` unless stated)

| Run | Task | Public | Hidden | Sealed | Sessions (stagnated) | Wall |
|---|---|---|---|---|---|---|
| direct, one worker | DEV-BILLING | 4/5 | 15/24 | fail | 4 (1) | 49 min |
| generic team, no planner | DEV-BILLING | 2/5 | 8/24 | fail | 9 (8) | 5.0 h |
| adaptive, High (seed 43) | DEV-BILLING | 5/5 | 22/24 | fail | 18 (10) | 26.8 h |
| adaptive, Medium | DEV-BILLING | 5/5 | 22/24 | fail | 12 (4) | 6.5 h |
| adaptive, Low | DEV-BILLING | 5/5 | 21/24 | fail | 5 (0) | 25 min |
| adaptive, High, **7B** worker | DEV-BILLING | 1/5 | 16/24 | fail | 25 (12) | 13.8 h |
| direct, one worker | DEV-CONTROL | 3/3 | 9/9 | **pass** | 1 (0) | 90 s |
| generic team, no planner | DEV-CONTROL | 3/3 | 9/9 | **pass** | 3 (0) | 120 s |
| adaptive, High | DEV-CONTROL | 3/3 | 9/9 | **pass** (5 of 11 added lines from the plan) | 4 (0) | 12 min |
| forced team of ≥ 3, High | DEV-CONTROL | 3/3 | 9/9 | **pass** | 7 (0) | 35 min |
| adaptive, High | DEV-IMPORT | 5/5 | 23/26 | fail | 4 (0) | 1.7 h |

**Replays of one stored High plan** (probe A13, DEV-BILLING, round 0 only)

| Worker | Dispatch | Public | Hidden | Wall |
|---|---|---|---|---|
| Qwen 2.5-Coder 1.5B | host | 1/5 | 2/24 (all 10 sessions lost to the reply format) | 52 s |
| Qwen 2.5-Coder 3B | host | 4/5 | 22/24 | 47 s |
| Qwen 3.5 2B, thinking off | host | 3/5 | 14/24 | 159 s |
| Qwen 3.5 2B, thinking on | host | 2/5 | 13/24 | 486 s |
| Qwen 2.5-Coder 7B (J26, Ollama 0.40.22) | host | 3/5 | 15/24 (6 of 21 worker test runs blind, §8.8) | 856 s |
| Qwen 2.5-Coder 14B (J27, Ollama 0.40.22) | host | 5/5 | 23/24 | 861 s |
| Qwen 2.5-Coder 14B | free delegation | 2/5 | 8/24 | 211 s |

**Planner-only effort probes** (9 items; prompt v3, one sample each): every probe answered. On DEV-BILLING only High gave each of the four modules an owner; on DEV-IMPORT Medium did so too, and on DEV-DEBUG High named the fewest. Table in J71.

**Answers to the five questions**

1. **Does planning help?** Not shown. On the harder task one run each gave 22/24 against 15/24 for one worker and 8/24 for a generic team, but identical runs can differ by up to 9 tests (audit C11). On the control, no: every arm passes, and the plan alone takes six times the direct run.
2. **Does effort matter?** Not measurably for the result here: Low 21, Medium 22 and High 22 of 24. It matters for cost, mostly through worker-written tests: the Low plan assigned none and finished in 25 minutes, while wrong tests kept the Medium and High gates closed (J74). High writes the most complete first plan; candidate 3 does not turn that into a better outcome.
3. **Which worker is sufficient?** None reliably. The 14B is the only size with a multi-worker sealed pass. The 3B's 22/24 at about 70 times the 14B's generation speed is one replay and needs repeats. The 7B's results are not clean evidence, because the harness bug of §8.8 affected two of its runs. Qwen 2.5-Coder has no thinking control (N/A); for Qwen 3.5 2B, thinking on or off made no useful difference.
4. **Is the plan being followed?** Only when the host dispatches it. The same plan gave 23/24 with host dispatch and 8/24 with free delegation, where the root worker never delegated, wrote one module and stopped (J75).
5. **Does replanning help?** Sometimes. Hidden tests by round: Low 21 → 21 (the replan fixed the failing public test and lost nothing), Medium 16 → 22 → 22, IMPORT 23 → 23, High 20 → **15** → 22, 7B 19 → 20 → **16**. The planner usually diagnoses correctly, but a round can also lose working code, because the host keeps the latest workspace instead of the best one.

**What decided these runs was worker-written tests.** They were wrong in every run that had them (8 of 47, 3 of 11, 1 of 5, 11 of 17 and 3 of 5 cases). In the High run on DEV-BILLING a worker changed a correct tax rate to satisfy its own wrong test. Restoring that one value makes the final workspace pass 24/24; this is a diagnosis, not a result (J72).

## 8. What still fails, and why

Each mechanism below was observed in the traces of a named run; the journal entry has the evidence.

1. **High's output length varies widely between samples of the same input, and replans are the long calls.**
   - Under candidate 1's 16,384-token budget, 3 of 7 held-out plan and replan calls reasoned past the cap and returned nothing (HO-A plan, HO-B and HO-D replans; J29–J32).
   - With the same messages and seed, the output can differ even when the request is identical. Three identical HO-B plan requests (same messages, seed 42, T 1.0, `num_predict` 30,699) returned three different plans of 6,449, 8,804 and 7,881 tokens (audit A5). Only some pairs reproduced exactly (HO-D with candidate 1 vs `c2_D`; A10 vs the High → 7B run; A13 vs the combined run). So seed determinism is only approximate on this host (J36, J38).
   - Under candidate 2's fitted budget (at most 30,720 at a 32,768 context), every first plan answered: 10 of 10 in runs plus the HO-A probe, up to 18,763 tokens. But only 3 of 5 replans did (J45–J48). Replans carry 4.5–8.3k tokens of plan, outcomes and evidence, so their fitted budget shrinks to 21–27k, while they need 3k to over 39k tokens.
   - They are not looping: their reasoning compresses like ordinary reasoning (0.22–0.27) with 0.3–14 % repeated lines, against 0.036 and 97 % in the temperature-0 loop (J9, J49).
   - On the replan bench, a 49,152-token context let 2 of 3 replans that had run out of budget answer (J52). The bench ran on Ollama 0.40.23, while the recorded replans it re-sent ran on 0.40.22 (HO2-A) and 0.40.23 (HO2-B), so that comparison also crosses a runtime version (audit B1).
   - The remaining one (HO2-A, round 2) gives the replanner only assertion differences on 4 worker-written tests. It cannot see the test inputs or the code, so it cannot decide whether the code or the test is wrong. It reasoned to 39,129 tokens; with a briefer prompt (r5) it stopped with an empty answer (J52, J53).
   - Candidate 3 adds the larger context and one resample of an over-budget or empty plan/replan. On the third sealed set every plan and replan step answered: 8 first plans and 9 replans in 20 calls. Three replans answered through the resample, two after a stop at the budget and one after an empty answer (§6.3).
2. **Executable checks from the planner model are either wrong or unaffordable.** On a check bench of 18 development briefs scored against reference solutions (J36–J37):
   - medium and low effort wrote at least one wrong check in 5–10 of 18 briefs under every prompt (k2–k4). The slips are arithmetic on stated formulas, behaviour the request does not state, and confused output formats; fresh calls reproduce the recorded errors;
   - High answered only 3 of 8 calls (on 7 distinct complex briefs) within 16k–30k tokens, at up to 2 hours each.

   Wrong gating checks had stalled owners and forced replans on held-out tasks (HO-B, HO-C). Candidate 2 therefore has no planner checks.
3. **A weak integration gate ends runs early.**
   - With only the 3–5 public smoke tests as the gate, a team can pass integration with half of the hidden behaviour wrong. HO-B passed 4/4 public tests with 15/28 hidden, while the team's own tests were failing in exactly the broken areas (J39). Candidate 2 therefore gates on the team's tests as well.
   - That works only when someone writes tests, and whether a plan assigns a test writer varies between samples. Under candidate 3, HO2-B's plan had none: the public gate passed with 4 hidden failures (J56). The same happened on the held-out runs HO3-CONTROL with seed 42 (8/11, J63) and HO3-B with seed 43 (17/26, J68).
   - Tests that are written and pass can still miss part of the request: HO3-CONTROL with seed 43 passed 9/9 team tests and failed 2 hidden ones (J70).
   - The opposite failure also occurs. On HO3-B two worker-written tests, a unit test and an integration test, held the gate closed for both replans while the public tests passed. Both also fail on the reference solution (audit Part 2, check 8), and the workers fixed neither (24/26, J62).
   - Workers do not write the tests their briefs ask for, even with an explicit prompt rule (w4, J58).
   - When the host forces each code writer to write checks at its first DONE (t1), 24–44 % of the check cases are wrong against the reference. Owners then rewrite correct code to satisfy them, or stall (J59–J60).
   - So on this hardware, every local source of gating tests has been measured as either absent or unreliable (§8.2 for the planner model as check writer).
4. **The worker is the capability bottleneck.** Qwen 2.5-Coder 7B breaks exact multi-rule modules even with correct briefs and checks (J27). 14B is sufficient for most modules, but:
   - it stalls on some algorithmic ones (glob matching, TF-IDF ranking);
   - it repeats byte-identical code at low temperature (J32);
   - it writes files back unchanged as a copy loop that no sampling change breaks (J40);
   - on HO3-A no run built all the modules: two adaptive teams over three rounds each (16/28 and 23/28) and the direct session with both repair rounds (14/28; J61, J64, J67);
   - later sessions can undo working code. On HO3-C with seed 43 both public tests passed after the second session, a later session in the same round broke one, and the run never recovered. The host keeps the latest workspace, not the best one (J69);
   - the same plan dispatched twice with the same worker flags scored 23/27 and 14/27 hidden on HO2-B (J58).

   What did help: a High replan with a natural-language algorithm description turned a twice-failed module into a 3-turn fix (J35).
5. **Plan allocation flaws.** The planner sometimes:
   - leaves an existing module unallocated (HO-B, candidate 1);
   - adds an overlapping setup role that owns every module, so one worker writes everything and the owners regenerate identical code (HO-B, J39);
   - adds roles that change nothing (inspector, test runner, verifier, "recovery"): 4 of 5 assignments on HO3-C and 3 of 4 on HO3-CONTROL (J63). They cost wall time, not correctness;
   - writes fix code in fenced blocks although the prompts say "Do not implement" (audit B2).
     - On HO3-C, 5 of the 7 source lines the workers added are verbatim plan lines, and the run's pass came from them (§6.3).
     - In development HO2-A, 14 of 96 added lines came from code blocks in its replans.
     - In the seed-43 repeat of HO3-A, 8 of 141 added lines came from code blocks in its plans (J67); that run failed.
     - The other 14 adaptive runs checked copied no plan lines, although several of their plans also carried code blocks. They are the development BILLING success, candidate 1's HO-CONTROL pass, the five scored candidate-2 confirmation runs, development HO2-B under candidate 3, the first attempts on HO3-A, HO3-B and HO3-CONTROL, and the repeats on HO3-B, HO3-C and HO3-CONTROL;
   - writes its ownership field in a layout the reader missed (fixed in J40, verified on all 115 stored scopes; a second layout fixed in J51, where a regression over 34 stored plans changed 2 parses, both corrections).
6. **Host limits, not task outcomes:**
   - the 14B ran at 0.3–4 tokens/s, with up to 43 minutes per worker turn (2,598 s on HO3-B, which only candidate 3's higher ceiling allows). **The main cause was found late (J84):** Ollama's model server keeps the state of finished conversations in RAM, up to 8 GB on this 15 GB host, and pushes the model out of memory. Its log shows a median of 2.1 tokens/s right after a load, 3.75 with up to 1.5 GB in this cache and about 1.0 above 3 GB; within one load, the 14B was slower above 3 GB in 19 of 19 cases (audit C9). **Wall times of 14B runs with several sessions before J84 are inflated by this;** scores are not affected. Candidate 4 reloads the model before each session, with a new GPU placement introduced at the same time, and runs at 2–4 tokens/s;
   - High plans take 10–60 minutes; replans up to 4.3 hours at the 49k context;
   - one CUDA out-of-memory error occurred under candidate 1 (HO-C) and one under candidate 2 (HO2-A), which candidate 2 retried successfully;
   - at under 2 tokens/s, maximal 4,096-token worker replies crossed the transport's default worker ceiling (2,348 s) and became runtime errors (HO-CONTROL s43, direct HO2-B; J46, J48). Candidate 3 sets the ceiling to 9,000 s; the 300 s no-stream stall timeout still catches hung calls;
   - the host was interrupted three times: an agent restart killed an attached batch (J34), the user restarted the machine (J44), and a blue screen (bugcheck 0xD1, a kernel-driver fault) stopped it during a 14B worker session (J55). Batches now run detached, and every step is checkpointed, so an interruption costs idle time until the next resume, not finished work;
   - the Ollama app updates itself at its next start once an update has been downloaded, so each of the two host restarts also changed the runtime (0.40.22 → 0.40.23 → 0.40.24; audit B1). Runs before candidate 4 do not record the runtime version; it is reconstructed from Ollama's logs. The model digests did not change.
7. **Isolation is by path, not by operating system (audit A13).** Worker READ/WRITE actions are confined to the workspace (`safe_relpath`, `resolve_in`). But test code that workers write and run through RUN_TESTS executes with the host user's file access, so it could in principle read the sealed fixtures in the checkout. The audit found no sign of this: no worker reply or final file mentions fixture paths, the sandbox root, the repository path, parent traversal, directory listings or absolute-path opens, and no sealed string appears in any model input. An OS-level sandbox for worker test runs would close this gap.
8. **A harness bug blinded workers in 3 of 70 runs (J76).** When a worker creates a test file with the same filename as a public test in another folder, pytest refuses to load both, and every full test run the workers make from then on returns one loading error instead of results. Affected: `exp8_dev_replayA13_BILLING_q7b_r1` (6 of 21 worker test runs), the confirmation repeat `exp8_c3_adaptive_high_ho3_control_q14b_r2` (23 of 28) and `exp8_tc3_replan_BILLING_high_q7b_r1` (57 of 93). The gates and the sealed scoring run test files separately and are not affected. The bug is part of the frozen candidate 3 and is fixed only after its runs are complete.

9. **Candidate 4's checks also raise false alarms, and its deadlocks move.**
   - The request tests misread an ambiguous sentence on HO2-B, and the blind confirmation, by the same model, repeated the mistake. Two correct behaviours were lost through the High replan that followed (J87). Such findings no longer lead to a replan, and a session that breaks a met rule is undone.
   - A worker that re-sends its code on a confirmed finding stays stuck, because that path has no diagnosis (HO4-CONTROL, both runs; J92).
   - Of 146 recorded 14B sessions that repeated themselves, 6 later passed more tests, for 78.5 further hours (J84).
   - The undo rule counts passing given tests, so in a bug that needs several edits at once it can remove a correct one. On HO4-C with seed 43 it removed the right `account.py` edit five times. After an undo the diagnosis gets the same input and gives the same answer (audit C12).
   - The word filter lets any quote from the program through, even when the diagnosis names it as the fix. With this exemption the fix-step bench of J86 reached 12 of 21 against a bar of 11; stricter readings give 11 or 10 (audit C8).
10. **A plan can make a simple task worse.** On HO4-CONTROL one worker with the original request passes in 2 minutes. Both runs of the system fail 5 of the 11 hidden tests, one of them after a wrong hint in the plan (J92). Direct ran once, so this is an observation, not a rate.

## 9. Configuration you can use

- **Which one to use.** For a small change to one file, use one worker (`--arm direct`): it was as good or better on every control task except the third set's, and takes minutes. For a bug that one worker does not find, use `--preset candidate4`: it solved the one such held-out task in both runs. **For work across several modules do not expect a complete result:** candidate 4 passed 0 of 4 held-out runs of that kind, and candidates 2 to 4 together 1 of 11 (audit C3). Check every result.
- **Models.** One model is resident at a time.
  - Planner: `gpt-oss:20b` with `think: "high"`, temperature 1.0, a 49,152-token context, and an output budget fitted to the context left after the prompt (at most 45,056). A plan or replan that stops at its budget or ends without a visible answer is re-sampled once with a new seed.
  - Worker: `qwen2.5-coder:14b` with a 16,384-token context, 4,096 tokens per reply, T 0.2 and top_p 0.9. A worker without progress samples at T 0.7 and top_p 1.0.
- **Commands** (all flags are in `README.md`; the preset is the frozen candidate 4, `freeze.CANDIDATE_FLAGS["4"]`):
  - a development task: `python -m experiments.local_adaptive run --task <task> --arm adaptive --run-id <id> --preset candidate4`;
  - your own repository: `python -m experiments.local_adaptive submit --repo <path> --request-file <file> --run-id <id> --preset candidate4`. Your repository's public tests are the integration check, and the tests the workers write join the gate;
  - after an interruption: `resume --run-id <id>`. Finished steps are reused, and an interrupted worker session continues from its transcript.
- **Do not use a 7B worker for multi-module tasks.** Every 7B multi-worker run failed the sealed tests (§1, goal 2).
- **Runtime version.** The experiment ran on Ollama 0.40.22–0.40.24 with unchanged model digests. The Ollama app installs a downloaded update at its next start. When you compare runs, check `GET /api/version` before each batch and keep the version fixed.
- **Speed on this laptop.** Reload the 14B before each session (candidate 4 does): the server's prompt cache, not only desktop applications, had slowed it to about 1 token/s (§8.6). Free RAM still helps. Candidate 4's runs on unseen tasks took 0.5–3.5 hours when no more than one High replan was needed and 12.5–16.7 hours when the given tests kept failing. For candidate 3: at the 49k context a High plan took 16–62 minutes, and a High replan up to 4.3 hours; a resampled replan costs twice that (HO3-A: 3.4 h + 3.4 h). Candidate 3's adaptive runs on the held-out tasks took 0.4–22 hours.
- **When a run ends `planner_failed`.** A High plan or replan that cannot answer within its budget, even after its resample, ends the run, but the workspace keeps everything the workers completed. The public and team test results show how far it got (candidate 2 on HO2-A: 23/28 hidden).
- **Expected success rate:** low. On unseen tasks candidates 2 to 4 fully passed 6 of 21 runs, candidate 3 1 of 8 and candidate 4 2 of 8 (one task, twice). Expect about three quarters of the hidden behaviour to work (77 % for candidate 3, 72 % for candidate 4) and check the result yourself. For a small, single-module change, use one direct 14B session: it is faster and passes at least as often (§6.4, §7).
