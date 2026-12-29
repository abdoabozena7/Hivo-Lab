# Hivo Lab — Minimal AI Agent Research Playground

Hivo Lab is an independent, controlled experimental laboratory for studying, implementing, visualizing, and validating small-model coding agent techniques before considering them for transfer to [Mini Hivo](https://github.com/abdoabozena7/mini_hivo).

## Core Principles

- **Simplicity first**: Plain Python functions, explicit dataclasses/dicts, minimal dependencies, no hidden orchestration.
- **One idea at a time**: Every experiment compares a baseline against controlled alternatives with identical tasks, models, tools, workspaces, and budgets.
- **Independent verification**: Never trust a model's claim of success—inspect the isolated workspace and run independent assertions/tests.
- **Honest measurement**: Report unavailable metrics as `null` / `unavailable`, never fabricated or estimated.

## Architecture

```text
Hivo Lab/
├── core/
│   ├── models.py                 # Ollama + OpenAI-compatible client (streaming TTFT, thinking, deadlines, redaction)
│   ├── runtime.py                # Hardware detector, GGUF profiler, dynamic sequential placement/mmap planner & llama.cpp harness
│   ├── observability.py          # Periodic GPU/RAM/process sampler, raw workspace seal, diffs, 16-cause failure taxonomy
│   ├── tools.py                  # Sandboxed workspace tools: list_files, read_file, edit_file, run_tests
│   ├── runner.py                 # Correlated trace event emitter (run/case/trial/agent/parent/evidence IDs)
│   └── metrics.py                # Null-aware summaries, SQLite runs + resumable case checkpoints + JSON export
├── experiments/
│   ├── tool_calling/             # Exp 1: Native vs Structured JSON vs Simplified Protocol
│   ├── decomposition/            # Exp 2: Direct Small vs Symmetric vs Asymmetric Delegation
│   ├── code_editing/             # Exp 3: Search-and-Replace vs Unified Diff vs Hashline
│   ├── qualification/            # Phase 3: 21-fixture Q01–Q10 Capability Floor + 4 counterfactual modes + frozen manifest
│   ├── coding_benchmark/         # Phase 4: 30-task repo benchmark (sealed hidden tests, single_agent vs hivo_orchestrated, 5-way ablation)
│   ├── organization_design/      # Exp 6: Dynamic Agent Organization Design (8 composable patterns, planning qualification & 5-arm benchmark)
│   ├── adaptive_prompting/       # Exp 7: Task-only planner prompt → multi-agent coding agent (5 arms, 2 profiles) + reasoning-budget diagnostics
│   └── local_adaptive/           # Exp 8: local GPT-OSS High plans → sequential local Qwen worker sessions (host dispatch, write scopes, team-test gate, planner resampling, sealed evaluation, check and replan benches, batches)
├── tests/                        # Deterministic unit, anti-leakage, adversarial org, observability, runtime & integration tests
├── results/                      # Persisted SQLite database (hivo_lab.db, 45 runs), 45 JSON run exports, runtime/protocol evidence, and Exp 7 evidence (adaptive_prompting/: exp7.db, raw/, sanitized package/)
├── ui/                           # React + Vite research dashboard (Home, Playground, Compare, Views A–F + Org Design Exp 6 view)
├── server.py                     # FastAPI bridge: live SSE runs, Views A–F, /api/organization-design, and /api/execution-plan
├── EXPERIMENT_PROTOCOL.md        # Phase II frozen research protocol (RQ1–RQ7, budgets, counterfactuals, isolation rules)
├── ORGANIZATION_DESIGN_PROTOCOL.md # Exp 6 frozen protocol (H1–H8, planning qualification, 8 patterns, 5 arms, isolation rules)
├── ORGANIZATION_DESIGN_REPORT.md # Exp 6 empirical findings across planning qualification, harness isolation, and 5-arm held-out suite
├── TRACE_SCHEMA.md               # Complete model, hardware, orchestration, artifact & failure attribution schema
├── HARDWARE_REQUIREMENTS.md      # Measured RTX 3060 6 GiB / 15.25 GiB RAM findings, offload sweeps & dynamic placement math
├── MODEL_CAPABILITY_REPORT.md    # Empirical answers to RQ1–RQ7 across 1.5B, 3B, 7B, 14B, GPT-OSS 20B & 32B
├── INDEPENDENT_AUDIT_REPORT.md   # Phase 7 independent scientific audit & clean-workspace reproduction report
├── EXP6_INDEPENDENT_AUDIT_REPORT.md # Experiment 6 Gate 9 independent scientific audit & reproduction report
├── EXPERIMENT_7_PROTOCOL.md      # Exp 7 frozen protocol (arms A–E, budget designs, Study 2 matrix, freeze ledger, post-collection amendments)
├── EXPERIMENT_7_REPORT.md        # Exp 7 findings: adaptive prompt handoff vs raw/static prompts, reasoning effort × cap × deadline diagnostics
├── EXPERIMENT_7_AUDIT.md         # Exp 7 independent audit: recomputed scores, leakage, handoff fidelity, replays
├── EXPERIMENT_8_JOURNAL.md       # Exp 8 experiment journal: every failure, hypothesis, changed variable and decision (J0–)
├── EXPERIMENT_8_REPORT.md        # Exp 8 findings: High planning, adaptive execution, combined run walkthrough, local comparisons
├── EXPERIMENT_8_AUDIT.md         # Exp 8 independent audit: genuine High, zero hosted inference, worker identities, fair scoring
├── RESEARCH.md                   # Source-verified audit of reference repositories & licenses
├── TODO.md                       # Gate-by-gate TODO tracker (Gates 0–34) with verification evidence
└── TRANSFER_REPORT.md            # Evidence-grounded transferability recommendations for Mini Hivo
```

## Quick Start & Reproducible Commands

```powershell
# 1. Create virtual environment and install minimal Python dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Compute dynamic sequential GPU/CPU/mmap placement & run-time estimate for ANY Ollama model
.\.venv\Scripts\python.exe -m core.runtime hardware
.\.venv\Scripts\python.exe -m core.runtime plan gpt-oss:20b --experiment coding_benchmark --cases 30 --strategies 2

# 3. Run unit & integration tests
.\.venv\Scripts\python.exe -m pytest

# 4. Build frontend & launch the FastAPI research server (serves API + Views A–F UI)
cd ui
npm install
npm run build
cd ..
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000

# 5. Experiment 7 (adaptive prompting): preflight and sanitized evidence package (full run commands: EXPERIMENT_7_REPORT.md §7)
.\.venv\Scripts\python.exe -m experiments.adaptive_prompting preflight
.\.venv\Scripts\python.exe -m experiments.adaptive_prompting package --out-dir results\adaptive_prompting\package
```

## Experiment 8 · Local GPT-OSS High planning → sequential local Qwen workers

Everything runs on local models through Ollama on `127.0.0.1` (cloud model tags and non-loopback endpoints are
refused). One model is resident at a time: Hivo loads `gpt-oss:20b` to plan with High reasoning, unloads it, loads a
Qwen worker for one fresh session per planner assignment, and switches back only to replan with the public test
evidence. Runs, steps, model calls and checkpoints live in `results/local_adaptive/exp8.db`; plans, transcripts and
summaries under `results/local_adaptive/raw/` (both gitignored). Workspaces are created outside the checkout
(`D:\projects\Ai\_hivo_exp8_sandbox`). Results, timings and the configuration to use: `EXPERIMENT_8_REPORT.md`.

```powershell
# Run from the repository root. Measured runs used C:\Python313\python.exe with pytest 8.3.4 in the user site-packages;
# `preflight` prints the interpreter and pytest used for workspace tests, and every command that runs models refuses
# to start if pytest cannot be imported (for example when PYTHONNOUSERSITE hides it).
python -m experiments.local_adaptive preflight

# Quick demonstration (no planner, a few minutes): one Qwen session on the simple control task, sealed evaluation
python -m experiments.local_adaptive run --task DEV-CONTROL --arm direct --run-id demo_control_1 --worker qwen2.5-coder:7b

# High end-to-end run with the latest evaluated configuration (candidate 4). On an RTX 3060 6 GiB with 15 GB RAM a run
# took 0.5-3.5 h with at most one High replan, and 12-17 h when the given tests kept failing (HO4-B). On unseen tasks
# 2 of 8 runs passed completely, both on the same debugging task; work across several modules passed 0 of 4. For a
# small change to one file, --arm direct is faster and was better (report 6.4 and 9)
python -m experiments.local_adaptive run --task DEV-BILLING --arm adaptive --run-id my_high_run_1 --preset candidate4

# Submit a new task against your own repository (adaptive arm; your public tests are the integration check)
python -m experiments.local_adaptive submit --repo D:\path\to\repo --request-file request.txt --run-id my_task_1 `
  --preset candidate4

# The preset expands to freeze.CANDIDATE_FLAGS["4"]: the flags of candidate 3 below, then --decider-effort low
#   --max-decision-fixes 2 --request-tests q1 --public-fixes 3 --diagnose on --replan-on given --done-check given
#   --undo-regressions on --feedback f5 --retry-unfinished on --stop-on-repeat on --fresh-worker-sessions on
#   --worker-mmap on --worker-num-gpu 18. Flags given after the preset still win. Candidate 3:
#   --effort high --prompt-version v3 --replan-version r3 --max-replans 2 --num-ctx 49152 --num-predict 45056
#   --output-budget fit --planner-hard-ceiling 60000 --planner-resamples 1
#   --worker qwen2.5-coder:14b --worker-prompt w3 --feedback f4 --done-check scoped --stagnation-limit 3
#   --stagnation-revisits on --stagnation-outcome-revisits on --spec-review off --scope-policy plan_owns_shared
#   --runtime-retries 2 --escalate-temperature 0.7 --escalate-after 2 --escalate-top-p 1.0 --team-tests on
#   --worker-hard-ceiling 9000
# --preset candidate3 (the flags above), --preset candidate2 (32,768-token planner context, no resampling, default ceilings) and --preset candidate1 (the
# first combined success: medium check writer, k2 checks) reproduce the earlier evaluated configurations.

# Replay a saved plan with another local worker, or under free delegation instead of host dispatch (diagnostic)
python -m experiments.local_adaptive replay-plan --from-run my_high_run_1 --run-id my_replay_1 --worker qwen2.5-coder:7b
python -m experiments.local_adaptive replay-plan --from-run my_high_run_1 --run-id my_replay_2 --dispatch free_delegation

# Resume an interrupted run (every step is checkpointed; finished steps are reused)
python -m experiments.local_adaptive resume --run-id my_high_run_1

# Comparisons, held-out and confirmation evaluations as sequential, resumable batches (finished runs are skipped)
python -m experiments.local_adaptive batch --spec experiments/local_adaptive/batches/confirm_c4_1.json
python -m experiments.local_adaptive batch --spec experiments/local_adaptive/batches/trackc_c3_1.json

# Measure the optional check writer alone: score its checks for the briefs of stored development runs against the
# reference solutions (new local calls, or --recorded to score the outputs already in the runs)
python -m experiments.local_adaptive check-bench --label my_bench --runs exp8_dev_e2e_BILLING_high_q14b_ck2_r1 `
  --check-writer-effort medium --check-writer-version k4

# Measure High replans alone: send the replan inputs stored in development runs again under another prompt version,
# seed or planner context (--dry-run only rebuilds the inputs and checks them against the recorded messages)
python -m experiments.local_adaptive replan-bench --label my_replans --runs exp8_c2_adaptive_high_ho2_b_q14b_r1 `
  --replan-version r3 --num-ctx 49152 --num-predict 45056 --planner-hard-ceiling 60000

# Inspect results; verify the frozen candidates (earlier candidates' modules are archived under results/.../frozen_sources)
python -m experiments.local_adaptive list
python -m experiments.local_adaptive show --run-id my_high_run_1
python -m experiments.local_adaptive.freeze verify --candidate 4
python -m experiments.local_adaptive.freeze verify-archive --candidate 3 --dir results/local_adaptive/raw/frozen_sources/candidate3
python -m experiments.local_adaptive.freeze verify-archive --candidate 2 --dir results/local_adaptive/raw/frozen_sources/candidate2
python -m experiments.local_adaptive.freeze verify-archive --candidate 1 --dir results/local_adaptive/raw/frozen_sources/candidate1
```
