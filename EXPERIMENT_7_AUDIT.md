# Hivo Lab — Experiment 7 · Independent Audit

| | |
|---|---|
| **Auditor role** | Independent auditing agent (GitHub Copilot CLI sub-agent). Not involved in designing, building, running or reporting Experiment 7. Every figure below was recomputed by auditor-written code from raw records; the report was not trusted. |
| **Date / window** | 2026-12-15, 04:56–05:37 local time (UTC+2) |
| **Scope** | The 13 checks in the audit brief: Study 1 scores, paired contrasts, sealed scoring, leakage/isolation, handoff fidelity, Study 2, Experiment 6 claims, packages, replays, sensitivity check, CLI amendment, preserved records, report arithmetic and walkthroughs. |
| **Documents audited** | `EXPERIMENT_7_REPORT.md` (41,785 B, SHA-256 `bba9fe81…e437`, mtime 04:55:08). `EXPERIMENT_7_PROTOCOL.md` (19,527 B, `3b88d258…dab9`; **another process modified it and `TODO.md` at 04:57:34, during this audit**: it was 19,515 B at audit start; the audit reviewed the current text). `EXPERIMENT_7_AGENT_PROMPT.md` (the brief). |
| **Raw evidence** | `results/adaptive_prompting/exp7.db` (79,118,336 B, SHA-256 `164073…505e`, 13 runs, 309 checkpoint rows). `results/hivo_lab.db` (261,505,024 B, `d769ac…3349`). Both DBs were opened only with `sqlite3.connect("file:…?mode=ro", uri=True)`, and both hashes were identical at audit start and end. Also audited: `raw/` (logs, calibration, blinded packet, key map and scores, frozen `cli.py`), both packages, `D:\projects\Ai\_exp7_blind_review\`, and fixtures via `get_adaptive_cases()`. |
| **Environment** | Windows, PowerShell 5.1, Python 3.13.7 (`.venv`, standard library only: no numpy or pandas), pytest 8.4.2, Ollama 0.40.22, codex-cli 0.169.0. Scratch work was in `D:\projects\Ai\_exp7_audit_scratch\` (deleted at the end). `PYTHONDONTWRITEBYTECODE=1` was set throughout. |
| **Independence** | `analysis.py` was not used for any recomputation. Engine code was imported only to load fixtures (`cases.get_adaptive_cases`) and to rebuild the current manifest for the drift check (`cli.build_exp7_manifest`). For a like-for-like CI check, the auditor's bootstrap was also run with the engine's documented RNG protocol (`random.Random(seed).choices`). |

---

## 1. Overall Verdict and Sign-Off

### **SIGNED OFF WITH CORRECTIONS**

Every measured headline figure was reproduced exactly from `exp7.db` with independent code:

- the Study 1 yield, failure-stage and category tables;
- all 18 downstream paired contrasts and the 7 matched-total contrasts, including deltas, exact 95% CIs, win/loss/both-pass/both-fail counts and every named case;
- the wall-time deltas, the cost/autonomy and mechanism figures, and the 1/18 reproducibility figure;
- the Study 2 matrix, high-effort 0/24, the blinded-review figures and the exploratory T = 1.0 table;
- the package checksums.

Sealed verdicts agree with their validation evidence in 192/192 evaluable cells. They were also reproduced by rebuilding six archived workspaces (hash-exact against the archived final inventories) and re-running the frozen public and hidden tests. One live replay gave the same verdict and left `exp7.db` byte-identical.

The frozen decision rules return `inconclusive_mixed` for correctness and `no_speed_improvement` for speed in both profiles, and the reasoning-study conclusion stands.

Sign-off depends on correcting two integrity statements that are false or overstated as written:

- **Preserved records were written.** During Experiment 7, `results/hivo_lab.db` and `results/runs/` each gained two runs, almost certainly from the pre-existing live-server regression test. They now hold 48 runs and 48 JSON exports, not 45. Historical content is intact.
- **Isolation was not enforced as the protocol says.** The Frontier executor ran `codex exec -s danger-full-access` (no filesystem sandbox) next to the checkout, and its command traces were discarded, so non-access to hidden tests cannot be verified. Local executor workspaces were created inside the checkout. No retained evidence shows any leakage.

There are also eight minor factual or numeric corrections and one clarification (§5, items 3–11). None changes a measured result or verdict. The isolation gap does add a validity caveat to the Frontier ceiling result, which the report must disclose.

**Severity key.**
- **DISCREPANCY-major:** a stated integrity or validity guarantee that is false or materially overstated, so a disclosure is required.
- **DISCREPANCY-minor:** a factual, numeric or wording error that does not affect conclusions.
- **UNVERIFIABLE:** cannot be checked from the retained evidence; the reason is given.

---

## 2. Findings Table

| ID | Area | Claim checked | Auditor evidence (computed) | Result |
|---|---|---|---|---|
| F01 | Study 1 | §3.1 yield table, all 14 profile × budget × arm rows; §1 passed/evaluable row | All rows reproduced exactly (§3.1 below). 216 held-out cells. Payload and checkpoint `task_success` agree in 216/216. | CONFIRMED |
| F02 | Study 1 | Failure stages, planner-vs-executor timeouts, planner-timeout cell list | C: H09@42, H10@42, H10@43. D: H07@42, H09@42, H10@42. D-total: H12@42. No executor ran in any of these 7 cells. | CONFIRMED |
| F03 | Study 1 | §3.3 categories; unrun 84/180 (Frontier), 108/180 (Local); 0 help requests / 0 interventions in 192 scored cells | Exact match | CONFIRMED |
| F04 | Contrasts | §3.2: 9 contrasts × 2 profiles (Δ, CI, W/L/BP/BF, named pairs) | 18/18 exact. CIs identical with the auditor's own bootstrap and the engine-RNG replica. | CONFIRMED |
| F05 | Contrasts | §1 wall time C − A: Frontier +38.5 s [34.1, 42.7]; Local +6.6 s [−32.5, +40.6] | Exact (replica); own RNG gives [34.0, 42.8] and [−33.5, 40.7] | CONFIRMED |
| F06 | Contrasts | §3.4 seven matched-total cross-pairs (Δ, CI, W/L names, wall time) | 7/7 exact | CONFIRMED |
| F07 | Contrasts | Planner inputs identical in 18/18 across the two seed-42 runs; outputs in 1/18 | 18 pairs. Inputs equal 18/18. Outputs equal 1/18 (C, AP-H05). | CONFIRMED |
| F08 | Sealed scoring | `task_success` consistent with validation in every held-out cell | 0 contradictions in 192 evaluable cells. Named cells checked (§3.3). | CONFIRMED |
| F09 | Leakage | No hidden-test content in planner inputs, prompts or executor inputs | 246 cells × 180 distinctive markers (positive control passed): 0 hits | CONFIRMED |
| F10 | Leakage | Packages free of hidden-test content and secrets | Hidden-test content: 0 files. Credentials: 0 matches (8 actual `auth.json` values checked). Only false positives, all benign (§3.4). | CONFIRMED |
| F11 | Leakage | No host strings (`Hivo Lab`, `test_hidden`, `gold_files`, `EXPERIMENT_7`, `harrtest`, `SKILL.md`) in executor inputs or Frontier traces | 0 in executor-visible material of all 246 cells. In packages, only the evaluator file name `test_hidden.py` appears, inside validation metadata. | CONFIRMED (retained material only) |
| F12 | Isolation | §2: "every evaluated session ran in `…\_hivo_exp7_sandbox` (outside the checkout)"; protocol §2: "Zero access to the Hivo Lab checkout" | Frontier executor: `-s danger-full-access` plus a `py_env` junction into the checkout's `.venv`. Local executor workspaces: `TemporaryDirectory(prefix="hivo_exp7_ws_", dir=PROJECT_ROOT)` on the CLI path. | **DISCREPANCY-major** |
| F13 | Isolation | Frontier executors never read the checkout or hidden tests | Command traces (`command_executions`) and rollouts were parsed and not persisted (0 occurrences in DB or logs); sandboxes deleted | **UNVERIFIABLE** |
| F14 | Isolation | Host skills disabled at runtime | Config disables every host `SKILL.md` found (19 today) plus system skills. No `AGENTS.md`, `.agents` or `.codex` in ancestor directories. No runtime or preflight record retained. | UNVERIFIABLE (config consistent) |
| F15 | Handoff | §3.5 exact-match counts: F C 24/24, D 12/12; L C 13/13, D 9/9; total C 12/12, D 11/11; 0 lost requirements; invented constraints F C 0/24, D 1/12, L C 1/13, D 1/9 | All exact. Byte-equal, no second task copy, request-event hashes equal. | CONFIRMED |
| F16 | Handoff | "Exact prompts" / "SHA-256 verified" for every task | For AP-H09, storage redaction replaced `[SECRET…` with `***`. Archived texts are therefore not byte-exact, and SHA-256 cannot be recomputed for 5 C/D handoffs or 3 snapshots. Recorded hashes are mutually consistent. | DISCREPANCY-minor |
| F17 | Handoff | Frozen prompt pins, fixtures, manifest | C template `85bd7977…`, B instruction `df12ca50…` and local system `090f52b2…` match. 15/15 fixtures match. `manifest_hash` recomputes to `7c0ec805…`. All 216 held-out cells carry it. | CONFIRMED |
| F18 | Study 2 | High effort at T = 0: 0/24 visible, including caps 8,192 @ 1,500 s and 12,288 @ 2,100 s; no clipping | 24 cells, 0 visible, 19 `length` + 5 timeouts, 0 clipped. All 6 relaxed cells `length`. | CONFIRMED |
| F19 | Study 2 | Effective provider request matches requested settings; no thinking text stored | 63/63 cells checked (not a sample): think, num_predict, num_ctx, temperature, seed, timeout all match. No stored thinking text. | CONFIRMED |
| F20 | Study 2 | §4.3 matrix (16 rows) | Visible, mean tokens, stops, JSON valid/admitted, blinded-useful and TTFVA all reproduced; see F21 for range wording | CONFIRMED |
| F21 | Study 2 | §4.3 "length (394–420 s)" (high @ 4,096); §4.2 "818–906 s", "≈7.3–7.6 tok/s" | Per-cell 383.9–446.3 s (394 and 420 are per-format medians). 815.8–905.5 s. 7.24–7.61 tok/s. | DISCREPANCY-minor |
| F22 | Study 2 | §4.4 item 4: "AP-D01 admitted, AP-D03 rejected in every low JSON cell" | Reversed: AP-D03 admitted 4/4; AP-D01 rejected 4/4 (`invalid_conditional_branch`, `unexecutable_mandatory_responsibility`, `missing_required_artifact`) | DISCREPANCY-minor |
| F23 | Study 2 | Blinded review: 20/28 useful; low NL 8/8; medium @ 8,192 4/4; verification 5/28; agreement 0.68 | All exact. 0.68 = agreement on overall usefulness (19/28); per-criterion agreement averages 0.52. Packet blinded. External copy identical. | CONFIRMED (clarify 0.68) |
| F24 | Study 2 | Exploratory T = 1.0 table; T = 1.0 reached the provider; Fisher p = 0.43 | All values exact. `temperature: 1.0` in all 3 effective requests. p = 3/7 = 0.4286. | CONFIRMED |
| F25 | Study 2 | §4.2 calibration figures | 82.53 vs 82.50%; ΔVRAM 24 MiB; load 16.9 vs 17.9 s; eval 11.16 vs 12.72 tok/s; 11,704; 900 s. Engine formula gives 914.4 s → ceil 915 before the clamp. | CONFIRMED |
| F26 | Exp 6 | `68e98a1ec45c` 13 length + 11 timeouts / 24, 0 visible; `27c6b7540b0c` 6/6 length; limits 1,536 tok · 150 s | Exact | CONFIRMED |
| F27 | Exp 6 | `fe714ea29dbf` 32/32 length; "cap 1,536"; "Exp 6 never tested high effort with a larger budget" | 32/32 length confirmed. Actual caps: 158–315 tok @ 120 s (matched, 16 cells) and 2,048 tok @ 240 s (extended, 16 cells). | DISCREPANCY-minor |
| F28 | Packages | Checksums; confirmatory 246 trials / 60 Study 2 cells; exploratory separated | Confirmatory: 743/743 verified, `SHA256SUMS.txt` = `272d86c7…d18f`, 246 / 60, 11 runs, no exploratory run present. Exploratory: 5/5 verified, 3 cells, 2 runs. Trials file matches DB 246/246. | CONFIRMED |
| F29 | Replays | Deterministic re-evaluation, PASS and FAIL | 6 cells rebuilt hash-exact. All verdicts reproduced; B's AP-H06 failure is the case-sensitive digest check (§3.9). | CONFIRMED |
| F30 | Replays | Model replay, `persist=False`, does not write to `exp7.db` | Replay PASS = archived PASS. `exp7.db` SHA-256, 13 runs and 309 checkpoints unchanged. | CONFIRMED |
| F31 | Sensitivity | AP-H07 t1 D would pass behaviourally if the scope rule were ignored | Public 1/1, hidden 1/1 | Informative (would pass) |
| F32 | CLI M1 | Frozen hash `4ffc21b6…4988`, amended `c1ef160e…1aeb`, diff limited to `study2` wiring, other 8 sources unchanged, regression test fails on frozen and passes on amended | All confirmed. Reverting only the `cli.py` hash reproduces manifest `7c0ec805…`. | CONFIRMED |
| F33 | Tests | `pytest -q tests/test_adaptive_analysis.py` | 12 passed in 8.78 s. 70 Exp 7 tests collected (69 + 1). | CONFIRMED |
| F34 | Tests | §7 "392 passed" for the full regression suite | Not re-run: the suite writes to `results/hivo_lab.db` (F35) | UNVERIFIABLE |
| F35 | Preserved records | `hivo_lab.db` has 45 runs; `results/runs` has 45 files; neither written | 48 runs and 48 files. 2 runs and 2 exports created during Exp 7 (12-15 04:45:07 and 04:53:49 local). DB mtime 04:53:49. 46 predate Exp 7, and 46/46 payloads equal their pre-Exp 7 exports. | **DISCREPANCY-major** |
| F36 | Arithmetic | Report preamble: "12 confirmatory/diagnostic runs + 2 exploratory runs" | `exp7.db` holds 13 runs: 11 + 2 | DISCREPANCY-minor |
| F37 | Arithmetic | §3.5 cost/autonomy table; "+64% tokens per task"; "+47% executor tokens"; planner times; tasks/h | All exact (+64.0%, +47.0%). B mean subagents 1.13 = 27/24 = 1.125 (rounding). | CONFIRMED |
| F38 | Arithmetic | §3.6: prompt chars 940/1,336/2,413/2,674; token-cap stops 6/16, 12/16, 7/13, 7/9; output tokens C 796 vs A 1,191; "92–95% input" | All exact (input shares 91.9–95.2%) | CONFIRMED |
| F39 | Walkthroughs | §5.1 prompt text, SHA prefixes, delegation counts, diffs; §5.2 D prompt and directive; §5.4 local examples | Prompt equals archive byte-for-byte; `efd68562…41c8` and `3fde40fc…129f` match; B 1 spawn, 1 handoff, 1 revision; C none; all §5.4 numbers match | CONFIRMED |
| F40 | Walkthroughs | §5.2 "C changed only the three editable files" | C also modified its workspace copy of `test_public.py` (logged as an agent test file; scoring used the frozen test) | DISCREPANCY-minor |
| F41 | Walkthroughs | §5.3 "the tasks failed in 26.6 s" | AP-H08 26.6 s; AP-H11 22.0 s | DISCREPANCY-minor |
| F42 | Runs | §2 run table windows (UTC) | All 13 windows match event timestamps | CONFIRMED |
| F43 | Runtime | Planner medium and executor low effort (Frontier); low effort, T = 0, seed 42/43 (Local); planner isolation flag | Frontier: planner 48/48 medium, executor 94/94 low. Local: all requests low, T = 0.0. `planner_isolation_verified` true in 88/88 planner calls. | CONFIRMED |

---

## 3. Detailed Results

### 3.1 Recomputed Study 1 tables (check 1)

Script `s1_tables.py`. A cell is evaluable when `task_success` is a bool and unavailable when it is `null`. Failure stage is `extra.failure_stage`. A timeout counts as a planner timeout when `planner_metrics.timed_out` is true.

| Profile · budget | Arm | Attempted = evaluable | Passed | Failed | Unavailable | Failure stages (recomputed) |
|---|---|---|---|---|---|---|
| Frontier · downstream | A | 24 | 24 | 0 | 0 | — |
| | B | 24 | 23 | 1 | 0 | failed_verification 1 |
| | C | 24 | 24 | 0 | 0 | — |
| | D | 12 | 11 | 1 | 0 | worker_failure 1 (scope rule) |
| | E | 12 | 10 | 2 | 0 | invalid_plan 2 |
| Frontier · total_matched | C, D | 0 | — | — | 24 | infrastructure_unavailable 24 (`provider_token_cap_unsupported`) |
| Local · downstream | A | 16 | 6 | 10 | 0 | executor timeout 5, worker_failure 1, failed_verification 4 |
| | B | 16 | 3 | 13 | 0 | executor timeout 4, worker_failure 3, failed_verification 6 |
| | C | 16 | 4 | 12 | 0 | timeout 7 (3 planner, 4 executor), failed_verification 5 |
| | D | 12 | 2 | 10 | 0 | timeout 4 (3 planner, 1 executor), worker_failure 1, failed_verification 5 |
| | E | 12 | 2 | 10 | 0 | invalid_plan 2, worker_failure 2, failed_verification 6 |
| Local · total_matched | C | 12 | 3 | 9 | 0 | executor timeout 2, worker_failure 6, failed_verification 1 |
| | D | 12 | 4 | 8 | 0 | planner timeout 1, worker_failure 4, failed_verification 3 |

**Categories (downstream), passed/evaluable**

- Frontier, A·B·C·D·E: localized 6/6·6/6·6/6·3/3·3/3; multi-file 6/6·5/6·6/6·3/3·3/3; workstreams 6/6·6/6·6/6·2/3·2/3; debugging 6/6·6/6·6/6·3/3·2/3.
- Local, A·B·C·D·E: localized 1/4·1/4·3/4·1/3·2/3; multi-file 4/4·1/4·0/4·1/3·0/3; workstreams 0/4 for A–C and 0/3 for D–E; debugging 1/4·1/4·1/4·0/3·0/3.

These match report §3.3 exactly, as do the unrun counts (Frontier 96 executed / 84 unrun; Local 72 / 108) and supervision (0 help requests and 0 interventions in 96 + 72 + 24 = 192 scored cells). The engine's own held-out verdicts in `analysis_summary.json` are `inconclusive_mixed` / `no_speed_improvement` / `autonomous_floor_tied` for both profiles. Applying the protocol rule to the auditor's numbers gives the same result: every C-vs-A and C-vs-B CI includes 0, and Frontier C is reliably slower.

### 3.2 Paired contrasts (check 2)

Script `contrasts.py`.

- **Estimator.** Paired difference = treatment − base on evaluable pairs only, averaged within each task first and then across tasks.
- **CI.** Task-cluster bootstrap, 10,000 resamples, 2.5/97.5 percentiles with linear interpolation.
- **Pairing.** Frontier pairs on `(case_id, trial)`. Local pairs on `(case_id, seed)`, pooling seeds 42 and 43.
- **RNG.** Two variants were run: (i) the auditor's own RNG (`Random(7)`, index draws); (ii) a replica of the engine's RNG protocol (`Random(20261214).choices` over sorted task means, with seed + 1 for wall time). Variant (i) gives identical success CIs and wall-time CIs within 1.6 s; variant (ii) matches every reported CI exactly.

| Contrast | Frontier Δ pp [CI] · W/L/BP/BF | Local Δ pp [CI] · W/L/BP/BF | vs report |
|---|---|---|---|
| C vs A | +0.00 [0.00, 0.00] · 0/0/24/0 | −12.50 [−45.83, +20.83] · 2/4/2/8 | exact |
| C vs B | +4.17 [0.00, +12.50] · 1/0/23/0 | +12.50 [−8.33, +37.50] · 2/1/2/11 | exact |
| D vs C | −8.33 [−25.00, 0.00] · 0/1/11/0 | −8.33 [−33.33, +16.67] · 1/2/1/8 | exact |
| D vs B | −8.33 [−25.00, 0.00] · 0/1/11/0 | 0.00 [−33.33, +33.33] · 2/2/0/8 | exact |
| B vs A | −4.17 [−12.50, 0.00] · 0/1/23/0 | −25.00 [−54.17, 0.00] · 1/4/2/9 | exact |
| C vs E | +16.67 [0.00, +41.67] · 2/0/10/0 | +8.33 [0.00, +25.00] · 1/0/2/9 | exact |
| D vs E | +8.33 [−16.67, +33.33] · 2/1/9/0 | 0.00 [−25.00, +25.00] · 1/1/1/9 | exact |
| A vs E | +16.67 [0.00, +41.67] · 2/0/10/0 | +25.00 [−8.33, +58.33] · 4/1/1/6 | exact |
| B vs E | +16.67 [0.00, +41.67] · 2/0/10/0 | 0.00 [−33.33, +33.33] · 2/2/0/8 | exact |

**Named pairs, reproduced exactly**

- Frontier: C>B `AP-H06@2`; D<C `AP-H07@1`; E lost `AP-H08@1` and `AP-H11@1`.
- Local: C>A `AP-H01@43`, `AP-H02@42`; C<A `AP-H04@42`, `AP-H04@43`, `AP-H05@42`, `AP-H06@42`; C>B `AP-H02@42`, `AP-H03@42`; C<B `AP-H04@42`.
- Wall time C − A: Frontier +38.5 s [34.1, 42.7]; Local +6.6 s [−32.5, +40.6].

**§3.4 cross-pairs (local seed 42, 12 pairs each), reproduced exactly**

| Contrast | Δ pp [CI] | W / L | Wall-time Δ s [CI] |
|---|---|---|---|
| C(total) vs A | −16.67 [−58.33, +25.00] | H01, H02 / H04, H05, H06, H11 | −30.3 [−73.8, +12.0] |
| C(total) vs B | +8.33 [−25.00, +41.67] | H01, H02, H03 / H04, H11 | −13.1 [−50.8, +25.2] |
| D(total) vs A | −8.33 [−41.67, +25.00] | H01, H02 / H04, H05, H06 | −40.3 [−81.1, +0.3] |
| D(total) vs B | +16.67 [−16.67, +50.00] | H01, H02, H03 / H04 | −23.0 [−58.7, +13.6] |
| D(total) vs C(total) | +8.33 [0.00, +25.00] | H11 / — | −10.0 [−42.3, +16.6] |
| C total vs C downstream | 0.00 [−25.00, +25.00] | H01 / H11 | −29.5 [−80.8, +15.0] |
| D total vs D downstream | +16.67 [−16.67, +50.00] | H01, H02, H11 / H05 | −42.2 [−89.7, −0.5] |

**Reproducibility.** In 18 task/arm pairs both seed-42 runs produced a planner prompt. Planner inputs were byte-identical in 18/18 and outputs in 1/18 (`arm_c_task_only`, AP-H05).

### 3.3 Sealed scoring consistency (check 3)

Script `sealed.py`.

**Rule.** A cell should pass only if all of these hold:

- public and hidden pytest `passed = true`, authoritative, `passed_count == expected_count`, 0 failed or errored tests, and no isolation violations;
- `untouched_files_ok = true`;
- no `scope_violations`.

**Result.** 0 contradictions across 192 evaluable held-out cells (116 passes, 76 failures). Failure evidence:

| Failure evidence | Cells |
|---|---|
| Public and hidden failed | 41 |
| Hidden only | 19 |
| Public only (local s42 C AP-H12) | 1 |
| Tests not run: 7 planner timeouts, 4 invalid plans, 3 local final workspaces that failed the AST check (A 1, B 2) | 14 |
| Protected-file or scope rejection (AP-H07 D) | 1 |

Twenty-seven passing cells had agent-edited test files. These were logged and scored against the frozen tests.

**Named cells**

| Cell | Archived | Validation evidence | Consistent |
|---|---|---|---|
| Frontier AP-H06 t2 B | FAIL, `failed_verification` | public 1/1; hidden 1 passed / 1 failed of 2; untouched; no scope violation; agent claimed success | yes |
| Frontier AP-H06 t2 C | PASS | public 1/1; hidden 2/2; changed `signature.py`, `verifier.py` only | yes |
| Frontier AP-H07 t1 C | PASS | public 1/1; hidden 1/1; untouched; `agent_test_files_touched = ['test_public.py']` | yes |
| Frontier AP-H07 t1 D | FAIL, `worker_failure` | tests not run; `untouched_files_ok = false`; `scope_violations = ['config_values.py']`; created `config_values.py` | yes |
| Frontier AP-H08 t1 E | FAIL, `invalid_plan` | `initial_admission` rejected: `invalid_schema`, `org.task_characteristics has an invalid type or value: [...]`, `decoder_tolerated = false`; 0 executed nodes; 26.6 s | yes |
| Frontier AP-H11 t1 E | FAIL, `invalid_plan` | same error class (list given for `task_characteristics`); 0 executed nodes; **22.0 s** | yes |

### 3.4 Leakage and isolation (check 4)

Script `leakage.py`, plus §S5–S7 and §S12 of `supplementary.py`.

**(a) Hidden tests → model inputs: no leakage found.**

- **Markers.** For each of the 15 fixtures the audit used distinctive hidden-test markers: test function names, and lines of 24 or more characters that do not appear in the task text, the public test or any source file. Generic idioms such as `with pytest.raises(X):` were excluded. This gave 180 markers. Positive control: every marker is found in its own hidden test.
- **Fields scanned (all 246 Study 1 cells, pilots included):** planner input, planner visible output, executor user input, D snapshot, common runtime instructions, E organization trace (designer output), executor-side events (model responses, tool calls and outputs; evaluator events excluded) and Frontier delegation events.
- **Result: 0 hits.**
- **D snapshots** (42 with content): all ≤ 4,096 bytes, all inside the planner input, only public file names, never `test_hidden`.

**(b) Packages: no hidden-test content and no credentials.**

- Of 744 + 6 files, none contains a full hidden test file.
- One marker hit: the dev-pilot diff `exp7_pilot_frontier_v1__AP-D02__arm_c_task_only__t1.diff` contains an agent-written `def test_unknown_tier_raises_value_error():`. It coincides with a hidden-test name, but it is the agent's own output, the task says "unknown tiers raise `ValueError`", and the cell is a dev pilot. **Benign.**
- Secret scan: 0 OpenAI, GitHub or AWS keys, JWTs, bearer tokens or auth headers. The single `key=value` hit is the synthetic fixture string `tok_abcdefghijkl` in an agent test for the AP-H09 redaction task. None of the 8 actual `~/.codex/auth.json` values of 20 or more characters occurs in any package file; values were compared, never printed.
- `test_hidden` appears in 206 package files only as the evaluator target name `"test_hidden.py"` in validation metadata.

**(c) Host strings: none in retained material.**

- `Hivo Lab`, `test_hidden`, `gold_files`, `EXPERIMENT_7`, `harrtest` and `SKILL.md` appear 0 times in executor-visible material (runtime instructions + user input + executor events + delegation events) of any cell.
- In the packages, only the `test_hidden.py` target name occurs.
- No stored cell record contains any path string: `_hivo_exp7_sandbox`, `hivo_exp7_ws_`, `Hivo Lab` and `rootdir:` all occur 0 times.

**Evidence that contradicts "every evaluated session ran in `_hivo_exp7_sandbox` with zero access to the checkout"** (F12, F13, F14):

1. **Frontier executor has no filesystem sandbox.** `executor.py` (`FrontierCodexRunner.run_executor`, L2657; flag at L2717) launches `codex exec … --enable multi_agent_v2 -s danger-full-access -C <sandbox>\exec_ws`.
   - The working directory is under `D:\projects\Ai\_hivo_exp7_sandbox`, but the checkout `D:\projects\Ai\Hivo Lab` is a sibling and fully reachable. It contains `experiments/adaptive_prompting/cases.py` with every hidden test and gold file.
   - `py_env` is a directory junction to `D:\projects\Ai\Hivo Lab\.venv` (`_prepare_sandbox`, L2450).
   - Codex stdout events and rollout files are parsed for telemetry and then discarded. `command_executions` and `file_changes` occur 0 times in `exp7.db` and the raw logs, and sandboxes are deleted. **Non-access therefore cannot be verified.**
   - No retained output shows access. Because a leak would lift all arms equally, it could contribute to the Frontier ceiling (A 24/24) but would not favour C.
2. **Local workspaces are inside the checkout.** `cli._cmd_study1` passes no `workspace_root`, and `study1.run_study1_cell` (L709; `root = (workspace_root or PROJECT_ROOT)`, L768) then uses `TemporaryDirectory(prefix="hivo_exp7_ws_", dir=root)` (L785). Local executor workspaces were therefore `D:\projects\Ai\Hivo Lab\hivo_exp7_ws_*`, not the sandbox; the CLI replay also deliberately uses `results/adaptive_prompting/raw/_ephemeral_replay`.
   - Mitigation: local tools are confined by `resolve_sandbox_path`. Across 1,278 local tool events there were 0 `path_outside_workspace` errors and 0 suspicious arguments (`..\`, `os.listdir`, `open(`, `cases.py`, `test_hidden`, `D:\`…). `pytest -q` output exposes no paths.
3. **Host skills are disabled by configuration only.** The per-trial `config.toml` disables every `SKILL.md` found: today 2 under `~\.agents\skills`, 3 under `~\.copilot\skills` and 14 under `~\.codex\skills`, plus system skills.
   - No `AGENTS.md`, `.agents` or `.codex` exists in `D:\`, `D:\projects` or `D:\projects\Ai`.
   - The preflight finding (`harrtest` inherited) and runtime skill state are not retained. **UNVERIFIABLE.**
4. **Planner isolation is consistent with the protocol.** Frontier planners are read-only with shell disabled, run in an empty directory, at medium effort (48/48 requests). `planner_isolation_verified = true` in 88/88 planner calls.

### 3.5 Handoff fidelity (check 5)

Script `handoff.py`, plus §S5 of `supplementary.py`.

| Profile · budget | C (planner output → executor) | D | Byte-equal (stored text) | SHA-256(stored) = recorded | Recorded planner = executor = request-event SHA | Second copy appended |
|---|---|---|---|---|---|---|
| Frontier · downstream | 24/24 | 12/12 | 36/36 | 33/36 (3 AP-H09: redacted) | 36/36 | 0 |
| Local · downstream | 13/13 (3 planner timeouts → no executor) | 9/9 (3 timeouts) | 22/22 | 22/22 | 22/22 | 0 |
| Local · total | 12/12 | 11/11 (1 timeout) | 23/23 | 21/23 (2 AP-H09: redacted) | 23/23 | 0 |
| Dev pilots | 6/6 | 6/6 | 12/12 | 12/12 | 12/12 | 0 |

- **AP-H09 redaction.** In the 5 AP-H09 cells, the archived text has `[SECRET…` replaced by `***`. The recorded planner, executor and request hashes are equal to one another. For A cells, the recorded hash equals SHA-256 of the unredacted task, so the redaction is storage-side and not a handoff fault. It does make the archived AP-H09 prompts, snapshots and A/B inputs non-byte-exact (F16).
- **No hidden rescue.** No C/D prompt contains the task text verbatim, and in every cell the executor input equals the planner output exactly.
- **Prompt diagnostics.** Lost requirements: 0 everywhere. Invented constraints: Frontier C 0/24, D 1/12; Local C 1/13, D 1/9. Total budget (not in the report): C 2/12, D 1/11.
- **Arms A and B.** A input equals `case.task`. B input equals the frozen instruction + `\n\n` + task, and the prefix hash is `df12ca50…`.
- **Freeze timing.** All 216 held-out cells carry manifest `7c0ec805…`. The pilots carry the pre-freeze `35e1d042…`. The manifest was frozen at 16:59:51 UTC, before the first held-out event at 19:40 UTC.

### 3.6 Study 2 (check 6)

Script `study2_check.py`, plus §S9 of `supplementary.py`.

- **Cells.** 63 in total: main 54, relaxed 4, maxctx 2, exploratory 3.
- **Effective request.** In all 63 cells, `think` = effort, `options.num_predict` = cap, `num_ctx` matches (8,192 for the control; 16,384 otherwise), `temperature` matches (0.0 in 60 cells, 1.0 in the 3 exploratory cells), `seed` = 42, the timeout matches, the model is `gpt-oss:20b`, `cap_silently_clipped` is false and `thinking_content_collected` is false. No `top_p` is sent.
- **Privacy.** No non-empty field named `thinking`, `reasoning_content` or `reasoning_text` exists in any cell.

| Group | Cells | Visible | Stops | Clipped |
|---|---|---|---|---|
| High, T = 0 | 24 | **0** | length 19, timeout 5 (4 × 8,192 @ 600 s; 1 × NL @ 150 s) | 0 |
| High 8,192 @ 1,500 s | 4 | 0 | length 4 (821.4, 823.9, 815.8, 905.5 s) | 0 |
| High 12,288 @ 2,100 s | 2 | 0 | length 2 (1,615.2, 1,698.1 s) | 0 |
| Medium | 18 | 10 | stop 8, length 8, timeout 2 | 0 |
| Low | 18 | 18 | stop 18 | 0 |

**§4.3 matrix.** Every row's visible count, mean output tokens, stop reasons, JSON valid/admitted counts, blinded-useful counts and median TTFVA were reproduced. Examples:

- control medium: mean 1,202.5 tokens; JSON 1/2 valid, 0/2 admitted; TTFVA 75.1 s;
- sweep medium 4,096: 2,820 · 2,396 tokens; TTFVA 100.1 · 198.1 s;
- supplement medians 818.6 s · 864.7 s.

**Presentation issues (F21)**

- High @ 4,096: the report's "394–420 s" are the two per-format medians; per-cell times are 383.9–446.3 s.
- §4.2 "818–906 s" should be 815.8–905.5 s (9.05–10.04 tok/s).
- 12,288 tokens took 1,615.2–1,698.1 s, i.e. **7.24–7.61** tok/s, not 7.3–7.6.

**JSON admission (F22).** In all 4 low-effort JSON cells (deadline 1,536; sweep 1,536/4,096/8,192), **AP-D03 is admitted and AP-D01 is rejected** — the reverse of report §4.4 item 4.

**Blinded review**

- **Packet.** Items expose only `blind_id`, `case_id`, `editable_files`, `plan_text`, `public_files` and `task`. The packet is byte-identical to `D:\projects\Ai\_exp7_blind_review\packet.json`, and the external `review_scores.json` parses equal to the repo copy (it differs only in a trailing CRLF).
- **Key map.** All 28 key-map entries resolve to DB cells, and the DB-merged labels match the score file (0 mismatches).
- **Counts.** 20/28 useful; low NL 8/8; medium @ 8,192 4/4 (medium @ 4,096 3/3; medium @ 1,536 1/3; low JSON 4/10).
- **Criteria met.** Requirement 20, delegation 28, dependencies 28, integration 13, verification **5**, recovery 12.
- **Agreement with the deterministic rubric.** Overall usefulness 19/28 = **0.68** (this is the report's 0.68). Per criterion: requirement 0.68, delegation 0.61, dependencies 0.75, integration **0.39**, verification **0.21**, recovery 0.46 (mean 0.52).

**Exploratory T = 1.0.** Every value in report §4.5 is exact:

- AP-D01 NL: `length`, 8,192 tokens, 946.5 s.
- AP-D03 NL: `stop`, 7,806 tokens, 2,264 characters, TTFVA 775.9 s, done 837.9 s, rubric 6, execution could begin.
- AP-D01 JSON: `length`, 8,192 tokens, 1,317.5 s.

The T = 0 comparators are 821.4, 815.8 and 823.9 s. Low NL rubric scores are [6, 6], [6, 5] ×3 (mean 5.5–6.0), with medians of 47.2–70.2 s. One-sided Fisher exact p for 1/3 vs 0/4 is 3/7 = 0.4286.

### 3.7 Experiment 6 trace verification (check 7)

Script `exp6_check.py`, plus §S10 of `supplementary.py`. Source: `results/hivo_lab.db`, read-only.

| Run | High-effort cells | Designer outcomes | Visible content | Effective designer limits |
|---|---|---|---|---|
| `68e98a1ec45c` (organization_design, equal budget) | 24 (12 `dynamic_org_high` + 12 `adaptive_org`) | 13 `length` + 11 timeouts | 0 | 1,536 tokens · 150 s · high · `num_ctx` 8,192 |
| `27c6b7540b0c` (practical) | 6 | 6 `length` | 0 | 1,536 · 150 s |
| `fe714ea29dbf` (planning_qualification, Gate 3) | 32 | 32 `length` | — | **matched_budget_high: 158–315 tokens · ≈120 s (16 cells); extended_budget_high: 2,048 tokens · ≈240 s (16 cells)** |

The 32/32 `length` result is confirmed. The "cap 1,536" label and the sentence "Exp 6 never tested high effort with a larger budget" are not (F27): Gate 3's extended budget tested 2,048 tokens and still ended by `length` in 16/16 cells. This supports, rather than weakens, the report's Study 2 conclusion.

A scan of every high-effort model request in all 48 `hivo_lab.db` runs (A.3) found a maximum cap of 2,048 tokens. That cap appears only in the 2026-12-12 qualification runs and in Gate 3. No preserved run used a high-effort cap of 4,096 tokens or more.

### 3.8 Packages (check 8)

Script `packages.py`. Each file's SHA-256 was recomputed by the auditor.

| Package | Files | Listed | Verified | Unlisted | `SHA256SUMS.txt` SHA-256 | Contents |
|---|---|---|---|---|---|---|
| `package/` | 744 | 743 | **743/743** | 0 | `272d86c7d2b3496b98da4fde52627edd72e23edc46cc856e0cc59baf9316d18f` (matches the report) | 246 trial rows (8 Study 1 runs incl. pilots and 24 unavailable); 60 Study 2 cells (54 + 4 + 2); `run_index` 11 runs; 246 prompts, traces and diffs; no exploratory run anywhere |
| `package_exploratory/` | 6 | 5 | **5/5** | 0 | `833d503a7ed86ab6e3b40a04995ee465aa5a0df5f1552fc1eb2cf110f392f88a` | 3 Study 2 cells (nl 2, json 1); empty `trials.jsonl`; `run_index` = the 2 exploratory runs only |

`trials.jsonl` `task_success` equals the DB value in 246/246 rows.

### 3.9 Replays (check 9)

**(a) Deterministic re-evaluation, without model calls (script `rebuild.py`).** Steps:

1. Start from fixture `agent_files`.
2. Apply the archived unified diffs (`extra.workspace_diff.diffs`) with an auditor-written patcher.
3. Check every reconstructed file against the archived `final_inventory` SHA-256.
4. Stage the original sources plus the edited editable sources plus the frozen `test_public.py` and `test_hidden.py`, as the sealed evaluator does.
5. Run `python -m pytest -q` separately on each test file in the scratch directory.

| Cell | Rebuilt files hash-match | Public (re-run) | Hidden (re-run) | Re-run verdict | Archived |
|---|---|---|---|---|---|
| Frontier AP-H06 t2 **C** | 4/4 | 1 passed | 2 passed | PASS | PASS |
| Frontier AP-H06 t2 **B** | 4/4 | 1 passed | **1 failed, 1 passed** | FAIL | FAIL (hidden 1/2) |
| Frontier AP-H06 t2 A | 4/4 | 1 passed | 2 passed | PASS | PASS |
| Frontier AP-H07 t1 C | 5/5 | 1 passed | 1 passed | PASS | PASS |
| Local AP-H04@42 A | 4/4 | 1 passed | 2 passed | PASS | PASS |
| Local AP-H04@42 C | 4/4 | 1 failed | 1 failed, 1 passed | FAIL | FAIL (public 0/1, hidden 1/2) |

B's failing hidden test is `test_nonce_bound_in_hmac_and_case_insensitive_prefix`, at `assert v.accept(1000, 'nonce-1', 'body', f'SHA256={sig_n1.upper()}', now=1000) is True` (`AssertionError: assert False is True`). This upgrades the report's §5.1 inference (case-sensitive `compare_digest(cleaned, expected)`) to a measured cause. The local C failure is `test_exact_limit_boundary_has_no_false_next_cursor` (`TypeError`).

**(b) Model replay (1 of the allowed 2).** Command: `.venv\Scripts\python.exe -m experiments.adaptive_prompting replay --case-id AP-H06 --arm arm_c_task_only --profile frontier_codex_gpt62sol --trial 2 --run-id exp7_s1_frontier_heldout_abc_r2`.

- **Execution.** Exit 0 in 81.7 s.
- **Verdict.** `replay_task_success = true`, `archived_task_success = true`, `verdict_match = true`.
- **Planner.** New stochastic sample: planner output SHA-256 `c510e24d…` (archived `efd68562…`), from the identical planner input `3403a4a0…`. Handoff exact, public 1/1, hidden 2/2, 0 subagents, 2 revisions.
- **`exp7.db` unchanged.** Before and after: 79,118,336 B, mtime 04:43:59.318, SHA-256 `164073…505e`, 13 runs and 309 checkpoints.
- **Clean-up.** The sandbox directory was empty again afterwards.

### 3.10 Sensitivity check: AP-H07 trial 1 arm D (check 10)

The workspace was rebuilt hash-exact (6/6 files, including the created `config_values.py`) and staged with the scope rule ignored: sources + three edited loaders/merger + `config_values.py` + frozen tests.

**Result: public 1 passed, hidden 1 passed.** D's behaviour would have passed. Its failure is purely the frozen rule that rejects new production files. This is consistent with the report's §5.2 reading ("a scope-rule failure … not a demonstrated behavioral bug").

### 3.11 CLI amendment (check 11)

- **Frozen file.** `raw/frozen_sources/cli.py` text (UTF-8 read, newline-normalized) has SHA-256 `4ffc21b642a7e280d5157bbe13ef54bef10ab3fd20412c7549b1538f6ea94988`, equal to manifest `source_hashes["cli.py"]`. The raw-bytes hash is `b1f20c33…` because the file uses CRLF.
- **Current file.** `cli.py` is `c1ef160e7556f0167946a05bb4d261fa43bfca8622fe4297f099e7a336821aeb`.
- **Other sources.** The other 8 pinned sources match the manifest, and there are no unpinned `.py` files.
- **Manifest drift.** `build_exp7_manifest()` now yields `4a03b21f…`, so `--verify` reports `ok: false`. Substituting only the frozen `cli.py` hash reproduces `7c0ec805…` exactly, so the drift is solely M1.
- **Diff scope.** Four hunks, all inside `_cmd_study2`: timeout defaulting, kwargs incl. `max_tokens_grid`, `run_calibration` and `temperature`, and preferring `run_study2`. Plus the `study2` subparser: `--timeouts` default `None`, `--run-calibration`, `--temperature`. The change is limited to `study2` argument wiring.
- **Tests.**
  - `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q tests/test_adaptive_analysis.py` (with `--basetemp` pointed at scratch): **12 passed in 8.78 s**.
  - In a scratch copy of `experiments/`, `core/` and the test file, `test_cli_study2_forwards_caps_deadline_calibration_and_temperature` **passes** with the amended `cli.py` and **fails** with the frozen one (`unrecognized arguments: --temperature 1.0`), as the report states.
  - `--collect-only` over the four `tests/test_adaptive_*.py` files collects 70 tests.

### 3.12 Preserved records (check 12)

Script `preserved.py`.

**`results/hivo_lab.db` now holds 48 runs, not 45.**

| Run | Created (UTC) | Relative to Exp 7 |
|---|---|---|
| 45 Experiment 1–6 runs | up to 2026-12-13T20:18:41Z | before |
| `a80207c87826` (`tool_calling`, `qwen2.5-coder:1.5b`) | 2026-12-13T22:03:36Z (12-14 00:03 local) | before |
| `aed74f0b3da3` | **2026-12-15T02:45:07Z** | during |
| `46f96c6f6a5d` | **2026-12-15T02:53:49Z** | during |

The two runs created during Experiment 7 have the same configuration: `tool_calling`, `simplified_protocol`, one case `tc_01_list_root`, `qwen2.5-coder:1.5b`.

- The DB mtime is **2026-12-15 04:53:49 local**. No `case_checkpoints` row is newer than 2026-12-13T20:18:41Z.
- **`results/runs/*.json`: 48 files.** 46 have mtimes before Experiment 7. **`aed74f0b3da3.json` (04:45:07) and `46f96c6f6a5d.json` (04:53:49) were written during Experiment 7.**
- **Integrity of history.** For 46/46 pre-Experiment 7 runs, the DB payload equals the JSON export written before Experiment 7. Historical content is intact.
- **Likely mechanism (inference).** `tests/test_server.py::test_real_single_case_run_and_sse_stream_via_api` posts exactly this run to the live FastAPI app, which persists through `core.metrics.DB_PATH = results/hivo_lab.db` and exports to `results/runs`. The two timestamps fall inside the regression-suite runs described in report §7. Running the full suite therefore writes to the preserved records; this is why the auditor did not re-run it (F34).
- Even the protocol's starting baseline of "45 runs / 45 exports" was already 46 at the start of Experiment 7.

### 3.13 Report arithmetic and walkthroughs (check 13)

Scripts `arith.py`, `walkthrough.py`, plus §S2–S4 of `supplementary.py`.

**§3.5 cost and autonomy (downstream)**

| Profile · arm | Median / p95 wall (s) | Total tokens (planner) | Tokens per cell | Tasks / h | Delegation rate · mean subagents | Repairs |
|---|---|---|---|---|---|---|
| Frontier A | 48.0 / 64.2 | 1,593,732 (0) | 66.4k | 73.29 | 0/24 · 0 | 0 |
| Frontier B | 59.4 / 70.2 | 1,569,946 (0) | 65.4k | 59.61 | 22/24 · 1.125 | 0 |
| Frontier C | 88.5 / 114.4 | 2,614,178 (271,675) | 108.9k | 41.08 | 1/24 · 0.083 | 25 |
| Frontier D | 85.2 / 115.2 | 1,191,841 (147,386) | 99.3k | 38.55 | 0 · 0 | 0 |
| Frontier E | 68.3 / 86.3 | 801,880 (157,128) | 66.8k | 47.44 | 0 · 0 | 0 |
| Local A | 207.5 / 241.5 | 230,963 (0) | 14.4k | 7.25 | 0 · 0 | 14 |
| Local B | 189.9 / 241.2 | 257,135 (0) | 16.1k | 3.83 | 0 · 0 | 14 |
| Local C | 165.1 / 334.6 | null (3 planner cells null) | — | 4.58 | 1/16 · 0.0625 | 9 |
| Local D | 131.3 / 310.9 | null (3 planner cells null) | — | 3.39 | 0 · 0 | 7 |
| Local E | 74.5 / 154.0 | 50,090 (24,179) | 4.2k | 6.86 | 0 · 0 | 0 |

- **Ratios.** C vs A: +64.0% tokens per cell and +47.0% executor tokens per cell (97,604 vs 66,406).
- **Planner time.** Frontier C 491.6 s, D 246.9 s; Local C 1,155.3 s, D 1,030.0 s.
- **Other columns.** Help requests and interventions are 0 everywhere. Frontier `cost_usd` is `null` in 120/120 cells.

**§3.6 mechanism (local, executed cells)**

| Arm | Median prompt chars | Token-cap stops | Median executor output tokens | Input share |
|---|---|---|---|---|
| A | 940 | 6/16 | 1,191 | 91.9% |
| B | 1,336 | 12/16 | 1,103 | 93.3% |
| C | 2,413 | 7/13 | 796 | 95.2% |
| D | 2,674 | 7/9 | 910 | 94.6% |

All match the report. The cap is checked between requests, so token-limited cells overran 16,000 by up to 3,495 tokens (maximum observed 19,495), equally across arms. "Hard" therefore means "stop at or after the cap".

**§5 walkthroughs**

- **§5.1.** The quoted C prompt equals the archived prompt byte-for-byte (whitespace-trimmed). Planner and executor SHA-256 are both `efd68562…41c8`.
  - Delegation: C has 0 subagents; B has 1 `spawn_agent`, 1 handoff and 1 revision.
  - Both arms changed only `signature.py` and `verifier.py`. A passed in trials 1 and 2.
  - Both quoted `verify_hmac` diff lines are present in the respective diffs.
- **§5.2.** The D prompt SHA `3fde40fc…129f` is identical on both sides. Both quoted sentences, including "Share value parsing between the loaders…", are present in D and absent from C. D had 0 subagents and created `config_values.py`.
  - C's `workspace_diff.modified_files` includes `test_public.py` (F40).
- **§5.3.** The error text, `invalid_schema` and `decoder_tolerated = false` are confirmed. Durations are 26.6 s and **22.0 s** (F41).
- **§5.4.**
  - AP-H02@42 C: 2,136 characters, planner 37.8 s, only `balancer.py` edited, PASS, 133.8 s.
  - AP-H02@42 A: `token_limit`, 0 files changed, `worker_failure`.
  - AP-H04@42 C: planner 78.3 s, 2,895 characters, `cursor.py` and `store.py` edited, `token_limit`, public failing and 1 hidden test failing.
  - AP-H04@42 A: same files, PASS, 231.6 s.
  - All match.
- **§2 run windows and runtime.** All 13 run windows match event timestamps. Executor and planner efforts, T = 0 and seeds match the stated settings (F43).

### 3.14 Audit side effects and concurrent changes (disclosure)

- **Writes by the auditor.** The auditor wrote only `EXPERIMENT_7_AUDIT.md` in the repository. All other work was in `D:\projects\Ai\_exp7_audit_scratch\`, which has been deleted.
- **Side effects of the two sanctioned commands (model replay; `pytest tests/test_adaptive_analysis.py`).** Both create and delete temporary directories inside `results/adaptive_prompting/raw/` (`_ephemeral_replay/replay_*`, `_pytest_scratch/case_*`). A before/after listing of `results/` shows **no file added, changed or removed**. The only changes are directory mtimes: `raw/` 04:47:07 → 05:16:52 and the pre-existing, empty `raw/_ephemeral_replay/` 04:47:05 → 05:16:48.
- The replay also created and removed one sandbox under `D:\projects\Ai\_hivo_exp7_sandbox`, and used one Frontier planner call and one executor call.
- `exp7.db` and `hivo_lab.db` SHA-256 values are identical at the start and end of the audit.
- **Concurrent changes not made by the auditor.** `EXPERIMENT_7_PROTOCOL.md` (19,515 → 19,527 B) and `TODO.md` were modified by another process at 04:57:34, during the audit.

---

## 4. Unverifiable Items

| Item | Reason |
|---|---|
| Frontier executors never read the checkout or hidden tests (F13) | Executor ran with `danger-full-access`; codex command traces and rollouts were parsed then discarded, so no record of executed commands exists. |
| Host skills actually disabled at runtime; preflight caught `harrtest` (F14) | Only code/config evidence; no preflight or runtime skill record retained. |
| Independence of the blinded reviewer | Only the artifacts can be checked. The packet is blinded, the scores are consistent and the external copy is identical. |
| Full regression suite "392 passed" (F34) | Not re-run, because the suite writes to the preserved `results/hivo_lab.db` (test_server). The 70 Experiment 7 tests were collected and `test_adaptive_analysis.py` passes 12/12. |

---

## 5. Required Corrections to `EXPERIMENT_7_REPORT.md`

(Not applied by the auditor.)

| # | Severity | Location | Current text | Corrected value |
|---|---|---|---|---|
| 1 | **major** | §2, bullet "Preserved records" | "`results/hivo_lab.db` (45 runs) and `results/runs/*.json` were not written." | "`results/hivo_lab.db` holds 48 runs and `results/runs/` holds 48 JSON exports. 46 predate Experiment 7, including `tool_calling` run `a80207c87826` (2026-12-13T22:03Z), so the baseline was 46, not 45. Two `tool_calling` runs (`aed74f0b3da3` at 2026-12-15T02:45:07Z and `46f96c6f6a5d` at 02:53:49Z) and their exports were written during Experiment 7 by the regression-suite runs in §7, consistent with the live-server test `tests/test_server.py::test_real_single_case_run_and_sse_stream_via_api`. Historical content is unchanged: 46/46 pre-Experiment 7 payloads equal their exports." Add to the §7 "Regression suite" bullet: "The full suite persists one `tool_calling` run to `results/hivo_lab.db` per run." Add to Protocol §6 a deviation stating that the header line "45 runs / 45 exports … strictly read-only" was not met. |
| 2 | **major** | §2, bullet "Isolation"; §9 "Uncertain"; Protocol §6 (new limitation, since §2 is frozen) | "every evaluated session ran in `D:\projects\Ai\_hivo_exp7_sandbox` (outside the checkout) with scrubbed environment …" (and protocol §2 "Zero access to the Hivo Lab checkout …") | "Frontier planner and executor sessions ran in per-trial directories under `D:\projects\Ai\_hivo_exp7_sandbox` with a scrubbed environment and an isolated `CODEX_HOME`. **The executor ran with `codex exec -s danger-full-access`, so filesystem access to the sibling checkout (including `cases.py` with hidden tests and gold files) was not technically prevented, and its `py_env` junction points into the checkout's `.venv`.** Executor command traces were parsed and not retained, so non-access cannot be verified; no retained output contains hidden-test content or host paths. **Local executor workspaces were temporary directories inside the checkout** (`hivo_exp7_ws_*`). The local agent could reach them only through path-confined tools; 0 escape attempts occurred in 1,278 tool events." In §9, add that the Frontier ceiling (A 24/24) could in principle be inflated by an undetectable leak. |
| 3 | minor | Preamble, first paragraph | "(12 confirmatory/diagnostic runs + 2 exploratory runs)" | "(11 confirmatory/diagnostic runs — 2 dev pilots, 6 Study 1 held-out, 3 Study 2 — + 2 exploratory runs; 13 runs in total)" |
| 4 | minor | §4.1 table, row `fe714ea29dbf`, column "Effective limits"; sentence below the table | "cap 1,536"; "Exp 6 never tested high effort with a larger budget." | "`matched_budget_high` (16 cells): per-call caps 158–315 tokens, ≈120 s; `extended_budget_high` (16 cells): 2,048 tokens, ≈240 s"; "Among the three Experiment 6 runs, high effort above 1,536 tokens was tested only in Gate 3's extended budget (2,048 tokens, ≈240 s; 16/16 `length`). No preserved Experiment 1–6 run used a high-effort cap ≥ 4,096 tokens (maximum 2,048)." |
| 5 | minor | §4.4 item 4 | "AP-D01 admitted, AP-D03 rejected in every low JSON cell" | "AP-D03 admitted, AP-D01 rejected in every low JSON cell (AP-D01: `invalid_conditional_branch`, `unexecutable_mandatory_responsibility`, `missing_required_artifact`)" |
| 6 | minor | §4.2, second bullet | "8,192 tokens in 818–906 s (≈9–10 tok/s); 12,288 tokens in 1,615–1,698 s (≈7.3–7.6 tok/s)" | "8,192 tokens in 816–906 s (≈9.0–10.0 tok/s); 12,288 tokens in 1,615–1,698 s (≈7.2–7.6 tok/s)" |
| 7 | minor | §4.3 table, row "sweep · high · 4,096", column "Stops" | "length (394–420 s)" | "length (per-cell 384–446 s; medians JSON 394 s · NL 420 s)" |
| 8 | minor | §5.3, last sentences | "No worker ran; the tasks failed in 26.6 s." | "No worker ran; AP-H08 failed after 26.6 s and AP-H11 after 22.0 s." |
| 9 | minor | §5.2, "Independent verdict" bullet | "C changed only the three editable files and passed public and hidden tests." | "C's production changes were limited to the three editable files (it also edited its workspace copy of `test_public.py`, logged as an agent test file; scoring used the frozen tests), and it passed public and hidden tests." |
| 10 | minor | §5 intro ("Exact prompts and full diffs …"); §3.5 "Handoff fidelity" bullet | Implies every archived prompt is byte-exact and SHA-verifiable | Add: "Archived texts for AP-H09 were secret-redacted at storage (`[SECRET…` → `***`). Archived AP-H09 prompts, snapshots and A/B inputs are therefore not byte-exact. For 5 C/D handoffs and 3 D snapshots the SHA-256 cannot be recomputed from the archive; the hashes recorded at run time agree with one another." |
| 11 | clarification | §4.4 item 5 | "Agreement between deterministic rubric and blinded reviewer: 0.68 (lowest for `integration` 0.39 and `verification` 0.21)." | "Agreement on overall usefulness (deterministic `semantically_useful` vs reviewer `overall_useful`): 19/28 = 0.68; per-criterion agreement 0.21–0.75 (mean 0.52), lowest for `integration` 0.39 and `verification` 0.21." |
| 12 | optional | §4.2, third bullet; §3.6 "hard 16,000-token budget" | "clamped from 914 s"; "hard … budget" | "clamped from 915 s (914.4 s before the engine's ceiling)"; "a 16,000-token budget enforced between requests (token-capped cells overran it by up to 3,495 tokens, symmetrically across arms)" |

**Recommendations (not corrections).** For any future confirmatory Frontier run:

- use a workspace-restricted sandbox (or an OS-level ACL or VM boundary), retain codex command traces in the evidence, and place local workspaces under the external sandbox root;
- make `tests/test_server.py` use an isolated database before the regression suite is run again on this machine.

---

## 6. Appendix — Commands and Scripts Run

All Python commands were run with `$env:PYTHONIOENCODING = "utf-8"; $env:PYTHONDONTWRITEBYTECODE = "1"`. Every SQLite connection used `mode=ro`. Scripts lived in `D:\projects\Ai\_exp7_audit_scratch\` (now deleted) and were run from there as `& "D:\projects\Ai\Hivo Lab\.venv\Scripts\python.exe" <script>.py`. Their exact contents follow in A.2. Run order:

1. `s1_tables.py`
2. `contrasts.py`
3. `sealed.py`
4. `leakage.py`
5. `handoff.py`
6. `study2_check.py`
7. `exp6_check.py`
8. `packages.py`
9. `rebuild.py`
10. `preserved.py`
11. `arith.py`
12. `walkthrough.py`
13. `supplementary.py`

All import `common.py`.

### A.1 PowerShell commands

```powershell
# Baseline / final integrity of evidence DBs (identical before and after the audit)
Get-FileHash "D:\projects\Ai\Hivo Lab\results\adaptive_prompting\exp7.db" -Algorithm SHA256   # 164073732319F3DC2748628C0EC8F878E5ABF5316E55204C7D67F57F89FB505E
Get-FileHash "D:\projects\Ai\Hivo Lab\results\hivo_lab.db" -Algorithm SHA256                  # D769ACCEAD24D93E7804BA1F4B6F468FD02A86DF7DD31163B52E1360D87F3349
git -C "D:\projects\Ai\Hivo Lab" --no-pager status --short ; git -C "D:\projects\Ai\Hivo Lab" --no-pager log -3 --format="%H %ci %s"
Get-ChildItem "D:\projects\Ai\Hivo Lab\results\runs" -Force | Sort-Object LastWriteTime -Descending | Select-Object -First 8 Name, Length, LastWriteTime, CreationTime

# Repo files modified since Experiment 7 started (2026-12-14 15:00 local)
$start = Get-Date "2026-12-14T15:00:00"
Get-ChildItem "D:\projects\Ai\Hivo Lab" -Recurse -Force -File | Where-Object { $_.LastWriteTime -ge $start -and $_.FullName -notmatch '\\(\.venv|node_modules|\.git|__pycache__|\.pytest_cache)\\' } | ForEach-Object { "{0:o}  {1}" -f $_.LastWriteTime, $_.FullName } | Sort-Object

# Ancestor AGENTS.md / skills directories that codex could inherit
foreach ($d in @("D:\", "D:\projects", "D:\projects\Ai", "D:\projects\Ai\_hivo_exp7_sandbox")) { foreach ($n in @("AGENTS.md","AGENTS.override.md",".agents",".codex",".git")) { if (Test-Path -LiteralPath (Join-Path $d $n)) { "EXISTS: $(Join-Path $d $n)" } } }
foreach ($r in @("$env:USERPROFILE\.agents\skills","$env:USERPROFILE\.copilot\skills","$env:USERPROFILE\.codex\skills")) { (Get-ChildItem $r -Recurse -Filter SKILL.md).Count }

# Model replay (check 9b), exp7.db verified unchanged afterwards (hash, 13 runs, 309 checkpoints)
.venv\Scripts\python.exe -m experiments.adaptive_prompting replay --case-id AP-H06 --arm arm_c_task_only --profile frontier_codex_gpt62sol --trial 2 --run-id exp7_s1_frontier_heldout_abc_r2 > D:\projects\Ai\_exp7_audit_scratch\replay_out.json

# Listing of results/ before and after the sanctioned pytest run (only directory mtimes changed)
Get-ChildItem "D:\projects\Ai\Hivo Lab\results" -Recurse -Force | ForEach-Object { "{0}|{1}|{2:o}" -f $_.FullName, $_.Length, $_.LastWriteTime } | Set-Content -Encoding UTF8 <scratch>\results_listing_before.txt
.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q tests/test_adaptive_analysis.py --basetemp "D:\projects\Ai\_exp7_audit_scratch\pytest_tmp"   # 12 passed in 8.78s
.venv\Scripts\python.exe -m pytest -p no:cacheprovider --collect-only -q tests/test_adaptive_analysis.py tests/test_adaptive_diagnostics.py tests/test_adaptive_executor.py tests/test_adaptive_fixtures.py   # 70 tests collected
Compare-Object (Get-Content <scratch>\results_listing_before.txt) (Get-Content <scratch>\results_listing_after.txt)

# Frozen-vs-amended CLI regression test in a scratch copy (never touches the repo)
$src = "D:\projects\Ai\Hivo Lab"; $dst = "D:\projects\Ai\_exp7_audit_scratch\clicopy"
robocopy "$src\experiments" "$dst\experiments" /E /XD __pycache__ ; robocopy "$src\core" "$dst\core" /E /XD __pycache__ ; Copy-Item "$src\tests\test_adaptive_analysis.py" "$dst\tests\"
Set-Location $dst; & $py -m pytest -p no:cacheprovider -q tests/test_adaptive_analysis.py -k forwards_caps     # amended: 1 passed
Copy-Item "$src\results\adaptive_prompting\raw\frozen_sources\cli.py" "$dst\experiments\adaptive_prompting\cli.py" -Force
& $py -m pytest -p no:cacheprovider -q tests/test_adaptive_analysis.py -k forwards_caps                         # frozen: 1 failed (unrecognized arguments: --temperature 1.0)

# Runtime versions
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:11434/api/version   # {"version":"0.40.22"}
codex --version                                                          # codex-cli 0.169.0

# Cleanup
Remove-Item -LiteralPath "D:\projects\Ai\_exp7_audit_scratch" -Recurse -Force
```

### A.2 Scripts (verbatim)

<details><summary><code>common.py</code></summary>

```python
"""Shared read-only loaders for the Experiment 7 audit (auditor-written)."""
import json
import sqlite3
import sys

sys.dont_write_bytecode = True
REPO = r"D:\projects\Ai\Hivo Lab"
EXP7_DB = REPO + r"\results\adaptive_prompting\exp7.db"
HIVO_DB = REPO + r"\results\hivo_lab.db"

FRONTIER = "frontier_codex_gpt62sol"
LOCAL = "local_ollama_gpt_oss_20b"
ARMS = ["arm_a_direct", "arm_b_static", "arm_c_task_only", "arm_d_context_aware", "arm_e_strict_org"]
SHORT = {a: a.split("_")[1].upper() for a in ARMS}

S1_HELDOUT = [
    "exp7_s1_frontier_heldout_r1",
    "exp7_s1_frontier_heldout_abc_r2",
    "exp7_s1_frontier_heldout_total_matched",
    "exp7_s1_local_heldout_s42",
    "exp7_s1_local_heldout_total_s42",
    "exp7_s1_local_heldout_abc_s43",
]
S2_RUNS = ["exp7_study2_main", "exp7_study2_high_relaxed_deadline", "exp7_study2_high_maxctx_probe"]
S2_EXPLORATORY = ["exp7_study2_exploratory_high_t1_nl", "exp7_study2_exploratory_high_t1_json"]


def connect(path=EXP7_DB):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def load_payload(run_id, path=EXP7_DB):
    con = connect(path)
    try:
        row = con.execute("select payload_json from runs where run_id=?", (run_id,)).fetchone()
    finally:
        con.close()
    return json.loads(row[0])


def s1_cells(run_ids=S1_HELDOUT):
    """Flatten Study 1 cells into dicts with the fields the audit needs."""
    out = []
    for rid in run_ids:
        for c in load_payload(rid)["cases"]:
            ex = c.get("extra") or {}
            pm = ex.get("planner_metrics") or {}
            em = ex.get("executor_metrics") or {}
            out.append({
                "run_id": rid,
                "profile": ex.get("model_profile"),
                "budget": ex.get("budget_mode"),
                "split": c.get("split"),
                "arm": c.get("strategy"),
                "case_id": c.get("case_id"),
                "category": ex.get("category"),
                "trial": c.get("trial"),
                "seed": ex.get("seed"),
                "success": c.get("task_success"),
                "stage": ex.get("failure_stage"),
                "missing_reason": c.get("missing_reason"),
                "duration_ms": c.get("duration_ms"),
                "planner_timed_out": bool(pm.get("timed_out")),
                "planner_ran": bool(pm.get("ran")),
                "executor_ran": bool(em.get("ran")),
                "executor_timed_out": bool(em.get("timed_out")),
                "raw": c,
            })
    return out
```

</details>

<details><summary><code>s1_tables.py</code></summary>

```python
"""Check 1: independent recomputation of Study 1 held-out yield tables."""
import collections
import json
from common import *

cells = s1_cells()
print("total held-out cells:", len(cells))

# Integrity: runs.payload_json cases vs case_checkpoints payloads
con = connect()
mism = 0
ncp = 0
for rid in S1_HELDOUT:
    cps = {}
    for case_id, strategy, trial, pj in con.execute(
            "select case_id, strategy, trial, payload_json from case_checkpoints where run_id=?", (rid,)):
        cps[(case_id, strategy, trial)] = json.loads(pj)
        ncp += 1
    for c in [x for x in cells if x["run_id"] == rid]:
        cp = cps.get((c["case_id"], c["arm"], c["trial"]))
        cpc = cp.get("case", cp) if isinstance(cp, dict) else None
        if cpc is None or cpc.get("task_success") != c["success"]:
            mism += 1
print(f"checkpoint rows for held-out runs: {ncp}; task_success mismatches payload-vs-checkpoint: {mism}")

def key(c):
    return (c["profile"], c["budget"], c["arm"])

agg = collections.OrderedDict()
for c in sorted(cells, key=lambda x: (x["profile"], x["budget"], ARMS.index(x["arm"]))):
    a = agg.setdefault(key(c), collections.Counter())
    a["present"] += 1
    if isinstance(c["success"], bool):
        a["evaluable"] += 1
        a["passed" if c["success"] else "failed"] += 1
    else:
        a["unavailable"] += 1
    st = c["stage"]
    if st == "enforced_timeout":
        st = "enforced_timeout/" + ("planner" if c["planner_timed_out"] else "executor")
    if c["success"] is False or c["success"] is None:
        a["stage:" + str(st)] += 1
    if c["success"] is True and st is not None:
        a["PASS_WITH_STAGE:" + str(st)] += 1

print("\nprofile | budget | arm | present | evaluable | passed | failed | unavailable | stages")
for (p, b, arm), a in agg.items():
    stages = {k[6:]: v for k, v in sorted(a.items()) if k.startswith("stage:")}
    other = {k: v for k, v in a.items() if k.startswith("PASS_WITH")}
    print(f"{p[:8]} | {b} | {SHORT[arm]} | {a['present']} | {a['evaluable']} | {a['passed']} | {a['failed']} | {a['unavailable']} | {stages} {other or ''}")

# Category breakdown, downstream only
print("\ncategory x arm (downstream_matched): passed/evaluable")
for prof in (FRONTIER, LOCAL):
    print(" ", prof)
    cats = collections.OrderedDict()
    for c in cells:
        if c["profile"] != prof or c["budget"] != "downstream_matched":
            continue
        k = (c["category"], c["arm"])
        cats.setdefault(k, [0, 0])
        if isinstance(c["success"], bool):
            cats[k][1] += 1
            cats[k][0] += int(c["success"])
    for cat in ["localized_fix", "multi_file_contract", "independent_workstreams", "debugging_regression"]:
        row = [f"{SHORT[a]} {cats.get((cat, a), [0, 0])[0]}/{cats.get((cat, a), [0, 0])[1]}" for a in ARMS]
        print("   ", cat, " · ".join(row))

# Planner timeouts and E/D failures detail
print("\nplanner timeouts:")
for c in cells:
    if c["planner_timed_out"]:
        print("  ", c["profile"][:8], c["budget"], SHORT[c["arm"]], f"{c['case_id']}@{c['seed'] if c['profile']==LOCAL else c['trial']}",
              "executor_ran=", c["executor_ran"], "stage=", c["stage"])
print("\nall failed frontier cells:")
for c in cells:
    if c["profile"] == FRONTIER and c["success"] is False:
        print("  ", c["run_id"], SHORT[c["arm"]], c["case_id"], "t", c["trial"], c["stage"])

# Unrun cells relative to a 12 x 5 x 3 grid (downstream)
for prof, rep_key in ((FRONTIER, "trial"), (LOCAL, "seed")):
    have = {(c["case_id"], c["arm"], c[rep_key]) for c in cells if c["profile"] == prof and c["budget"] == "downstream_matched"}
    print(f"\n{prof}: downstream cells present {len(have)}; unrun of 180 = {180 - len(have)}")
    print("  by arm:", dict(collections.Counter(SHORT[a] for _, a, _ in have)), " by repeat:", dict(collections.Counter(r for _, _, r in have)))

# Help requests / interventions across scored cells
tot = collections.Counter()
for c in cells:
    am = (c["raw"].get("extra") or {}).get("autonomy_metrics") or {}
    if isinstance(c["success"], bool):
        tot["scored"] += 1
        tot["help"] += am.get("help_requests_count") or 0
        tot["interv"] += am.get("human_interventions") or 0
        tot["scored_" + c["profile"][:8] + "_" + c["budget"]] += 1
print("\nscored cells & supervision:", dict(tot))
```

</details>

<details><summary><code>contrasts.py</code></summary>

```python
"""Check 2: independent paired contrasts (own estimator) + engine-RNG replica for CI comparison."""
import collections
import math
import random
from common import *

cells = s1_cells()

def cellmap(profile, budget, arm, seed=None):
    rep = "trial" if profile == FRONTIER else "seed"
    m = {}
    for c in cells:
        if c["profile"] == profile and c["budget"] == budget and c["arm"] == arm and (seed is None or c["seed"] == seed):
            k = (c["case_id"], c[rep])
            assert k not in m, ("duplicate", k)
            m[k] = c
    return m

def pct(sorted_vals, q):  # linear interpolation (type 7)
    idx = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(idx), math.ceil(idx)
    return sorted_vals[lo] + (idx - lo) * (sorted_vals[hi] - sorted_vals[lo])

def boot_own(task_vals, B=10000, seed=7):
    tasks = sorted(task_vals)
    vals = [task_vals[t] for t in tasks]
    k = len(vals)
    rng = random.Random(seed)
    draws = sorted(sum(vals[rng.randrange(k)] for _ in range(k)) / k for _ in range(B))
    return pct(draws, 0.025), pct(draws, 0.975)

def boot_engine_replica(task_vals, seed, B=10000):
    # Mirrors only the RNG protocol documented in analysis.py (Random(seed).choices over sorted task values)
    tasks = sorted(task_vals)
    vals = [task_vals[t] for t in tasks]
    k = len(vals)
    rng = random.Random(seed)
    draws = sorted(sum(rng.choices(vals, k=k)) / k for _ in range(B))
    return pct(draws, 0.025), pct(draws, 0.975)

def wall_s(c):
    return (c["raw"].get("extra") or {}).get("total_wall_duration_ms") / 1000.0

def contrast(treat, base, label):
    keys = sorted(set(treat) | set(base))
    d_by = collections.defaultdict(list)
    t_by = collections.defaultdict(list)
    W, L, BP, BF = [], [], 0, 0
    unmatched = []
    for k in keys:
        t, b = treat.get(k), base.get(k)
        if not t or not b or not isinstance(t["success"], bool) or not isinstance(b["success"], bool):
            unmatched.append(k)
            continue
        dt, db = int(t["success"]), int(b["success"])
        d_by[k[0]].append(dt - db)
        t_by[k[0]].append(wall_s(t) - wall_s(b))
        lab = f"{k[0]}@{k[1]}"
        if dt and db: BP += 1
        elif not dt and not db: BF += 1
        elif dt: W.append(lab)
        else: L.append(lab)
    tm = {c: sum(v) / len(v) for c, v in d_by.items()}
    wm = {c: sum(v) / len(v) for c, v in t_by.items()}
    n = sum(len(v) for v in d_by.values())
    delta = 100 * sum(tm.values()) / len(tm)
    own = boot_own(tm)
    rep = boot_engine_replica(tm, 20261214)
    wd = sum(wm.values()) / len(wm)
    wrep = boot_engine_replica(wm, 20261215)
    wown = boot_own(wm, seed=8)
    print(f"{label}: pairs={n} tasks={len(tm)} delta={delta:+.2f}pp own95=[{100*own[0]:+.2f},{100*own[1]:+.2f}] "
          f"replica95=[{100*rep[0]:+.2f},{100*rep[1]:+.2f}] W/L/BP/BF={len(W)}/{len(L)}/{BP}/{BF} "
          f"wall={wd:+.1f}s replica[{wrep[0]:+.1f},{wrep[1]:+.1f}] own[{wown[0]:+.1f},{wown[1]:+.1f}] unmatched={len(unmatched)}")
    print(f"     wins={W} losses={L}")

A, B, C, D, E = ARMS
print("=== Downstream contrasts (Frontier pairs on (case,trial); Local pairs on (case,seed), seeds 42+43 pooled)")
for prof in (FRONTIER, LOCAL):
    m = {a: cellmap(prof, "downstream_matched", a) for a in ARMS}
    for t, b in ((C, A), (C, B), (D, C), (D, B), (B, A), (C, E), (D, E), (A, E), (B, E)):
        contrast(m[t], m[b], f"{prof[:8]} {SHORT[t]} vs {SHORT[b]}")

print("\n=== Sec 3.4 local matched-total-budget cross pairs (seed 42)")
tot = {a: cellmap(LOCAL, "total_matched", a, seed=42) for a in (C, D)}
dn = {a: cellmap(LOCAL, "downstream_matched", a, seed=42) for a in ARMS}
contrast(tot[C], dn[A], "C(total) vs A")
contrast(tot[C], dn[B], "C(total) vs B")
contrast(tot[D], dn[A], "D(total) vs A")
contrast(tot[D], dn[B], "D(total) vs B")
contrast(tot[D], tot[C], "D(total) vs C(total)")
contrast(tot[C], dn[C], "C total vs C downstream")
contrast(tot[D], dn[D], "D total vs D downstream")

print("\n=== Planner reproducibility across the two seed-42 local runs")
same_in = same_out = n = 0
for arm in (C, D):
    for k, tc in tot[arm].items():
        dc = dn[arm].get(k)
        ht = (tc["raw"]["extra"].get("handoff_audit") or {})
        hd = (dc["raw"]["extra"].get("handoff_audit") or {}) if dc else {}
        if ht.get("planner_visible_output") and hd.get("planner_visible_output"):
            n += 1
            same_in += ht.get("planner_input") == hd.get("planner_input")
            eq = ht["planner_visible_output"] == hd["planner_visible_output"]
            same_out += eq
            if eq:
                print("   identical output:", SHORT[arm], k)
print(f"pairs with planner output in both runs: {n}; identical inputs {same_in}/{n}; identical outputs {same_out}/{n}")
```

</details>

<details><summary><code>sealed.py</code></summary>

```python
"""Check 3: sealed scoring consistency (task_success vs validation evidence)."""
import collections
import json
from common import *

cells = s1_cells()

def expected(c):
    v = c["raw"].get("validation") or {}
    pub, hid = v.get("public_pytest") or {}, v.get("hidden_pytest") or {}
    def ok(t):
        return (t.get("passed") is True and t.get("authoritative") is not False and (t.get("failed_count") or 0) == 0
                and (t.get("error_count") or 0) == 0 and t.get("passed_count") == t.get("expected_count")
                and not t.get("isolation_violations"))
    return bool(ok(pub) and ok(hid) and v.get("untouched_files_ok") is True and not v.get("scope_violations")), v

stats = collections.Counter()
contradictions = []
for c in cells:
    if not isinstance(c["success"], bool):
        stats["not_evaluable"] += 1
        continue
    exp, v = expected(c)
    stats["evaluable"] += 1
    if exp != c["success"]:
        contradictions.append(c)
    # extra signals worth noting
    if c["success"] and v.get("agent_test_files_touched"):
        stats["pass_with_agent_test_files_touched"] += 1
    if not c["success"] and exp is False:
        why = []
        pub, hid = v.get("public_pytest") or {}, v.get("hidden_pytest") or {}
        if pub.get("passed") is None: why.append("public_not_run")
        elif not pub.get("passed"): why.append("public_fail")
        if hid.get("passed") is None: why.append("hidden_not_run")
        elif not hid.get("passed"): why.append("hidden_fail")
        if v.get("untouched_files_ok") is not True: why.append("protected_changed")
        if v.get("scope_violations"): why.append("scope")
        stats["fail_reason:" + "+".join(why or ["no_validation"])] += 1
        if why == ["public_fail"]:
            print("public-only failure:", c["run_id"], c["arm"], c["case_id"], c["trial"], c["seed"], c["stage"])
print(dict(stats))
print("contradictions:", len(contradictions))
for c in contradictions:
    print("  ", c["run_id"], c["arm"], c["case_id"], c["trial"], c["seed"], c["success"], json.dumps(c["raw"].get("validation"))[:400])

def show(run, case, trial, arm):
    for c in cells:
        if c["run_id"] == run and c["case_id"] == case and c["trial"] == trial and c["arm"] == arm:
            v = c["raw"]["validation"]
            fmt = lambda t: None if not t else {k: t.get(k) for k in ("passed", "passed_count", "failed_count", "error_count", "expected_count", "authoritative", "collection_ok")}
            print(f"{case} t{trial} {SHORT[arm]}: task_success={c['success']} stage={c['stage']} public={fmt(v.get('public_pytest'))} hidden={fmt(v.get('hidden_pytest'))} "
                  f"untouched={v.get('untouched_files_ok')} scope={v.get('scope_violations')} changed={v.get('changed_files')} agent_tests={v.get('agent_test_files_touched')} "
                  f"claimed={c['raw'].get('failure_attribution', {}).get('claimed_success')} wsdiff_created={c['raw']['extra'].get('workspace_diff', {}).get('created_files')}")
            return
print()
show("exp7_s1_frontier_heldout_abc_r2", "AP-H06", 2, "arm_b_static")
show("exp7_s1_frontier_heldout_abc_r2", "AP-H06", 2, "arm_c_task_only")
show("exp7_s1_frontier_heldout_abc_r2", "AP-H06", 2, "arm_a_direct")
show("exp7_s1_frontier_heldout_r1", "AP-H07", 1, "arm_c_task_only")
show("exp7_s1_frontier_heldout_r1", "AP-H07", 1, "arm_d_context_aware")
show("exp7_s1_frontier_heldout_r1", "AP-H08", 1, "arm_e_strict_org")
show("exp7_s1_frontier_heldout_r1", "AP-H11", 1, "arm_e_strict_org")
for cid in ("AP-H08", "AP-H11"):
    for c in cells:
        if c["run_id"] == "exp7_s1_frontier_heldout_r1" and c["case_id"] == cid and c["arm"] == "arm_e_strict_org":
            ot = c["raw"]["extra"].get("organization_trace") or {}
            print(cid, "E initial_failure:", json.dumps(ot.get("initial_failure"))[:700])
            for r in ot.get("rejected_organizations") or []:
                print("   rejected entry:", json.dumps({k: r.get(k) for k in r if k not in ("organization", "raw_text", "org")})[:900])
            print("   rejected:", len(ot.get("rejected_organizations") or []), "executed_nodes:", len(ot.get("executed_nodes") or []), "duration_s:", c["duration_ms"] / 1000)
```

</details>

<details><summary><code>leakage.py</code></summary>

```python
"""Check 4: leakage of hidden tests / secrets / host strings (auditor-written)."""
import collections
import json
import os
import re
import sys
from pathlib import Path
from common import *

sys.path.insert(0, REPO)
from experiments.adaptive_prompting.cases import get_adaptive_cases  # noqa: E402

CASES = {c.id: c for c in get_adaptive_cases()}

def norm(s):
    return re.sub(r"\s+", " ", s).strip()

GENERIC = re.compile(r"^(with pytest\.raises\([\w.]+\):|assert \w+ (==|is) (True|False|None))$")

def markers_for(case):
    """Distinctive hidden-test markers: test names + long lines absent from all model-visible material."""
    visible = norm(" ".join([case.task, case.public_test_content or ""] + list(case.source_files.values())))
    out = set()
    for name in re.findall(r"def (test_\w+)", case.hidden_test_content):
        if name not in visible:
            out.add(name)
    for line in case.hidden_test_content.splitlines():
        s = norm(line)
        if len(s) >= 24 and not s.startswith(("from ", "import ")) and s not in visible and not GENERIC.match(s):
            out.add(s)
    return out

MARKERS = {cid: markers_for(c) for cid, c in CASES.items()}
# Positive control: every marker must be detectable in its own hidden test file after normalization.
assert all(m in norm(CASES[cid].hidden_test_content) for cid, ms in MARKERS.items() for m in ms)
print("positive control passed: all", sum(len(v) for v in MARKERS.values()), "markers found in their own hidden test files")

def strings(o, acc):
    if isinstance(o, str):
        acc.append(o)
    elif isinstance(o, dict):
        for k, v in o.items():
            strings(v, acc)
    elif isinstance(o, list):
        for v in o:
            strings(v, acc)
    return acc

def hits(text, markers):
    t = norm(text)
    return sorted(m for m in markers if m in t)

HOST = ["Hivo Lab", "test_hidden", "gold_files", "EXPERIMENT_7", "harrtest", "SKILL.md"]

# ---------- (a) Study 1 cells: planner inputs, generated prompts, executor inputs and all trace strings ----------
all_runs = ["exp7_pilot_local_v1", "exp7_pilot_frontier_v1"] + S1_HELDOUT
cells = s1_cells(all_runs)
leak = collections.Counter()
leak_detail = []
host_counts = collections.Counter()
host_examples = collections.defaultdict(list)
for c in cells:
    raw = c["raw"]
    ex = raw.get("extra") or {}
    ho = ex.get("handoff_audit") or {}
    mk = MARKERS[c["case_id"]]
    fields = {
        "planner_input": ho.get("planner_input") or "",
        "planner_visible_output": ho.get("planner_visible_output") or "",
        "executor_user_input": ho.get("executor_user_input") or "",
        "snapshot": json.dumps(ho.get("snapshot"), ensure_ascii=False) if ho.get("snapshot") else "",
        "common_runtime_instructions": ho.get("common_runtime_instructions") or "",
        "organization_trace": "\n".join(strings(ex.get("organization_trace"), [])),
        "events": "\n".join(strings(raw.get("events"), [])),
        "executor_events": "\n".join(strings([e for e in raw.get("events") or [] if e.get("kind") not in ("verification", "result")
                                              and not str(e.get("label", "")).lower().startswith(("isolated planner", "frontier isolated planner"))], [])),
        "delegation_events": "\n".join(strings((ex.get("autonomy_metrics") or {}).get("delegation_events"), [])),
    }
    for f, text in fields.items():
        h = hits(text, mk)
        if h:
            leak[f] += 1
            leak_detail.append((c["run_id"], c["case_id"], c["arm"], c["trial"], f, h[:3]))
    # executor-visible material = runtime instructions + user input + tool outputs / responses (evaluator events excluded)
    exec_visible = "\n".join([fields["common_runtime_instructions"], fields["executor_user_input"], fields["executor_events"], fields["delegation_events"]])
    for s in HOST:
        n = exec_visible.count(s)
        if n:
            host_counts[(c["profile"][:8], s)] += 1
            if len(host_examples[(c["profile"][:8], s)]) < 3:
                i = exec_visible.find(s)
                host_examples[(c["profile"][:8], s)].append((c["run_id"], c["case_id"], c["arm"], exec_visible[max(0, i - 120): i + 80].replace("\n", " ")))
print("cells scanned:", len(cells), "| marker counts per case:", {k: len(v) for k, v in MARKERS.items()})
print("hidden-test marker hits by field:", dict(leak))
for d in leak_detail[:40]:
    print("   HIT", d)
print("host-string hits (cells) in executor-visible material:", dict(host_counts))
for k, v in host_examples.items():
    for e in v:
        print("   ", k, e)

# ---------- workspace location evidence ----------
loc = collections.Counter()
for c in cells:
    blob = "\n".join(strings(c["raw"], []))
    for pat in ("_hivo_exp7_sandbox", "hivo_exp7_ws_", "hivo_exp7_stage_", "Hivo Lab", "AppData\\Local\\Temp", "rootdir:"):
        if pat in blob:
            loc[(c["profile"][:8], pat)] += 1
print("path evidence anywhere in stored cell records (cells containing pattern):", dict(loc))

# ---------- (b) package files ----------
auth = Path(os.path.expanduser("~")) / ".codex" / "auth.json"
secret_vals = []
if auth.is_file():
    secret_vals = [s for s in strings(json.loads(auth.read_text(encoding="utf-8")), []) if len(s) >= 20]
SECRET_RES = {
    "openai_key": re.compile(r"sk-(proj-)?[A-Za-z0-9_-]{20,}"),
    "bearer": re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{20,}"),
    "auth_header": re.compile(r"(?i)\bauthorization\b\s*[\"']?\s*[:=]"),
    "kv_secret": re.compile(r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|client[_-]?secret|password)[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9._~+/-]{12,}"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "github": re.compile(r"(ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,})"),
    "aws": re.compile(r"AKIA[0-9A-Z]{16}"),
    "env_names": re.compile(r"OPENAI_API_KEY|CODEX_API_KEY|auth\.json"),
}
all_markers = set().union(*MARKERS.values())
full_hidden = {cid: norm(c.hidden_test_content) for cid, c in CASES.items()}
for pkg in ("package", "package_exploratory"):
    root = Path(REPO) / "results" / "adaptive_prompting" / pkg
    files = [p for p in root.rglob("*") if p.is_file()]
    pk = collections.Counter()
    examples = []
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        texts = [raw]
        if p.suffix == ".json":
            texts.append("\n".join(strings(json.loads(raw), [])))
        elif p.suffix == ".jsonl":
            texts.append("\n".join("\n".join(strings(json.loads(l), [])) for l in raw.splitlines() if l.strip()))
        blob = "\n".join(texts)
        nb = norm(blob)
        h = [m for m in all_markers if m in nb]
        if h:
            pk["hidden_marker_files"] += 1
            examples.append((p.name, "hidden", h[:2]))
        if any(v in nb for v in full_hidden.values()):
            pk["full_hidden_file_content"] += 1
        for name, rx in SECRET_RES.items():
            m = rx.search(blob)
            if m:
                pk["secret:" + name] += 1
                if len(examples) < 30:
                    examples.append((p.name, name, blob[max(0, m.start() - 60): m.end() + 20].replace("\n", " ")[:160]))
        if any(v in blob for v in secret_vals):
            pk["actual_auth_json_value"] += 1
        for s in HOST:
            if s in blob:
                pk["host:" + s] += 1
                if pk["host:" + s] == 1:
                    i = blob.find(s)
                    examples.append((p.name, "host:" + s, blob[max(0, i - 100): i + 40].replace("\n", " ")))
    print(f"\n{pkg}: files={len(files)} findings={dict(pk)} (auth.json values checked: {len(secret_vals)})")
    for e in examples[:30]:
        print("   ", e)
```

</details>

<details><summary><code>handoff.py</code></summary>

```python
"""Check 5: handoff fidelity + prompt/fixture hash pins (auditor-written)."""
import collections
import hashlib
import json
import sys
from common import *

sys.path.insert(0, REPO)
from experiments.adaptive_prompting.cases import get_adaptive_cases  # noqa: E402

H = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
CJ = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
CASES = {c.id: c for c in get_adaptive_cases()}
manifest = json.load(open(REPO + r"\experiments\adaptive_prompting\manifest.json", encoding="utf-8"))
ph = manifest["prompt_hashes"]

# Fixture pins: current fixtures vs frozen manifest
bad = []
for cid, fx in manifest["fixtures"].items():
    c = CASES[cid]
    got = {"agent_files_sha256": H(CJ(c.agent_files)), "public_test_sha256": H(c.public_test_content),
           "hidden_test_sha256": H(c.hidden_test_content), "gold_files_sha256": H(CJ(c.gold_files))}
    bad += [(cid, k) for k, v in got.items() if fx[k] != v]
print("fixtures pinned:", len(manifest["fixtures"]), "| hash mismatches vs manifest:", bad)
body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
print("manifest_hash recomputed from manifest.json body:", H(CJ(body)), "recorded:", manifest["manifest_hash"])

cells = s1_cells(["exp7_pilot_local_v1", "exp7_pilot_frontier_v1"] + S1_HELDOUT)
tally = collections.defaultdict(collections.Counter)
templates_c, b_prefixes, problems = set(), set(), []
for c in cells:
    ex = c["raw"]["extra"]
    ho = ex.get("handoff_audit") or {}
    case = CASES[c["case_id"]]
    arm = c["arm"]
    ui = ho.get("executor_user_input")
    grp = (c["profile"][:8], c["budget"], SHORT[arm], "dev" if c["split"] == "dev" else "held_out")
    ev = c["raw"].get("events") or []
    req_sha = [e["data"].get("executor_user_sha256") for e in ev if (e.get("data") or {}).get("executor_user_sha256") and e.get("kind") in ("model_request", "input")]
    if arm == "arm_a_direct" and ui is not None:
        tally[grp]["exec_input_present"] += 1
        tally[grp]["equals_task"] += ui == case.task
    if arm == "arm_b_static" and ui is not None:
        tally[grp]["exec_input_present"] += 1
        ok = ui.endswith("\n\n" + case.task)
        tally[grp]["static+\\n\\n+task"] += ok
        if ok:
            b_prefixes.add(ui[: -len("\n\n" + case.task)])
    if arm in ("arm_c_task_only", "arm_d_context_aware"):
        pi, po = ho.get("planner_input"), ho.get("planner_visible_output")
        if pi:
            tally[grp]["planner_input_present"] += 1
            if case.task in pi:
                t = pi.replace(case.task, "{task}", 1)
                if arm == "arm_c_task_only":
                    templates_c.add(t)
                else:
                    templates_c_d = t
        if po:
            tally[grp]["with_planner_output"] += 1
            byte_eq = po.encode("utf-8") == (ui or "").encode("utf-8")
            sha_ok = H(po) == ho.get("planner_visible_sha256") and H(ui or "") == ho.get("executor_user_sha256") and H(po) == H(ui or "")
            req_ok = bool(req_sha) and all(s == H(ui or "") for s in req_sha)
            appended = (ui or "") != po or ho.get("second_task_copy_appended") is not False
            tally[grp]["byte_equal"] += byte_eq
            tally[grp]["sha_equal_and_recorded_ok"] += sha_ok
            tally[grp]["request_event_sha_ok"] += req_ok
            tally[grp]["recorded_exact_byte_match_true"] += ho.get("exact_byte_match") is True
            tally[grp]["no_second_copy"] += not appended
            tally[grp]["task_verbatim_inside_prompt"] += case.task in (ui or "")
            pdx = ex.get("prompt_diagnostics") or {}
            tally[grp]["lost_requirements>0"] += (pdx.get("lost_requirements_count") or 0) > 0
            tally[grp]["invented_constraints>0"] += (pdx.get("invented_constraints_count") or 0) > 0
            if not (byte_eq and sha_ok and req_ok and not appended):
                problems.append((c["run_id"], c["case_id"], arm, c["trial"]))
        elif c["success"] is not None:
            tally[grp]["no_planner_output"] += 1
            tally[grp]["executor_ran_without_prompt"] += c["executor_ran"]
for g in sorted(tally):
    print(g, dict(tally[g]))
print("problems:", problems)
print("distinct C templates:", len(templates_c), "sha256:", [H(t) for t in templates_c], "manifest:", ph["planner_prompt_c_sha256"])
print("distinct B prefixes:", len(b_prefixes), "sha256:", [H(t) for t in b_prefixes], "manifest:", ph["static_instruction_b_sha256"])
local_sys = {(c["raw"]["extra"].get("handoff_audit") or {}).get("common_runtime_sha256") for c in cells if c["profile"] == LOCAL and c["arm"] != "arm_e_strict_org"}
print("local common runtime sha256 values:", local_sys, "manifest:", ph["local_executor_system_sha256"])
```

</details>

<details><summary><code>study2_check.py</code></summary>

```python
"""Check 6: Study 2 recomputation (auditor-written)."""
import collections
import json
import statistics
from common import *

RAW = REPO + r"\results\adaptive_prompting\raw"

def s2cells(run_id):
    out = []
    for c in load_payload(run_id)["cases"]:
        s2 = (c.get("extra") or {}).get("study2_cell") or {}
        out.append((run_id, c, s2))
    return out

allc = [x for r in S2_RUNS + S2_EXPLORATORY for x in s2cells(r)]
print("Study 2 cells:", collections.Counter(r for r, _, _ in allc))

# Provider-request fidelity and privacy, for every cell
viol = []
think_keys = collections.Counter()
def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if any(t in k.lower() for t in ("thinking", "reasoning_content", "reasoning_text")) and isinstance(v, str) and v.strip():
                think_keys[path + "/" + k] += 1
            walk(v, path + "/" + k)
    elif isinstance(o, list):
        for v in o:
            walk(v, path)
for run, c, s2 in allc:
    req, eff = s2.get("requested_settings") or {}, s2.get("effective_provider_request") or {}
    opt = eff.get("options") or {}
    checks = {
        "think": eff.get("think") == s2.get("effort") == req.get("reasoning_effort"),
        "num_predict": opt.get("num_predict") == s2.get("max_tokens") == req.get("max_tokens"),
        "num_ctx": opt.get("num_ctx") == s2.get("num_ctx") == req.get("num_ctx"),
        "temperature": opt.get("temperature") == req.get("temperature"),
        "seed": opt.get("seed") == req.get("seed") == 42,
        "timeout": s2.get("timeout_seconds") == req.get("timeout_seconds"),
        "model": eff.get("model") == "gpt-oss:20b",
        "not_clipped": s2.get("cap_silently_clipped") is False,
        "no_thinking_collected": s2.get("thinking_content_collected") is False,
    }
    bad = [k for k, v in checks.items() if not v]
    if bad:
        viol.append((run, s2.get("cell_key"), bad))
    walk(c)
print("request-fidelity violations:", viol)
print("non-empty thinking-like string fields stored:", dict(think_keys))
print("distinct temperatures in effective requests:", collections.Counter((r, (s2.get("effective_provider_request") or {}).get("options", {}).get("temperature")) for r, _, s2 in allc))

def row_key(run, s2):
    temp = (s2.get("effective_provider_request") or {}).get("options", {}).get("temperature")
    return (s2.get("cohort"), s2.get("effort"), s2.get("max_tokens"), s2.get("format_kind"), s2.get("timeout_seconds"), temp)

rows = collections.OrderedDict()
for run, c, s2 in sorted(allc, key=lambda x: (str(row_key(x[0], x[2])))):
    rows.setdefault(row_key(run, s2), []).append(s2)
print("\ncohort|effort|cap|format|timeout|T -> n, visible, stops, mean_out, json valid/admitted, det-useful, blinded-useful, median TTFVA s, completion s")
for k, v in rows.items():
    vis = sum(1 for s in v if s.get("has_visible_answer"))
    stops = dict(collections.Counter(s.get("stop_reason") for s in v))
    outs = [s.get("output_tokens") for s in v]
    mean_out = round(statistics.mean([o for o in outs if o is not None]), 1) if any(o is not None for o in outs) else None
    jv = sum(1 for s in v if s.get("json_syntax_valid")); ja = sum(1 for s in v if s.get("json_admitted"))
    du = sum(1 for s in v if s.get("semantically_useful"))
    bu = [s.get("blinded_reviewer_useful") for s in v]
    tt = [s.get("time_to_first_visible_answer_ms") for s in v if s.get("time_to_first_visible_answer_ms") is not None]
    comp = [round(s.get("completion_ms") / 1000, 1) if s.get("completion_ms") else None for s in v]
    print(f"{k} -> n={len(v)} vis={vis} stops={stops} outs={outs} mean_out={mean_out} json={jv}/{ja} det_useful={du} blinded={bu} "
          f"ttfva_med={round(statistics.median(tt) / 1000, 1) if tt else None} completion_s={comp} chars={[s.get('visible_output_chars') for s in v]}")

# High effort at T=0 across all confirmatory/supplement cells
hi = [(r, s) for r, c, s in allc if s.get("effort") == "high" and (s.get("effective_provider_request") or {}).get("options", {}).get("temperature") == 0.0]
print("\nhigh effort T=0 cells:", len(hi), "visible:", sum(1 for _, s in hi if s.get("has_visible_answer")),
      "stops:", dict(collections.Counter(s.get("stop_reason") for _, s in hi)), "clipped:", sum(1 for _, s in hi if s.get("cap_silently_clipped")))
for r, s in hi:
    if s.get("max_tokens") >= 8192:
        print("   ", r, s.get("case_id"), s.get("format_kind"), s.get("max_tokens"), s.get("timeout_seconds"), s.get("stop_reason"), s.get("output_tokens"), round((s.get("completion_ms") or 0) / 1000, 1), "vis_chars", s.get("visible_output_chars"))
for eff in ("low", "medium"):
    sel = [s for r, c, s in allc if s.get("effort") == eff]
    print(f"{eff}: cells={len(sel)} visible={sum(1 for s in sel if s.get('has_visible_answer'))} stops={dict(collections.Counter(s.get('stop_reason') for s in sel))} clipped={sum(1 for s in sel if s.get('cap_silently_clipped'))}")

# Exploratory T=1.0 detail
print("\nexploratory + matching T=0 supplement cells:")
for r, c, s in allc:
    if r in S2_EXPLORATORY or (r == "exp7_study2_high_relaxed_deadline"):
        eff = s.get("effective_provider_request") or {}
        print("   ", r, s.get("case_id"), s.get("format_kind"), "think", eff.get("think"), "opts", json.dumps(eff.get("options")), "top_p" in json.dumps(eff),
              "stop", s.get("stop_reason"), "out", s.get("output_tokens"), "chars", s.get("visible_output_chars"),
              "ttfva_s", round(s["time_to_first_visible_answer_ms"] / 1000, 1) if s.get("time_to_first_visible_answer_ms") else None,
              "done_s", round(s["completion_ms"] / 1000, 1) if s.get("completion_ms") else None,
              "rubric", s.get("rubric_score"), "exec_could_begin", s.get("execution_could_begin"))

# Blinded review recomputation
scores = json.load(open(RAW + r"\study2_blinded_review_scores.json", encoding="utf-8"))
km = json.load(open(RAW + r"\study2_blinded_packet.key_map.json", encoding="utf-8"))["mapping"]
items = scores["items"]
print("\nblinded items:", len(items), "useful:", sum(1 for i in items if i["overall_useful"]))
crit = ["requirement_preservation", "appropriate_delegation", "dependencies", "integration", "verification", "recovery"]
print("criterion met:", {k: sum(1 for i in items if i[k]) for k in crit})
grp = collections.defaultdict(lambda: [0, 0])
for i in items:
    m = km[i["blind_id"]]
    for g in [(m["effort"], m["format_kind"]), (m["effort"], m["max_tokens"]), (m["effort"], m["max_tokens"], m["format_kind"])]:
        grp[g][0] += i["overall_useful"]; grp[g][1] += 1
for g in sorted(grp, key=str):
    print("   ", g, f"{grp[g][0]}/{grp[g][1]}")
# agreement deterministic rubric vs blinded reviewer (per-criterion and pooled)
det = {}
for r, c, s in allc:
    if r == "exp7_study2_main" and s.get("blinded_id"):
        det[s["blinded_id"]] = s.get("rubric") or {}
agree = {k: [] for k in crit}
for i in items:
    d = det.get(i["blind_id"])
    if d is None:
        continue
    for k in crit:
        agree[k].append(bool(d.get(k)) == bool(i[k]))
pooled = [x for v in agree.values() for x in v]
print("agreement per criterion:", {k: round(sum(v) / len(v), 2) for k, v in agree.items()}, "pooled:", round(sum(pooled) / len(pooled), 2), "n_items", len(agree["verification"]))
# also: merged label in DB equals reviewer file
mism = [(bid) for bid, s in ((s.get("blinded_id"), s) for r, c, s in allc if r == "exp7_study2_main" and s.get("blinded_id"))
        if s.get("blinded_reviewer_useful") != next(i["overall_useful"] for i in items if i["blind_id"] == bid)]
print("DB blinded_reviewer_useful vs score file mismatches:", mism)
print("key-map cell keys present in DB:", sum(1 for bid, m in km.items() if any(s.get("cell_key") == m["cell_key"] for r, c, s in allc)), "/", len(km))
```

</details>

<details><summary><code>exp6_check.py</code></summary>

```python
"""Check 7: Experiment 6 high-effort designer outcomes from results/hivo_lab.db (read-only)."""
import collections
import json
from common import *

def effort_of(c, cfg):
    ex = c.get("extra") or {}
    return ex.get("reasoning_effort") or ((ex.get("organization_trace") or {}).get("designer_reasoning_effort"))

for rid in ("68e98a1ec45c", "27c6b7540b0c", "fe714ea29dbf"):
    d = load_payload(rid, HIVO_DB)
    cfg = d["config"]
    tally = collections.Counter()
    limits = collections.Counter()
    for c in d["cases"]:
        eff = effort_of(c, cfg)
        if eff != "high":
            tally["non_high_cells"] += 1
            continue
        tally["high_cells"] += 1
        ev = c.get("events") or []
        reqs = [e for e in ev if e.get("kind") == "model_request" and ((e.get("data") or {}).get("role") in ("designer", "planner", "orchestrator") or "design" in str(e.get("label")).lower() or "plan" in str(e.get("label")).lower())]
        resps = [e for e in ev if e.get("kind") == "model_response" and ("design" in str(e.get("label")).lower() or "plan" in str(e.get("label")).lower())]
        tally[f"designer_calls={len(resps)}"] += 1
        for q in reqs:
            qc = (q.get("data") or {}).get("config") or {}
            limits[(qc.get("max_tokens"), qc.get("timeout_seconds"), qc.get("reasoning_effort"), qc.get("num_ctx"))] += 1
        outcome = []
        for r in resps:
            rd = r.get("data") or {}
            if rd.get("error_type") == "timeout":
                outcome.append("timeout")
            elif rd.get("stop_reason") == "length":
                outcome.append("length")
            else:
                outcome.append(f"stop={rd.get('stop_reason')}")
            if (rd.get("content") or "").strip():
                tally["visible_content_responses"] += 1
        tally["outcome:" + "+".join(outcome or ["no_call"])] += 1
        tally["strategy:" + c.get("strategy")] += 1
    print(f"== {rid} ({d['experiment']}, {cfg.get('budget_mode')}):", dict(tally))
    print("   designer request limits (max_tokens, timeout_s, effort, num_ctx):", dict(limits))
```

</details>

<details><summary><code>packages.py</code></summary>

```python
"""Check 8: package checksums, contents and counts (auditor-written)."""
import collections
import hashlib
import json
from pathlib import Path
from common import *

def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

for pkg in ("package", "package_exploratory"):
    root = Path(REPO) / "results" / "adaptive_prompting" / pkg
    sums = root / "SHA256SUMS.txt"
    listed = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split(None, 1)
        listed[name.lstrip("*").strip().replace("\\", "/")] = digest.lower()
    files = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
    ok = sum(1 for n, dg in listed.items() if n in files and sha_file(files[n]) == dg)
    bad = [n for n, dg in listed.items() if n not in files or sha_file(files[n]) != dg]
    unlisted = sorted(set(files) - set(listed) - {"SHA256SUMS.txt"})
    print(f"== {pkg}: files on disk={len(files)} listed={len(listed)} verified={ok} mismatched/missing={bad[:5]} unlisted={unlisted[:5]}")
    print("   SHA256SUMS.txt sha256:", sha_file(sums))
    trials = [json.loads(l) for l in (root / "trials.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    s2 = [json.loads(l) for l in (root / "study2_cells.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    ri = json.loads((root / "run_index.json").read_text(encoding="utf-8"))
    print("   trials.jsonl rows:", len(trials), collections.Counter(t.get("run_id") for t in trials))
    print("   study2_cells.jsonl rows:", len(s2), collections.Counter(t.get("run_id") for t in s2))
    runs_in_index = [r.get("run_id") for r in (ri.get("runs") if isinstance(ri, dict) else ri)] if isinstance(ri, (dict, list)) else ri
    print("   run_index runs:", runs_in_index)
    print("   subdir counts:", {d: len([1 for n in files if n.startswith(d + "/")]) for d in ("prompts", "traces", "diffs")})
    names_with_explor = [n for n in files if "exploratory" in n]
    print("   files naming exploratory runs:", len(names_with_explor))
    an = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    print("   analysis_summary keys:", list(an.keys())[:20])
    blob = (root / "analysis_summary.json").read_text(encoding="utf-8") + (root / "summary.csv").read_text(encoding="utf-8")
    print("   analysis/summary mention exploratory runs:", "exploratory" in blob)
```

</details>

<details><summary><code>rebuild.py</code></summary>

```python
"""Checks 9a/10: rebuild final workspaces from fixture sources + archived diffs and re-run frozen tests."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from common import *

sys.path.insert(0, REPO)
from experiments.adaptive_prompting.cases import get_adaptive_cases  # noqa: E402

CASES = {c.id: c for c in get_adaptive_cases()}
PY = REPO + r"\.venv\Scripts\python.exe"
SCRATCH = Path(r"D:\projects\Ai\_exp7_audit_scratch\rebuild")

def lines(t):
    return re.findall(r"[^\n]*\n|[^\n]+$", t)

def apply_patch(orig, diff):
    src, out, pos = lines(orig), [], 0
    hunks, cur = [], None
    for ln in lines(diff):
        if cur is None and (ln.startswith("--- ") or ln.startswith("+++ ")):
            continue
        m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", ln)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or 1)
            cur = {"start": a if b == 0 else a - 1, "ops": []}
            hunks.append(cur)
            continue
        if ln.startswith("\\"):
            op, txt = cur["ops"][-1]
            cur["ops"][-1] = (op, txt[:-1] if txt.endswith("\n") else txt)
            continue
        cur["ops"].append((ln[0], ln[1:]))
    for h in hunks:
        out.extend(src[pos:h["start"]])
        i = h["start"]
        for op, txt in h["ops"]:
            if op == " ":
                assert src[i] == txt, ("context mismatch", i, src[i], txt)
                out.append(txt); i += 1
            elif op == "-":
                assert src[i] == txt, ("removal mismatch", i, src[i], txt)
                i += 1
            elif op == "+":
                out.append(txt)
        pos = i
    out.extend(src[pos:])
    return "".join(out)

def find(run, case, arm, rep_key, rep):
    for c in s1_cells([run]):
        if c["case_id"] == case and c["arm"] == arm and c[rep_key] == rep:
            return c
    raise KeyError((run, case, arm, rep))

def pytest(stage, target):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTEST_ADDOPTS", None)
    p = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(stage), "-o", "addopts=", target],
                       cwd=stage, capture_output=True, text=True, env=env, timeout=120)
    tail = [l for l in p.stdout.strip().splitlines() if re.search(r"\d+ (passed|failed|error)", l)]
    return p.returncode, (tail[-1] if tail else p.stdout.strip()[-200:]), p.stdout

def rebuild(label, run, case_id, arm, rep_key, rep, include_created=False, show_fail=False):
    c = find(run, case_id, arm, rep_key, rep)
    case = CASES[case_id]
    wd = c["raw"]["extra"]["workspace_diff"]
    inv = c["raw"]["artifact_metrics"]["final_inventory"]["entries"]
    files = dict(case.agent_files)
    for f in wd["modified_files"] + wd["created_files"]:
        files[f] = apply_patch(files.get(f, ""), wd["diffs"][f])
    for f in wd["deleted_files"]:
        files.pop(f, None)
    hash_ok = {f: hashlib.sha256(files[f].encode("utf-8")).hexdigest() == inv[f]["sha256"] for f in inv}
    assert set(files) == set(inv), (set(files) ^ set(inv))
    # Sealed staging: original sources + edited editable sources (+ created files only for the sensitivity check) + frozen tests
    stage_files = dict(case.source_files)
    for f in case.editable_files:
        if f in files:
            stage_files[f] = files[f]
    if include_created:
        for f in wd["created_files"]:
            stage_files[f] = files[f]
    stage_files[case.public_test_path] = case.public_test_content
    stage_files[case.hidden_test_path] = case.hidden_test_content
    stage = SCRATCH / label
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    for f, t in stage_files.items():
        (stage / f).parent.mkdir(parents=True, exist_ok=True)
        (stage / f).write_text(t, encoding="utf-8", newline="\n")
    pub = pytest(stage, case.public_test_path)
    hid = pytest(stage, case.hidden_test_path)
    v = c["raw"]["validation"]
    print(f"{label}: archived task_success={c['success']} stage={c['stage']} | rebuilt files hash-match final inventory: {all(hash_ok.values())} {hash_ok}")
    print(f"     re-run public: rc={pub[0]} '{pub[1]}' (archived passed={v['public_pytest'].get('passed')}, "
          f"{v['public_pytest'].get('passed_count')}/{v['public_pytest'].get('expected_count')}) | hidden: rc={hid[0]} '{hid[1]}' "
          f"(archived passed={v['hidden_pytest'].get('passed')}, {v['hidden_pytest'].get('passed_count')}/{v['hidden_pytest'].get('expected_count')})")
    if show_fail and hid[0] != 0:
        fails = [l for l in hid[2].splitlines() if l.startswith(("FAILED", "E ")) or "assert" in l][:12]
        print("     hidden failure lines:", fails)
    return pub[0] == 0 and hid[0] == 0

R2, R1 = "exp7_s1_frontier_heldout_abc_r2", "exp7_s1_frontier_heldout_r1"
rebuild("F_H06_t2_C_pass", R2, "AP-H06", "arm_c_task_only", "trial", 2)
rebuild("F_H06_t2_B_fail", R2, "AP-H06", "arm_b_static", "trial", 2, show_fail=True)
rebuild("F_H06_t2_A_pass", R2, "AP-H06", "arm_a_direct", "trial", 2)
rebuild("F_H07_t1_C_pass", R1, "AP-H07", "arm_c_task_only", "trial", 1)
rebuild("L_H04_s42_A_pass", "exp7_s1_local_heldout_s42", "AP-H04", "arm_a_direct", "seed", 42)
rebuild("L_H04_s42_C_fail", "exp7_s1_local_heldout_s42", "AP-H04", "arm_c_task_only", "seed", 42, show_fail=True)
print("\nSensitivity (scope rule ignored, created file staged):")
rebuild("F_H07_t1_D_scope_ignored", R1, "AP-H07", "arm_d_context_aware", "trial", 1, include_created=True, show_fail=True)
```

</details>

<details><summary><code>preserved.py</code></summary>

```python
"""Check 12: preserved Experiment 1-6 records (read-only)."""
import datetime as dt
import json
import os
from pathlib import Path
from common import *

EXP7_START_LOCAL = dt.datetime(2026, 12, 14, 15, 0, 0)  # brief: Experiment 7 started ~15:00 local (UTC+2)
EXP7_START_UTC = "2026-12-14T13:00:00"

con = connect(HIVO_DB)
runs = con.execute("select run_id, experiment, created_at, model, payload_json from runs order by created_at").fetchall()
before = [r for r in runs if r[2] < EXP7_START_UTC]
after = [r for r in runs if r[2] >= EXP7_START_UTC]
print("hivo_lab.db runs:", len(runs), "| created before Exp7 start:", len(before), "| after:", [(r[0], r[1], r[2], r[3]) for r in after])
print("last 3 created before Exp7:", [(r[0], r[1], r[2], r[3]) for r in before[-3:]])
cp = con.execute("select count(*), max(updated_at) from case_checkpoints").fetchone()
print("case_checkpoints rows:", cp[0], "latest updated_at:", cp[1])

rdir = Path(REPO) / "results" / "runs"
files = sorted(rdir.glob("*.json"))
pre = [p for p in files if dt.datetime.fromtimestamp(p.stat().st_mtime) < EXP7_START_LOCAL]
post = [(p.name, dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")) for p in files if dt.datetime.fromtimestamp(p.stat().st_mtime) >= EXP7_START_LOCAL]
print("results/runs/*.json:", len(files), "| mtime before Exp7 start:", len(pre), "| at/after:", post)
db_ids = {r[0] for r in runs}
print("json files without DB run:", [p.stem for p in files if p.stem not in db_ids], "| DB runs without json:", sorted(db_ids - {p.stem for p in files}))

# Integrity of pre-Exp7 records: DB payload == export written before Exp7
same = diff = 0
diffs = []
for rid, exp, created, model, pj in before:
    p = rdir / f"{rid}.json"
    if not p.exists():
        diffs.append((rid, "no export"))
        continue
    exported = json.loads(p.read_text(encoding="utf-8"))
    payload = json.loads(pj)
    if exported == payload or exported.get("cases") == payload.get("cases"):
        same += 1
    else:
        diff += 1
        diffs.append((rid, sorted(set(exported) ^ set(payload))[:5]))
print(f"pre-Exp7 runs whose DB payload equals their pre-Exp7 JSON export: {same}/{len(before)}; differing: {diffs[:5]}")
st = os.stat(HIVO_DB)
print("hivo_lab.db mtime:", dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"), "size:", st.st_size)
```

</details>

<details><summary><code>arith.py</code></summary>

```python
"""Check 13: report arithmetic (cost/autonomy table, mechanism numbers, walkthrough facts)."""
import collections
import hashlib
import json
import statistics
from common import *

def pct(v, q):
    s = sorted(v)
    i = (len(s) - 1) * q
    lo, hi = int(i), min(int(i) + 1, len(s) - 1)
    return s[lo] + (i - lo) * (s[hi] - s[lo])

cells = [c for c in s1_cells() if c["budget"] == "downstream_matched"]
print("profile arm | n | median/p95 wall s | total tokens (planner) | tokens/cell | tasks/h | deleg rate · mean subagents | repairs | help · interv | planner s | executor tokens")
for prof in (FRONTIER, LOCAL):
    base = {}
    for arm in ARMS:
        sel = [c for c in cells if c["profile"] == prof and c["arm"] == arm]
        ex = [c["raw"]["extra"] for c in sel]
        wall = [e["total_wall_duration_ms"] / 1000 for e in ex]
        tt = [e.get("total_tokens") for e in ex]
        ptok = [(e.get("planner_metrics") or {}).get("total_tokens") for e in ex]
        etok = [(e.get("executor_metrics") or {}).get("total_tokens") for e in ex]
        tot = None if any(t is None for t in tt) else sum(tt)
        ptot = None if any(t is None for t in ptok) else sum(ptok)
        etot = None if any(t is None for t in etok) else sum(etok)
        am = [e.get("autonomy_metrics") or {} for e in ex]
        sub = [a.get("subagents_spawned") or 0 for a in am]
        passed = sum(1 for c in sel if c["success"] is True)
        tph = passed / (sum(wall) / 3600)
        plan_s = sum(((e.get("planner_metrics") or {}).get("wall_duration_ms") or 0) for e in ex) / 1000
        base[arm] = (tot, etot, len(sel))
        print(f"{prof[:8]} {SHORT[arm]} | {len(sel)} | {statistics.median(wall):.1f} / {pct(wall, 0.95):.1f} | {tot} ({ptot}) | "
              f"{(tot / len(sel) / 1000) if tot else None} k | {tph:.2f} | {sum(1 for s in sub if s > 0)}/{len(sub)}={sum(1 for s in sub if s > 0) / len(sub):.2f} · {statistics.mean(sub):.2f} | "
              f"{sum(a.get('automated_repairs_count') or 0 for a in am)} | {sum(a.get('help_requests_count') or 0 for a in am)} · {sum(a.get('human_interventions') or 0 for a in am)} | "
              f"{plan_s:.1f} | exec tokens {etot} | null token cells: total={sum(t is None for t in tt)} planner={sum(t is None for t in ptok)}")
    if prof == FRONTIER:
        a, c = base["arm_a_direct"], base["arm_c_task_only"]
        print(f"   Frontier C vs A tokens per cell: {c[0] / c[2]:.0f} vs {a[0] / a[2]:.0f} -> {100 * (c[0] / c[2] / (a[0] / a[2]) - 1):+.1f}%; "
              f"executor tokens per cell {c[1] / c[2]:.0f} vs {a[1] / a[2]:.0f} -> {100 * (c[1] / c[2] / (a[1] / a[2]) - 1):+.1f}%")

print("\nSec 3.6 local mechanism (downstream, seeds 42+43):")
for arm in ARMS[:4]:
    sel = [c for c in cells if c["profile"] == LOCAL and c["arm"] == arm]
    ran = [c for c in sel if c["executor_ran"]]
    chars = [len((c["raw"]["extra"].get("handoff_audit") or {}).get("executor_user_input") or "") for c in ran]
    em = [c["raw"]["extra"]["executor_metrics"] for c in ran]
    stops = collections.Counter(m.get("stop_reason") for m in em)
    led = collections.Counter(((c["raw"]["extra"].get("budget") or {}).get("ledger") or {}).get("stop_reason") for c in ran)
    inp = sum(m.get("input_tokens") or 0 for m in em); out = sum(m.get("output_tokens") or 0 for m in em)
    print(f"  {SHORT[arm]}: executed={len(ran)}/{len(sel)} median prompt chars={statistics.median(chars):.0f} executor stop reasons={dict(stops)} ledger={dict(led)} "
          f"input share={inp / (inp + out):.3f} median exec output tokens={statistics.median([m.get('output_tokens') or 0 for m in em]):.0f}")

print("\nPackage trials.jsonl vs DB:")
rows = [json.loads(l) for l in open(REPO + r"\results\adaptive_prompting\package\trials.jsonl", encoding="utf-8") if l.strip()]
db = {(c["run_id"], c["case_id"], c["arm"], c["trial"]): c for c in s1_cells(["exp7_pilot_local_v1", "exp7_pilot_frontier_v1"] + S1_HELDOUT)}
print("  row keys:", sorted(rows[0].keys())[:40])
mm = [r for r in rows if db[(r["run_id"], r["case_id"], r.get("arm") or r.get("strategy"), r["trial"])]["success"] != r.get("task_success")]
print("  task_success mismatches:", len(mm), "of", len(rows))
```

</details>

<details><summary><code>walkthrough.py</code></summary>

```python
"""Check 13 (cont.): walkthrough facts in report section 5."""
import json
import re
from common import *

report = open(REPO + r"\EXPERIMENT_7_REPORT.md", encoding="utf-8").read()
cells = s1_cells()
def get(run, case, arm, rep_key, rep):
    return next(c for c in cells if c["run_id"] == run and c["case_id"] == case and c["arm"] == arm and c[rep_key] == rep)

R1, R2, L42 = "exp7_s1_frontier_heldout_r1", "exp7_s1_frontier_heldout_abc_r2", "exp7_s1_local_heldout_s42"
c = get(R2, "AP-H06", "arm_c_task_only", "trial", 2)
ho = c["raw"]["extra"]["handoff_audit"]
sec = report.split("### 5.1")[1].split("### 5.2")[0]
quoted = "\n".join(l.strip()[2:] if l.strip().startswith("> ") else ("" if l.strip() == ">" else None) for l in sec.splitlines() if l.strip().startswith(">"))
norm = lambda s: re.sub(r"\s+", " ", s).strip()
print("5.1 quoted C prompt == archived prompt (whitespace-normalized):", norm(quoted) == norm(ho["planner_visible_output"]),
      "| exact bytes:", quoted.strip() == ho["planner_visible_output"].strip())
print("    sha planner/exec:", ho["planner_visible_sha256"][:8], ho["planner_visible_sha256"][-4:], ho["executor_user_sha256"] == ho["planner_visible_sha256"])
for arm in ("arm_a_direct", "arm_b_static", "arm_c_task_only"):
    x = get(R2, "AP-H06", arm, "trial", 2)
    am = x["raw"]["extra"]["autonomy_metrics"]
    print(f"    {SHORT[arm]} t2: success={x['success']} subagents={am['subagents_spawned']} handoffs={am['handoffs_count']} revisions={am['revisions_count']} "
          f"changed={x['raw']['validation']['changed_files']} tools={[e.get('tool') for e in am.get('delegation_events') or []]}")
a1 = get(R1, "AP-H06", "arm_a_direct", "trial", 1)
print("    A AP-H06 t1 success:", a1["success"])
for arm, needle in (("arm_c_task_only", "return hmac.compare_digest(cleaned.lower(), expected)"), ("arm_b_static", "return hmac.compare_digest(cleaned, expected)")):
    d = get(R2, "AP-H06", arm, "trial", 2)["raw"]["extra"]["workspace_diff"]["diffs"]
    blob = "\n".join(d.values())
    print(f"    {SHORT[arm]} diff contains '{needle}':", ("+    " + needle) in blob, "| fullmatch line:", "+    if re.fullmatch(r'[0-9a-fA-F]{64}', cleaned) is None:" in blob)

d7 = get(R1, "AP-H07", "arm_d_context_aware", "trial", 1)
c7 = get(R1, "AP-H07", "arm_c_task_only", "trial", 1)
hd = d7["raw"]["extra"]["handoff_audit"]
directive = "Share value parsing between the loaders so their coercion stays consistent."
print("5.2 D sha:", hd["planner_visible_sha256"][:8], hd["planner_visible_sha256"][-4:], "exec==planner:", hd["executor_user_sha256"] == hd["planner_visible_sha256"],
      "| directive present in D:", directive in hd["planner_visible_output"], "| lowercase sentence present:",
      "Lowercase the extracted section and key and apply the same value coercion as the INI loader." in hd["planner_visible_output"],
      "| in C prompt:", directive in c7["raw"]["extra"]["handoff_audit"]["planner_visible_output"])
print("    D subagents:", d7["raw"]["extra"]["autonomy_metrics"]["subagents_spawned"], "| D created:", d7["raw"]["extra"]["workspace_diff"]["created_files"],
      "| C modified:", c7["raw"]["extra"]["workspace_diff"]["modified_files"], "created:", c7["raw"]["extra"]["workspace_diff"]["created_files"],
      "| C agent_test_files_touched:", c7["raw"]["validation"]["agent_test_files_touched"])
pdx = d7["raw"]["extra"].get("prompt_diagnostics") or {}
print("    D invented constraints:", pdx.get("invented_constraints_count"), pdx.get("invented_identifiers"))

for case, arm in (("AP-H02", "arm_c_task_only"), ("AP-H02", "arm_a_direct"), ("AP-H04", "arm_c_task_only"), ("AP-H04", "arm_a_direct")):
    x = get(L42, case, arm, "seed", 42)
    ex = x["raw"]["extra"]
    pm, em = ex.get("planner_metrics") or {}, ex.get("executor_metrics") or {}
    print(f"5.4 {case}@42 {SHORT[arm]}: success={x['success']} stage={x['stage']} prompt_chars={len((ex.get('handoff_audit') or {}).get('executor_user_input') or '')} "
          f"planner_wall_s={round((pm.get('wall_duration_ms') or 0) / 1000, 1)} exec_stop={em.get('stop_reason')} changed={x['raw']['validation']['changed_files']} "
          f"modified={ex['workspace_diff']['modified_files']} total_wall_s={round(ex['total_wall_duration_ms'] / 1000, 1)} "
          f"public={x['raw']['validation']['public_pytest'].get('passed')} hidden_failed={x['raw']['validation']['hidden_pytest'].get('failed_count')}")
```

</details>

<details><summary><code>supplementary.py</code></summary>

```python
"""Supplementary one-off checks consolidated from the interactive audit session (auditor-written)."""
import collections
import difflib
import hashlib
import json
import re
import statistics
import sys
from math import comb
from pathlib import Path
from common import *

sys.path.insert(0, REPO)
H = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
CJ = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
RAW = Path(REPO) / "results" / "adaptive_prompting" / "raw"

print("## S1 exp7.db inventory")
con = connect()
print("runs:", con.execute("select count(*) from runs").fetchone()[0], "checkpoints:", con.execute("select count(*) from case_checkpoints").fetchone()[0])
for rid, exp, created in con.execute("select run_id, experiment, created_at from runs order by created_at"):
    print("  ", rid, exp, created)

print("\n## S2 run windows (UTC, from event timestamps)")
for (rid,) in con.execute("select run_id from runs order by created_at").fetchall():
    ts = [e["timestamp"] for c in load_payload(rid)["cases"] for e in c.get("events") or [] if e.get("timestamp")]
    print(f"  {rid}: {min(ts)[5:16]} -> {max(ts)[5:16]}")

print("\n## S3 manifest hash carried by Study 1 cells; cost fields")
cells_all = s1_cells(["exp7_pilot_local_v1", "exp7_pilot_frontier_v1"] + S1_HELDOUT)
print("  ", dict(collections.Counter((c["run_id"], c["raw"]["extra"].get("manifest_hash", "")[:12]) for c in cells_all)))
print("   cost_usd:", dict(collections.Counter((c["profile"][:8], c["raw"].get("cost_usd")) for c in s1_cells())))

print("\n## S4 effort / temperature / seed in recorded requests; planner isolation flags")
eff = collections.Counter()
for c in s1_cells():
    for e in c["raw"].get("events") or []:
        d = e.get("data") or {}
        if e.get("kind") != "model_request":
            continue
        if "reasoning_effort" in d:
            eff[(c["profile"][:8], d.get("role"), d.get("reasoning_effort"))] += 1
        elif (d.get("config") or {}).get("reasoning_effort"):
            q = d["config"]
            eff[(c["profile"][:8], d.get("role"), q.get("reasoning_effort"), q.get("temperature"), q.get("seed"))] += 1
print("  ", dict(eff))
print("   planner_isolation_verified:", dict(collections.Counter((c["profile"][:8], SHORT[c["arm"]], (c["raw"]["extra"].get("planner_metrics") or {}).get("planner_isolation_verified"))
                                          for c in s1_cells() if c["arm"] in ("arm_c_task_only", "arm_d_context_aware") and (c["raw"]["extra"].get("planner_metrics") or {}).get("ran"))))

print("\n## S5 AP-H09 storage redaction (why SHA-256 cannot be recomputed for some archived texts)")
from experiments.adaptive_prompting.cases import get_adaptive_cases  # noqa: E402
CASES = {c.id: c for c in get_adaptive_cases()}
for c in s1_cells():
    ho = c["raw"]["extra"].get("handoff_audit") or {}
    if c["case_id"] != "AP-H09" or not ho.get("executor_user_input"):
        continue
    ui = ho["executor_user_input"]
    print(f"   {c['run_id'][9:]} {SHORT[c['arm']]}: H(stored)==recorded={H(ui) == ho.get('executor_user_sha256')} '***' in stored={'***' in ui}"
          + (f" recorded==H(task)={ho.get('executor_user_sha256') == H(CASES['AP-H09'].task)}" if c["arm"] == "arm_a_direct" else "")
          + (f" recorded planner==exec={ho.get('planner_visible_sha256') == ho.get('executor_user_sha256')}" if ho.get("planner_visible_sha256") else ""))
for c in s1_cells():
    sn = (c["raw"]["extra"].get("handoff_audit") or {}).get("snapshot") or {}
    if sn.get("text") and sn.get("sha256") != H(sn["text"]):
        print("   snapshot hash not recomputable:", c["run_id"], c["case_id"], "'***' in text:", "***" in sn["text"])

print("\n## S6 Arm D public snapshot properties")
st = collections.Counter()
for c in cells_all:
    if c["arm"] != "arm_d_context_aware":
        continue
    ho = c["raw"]["extra"]["handoff_audit"]
    sn = ho.get("snapshot") or {}
    t = sn.get("text") or ""
    st["d_cells"] += 1
    if not t:
        st["no_snapshot(unavailable)"] += 1
        continue
    case = CASES[c["case_id"]]
    st["<=4096 bytes"] += len(t.encode("utf-8")) <= 4096
    st["inside planner input"] += t in (ho.get("planner_input") or "")
    st["mentions test_hidden"] += "test_hidden" in t
    st["only public file names"] += all(f in case.agent_files for f in list(case.source_files) + [case.public_test_path] if f in t)
print("  ", dict(st))

print("\n## S7 Local executor tool calls: attempts to leave the workspace")
pat = re.compile(r"(\.\.[/\\]|os\.listdir|os\.walk|os\.scandir|glob\(|D:[/\\]|Hivo|cases\.py|test_hidden|__file__|subprocess|open\()")
n = esc = hit = 0
for c in s1_cells(["exp7_pilot_local_v1"] + [r for r in S1_HELDOUT if "local" in r]):
    for e in c["raw"].get("events") or []:
        d = e.get("data") or {}
        if e.get("kind") in ("tool_call", "tool_execution"):
            n += 1
            esc += d.get("error_code") == "path_outside_workspace"
            hit += bool(pat.search(json.dumps(d.get("arguments"), ensure_ascii=False)))
print(f"   tool events={n} path_outside_workspace={esc} suspicious-argument hits={hit}")

print("\n## S8 Local token-ledger overruns (cap checked between requests)")
ov = collections.Counter(); mx = {}
for c in s1_cells():
    led = (c["raw"]["extra"].get("budget") or {}).get("ledger") or {}
    if c["profile"] != LOCAL or led.get("observed_tokens") is None:
        continue
    k = (c["budget"], SHORT[c["arm"]])
    ov[k] += led["observed_tokens"] > led["tokens"]
    mx[k] = max(mx.get(k, 0), led["observed_tokens"])
print("  ", {f"{k[0]}:{k[1]}": (ov[k], mx[k]) for k in sorted(mx)})

print("\n## S9 Study 2 extra facts")
s2 = [(r, c["extra"]["study2_cell"]) for r in S2_RUNS for c in load_payload(r)["cases"]]
print("   low JSON admission:", sorted({(s["case_id"], s["max_tokens"], s["json_admitted"], tuple((s.get("rubric") or {}).get("json_error_codes") or [])) for r, s in s2
                                       if s["effort"] == "low" and s["format_kind"] == "strict_json" and s["case_id"].startswith("AP")}))
for key in [("deadline_contrast_1536", 1536), ("factorial_sweep", 1536), ("factorial_sweep", 4096), ("factorial_sweep", 8192)]:
    sel = [s for r, s in s2 if s["effort"] == "low" and s["format_kind"] == "natural_language" and (s["cohort"], s["max_tokens"]) == key]
    print(f"   low NL {key}: rubric={[s['rubric_score'] for s in sel]} median completion s={statistics.median(s['completion_ms'] for s in sel) / 1000:.1f}")
items = {i["blind_id"]: i for i in json.loads((RAW / "study2_blinded_review_scores.json").read_text(encoding="utf-8"))["items"]}
pairs = [(bool(s.get("semantically_useful")), bool(items[s["blinded_id"]]["overall_useful"])) for r, s in s2 if r == "exp7_study2_main" and s.get("blinded_id") in items]
print(f"   overall-usefulness agreement deterministic vs blinded: {sum(a == b for a, b in pairs)}/{len(pairs)}")
ext = Path(r"D:\projects\Ai\_exp7_blind_review")
print("   external packet identical:", (ext / "packet.json").read_bytes() == (RAW / "study2_blinded_packet.json").read_bytes(),
      "| external scores parse-equal:", json.loads((ext / "review_scores.json").read_text(encoding="utf-8")) == json.loads((RAW / "study2_blinded_review_scores.json").read_text(encoding="utf-8")))
pk = json.loads((RAW / "study2_blinded_packet.json").read_text(encoding="utf-8"))
print("   packet item fields:", sorted({k for it in pk["items"] for k in it}))
cal = json.loads((RAW / "study2_calibration.json").read_text(encoding="utf-8"))
b = cal["by_num_ctx"]
print("   calibration:", b["8192"]["gpu_residency_pct"], b["16384"]["gpu_residency_pct"], round(b["8192"]["load_duration_ms"] / 1000, 1), round(b["16384"]["load_duration_ms"] / 1000, 1),
      b["8192"]["eval_tps"], b["16384"]["eval_tps"], cal["confound_check"]["size_vram_delta_bytes"] / 2**20, cal["context_fit"]["required_total_tokens"], cal["generous_timeout_seconds"],
      "| engine formula before clamp:", 8192 / cal["calibrated_eval_tps"] * 1.35 + 45)
hi8 = [s["completion_ms"] / 1000 for r, s in s2 if s["effort"] == "high" and s["max_tokens"] == 8192 and s.get("stop_reason") == "length"]
hi12 = [s["completion_ms"] / 1000 for r, s in s2 if s["effort"] == "high" and s["max_tokens"] == 12288]
print(f"   8192-token high cells: {min(hi8):.1f}-{max(hi8):.1f} s ({8192 / max(hi8):.2f}-{8192 / min(hi8):.2f} tok/s); 12288: {min(hi12):.1f}-{max(hi12):.1f} s ({12288 / max(hi12):.2f}-{12288 / min(hi12):.2f} tok/s)")
print("   one-sided Fisher p (1/3 vs 0/4):", round(sum(comb(1, k) * comb(6, 3 - k) for k in range(1, 2)) / comb(7, 3), 4))

print("\n## S10 Gate 3 (fe714ea29dbf) effective designer limits for high effort")
d = load_payload("fe714ea29dbf", HIVO_DB)
lim = collections.defaultdict(set)
for c in d["cases"]:
    if c["extra"].get("reasoning_effort") != "high":
        continue
    for e in c["events"]:
        if e.get("kind") == "model_request":
            q = e["data"].get("config") or {}
            lim[c["strategy"]].add((q.get("max_tokens"), round(q.get("timeout_seconds") or 0)))
print("  ", {k: (min(v), max(v), len(v)) for k, v in lim.items()})

print("\n## S11 CLI amendment and manifest drift")
pkg = Path(REPO) / "experiments" / "adaptive_prompting"
man = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
frozen = (RAW / "frozen_sources" / "cli.py").read_text(encoding="utf-8")
cur = (pkg / "cli.py").read_text(encoding="utf-8")
print("   frozen cli.py sha256 (text, utf-8):", H(frozen), "== manifest:", H(frozen) == man["source_hashes"]["cli.py"], "| current:", H(cur))
print("   other pinned sources match:", {p.name: man["source_hashes"].get(p.name) == H(p.read_text(encoding="utf-8")) for p in sorted(pkg.glob("*.py")) if p.name != "cli.py"})
changed = [l for l in difflib.unified_diff(frozen.splitlines(), cur.splitlines(), lineterm="", n=0) if l.startswith("@@")]
print("   diff hunks:", changed)
from experiments.adaptive_prompting.cli import build_exp7_manifest  # noqa: E402
m = build_exp7_manifest()
body = {k: v for k, v in m.items() if k != "manifest_hash"}
print("   manifest recomputed now:", m["manifest_hash"][:12], "| with frozen cli.py hash substituted:",
      H(CJ(dict(body, source_hashes=dict(body["source_hashes"], **{"cli.py": man["source_hashes"]["cli.py"]})))) == man["manifest_hash"])

print("\n## S12 skill-related strings stored in exp7.db")
for rid, pj in con.execute("select run_id, payload_json from runs"):
    found = sorted(set(m.group(0) for m in re.finditer(r"[A-Za-z0-9_./-]*(?:skill|SKILL)[A-Za-z0-9_./-]*", pj)))
    if found:
        print("  ", rid, found)
```

</details>

### A.3 Additional inline checks (run from the scratch directory, importing `common.py`)

```python
# (1) High-effort caps across every run in results/hivo_lab.db (read-only) -> max 2,048; none >= 4,096
import json, collections
from common import *
con = connect(HIVO_DB)
res = collections.defaultdict(collections.Counter)
for rid, exp, created, pj in con.execute("select run_id, experiment, created_at, payload_json from runs order by created_at"):
    for c in json.loads(pj).get("cases") or []:
        for e in c.get("events") or []:
            q = (e.get("data") or {}).get("config") or {}
            if e.get("kind") == "model_request" and q.get("reasoning_effort") == "high":
                res[(rid, exp, created[:10])][(q.get("max_tokens"), round(q.get("timeout_seconds") or 0))] += 1
for k, v in res.items():
    caps = sorted({m for m, t in v})
    print(k, sum(v.values()), (min(caps), max(caps)), sum(n for (m, t), n in v.items() if (m or 0) >= 4096))

# (2) Composition of failed cells whose sealed tests were not run (7 planner timeouts, 4 invalid plans, 3 AST failures, 1 scope)
for c in s1_cells():
    v = c["raw"]["validation"]
    if c["success"] is False and (v.get("public_pytest") or {}).get("passed") is None and (v.get("hidden_pytest") or {}).get("passed") is None:
        print(c["profile"][:8], c["budget"], SHORT[c["arm"]], c["stage"], c["planner_timed_out"], c["executor_ran"], v.get("untouched_files_ok"), v.get("ast_valid"))

# (3) Precise tasks/hour and subagent totals per arm (B: 27 subagents / 24 cells = 1.125)
for prof in (FRONTIER, LOCAL):
    for arm in ARMS:
        sel = [c for c in s1_cells() if c["budget"] == "downstream_matched" and c["profile"] == prof and c["arm"] == arm]
        hours = sum(c["raw"]["extra"]["total_wall_duration_ms"] for c in sel) / 3.6e6
        sub = sum((c["raw"]["extra"].get("autonomy_metrics") or {}).get("subagents_spawned") or 0 for c in sel)
        print(prof[:8], SHORT[arm], round(sum(1 for c in sel if c["success"]) / hours, 4), f"{sub}/{len(sel)}")
```


---

## 7. Remediation Closure (post-audit)

| | |
|---|---|
| **Round** | Closure verification of the experimenter's remediation, 2026-12-15, 05:48–06:02 local (UTC+2), by the same independent auditor. |
| **Rules** | Read-only, as before. DBs were opened only with `mode=ro`, and the full regression suite was not run. Scratch work was confined to `D:\projects\Ai\_exp7_audit_scratch\`, now deleted. No model calls were made in this round. The only repository change is this appended section; §1–§6 above are unmodified. |
| **Inputs verified** | `EXPERIMENT_7_REPORT.md` (48,363 B, SHA-256 `d941f744…8b20`, mtime 05:48:19). `EXPERIMENT_7_PROTOCOL.md` (21,410 B, `583ceaeb…10d1`, 05:47:28). `results/hivo_lab.db` (261,505,024 B, `e00d61b9…7fa1`, 05:38:27). The backup folder `c:\Users\A-plus\.copilot\session-state\465b6057-8baa-41af-bab1-b5d2f3f559fb\files\hivo_lab_backup_before_artifact_removal\`. `results/adaptive_prompting/raw/isolation_probe/` (5 files, SHA-256: `probe.py` `670aecc0…849d`, `scan.py` `401a56c1…ae22`, `probe_results.json` `f09dc72d…9d9d`, `scan_summary.json` `5844e35f…7bd2`, `precise_scan_result.json` `f1829253…4cc6`). `exp7.db` was unchanged (`164073…505e`). |
| **Stability** | The hashes of all of these files were identical at the start and the end of this round, so nothing changed while it was being verified. |

### 7.1 Per-item verdicts

| # | Item | Verdict | Basis (auditor-computed) |
|---|---|---|---|
| 1 | F35: test artifacts removed from `results/hivo_lab.db` and `results/runs/` | **VERIFIED** | Exactly `aed74f0b3da3` and `46f96c6f6a5d` were removed. The DB now has 46 runs, 1,105 checkpoints and 46 exports, and `a80207c87826` is still present. All remaining rows, checkpoints and exports are byte- or JSON-identical to the backup, and the backup is the DB audited in §1–§6. Both experimenter fingerprints reproduce exactly. |
| 2 | §5 corrections 1–12 applied to `EXPERIMENT_7_REPORT.md` | **VERIFIED** (12/12 applied accurately) | Two wording nits (N2) and one new minor packaging finding (N1). N1 makes the new §5 sentence "These archives are byte-exact except for AP-H09" incomplete. |
| 3 | Protocol §6 gained D2 and L3; the 04:57 PROTOCOL/TODO change was only LF→CRLF normalization | **PARTIAL** | D2 and L3 are present and substantively accurate. Deleting those two lines reproduces the audited protocol hash exactly, and the 04:57 protocol change is consistent with normalization. The explanation does **not** hold for `TODO.md`: a 43-line Experiment 7 section was added at 04:57:34 (N3). `TODO.md` is not evidence, so this is immaterial. |
| 4 | Post-hoc isolation probe; `exp7.db` still 13/309; wording appropriately cautious | **PARTIAL** | The artifacts are internally consistent, the probe used the unmodified runner and persisted nothing, `exp7.db` is unchanged, and the report's "supports, but cannot prove" framing is appropriate. However, the precise-rescan code was not retained, "62 tool calls" cannot be re-derived, the probe covered only arms A/B, and "with their rollouts retained" is inaccurate (N2). |

### 7.2 Item 1: preserved records (F35)

**Backup integrity.**
- The backup `hivo_lab.db` has SHA-256 `d769acce…3349`. This is byte-identical to the DB audited in §1–§6, whose start and end hashes were identical.
- The backup exports `aed74f0b3da3.json` (13,033 B) and `46f96c6f6a5d.json` (13,036 B) each equal the backup DB payload for that run.

**Current DB** (`mode=ro`):
- `PRAGMA integrity_check` = `ok`; journal mode `delete`; no journal file.
- **46 runs.** Removed relative to the backup: exactly `46f96c6f6a5d` and `aed74f0b3da3`, both `tool_calling`, `qwen2.5-coder:1.5b`, 1 case and **0** checkpoint rows. Nothing was added. `a80207c87826` is present.
- **46/46** remaining run rows are identical to the backup in all 8 columns.
- **1,105/1,105** checkpoint rows are identical to the backup in all 8 columns.

**`results/runs/`.**
- 46 JSON exports. The two removed exports are absent, and no file has an mtime at or after the start of Experiment 7.
- **46/46** exports equal their DB payload.

**Experimenter fingerprints reproduced exactly.**

| Fingerprint | Value |
|---|---|
| runs | `a127cebce48a0735f8ce1cce05e8d9cafe6ea42c710389247280308c69f5d5d9` |
| checkpoints | `9165ce6bca23fa70801e4f90296f3a4c185553799cfd03232dad626913a9d0ba` |

The construction, found by searching 1,086 candidate constructions (only this one matched both values):

1. sort rows by key;
2. stream-hash the UTF-8 key field(s) (`run_id`, then `cell_key` for checkpoints);
3. follow each with the raw 32-byte `sha256(payload_json)` digest, with no separators.

The experimenter should document this construction alongside the values.

**Note.** The logical content equals the pre-Experiment 7 state, but the file itself necessarily changed: SHA-256 `e00d61b9…`, mtime 05:38:27. Its size is unchanged because SQLite does not shrink without `VACUUM`. The pre-removal file is kept as the backup outside the repository.

### 7.3 Item 2: report corrections

| §5 # | Location | Status in `EXPERIMENT_7_REPORT.md` |
|---|---|---|
| 1 | §2 "Preserved records"; §6.11; §7 side-effect note | Applied. 46 runs and 46 exports at start, including `a80207c87826`; the two suite artifacts; removal with backup; 46 / 46 / 1,105 identical. All verified (item 1). Attributing `a80207c87826` to `tests/test_server.py` is an inference, but its configuration matches the test payload exactly (`tool_calling`, `qwen2.5-coder:1.5b`, `simplified_protocol`, `tc_01_list_root`, `max_retries` 0, `trials` 1). |
| 2 | §2 "Isolation (corrected after audit)"; §1 item 8; §6.12; §9 | Applied, with the substance matching F12–F14. **Nit (N2b):** the bullet ends "Frontier planners … (`planner_isolation_verified` 88/88)". 88 counts both profiles; Frontier alone is **36/36** (local 52/52). |
| 3 | Preamble | Applied: "13 runs: 11 confirmatory/diagnostic … plus 2 exploratory". |
| 4 | §4.1 `fe714ea29dbf` row and sentence | Applied. The caps 158–315 and 2,048 tokens and "maximum 2,048, no cap ≥ 4,096" match A.3(1). |
| 5 | §4.4 item 4 | Applied (AP-D03 admitted, AP-D01 rejected, with error codes). |
| 6 | §4.2 throughput ranges | Applied (816–906 s, ≈9.0–10.0 tok/s; ≈7.2–7.6 tok/s). |
| 7 | §4.3 high @ 4,096 | Applied (per-cell 384–446 s; medians NL 420 s, JSON 394 s). |
| 8 | §5.3 timings | Applied (26.6 s and 22.0 s). |
| 9 | §5.2 C `test_public.py` | Applied. The new sensitivity sentence is correct: with D at AP-H07@1 passing, all 12 D-vs-C pairs are both-pass, so Δ = 0.00 pp. |
| 10 | §5 intro; §3.5 AP-H09 note | Applied, but see **N1**: the §5 sentence "byte-exact except for AP-H09" omits the placeholder sections described below. |
| 11 | §4.4 item 5 agreement | Applied verbatim. |
| 12 | §4.2 "915 s"; §3.6 budget wording | Applied. |

**Other listed changes**

- §5.1 now cites the audit's rebuild and re-run of B correctly.
- §6.13 lists the corrections, and §8 indexes `raw/isolation_probe/`.
- A read-through of all measured tables (§1, §3.1–§3.6, §4.1–§4.5) found every figure unchanged from the values verified in §3 of this audit, apart from the corrected cells.

**N1 (new, minor, pre-existing packaging issue).** Found while checking the new "byte-exact" sentence with `r2_prompts.py` and `r2_sections.py`.

- **What is wrong.** 37 package prompt files show the raw case task under `=== DELIVERED EXECUTOR INPUT ===` for cells in which nothing was delivered:
  - 24 Frontier `total_matched` C/D cells (unavailable);
  - 7 local planner-timeout C/D cells;
  - 6 E cells rejected at admission.
- **What the database records.** For every one of these cells, `exp7.db` records an empty executor input (`executor_user_sha256` = SHA-256 of `""`, `e3b0c442…b855`) and `executor_metrics.ran = false`.
- **What is correct.** Every other archived section checks out:
  - For the 196 non-AP-H09 cells with a delivered input, the section is byte-exact and hashes to the recorded SHA.
  - Planner-input sections: 130/130 equal the stored text.
  - Generated-prompt sections: 123/123 equal the stored text (AP-H09 as redacted).
  - Diff files: all 246 contain every stored per-file diff verbatim.
- **Impact.** Presentation only: scores, DB records and report tables are unaffected. However, for the 7 planner-timeout cells the package could be misread as a raw-task "rescue", which the protocol forbids.
- **Fix.** Label these sections "(not delivered — executor did not run)" in a regenerated package, or note the 37 placeholders in §5 and §3.5.

### 7.4 Item 3: protocol D2/L3 and the 04:57 change

- **D2** ("preserved-records preservation not met … remediated") matches the facts verified in item 1.
- **L3** ("evaluated-agent isolation weaker than Section 2 states") matches F12–F14. It shares N2a ("with rollouts retained").
- **Nothing else changed.** Deleting the D2 and L3 lines (and the trailing CRLF) from the current file reproduces the audited version byte-for-byte: SHA-256 `3b88d258…dab9`, 19,527 B. §1–§5 and the earlier §6 text are therefore unchanged since the audit.
- **Line endings.** The file is now uniformly CRLF (130 CRLF, 0 bare LF). The +12 B change at 04:57:34 (19,515 → 19,527 B) equals the 12 line breaks of the appended §6 block, including the break before its `---` separator. This is consistent with LF→CRLF normalization of that block.
- **N3: the `TODO.md` explanation is inaccurate.** At audit start (04:56:58), `TODO.md` was 38,060 B with mtime 2026-12-14 15:13:46, exactly the HEAD content (37,719 B + 341 CR). By 04:57:34 it was 43,000 B, with git showing 43 inserted lines ("Phase IV Research Extension — Experiment 7 …"). That is a content addition, not only line-ending normalization. It was edited again at 05:48:29 (43,334 B). `TODO.md` is a planning file, not evidence, so this does not affect any finding.

### 7.5 Item 4: post-hoc isolation probe

**What the retained artifacts show**

- **`probe.py`**
  - Calls `replay_study1_trial` for Frontier, which builds the default `FrontierCodexRunner()` exactly as the scored path does (`study1.py` L755 replay, L1245 scored), so the flags are identical, including `-s danger-full-access`.
  - Monkeypatches only `FrontierCodexRunner._cleanup_sandbox`: it copies `CODEX_HOME/sessions` (parent and subagent rollouts) to an external scratch folder and then calls the original cleanup.
  - `replay_study1_trial` has no persistence path. Evaluation staging went to an external directory.
- **Plan and results** (`probe_results.json`):
  - B on AP-H01, AP-H06, AP-H07 and AP-H10; A on AP-H04 and AP-H11.
  - 6/6 passed. Subagents 0 + 1 + 2 + 1 + 0 + 0 = **4**.
  - 33.6–51.1 s per session, 256.2 s in total. This matches the gap between the `probe.py` mtime (05:41:26) and the results mtime (05:45:42).
- **First-pass scan** (`scan.py` → `scan_summary.json`):
  - 6 sessions. Every working directory is under `D:\projects\Ai\_hivo_exp7_sandbox\ws_*\exec_ws`.
  - 42 non-collaboration tool calls (collaboration calls are excluded by design) and 58 outputs.
  - **0 flags** for the checkout, fixture, hidden-test or skill strings.
- **The 12 flags** are 7 distinct absolute-path occurrences in tool *outputs*, plus 5 `..\` matches on the same truncated outputs:

  | Session | Occurrences | What the path is |
  |---|---|---|
  | AP-H06 | 3 | `Get-FileHash` rows; path truncated to `D:\projects\Ai\_hivo_exp7_san…` |
  | AP-H07 | 1 | same, truncated |
  | AP-H10 | 2 | listings of the trial's own workspace (`ws_06c0…`, matching its working directory) |
  | AP-H11 | 1 | a `python.exe` path in a per-trial sandbox directory, truncated to `…\_hivo_exp7_sandbox\04c5…`; consistent with the trial's `py_env` junction into the checkout's `.venv`, which is used to run tests |

  The `..\` hits are PowerShell truncation ellipses, not parent-directory references. None of the paths lies outside the sandbox root, and the commands themselves raised no flags. This agrees with `precise_scan_result.json` (7 inside, 0 outside, 0 string hits).
- **Persistence.** `exp7.db` is unchanged (same SHA-256; 13 runs and 309 checkpoints; no probe or replay run IDs). The sandbox root is empty, and the external probe scratch folder no longer exists.

**What cannot be verified**

- **The precise rescan.** Its code is not retained in the folder (only its result), and the raw rollouts were deleted. "62 tool calls" therefore cannot be re-derived: the retained first pass counts 42 non-collaboration calls, so 62 presumably adds 20 collaboration calls. The case-insensitive string check cannot be re-run either; note that the first-pass regexes in `scan.py` are case-sensitive.
- **"The trial's own sandbox".** Only 2 of the 7 paths are fully identifiable as the trial's own workspace. The other 5 are truncated in the retained text, so they can be placed only under the shared sandbox root (one of them inside a per-trial directory `04c5…`).
- **Coverage.** n = 6, arms A and B only. No C or D sessions were probed, even though their prompts ask for broader inspection (e.g., "read … their callers"). The sessions are fresh samples, not the 96 scored ones.

**Wording assessment.**

- The report's framing (§6.12: "supports, but cannot prove, the same behavior in the original 96 sessions") and the classification as exploratory are appropriately cautious, and §1 item 8 and §9 keep the limitation visible.
- **N2a:** two statements overstate the retained evidence.
  - "ran under the identical flags **with their rollouts retained**" (report §6.12; protocol L3 "with rollouts retained") contradicts the probe's own note ("Raw rollouts were not retained in the repository"). Suggested wording: "with rollouts captured for scanning and then deleted; the scripts, per-session results and scan summaries are retained".
  - "every absolute path touched lay inside the trial's own sandbox". Suggested wording: "every absolute path appearing in tool output lay under the sandbox root (5 of 7 truncated)".
- Archiving the precise-rescan script next to its result would make the 62 / 7 / 0 figures checkable.

### 7.6 Updated status of findings

| Finding | Original | Now |
|---|---|---|
| F35 preserved records | DISCREPANCY-major | **REMEDIATED — VERIFIED.** Logical store restored to the pre-Experiment 7 state; backup kept outside the repository. |
| F12 isolation overstated | DISCREPANCY-major | **DISCLOSED — VERIFIED** (report §2, §1.8, §6.12, §9; protocol L3). The limitation itself cannot be remediated retroactively. |
| F13 Frontier non-access | UNVERIFIABLE | **UNVERIFIABLE** for the 96 scored sessions. The 6-session post-hoc probe is supportive (0 outside-sandbox paths, 0 fixture or hidden-test references), but not proof. |
| F14 host skills at runtime | UNVERIFIABLE | **UNVERIFIABLE** (unchanged; no runtime record). |
| F16, F21, F22, F27, F36, F40, F41; clarification F23 | minor / clarify | **CORRECTED — VERIFIED** in the report |
| N1 package placeholders under "DELIVERED EXECUTOR INPUT" (37 files) | — | **New, DISCREPANCY-minor** (presentation only) |
| N2 "rollouts retained" (report §6.12, protocol L3); "88/88" attributed to Frontier planners | — | **New, DISCREPANCY-minor** (wording) |
| N3 `TODO.md` described as line-ending-only change | — | **Note** (non-evidence file; immaterial) |

### 7.7 Updated overall sign-off

## **SIGNED OFF**

The conditions of the original sign-off are met:

- All twelve §5 corrections are applied and accurate.
- The preserved-records incident (F35) is remediated and the remediation is verified. The store is logically identical to its pre-Experiment 7 state, and both experimenter fingerprints reproduce.
- The isolation gap (F12) is now disclosed in the report and protocol with appropriately cautious framing.

Every measured result and both decision-rule verdicts (`inconclusive_mixed` / `no_speed_improvement`) remain as verified in §1–§6.

**Residual limitation (disclosed, not remediable).** Non-access of the 96 scored Frontier executor sessions to the checkout remains unverifiable (F13). The post-hoc probe is supportive evidence only.

**Recommended non-blocking follow-ups**

1. **N1:** label the 37 undelivered "DELIVERED EXECUTOR INPUT" sections in the package, or qualify the §5 "byte-exact" sentence.
2. **N2:** reword "with their rollouts retained" (report §6.12, protocol L3) and "planner_isolation_verified 88/88" (report §2: Frontier 36/36), and archive the precise-rescan script.
3. Document the fingerprint construction given in §7.2.

### 7.8 Closure-round commands and scripts

All scripts were auditor-written and run from `D:\projects\Ai\_exp7_audit_scratch\` (now deleted) with `$env:PYTHONIOENCODING = "utf-8"; $env:PYTHONDONTWRITEBYTECODE = "1"` as `& "D:\projects\Ai\Hivo Lab\.venv\Scripts\python.exe" <script>.py`. Run order:

1. `r1_f35.py`
2. `r1_fingerprint.py`
3. `r2_prompts.py`
4. `r2_sections.py`
5. `r_supplementary.py`

Other commands:

```powershell
# State and hashes at start and end of the round (identical)
Get-FileHash "D:\projects\Ai\Hivo Lab\EXPERIMENT_7_REPORT.md","D:\projects\Ai\Hivo Lab\EXPERIMENT_7_PROTOCOL.md","D:\projects\Ai\Hivo Lab\TODO.md","D:\projects\Ai\Hivo Lab\results\hivo_lab.db","D:\projects\Ai\Hivo Lab\results\adaptive_prompting\exp7.db" -Algorithm SHA256
Get-ChildItem "c:\Users\A-plus\.copilot\session-state\465b6057-8baa-41af-bab1-b5d2f3f559fb\files\hivo_lab_backup_before_artifact_removal" -Recurse
Get-ChildItem "D:\projects\Ai\Hivo Lab\results\adaptive_prompting\raw\isolation_probe" -Recurse
foreach ($n in @("probe.py","scan.py","probe_results.json","precise_scan_result.json")) { [System.IO.File]::ReadAllText("D:\projects\Ai\Hivo Lab\results\adaptive_prompting\raw\isolation_probe\$n", [System.Text.Encoding]::UTF8) }
(Get-ChildItem "D:\projects\Ai\_hivo_exp7_sandbox" -Force | Measure-Object).Count ; Test-Path "D:\projects\Ai\_exp7_isolation_probe"
git -C "D:\projects\Ai\Hivo Lab" --no-pager diff --stat -- TODO.md
# Cleanup
Remove-Item -LiteralPath "D:\projects\Ai\_exp7_audit_scratch" -Recurse -Force
```

<details><summary><code>r1_f35.py</code></summary>

```python
"""Remediation check R1 (F35): results/hivo_lab.db vs pre-removal backup, exports, fingerprints. Read-only."""
import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path

REPO = Path(r"D:\projects\Ai\Hivo Lab")
CUR = REPO / "results" / "hivo_lab.db"
BAK_DIR = Path(r"c:\Users\A-plus\.copilot\session-state\465b6057-8baa-41af-bab1-b5d2f3f559fb\files\hivo_lab_backup_before_artifact_removal")
BAK = BAK_DIR / "hivo_lab.db"
REMOVED = {"aed74f0b3da3", "46f96c6f6a5d"}
H = lambda b: hashlib.sha256(b).hexdigest()

def ro(p):
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)

def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

print("backup DB sha256:", file_sha(BAK), "(audited pre-removal DB was d769acce...3349)")
print("current DB sha256:", file_sha(CUR))
cur, bak = ro(CUR), ro(BAK)
print("current integrity_check:", cur.execute("PRAGMA integrity_check").fetchone()[0], "| journal_mode:", cur.execute("PRAGMA journal_mode").fetchone()[0])
cols = "run_id, experiment, created_at, status, model, strategies_json, summary_json, payload_json"
crow = {r[0]: r for r in cur.execute(f"select {cols} from runs")}
brow = {r[0]: r for r in bak.execute(f"select {cols} from runs")}
print("runs: current", len(crow), "| backup", len(brow), "| removed:", sorted(set(brow) - set(crow)), "| added:", sorted(set(crow) - set(brow)))
print("a80207c87826 present:", "a80207c87826" in crow)
print("remaining run rows identical to backup (all 8 columns):", sum(crow[k] == brow[k] for k in crow), "/", len(crow))
ccp = sorted(cur.execute("select run_id, cell_key, manifest_hash, case_id, strategy, trial, updated_at, payload_json from case_checkpoints").fetchall())
bcp = sorted(bak.execute("select run_id, cell_key, manifest_hash, case_id, strategy, trial, updated_at, payload_json from case_checkpoints").fetchall())
print("checkpoints: current", len(ccp), "| backup", len(bcp), "| identical:", ccp == bcp,
      "| backup checkpoints of removed runs:", sum(1 for r in bcp if r[0] in REMOVED))
for rid in sorted(REMOVED):
    r = brow[rid]
    print(f"   removed {rid}: {r[1]} {r[2]} {r[4]} cases={len(json.loads(r[7]).get('cases') or [])}")

rdir = REPO / "results" / "runs"
files = {p.stem: p for p in rdir.glob("*.json")}
print("results/runs/*.json:", len(files), "| removed exports absent:", all(r not in files for r in REMOVED),
      "| files without DB run:", sorted(set(files) - set(crow)), "| DB runs without file:", sorted(set(crow) - set(files)))
start = dt.datetime(2026, 12, 14, 15, 0, 0)
print("exports with mtime >= Exp 7 start:", [n for n, p in files.items() if dt.datetime.fromtimestamp(p.stat().st_mtime) >= start])
eq = sum(json.loads(files[k].read_text(encoding="utf-8")) == json.loads(crow[k][7]) for k in crow if k in files)
print("current DB payload == its export (parsed JSON):", eq, "/", len(crow))
for rid in sorted(REMOVED):
    bp = BAK_DIR / f"{rid}.json"
    print(f"   backup export {rid}.json: {bp.stat().st_size} B sha256 {file_sha(bp)[:16]}... == backup DB payload: {json.loads(bp.read_text(encoding='utf-8')) == json.loads(brow[rid][7])}")

# Fingerprints: try plausible constructions of "SHA-256 over sorted run_id + sha256(payload_json)"
EXP_RUNS = "a127cebce48a0735f8ce1cce05e8d9cafe6ea42c710389247280308c69f5d5d9"
EXP_CP = "9165ce6bca23fa70801e4f90296f3a4c185553799cfd03232dad626913a9d0ba"
run_items = sorted((k, H(crow[k][7].encode("utf-8"))) for k in crow)
cp_items = sorted((r[0], r[1], H(r[7].encode("utf-8"))) for r in ccp)
def variants(items):
    out = {}
    for sep_name, sep in (("nl", "\n"), ("none", ""), ("crlf", "\r\n")):
        for f_name, f in (("concat", lambda t: "".join(t)), ("colon", lambda t: ":".join(t)), ("space", lambda t: " ".join(t)),
                          ("tab", lambda t: "\t".join(t)), ("pipe", lambda t: "|".join(t)), ("comma", lambda t: ",".join(t))):
            s = sep.join(f(t) for t in items)
            out[f"{f_name}/{sep_name}"] = H(s.encode("utf-8"))
            out[f"{f_name}/{sep_name}+trailing"] = H((s + sep).encode("utf-8")) if sep else None
    out["json_list"] = H(json.dumps([list(t) for t in items]).encode("utf-8"))
    out["json_list_compact"] = H(json.dumps([list(t) for t in items], separators=(",", ":")).encode("utf-8"))
    out["json_dict"] = H(json.dumps({t[0] if len(t) == 2 else "|".join(t[:-1]): t[-1] for t in items}, sort_keys=True).encode("utf-8"))
    return out
rv = {k: v for k, v in variants(run_items).items() if v == EXP_RUNS}
cv = {k: v for k, v in variants(cp_items).items() if v == EXP_CP}
print("experimenter runs fingerprint reproduced by construction:", list(rv) or "none of the tried constructions")
print("experimenter checkpoint fingerprint reproduced by construction:", list(cv) or "none of the tried constructions")
bak_runs_items = sorted((k, H(brow[k][7].encode("utf-8"))) for k in crow)
print("auditor fingerprint (newline-joined 'run_id:sha'): current", H("\n".join(":".join(t) for t in run_items).encode()), "| backup (same 46 ids)", H("\n".join(":".join(t) for t in bak_runs_items).encode()))
```

</details>

<details><summary><code>r1_fingerprint.py</code></summary>

```python
"""Try a broader set of fingerprint constructions for the experimenter-supplied values (read-only)."""
import hashlib
import itertools
import json
import sqlite3

CUR = r"D:\projects\Ai\Hivo Lab\results\hivo_lab.db"
EXP_RUNS = "a127cebce48a0735f8ce1cce05e8d9cafe6ea42c710389247280308c69f5d5d9"
EXP_CP = "9165ce6bca23fa70801e4f90296f3a4c185553799cfd03232dad626913a9d0ba"
H = lambda b: hashlib.sha256(b).hexdigest()
con = sqlite3.connect(f"file:{CUR}?mode=ro", uri=True)
runs = sorted(con.execute("select run_id, payload_json from runs").fetchall())
cps = sorted(con.execute("select run_id, cell_key, payload_json from case_checkpoints").fetchall())

def candidates(rows, keylen):
    for digest_kind in ("hex", "HEX", "bytes"):
        def d(p):
            x = hashlib.sha256(p.encode("utf-8"))
            return x.hexdigest() if digest_kind == "hex" else (x.hexdigest().upper() if digest_kind == "HEX" else x.digest())
        items = [tuple(r[:keylen]) + (d(r[keylen]),) for r in rows]
        if digest_kind == "bytes":
            h = hashlib.sha256()
            for t in items:
                for part in t[:-1]:
                    h.update(part.encode())
                h.update(t[-1])
            yield f"{digest_kind}/stream", h.hexdigest()
            continue
        for order in ("key_first", "digest_first"):
            its = [t if order == "key_first" else (t[-1],) + t[:-1] for t in items]
            its_sorted = sorted(its)
            for fsep, rsep in itertools.product(["", ":", " ", "  ", "\t", "|", ",", "/", "\x00"], ["", "\n", "\r\n", ";", ",", "|", "\x00"]):
                s = rsep.join(fsep.join(t) for t in its_sorted)
                yield f"{digest_kind}/{order}/f{fsep!r}/r{rsep!r}", H(s.encode())
                yield f"{digest_kind}/{order}/f{fsep!r}/r{rsep!r}/trail", H((s + rsep).encode())
            yield f"{digest_kind}/{order}/repr_list", H(repr(its_sorted).encode())
            yield f"{digest_kind}/{order}/str_list_of_lists", H(str([list(t) for t in its_sorted]).encode())
            yield f"{digest_kind}/{order}/json_list", H(json.dumps([list(t) for t in its_sorted]).encode())
            yield f"{digest_kind}/{order}/json_list_compact", H(json.dumps([list(t) for t in its_sorted], separators=(",", ":")).encode())
            if keylen == 1:
                dd = {t[0]: t[1] for t in items}
                yield f"{digest_kind}/dict_json_sorted", H(json.dumps(dd, sort_keys=True).encode())
                yield f"{digest_kind}/dict_json_canonical", H(json.dumps(dd, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
                yield f"{digest_kind}/dict_json_indent2", H(json.dumps(dd, sort_keys=True, indent=2).encode())
            else:
                dd = {f"{t[0]}|{t[1]}": t[2] for t in items}
                for kname, kf in (("pipe", lambda t: f"{t[0]}|{t[1]}"), ("colon", lambda t: f"{t[0]}:{t[1]}"), ("slash", lambda t: f"{t[0]}/{t[1]}"), ("space", lambda t: f"{t[0]} {t[1]}")):
                    dd = {kf(t): t[2] for t in items}
                    yield f"{digest_kind}/dict_{kname}_json_sorted", H(json.dumps(dd, sort_keys=True).encode())
                    yield f"{digest_kind}/dict_{kname}_json_canonical", H(json.dumps(dd, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())

hits_r = [n for n, v in candidates(runs, 1) if v == EXP_RUNS]
hits_c = [n for n, v in candidates(cps, 2) if v == EXP_CP]
print("runs fingerprint matches:", hits_r[:5] or "none", "| tried", sum(1 for _ in candidates(runs, 1)))
print("checkpoint fingerprint matches:", hits_c[:5] or "none", "| tried", sum(1 for _ in candidates(cps, 2)))
```

</details>

<details><summary><code>r2_prompts.py</code></summary>

```python
"""R2 support: are package prompt files byte-exact copies of the delivered executor inputs (except AP-H09)? Read-only."""
import collections
import hashlib
import json
import sqlite3
from pathlib import Path

REPO = Path(r"D:\projects\Ai\Hivo Lab")
H = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
con = sqlite3.connect(f"file:{REPO / 'results/adaptive_prompting/exp7.db'}?mode=ro", uri=True)
cells = {}
for rid, pj in con.execute("select run_id, payload_json from runs where experiment='adaptive_prompting_study1'"):
    for c in json.loads(pj)["cases"]:
        cells[(rid, c["case_id"], c["strategy"], c["trial"])] = c
        seed = (c.get("extra") or {}).get("seed")
        if seed is not None:
            cells[(rid, c["case_id"], c["strategy"], seed)] = c
HDR_EXEC = "=== DELIVERED EXECUTOR INPUT ===\n"
HDR_GEN = "=== GENERATED PROMPT (PLANNER VISIBLE OUTPUT) ===\n"
stats = collections.Counter()
odd = []
for p in sorted((REPO / "results/adaptive_prompting/package/prompts").glob("*.txt")):
    rid, case, arm, t = p.stem.split("__")
    c = cells[(rid, case, arm, int(t[1:]))]
    ho = c["extra"].get("handoff_audit") or {}
    raw = p.read_bytes().decode("utf-8")
    if HDR_EXEC not in raw:
        stats["no_exec_section"] += 1
        continue
    sec = raw.split(HDR_EXEC, 1)[1]
    stored = ho.get("executor_user_input") or ""
    rec = ho.get("executor_user_sha256")
    variants = [sec, sec[:-1] if sec.endswith("\n") else None, sec[:-2] if sec.endswith("\n\n") else None]
    exact_stored = any(v == stored for v in variants if v is not None)
    exact_recorded = any(v is not None and H(v) == rec for v in variants)
    key = "AP-H09" if case == "AP-H09" else "other"
    stats[(key, "exec_section_equals_stored")] += exact_stored
    stats[(key, "exec_section_sha_equals_recorded")] += exact_recorded
    stats[(key, "files")] += 1
    if key == "other" and not exact_recorded and rec:
        odd.append(p.name)
print(dict(stats))
print("non-AP-H09 files whose executor section does not hash to the recorded SHA:", odd[:10], len(odd))
```

</details>

<details><summary><code>r2_sections.py</code></summary>

```python
"""R2 support (2): planner sections of package prompt files and package diff files vs DB records. Read-only."""
import collections
import hashlib
import json
import sqlite3
from pathlib import Path

REPO = Path(r"D:\projects\Ai\Hivo Lab")
H = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
con = sqlite3.connect(f"file:{REPO / 'results/adaptive_prompting/exp7.db'}?mode=ro", uri=True)
cells = {}
for rid, pj in con.execute("select run_id, payload_json from runs where experiment='adaptive_prompting_study1'"):
    for c in json.loads(pj)["cases"]:
        seed = (c.get("extra") or {}).get("seed")
        cells[(rid, c["case_id"], c["strategy"], seed if seed is not None else c["trial"])] = c
PI, GEN, EX = "=== PLANNER INPUT ===\n", "=== GENERATED PROMPT (PLANNER VISIBLE OUTPUT) ===\n", "=== DELIVERED EXECUTOR INPUT ===\n"
st = collections.Counter()
for p in sorted((REPO / "results/adaptive_prompting/package/prompts").glob("*.txt")):
    rid, case, arm, t = p.stem.split("__")
    c = cells[(rid, case, arm, int(t[1:]))]
    ho = c["extra"].get("handoff_audit") or {}
    raw = p.read_text(encoding="utf-8")
    tag = "AP-H09" if case == "AP-H09" else "other"
    if PI in raw and ho.get("planner_input"):
        sec = raw.split(PI, 1)[1].split("\n=== ", 1)[0]
        st[(tag, "planner_input_section_exact")] += sec.rstrip("\n") == ho["planner_input"].rstrip("\n")
        st[(tag, "planner_input_files")] += 1
    if GEN in raw and ho.get("planner_visible_output"):
        sec = raw.split(GEN, 1)[1].split("\n=== ", 1)[0]
        st[(tag, "generated_section_exact")] += sec.rstrip("\n") == ho["planner_visible_output"].rstrip("\n")
        st[(tag, "generated_files")] += 1
    if EX in raw and not (ho.get("executor_user_input") or ""):
        st[(tag, "exec_section_present_but_nothing_delivered")] += 1
        st[(tag, "  ...section_equals_raw_task")] += 0
# diffs
dmiss = collections.Counter()
for p in sorted((REPO / "results/adaptive_prompting/package/diffs").glob("*.diff")):
    rid, case, arm, t = p.stem.split("__")
    c = cells[(rid, case, arm, int(t[1:]))]
    wd = (c["extra"].get("workspace_diff") or {}).get("diffs") or {}
    raw = p.read_text(encoding="utf-8")
    tag = "AP-H09" if case == "AP-H09" else "other"
    dmiss[(tag, "files")] += 1
    dmiss[(tag, "all_stored_file_diffs_verbatim_inside")] += all(d in raw for d in wd.values())
    dmiss[(tag, "cells_with_no_stored_diff")] += not wd
print(dict(st))
print(dict(dmiss))
```

</details>

<details><summary><code>r_supplementary.py</code></summary>

```python
"""Closure-round supplementary checks (auditor-written; read-only)."""
import collections
import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

REPO = Path(r"D:\projects\Ai\Hivo Lab")
H = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()

print("## C1 exp7.db unchanged by the probe")
con = sqlite3.connect(f"file:{REPO / 'results/adaptive_prompting/exp7.db'}?mode=ro", uri=True)
print("   runs", con.execute("select count(*) from runs").fetchone()[0], "checkpoints", con.execute("select count(*) from case_checkpoints").fetchone()[0],
      "| run ids like probe/replay/isolation:", [r[0] for r in con.execute("select run_id from runs where run_id like '%probe%' or run_id like '%replay%' or run_id like '%isolation%'")])

print("\n## C2 protocol: only D2/L3 added since the audited version; line endings")
b = (REPO / "EXPERIMENT_7_PROTOCOL.md").read_bytes()
kept = [l for l in b.split(b"\r\n") if not (l.startswith(b"- **Deviation D2") or l.startswith(b"- **Known limitation L3"))]
cand = b"\r\n".join(kept).rstrip(b"\r\n")
print("   CRLF", b.count(b"\r\n"), "bare LF", b.count(b"\n") - b.count(b"\r\n"), "| sha256 without D2/L3:", hashlib.sha256(cand).hexdigest(), len(cand),
      "| audited: 3b88d25873a2ae52e891aeb246e1867003f59295648946d82fee32e9d2d1dab9 19527")
head = subprocess.run(["git", "-C", str(REPO), "show", "HEAD:TODO.md"], capture_output=True).stdout
cur = (REPO / "TODO.md").read_bytes()
print("   TODO.md HEAD size with CRLF:", len(head) + head.count(b"\n"), "| current:", len(cur), "| current starts with HEAD text:",
      cur.replace(b"\r\n", b"\n").startswith(head.rstrip(b"\n")), "| lines added vs HEAD:", cur.count(b"\r\n") - head.count(b"\n"))

print("\n## C3 package prompt files for cells with no delivered executor input (N1)")
cells = {}
for rid, pj in con.execute("select run_id, payload_json from runs where experiment='adaptive_prompting_study1'"):
    for c in json.loads(pj)["cases"]:
        seed = (c.get("extra") or {}).get("seed")
        cells[(rid, c["case_id"], c["strategy"], seed if seed is not None else c["trial"])] = c
EX = "=== DELIVERED EXECUTOR INPUT ===\n"
cat = collections.Counter()
for p in sorted((REPO / "results/adaptive_prompting/package/prompts").glob("*.txt")):
    rid, case, arm, t = p.stem.split("__")
    c = cells[(rid, case, arm, int(t[1:]))]
    ho = c["extra"].get("handoff_audit") or {}
    if ho.get("executor_user_input"):
        continue
    sec = p.read_text(encoding="utf-8").split(EX, 1)[1]
    em = c["extra"].get("executor_metrics") or {}
    kind = ("frontier_unavailable" if c["task_success"] is None else
            "planner_timeout" if (c["extra"].get("planner_metrics") or {}).get("timed_out") else
            "E_rejected_at_admission" if arm == "arm_e_strict_org" else "other")
    cat[(kind, "recorded_sha_is_empty_string", ho.get("executor_user_sha256") == H(""), "executor_ran", bool(em.get("ran")), "section_nonempty", bool(sec.strip()))] += 1
for k, v in sorted(cat.items()):
    print("  ", k, v)
print("   total:", sum(cat.values()))

print("\n## C4 isolation-probe artifacts")
d = REPO / "results/adaptive_prompting/raw/isolation_probe"
pr = json.loads((d / "probe_results.json").read_text(encoding="utf-8"))
print("   probe_results:", len(pr), "sessions;", sum(1 for r in pr if r["task_success"]), "passed; subagents", sum(r["subagents"] or 0 for r in pr),
      "; seconds total", round(sum(r["seconds"] for r in pr), 1), "; cells", [(r["case_id"], r["arm"]) for r in pr])
ss = json.loads((d / "scan_summary.json").read_text(encoding="utf-8"))
print("   first-pass scan: sessions", len(ss), "commands", sum(s["commands"] for s in ss), "outputs", sum(s["outputs"] for s in ss), "flags", sum(s["flag_count"] for s in ss))
print("   cwds all under sandbox root:", all(all(w.lower().startswith(r"d:\projects\ai\_hivo_exp7_sandbox".lower()) for w in s["cwds"]) for s in ss))
pat_counts = collections.Counter((s["session"].split("__")[0], f[1]) for s in ss for f in s["flags"])
print("   flags by session/pattern:", dict(pat_counts))
string_pats = [r"Hivo Lab", r"hivo_lab", r"cases\.py", r"test_hidden", r"gold_files", r"EXPERIMENT_7", r"harrtest", r"SKILL\.md"]
print("   first-pass flags for checkout/fixture/hidden-test/skill strings:", sum(1 for s in ss for f in s["flags"] if f[1] in string_pats))
psr = json.loads((d / "precise_scan_result.json").read_text(encoding="utf-8"))
print("   precise result:", psr["precise_rescan"], "| note:", psr["note"])
print("   precise-rescan script present in folder:", sorted(p.name for p in d.iterdir()))
```

</details>

