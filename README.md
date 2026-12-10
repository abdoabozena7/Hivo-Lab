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
│   ├── models.py        # Minimal Ollama + OpenAI-compatible model client (stdlib HTTP)
│   ├── tools.py         # Sandboxed workspace tools: list_files, read_file, edit_file, run_tests
│   ├── runner.py        # Explicit step runner recording observable events
│   └── metrics.py       # Measured metrics + SQLite run persistence + GPU/RAM snapshots
├── experiments/
│   ├── tool_calling/    # Exp 1: Native vs Structured JSON vs Simplified Protocol
│   ├── decomposition/   # Exp 2: Direct Small vs Symmetric vs Asymmetric Delegation
│   └── code_editing/    # Exp 3: Search-and-Replace vs Unified Diff vs Hashline
├── tests/               # Unit & integration tests (isolated fixtures + real model verification)
├── results/             # Persisted SQLite database and exported JSON run evidence
├── ui/                  # Minimal React + Vite visual playground (desktop & mobile responsive)
├── server.py            # Thin FastAPI bridge exposing experiments, live SSE streams, and results
├── RESEARCH.md          # Source-verified audit of reference repositories & licenses
├── TODO.md              # Mandatory gate-by-gate TODO tracker with verification evidence
└── TRANSFER_REPORT.md   # Mini Hivo transferability assessment (produced in Gate 6)
```

## Quick Start

```powershell
# 1. Create virtual environment and install minimal Python dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Run unit & integration tests
.\.venv\Scripts\python.exe -m pytest

# 3. Run the FastAPI server (serves API + built React UI)
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000

# 4. Run frontend dev server (optional, during UI development)
cd ui
npm install
npm run dev
```
