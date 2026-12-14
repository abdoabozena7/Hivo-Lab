# Experiment 6 — Gate 9 Independent Scientific Audit

**2026-12-13 · Agent H · Gate 9 signed off for the recorded seed-42 results and rebuilt UI. R1–R3 are closed (§9).**

At **seed 42**, the two baselines were 9/12, dynamic-low was 7/12, and the prespecified adaptive-high arm was 0/12. The archived data and frozen manifests are intact against the audit fingerprints, and the rebuilt UI distinguishes the primary arm from the exploratory arm and measured throughput from unknown swap costs. This sign-off does not cover the unrun replications, historical non-rewrite before the audit snapshot, or claims about untested mechanisms. Sections 1–8 preserve the earlier evidence and dispositions; §9 is current.

## 1. SQLite, historical preservation, and frozen manifests

I read `results\hivo_lab.db` through `sqlite3.connect("file:results/hivo_lab.db?mode=ro", uri=True)` with `PRAGMA query_only=ON` for inventory. `PRAGMA integrity_check` returned `ok`: 63,835 pages × 4,096 bytes = 261,468,160 bytes, no freelist pages, journal mode `delete`. Starting database SHA-256: `72c2c03452536b7102868d27babb9fe6cbdee9e8b0a96132db1c3253ac636ad6`.

| Inventory | Runs | Cells: pass / fail / null | Exact decoded JSON mirrors | Matching checkpoints |
|---|---:|---:|---:|---:|
| Pre-Experiment 6 | 34 | 281 / 572 / 155 | 34/34 | 821/821 |
| Planning Qualification | 3 | 11 / 116 / 1 | 3/3 | 128/128 |
| Organization Design (including Gate 1) | 8 | 53 / 102 / 1 | 8/8 | 156/156 |
| **Total** | **45** | **345 / 790 / 157** | **45/45** | **1,105/1,105** |

- The ordered inventory matched the 34 prior IDs in `INDEPENDENT_AUDIT_REPORT.md` §1 and its final Phase 7 entry, from `29b20da058ac` to `7a393176f20b`, then exactly these 11 new IDs: `eadd3872dbad` (32), `a7e918d732be` (32), `fe714ea29dbf` (64), `f87a3ea194f8` (24), `ab26df3448b7` (30), `631d6c49009a` (36), `68e98a1ec45c` (24), `23cd4cf47fa7` (12), `ff9593565051` (6), `bb387fb296a3` (18), `27c6b7540b0c` (6). These are **284**, not 368, new persisted cells. No missing, invalid, orphan, or mismatched exports. For all 45 rows, identifier, experiment, creation time, status, model, strategies and summary columns also matched the decoded payload. No checkpoint was updated after its run record’s timestamp.
- **Historical attestation is partial.** All 34 records and all 821 prior checkpoints agree with the available inventory, earlier aggregate counts and their current mirrors. The Phase 7 report and `results\exp6_protocol_investigation.json` both cite a pre-Exp6 whole-file checksum (`d97da3b364981863e3bfe573a175e5103d2fb46e224ac4fddeb0f4dea79e2930`), not a retained database or a per-run checksum set. Neither the database nor its exports are tracked in Git history. This comparison cannot prove every historical payload byte was never rewritten between then and now. Baseline for future checks: concatenating each prior `run_id` and binary SHA-256 of its exact SQLite `payload_json` UTF-8 bytes, in creation order, gives aggregate SHA-256 `6874157453337f1e512a379a1c49952aeb6aa5e4208eef003e597b3eaa6d30cf`.
- **Credential check:** 45 SQLite payloads, their 45 exports and 1,105 checkpoint payloads; 3,383,056 decoded string leaves and 13,800 credential-named fields across those copies. **0** unmasked structured fields and **0** regex candidates for bearer/basic auth, quoted credential assignments, common provider key prefixes, JWTs, private-key markers or URL userinfo. This is a bounded scan, not a claim about arbitrary encodings.

I recomputed `sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))` with `manifest_hash` removed. I compared each whole object with its live builder and independently checked source maps, public/held-back test bytes and collection, public workspace and gold hashes where applicable. Both Phase II manifest files are **byte-for-byte identical to the tracked blobs at `e9d41cd`**.

| Frozen manifest | Recomputed canonical SHA-256 | Live fixture checks | SQLite references |
|---|---|---:|---|
| `experiments\qualification\manifest.json` | `a7d93ea7a6eebd20eb1d055a8ff5c6ade48222a1a2f1bb61616d77dd75144dce` | 189/189, 21 fixtures | 15/15 run configs; 460/460 checkpoints |
| `experiments\coding_benchmark\manifest.json` | `883125b2f5bcd80f46990f430820e33677ed787509d25c72755763847f8e498a` | 270/270, 30 fixtures | 7/7 configs; 361/361 checkpoints |
| `experiments\organization_design\planning_manifest.json` | `895a94787cf0c44354f761757d0fb55c0bb68cc522d102ce7506e113cadbb0a6` | 80/80, 16 fixtures (6 dev, 10 held-out) | 3/3 configs; 128/128 cells and checkpoints |
| `experiments\organization_design\manifest.json` | `8dd786fdf99dd6e850afd70b650dd64058b7de6e880ed18c2c38d5917b7af3cc` | 162/162, 18 fixtures (6 dev, 12 held-out) | 8/8 configs; 156/156 cells and checkpoints |

Both Exp6 manifests’ four source pins (`cases.py`, `engine.py`, `experiment.py`, `schema.py`) also matched live source. Gate 1 references the organization manifest’s historical isolation pin, not a new Phase II manifest. The organization report’s `34d704a7…` is **not** the frozen hash referenced by any of these runs. The checks establish current identity, not an independently timestamped pre-score freeze.

Inventory query (the per-run checks decoded each payload independently in Python):

```sql
SELECT r.experiment, count(DISTINCT r.run_id) AS runs, count(*) AS cells,
       sum(json_extract(c.value, '$.task_success') IS 1) AS passed,
       sum(json_extract(c.value, '$.task_success') IS 0) AS failed,
       sum(json_extract(c.value, '$.task_success') IS NULL) AS missing
FROM runs AS r, json_each(r.payload_json, '$.cases') AS c
GROUP BY r.experiment;
```

## 2. Sealed evaluation and hidden-test non-leakage

Across the 11 new runs I scanned **723 `model_request` events**, **340 `tool_execution` events** including output/error/evidence, **126 handoff artifacts**, **1 restructuring record**, and **64/64 available `model_metrics.calls[].raw_request`** objects (also the 64 paired raw responses). In total, **723/723 calls** have request-event coverage; 659 deliberately lack a wire `raw_request` (`experiments\organization_design\engine.py:472–479`), so this is not a complete wire capture.

**0 finding** for the private test filename, the `gold_files` marker, 50 private-only function names, 104 normalized private-only assertions, or 24 private source fingerprints derived from the 18 organization fixtures plus six Gate 1 fixtures. Public source/test duplicates were excluded. Gold-equivalent text can result from solving a public task: a separate chronological scan found 34 distinct first occurrences of complete gold-equivalent file text in request/response/tool events. Twenty-eight first appeared in model output and six were traced to prior successful workspace edits by replaying logged anchors against public bytes. No unexplained initial gold-source injection was found. Of 156 sealed verification events, none retained private output, and none was followed by a model request in its cell. The sealed scorer can report private pass/collection metadata after scoring; that is not an online model input.

Source checks: `experiments\qualification\cases.py:46–118` separates `agent_files` from private fixtures; `experiments\organization_design\engine.py:543–607,665–697,847–869` renders public/scoped material, restricts online tests and filters handoffs; `experiments\qualification\experiment.py:491–534,675–729` provisions a separate evaluator and discards private stdout. The scan and source inspection do not attest provider-side bytes that were not stored or an OS-level sandbox.

## 3. Ledger, verification, and residency

I joined every call on `request_event_id` and every response on its `parent_event_id`, compared the per-cell request count, and independently summed `input_tokens + output_tokens`. For missing measurements I reconciled the v2 charged fallback (`reserved_input_tokens` and requested `max_tokens`), not a fabricated measured total. Time is a shared monotonic deadline, not an additive per-role allowance (`experiments\qualification\experiment.py:245–265`; `experiments\organization_design\engine.py:349–357,405–540`).

| Run | Cells / calls | Observed / charged tokens | Max observed online time | Scope |
|---|---:|---:|---:|---|
| `631d6c49009a` | 36 / 168 | 158,661 / 158,661 | 185.567 s | Equal-Budget A/B/C |
| `68e98a1ec45c` | 24 / 24 | 35,496 / 72,829 | 165.901 s | Equal-Budget D/E; 11 calls unmeasured |
| `23cd4cf47fa7` | 12 / 41 | 42,156 / 43,403 | 137.137 s | Equal-Budget E′; one call unmeasured |
| `ab26df3448b7` | 30 / 103 | 126,300 / 126,300 | 266.515 s | Equal-Budget dev |
| `ff9593565051` | 6 / 6 | 0 observed / 20,293 reserved | 161.698 s | Equal-Budget mixed; all six calls unmeasured |
| `f87a3ea194f8` | 24 / 131 | 126,400 observed; legacy total incomplete | 171.267 s for v2 cells | **Historical** 12,000 tokens, 150/270 s online + 30 s sealed |

The five requested organization Equal-Budget blocks above are **108/108 cells, 342/342 requests**, sharing 14,000 tokens, 300 s online + 30 s sealed and 24 model requests/24 tool actions per cell. All observed and charged counts matched, with no persisted token, request, tool or online-time overrun in those blocks (largest cell charge: 13,711; largest sealed evaluation in those blocks: 2.178 s). The five blocks include 73 designer calls (one redesign), 18 planner, 125 worker, 108 implementer and 18 reviewer calls. There were **no live investigator-role calls to certify** in those runs; the investigation micro-probe is separate from the E2E budget. The existing scripted adaptive test exercises an investigator on the same ledger as design, implementation and redesign; focused manifest/ledger tests passed **10/10**, with **59 schema + 64 organization tests collected**. Gate 1 is not a 14K/300 s run; its 12 historical-v1 cells have no v2 reservation field, and one historical verifier call has unmeasured usage. The 7B baseline separately used the 14K envelope; Practical used no token cap and 600 s online + 30 s sealed.

**Sealed pass check:** All 53 E2E cells with `task_success=true` had `untouched_files_ok`, `ast_valid`, `public_pytest.passed` and `hidden_pytest.passed` all `true`; all 53 additionally had `regions_ok=true`. By run: 25 primary A/B/C, 5 E′, 10 dev, 13 Gate 1. Planning adequacy is a separate outcome, not a sealed code pass. `631d6c49009a` / `OD-H04` / A is a useful negative control: all four named checks passed, but its protected edit region did not. B passed the full contract after three implementation stages and one review; conditional repair was skipped. This supports a task-specific **verified** rescue, not a failure of A’s public/hidden behavioral tests.

**Model identity and residency:** All 479 E2E GPT-OSS call records carried configured digest `f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe`, 8,192 context, `num_gpu=10`, mmap. All 116 E2E 7B calls carried `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364`, 4,096 context, `num_gpu=99`, mmap. The planning 14B tag matched `9ec8897f747e246e970bc5dda85d22f1123dc2e3d34978a010a75968716849`. These are configured provenance, not independent per-response attestation. On same-model 20B E2E cells, 460/473 loads were measured; 458 under 500 ms ranged 5.88–67.33 ms (median 10.97 ms). Two recorded cold loads were 531.34 ms (`ab26df3448b7`) and 13,234.54 ms (`f87a3ea194f8`). 7B measured 116/116, 5.32–16.74 ms (median 7.03 ms).

The Gate 1 residency micro-probe (`results\exp6_protocol_investigation.json`, investigation B) independently shows **18/18** warm calls with the same runner PID, the same 5.29 GiB `/api/ps` model allocation, **5.746–24.809 ms** loads (median **7.828 ms**), and **4/4** reloads in the context/offload positive controls (**16.888–17.498 s**). That probe used **4,096** context; it is not a blanket zero-reload claim. In `ff9593565051`, each cell warmed 7B, evicted it (before `["qwen2.5-coder:7b"]`, after `[]`; **2.173–3.281 s**), then attempted the 20B designer. All six exceeded its local planning window. All six `load_duration_ms` values are **null**; there are **no 7B worker calls and no 20B→7B return switches**. Wall time includes the attempt, but its load cost and a round-trip swap were not measured.

## 4. Independent statistical recomputation

Primary pairing used raw `task_success` joined on `(case_id, seed)`; I intersected non-null cells and separately bounded missing planned slots. **Every Exp6 run has exactly one seed, 42.** The protocol required 42/43 for Gate 1 and planning, and 42/43/44 for confirmatory E2E and practical/mixed comparisons (`ORGANIZATION_DESIGN_PROTOCOL.md:24,65,110–121`). A/B/C and D/E ran in separate schedules, so they were not counterbalanced across all five arms within each block. The tables describe the observed schedule, not all preregistered replicates.

### 4.1 Organization arms

`Direct` is one-node initial `direct` / admitted plans. Nodes are mean physically executed graph nodes over admitted cells, excluding the designer and skipped nodes. Latency includes failed/evaluable attempts. `null` tokens means at least one unmeasured call; observed partial totals and charged reservations are not interchangeable with measured totals.

| Arm / run | Pass / evaluable / planned | Direct | Nodes | Mean / median / p95 s | Total tokens |
|---|---:|---:|---:|---:|---:|
| A `single_agent_v2` · `631d6c49009a` | 9/12/12 | 12/12 (host) | 1.00 | 34.31 / 27.58 / 74.24 | 39,036 |
| B `fixed_hivo_v2` · same run | 9/12/12 | 0/12 | 2.58 | 102.17 / 80.72 / 183.40 | 84,374 |
| C `dynamic_org_low` · same run | 7/12/12 | 8/8; **8/12 planned** | 1.00 | 40.94 / 37.44 / 65.22 | 35,251 |
| D `dynamic_org_high` · `68e98a1ec45c` | 0/12/12 | null (0 admitted) | null | 143.50 / 151.23 / 158.79 | null (13,636 observed; 37,362 charged) |
| E `adaptive_org` high · same run | 0/12/12 | null (0 admitted) | null | 140.38 / 138.30 / 151.53 | null (21,860 observed; 35,467 charged) |
| E′ `adaptive_org` low · `23cd4cf47fa7` | 5/12/12 | 9/9; 9/12 planned | 1.00 | 58.84 / 52.19 / 133.16 | null (42,156 observed; 43,403 charged) |
| D Practical · `27c6b7540b0c` | 0/6/6 | null | null | 141.52 / 141.07 / 151.06 | 16,437 |
| Mixed · `ff9593565051` | 0/6/6 | null | null | 160.77 / 161.00 / 162.47 | null |
| 7B A/B/C · `bb387fb296a3` | 0/6/6 each | 6/6, 0/6, 6/6 | 1.00 each | mean 13.25 / 11.44 / 9.02 respectively | 46,657 / 22,709 / 17,458 |
| Dev A/B/C/D/E · `ab26df3448b7` | 5/3/2/0/0 of six each | 6/6, 0/6, 1/2, null, null | 1.00, 2.83, 1.50, null, null | mean 35.14 / 133.27 / 37.06 / 137.83 / 137.19 | 20,862 / 56,252 / 16,238 / 16,474 / 16,474 |

Verified passes/min over all observed attempts: A **1.312**, B **0.440**, C **0.855**, E′ **0.425**, D/E **0**. B/A is 2.98× latency and 2.16× tokens. C/B is 58.22% fewer tokens and 2.50× speed on **all 12**, including four C cases that never executed a worker. On the actual **eight common direct-admitted cases**, all three passed 7/8 and A/B/C consumed **18,623 / 33,056 / 29,115** tokens at **21.96 / 71.20 / 44.96 s**. Thus on that subset C saved about **11.92% tokens and 36.86% time** versus B but cost more than A.

| Stratum (two tasks each) | A | B | C | E′ | D and E |
|---|---:|---:|---:|---:|---:|
| Atomic H01/H02 | 2 | 2 | 2 | 1 | 0 |
| Multi-file H03/H04 | 0 | 1 | 0 | 0 | 0 |
| Ambiguous debugging H05/H06 | 2 | 2 | 2 | 2 | 0 |
| Public-green H07/H08 | 2 | 2 | 2 | 1 | 0 |
| Interface H09/H10 | 2 | 1 | 0 | 0 | 0 |
| Regression-sensitive H11/H12 | 1 | 1 | 1 | 1 | 0 |

Pair table direction is **treatment minus comparator**; transitions are comparator→treatment `P/P, P/F, F/P, F/F`. `Hxx` abbreviates `OD-Hxx`. A-pass set = H01,H02,H05,H06,H07,H08,H09,H10,H11; B-pass set replaces H10 with H04; C-pass set = H01,H02,H05,H06,H07,H08,H11.

| Contrast | Matched | Δ pp | Transitions | Rescues | Regressions |
|---|---:|---:|---|---|---|
| B − A | 12/12 | 0.00 | 8/1/1/2 | H04 | H10 |
| C − A | 12/12 | −16.67 | 7/2/0/3 | — | H09,H10 |
| C − B | 12/12 | −16.67 | 7/2/0/3 | — | H04,H09 |
| D or E − A | 12/12 each | −75.00 | 0/9/0/3 | — | A-pass set |
| D or E − B | 12/12 each | −75.00 | 0/9/0/3 | — | B-pass set |
| E′ − A | 12/12 | −33.33 | 5/4/0/3 | — | H02,H07,H09,H10 |
| E′ − B | 12/12 | −33.33 | 5/4/0/3 | — | H02,H04,H07,H09 |
| D − C | 12/12 | −58.33 | 0/7/0/5 | — | C-pass set |
| E − D | 12/12 | 0.00 | 0/0/0/12 | — | — |
| E′ − E | 12/12 | +41.67 | 0/0/5/7 | H01,H05,H06,H08,H11 | — |
| E′ − C | 12/12 | −16.67 | 5/2/0/5 | — | H02,H07 |
| Mixed − D (frozen six) | 6/6 | 0.00 | 0/0/0/6 | — | — |
| Mixed − A or B (same six) | 6/6 each | −83.33 | 0/5/0/1 | — | H01,H05,H07,H09,H11 |

On dev, B/C/D/E minus A were −33.33/−50.00/−83.33/−83.33 pp (each 6/6), no rescues. B lost D03/D04, C also lost D01, and D/E lost every A pass (D01–D05). The 7B pair contrasts were all 0 pp (six joint failures), not evidence of equivalence. On confirmatory C, H03/H04/H09 failed admission with unsupported `required_fields`; H10 failed access/test-write scope checks, **not** a handoff JSON defect. Dev C passed D02 with `impl_and_review` (two nodes) and D05 with **one-node `direct`**, not two multi-node successes. A’s +50 pp versus B is for the **H09/H10 stratum**, not H10 alone (one discordant cell). A∪B passed 10/12; selecting a winner with hindsight is not an evaluated router.

### 4.2 Gate 1 and Planning Qualification

**Gate 1 (`f87a3ea194f8`).** Direct control: 4/6→4/6, same outcomes. Fixed: 1/5 evaluable→4/6 overall, but **1/5→3/5 on the same five pairs** (+40 pp, transitions 0/1/3/1). Planned yield rises 1/6→4/6 (+50 pp); missingness bounds on the six planned pairs are **+33.33 to +50 pp**. Rescues `CB-A07`, `CB-I01`, `CB-I05`; regression `CB-M07`; `CB-M01` was historical `runtime_incompatibility` and corrected pass, **not** a matched rescue. Across all roles the rejection count was 9→1; for planner/verifier alone it was **8→0** (the other historical rejection was a worker and the corrected rejection was an implementer). Final-only rejections occurred on five historical cells and none corrected. The legacy paths are newly run for this panel via `PinnedTransport`, not the original Phase II records (`experiments\organization_design\experiment.py:640–676`).

The raw investigation JSON is a separate probe (`investigation_a.runs` n=179, `investigation_b.steps` n=23, `investigation_c.runs` n=156). A’s core schema-valid outcomes for V1–V5 were **3/15, 5/15, 9/15, 9/15, 15/15**; V2 had three HTTP 500s and seven empty objects, V3 two transport errors, and V4 four undeclared tool outputs. Expanded V1/V5 were **15/41 vs 41/41**, with 16/41 vs 0/41 flagged undeclared tools and three vs zero HTTP 500 responses. V3’s core medians were 24.34 s, **2,292 input** and **290 output** tokens; the report’s “2.3k” is not the total. Investigation C’s 7B C1→C2 outcome was **17/21→18/21**, including `CB-I02` first-edit recovery. 14B was **20/21→20/21** within budget (first-edit 20→19), 20B **3/3→3/3** (first-edit 2→3). C changes both rendering and excerpt length; the **12/12** unique-anchor repair result is an offline simulation of selected misses, not 12 executed recoveries. The temperature probe was **1/5 (T=0) vs 2/5 (T=1)** usable at 3,072 generation cap, with three planners and two reviewers per condition, not two successful planners out of five planners or a demonstrated general cure.

**Planning** counts below are `syntax / executable / semantic` over planned cells; over-orchestration is reported only over scorable plans. A single GPT-OSS matched-low timeout at `PQ-H01` yields 2/15 evaluable (2/16 planned) overall, 1/9 evaluable (1/10 planned) on held-out.

| Run / strategy | Overall `/16` | Held-out `/10` | Over-orchestration overall; held-out | Mean s |
|---|---:|---:|---:|---:|
| 7B `eadd3872dbad` matched low | 13/13/3 | 8/8/2 | 0/13; 0/8 | 3.624 |
| 7B extended low | 16/14/3 | 10/9/2 | 0/16; 0/10 | 3.624 |
| 14B `a7e918d732be` matched low | 2/2/0 | 1/1/0 | 0/2; 0/1 | 38.616 |
| 14B extended low | 16/12/0 | 10/8/0 | 8/16; 6/10 | 63.556 |
| 20B `fe714ea29dbf` matched low | 3/2/2 | 1/1/1 | 0/3; 0/1 | 27.495 |
| 20B matched high | 0/0/0 | 0/0/0 | null; null | 21.472 |
| 20B extended low | 15/10/3 | 9/7/2 | 4/15; 3/9 | 29.566 |
| 20B extended high | 0/0/0 | 0/0/0 | null; null | 176.434 |

Matched requests reserved **1,733–1,890** input tokens, used **1,078–1,242 measured** where available, and actually set generation to **158–315**, not the report’s approximate 250–600. Extended-high used **51,551 measured tokens** and 8.22× time vs matched-high with zero valid plans. None of the four matched profiles qualified; extended rows are **not eligible** for the qualification label (`planning_qualified=null` in the API), rather than four further formal failures.

### 4.3 Prespecified hypothesis verdicts

| Hypothesis (protocol §1) | Verdict on observed seed 42, not the missing replications |
|---|---|
| **H1** E outperforms both A and B | **Not supported; negative in both contrasts.** Joint and pairwise coverage 12/12 observed, 6 strata. E−A and E−B each −75 pp with full observed-schedule bounds [−75, −75]. Stratified task bootstrap (10,000 resamples, seed 20261212, 97.5% intervals): **[−83.33, −66.67]** and **[−100, −50]** pp. These are not intervals for the absent seeds. |
| **H2** Corrected fixed reduces evidenced harness failures | **Supported on the Gate 1 panel for the v2 bundle**: 5/6→0/6 cells with final-only rejections, direct control unchanged in verdict, and +40 pp matched verified success. This does not isolate the contribution of source text from the new role transport, decoding, execution and edit handling. |
| **H3** Matched high improves held-out semantic adequacy | **Not supported.** High 0/10 versus low 1/10 planned; 0/9 versus 1/9 matched evaluable (−11.11 pp; full observed bounds [−20, −10]). |
| **H4** Extended headroom improves high adequacy | **Not supported.** High 0/10→0/10 held-out; 0 pp. Longer responses/time did not produce a valid plan. |
| **H5** Matched high restrains coordination and solves non-direct plans | **Failed both floors**: 0/2 planned direct-gold versus ≥80%; 0/8 adequate non-direct versus ≥70%. Invalid/unadmitted plans must not be dropped from these denominators. |
| **H6** D beats C | **Not supported.** −58.33 pp over 12; 12/12 D plans not admitted, zero workers, 12/12 attempted calls to designer. C spent 17,137/35,251 tokens (48.6%) on design, ~63.3% of wall time in designer calls; D used ~98.2% wall time in design calls. |
| **H7** Mixed noninferior to D and >10% throughput better | **Conjunctive claim fails.** At 0/6 vs 0/6 the observed paired Δ, bounds and degenerate bootstrap interval are all 0 pp; that is not useful evidence of worker equivalence. Both throughputs are 0 successes/min, so `mixed − 1.10 × D` is zero, not positive. Mean time is **160.77 s vs 142.66 s** on the same six tasks. No 7B worker received a plan. |
| **H8** E beats D | **Not supported; not an exercised live recovery comparison.** 0/12 versus 0/12 at high, no initial admissions or revisions. E′ is exploratory: +41.67 pp versus E, −16.67 pp versus C, and no recovery execution. `23cd4cf47fa7` / `OD-H09` triggered `public_test_failed`; the redesign used **2,782 tokens and 70.211 s** (`request_event_id` `16f65c7b40834a27b6c5b5790e422a2a`) and was **`not_admitted`**, `new_org=null`, no carried nodes, no revision execution. Public and hidden checks failed on the initial execution’s output. There were zero executed revisions, rescues or measurable harmful revisions in that sample. |

The 20B high guardrail finding is real but narrower than “deterministic reasoning loops caused every zero.” In `68e98a1ec45c`, D had **5 cap stops + 7 local planning timeouts** and E **8 cap stops + 4 timeouts**, all without final content; Practical had six cap stops. Planning’s 32 high calls hit length. The v2 rows omit `thinking_content` and `reasoning_tokens` are unavailable there; these records cannot prove repetition dynamics or an exclusive cause. Phase II’s 20B `a4150b1cc40d` really was **15/25 vs 6/23**, **13/21 vs 6/21** on common evaluable pairs. Fifteen of 17 evaluable fixed failures had zero worker calls and a protocol rejection; only ten of those 15 record a native `repo_browser.*` call. That supports a historically important protocol failure mode, not proof that absence of source alone primarily caused the entire old gap.

For secondary diagnostics, nominal 95% unstratified task-cluster bootstrap intervals (10,000 resamples, seed 20261212) were **[+50, +100] pp** for H2’s reduction in final-only failure incidence and **[−40, +100] pp** for its five-pair verified-pass contrast; **[−33.33, 0]** for H3, **[0, 0]** for H4, **[−83.33, −33.33]** for H6, and **[0, 0]** for H8. The degenerate intervals reflect identical observed outcomes, not equivalence claims or uncertainty about unrun seeds.

## 5. Live API and built React at desktop and mobile

I started an owned `uvicorn server:app --host 127.0.0.1 --port 18771`, waited for HTTP 200, and compared served `/`, `index-B3ZmIAir.js` and `index-CDuHeneu.css` to the exact `ui\dist` bytes. `/api/organization-design` returned HTTP 200 (1,336,120 bytes): **8** planning rows, **16** organization comparisons, **2** isolation comparisons, **24** task groups / **156** task arms. **672** independent field assertions against SQLite passed, including verdicts and stored per-task trace object equality, planned/evaluable/cost counts, direct denominators and the matched deltas/transitions checked. The endpoint’s mixed `vs_high` comparison correctly returns 6/6, 0 pp, and strict swap overhead `null`. This does not validate UI selection or causal language.

Headless **Microsoft Edge `159.0.4402.55`** via Playwright `1.63.0`, desktop **1280×800** and touch/mobile **390×844**, on the served production build with no API interception. I activated all **9 tabs at both sizes**: Home, Playground & Trace, Strategy Compare (populated via recorded run), Capability Matrix, Model vs Hivo, Hardware Monitor, Failure Explorer, Deployment & Hardware, and Org Design (Exp 6). The final journey awaited live fetches: observed endpoints returned 200, with **0 failed requests and 0 page/console errors**. Document and body `clientWidth == scrollWidth` and `scrollX == 0` across all 18 tab visits and inspected subviews. The Arm table intentionally scrolls inside its own container (desktop 1,202/1,326 px client/content; mobile 336/1,326 px); that is not root overflow.

- The Arm table rendered A/B/C/D/E and the supplementary rows; 8 Planning Qualification rows rendered as desktop rows and mobile cards, and both Gate 1 isolation records opened. Graphs were side-by-side on desktop and stacked on mobile. `OD-H04` showed Fixed pass, Dynamic-low fail/rejected, and I selected Fixed’s conditional repair node to inspect role, scopes and handoffs. `OD-H01` showed two passes and Dynamic’s one-node fast-path badge; its separate designer visualization is not a second execution node. The inspector switched to worker `a`. `OD-H09` low-effort adaptive showed the trigger, rejected revision, no new graph/no preserved nodes, and the raw Playground trace was reachable. Both owned server processes were closed in `finally`; the final verified Uvicorn shutdown returned 0.
- **Mislabeling verified on both viewports.** The headline “Adaptive (E) Δ vs Single (A)” renders **−33.3 pp** from E′, not the preregistered E’s **−75.0 pp**. Both rows read `E adaptive_org` without their effort treatment. `OrganizationDesignView.tsx:295–309,403–416` picks the first E and tries to find mixed’s comparator by identical strategy name, so its H7 table is absent although the API has the correct `vs_high`. The Gate 1 panel says “seeds 42 and 43” although it only contains seed 42 (`OrganizationDesignView.tsx:1078–1080`). A failed admission is displayed as “no designer” on `OD-H04` (there was one), and `OD-H09` receives “restructured” even though its details correctly show `not_admitted` (`OrgGraphPanel.tsx:441–455`; `server.py:937–941`). Direct percentages also need an explicit admitted denominator; e.g. C’s 100% means 8/8, not 12/12.

## 6. Local clean-workspace reproduction

I interpreted the requested subset as three checks requiring **four actual cells** (the H04 head-to-head takes two). Used real Ollama **0.40.22** with the verified local tags/digests, seed 42, T=0, pinned context/offload, `trials=1`, `persist=False`, unique empty scratch roots under the project, and unused scratch DB/output paths. No model shim, fixture response, cap increase or post-score repair. The repro started with no residents; `unload_all_models()` ran in `finally` and `/api/ps` returned empty.

| Cell | Archived | Fresh nonpersisted result |
|---|---|---|
| `PQ-H01` / 7B `extended_budget_low` | `eadd3872dbad`: one-node direct, semantically adequate | `07eecb0ff563`: same syntax, executable, and semantic verdicts; 1 call, 1,261 tokens, 14.635 s (first call cold, 10.677 s load) |
| `OD-H01` / 20B C | `631d6c49009a`: autonomous direct, full sealed pass | `36eeaa8e8495`: one-node direct, all five listed checks true; 4 calls, 3,311 tokens, 61.700 s |
| `OD-H04` / 20B A | same run: tests pass, edit-region check fails | `9d635b41d4fc`: same behavioral and contract verdict; 5 calls, 5,103 tokens, 63.182 s |
| `OD-H04` / 20B B | same run: `impl_and_review`, full sealed pass; 12 calls, 13,375 tokens, 165.795 s | `dd834ba96580`: same initial organization; **null/timeout**, no sealed pytest outcome, 10 calls, 10,156 observed / 12,642 charged, 300.083 s (`late_response`). This is not a reproduced rescue on the first attempt. |
| `OD-H04` / 20B B, isolated retry | same archived cell | `3c6b6675065c`: **full sealed pass**, 11 calls, 12,494 tokens, **287.186 s** (286.076 s online). Three implementation stages completed; optional review and repair were skipped, with token-limit stop recorded. |

The unchanged-budget retry, with the browser and audit server stopped, reproduced the H04 failure→pass contrast, **but Fixed was 1 pass/1 timeout across two attempts and did not reproduce the same execution path**. Initial inventory hashes matched; final inventory hashes differed (`5580155e…` archived vs `2e1394fc…` retry). Both series removed their scratch and unloaded their model; the retry also ended with an empty resident list. The combined database/export fingerprint over all 46 files stayed `59fc5b0d550efce91f7473f37b95c49ef9170137a7467625d500afb42e9f0b33`, including after the live HTTP/browser checks. Behavioral matching is not stable latency, exact artifact replay or proof that review caused the rescue.

## 7. Required corrections before unconditional sign-off

1. **Preservation and sample size:** Update `ORGANIZATION_DESIGN_REPORT.md` introduction/§1 to **284** new persisted cells and the exact `8dd786fd…` organization manifest. Keep the 34/34 historical inventory result, but provide the pre-Exp6 snapshot or authenticated per-run hashes before claiming byte-level non-rewrite. Preserve existing files while providing that evidence. Describe leakage findings as coverage of stored events and available raw envelopes, not a full wire attestation.
2. **Schedule and inference:** Label seed 42 evidence as such throughout both reports and the UI. Either complete the prespecified replications and across-arm counterbalancing in a separately identified cohort, or document the deviation and limit the claims to this sample. Publish planned/evaluable denominators, pairing and missingness (particularly Gate 1 and GPT-OSS matched low), task-clustered uncertainty, and the primary E—not E′—result. Add the omitted H5 result.
3. **End-to-end numbers and mechanism:** In Organization Report §§1, 3–5 and Transfer §8, separate full-panel from eight-task costs, 0/6 Practical from 0/12 Equal-Budget, candidate validation failures from handoff failures, protected-region failure from failed behavioral tests, and D05 direct from D02 multi-node. Replace “executed restructuring” and “the revised attempt failed hidden tests” with **redesign requested, not admitted; original execution failed sealed checks**. Separate the 13 E2E cap stops from the 11 local timeouts, and remove the unverified deterministic-loop mechanism. The Phase III `Q01` comparison can refer to a short visible classification, but the raw high-effort records show 613–723 total output tokens, not a measured 20-token inference.
4. **Stop over-attributing the results:** In both reports label Gate 1 as a positive result for the **v2 harness bundle**, not proof of the cause of the Phase II gap. Show 8→0 final-only rejections, 9→1 all-role events, and the `CB-M07` regression/`CB-M01` null. Qualify the anchor result as offline and the temperature result as exploratory. Treat host-compiled selection and its hoped-for advantages as untested, not a guaranteed combination of the A∪B outcome.
5. **Mixed probe and timing:** Base H7 on D and both prespecified criteria, not on A/B, pure 7B, or a supposed 20B→7B cost. Publish the six measured evictions, zero worker calls and null model load/round-trip measurements. If claiming a mixed-worker effect, obtain a comparable probe that actually reaches its worker and records timing end to end.
6. **Correct scientific UI state:** Carry designer effort/cohort and observed seeds into response/display labels. Pin the headline to high E and show E′ separately; surface the API `vs_high` result for mixed; use admitted/planned counts for direct rate; and display “proposal rejected” and “redesign attempted, not admitted” instead of “no designer” and “restructured” where applicable. Regression-check both viewports on the real response.
7. **Reproduction claim:** Preserve and disclose the H04 Fixed timeout in the audit record; do not silently substitute a successful retry or raise the bound. Show enough timing and complete-case evidence to distinguish a reproducible one-cell behavioral rescue from stable throughput or broader superiority.

**Disposition:** retain the dataset and the seed-42 negative primary result. Do not certify an unqualified Gate 9 pass or transfer recommendation until the reporting and UI corrections above are made and the unresolved preservation/replication limits are addressed or expressly scoped out.

## 8. Final Gate 9 re-verification — 2026-12-13

**Disposition: the stored seed-42 results and the numerical API pass re-verification. Unconditional Gate 9 sign-off remains withheld.** Most changes in §7 are verified. Two scientific presentation issues remain: the reports misclassify the four rejected C proposals as multi-node/non-direct, and the built H7 card contradicts its own observed throughput. The Transfer Report summary also retains claims that its revised §8 qualifies or corrects.

| §7 correction | Independent re-verification |
|---|---|
| **1. Preservation, counts, hashes, and scope** | **Verified.** SQLite `integrity_check=ok`; 45/45 exact decoded export matches, 1,105/1,105 matching checkpoints, and 284 Exp6 cells (128 planning + 156 organization). The 34 prior runs still total 281 pass / 572 fail / 155 null and reproduce the ordered payload digest `6874157453337f1e512a379a1c49952aeb6aa5e4208eef003e597b3eaa6d30cf`. All four manifests match their previous raw-file SHA-256s, their canonical hashes in §1, and their live builders. Independent source-map/workspace/test hashes matched for all 85 fixtures; both Phase II manifest files still match Git `e9d41cd` byte for byte. Both Exp6 manifests pin the same four live sources under their documented text-normalized hash (the Windows files use CRLF). All 11 Exp6 configs and all 284 cells/checkpoints reference their respective pinned manifest. Re-scanning 723 requests, 340 tool events, 126 handoffs, 1 redesign record, and 64 available wire requests again found zero markers; 659 calls still have no saved wire request. All 53 E2E passes still meet all five checked flags. The corrected attestation is limited to observed bytes and stored surfaces; no prior byte-level snapshot, externally timestamped freeze, or OS-container isolation is certified. |
| **2. Schedule, primary E, uncertainty, and H5** | **Verified for seed 42.** All 11 configurations say `[42]`, one trial; held-out A/B/C and D/E remain separate runs. Recomputed joint E−A and E−B at −75.00 pp each with 97.5% intervals `[−83.33, −66.67]` and `[−100.00, −50.00]`; E′ is −33.33 pp separately. Published secondary intervals and planned bounds match the independent task resamples: H2 final-only `[+50,+100]` pp and matched-pass `[−40,+100]` pp, H3 `[−33.33,0]` pp, H4/H8 `[0,0]` pp, H6 `[−83.33,−33.33]` pp. H5 is correctly `0/2` direct-gold and `0/8` non-direct. None of these results cover the unrun seeds. |
| **3. End-to-end counts and mechanisms** | **Numbers verified; rejected-plan mechanism not corrected.** The 12-task and eight-task costs, 0/12 Equal-Budget vs 0/6 Practical, 13 cap stops vs 11 local timeouts, H04 protected-region failure despite both pytest passes, D02 two-node vs D05 direct, and H09 unadmitted redesign all match raw rows. However, all four rejected C proposals were one-node `direct` with no handoff artifacts, not multi-node or non-direct. See finding R1 below. |
| **4. Harness and causal attribution** | **Verified in the detailed sections; not in the Transfer summary.** Gate 1 raw events: 8→0 planner/verifier and 9→1 all-role events; fixed 1/5→3/5 matched (+40 pp), 1/6→4/6 planned yield, `CB-M07` regression and `CB-M01` historical null. The detailed discussion attributes this to the v2 bundle and treats anchor repair as an offline simulation and temperature as exploratory. `TRANSFER_REPORT.md` summary rows 13–15 still conflate the probe/bundle and cohorts or assert unobserved mechanisms. |
| **5. Mixed probe and timing** | **Verified against raw measurements and API.** `ff9593565051` vs same-model D is six joint failures, 0 pp and 0 vs 0 verified successes/min over recorded attempt time (160.77 vs 142.66 s per matched case). Six 7B evictions (2.173–3.281 s), zero 7B worker calls, six null 20B load durations, and zero return switches. No completed mixed-worker deployment or its round-trip cost can be inferred. The H7 UI caveat still needs correction (R3). |
| **6. API, served React, and tests** | **Numeric contract and core remediation verified; H7 copy remains wrong.** HTTP 200, 1,351,813 bytes, eight planning rows, 16 comparisons, two isolation comparisons, 24 task groups, 156 per-task arms. **2,299 independent SQLite-to-API field assertions, zero differences**, including effort, exploratory and seed metadata, admission/attempt counts, coverage/bounds, pair transitions, primary/exploratory joint intervals, and stored trace equality. Mixed `vs_high` is `6/6`, 0 pp with null swap cost; E′ has one attempted, zero admitted redesigns. **124 passed in 50.49 s** across the two requested pytest modules (59 schema + 65 organization tests), with scratch outside the product files and cache disabled. |
| **7. Reproduction record** | **Verified as a disclosure, not rerun.** Both revised reports retain the nonpersisted H04 B first attempt `dd834ba96580` (300.083 s, timeout/null) and isolated retry `3c6b6675065c` (287.186 s, full sealed pass; review and repair did not run, ledger stop `token_limit`). Both agree with the independent live receipts in §6. This is one behavioral pass and one timeout, not identical artifact/latency replay or proof that review caused the rescue. |

### Live browser receipt

The owned FastAPI server at `127.0.0.1:18771` served HTML and assets byte-for-byte from `ui\dist`: `index-DzOmTBtM.js` (SHA-256 `48ccec203dd4502b71d63990fff89ca7d109967c58ee2f1873b3dd6a0fba69eb`) and `index-DX5EIdeZ.css` (`c1abfaeb092d9a6a435eeae8ea1874c56b3471795edf99fb8b0bec3c1d959412`). Playwright 1.63.0 drove headless Edge `159.0.4402.55` at **1280×800** and **390×844**. All nine tabs and the tested subviews had `documentElement.clientWidth == scrollWidth`, `body.clientWidth == scrollWidth`, and `scrollX == 0`. There were no page/console errors or failed requests in the completed journeys. No response was replaced by a fixture.

- At both sizes, the table showed all five primary arms plus separately labeled E′ and mixed rows in the 20B view. Both headline cards showed **E (high) −75.0 pp**, with **E′ (low) −33.3 pp** visibly marked exploratory. C showed **8/8 admitted and 8/12 planned**; E′ showed **9/9 and 9/12**, respectively. The planning cards/rows and the two Gate 1 records identify observed seed 42 and disclose the missing seeds.
- `OD-H04` showed Fixed pass, C rejected; the graph, designer inspector and raw trace all say **proposal rejected**. `OD-H01` showed the one-node direct worker and its inspector; graphs were side-by-side on desktop and stacked on mobile. `OD-H09` showed **redesign attempted, not admitted** in the graph, inspector and raw trace. The live H7 card used the API’s same-model D comparison and displayed zero versus zero, six evictions and null swap measurements; the contradictory sentence is recorded in R3.
- Both owned browser contexts per journey closed in `finally`; both owned Uvicorn processes exited 0. The database SHA-256 remained `72c2c03452536b7102868d27babb9fe6cbdee9e8b0a96132db1c3253ac636ad6`; the byte-level bundle digests for the database and 45 exports remained `59fc5b0d550efce91f7473f37b95c49ef9170137a7467625d500afb42e9f0b33`. Only this audit report was edited.

### Remaining corrections

- **R1 — Describe the proposals actually made.** `631d6c49009a`, `dynamic_org_low`, `extra.organization_trace.rejected_organizations[0].raw`: **H03, H04, H09 and H10 each say `selected_pattern="direct"`, one node, zero `handoff_artifacts`.** H03/H04/H09 failed on the unsupported **node** key `org.nodes[0].required_fields`; H10 failed unauthorized file/test-write scope validation. All **12/12** recorded initial proposals chose direct, **8/12** were admitted (8/8 of admitted), and 7/12 passed. Replace “Freeform Multi-Node Admission Failures,” “all 4 non-direct attempts,” and “handoff `required_fields`” in `ORGANIZATION_DESIGN_REPORT.md:35–37,98–102,123–124` and the related claims in `TRANSFER_REPORT.md:26,156,161`. There is no held-out evidence here that C tried to decompose these four tasks or that compiling multi-node handoffs would have rescued them. The dev D02 result and an explicitly untested template hypothesis can remain.
- **R2 — Bring the Transfer summary and minor evidence labels into agreement with the underlying results.** Summary row 13 must distinguish V5 prompt-probe scores from the **v2 bundle** result (1/5→3/5 paired vs 1/6→4/6 planned); row 14 must not attach 12-task cost reductions to the eight admitted cases; row 15 must say **cap stops and local timeouts**, not proved reasoning loops. The `TRANSFER_REPORT.md` introduction’s global `num_ctx=4096` should allow the 8,192-context E2E runs. In the organization report, say E′ **admitted 9/12 and passed 5/12**, rather than “restored execution … 5/12”; the specifically cited Q01 run `42113d8887d0` measured **651–723** output tokens (613 is in `2177526d8f14`); Investigation A had **179 conversation records / 289 turns**, including 163 low/11 high/5 medium records; V3’s joint median is **2,571** total tokens, not the **2,582** sum of input/output marginal medians. Update the test comment to **59 + 65**.
- **R3 — Keep unknown swap components separate from measured achieved throughput.** On the served H7 card at both sizes, “Verified successes / min D 0.00 · mixed 0.00” is correct, as is “H7 not met.” But the same card claims “throughput that counts swaps cannot be computed for the mixed arm” (`ui\src\components\OrganizationDesignView.tsx:475–479`). All six attempt wall times, including evictions and timeouts, are measured. Say that **achieved** throughput was 0 vs 0 on those recorded attempts; only the load/round-trip components and the throughput of a deployment that actually reached 7B workers remain unmeasured. Keep the API swap value null, not zero.

**Final scope:** sign off on integrity and reproducibility of the recorded statistics, not the full preregistered experiment, the remaining presentation claims, historical non-rewrite before the first audit, or readiness to transfer mechanisms not isolated by this sample. Closing R1–R3 does not require modifying the frozen data.

## 9. Gate 9 closure receipt — 2026-12-13

- **R1 closed.** Both reports now match the 12 stored initial C proposals in `631d6c49009a`: all one-node `direct`, no handoff artifacts, 8 admitted and 7 sealed passes. H03/H04/H09 failed on the unsupported node key; H10 failed scope validation. The two-node dev D02 result is separate; host-compiled templates remain untested on held-out tasks.
- **R2 closed.** The revised summary separates V5 from the v2 harness comparison and full-panel from admitted-subset costs, and reports cap stops/timeouts rather than inferred loops. E′ admission, the Q01 output-token ranges, the `179` conversations / `289` turns and V3 median of `2,571` tokens match the records. The `59 + 65` test count matches §8; the suite was not rerun in this closure. `TRANSFER_REPORT.md:3` now matches the recorded context windows: **4096** across 34 Phase I–II run configs, 18 standalone warm residency probe steps, and 180 Qwen Exp6 requests (64 Gate 3, 116 E2E); **8192** across 543 GPT-OSS 20B Exp6 requests (64 Gate 3, 479 E2E). The residency probe’s positive controls deliberately varied settings.
- **R3 closed.** `GET /api/organization-design` returned HTTP 200, byte-identical to §8. The live H7 pairing is 6/6, 0 pp, and 0 vs 0 verified successes/min over measured attempts; `model_switch_overhead_ms` remains `null`. Headless Edge `159.0.4402.55` (Playwright `1.63.0`) at **1280×800** and **390×844** verified the new copy, H7 “not met,” and no page-level overflow or browser/network errors. The served JS was the new `index-BTtks4cO.js` (`526b15b835f3ab81abe85f9f88923fead0c1a12901b74d0398a57c1b9ce55070`), byte-identical to `ui\dist`. Both contexts closed in `finally`; the owned server exited 0.
- **Preservation and disposition.** The database and 45 exports still match bundle SHA-256 `59fc5b0d550efce91f7473f37b95c49ef9170137a7467625d500afb42e9f0b33`. All four manifest file and canonical hashes, plus all four raw pinned-source fingerprints, match the earlier audit. **R1–R3 are closed. Gate 9 sign-off applies to the observed seed-42 findings and rebuilt UI, not to the full preregistered experiment.** Only this audit report was edited.
