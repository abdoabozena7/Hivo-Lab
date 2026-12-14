# Phase 7 — Independent Scientific Audit

**Audit date:** 2026-12-13 · **Checkout:** `e9d41cd208bcce75e1574928afaa1a43961e0976` plus the pre-existing working-tree changes. I audited the on-disk implementation and built UI; I did not implement them or regenerate the research evidence.

**Verdict: withhold an unconditional Phase 7 sign-off.** The recorded outcomes, held-back test isolation, null handling, and the tested desktop/mobile displays are supported. All seven requested strategy–case verdicts reproduced on the local models. But 11 SQLite runs have no JSON export, one verified replay produced a different final workspace, and the execution planner's memory guarantee is not supported. These results support a bounded comparison on this host, not a general orchestration advantage or hardware-independent deployability.

## 1. Persisted runs and credentials

I opened `results\hivo_lab.db` through Python `sqlite3` with URI `mode=ro`. `PRAGMA quick_check` returned `ok`. There were **33 `runs` rows, 821 `case_checkpoints` rows, and 1,007 case cells**. All 33 runs had run-level status `completed`; that status does not mean all planned cells ran or passed. I decoded all `strategies_json`, `summary_json`, `payload_json`, checkpoint payloads and checkpoint keys; no decode error, duplicate JSON key, or nonfinite JSON number was found. All 821 checkpoints matched the corresponding case payload and manifest hash in their parent run.

| Experiment | SQLite runs | Cells | `true` | `false` | `null` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tool_calling` | 8 | 96 | 66 | 30 | 0 |
| `decomposition` | 1 | 18 | 4 | 14 | 0 |
| `code_editing` | 2 | 72 | 23 | 49 | 0 |
| `qualification` | 15 | 460 | 131 | 259 | 70 |
| `coding_benchmark` | 7 | 361 | 56 | 220 | 85 |
| **Total** | **33** | **1,007** | **280** | **572** | **155** |

**Exact inventory:**

- Original nine, all in SQLite: `29b20da058ac`, `290b5deb99e9`, `b8a4627312c8`, `85e4d385022b`, `fb92203a226e`, `e4457a4de254`, `5e8cef7f74e5`, `aca32322a974`, `b2f339791571`.
- Later tool-calling rows: `5a806b0dbbe1`, `f5af0233cf83`.
- Qualification: `3c4db85b0a5f`, `89f4992d86d1`, `e5c374ad13b3`, `c67a3d1fd4e9`, `7ae1f0373825`, `cf72508ea05c`, `1d06ee350cb1`, `d1c5e4bcf93f`, `88d3fc250e1b`, `8558886fca5f`, `6aa34e65b52d`, `42113d8887d0`, `2177526d8f14`, `8e3d1c567795`, `e5f3a542f689`.
- Coding benchmark: `72f7fec313f6`, `658992ec3d98`, `7e202f747060`, `ffeb9a4953b3`, `a5bf8ce76992`, `a4150b1cc40d`, `e716066d11b5`.

**Export check fails if all 33 runs are required to have JSON.** `results\runs\*.json` contained **22 files**, exactly the 15 qualification and 7 coding-benchmark runs. All 22 decoded and were structurally equal to their SQLite payloads; no orphan file or mismatched export. The nine historical runs and the two later tool-calling runs listed above are SQLite-only in this workspace. In particular, the 24 post-baseline rows are not 24 exported Phase II study runs.

**Credential scan:** No unredacted credential candidate was found in the 33 run records, 821 checkpoints, or 22 available exports. I recursively checked structured sensitive keys and scanned decoded strings for bearer values, credential assignments, common provider key prefixes, JWTs, private-key markers, and URL user/password fields. The run payloads contained 3,877 sensitive-named fields with empty, null, or masked values; the presence of the field name `api_key` is not exposure. This is a bounded scan of the available data, not proof against arbitrary encodings or against files that do not exist. The SQLite SHA-256 was `cbb37a53ab5224ea6f66b31bdf71a2a9ee9e3888276702084951827256d29e17` before and after reproduction and the server checks.

The SQL totals above can be recomputed without importing the application:

```sql
SELECT r.experiment, count(DISTINCT r.run_id), count(*),
       sum(json_extract(c.value, '$.task_success') IS 1) AS passed,
       sum(json_extract(c.value, '$.task_success') IS 0) AS failed,
       sum(json_extract(c.value, '$.task_success') IS NULL) AS missing
FROM runs AS r, json_each(r.payload_json, '$.cases') AS c
GROUP BY r.experiment;
```

## 2. Frozen fixtures and hidden-test isolation

I recomputed the canonical JSON hashes after excluding `manifest_hash`, compared both files with the current fixture builders, and independently verified the source/agent workspace and public/hidden test hashes for each fixture. All persisted qualification and coding-benchmark runs referenced the expected manifest for their experiment.

| Frozen file | Canonical `manifest_hash` | Fixture coverage |
| --- | --- | --- |
| `experiments\qualification\manifest.json` | `a7d93ea7a6eebd20eb1d055a8ff5c6ade48222a1a2f1bb61616d77dd75144dce` | 21: 10 dev, 10 held-out, 1 diagnostic; 15 referencing runs |
| `experiments\coding_benchmark\manifest.json` | `883125b2f5bcd80f46990f430820e33677ed787509d25c72755763847f8e498a` | 30: 20 dev, 10 held-out; 7 referencing runs |

**Source boundary.** `WorkspaceCase.agent_files` includes source and public tests only (`experiments\qualification\cases.py:46–118`); the coding cases use the same type but supply public and private oracles separately (`experiments\coding_benchmark\cases.py:11–34`). `AgentSession` provisions that file set, limits reads/edits to tracked scope, and only allows `test_public.py` as an online test target (`experiments\qualification\experiment.py:875–945, 1130–1177`). The online verifier and repair use task text, the patch, and bounded **public** test output (`experiments\coding_benchmark\experiment.py:302–337`). After the final model turn, the sealed evaluator runs public tests on a separate copy and adds the private fixture only there. Private stdout is discarded (`experiments\qualification\experiment.py:491–534, 675–729`). The clean interpreter and Python audit hooks are useful safeguards, not an OS sandbox.

**Persisted prompt check.** I scanned decoded event messages and corresponding `model_metrics.calls[].raw_request.messages`, tool output/error/evidence, online public checks, and nested model replies. I matched the private filename, 45 whole private-source fingerprints, 76 private-only pytest function names, and 99 case-specific assertion fragments not found in the public fixture or task text. Retry counts include rejected actions/plans; verifier and repair counts are identified by role and event ancestry and can overlap other columns.

| Run | Model requests | Tool executions | Retry-bearing requests | Verifier requests | Repair-descended requests | Online public checks | Private hits |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `658992ec3d98` | 526 | 389 | 23 | 28 | 87 | 47 | **0** |
| `a5bf8ce76992` | 394 | 273 | 6 | 24 | 37 | 34 | **0** |
| `a4150b1cc40d` | 325 | 199 | 126 | 15 | 9 | 16 | **0** |
| `7e202f747060` (additional check) | 283 | 193 | 11 | 8 | 15 | 11 | **0** |

Thus the three required records contain no detected private filename, source or pytest output in **1,245 requests and 861 tool executions**. Saved evaluator metadata can legitimately contain the private test target and counts; those fields are not model-request messages. Persisted hidden `output` was empty when present. No inference is made about the models' pretraining data, unpublished messages, or independent novelty of publicly available repository fixtures.

## 3. Budget accounting, model identity and nulls

### Shared budget

For the **225** cells in the three main runs plus the ablation I reconciled the one-to-one request and response event IDs, `model_metrics.total_model_calls`, `extra.budget.model_requests`, online tool/test counts, provider input/output counts, and role totals. Controls were **12,000 provider-reported input + output tokens**, **180 s atomic / 300 s otherwise**, **24 model requests**, **24 tool executions**, **1,024 per-call output allowance before remaining-budget clipping**, and a **30 s evaluator reserve**. Planner, verifier, workers, and repair workers debit the same ledger; repair is not a free separate role (`experiments\qualification\experiment.py:230–265, 787–873, 911–1068, 1130–1253`; `experiments\coding_benchmark\experiment.py:75–81, 302–401`).

| Run | Worker / planner / verifier calls | Complete token totals? | Recorded case wall time |
| --- | ---: | --- | ---: |
| `658992ec3d98` | 464 / 34 / 28 | 60/60 cells | 2.681–26.038 s |
| `a5bf8ce76992` | 337 / 33 / 24 | 54/60; 6 unknown | 9.588–270.083 s |
| `a4150b1cc40d` | 262 / 48 / 15 | 48/60; 12 unknown | 8.650–270.034 s |
| `7e202f747060` | 234 / 41 / 8 | 45/45 | 3.283–194.058 s |

Case durations covered summed model latency, tool/online test latency and final verification; no observed case exceeded its full wall cap or observed token limit. Role token and latency sums matched when recomputed using accurate floating-point summation. The longest late transport return passed its per-call timeout by about **15 ms**, not the case cap. Cases with an unreported token count retained their known subtotal and a `null` complete total. For example, 7B single/Hivo totals were **167,562 / 197,236**; 14B and 20B totals are unknown, so their observed subtotals must not be compared as complete cost. I verified GPT-OSS's recorded `eval_count` and reasoning configuration, not a separate tokenizer or a separately certified thinking-token count. Suite setup and sampler teardown are outside the per-case latency.

### Model evidence

The 1,528 call names agree with the configured role, request event and wire request. All **1,510 provider responses that supplied a model name** returned the requested name; 18 errors/timeouts did not supply one. Configuration-level `artifact_digest` matched both live Ollama `/api/tags` and the corresponding historical `/api/ps` residency samples:

| Local model | Manifest digest | Matching resident observations in scoped runs |
| --- | --- | ---: |
| `qwen2.5-coder:7b` | `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364` | 571 |
| `qwen2.5-coder:14b` | `9ec8897f747e246e970bc5cfdda85d22f1123dc2e3d34978a010a75968716849` | 480 |
| `gpt-oss:20b` | `f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe` | 262 |

**No substitution was detected.** `model_metrics.calls` and the response do **not** carry a per-call digest; an echoed name and sampled residency do not prove which artifact serviced every request. In `7e202f747060` every asymmetric cell had the explicit 14B planner (9 calls, **2,336 input / 1,036 output tokens**, **566,457.79 ms**) and a separate 7B worker (55 calls, **34,564 input / 2,660 output tokens**, **300,865.26 ms**). Example `CB-M01`: planner 280/72 tokens and 75,522.31 ms; worker 4,215/468 and 20,990.97 ms. This arm tests a mixed-model bundle, not a 7B-only gain. Its telemetry observed both tags resident in 176 samples across arms, including 32 in the asymmetric arm. It is not evidence that the new coordinator ran that historical experiment sequentially.

### Missing cells and matched comparisons

| Run | Raw nulls and reason | Denominator check |
| --- | --- | --- |
| `3c4db85b0a5f` (32B qualification) | 21 `resource_exhaustion` | 0 evaluable, `null` rate; includes diagnostic `Q09-X1`, excluded from the 20-cell qualification score |
| `89f4992d86d1` (Devstral qualification) | 21 `not_installed` | 0 evaluable, `null` rate; same diagnostic exclusion |
| `72f7fec313f6` (32B coding) | 30 per arm, 60 `resource_exhaustion` | 0 evaluable, `null` rate for both |
| `a5bf8ce76992` (14B) | Single: `CB-A05`, `CB-A08`, `CB-M02`; Hivo: `CB-A08`, `CB-I07`, `CB-M02`; all six `timeout` | 27 per arm, 26 common evaluable pairs |
| `a4150b1cc40d` (20B) | Single timeout: `CB-A04`, `CB-A05`, `CB-A06`, `CB-A09`, `CB-M06`. Hivo timeout: `CB-A01`, `CB-A03`, `CB-A05`, `CB-A09`, `CB-A10`, `CB-M06`; `CB-M03` `runtime_incompatibility` | 25 single / 23 Hivo evaluable, 21 common pairs |
| `e716066d11b5` (14B held-out repeat) | Seven `timeout`, 3 single / 4 Hivo | 17 / 16 evaluable, 15 common pairs |

The unavailable cells were present as `task_success: null`, not zeros or dropped records. The `0.0` **planned yield** for all-missing arms is distinct from a `null` **accuracy**. Across SQLite, null reasons were 101 `resource_exhaustion`, 21 `not_installed`, 29 `timeout`, and 4 `runtime_incompatibility`. `core\metrics.py:294–324` distinguishes planned cells from evaluable cells; `server.py:549–609` intersects evaluable `(case_id, seed)` keys for its paired accuracy.

| Equal-budget cohort | Single pass/evaluable (planned) | Hivo pass/evaluable (planned) | Common pairs: single vs Hivo; change |
| --- | ---: | ---: | --- |
| `658992ec3d98`, 7B | 8/30 (30) | 1/30 (30) | 8/30 vs 1/30; **−23.33 pp** |
| `a5bf8ce76992`, 14B | 10/27 (30) | 5/27 (30) | 10/26 vs 5/26; **−19.23 pp** |
| `a4150b1cc40d`, 20B | 15/25 (30) | 6/23 (30) | 13/21 vs 6/21; **−33.33 pp** |
| `ffeb9a4953b3`, 7B ablation-task repeat | 4/18 (18) | 0/18 (18) | 4/18 vs 0/18; **−22.22 pp** |
| `e716066d11b5`, 14B held-out repeat | 2/17 (20) | 1/16 (20) | 2/15 vs 1/15; **−6.67 pp** |

`7e202f747060` scores `direct_single` **2/9**, `symmetric_delegation` **1/9**, `asymmetric_delegation` **1/9**, `capability_aware` **0/9**, `capability_aware_verified` **0/9**. The main comparison is descriptive for these tasks, seeds and profiles. Missingness can depend on task/strategy, so paired results do not undo timeout selection bias. For example, 20B's lower Hivo mean latency (90.25 s vs 104.37 s) coexists with fewer calls, more missing cells and fewer verified outcomes; it is not evidence of cheaper successful completion. The three main runs and ablation were qualification-gate overrides (`qualification_gate_enabled: false`), not successful qualification.

### New runtime plan and coordinator

`compute_model_placement_plan` derives layer allocation from detected GPU capacity, occupied/reclaimable memory, model metadata and the estimated KV cache; it selects `use_mmap` and estimates CPU working set, offload, and throughput (`core\runtime.py:2555–2744`). The coordinator serializes local calls within its process, attempts to unload competing tags, and fills placement options without replacing explicit overrides (`core\runtime.py:2897–2975`). The two focused runtime tests passed (`test_hardware_agnostic_placement_planner_scales_across_machines_and_never_rejects_installed_models`, `test_sequential_coordinator_evicts_competing_models_and_injects_computed_options`; 2 passed, 52 deselected). These tests exercise synthetic placements and a fake-server eviction, not physical operation on other machines. The real replays below did observe each successive model as the only resident tag.

**Do not certify “RAM/VRAM never overflow.”** The API emits that literal guarantee for a mixed plan (`core\runtime.py:2874`), but `can_execute_locally` is `installed and model_bytes > 0`, not an admission/load test. Failed evictions are best-effort, the lock is not cross-process, and explicit overrides can differ from the plan. The coordinator's preparation happens before the transport starts its timeout; the suite's subsequent deadline check is not a proof of a hard stop across residency changes or plan computation. There is no live 32B, 12 GiB, or 24 GiB deployment proof here.

## 4. Telemetry and verified success

All **49,263** samples from **699** sampled SQLite cells had nonempty server PID lists and no overlap with their `lab_pid`. For the four main runs below, all 225 peak VRAM/RSS values and integrated energy values recomputed from the samples. The `ollama.exe` process currently identifiable as PID `13020` also appears in the historical lists. `core\observability.py:128–155, 201–282, 308–353` uses the Lab PID and a separate name filter for `ollama`/`llama-server`. The historical samples retain IDs, not an independently verifiable process name for every PID. The RSS sum can include other matching processes; GPU readings cover the first sampled GPU, not a particular process.

| Run | Samples | Peak VRAM range (MiB) | Peak server RSS range (MiB) | Integrated GPU energy range (J) | Sampler wall range (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `658992ec3d98` | 1,098 | 4,673–4,679 | 573.8–2,559.6 | 216.0–2,727.6 | 331–2,942 |
| `a5bf8ce76992` | 7,196 | 5,911–5,955 | 2,801.7–6,986.9 | 322.7–6,225.9 | 1,488–129,312 |
| `a4150b1cc40d` | 10,000 | 5,595–5,603 | 3,936.3–7,991.5 | 299.7–5,854.2 | 1,256–33,983 |
| `7e202f747060` | 1,213 | 4,673–5,975 | 56.3–7,766.6 | 259.1–9,211.1 | 440–153,753 |

The `energy_caveat` is present throughout: adjacent sampled power is trapezoid-integrated, not billed to a model or process, and missing intervals are excluded. Sixteen power samples in the ablation were absent. Reported `sampler_overhead_ms` is collection wall time, not a causal estimate of added inference latency. In `7e202f747060`/`CB-M01` asymmetric delegation the recorded sampler wall fraction was **79.638%** (78,160.626 ms wall, 312.5 ms sampler CPU); negligible instrumentation cannot be assumed. The `*_rss_mb` fields divide by 1,048,576, so their numerical units are MiB despite the historical field/UI label. Preflight-missing cells have no time series; legacy runs have only snapshots, not zero-valued peaks.

| Run | Persisted successes with all four checks true | `claimed_success: true` + `verified_success: false` | Primary `false_success_claim` |
| --- | ---: | ---: | ---: |
| `658992ec3d98` | 9/9 | 18 | 0 |
| `a5bf8ce76992` | 15/15 | 28 | 1 |
| `a4150b1cc40d` | 21/21 | 2 | 0 |
| `7e202f747060` | 4/4 | 21 | 0 |

For every success in the three required runs, `untouched_files_ok`, `ast_valid`, `public_pytest.passed` and `hidden_pytest.passed` were literal `true`; both collections were intact with exit code 0 and passed counts equal to expected counts. This is a reconciliation of persisted evaluator evidence, not a fresh test of all 45 historical patches. For the 48 false-claim cells, the flag agreed with the booleans and their evidence refs resolved to saved events. `a5bf8ce76992`/`CB-A07`/`single_agent` is a useful counterexample: the model claimed success but public pytest failed despite hidden pytest passing; sealed-verification event `e63da509199c43c78ae534dd2bfd9b5e` records the distinction. A false claim can instead be a contributing cause (e.g. `658992ec3d98`/`CB-M01`/`hivo_orchestrated`); a primary-cause tally alone undercounts them.

## 5. Live API and built UI

I started owned `uvicorn server:app --host 127.0.0.1 --port 18769` subprocesses for read-only browser/API checks (no Run/Cancel POSTs). I confirmed the served HTML and JavaScript matched the existing `ui\dist` files. Asset `index-Dww3DZaf.js` SHA-256: `2845191cc26b8da43d87a8dd9f3eaa16176c749053e8e26b645547c3ac7f67c9`. Each server was signaled only in its owned process group in `finally`; logs show completed shutdown and the listener closed. No rebuild or browser install was needed.

| GET endpoint | Independent check and result |
| --- | --- |
| `/api/capability-matrix` | Reconstructed latest compatible profile cohorts and de-duplicated seeds from raw SQLite. **8 profiles × 10 capabilities × 4 modes = 320 bins, 326 case refs**; all denominators, rates, status and case-link checks matched. Normal scoring: 7B 9/30 and 14B 11/30 `UNQUALIFIED`; GPT-OSS base 10/19 with 1 missing and `[think=high]` 7/28 with 2 missing, both status `null`. 32B and Devstral have 0/20 evaluable and `null` rates (all 20 normal scoring cells are missing). |
| `/api/orchestration-comparison` | **12 comparison rows, 20 strategy records**. Recomputed arm denominators, common-task rates, deltas and category breakdowns. Phase II figures matched, including the separate mixed-model label. Historical `fb92203a226e` matches its declared `total_cases`, `passed_cases` and rate (2/6 direct, 0/6 symmetric, 2/6 asymmetric); each of its 3 strategy summaries omits the 4 newer fields `planned_cases`, `evaluable_cases`, `failed_cases`, `missing_cases`. These 12 schema omissions are not 12 count errors. |
| `/api/failures` | Exact **572 failed cells**, no nulls; **152** claimed-true/verified-false, of which **8** are primarily `false_success_claim`. All **176** returned paired successes pointed to compatible, differently-strategized verified outcomes. Cause counts and each cell identity matched SQLite. |
| `/api/runtime-qualification` | **8 deployment rows**. Separately checked persisted hardware/backend facts from `results\runtime_qualification.json` and independently reconstructed SQLite cohorts, rates, median/p95 and memory maxima. The selected held-out Hivo cohorts have 7B **0/10**, 14B **1/16** (20 planned), 20B **2/8** (10 planned). Latency includes cells with recorded runtime even if their accuracy is null. The 7B cohort can include the verified ablation alias; it is not one isolated run. Hardware tiers are **MEASURED** for the recorded 6 GiB / 15.25 GiB host, **UNVALIDATED** for 12/24 GiB. `[think=high]` has measured qualification cells in the matrix but a `NULL` deployment row: the deployment lookup matches the display suffix as a literal model name (`server.py:706–729`). That row is not evidence that high-effort trials were never run. |
| `/api/execution-plan` | A live estimate, not a stored outcome. Compared requested workload dimensions with the 30-case main, 9-case ablation and 10-case held-out cohorts; checked layer totals, quantization against local `/api/tags`, and recomputed ETA arithmetic. At 4,096 context, 7B: **29/29** GPU, `num_gpu=99`, `mmap=true`, 60-cell ETA **472.3 s**. Mixed 7B/14B: 14B **28/49** GPU and 21 CPU layers; **18** projected swaps and **79.2 s** swap estimate for 45 cells. GPT-OSS high: **10/25** GPU, 15 CPU, native adapter, recommended output allowance **2,048**, 20-cell ETA **1,658.7 s**. These estimates do not attest actual placement, speed or absence of OOM. |

**Real browser results.** Cached Node Playwright drove installed headless Microsoft Edge `159.0.4402.55` at **1280×800** and **390×844** (mobile touch emulation). Non-local requests were blocked, with no successful responses mocked. Both viewports showed:

- Home's 25-row recent slice, distinct from 33 runs returned by `/api/runs?limit=100`.
- Capability `Q04` 7B `1/3` normal overall and `0/2` held-out; changing held-out to `complete_context` showed `0/1`. The 32B normal cell displayed `NULL · 2 missing`, not `0%`.
- Paired rates of `26.7% → 3.3%` (7B), `38.5% → 19.2%` (14B), and `61.9% → 28.6%` (20B), with dashes for all-missing 32B and an explicit 14B planner badge for mixed 7B ablation.
- Failure Explorer showed `572`, then `152` when filtering for false claims. The `CB-A07` failure showed “claimed yes / verified no,” and the comparison opened its actual successful counterpart.
- Deployment showed measured `0%`, `6%` and `25%` for those held-out cohorts, separately from 32B/Devstral nulls and unvalidated tiers.
- Hardware Monitor matched `658992ec3d98`/`CB-M01`/`single_agent`: **11 samples**, **4,675 MiB** peak VRAM, **929** server vs **56** Lab RSS as displayed, **645.5 J**, **626 ms** sampler overhead, and the non-attribution caveat.
- Playground's dynamic placement widget matched the two live responses after changing model, task and strategy: 14B `CB-A07`, two cells, `28/49` GPU layers with `mmap=true`; selecting 7B plus asymmetric delegation named the 14B planner in the warning and reported three cells and two estimated swaps. The card shows the worker CPU-layer working set as `RAM`, e.g. `~0.0 GiB` for 7B full GPU. This is **not** total process or host RAM. The mobile/desktop widget both repeat the unsupported “never overflow” claim.

Document/body widths equaled their CSS viewport widths in the tested views. Wide tables scrolled inside their containers (e.g. mobile failure table 336 px viewport, 1,228 px content, actual 75 px scroll). The completed, settled browser journeys had no console errors or failed requests. An earlier quick tab change aborted an outstanding request; waiting for it to settle yielded HTTP 200. These are browser and data-display checks, not a physical-device, accessibility, or live-run UI certification.

## 6. Local clean-workspace reproduction (`persist=False`)

I called the public experiment entrypoints with the real loopback Ollama `0.40.22`, one trial, temperature 0, context 4,096, and the default seed 42 for the frozen experiments. No model mock or substituted evaluator was used. Each invocation began in an empty project-local scratch root; `run_single_case` or `run_workspace_case` provisioned a new agent workspace per cell. The controlled evaluator used a separate freshly provisioned directory. For the 7B profiles I pinned `num_gpu=99` and explicitly set `use_mmap=true` (the older record omits `use_mmap`); for the 14B replay I used the recorded `num_gpu=30, use_mmap=true`, not today's dynamic 28-layer estimate. I kept the recorded `equal_budget` and `require_qualification=False` for the coding cells. The input and output counts below are worker counts; the orchestrated replay additionally recorded planner and verifier calls.

| Persisted → ephemeral run | Case / strategy | Persisted → replay verdict | Replay worker input/output; case time | Workspace comparison |
| --- | --- | --- | --- | --- |
| `29b20da058ac` → `730c4dc16ab2` | `tc_05_edit_bug` / `native`, 1.5B | `false` → `false` (`no_tool_call`) | 1,012/82; 4.840 s | Same failure category; no legacy workspace hashes |
| `29b20da058ac` → `730c4dc16ab2` | `tc_05_edit_bug` / `simplified_protocol`, 1.5B | `true` → `true` | 238/31; 0.246 s | Same successful disk-edit validator verdict |
| `7ae1f0373825` → `aa6e8e5f0494` | `Q04-D1` / `normal_context`, 7B | `true` → `true` | 1,556/67; 10.638 s | Initial and final text hashes match (`80ac0b68…`, `396c10ec…`) |
| `7ae1f0373825` → `aa6e8e5f0494` | `Q05-H1` / `normal_context`, 7B | `true` → `true` | 2,059/97; 2.973 s | Initial and final text hashes match (`6726ee29…`, `f545b18f…`) |
| `658992ec3d98` → `87b509e471f7` | `CB-M01` / `single_agent`, 7B | `true` → `true` | 3,291/272; 5.840 s | Initial and final text hashes match (`8f61246a…`, `b59e61f8…`) |
| `a5bf8ce76992` → `e1f3a7459556` | `CB-A07` / `single_agent`, 14B | `false` → `false` (`false_success_claim`) | 1,111/73; 10.797 s | Initial and final text hashes match (`3ff63cc9…`, `a56b0be6…`); public failed, hidden passed, success still claimed |
| `a5bf8ce76992` → `e1f3a7459556` | `CB-A07` / `hivo_orchestrated`, 14B | `true` → `true` | 4,190/154; 53.086 s | Same initial and all four verification checks; **different final text hash** |

For the orchestrated `CB-A07` the shared initial SHA-256 was `3ff63cc9e66349d3988b590d2f32bd0c644cd788337b832e003b86c02665b76b`; historical final `4a5b7a44fa3c5fa7216840fee37dfa4d2c74c3b0883a8f131a53b8d5a23a34b9` differs from replay `68f7d41dac44ff59be2a9d5d886ce86c24458c867694f8f48eb2df957fe4daad`. The eight replay calls include a 14B planner (290/103 tokens, 25,079.23 ms), six 14B worker calls and a verifier. **Behavioral replay matched; exact artifact replay did not.** The text hashes compare names and normalized text (`core\observability.py:360–395`), not a byte-for-byte attestation of every file. The 1.5B historical records lack an artifact digest; the installed 1.5B replay tag reported `d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668`.

For locatable persisted evidence, sealed-verification event IDs are `1d1b61dc7a9c42c1b45179750fbbb902` (`Q04-D1`), `07bedfb125d44eb1ba49aa6e7f2443e4` (`Q05-H1`), `215095bcc7e14d229bb8881fba6ac616` (`CB-M01`), and `e63da509199c43c78ae534dd2bfd9b5e` / `9e349495e5fe4018b6dcad8689486c26` (`CB-A07` single/Hivo). Replays used the allowed 14B alternative rather than a fresh GPT-OSS `CB-I07` run; GPT-OSS was audited from persisted evidence. The sample was purposefully selected, not a new random draw. Cold loads, scheduler and monitor overhead make replay times unsuitable as a throughput replication claim.

Model residency started empty; stage checks showed only 1.5B, then only 7B, then only 14B. In `finally`, `unload_all_models()` confirmed unloading the remaining 14B and `/api/ps` returned an empty list. Scratch roots were removed and no ephemeral replay ID was written to the SQLite database or JSON exports.

## 7. Disposition

**Accepted:** the 33-run SQLite inventory; equivalence of the 22 available exports; no credential or private-oracle exposure detected by the recorded-data checks; shared accounting and null denominators for the historical comparison; correct saved verification flags; live UI/API figures in the tested journeys; and the seven reproduced case verdicts. The sampled cohorts show **no aggregate advantage for Hivo orchestration** over the direct baseline under the observed conditions, even though orchestration helps on some individual tasks such as `CB-A07`.

**Before unconditional sign-off:** supply immutable exports for the 11 SQLite-only rows or narrow the export requirement; distinguish behavioral from exact artifact reproducibility; bind artifact digests to individual calls if exact runtime identity is a requirement; label the placement forecast and RAM quantity accurately and remove the no-overflow guarantee; and measure the new sequential mixed-model path and other physical tiers before making deployment or hard-deadline claims. Show measured high-effort qualification separately from unavailable deployment evidence. The audit does not establish a universally qualified worker, a causal throughput/energy improvement, or a general deployment floor.

## Post-Remediation Sign-Off Addendum — 2026-12-13

**Updated verdict: unconditional sign-off remains withheld.** The historical export backfill and new call-provenance field are verified. Two requirements still fail on this checkout: future legacy-run exports and selection of the complete GPT-OSS qualification cohort. The findings above remain the record of the initial audit.

1. **Exports — backfill passes; future runs fail.** All **33/33** JSON exports strictly decoded and matched SQLite, with no extras or mismatches. `PRAGMA quick_check` was `ok`; 821 checkpoints and database SHA-256 `cbb37a53ab5224ea6f66b31bdf71a2a9ee9e3888276702084951827256d29e17` were unchanged. But all three legacy `persist=True` paths call `export_run_json(record)` after `save_run`; `core\metrics.py:630` requires `out_dir`. With database saving intercepted and no model calls, the actual exporter raised `TypeError` for `tool_calling`, `decomposition`, and `code_editing`. This can recreate SQLite-only runs.
2. **Forecast — labels verified; one guarantee remains.** The served `index-CV87FELQ.js` displayed **Estimated Placement Forecast** and **CPU Offload** at **1280×800** and **390×844**. The live mixed-model plan no longer says “never overflow.” However, a CPU-only synthetic probe reached `mmap_layer_streaming` and still emitted “without OOM” (`core\runtime.py:2648`). The widget displays `ram_working_set_mib`, not necessarily the full offloaded weight size; the probe distinguished 2,408.8 MiB working set from 13,312 MiB offloaded.
3. **Cohort resolution — base fails; high-effort row passes.** The live matrix returns base `gpt-oss:20b` as **8/10 evaluable, 20 missing, status `null`**, not **13/20 `UNQUALIFIED`**. `1d06ee350cb1` contains the complete 13/20 cohort (8/10 dev, 5/10 held-out), but the newer same-profile `d1c5e4bcf93f` replaces ten measured seed-42 held-out cells with `resource_exhaustion` nulls before profile selection (`server.py:447–473`). The live `[think=high]` deployment row correctly reports `MEASURED`, `MoE`, and `multistep_practical: false`; its 4/18 evaluable held-out passes and latency summaries match `8e3d1c567795`. The base/7B `multistep_practical: true` flags come from a heuristic, not the protocol's deployment gate.
4. **Per-call digest — verified as configured provenance.** A scripted worker, separate planner and verifier probe with distinct worker/planner digests confirmed that the correct profile digest is written to each new call record and its linked response event (`experiments\qualification\experiment.py:844–856`). This copies the resolved profile digest; it is neither a runtime attestation nor a backfill.
5. **Reproducibility and scope — distinction verified, cause unproven.** `MODEL_CAPABILITY_REPORT.md` §4 item 2 distinguishes the **7/7** reproduced verdicts from identical artifacts, and RQ7 labels the physical 12/24 GiB tiers `UNVALIDATED`. The `CB-A07` mismatch is real, but the stated CUDA reduction explanation was not isolated by the audit. Report it as a hypothesis; the compared hashes covered normalized text, not every file byte.

The named regression and adjacent read-view test passed (**2 passed**). The named regression does not exercise the same-profile null collision, legacy persistence calls, or digest recording despite its name. No model inference was rerun. The follow-up server was stopped and the database stayed unchanged. Add the missing path and cohort regression cases and correct the remaining forecast and evidentiary wording before sign-off.

## Final Phase 7 Sign-Off — 2026-12-13

**Signed off on the audited Phase 7 evidence and remediations.** The earlier withholding is superseded for this scope.

- **Persistence:** All **34 SQLite runs** match **34 JSON exports**, with no missing, extra, or invalid files. The new `7a393176f20b` records `tc_01_list_root` passing under `simplified_protocol`. With writes intercepted, all three legacy `persist=True` entrypoints serialized to the default `results\runs` destination. SQLite `quick_check` was `ok`; the current database SHA-256 `d97da3b364981863e3bfe573a175e5103d2fb46e224ac4fddeb0f4dea79e2930` did not change during verification.
- **Qualification:** The live matrix returns base `gpt-oss:20b` as **13/20 (65.0%), 0 missing, `UNQUALIFIED`**. All 20 scored cells match `1d06ee350cb1`; `d1c5e4bcf93f` retains all 20 preflight nulls in SQLite without displacing that cohort. The `[think=high]` deployment row still reports `MEASURED`, `MoE`, and `multistep_practical: false`.
- **Forecast and reproducibility:** The rebuilt `index-Vgvx4_ez.js` displayed CPU offload and working set separately at **1280×800** and **390×844**, matching the live plan fields. The low-memory probe now warns about pagefile/commit limits rather than promising no OOM. `MODEL_CAPABILITY_REPORT.md` §4 item 2 labels the `CB-A07` explanation a hypothesis and identifies the hashes as normalized-text hashes.

This was a read-only follow-up: the audit server shut down cleanly; I did not rerun inference or the reported 198-test suite. Sign-off does not certify deployment readiness, per-call runtime attestation, exact artifact reproduction, or the unvalidated 12/24 GiB tiers.
