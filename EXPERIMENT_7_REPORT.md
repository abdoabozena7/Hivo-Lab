# Hivo Lab — Experiment 7 Report · Adaptive Prompt Generation & Reasoning-Budget Diagnostics

All numbers below are **measured** from `results/adaptive_prompting/exp7.db` (13 runs: 11 confirmatory/diagnostic — 2 dev pilots, 6 Study 1 held-out, 3 Study 2 — plus 2 exploratory) and recomputed by the frozen analysis engine (`experiments/adaptive_prompting/analysis.py`, manifest `7c0ec805d79f294bc1155092c29f16dcce226b1e0e4f0c6e11c393bbef491bb0`). Sections label **Measured**, **Interpretation**, and **Recommendation** separately. Nothing here is simulated or projected. The frozen protocol is [EXPERIMENT_7_PROTOCOL.md](EXPERIMENT_7_PROTOCOL.md). The independent audit, [EXPERIMENT_7_AUDIT.md](EXPERIMENT_7_AUDIT.md), reproduced every headline number and signed off with corrections; all of its required corrections are applied in this version (see §6.11–§6.13).

---

## 1. One-Page Verdict

**Question.** Does a tailored prompt written by a task-only planner (**Arm C**) and pasted verbatim into an autonomous multi-agent coding agent yield more verified completions, faster or with less supervision, than pasting the raw task (**A**) or a strong reusable instruction (**B**)?

**Answer: no demonstrated benefit.** The frozen decision rules return `inconclusive_mixed` for correctness and `no_speed_improvement` for speed in **both** execution profiles; supervision is tied at zero.

| Held-out, `downstream_matched` | **Frontier** (codex-cli 0.169.0 · `openai/gpt-6.2-sol`) | **Local** (Ollama 0.40.22 · `gpt-oss:20b`, low effort) |
|---|---|---|
| Passed / evaluable · A · B · C · D · E | 24/24 · 23/24 · 24/24 · 11/12 · 10/12 | 6/16 · 3/16 · 4/16 · 2/12 · 2/12 |
| **C vs A** (paired Δ, task-clustered 95% CI) | **+0.00 pp** [0.00, 0.00] · 24 pairs · 0 W / 0 L | **−12.50 pp** [−45.83, +20.83] · 16 pairs · 2 W / 4 L |
| **C vs B** | **+4.17 pp** [0.00, +12.50] · 1 W / 0 L | **+12.50 pp** [−8.33, +37.50] · 2 W / 1 L |
| **D vs C** | −8.33 pp [−25.00, 0.00] · 0 W / 1 L | −8.33 pp [−33.33, +16.67] · 1 W / 2 L |
| C − A paired wall time | **+38.5 s** [34.1, 42.7] (C reliably slower) | +6.6 s [−32.5, +40.6] |
| Successful tasks / hour · A · B · C | **73.3** · 59.6 · 41.1 | **7.25** · 3.83 · 4.58 |
| Help requests / human interventions | 0 / 0 in all 96 scored cells | 0 / 0 in all 96 scored cells |

1. **The user's workflow was reproduced mechanically on Frontier.** A fresh, tool-less, read-only planner session (`gpt-6.2-sol`, medium effort, empty directory, no repository access) wrote one prompt per task; its exact bytes were the only user input to a fresh `codex exec` session with native multi-agent tools (`spawn_agent`, `send_message`, `wait_agent`) in a separate per-trial workspace (isolation limits in §2 and §6.12). Handoffs were byte-identical in **24/24** C and **12/12** D cells (SHA-256 verified), with **0** lost requirements. The planner is the ChatGPT model family reached through `codex-cli`, **not** the `chatgpt.com` UI.
2. **Which strategy worked best.** *Frontier*: every arm sat at or near the ceiling; the raw task (A) tied C on correctness while being the fastest and cheapest (C used **+64% tokens per task** and **+38.5 s**). *Local*: A was best overall (6/16); C was nominally best on `localized_fix` (3/4 vs A 1/4) but lost every `multi_file_contract` attempt (0/4 vs A 4/4); no arm solved any `independent_workstreams` task.
3. **Tailoring vs a strong generic prompt.** C vs B is positive in both profiles (+4.17 pp, +12.50 pp) but every interval includes 0. Under the pre-registered rule ("evidence for tailoring requires C to improve on B"), this is **directional, not demonstrated**.
4. **Context-aware planning (D) never beat task-only planning (C).** On Frontier its single loss was a scope-rule rejection caused by a design directive the planner added (§5.2).
5. **The strict-JSON organization (E) still fails at admission**: Frontier 2/12 `invalid_schema` (a strong model wrote valid prose into a field typed differently), Local 2/12 `invalid_plan`. Natural-language handoff (C/D) had **0** admission failures.
6. **Reasoning study (Study 2).** At T = 0, `gpt-oss:20b` with **high** effort produced **0 visible answers in 24/24 cells** — including 8,192-token caps at 1,500 s and 12,288-token caps at 2,100 s with no silent clipping. Every relaxed cell ended by `length`: the whole allowance was consumed by hidden reasoning. **Medium** needs ~2.1–2.8k tokens (fails at the Experiment 6 cap of 1,536; 4/4 visible and JSON 2/2 admitted at 8,192). **Low** always answered (100% visible; blinded reviewer judged 8/8 natural-language plans useful). Experiment 6's zero-plan result is therefore **not** a 150 s-timeout or JSON-format artifact. An **exploratory** probe outside the frozen protocol changed only the temperature to 1.0 (OpenAI's recommended gpt-oss sampling): high effort then produced one complete plan (AP-D03 NL: natural stop at 7,806 tokens after 838 s, deterministic rubric 6/6), while AP-D01 NL and JSON still exhausted 8,192 tokens. Greedy decoding may contribute to the failure, but 1/3 vs 0/4 in the identical T = 0 condition is far too small a sample to separate (one-sided Fisher p = 0.43).
7. **Supervision:** zero help requests and zero human interventions in all 192 scored Study 1 cells. Automated repairs differed (Frontier C: 25; A/B: 0).
8. **Still uncertain:** the Frontier contrast is ceiling-limited (24/24 both-pass for C vs A), and Frontier executors had no enforced filesystem sandbox with no retained command traces (§6.12), so a leak cannot be ruled out; it would lift all arms, not favor C. Local samples are small (12 tasks, 16 pairs), and runtime non-determinism means a fixed seed does not reproduce generations (1/18 identical planner outputs). Repeats were reduced by the frozen capacity schedule (Frontier 96/180 cells, Local 72/180).

---

## 2. What Was Run

| Run ID | Study | Profile | Design | Cells | Window (UTC) |
|---|---|---|---|---|---|
| `exp7_pilot_local_v1` | S1 dev pilot | Local | A–E × AP-D01..D03 | 15 | 12-14 16:12–16:41 |
| `exp7_pilot_frontier_v1` | S1 dev pilot | Frontier | A–E × AP-D01..D03 | 15 | 12-14 16:41–16:56 |
| `exp7_study2_main` | S2 | Local | Exp 6 control 6 + deadline contrast 12 + 3×3×2 sweep 36 | 54 | 12-14 17:01–19:33 |
| `exp7_study2_high_relaxed_deadline` | S2 supplement | Local | high × 8,192 × NL/JSON × AP-D01/D03 @ 1,500 s | 4 | 12-14 19:41–20:37 |
| `exp7_study2_high_maxctx_probe` | S2 supplement | Local | high × 12,288 × NL/JSON × AP-D01 @ 2,100 s | 2 | 12-14 20:37–21:32 |
| `exp7_s1_frontier_heldout_r1` | S1 held-out | Frontier | A–E × AP-H01..H12, trial 1 | 60 | 12-14 19:40–20:49 |
| `exp7_s1_frontier_heldout_abc_r2` | S1 held-out | Frontier | A–C × AP-H01..H12, trial 2 | 36 | 12-14 20:49–21:28 |
| `exp7_s1_frontier_heldout_total_matched` | S1 held-out | Frontier | C, D `total_matched` | 24 **unavailable** | 12-14 21:28 |
| `exp7_s1_local_heldout_s42` | S1 held-out | Local | A–E × AP-H01..H12, seed 42 | 60 | 12-14 21:32 – 12-15 00:07 |
| `exp7_s1_local_heldout_total_s42` | S1 held-out | Local | C, D × AP-H01..H12 `total_matched`, seed 42 | 24 | 12-15 00:07–01:03 |
| `exp7_s1_local_heldout_abc_s43` | S1 held-out | Local | A–C × AP-H01/H04/H07/H10, seed 43 | 12 | 12-15 01:03–01:50 |
| `exp7_study2_exploratory_high_t1_nl` / `_json` | S2 **exploratory** | Local | high × 8,192 × T = 1.0 @ 1,500 s | 2 + 1 | 12-15 01:52–02:44 |

- **Profiles are never pooled.** Frontier pairs on `(case_id, trial)` without seed control (codex-cli exposes none); Local pairs on `(case_id, seed)`.
- **Preserved records:** Experiment 7 data lives only in its own database and gitignored raw directory. At Experiment 7 start, `results/hivo_lab.db` held 46 runs and `results/runs/` 46 exports: the 45 research runs plus `a80207c87826`, a `tool_calling` smoke run written by the pre-existing live-server test (`tests/test_server.py::test_real_single_case_run_and_sse_stream_via_api`) during the Experiment 6 session. My two full regression-suite runs (§7) appended two more such runs (`aed74f0b3da3`, `46f96c6f6a5d`, 12-15 04:45 and 04:53 local), which the audit caught. After the audit they were removed, with a backup kept outside the repository. Afterwards the store holds exactly its pre-Experiment-7 state: 46 runs, 46 exports and 1,105 checkpoints, with every remaining payload byte-identical before and after the removal.
- **Isolation (corrected after audit):** Frontier planner and executor sessions ran in per-trial directories under `D:\projects\Ai\_hivo_exp7_sandbox` with a scrubbed environment and a per-trial `CODEX_HOME` disabling host skills, rules, plugins, apps and web search; preflight had caught `codex` inheriting the host `harrtest` skill before any scored run. However, **the executor ran with `codex exec -s danger-full-access`**, so filesystem access to the sibling checkout (including `cases.py`, which holds the hidden tests) was not technically prevented, and its `py_env` junction points into the checkout's `.venv`. Executor command traces were parsed for metrics and then deleted with each sandbox, so non-access **cannot be verified** from retained evidence. No retained output contains hidden-test content or host paths (audit F09–F11); see the post-hoc probe in §6.12. **Local executor workspaces were temporary directories inside the checkout** (`hivo_exp7_ws_*`). The local agent could reach them only through path-confined tools, and 0 escape attempts occurred in 1,278 local tool events. Frontier planners were read-only, tool-less sessions in empty directories (`planner_isolation_verified` in 36/36 Frontier planner calls; 88/88 across both profiles).

---

## 3. Study 1 — Paired Results

### 3.1 Yield and failure stages (held-out)

Theoretical grid: 12 tasks × 5 arms × 3 repeats = 180 cells per profile. The frozen capacity schedule (Protocol §5) executed a subset; the rest are **unrun**, not failed.

| Profile · budget | Arm | Planned (frozen) | Attempted = evaluable | Passed | Failed | Unavailable | Enforced timeout | Invalid plan | Worker failure | Failed verification |
|---|---|---|---|---|---|---|---|---|---|---|
| Frontier · downstream | A | 24 | 24 | 24 | 0 | 0 | 0 | 0 | 0 | 0 |
| | B | 24 | 24 | 23 | 1 | 0 | 0 | 0 | 0 | 1 |
| | C | 24 | 24 | 24 | 0 | 0 | 0 | 0 | 0 | 0 |
| | D | 12 | 12 | 11 | 1 | 0 | 0 | 0 | 1 (scope rule) | 0 |
| | E | 12 | 12 | 10 | 2 | 0 | 0 | 2 | 0 | 0 |
| Frontier · total_matched | C, D | 24 | 0 | — | — | **24** | — | — | — | — |
| Local · downstream | A | 16 | 16 | 6 | 10 | 0 | 5 (executor) | 0 | 1 | 4 |
| | B | 16 | 16 | 3 | 13 | 0 | 4 (executor) | 0 | 3 | 6 |
| | C | 16 | 16 | 4 | 12 | 0 | 7 (**3 planner**, 4 executor) | 0 | 0 | 5 |
| | D | 12 | 12 | 2 | 10 | 0 | 4 (**3 planner**, 1 executor) | 0 | 1 | 5 |
| | E | 12 | 12 | 2 | 10 | 0 | 0 | 2 | 2 | 6 |
| Local · total_matched | C | 12 | 12 | 3 | 9 | 0 | 2 (executor) | 0 | 6 | 1 |
| | D | 12 | 12 | 4 | 8 | 0 | 1 (planner) | 0 | 4 | 3 |

Unrun: Frontier 84/180 downstream cells (D, E trial 2; all arms trial 3); Local 108/180 downstream cells (seed 43 beyond 4 tasks; seed 44). A **planner timeout** means the local planner did not return a prompt within its 120 s call limit, so no executor ran (C: AP-H09@42, AP-H10@42, AP-H10@43; D: AP-H07@42, AP-H09@42, AP-H10@42; D total: AP-H12@42).

### 3.2 All paired contrasts (treatment − base, task-clustered bootstrap, 10,000 resamples, seed 20261214)

| Contrast | Frontier Δ pp [95% CI] | Frontier W / L / both-pass / both-fail | Local Δ pp [95% CI] | Local W / L / both-pass / both-fail |
|---|---|---|---|---|
| **C vs A** | 0.00 [0.00, 0.00] | 0 / 0 / 24 / 0 | −12.50 [−45.83, +20.83] | 2 / 4 / 2 / 8 |
| **C vs B** | +4.17 [0.00, +12.50] | 1 / 0 / 23 / 0 | +12.50 [−8.33, +37.50] | 2 / 1 / 2 / 11 |
| D vs C | −8.33 [−25.00, 0.00] | 0 / 1 / 11 / 0 | −8.33 [−33.33, +16.67] | 1 / 2 / 1 / 8 |
| D vs B | −8.33 [−25.00, 0.00] | 0 / 1 / 11 / 0 | 0.00 [−33.33, +33.33] | 2 / 2 / 0 / 8 |
| B vs A | −4.17 [−12.50, 0.00] | 0 / 1 / 23 / 0 | −25.00 [−54.17, 0.00] | 1 / 4 / 2 / 9 |
| C vs E | +16.67 [0.00, +41.67] | 2 / 0 / 10 / 0 | +8.33 [0.00, +25.00] | 1 / 0 / 2 / 9 |
| D vs E | +8.33 [−16.67, +33.33] | 2 / 1 / 9 / 0 | 0.00 [−25.00, +25.00] | 1 / 1 / 1 / 9 |
| A vs E | +16.67 [0.00, +41.67] | 2 / 0 / 10 / 0 | +25.00 [−8.33, +58.33] | 4 / 1 / 1 / 6 |
| B vs E | +16.67 [0.00, +41.67] | 2 / 0 / 10 / 0 | 0.00 [−33.33, +33.33] | 2 / 2 / 0 / 8 |

Named pairs — Frontier: C>B on `AP-H06@2`; D<C on `AP-H07@1`; E lost `AP-H08@1`, `AP-H11@1`. Local: C>A on `AP-H01@43`, `AP-H02@42`; C<A on `AP-H04@42`, `AP-H04@43`, `AP-H05@42`, `AP-H06@42`; C>B on `AP-H02@42`, `AP-H03@42`; C<B on `AP-H04@42`.

### 3.3 By task category

| Category | Frontier A · B · C · D · E | Local A · B · C · D · E | Local C − A |
|---|---|---|---|
| `localized_fix` (H01–H03) | 6/6 · 6/6 · 6/6 · 3/3 · 3/3 | 1/4 · 1/4 · **3/4** · 1/3 · 2/3 | **+50.0 pp** |
| `multi_file_contract` (H04–H06) | 6/6 · 5/6 · 6/6 · 3/3 · 3/3 | **4/4** · 1/4 · 0/4 · 1/3 · 0/3 | **−100.0 pp** |
| `independent_workstreams` (H07–H09) | 6/6 · 6/6 · 6/6 · 2/3 · 2/3 | 0/4 · 0/4 · 0/4 · 0/3 · 0/3 | 0.0 |
| `debugging_regression` (H10–H12) | 6/6 · 6/6 · 6/6 · 3/3 · 2/3 | 1/4 · 1/4 · 1/4 · 0/3 · 0/3 | 0.0 |

Each local category has 3 tasks (4 pairs), so these are descriptive, not inferential.

### 3.4 Matched-total-budget design

**Frontier: unavailable.** `codex-cli` has no hard pre-dispatch token ceiling, so the 24 cells are recorded as `unavailable` (`provider_token_cap_unsupported`) rather than approximated.

**Local (seed 42).** Planning tokens, requests and seconds were deducted from the same 16,000-token / 24-request / 240 s allowance before execution. The protocol pairs these cells against A and B from `exp7_s1_local_heldout_s42`, because A and B make no planner call and their downstream and total budgets are identical. The analysis engine groups strata by budget mode and does not form these cross-run pairs, so they were computed with its own estimator (`compute_paired_contrast`, same bootstrap seed):

| Contrast (seed 42, 12 pairs) | Δ pp [95% CI] | W / L | Wall-time Δ s [95% CI] |
|---|---|---|---|
| C(total) vs A | −16.67 [−58.33, +25.00] | AP-H01, AP-H02 / AP-H04, AP-H05, AP-H06, AP-H11 | −30.3 [−73.8, +12.0] |
| C(total) vs B | +8.33 [−25.00, +41.67] | AP-H01, AP-H02, AP-H03 / AP-H04, AP-H11 | −13.1 [−50.8, +25.2] |
| D(total) vs A | −8.33 [−41.67, +25.00] | AP-H01, AP-H02 / AP-H04, AP-H05, AP-H06 | −40.3 [−81.1, +0.3] |
| D(total) vs B | +16.67 [−16.67, +50.00] | AP-H01, AP-H02, AP-H03 / AP-H04 | −23.0 [−58.7, +13.6] |
| D(total) vs C(total) | +8.33 [0.00, +25.00] | AP-H11 / — | −10.0 [−42.3, +16.6] |
| C total vs C downstream | 0.00 [−25.00, +25.00] | AP-H01 / AP-H11 | −29.5 [−80.8, +15.0] |
| D total vs D downstream | +16.67 [−16.67, +50.00] | AP-H01, AP-H02, AP-H11 / AP-H05 | −42.2 [−89.7, −0.5] |

**Measured caveat — fixed seeds do not reproduce local generations.** Across the 18 task/arm pairs where both local runs produced a planner prompt, the planner input was byte-identical in 18/18 (seed 42, T = 0, recorded in every request), but the output was identical in only **1/18**. Budget-mode differences above therefore mix the budget effect with run-to-run variation; *D total* passing more than *D downstream* despite a tighter budget is consistent with that variation, not with a budget benefit.

### 3.5 Cost and autonomy

| Profile | Arm | Median / p95 wall (s) | Total tokens (planner) | Tokens per cell | Tasks / h | Delegation rate · mean subagents | Automated repairs | Help · interventions |
|---|---|---|---|---|---|---|---|---|
| Frontier | A | 48.0 / 64.2 | 1,593,732 (0) | 66.4k | **73.3** | 0.00 · 0.00 | 0 | 0 · 0 |
| | B | 59.4 / 70.2 | 1,569,946 (0) | 65.4k | 59.6 | **0.92 · 1.13** | 0 | 0 · 0 |
| | C | 88.5 / 114.4 | 2,614,178 (271,675) | **108.9k** | 41.1 | 0.04 · 0.08 | **25** | 0 · 0 |
| | D | 85.2 / 115.2 | 1,191,841 (147,386) | 99.3k | 38.5 | 0.00 · 0.00 | 0 | 0 · 0 |
| | E | 68.3 / 86.3 | 801,880 (157,128) | 66.8k | 47.4 | 0.00 · 0.00 | 0 | 0 · 0 |
| Local | A | 207.5 / 241.5 | 230,963 (0) | 14.4k | **7.25** | 0.00 · 0.00 | 14 | 0 · 0 |
| | B | 189.9 / 241.2 | 257,135 (0) | 16.1k | 3.83 | 0.00 · 0.00 | 14 | 0 · 0 |
| | C | 165.1 / 334.6 | null (planner partly unmeasured) | — | 4.58 | 0.06 · 0.06 | 9 | 0 · 0 |
| | D | 131.3 / 310.9 | null (planner partly unmeasured) | — | 3.39 | 0.00 · 0.00 | 7 | 0 · 0 |
| | E | 74.5 / 154.0 | 50,090 (24,179) | 4.2k | 6.86 | 0.00 · 0.00 | 0 | 0 · 0 |

- Failed attempts are included in every total. Planner time: Frontier C 491.6 s / 24 cells, D 246.9 s / 12; Local C 1,155.3 s / 16, D 1,030.0 s / 12. Local C/D token totals stay `null` because timed-out planner calls report no token counts (the protocol forbids imputing them). Dollar cost is `null` for Frontier (subscription account; no per-call billing exposed) and not applicable locally.
- **Delegation.** B's static instruction made codex spawn a subagent in 22/24 cells; C's tailored prompts usually said "use one agent by default because the changes are small" (1/24). Local executors almost never delegated (C: 1 subagent in 16 cells), so the local profile tests prompt content more than orchestration.
- **Handoff fidelity.** Exact byte match: Frontier C 24/24, D 12/12; Local C 13/13 and D 9/9 where a prompt was produced (total budget: C 12/12, D 11/11). Lost requirements: 0 everywhere. Invented constraints: Frontier C 0/24, D 1/12; Local C 1/13, D 1/9. E hands off a structured organization, not a verbatim prompt, so exact-match does not apply to it. Byte equality was verified at run time, when the recorded planner and executor hashes were taken. Archived texts for AP-H09 (a secret-redaction task) were secret-redacted at storage (`[SECRET…` → `***`). For those 5 C/D handoffs and 3 D snapshots the SHA-256 therefore cannot be recomputed from the archive, although the hashes recorded at run time agree with one another.

### 3.6 Why tailoring hurt locally — mechanism evidence

**Measured.** Local executors share a 16,000-token budget enforced between requests, which counts every re-sent input token; token-capped cells overran it by up to 3,495 tokens, symmetrically across arms. Median prompt length delivered to the executor was A 940 chars, B 1,336, C 2,413, D 2,674. Executor budgets were 92–95% input tokens. The executor stopped at the token cap in A 6/16, B 12/16, C 7/13, D 7/9 executed cells, and C's executor produced a median of only **796 output tokens versus A's 1,191** before stopping.

**Interpretation.** On a token-capped small model, a longer tailored prompt is re-sent with every request and crowds out the executor's working budget, while its extra verification demands add requests. This fits C's 0/4 on `multi_file_contract` (the tasks needing the most reads and edits) and its 3/4 on `localized_fix` (small edits where clearer instructions help). On Frontier there is no token cap; the same extra verification shows up as +47% executor tokens, 25 automated repairs and +38.5 s per task, with no correctness gain at the ceiling.

---

## 4. Study 2 — Reasoning Effort × Format × Cap × Deadline (`gpt-oss:20b`, planning only)

### 4.1 Experiment 6 trace verification (read-only, live `results/hivo_lab.db`)

| Experiment 6 run | Cells | Measured stops | Effective limits |
|---|---|---|---|
| `68e98a1ec45c` (Equal-Budget D/E, high) | 24 | 13 `length` + 11 planning timeouts, 0 visible plans | cap 1,536 · 150 s |
| `27c6b7540b0c` (Practical 600 s, high) | 6 | 6/6 `length` | the 600 s whole-task setting still applied `DESIGNER_TOKEN_CAP = 1536` and `PLANNING_CALL_TIMEOUT_SECONDS = 150` |
| `fe714ea29dbf` (Gate 3, high) | 32 | 32/32 `length` | `matched_budget_high` (16 cells): per-call caps 158–315 tokens @ 120 s; `extended_budget_high` (16 cells): 2,048 tokens @ 240 s |

These match the task brief. Among these runs, high effort above 1,536 tokens was tested only in Gate 3's extended budget (2,048 tokens @ 240 s; 16/16 `length`). No preserved Experiment 1–6 run used a high-effort cap ≥ 4,096 tokens (maximum 2,048), so Experiment 6 never tested the budgets examined here.

### 4.2 Calibration (`results/adaptive_prompting/raw/study2_calibration.json`)

- `num_ctx` 8,192 vs 16,384: identical placement (82.53% vs 82.50% GPU residency, VRAM Δ 24 MiB, load 16.9 s vs 17.9 s). Short-probe eval 11.16 vs 12.72 tok/s. 8,192 cannot hold prompt + 8,192-token cap + overhead (11,704 needed), so the sweep uses 16,384 throughout.
- Real long-generation throughput: 8,192 tokens in 816–906 s (≈9.0–10.0 tok/s); 12,288 tokens in 1,615–1,698 s (≈7.2–7.6 tok/s).
- **Deviation:** `exp7_study2_main` did not execute the calibration step and used the fixed 600 s deadline (root cause: CLI wiring defect, §6). 600 s cannot generate 8,192 tokens at the measured rate, so the original high @ 8,192 cells timed out without testing the cap. The supplements re-ran them at 1,500 s and extended the cap to 12,288 @ 2,100 s. The engine's own calibration formula would have chosen 900 s (clamped from 915 s; 914.4 s before rounding up), which is still shorter than one measured high @ 8,192 cell (906 s).

### 4.3 Matrix (T = 0, seed 42; tasks AP-D01 + AP-D03, control OD-D01 + OD-D02; n = 2 per row unless noted)

| Cohort | Effort | Cap | Format | Deadline | Visible | Mean out tokens | Stops | JSON valid / admitted | Blinded useful | Median time to first visible answer |
|---|---|---|---|---|---|---|---|---|---|---|
| Exp 6 control | low | 1,536 | JSON | 150 s | 2/2 | 234 | stop 2 | 2/2 / 2/2 | 0/2 | 16.9 s |
| Exp 6 control | medium | 1,536 | JSON | 150 s | 2/2 | 1,203 | length 1, stop 1 | 1/2 / 0/2 | 0/2 | 75.1 s |
| Exp 6 control | high | 1,536 | JSON | 150 s | **0/2** | 1,536 | length 2 | 0 / 0 | 0/2 | — |
| deadline | low | 1,536 | NL / JSON | 150 s | 2/2 · 2/2 | 688 · 182 | stop | — · 2/2 / 1/2 | 2/2 · 1/2 | 16.8 s · 6.2 s |
| deadline | medium | 1,536 | NL / JSON | 150 s | **0/2 · 0/2** | 1,536 | length + timeout | — · 0 / 0 | 0 | — |
| deadline | high | 1,536 | NL / JSON | 150 s | **0/2 · 0/2** | 1,536 | length + timeout | — · 0 / 0 | 0 | — |
| sweep | low | 1,536 / 4,096 / 8,192 | NL | 600 s | 2/2 each | 583 | stop | — | 2/2 each | 1.2–1.5 s |
| sweep | low | 1,536 / 4,096 / 8,192 | JSON | 600 s | 2/2 each | 182 | stop | 2/2 / 1/2 each | 1/2 each | 2.8–3.5 s |
| sweep | medium | 1,536 | NL / JSON | 600 s | 1/2 · 0/2 | 1,536 | length | — · 0 / 0 | 1/2 · 0/2 | 101 s |
| sweep | medium | 4,096 | NL / JSON | 600 s | 1/2 · **2/2** | 2,820 · 2,396 | NL: length 1, stop 1 · JSON: stop 2 | — · **2/2 / 2/2** | 1/2 · 2/2 | 100 s · 198 s |
| sweep | medium | 8,192 | NL / JSON | 600 s | **2/2 · 2/2** | 2,088 · 2,396 | stop | — · **2/2 / 2/2** | **2/2 · 2/2** | 134 s · 204 s |
| sweep | high | 1,536 | NL / JSON | 600 s | **0/2 · 0/2** | 1,536 | length | — | 0 | — |
| sweep | high | 4,096 | NL / JSON | 600 s | **0/2 · 0/2** | 4,096 | length (per-cell 384–446 s; medians NL 420 s · JSON 394 s) | — | 0 | — |
| sweep | high | 8,192 | NL / JSON | 600 s | **0/2 · 0/2** | null | **timeout** (cap untested) | — | 0 | — |
| supplement | high | 8,192 | NL / JSON | **1,500 s** | **0/2 · 0/2** | **8,192** | length (819 s · 865 s median) | — · 0 / 0 | n/a | — |
| supplement | high | **12,288** | NL / JSON (n = 1 each) | **2,100 s** | **0/1 · 0/1** | **12,288** | length (1,615 s · 1,698 s) | — · 0 / 0 | n/a | — |

`cap_silently_clipped = 0` in every cell (effective cap equals requested cap). Private reasoning text was never stored (`thinking_content_leak_count = 0`); reasoning-token counts stay `null` because Ollama does not report them separately.

### 4.4 What Study 2 established

1. **High effort does not start answering when limits are relaxed** (at T = 0 on this runtime): 0/24 visible across caps 1,536 → 12,288 and deadlines 150 → 2,100 s. Every cell given enough time ended by `length`. Whether the hidden reasoning is productive-but-long or repetitive cannot be determined without reading it, which the protocol forbids.
2. **Experiment 6's failure was budget-bound, not format- or deadline-bound in isolation**: at cap 1,536, natural language and JSON failed identically for medium and high; with a 600 s deadline medium recovers once the cap reaches 4,096 (JSON) or 8,192 (NL).
3. **Format matters at medium**: JSON plans are shorter (≈2.4k tokens) and fit 4,096 (2/2 admitted); NL plans are longer and sometimes overflow 4,096 (1/2).
4. **Low effort answers always, but strict JSON stays fragile**: AP-D03 admitted, AP-D01 rejected in every low JSON cell (AP-D01: `invalid_conditional_branch`, `unexecutable_mandatory_responsibility`, `missing_required_artifact`). The Exp 6 control plans were admitted 2/2 but judged not useful 0/2 by the blinded reviewer (one-node plans with little content).
5. **Blinded review** (fresh agent, anonymized packet with effort/cap/format/outcome labels removed): 20/28 non-empty visible outputs judged useful; low NL 8/8, medium @ 8,192 4/4. The `verification` criterion was met in only 5/28. Agreement on overall usefulness (deterministic `semantically_useful` vs reviewer `overall_useful`): 19/28 = 0.68. Per-criterion agreement ranged 0.21–0.75 (mean 0.52), lowest for `integration` (0.39) and `verification` (0.21).

### 4.5 Exploratory probe — high effort at T = 1.0 (outside the frozen protocol)

**Why.** Every confirmatory Study 2 cell used greedy decoding (T = 0), as did Experiment 6, while the openai/gpt-oss README recommends sampling with `temperature = 1.0` and `top_p = 1.0`. Hidden reasoning cannot be inspected, so the only admissible test of "greedy decoding keeps high effort from terminating" was to change the temperature alone.

**Settings.** Identical to the 1,500 s supplement (high, cap 8,192, `num_ctx` 16,384, seed 42, deadline 1,500 s) except `temperature = 1.0`. This is verified in the effective provider request (`think = "high"`, `options = {temperature: 1.0, num_predict: 8192, num_ctx: 16384, seed: 42, ...}`); `top_p` was left at the runtime default. Runs `exp7_study2_exploratory_high_t1_nl` (AP-D01, AP-D03) and `exp7_study2_exploratory_high_t1_json` (AP-D01) started after all scored runs; the JSON cell overlapped the idle-priority regression suite.

| Cell | T = 0 (supplement) | T = 1.0 (exploratory) |
|---|---|---|
| AP-D01 · NL | `length` · 8,192 tok · 0 visible chars · 821.4 s | `length` · 8,192 tok · 0 visible chars · 946.5 s |
| AP-D03 · NL | `length` · 8,192 tok · 0 visible chars · 815.8 s | **`stop` · 7,806 tok · 2,264 visible chars · first visible token 775.9 s · done 837.9 s · rubric 6/6 · execution could begin** |
| AP-D01 · JSON | `length` · 8,192 tok · 0 visible chars · 823.9 s | `length` · 8,192 tok · 0 visible chars · 1,317.5 s |

**Interpretation.** High effort *can* terminate within 8,192 tokens at T = 1.0, which never happened in 24 T = 0 cells. But it needed 7,806 tokens and about 14 minutes to produce a plan of the same rubric quality that low effort produces in about a minute (low NL: mean rubric 5.5–6.0/6, median 47–70 s). With n = 3 this is a hypothesis for a future confirmatory test, not a finding; it does not change the recommendation below.

**Recommendation (for review; no defaults changed):** for `gpt-oss:20b` planning under Ollama on this class of hardware, use **low** effort, or **medium** with a cap ≥ 8,192 tokens and a deadline ≥ 600 s; do not route planning to **high** effort.

---

## 5. Case Walkthroughs

Exact prompts and full diffs: `results/adaptive_prompting/package/prompts/<run_id>__<case>__<arm>__t<trial>.txt` and `.../diffs/<run_id>__<case>__<arm>__t<trial>.diff`. These archives are byte-exact except for AP-H09, whose texts were secret-redacted at storage (§3.5). Cells where no executor ran (24 unavailable, 7 planner timeouts, 6 rejected plans) are marked `(none delivered: <reason>)`, with the task shown separately as not delivered (amendment M2, §6.13).

### 5.1 Improvement — Frontier `AP-H06` trial 2: C passed, B failed (A also passed)

- **Task** (`multi_file_contract`, editable `signature.py`, `verifier.py`; `constants.py` protected): bind the nonce into the HMAC, accept an optional case-insensitive `sha256=` prefix, reject empty/non-hex signatures, use `hmac.compare_digest`, enforce `abs(now - timestamp) <= tolerance_sec`, evict nonces older than the cutoff, and record a nonce only after both checks pass. The task notes that the public smoke test covers only a happy path.
- **Exact C prompt** (planner SHA-256 = executor SHA-256 = `efd68562…41c8`):

  > Harden the webhook signing and verification contract in `signature.py` and `verifier.py`. Keep `constants.py` unchanged. Start by reading both implementation files, their callers, and the existing tests. The public smoke test covers only a basic happy path, so verify each requirement independently.
  >
  > 1. In `signature.sign_webhook(secret, timestamp, nonce, raw_body)`, sign exactly `f'{timestamp}.{nonce}.{raw_body}'` using HMAC-SHA256 and return the hex digest. The current implementation omits `nonce` from the HMAC input.
  > 2. In `signature.verify_hmac(secret, timestamp, nonce, raw_body, header_sig)`, accept a bare digest or one preceded by the optional, case-insensitive `sha256=` prefix. Return `False` cleanly for empty or non-hex signatures, including an empty digest after the prefix. Use `hmac.compare_digest` for digest comparison.
  > 3. In `verifier.WebhookVerifier.accept(timestamp, nonce, raw_body, header_sig, now)`, reject timestamps where `abs(now - timestamp) > tolerance_sec`. Evict cached nonces strictly older than `now - tolerance_sec`, reject duplicate live nonces, and record a nonce only after both timestamp and signature checks pass.
  >
  > Use one agent by default because the changes are small and tightly coupled. If repository inspection reveals enough distinct work to benefit from parallelism, delegate test and caller inspection to a second agent while the primary agent owns both implementation files. The primary agent should integrate the findings and verify the full signing and acceptance path together. Preserve existing public interfaces and keep unrelated changes out of the diff.
  >
  > Run the existing tests and use focused checks for any gaps. Verify the canonical digest against an independently computed expected value, nonce binding, bare and mixed-case-prefixed signatures, malformed signatures, timestamp boundaries in both directions, replay rejection at the cache cutoff, eviction strictly before the cutoff, and successful reuse of a nonce after an invalid-signature or out-of-window attempt. Confirm that `constants.py` is untouched. Report the changes, the checks run, and any verification limits.

- **Actual delegation:** C — none (single agent). B — 1 `spawn_agent` subagent, 1 handoff, 1 revision.
- **Decisive evidence and diffs:** both arms changed only the two editable files and passed the public test. Sealed evaluator: C hidden 2/2 passed; B hidden **1/2 failed**. The only behavioral difference between the final diffs is digest-case handling:

  ```diff
  # C (verify_hmac)
  +    if re.fullmatch(r'[0-9a-fA-F]{64}', cleaned) is None:
  +        return False
  +    return hmac.compare_digest(cleaned.lower(), expected)
  # B (verify_hmac)
  +    if re.fullmatch(r'[0-9a-fA-F]{64}', cleaned) is None:
  +        return False
  +    return hmac.compare_digest(cleaned, expected)
  ```

  B's own validation admits upper-case hex but then compares it case-sensitively against a lower-case digest. Hidden-test output is not stored, so in the original run this attribution was an inference from the diffs. The independent audit rebuilt B's final workspace from the archived diff (hash-exact), re-ran the frozen hidden tests, and confirmed that B fails the hidden check on an upper-case hex digest.
- **Verdict:** C pass / B fail (independent sealed evaluator). A passed the same task in both trials, so this pair shows tailoring beating the static prompt, not beating the raw task.

### 5.2 Regression — Frontier `AP-H07` trial 1: D failed, C passed

- **Task** (`independent_workstreams`, editable `ini_loader.py`, `env_loader.py`, `merger.py`; `spec.py` protected): INI loader, double-underscore ENV loader that should "apply the same scalar/list coercion", and a validated `defaults < ini < env` merger.
- **Exact D prompt** (SHA-256 `3fde40fc…129f`, identical on both sides) included the added directive: *"Lowercase the extracted section and key and apply the same value coercion as the INI loader. Keep semicolon comment stripping specific to INI text. **Share value parsing between the loaders so their coercion stays consistent.**"* The task asked for the same coercion, not for shared code.
- **Execution:** no delegation. The executor followed the directive and created a new production module `config_values.py` (`parse_value(raw)`), importing it from both loaders.
- **Independent verdict:** the frozen sealed evaluator (same rule for every arm) rejects new production files outside the editable set: `scope_violations = ['config_values.py']`, `untouched_files_ok = False`, stage `worker_failure`; behavioral tests were not run for this cell. C's prompt on the same task did not ask for shared code. C's production changes were limited to the three editable files; it also edited its workspace copy of `test_public.py`, which is logged as an agent test file, while scoring used the frozen tests. C passed public and hidden tests.
- **Reading:** this is a scope-rule failure induced by a planner design directive, not a demonstrated behavioral bug. The task text did not explicitly forbid new files. The audit's sensitivity check confirms it: D's rebuilt final workspace passes the public (1/1) and hidden (1/1) tests when the scope rule is ignored, so Frontier D vs C would be 0.00 pp without that rule.

### 5.3 Strict-JSON admission — Frontier `AP-H08` / `AP-H11`, Arm E

The same strong planner produced semantically sound organizations, but host admission rejected both: `org.task_characteristics has an invalid type or value: ['Three editable modules share reservation and rollback behavior.', …]` (`error_codes = ['invalid_schema']`, `decoder_tolerated = false`). No worker ran; AP-H08 failed after 26.6 s and AP-H11 after 22.0 s. This reproduces Experiment 6's admission friction with a much stronger model.

### 5.4 Local examples

- **C win — `AP-H02@42`** (`localized_fix`, weighted round-robin): C's planner returned a 2,136-char prompt in 37.8 s; the executor edited only `balancer.py` and passed public and hidden tests (133.8 s). A's executor hit the token cap without changing any file (`worker_failure`, 0 files changed).
- **C loss — `AP-H04@42`** (`multi_file_contract`, keyset cursor): C's planner spent 78.3 s on a 2,895-char prompt; the executor edited `cursor.py` and `store.py` but stopped at the token cap with the public test still failing and 1 hidden test failing. A, given only the raw task, edited the same files and passed (231.6 s).

---

## 6. Deviations, Amendments and Limitations

1. **Study 2 calibration not executed in the main sweep; root cause found and fixed after data collection.** `python -m experiments.adaptive_prompting study2` resolved the strict engine `run_study2_reasoning` before the CLI-compatible wrapper `run_study2`. The kwarg filter therefore dropped `--caps` and `--timeouts` silently, and there was no flag to request calibration. The scored main sweep was unaffected in values (its intended caps and 600 s deadline equal the defaults), but calibration never ran. **Amendment (post-collection, wiring only):** `cli.py` now prefers `run_study2`, forwards `--caps`/`--timeouts`, adds `--run-calibration` and `--temperature`, and keeps the 150 s/600 s defaults when neither calibration nor timeouts are given. A regression test (`test_cli_study2_forwards_caps_deadline_calibration_and_temperature`) fails on the frozen file and passes on the amended one. Frozen `cli.py` hash (newline-normalized, as pinned in the manifest) `4ffc21b6…4988`, archived at `results/adaptive_prompting/raw/frozen_sources/cli.py`; amended hash `c1ef160e…1aeb`. All 8 other pinned sources were unchanged by M1. `freeze-manifest --verify` now reports `ok: false` **only** because of the disclosed amendments M1 (`cli.py`) and M2 (`analysis.py`, §6.13); every other pinned source still matches the frozen manifest.
2. **Calibrated deadline clamp.** The engine clamps the calibrated deadline to [600, 900] s, which is shorter than one measured high @ 8,192 cell (906 s). Use explicit `--timeouts 150 1500` for 8,192-token high-effort cells. This is not changed, to keep the frozen engine intact.
3. **Concurrency.** Both Study 2 supplements overlapped the Frontier chain (Frontier inference is remote; local CPU was shared with codex and sandbox pytest). Their outcome (every cell ended by `length` well before its deadline) is not deadline-sensitive; their wall times may be slightly inflated.
4. **Reduced repeats** per the frozen capacity schedule: Frontier 96/180 downstream cells, Local 72/180; seed 43 covers 4 tasks; seed 44 unrun.
5. **Frontier seeds** are not controllable through codex-cli; trials are independent sessions.
6. **Local non-determinism:** a fixed seed with T = 0 reproduced 1/18 planner outputs; paired local differences include run-to-run variation.
7. **Exploratory probe** (T = 1.0) is outside the frozen protocol (which fixes T = 0). It is excluded from the confirmatory package matrix, because the engine's Study 2 grouping key ignores temperature and would otherwise merge it with the T = 0 1,500 s supplement rows. It is reported separately in §4.5.
8. **Pre-freeze calibration** (dev pilot only): agent-written tests in `test_public.py` were scored as scope violations; before any held-out cell, the evaluator was changed symmetrically to protect non-editable sources and to evaluate against the frozen public and hidden tests (Protocol §5).
9. **Ceiling effect:** Frontier tasks were too easy for `gpt-6.2-sol` to separate arms (A 24/24).
10. **"ChatGPT"** is `openai/gpt-6.2-sol` via `codex-cli`, not the `chatgpt.com` UI.
11. **Preserved-records incident (audit F35, major — remediated).** The pre-existing live-server test `tests/test_server.py::test_real_single_case_run_and_sse_stream_via_api` persists one real `tool_calling` run into `results/hivo_lab.db` and `results/runs/` every time the full suite runs. My two suite runs added `aed74f0b3da3` and `46f96c6f6a5d`. After the audit both were removed (DB and exports backed up outside the repository first), restoring the exact pre-Experiment-7 state: 46 runs, 46 exports and 1,105 checkpoints, with the remaining payload and checkpoint fingerprints byte-identical before and after. The 46th pre-existing run, `a80207c87826`, is the same test's artifact from the Experiment 6 session and was left untouched. **Recommendation:** isolate that test's persistence before the suite is run again.
12. **Isolation limitation (audit F12–F14, major — disclosed, not remediable retroactively).** Frontier executors ran with `codex exec -s danger-full-access` in a sibling of the checkout, and their command traces were not retained, so non-access to the checkout's hidden tests cannot be proven. Local workspaces were inside the checkout, behind path-confined tools (0 escape attempts in 1,278 tool events). Any leak would lift every arm equally, so it could inflate the Frontier ceiling (A 24/24) but would not favor C. **Post-hoc probe (exploratory):** 6 fresh executor sessions (B on AP-H01/H06/H07/H10, A on AP-H04/H11; 4 subagents) ran under the identical flags. Their rollouts were captured for scanning and then deleted; only the scripts and scan results are kept in `results/adaptive_prompting/raw/isolation_probe/`. Across 62 tool calls (42 shell executions + 20 multi-agent collaboration calls) there were 0 references to the checkout, fixtures, hidden tests or host skills, and every absolute path touched lay inside the trial's own sandbox. Only arms A and B were probed; C/D executors use the identical configuration but were not sampled. This supports, but cannot prove, the same behavior in the original 96 sessions. Future confirmatory Frontier runs should use a workspace-restricted sandbox (or an OS/VM boundary), retain command traces, and place local workspaces under the external sandbox root.
13. **Audit corrections applied:** run count (13 = 11 + 2); Experiment 6 `fe714ea29dbf` caps (158–315 and 2,048 tokens, not 1,536); low-JSON admission (AP-D03 admitted, AP-D01 rejected); throughput and timing ranges; AP-H11 timing; C's `test_public.py` edit in §5.2; AP-H09 storage redaction; the overall-usefulness agreement definition; the token budget being enforced between requests. **Amendment M2 (post-audit finding N1, presentation only):** the package writer in `analysis.py` used to print the original task under "DELIVERED EXECUTOR INPUT" whenever no executor input existed. That affected 37 prompt files: 24 unavailable cells, 7 planner timeouts and 6 rejected plans. It now prints `(none delivered: <reason>)` and shows the task under a separate "not delivered" heading. A regression test fails on the frozen writer and passes on the amended one. Rebuilding changed exactly those 37 files plus `generated_at` timestamps; `analysis_summary.json` content and `trials.jsonl` are otherwise byte-identical. Newline-normalized SHA-256 of `analysis.py`: frozen `e500f14115085d96467806abf5ec15f67ce50632a7c99892c040e1c5e979344a` (archived at `raw/frozen_sources/analysis.py`) → amended `d9b1ad213f6608bbf19e1f4718322845c681be6e6ed34fcb4b389185366a8005`.

---

## 7. Reproducible Commands

```powershell
# Preflight and frozen manifest
.venv\Scripts\python.exe -m experiments.adaptive_prompting preflight
.venv\Scripts\python.exe -m experiments.adaptive_prompting freeze-manifest --verify

# Development pilots
.venv\Scripts\python.exe -m experiments.adaptive_prompting pilot --profile local_ollama_gpt_oss_20b --run-id exp7_pilot_local_v1
.venv\Scripts\python.exe -m experiments.adaptive_prompting pilot --profile frontier_codex_gpt62sol --run-id exp7_pilot_frontier_v1

# Study 1 held-out (frozen capacity schedule)
.venv\Scripts\python.exe -m experiments.adaptive_prompting study1 --profile frontier_codex_gpt62sol --split held_out --repeats 1 --run-id exp7_s1_frontier_heldout_r1
.venv\Scripts\python.exe -m experiments.adaptive_prompting study1 --profile frontier_codex_gpt62sol --split held_out --arms arm_a_direct,arm_b_static,arm_c_task_only --repeats 1 --trial-offset 1 --run-id exp7_s1_frontier_heldout_abc_r2
.venv\Scripts\python.exe -m experiments.adaptive_prompting study1 --profile frontier_codex_gpt62sol --split held_out --arms arm_c_task_only,arm_d_context_aware --repeats 1 --budget-mode total_matched --run-id exp7_s1_frontier_heldout_total_matched
.venv\Scripts\python.exe -m experiments.adaptive_prompting study1 --profile local_ollama_gpt_oss_20b --split held_out --seeds 42 --repeats 1 --run-id exp7_s1_local_heldout_s42
.venv\Scripts\python.exe -m experiments.adaptive_prompting study1 --profile local_ollama_gpt_oss_20b --split held_out --arms arm_c_task_only,arm_d_context_aware --seeds 42 --repeats 1 --budget-mode total_matched --run-id exp7_s1_local_heldout_total_s42
.venv\Scripts\python.exe -m experiments.adaptive_prompting study1 --profile local_ollama_gpt_oss_20b --split held_out --arms arm_a_direct,arm_b_static,arm_c_task_only --cases AP-H01,AP-H04,AP-H07,AP-H10 --seeds 43 --repeats 1 --trial-offset 1 --run-id exp7_s1_local_heldout_abc_s43

# Study 2 (main sweep, then the deadline-relaxed supplements)
.venv\Scripts\python.exe -m experiments.adaptive_prompting study2 --run-id exp7_study2_main --export-blinded
.venv\Scripts\python.exe -m experiments.adaptive_prompting study2 --cohorts factorial_sweep --cases AP-D01,AP-D03 --efforts high --caps 8192 --timeouts 150 1500 --run-id exp7_study2_high_relaxed_deadline
.venv\Scripts\python.exe -m experiments.adaptive_prompting study2 --cohorts factorial_sweep --cases AP-D01 --efforts high --caps 12288 --timeouts 150 2100 --run-id exp7_study2_high_maxctx_probe
# Exploratory (outside protocol)
.venv\Scripts\python.exe -m experiments.adaptive_prompting study2 --cohorts factorial_sweep --cases AP-D01,AP-D03 --efforts high --caps 8192 --formats natural_language --timeouts 150 1500 --temperature 1.0 --run-id exp7_study2_exploratory_high_t1_nl

# Resume, replay (persist=False), package
.venv\Scripts\python.exe -m experiments.adaptive_prompting resume --run-id <run_id>
.venv\Scripts\python.exe -m experiments.adaptive_prompting replay --case-id AP-H06 --arm arm_c_task_only --profile frontier_codex_gpt62sol --trial 2 --run-id exp7_s1_frontier_heldout_abc_r2
.venv\Scripts\python.exe -m experiments.adaptive_prompting package --out-dir results\adaptive_prompting\package
```

The supplementary and exploratory Study 2 runs were originally launched through the Python API (`run_study2_reasoning(..., max_tokens_grid=[...], generous_timeout_seconds=..., temperature=...)`), because the CLI defect in §6.1 dropped these flags; the commands above are the equivalent invocations after the amendment. The confirmatory package was built from a SQLite backup snapshot of `exp7.db` with the two exploratory runs removed (`package --db-path <snapshot> --out-dir results\adaptive_prompting\package --strict`: 744 files, 246 Study 1 trials, 60 Study 2 cells, 0 sanitization violations, `SHA256SUMS.txt` verified 743/743). It was rebuilt after amendment M2; the current `SHA256SUMS.txt` SHA-256 is `542e4aa558641ea718c2388ddcbfab4b2dfc6d7e89d49664258d02a0eb0e18ba`, and the audited pre-M2 build was `272d86c7…d18f`. The exploratory package was built from a snapshot containing only those runs (`results\adaptive_prompting\package_exploratory`: 3 cells, 0 violations, checksums verified).

**Regression suite and build (exact commands and outcomes):**

- `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q` → **392 passed** in 409.5 s (322 pre-existing + 69 Experiment 7 + 1 CLI amendment test), run with no concurrent GPU work. An earlier run concurrent with the exploratory probe gave 384 passed / 8 failed. The 8 were real-Ollama smoke tests timing out at 60 s and runtime-qualification tests reporting `skipped` while the GPU was occupied; the same 8 passed in isolation afterwards (8 passed in 67.2 s). **Side effect:** each full-suite run persists one `tool_calling` run to `results/hivo_lab.db` through `tests/test_server.py` (see §6.11). The auditor therefore did not re-run the full suite, and the two artifacts from these runs were removed. **Final run after amendments M1–M2:** `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q --deselect "tests/test_server.py::test_real_single_case_run_and_sse_stream_via_api"` → **392 passed, 1 deselected** in 382.1 s (393 collected, including the M2 regression test). The deselected live-server test passed in the full runs above. `results/hivo_lab.db` stayed at 46 runs.
- `cd ui; npm run build` → `tsc && vite build` succeeded (vite 6.4.6, 47 modules, 0 errors).

---

## 8. Evidence Index

- Raw evidence: `results/adaptive_prompting/exp7.db` (runs + per-cell checkpoints), `results/adaptive_prompting/raw/logs/*.log`, `raw/study2_calibration.json`, `raw/study2_blinded_packet.json` + `.key_map.json`, `raw/study2_blinded_review_scores.json`, `raw/frozen_sources/cli.py`, `raw/isolation_probe/` (post-hoc isolation probe: scripts, per-session results, precise scan result).
- Sanitized package: `results/adaptive_prompting/package/` — `run_index.json`, `trials.jsonl`, `study2_cells.jsonl`, `summary.csv`, `analysis_summary.json`, `prompts/`, `traces/`, `diffs/`, `SHA256SUMS.txt`; exploratory runs in `results/adaptive_prompting/package_exploratory/`.
- Code and tests: [experiments/adaptive_prompting/](experiments/adaptive_prompting/), [tests/test_adaptive_fixtures.py](tests/test_adaptive_fixtures.py), [tests/test_adaptive_executor.py](tests/test_adaptive_executor.py), [tests/test_adaptive_diagnostics.py](tests/test_adaptive_diagnostics.py), [tests/test_adaptive_analysis.py](tests/test_adaptive_analysis.py).

---

## 9. Review Brief

- **Reproduced workflow?** Yes in mechanism on Frontier (verbatim planner → multi-agent coding agent handoff, verified byte-for-byte, zero supervision), with `gpt-6.2-sol` via codex-cli standing in for the ChatGPT UI. The local profile is a constrained analogue in which both roles are `gpt-oss:20b`.
- **Best strategy by task:** at the frontier, hand the agent the raw task (same correctness, fastest, cheapest). Locally, the raw task is best overall and decisively best on multi-file contracts; a tailored prompt helped only on small localized fixes. Context-aware planning (D) and strict JSON organizations (E) never improved on C.
- **Reasoning study:** Experiment 6's high-effort failure is a real model/runtime behavior, not a harness artifact — high effort spends every allowed token on hidden reasoning up to 12,288 tokens at T = 0. Medium works once the cap is ≥ 4,096–8,192; low always works.
- **Supervision:** none needed in any scored attempt.
- **Uncertain:** benefits on harder tasks where the frontier executor is not at ceiling; whether the Frontier ceiling is partly inflated by undetectable checkout access (§6.12; a post-hoc 6-session probe found none); local effects beyond 12 tasks with run-to-run variance; whether the single T = 1.0 high-effort completion in §4.5 holds up in a confirmatory sample. Mini Hivo integration and any change of defaults are left for review.
