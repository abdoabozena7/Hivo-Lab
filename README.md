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
│   └── organization_design/      # Exp 6: Dynamic Agent Organization Design (8 composable patterns, planning qualification & 5-arm benchmark)
├── tests/                        # Deterministic unit, anti-leakage, adversarial org, observability, runtime & integration tests
├── results/                      # Persisted SQLite database (hivo_lab.db, 45 runs), 45 JSON run exports, and runtime/protocol evidence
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
├── RESEARCH.md                   # Source-verified audit of reference repositories & licenses
├── TODO.md                       # Gate-by-gate TODO tracker (Gates 0–24) with verification evidence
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
```
