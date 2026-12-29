"""Tests for Experiment 8 plan reading, the experiment store and the host orchestrator.

Fakes only: no model, no Ollama HTTP service and no GPU are ever used. Workspaces and the test database live under
`SANDBOX_ROOT / "_pytest_orchestration"`, outside the checkout, and are removed afterwards.
"""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

import pytest

from experiments.local_adaptive.orchestrator import (
    DIRECT_HEADING,
    FREE_DELEGATION_HEADING,
    GENERIC_REPAIR_V1,
    GENERIC_TEAM_V1,
    PREVIOUS_ATTEMPT_HEADER,
    RunSettings,
    load_user_task,
    run_task,
    team_item,
)
from experiments.local_adaptive.plan_reader import (
    NOT_MACHINE_READABLE,
    ORDER_MENTIONS,
    ORDER_PLAN,
    PARSE_ATX,
    PARSE_BOLD,
    PARSE_FAILED,
    PARSE_LABELLED,
    PARSE_NUMBERED,
    parse_plan,
    parsed_plan_from_dict,
)
from experiments.local_adaptive.residency import SwitchEvent
from experiments.local_adaptive.store import ExperimentStore
from experiments.local_adaptive.transport import StreamResult
from experiments.local_adaptive.types import (
    ARM_ADAPTIVE,
    ARM_DIRECT,
    ARM_FREE_DELEGATION,
    ARM_GENERIC_TEAM,
    ARM_PLAN_REPLAY,
    PROJECT_ROOT,
    ROLES,
    SANDBOX_ROOT,
    RoleConfig,
    SealedEvaluation,
    TaskFixture,
    TestRunSummary,
    WorkerSessionResult,
)
from experiments.local_adaptive.workspace import remove_tree

# ---------------------------------------------------------------------------------------------------------------
# Real planner outputs copied from results/adaptive_prompting/exp7.db (read-only).
# Run exp7_study2_exploratory_high_t1_nl, case AP-D03, extra.study2_cell.visible_output_text (a real High plan).
EXP7_HIGH_AP_D03 = (
    "You are a coding agent that can inspect a repository, edit files, run tests, and delegate work. Please follow these instructions:\n"
    "\n"
    "1. Inspect the repository. The only files you may edit are `ndjson_reader.py`, `kv_reader.py`, and `aggregator.py`. Do **NOT** modify `schema.py` or any other files.\n"
    "\n"
    "2. In `ndjson_reader.py`, update the `parse_ndjson_events` function so that:\n"
    "   - It skips lines that are empty or start with the character `#`.\n"
    "   - It retains events even when `duration_ms` is `0`; only skip an event if the `duration_ms` key is missing.\n"
    "   - It interprets the `status` field case‑insensitively: any value equal to `\"ok\"` (ignoring case) should set `ok=True`, otherwise `ok=False`.\n"
    "\n"
    "3. In `kv_reader.py`, update the `parse_kv_events` function so that:\n"
    "   - For each line, split into `key=value` pairs separated by whitespace.\n"
    "   - Strip any surrounding double‑quotes from each value (e.g., `service=\"auth-api\"` becomes `\"auth-api\"` → `auth-api`).\n"
    "   - Interpret the `status` field case‑insensitively in the same way as in step\u202f2.\n"
    "\n"
    "4. In `aggregator.py`, update the `summarize_streams` function so that:\n"
    "   - It concatenates events from the NDJSON stream followed by the KV stream.\n"
    "   - It removes duplicate events based on `event_id`, keeping only the first occurrence seen.\n"
    "   - It groups remaining events by `service`.\n"
    "   - For each service, it calculates:\n"
    "     * `count` – the number of unique events.\n"
    "     * `error_count` – the number of events where `ok` is `False`.\n"
    "     * `median_duration_ms` – the exact median (as a float) of the `duration_ms` values.\n"
    "   - The result should be a dictionary mapping service names to these metric dictionaries, sorted by service name.\n"
    "\n"
    "5. After making the above changes, run the provided tests (`test_public.py`). Verify that all tests pass. If any test fails, iterate: re‑inspect the relevant file, adjust the logic, and retest until all tests succeed.\n"
    "\n"
    "You may perform these edits in a single pass or delegate sub‑tasks internally, but the final repository state must satisfy the tests and preserve the existing `schema.py`. No other files should be altered. Do not output the fixed code yourself; only provide the instruction prompt.\n"
    "\n"
    "Paste this prompt into your coding agent and let it execute the work."
)

# Run exp7_s1_local_heldout_s42, arm_c_task_only, AP-H05 / AP-H08 / AP-H04, extra.handoff_audit.planner_visible_output.
EXP7_LOW_AP_H05 = (
    "**Prompt for the coding agent**\n"
    "\n"
    "> **Goal**: Fix `retry_policy.py` and `executor_dag.py` to satisfy the two requirements (R1 & R2).  \n"
    "> **Constraints**:  \n"
    "> - `errors.py` is read‑only.  \n"
    "> - Do **not** modify `format_summary` in `executor_dag.py`.  \n"
    "> - Preserve all existing public interfaces and tests.  \n"
    "> - The agent should inspect the repository first, then decide whether a single agent can finish the work or if parallel agents are needed.  \n"
    "> - If parallelism is used, clearly separate responsibilities: one agent for `retry_policy.py`, another for `executor_dag.py`.  \n"
    "> - After modifications, run the full test suite to verify correctness.  \n"
    "> - If any unexpected errors arise, the agent should adapt: e.g., if a new exception type is introduced, handle it gracefully.  \n"
    "> - Do **not** write any code in this prompt; only instruct the agent.  \n"
    "\n"
    "**Instructions**\n"
    "\n"
    "1. **Repository Inspection**  \n"
    "   - Scan the repository for `retry_policy.py`, `executor_dag.py`, `errors.py`, and any tests that reference them.  \n"
    "   - Identify the current implementation of `retry_policy.compute_backoff` and `executor_dag.run_dag`.  \n"
    "   - Note any helper functions or data structures used in `executor_dag.run_dag` that influence step ordering, state tracking, or backoff handling.  \n"
    "\n"
    "2. **Determine Agent Allocation**  \n"
    "   - If the repository is small and the changes are straightforward, a single agent can handle both files.  \n"
    "   - If the repository contains complex DAG logic or many interdependent modules, spawn two agents:  \n"
    "     - **Agent A**: Focus on `retry_policy.py`.  \n"
    "     - **Agent B**: Focus on `executor_dag.py`.  \n"
    "   - Ensure both agents can communicate results (e.g., via shared workspace or a simple file).  \n"
    "\n"
    "3. **Agent A – `retry_policy.py`**  \n"
    "   - Implement `compute_backoff(exc, attempt, max_retries, base_delay, max_delay)` to satisfy R1:  \n"
    "     - Return `None` immediately if `exc` is an instance of `PermanentStepError` or if `attempt > max_retries`.  \n"
    "     - For `TransientStepError`, compute `backoff = base_delay * (2 ** (attempt - 1))` and return `min(backoff, max_delay)`.  \n"
    "   - Preserve type hints and docstrings.  \n"
    "   - Add unit tests if missing, but do not alter existing tests.  \n"
    "\n"
    "4. **Agent B – `executor_dag.py`**  \n"
    "   - Modify `run_dag(steps, policy)` to satisfy R2:  \n"
    "     - Execute steps in dependency order (topological sort).  \n"
    "     - For each step, call its `fn` only if all dependencies succeeded.  \n"
    "     - On a `TransientStepError`, retry using `policy.compute_backoff`; record `attempts` and cumulative `backoff_sec`.  \n"
    "     - On a `PermanentStepError` or any other failure, mark the step as `'failed'`.  \n"
    "     - After a step ends in `'failed'` or `'blocked'`, propagate the `'blocked'` status to all its direct and transitive dependents **without invoking their `fn`**; set their `attempts` to `0`.  \n"
    "     - Continue running independent healthy branches while blocked branches are skipped.  \n"
    "     - Ensure the final result dictionary contains each step’s `status`, `attempts`, and `backoff_sec`.  \n"
    "   - Do **not** modify `format_summary`.  \n"
    "\n"
    "5. **Verification**  \n"
    "   - Run the full test suite (`pytest` or equivalent).  \n"
    "   - If tests fail, analyze the failure, adjust the implementation, and re-run.  \n"
    "   - If new errors appear (e.g., missing imports), resolve them locally.  \n"
    "\n"
    "6. **Integration**  \n"
    "   - If two agents were used, merge their changes into the main branch.  \n"
    "   - Commit with a clear message: “Fix retry_policy and executor_dag to meet R1 & R2”.  \n"
    "\n"
    "**End of prompt**"
)

EXP7_LOW_AP_H08 = (
    "**Prompt for the coding agent**\n"
    "\n"
    "> **Goal**: Fix the three modules (`warehouse_alloc.py`, `digital_license.py`, `checkout.py`) to satisfy the requirements (R1–R3) without modifying `domain.py`.  \n"
    "> **Strategy**:  \n"
    "> 1. **Single‑pass inspection** – The agent should first inspect the repository to locate the three target files and any related helper classes or exceptions.  \n"
    "> 2. **Parallel editing** – Since the three modules are independent, the agent can create three sub‑tasks that run in parallel:  \n"
    ">    - **Task A**: Implement `WarehouseInventory.reserve` and `release` with FEFO allocation, atomicity, and proper error handling.  \n"
    ">    - **Task B**: Implement `LicensePool.reserve` and `release` with idempotency and capacity checks.  \n"
    ">    - **Task C**: Implement `checkout.place_mixed_order` to orchestrate reservations, detect failures, and perform a coordinated rollback across both subsystems.  \n"
    "> 3. **Dependency order** –  \n"
    ">    - Tasks A and B can run concurrently because they touch separate modules.  \n"
    ">    - Task C must wait until A and B are finished and the new methods are fully tested.  \n"
    "> 4. **Verification** – After each sub‑task, run the existing test suite (`pytest`) to ensure no regressions. For Task C, add a temporary integration test that places a mixed order and verifies rollback on failure.  \n"
    "> 5. **Adaptation** – If the agent encounters unexpected imports, missing exception classes, or helper functions, it should create or import them as needed, but never alter `domain.py`.  \n"
    "> 6. **Final integration** – Once all tests pass, merge the changes and run the full test suite again to confirm overall correctness.  \n"
    "\n"
    "**Instructions to the agent**:\n"
    "\n"
    "1. **Inspect** the repository and identify the current implementations of `WarehouseInventory`, `LicensePool`, and `checkout.place_mixed_order`.  \n"
    "2. **Create three parallel sub‑tasks** as described above.  \n"
    "3. **Implement** each sub‑task, ensuring:  \n"
    "   - FEFO allocation in `WarehouseInventory.reserve` with no side‑effects on failure.  \n"
    "   - Idempotent reservation logic in `LicensePool.reserve`.  \n"
    "   - Atomic mixed‑order placement with rollback in `checkout.place_mixed_order`.  \n"
    "4. **Run tests** after each sub‑task; if failures occur, debug locally and adjust.  \n"
    "5. **Once all tests pass**, finalize the changes and provide a concise commit message.  \n"
    "\n"
    "Paste this prompt into the coding agent and let it execute the plan."
)

EXP7_LOW_AP_H04 = (
    "**Prompt for the coding agent**\n"
    "\n"
    "> **Goal**: Make keyset pagination lossless for identical timestamps in `cursor.py` and `store.py`.  \n"
    "> **Requirements**  \n"
    "> 1. **Cursor**  \n"
    ">    - `cursor.encode_cursor(created_ms: int, record_id: str) -> str`  \n"
    ">    - `cursor.decode_cursor(token: str) -> Tuple[int, str]`  \n"
    ">    - Use URL‑safe base64 encoding of a JSON object `{\"created_ms\": <int>, \"record_id\": <str>}`.  \n"
    ">    - Round‑trip must preserve exact values.  \n"
    ">    - Raise `ValueError('invalid cursor')` on:  \n"
    ">      * malformed base64,  \n"
    ">      * invalid JSON,  \n"
    ">      * missing keys, or  \n"
    ">      * wrong types (not int for `created_ms`, not str for `record_id`).  \n"
    "> 2. **Store**  \n"
    ">    - `store.query_page(records: List[Record], limit: int, after: Optional[str] = None) -> Tuple[List[Record], bool, Optional[str]]`  \n"
    ">    - Sort `records` ascending by `(created_ms, record_id)`.  \n"
    ">    - If `after` is supplied, filter strictly for records where `(r.created_ms, r.record_id) > after_key`.  \n"
    ">    - Raise `ValueError` if `limit <= 0`.  \n"
    ">    - Return `has_more` **only** when strictly more than `limit` matching records exist.  \n"
    ">    - Return `next_cursor` as `None` when `has_more` is `False`; otherwise encode the last record’s key.  \n"
    "> 3. **No changes** to `records.py`.  \n"
    "> \n"
    "> **Strategy**  \n"
    "> 1. **Single‑agent approach**: One agent is sufficient because the task involves only two files and straightforward logic.  \n"
    "> 2. **Inspection**: Agent should first run `git ls-files` to locate `cursor.py` and `store.py`.  \n"
    "> 3. **Implementation**:  \n"
    ">    - In `cursor.py`, implement `encode_cursor` and `decode_cursor` with the specified error handling.  \n"
    ">    - In `store.py`, implement `query_page` following the sorting, filtering, and pagination rules.  \n"
    "> 4. **Testing**:  \n"
    ">    - After editing, run the existing test suite (`pytest`).  \n"
    ">    - If tests fail, inspect error messages, adjust code, and re‑run tests.  \n"
    "> 5. **Verification**:  \n"
    ">    - Ensure that `cursor.decode_cursor(cursor.encode_cursor(...))` returns the original tuple.  \n"
    ">    - Verify that `query_page` correctly handles edge cases: empty list, `limit` > len, identical timestamps, and `after` boundaries.  \n"
    "> 6. **Commit**: Once all tests pass, commit the changes with a clear message.  \n"
    "> \n"
    "> **Command to paste**  \n"
    "> ```text\n"
    "> # Inspect repository\n"
    "> git ls-files\n"
    "> \n"
    "> # Edit cursor.py\n"
    "> # (Implement encode_cursor and decode_cursor with URL‑safe base64 JSON, strict type checks, and ValueError on errors)\n"
    "> \n"
    "> # Edit store.py\n"
    "> # (Implement query_page: sort, filter by after, validate limit, compute has_more, next_cursor)\n"
    "> \n"
    "> # Run tests\n"
    "> pytest\n"
    "> \n"
    "> # If tests pass, commit\n"
    "> git add cursor.py store.py\n"
    "> git commit -m \"Fix keyset pagination: lossless cursors and correct has_more logic\"\n"
    "> ```\n"
    "> \n"
    "> **Note**: The agent should adapt if it discovers additional helper functions or imports needed during implementation."
)

# Real Experiment 8 low-effort plan: results/local_adaptive/raw/exp8_dev_adaptive_IMPORT_low_q7b_r1/plan_0.md.
EXP8_LOW_IMPORT_PLAN = (
    "**1. Discover repository layout**  \n"
    "*Goal*: Verify that the repository contains the modules and files described (records.py, importer.py, checkpoint_store.py, dedupe.py, progress.py, and a tests directory).  \n"
    "*Steps*  \n"
    "- Inspect root directory for the listed modules.  \n"
    "- Confirm that `importer.py` contains the `run_import` function with the exact signature.  \n"
    "- Ensure `state_dir` passed to `run_import` is a writable directory.  \n"
    "*Outcome*: If any module is missing, raise a clear error and halt the plan.  \n"
    "*Recovery*: If a module is missing, the plan cannot continue until the developer adds the missing file.\n"
    "\n"
    "---\n"
    "\n"
    "**2. Validate `records.py` behavior**  \n"
    "*Goal*: Ensure `SimulatedWorker` and `WorkerCrash` behave as described.  \n"
    "*Steps*  \n"
    "- Import `SimulatedWorker` from `records`.  \n"
    "- Instantiate `worker = SimulatedWorker()` and run it on a dummy `Record(1, {})`.  \n"
    "- Verify that `worker.imported` now contains `[1]`.  \n"
    "- Instantiate `worker2 = SimulatedWorker(crash_on=2)` and call it twice; confirm the second call raises `WorkerCrash`.  \n"
    "*Outcome*: If any behavior differs, report the mismatch.  \n"
    "*Recovery*: If the implementation deviates, pause the plan and ask the developer to align it.\n"
    "\n"
    "---\n"
    "\n"
    "**3. Test `checkpoint_store.CheckpointStore`**  \n"
    "*Goal*: Confirm that loading, saving, clearing, and error handling work.  \n"
    "*Steps*  \n"
    "- Create a temp directory `tmp_chk`.  \n"
    "- Instantiate `chk = CheckpointStore(os.path.join(tmp_chk, \"checkpoint.json\"))`.  \n"
    "- Call `chk.load()` → should be `0`.  \n"
    "- Call `chk.save(5)` and `chk.load()` → `5`.  \n"
    "- Call `chk.save(-1)` → should raise `ValueError` and `chk.load()` still `5`.  \n"
    "- Call `chk.clear()` and `chk.load()` → `0`.  \n"
    "*Outcome*: If any assertion fails, abort.  \n"
    "*Recovery*: If the class behaves differently, adjust the plan to test accordingly.\n"
    "\n"
    "---\n"
    "\n"
    "**4. Test `dedupe.DedupeRegistry`**  \n"
    "*Goal*: Verify id storage, duplicate avoidance, and error handling.  \n"
    "*Steps*  \n"
    "- Create temp dir `tmp_ded`.  \n"
    "- `reg = DedupeRegistry(os.path.join(tmp_ded, \"seen_ids.json\"))`.  \n"
    "- `reg.seen(42)` → `False`.  \n"
    "- `reg.mark(42)` → id added.  \n"
    "- `reg.seen(42)` → `True`.  \n"
    "- `reg.mark(42)` again → file unchanged, length still `1`.  \n"
    "- `reg.mark(\"\")` → raises `ValueError`.  \n"
    "- `len(reg)` → `1`.  \n"
    "*Outcome*: If any check fails, halt.  \n"
    "*Recovery*: If API differs, adapt test accordingly.\n"
    "\n"
    "---\n"
    "\n"
    "**5. Test `progress.ProgressTracker`**  \n"
    "*Goal*: Ensure progress reporting logic and error checks.  \n"
    "*Steps*  \n"
    "- `pt = ProgressTracker(10)`.  \n"
    "- `pt.report(3)` → event with percent `30.0`.  \n"
    "- `pt.report(10)` → percent `100.0`.  \n"
    "- `pt.report(0)` → percent `0.0`.  \n"
    "- `pt.report(11)` or `pt.report(-1)` → raise `ValueError`.  \n"
    "- `pt_total_neg = ProgressTracker(-5)` → raise `ValueError`.  \n"
    "*Outcome*: Verify event structure.  \n"
    "*Recovery*: Adjust if the implementation uses a different rounding.\n"
    "\n"
    "---\n"
    "\n"
    "**6. Verify `importer.run_import` contract**  \n"
    "*Goal*: Confirm that the existing implementation matches the described behavior before modifying.  \n"
    "*Steps*  \n"
    "- Import `run_import` from `importer`.  \n"
    "- Create a list `records = [Record(i, {}) for i in range(1, 6)]`.  \n"
    "- Use a fresh `state_dir` and a `SimulatedWorker` without crashes.  \n"
    "- Call `run_import(records, worker, state_dir)`.  \n"
    "- Inspect returned dict: `imported==5`, `skipped==0`.  \n"
    "- Re‑run the same call; should report `imported==0`, `skipped==5`.  \n"
    "*Outcome*: If the function behaves differently, stop the plan.\n"
    "\n"
    "---\n"
    "\n"
    "**7. Add test harness for resumable import**  \n"
    "*Goal*: Create a deterministic test that simulates a crash and verifies resume logic.  \n"
    "*Steps*  \n"
    "- Prepare records `[1..5]`.  \n"
    "- Instantiate `worker = SimulatedWorker(crash_on=3)`.  \n"
    "- Run `run_import(records, worker, state_dir)` → expect `WorkerCrash`.  \n"
    "- Verify that `worker.imported` contains `[1,2]` (records before crash).  \n"
    "- Verify checkpoint file contains `2`.  \n"
    "- Verify `seen_ids.json` contains `[1,2]`.  \n"
    "- Re‑run `run_import(records, worker, state_dir)` (worker now with no crash).  \n"
    "- Expect `imported==3` (records 3,4,5), `skipped==0`.  \n"
    "- Final checkpoint cleared.  \n"
    "- Run again → `imported==0`, `skipped==5`.  \n"
    "*Outcome*: If any assertion fails, the import logic is wrong.\n"
    "\n"
    "---\n"
    "\n"
    "**8. Draft modifications to `importer.run_import`**  \n"
    "*Goal*: Write a high‑level plan of changes (not code) that will make the function resumable, dedupe‑protected, and progress‑reporting compliant.  \n"
    "*Responsibilities*  \n"
    "- **Checkpoint Manager**: owns `checkpoint.json`; reads initial position, updates after each record, clears at completion.  \n"
    "- **Dedupe Manager**: owns `seen_ids.json`; queries before worker call, marks after successful import.  \n"
    "- **Progress Tracker**: instantiated once per run; reports after each record.  \n"
    "- **Worker Wrapper**: responsible for calling `worker(record)` and catching `WorkerCrash`.  \n"
    "- **Integrator**: coordinates the loop, passes positions, aggregates counters, returns summary.  \n"
    "*Dependencies*  \n"
    "- The **Checkpoint Manager** depends on the path; must be initialized before loop.  \n"
    "- The **Dedupe Manager** must load before loop.  \n"
    "- The **Progress Tracker** uses `total = len(records)`; must be created after `records` known.  \n"
    "- The **Worker Wrapper** must not modify checkpoint or dedupe state on crash.  \n"
    "*Recovery Strategy*  \n"
    "- If checkpoint file missing → start at 0.  \n"
    "- If dedupe file missing → empty set.  \n"
    "- If checkpoint file corrupted → ignore and start at 0 (log warning).  \n"
    "- If any file write fails → raise exception; caller can retry.  \n"
    "- If `worker(record)` throws any exception other than `WorkerCrash` → propagate (import aborts).  \n"
    "\n"
    "---\n"
    "\n"
    "**9. Integration order**  \n"
    "1. **Initialize**  \n"
    "   - Load checkpoint position.  \n"
    "   - Load dedupe registry.  \n"
    "   - Create progress tracker with total.  \n"
    "2. **Process loop**  \n"
    "   - For each record index `i` starting at `position`:  \n"
    "     - If `dedupe.seen(record.id)`: increment skipped counter, skip.  \n"
    "     - Else: call `worker(record)` inside try/except.  \n"
    "       - On `WorkerCrash`: break loop and propagate.  \n"
    "       - On success: `dedupe.mark(record.id)`.  \n"
    "     - Increment processed counter.  \n"
    "     - `checkpoint.save(i+1)`.  \n"
    "     - `progress.report(processed)`.  \n"
    "3. **Finalize**  \n"
    "   - If loop completed all records: `checkpoint.clear()`.  \n"
    "   - Return summary dict.  \n"
    "\n"
    "---\n"
    "\n"
    "**10. Acceptance checks**  \n"
    "- **Determinism**: Running the same test twice without changing inputs produces identical outcomes.  \n"
    "- **Resumability**: After a simulated crash, re‑running starts exactly from the crashed record.  \n"
    "- **Duplicate protection**: Re‑running the same batch after completion reports all records skipped and none imported.  \n"
    "- **Progress reporting**: `on_progress` callback receives correct event sequence; percent values match formula.  \n"
    "- **State persistence**: `checkpoint.json` and `seen_ids.json` survive process restarts.  \n"
    "\n"
    "---"
)

# ---------------------------------------------------------------------------------------------------------------
# Synthetic plans in the formats the reader must tolerate.
ATX_TEAM_PLAN = """# Plan for resumable imports

The team has three owners.

## Assignment 1: Storage layer
Own `store.py`. Add a jobs table with a unique import key.

### Checks
Run tests/test_store.py and hand off the store API.

## Assignment 2: Importer
Own `importer.py`. Use the store API and skip duplicate keys.

## Assignment 3: Progress reporting
Own `progress.py`. Report processed and total rows for each job.

## Integration order and acceptance checks
1. Assignment 1
2. Assignment 3
3. Assignment 2
All public tests pass.
"""

BOLD_TEAM_PLAN = """**Team plan**

**Worker A – Parser**
Write `parser.py` with `parse_line(text)` and run its tests.

**Worker B – CLI**
Write `cli.py` whose `main()` calls `parse_line` for every input line.

**Integration order**
Worker A, then Worker B.
"""

NUMBERED_TEAM_PLAN = """1. **Parser owner**
**Goal**
Implement parse_line in parser.py so it returns typed records.
**Checks**
Run the parser tests and hand off the record format.

2. **CLI owner**
**Goal**
Implement main() in cli.py using parse_line from parser.py.
**Checks**
Run the CLI tests.

**Integration order**
1. CLI owner – agree on the interface first.
2. Parser owner
"""

LABELLED_TEAM_PLAN = """Assignment 1: Data model
Create models.py with the Job dataclass and its validation rules.

Assignment 2: Importer
Create importer.py that builds Job objects from CSV rows.

Integration order: Assignment 1 first, then Assignment 2.
Acceptance checks: the public pytest suite passes.
"""

WORKER_DASH_PLAN = """Worker A - Schema owner
Define the shared record schema in schema.py and document every field.

Worker B - Reader owner
Implement reader.py against the schema and keep the public names unchanged.
"""

FENCED_PLAN = """## Assignment 1: Setup script
Write run.sh with these lines:
```bash
# install dependencies
pip install -e .
```

## Assignment 2: Documentation
Update README.md so it explains how to run run.sh and the tests.
"""

SINGLE_WORKER_PLAN = """# Fix the cache expiry bug
## Goal
Make get() treat now >= expires_at as expired.
## Steps
Edit ttl_cache.py and keep the public API unchanged.
## Checks
Run pytest until every test passes.
"""

CONTAINER_PLAN = """# Plan
## Overview
Two owners share the record format.
## Assignments
### Parser owner
Implement parser.py and run its tests before handing off.
### CLI owner
Implement cli.py on top of the parser and run the CLI tests.
## Integration order
Parser owner, then CLI owner.
"""

NO_HEADING_PLAN = """Please fix the bug in the parser and then update the CLI.

1. Inspect parser.py.
2. Change the CLI to use it.
3. Run the tests.
"""

UNORDERED_PLAN = """## Store owner
Implement the store module and its persistence rules for jobs.

## API owner
Implement the HTTP handlers that call the store for every request.

## Reviewer
Read both modules, run every public test and fix integration issues.

## Integration order
1. API owner
2. Store owner
"""


def _assert_exact_briefs(plan) -> None:
    for assignment in plan.assignments:
        assert assignment.brief == assignment.brief.strip("\n")
        assert assignment.brief in plan.plan_text
        lines = plan.plan_text.split("\n")
        assert assignment.heading.split()[-1].strip("`*") in lines[assignment.source_line - 1]


# ---------------------------------------------------------------------------------------------------------------
# plan_reader on real plans


def test_real_high_plan_without_headings_fails_without_manufacturing() -> None:
    plan = parse_plan(EXP7_HIGH_AP_D03)
    assert plan.parse_method == PARSE_FAILED
    assert plan.assignments == []
    assert plan.dispatch_order == []
    assert any("no recognizable assignment headings" in w for w in plan.warnings)


def test_real_low_plan_numbered_bold_headings_keep_exact_briefs() -> None:
    plan = parse_plan(EXP7_LOW_AP_H05)
    assert plan.parse_method == PARSE_NUMBERED
    assert [a.heading for a in plan.assignments] == [
        "1. Repository Inspection",
        "2. Determine Agent Allocation",
        "3. Agent A – `retry_policy.py`",
        "4. Agent B – `executor_dag.py`",
        "5. Verification",
        "6. Integration",
    ]
    _assert_exact_briefs(plan)
    agent_a = plan.assignments[2].brief
    assert agent_a.startswith("   - Implement `compute_backoff(exc, attempt, max_retries, base_delay, max_delay)`")
    assert agent_a.endswith("but do not alter existing tests.  ")
    # The bold-only closing line stays inside the last brief; quoted bold labels never become assignments.
    assert plan.assignments[-1].brief.endswith("**End of prompt**")
    assert [s["heading"] for s in plan.other_sections] == ["Prompt for the coding agent", "Instructions"]
    assert plan.other_sections[0]["text"].startswith("> **Goal**")
    assert plan.dispatch_order == [0, 1, 2, 3, 4, 5]
    assert plan.dispatch_order_method == ORDER_PLAN
    assert plan.integration_order is None


def test_real_low_plan_bold_title_is_not_an_assignment() -> None:
    plan = parse_plan(EXP7_LOW_AP_H08)
    assert plan.parse_method == PARSE_BOLD
    assert [a.heading for a in plan.assignments] == ["Instructions to the agent"]
    brief = plan.assignments[0].brief
    assert brief.startswith("1. **Inspect** the repository")
    assert brief.endswith("let it execute the plan.")
    assert plan.other_sections[0]["kind"] == "title"
    assert plan.other_sections[0]["text"].startswith("> **Goal**: Fix the three modules")
    assert any("document title" in w for w in plan.warnings)
    assert any("only one assignment in a long plan" in w for w in plan.warnings)


def test_real_low_plan_quoted_code_block_is_not_split() -> None:
    plan = parse_plan(EXP7_LOW_AP_H04)
    assert plan.parse_method == PARSE_BOLD
    assert len(plan.assignments) == 1
    assert plan.assignments[0].heading == "Prompt for the coding agent"
    assert "# Inspect repository" in plan.assignments[0].brief
    assert plan.assignments[0].brief.endswith("needed during implementation.")
    _assert_exact_briefs(plan)


def test_real_numbered_plan_keeps_integration_list_items_out_of_assignments() -> None:
    text = EXP8_LOW_IMPORT_PLAN
    headings = [line.strip().strip("*") for line in text.split("\n") if line.startswith("**") and line.strip()]
    assert len(headings) == 10 and headings[8] == "9. Integration order"

    def section(index: int) -> str:
        start = text.index(f"**{headings[index]}**  \n") + len(f"**{headings[index]}**  \n")
        stop = text.index(f"**{headings[index + 1]}**") if index + 1 < len(headings) else len(text)
        return text[start:stop].strip("\n")

    plan = parse_plan(text)
    assert plan.parse_method == PARSE_NUMBERED
    assert [a.heading for a in plan.assignments] == headings[:8]
    assert [a.brief for a in plan.assignments] == [section(i) for i in range(8)]
    assert plan.integration_order == section(8) and plan.integration_order.startswith("1. **Initialize**")
    assert plan.acceptance_checks == section(9) and plan.acceptance_checks.startswith("- **Determinism**")
    assert plan.dispatch_order == list(range(8))

    # The plan's own heading form decides the tier: "1. **Step**" list items inside "**N. Title**" briefs stay text.
    steps = parse_plan("**1. Parser owner**\n1. **Inspect parser.py**\n2. **Edit parse_line**\n\n"
                       "**2. CLI owner**\n1. **Wire main() to the parser**\n")
    assert [a.heading for a in steps.assignments] == ["1. Parser owner", "2. CLI owner"]
    assert steps.assignments[0].brief == "1. **Inspect parser.py**\n2. **Edit parse_line**"


# ---------------------------------------------------------------------------------------------------------------
# plan_reader on synthetic formats


def test_atx_plan_with_title_nested_subheading_and_combined_final_section() -> None:
    plan = parse_plan(ATX_TEAM_PLAN)
    assert plan.parse_method == PARSE_ATX
    assert [a.heading for a in plan.assignments] == [
        "Assignment 1: Storage layer", "Assignment 2: Importer", "Assignment 3: Progress reporting"]
    assert [a.source_line for a in plan.assignments] == [5, 11, 14]
    assert plan.assignments[0].brief == (
        "Own `store.py`. Add a jobs table with a unique import key.\n\n### Checks\n"
        "Run tests/test_store.py and hand off the store API.")
    expected = "1. Assignment 1\n2. Assignment 3\n3. Assignment 2\nAll public tests pass."
    assert plan.integration_order == expected
    assert plan.acceptance_checks == expected
    assert plan.other_sections == [{"heading": "Plan for resumable imports", "kind": "title",
                                    "text": "The team has three owners.", "source_line": 1}]
    assert plan.dispatch_order == [0, 2, 1]
    assert plan.dispatch_order_method == ORDER_MENTIONS
    _assert_exact_briefs(plan)


def test_bold_plan_with_labels_and_bold_integration_order() -> None:
    plan = parse_plan(BOLD_TEAM_PLAN)
    assert plan.parse_method == PARSE_BOLD
    assert [a.heading for a in plan.assignments] == ["Worker A – Parser", "Worker B – CLI"]
    assert plan.integration_order == "Worker A, then Worker B."
    assert plan.other_sections[0]["heading"] == "Team plan"
    assert plan.dispatch_order == [0, 1]
    assert plan.dispatch_order_method == ORDER_PLAN  # mentions agree with plan order
    _assert_exact_briefs(plan)


def test_numbered_plan_keeps_bold_sub_labels_inside_briefs() -> None:
    plan = parse_plan(NUMBERED_TEAM_PLAN)
    assert plan.parse_method == PARSE_NUMBERED
    assert [a.heading for a in plan.assignments] == ["1. Parser owner", "2. CLI owner"]
    assert plan.assignments[1].brief == (
        "**Goal**\nImplement main() in cli.py using parse_line from parser.py.\n**Checks**\nRun the CLI tests.")
    assert plan.acceptance_checks is None
    assert plan.integration_order.startswith("1. CLI owner")
    assert plan.dispatch_order == [1, 0]
    assert plan.dispatch_order_method == ORDER_MENTIONS


def test_bold_brief_field_sub_sections_stay_inside_their_assignment() -> None:
    from experiments.local_adaptive.ownership import files_line

    # A real High replan (J51) wrote bold assignment titles and the same bold brief fields under each of them.
    text = ("**Worker 1 – Parser**\n\n**Goal**\nImplement parse_line in parser.py.\n\n**What it owns**\n- parse_line\n\n"
            "**How to check**\nRun the parser tests.\n\n**Files you may change**\n`parser.py`\n\n"
            "**Worker 2 – CLI**\n\n**Goal**\nImplement main() in cli.py.\n\n**What it owns**\n- main\n\n"
            "**How to check**\nRun the CLI tests.\n\n**Files you may change**\n`cli.py`\n")
    plan = parse_plan(text)
    assert plan.parse_method == PARSE_BOLD
    assert [a.heading for a in plan.assignments] == ["Worker 1 – Parser", "Worker 2 – CLI"]
    assert plan.assignments[0].brief.startswith("**Goal**\nImplement parse_line in parser.py.")
    assert [files_line(a.brief) for a in plan.assignments] == ["`parser.py`", "`cli.py`"]
    # Generic-looking titles that are not brief fields stay assignments.
    titled = parse_plan("**Parser**\nWrite parser.py.\n\n**Tests**\nWrite tests/test_parser.py.\n")
    assert [a.heading for a in titled.assignments] == ["Parser", "Tests"]


def test_labelled_lines_with_inline_final_sections() -> None:
    plan = parse_plan(LABELLED_TEAM_PLAN)
    assert plan.parse_method == PARSE_LABELLED
    assert [a.heading for a in plan.assignments] == ["Assignment 1: Data model", "Assignment 2: Importer"]
    assert plan.assignments[1].brief == "Create importer.py that builds Job objects from CSV rows."
    assert plan.integration_order == "Assignment 1 first, then Assignment 2."
    assert plan.acceptance_checks == "the public pytest suite passes."
    assert plan.dispatch_order == [0, 1]

    dashed = parse_plan(WORKER_DASH_PLAN)
    assert dashed.parse_method == PARSE_LABELLED
    assert [a.heading for a in dashed.assignments] == ["Worker A - Schema owner", "Worker B - Reader owner"]
    assert dashed.dispatch_order_method == ORDER_PLAN
    assert any("no integration order" in w for w in dashed.warnings)


def test_fenced_code_comments_are_not_headings() -> None:
    plan = parse_plan(FENCED_PLAN)
    assert plan.parse_method == PARSE_ATX
    assert [a.heading for a in plan.assignments] == ["Assignment 1: Setup script", "Assignment 2: Documentation"]
    assert "# install dependencies" in plan.assignments[0].brief


def test_single_worker_plan_with_sub_sections_is_not_split() -> None:
    plan = parse_plan(SINGLE_WORKER_PLAN)
    assert plan.parse_method == PARSE_ATX
    assert [a.heading for a in plan.assignments] == ["Fix the cache expiry bug"]
    assert plan.assignments[0].brief.startswith("## Goal\nMake get()")
    assert plan.assignments[0].brief.endswith("Run pytest until every test passes.")
    assert plan.dispatch_order == [0]


def test_container_heading_is_skipped_and_lower_level_owners_dispatched() -> None:
    plan = parse_plan(CONTAINER_PLAN)
    assert plan.parse_method == PARSE_ATX
    assert [a.heading for a in plan.assignments] == ["Parser owner", "CLI owner"]
    assert [s["heading"] for s in plan.other_sections] == ["Plan", "Overview", "Assignments"]
    assert plan.integration_order == "Parser owner, then CLI owner."
    assert plan.dispatch_order == [0, 1]


def test_no_headings_and_empty_plans_fail() -> None:
    for text in (NO_HEADING_PLAN, "", "   \n\n"):
        plan = parse_plan(text)
        assert plan.parse_method == PARSE_FAILED
        assert plan.assignments == []
        assert plan.warnings


def test_dispatch_order_from_ordered_list_is_deterministic_and_complete() -> None:
    plan = parse_plan(UNORDERED_PLAN)
    assert [a.heading for a in plan.assignments] == ["Store owner", "API owner", "Reviewer"]
    # The unlisted reviewer keeps its place right after its plan predecessor (the API owner).
    assert plan.dispatch_order == [1, 2, 0]
    assert plan.dispatch_order_method == ORDER_MENTIONS
    assert any("not mentioned" in w for w in plan.warnings)
    again = parse_plan(UNORDERED_PLAN)
    assert again.to_dict() == plan.to_dict()

    # Bare numbers in prose are never mapped to plan positions.
    positional = parse_plan(UNORDERED_PLAN.replace("1. API owner\n2. Store owner", "Step 3 runs after 1 → 2."))
    assert positional.dispatch_order == [0, 1, 2]
    assert positional.dispatch_order_method == ORDER_PLAN
    assert NOT_MACHINE_READABLE in positional.warnings


REAL_HIGH_ORDER_PLAN = """## 1. RepoScan
Inspect the repository layout, list the modules and public tests, and hand off a short map.

## 2. ConfigLoader
Implement config.py so the importer can read its settings; keep the public names from the request.

## 3. Importer
Implement importer.py with duplicate protection and resumable checkpoints.

## 4. ProgressReporter
Implement progress.py so the importer can report processed and total rows.

## 5. Integration
Wire config, importer and progress together in app.py and resolve interface mismatches.

## 6. Tests
Run the whole public test suite and fix the failures that remain.

## 7. SchemaCheck
Check that every stored record matches the schema in schema.py.

## 8. Documentation
Update README.md with the new import commands.

## Integration Order
1. **RepoScan**
2. **ConfigLoader**
3. **Importer**
4. **ProgressReporter**
5. **Integration**
6. **Tests**

SchemaCheck and Documentation follow once Tests pass.
"""


def test_generic_single_word_names_in_integration_order_regression() -> None:
    plan = parse_plan(REAL_HIGH_ORDER_PLAN)
    assert [a.heading for a in plan.assignments][4:6] == ["5. Integration", "6. Tests"]
    assert plan.dispatch_order == [0, 1, 2, 3, 4, 5, 6, 7]
    assert plan.dispatch_order_method == ORDER_PLAN
    assert not any("not mentioned" in w for w in plan.warnings)

    reordered = parse_plan(REAL_HIGH_ORDER_PLAN.replace(
        "1. **RepoScan**\n2. **ConfigLoader**\n3. **Importer**\n4. **ProgressReporter**\n5. **Integration**\n"
        "6. **Tests**\n\nSchemaCheck and Documentation follow once Tests pass.",
        "1. **ConfigLoader**\n2. **RepoScan**\n3. **Integration**\n4. **Tests**"))
    # "**Integration**" / "**Tests**" name their assignments although the words are generic, and unlisted
    # assignments stay right after their plan predecessors instead of moving to the end.
    assert reordered.dispatch_order == [1, 2, 3, 0, 4, 5, 6, 7]
    assert reordered.dispatch_order_method == ORDER_MENTIONS


WORKERS_ABC = """## Worker A – Schema
Define the record schema in schema.py and hand off the field list.

## Worker B – Reader
Implement reader.py on top of the schema and run the reader tests.

## Worker C – Integration
Wire reader and schema together in app.py and run every public test.

## Integration order
{order}
"""


@pytest.mark.parametrize("order", [
    "Worker C integrates the outputs of Worker A and Worker B, so run A and B first (in any order), then C.",
    "1. Worker C\n2. Worker A\n3. Worker C",  # repeated assignment
    "1. Worker A and Worker B in parallel\n2. Worker C",  # one item names two assignments
    "1. Workers A and B\n2. Worker C",
    "1. Worker B\n2. Run every public test",  # an item that names no assignment
    "1. Worker B\n2. Worker A\n\nWorker C goes before both.",  # prose orders an unlisted assignment
])
def test_ambiguous_integration_order_keeps_plan_order(order: str) -> None:
    plan = parse_plan(WORKERS_ABC.format(order=order))
    assert plan.dispatch_order == [0, 1, 2]
    assert plan.dispatch_order_method == ORDER_PLAN
    assert NOT_MACHINE_READABLE in plan.warnings


@pytest.mark.parametrize("order, expected", [
    ("1. Worker B\n2. Worker A\n3. Worker C", [1, 0, 2]),
    ("- **Worker B – Reader** (needs the schema)\n- Worker A – Schema\n- Worker C", [1, 0, 2]),
    ("Worker B -> Worker A -> Worker C", [1, 0, 2]),
    ("Order: B → A → C", [1, 0, 2]),
    ("Step 1: Worker B defines the reader interface.\nStep 2: Worker A builds the schema.\n"
     "Step 3: Worker C wires everything together.", [1, 0, 2]),
])
def test_machine_readable_integration_order_reorders(order: str, expected: list[int]) -> None:
    plan = parse_plan(WORKERS_ABC.format(order=order))
    assert plan.dispatch_order == expected
    assert plan.dispatch_order_method == ORDER_MENTIONS
    assert NOT_MACHINE_READABLE not in plan.warnings


def test_assignment_references_in_prose_never_reorder() -> None:
    plan = parse_plan("## Assignment 1: Progress reporter\nImplement progress.py and its tests.\n\n"
                      "## Assignment 2: Importer\nImplement importer.py using the progress reporter.\n\n"
                      "## Integration order\nThe importer (Assignment 2) depends on the progress reporter, so "
                      "Assignment 1 must be finished first; then Assignment 2.\n")
    assert plan.dispatch_order == [0, 1]
    assert NOT_MACHINE_READABLE in plan.warnings

    # "Step N" is an order marker, never a reference to the Nth assignment.
    steps = parse_plan("## Worker A – Reader\nImplement reader.py against the schema.\n\n"
                       "## Worker B – Schema\nDefine schema.py and hand off the field list.\n\n"
                       "## Integration order\nStep 1: Worker B…\nStep 2: Worker A…\n")
    assert steps.dispatch_order == [1, 0]
    assert steps.dispatch_order_method == ORDER_MENTIONS


PHASED_PLAN = """# Plan

## Phase 1 - Components
Both workers can start immediately.

### Worker A
Implement the parser in parser.py and run its tests.

### Worker B
Implement the formatter in formatter.py and run its tests.

## Phase 2 - Integration

### Worker C
Wire parser and formatter together in cli.py and run every public test.
"""


def test_phase_grouped_workers_are_separate_assignments() -> None:
    plan = parse_plan(PHASED_PLAN)
    assert [a.heading for a in plan.assignments] == ["Worker A", "Worker B", "Worker C"]
    assert plan.assignments[1].brief == "Implement the formatter in formatter.py and run its tests."
    assert [(s["kind"], s["heading"]) for s in plan.other_sections] == [
        ("title", "Plan"), ("group", "Phase 1 - Components"), ("group", "Phase 2 - Integration")]
    assert any("grouping heading" in w for w in plan.warnings)

    merged = parse_plan("## Build both parts\nShared intro.\n### Worker A\nParser work in parser.py.\n"
                        "### Worker B\nFormatter work in formatter.py.\n## Wrap up\nRun the tests and report.\n")
    assert [a.heading for a in merged.assignments] == ["Build both parts", "Wrap up"]
    assert any("look like assignments ['Worker A', 'Worker B']" in w for w in merged.warnings)


def test_duplicate_and_short_briefs_are_warned_not_merged() -> None:
    plan = parse_plan("## Worker\nDo the parser.\n\n## Worker\nDo the CLI part of the request carefully.\n")
    assert len(plan.assignments) == 2
    assert any("duplicate assignment headings" in w for w in plan.warnings)
    assert any("very short brief" in w for w in plan.warnings)


def test_parsed_plan_round_trips_through_dict() -> None:
    plan = parse_plan(ATX_TEAM_PLAN)
    assert parsed_plan_from_dict(plan.to_dict()) == plan


# ---------------------------------------------------------------------------------------------------------------
# Orchestration fakes (no model, no Ollama, no GPU)

TEST_ROOT = SANDBOX_ROOT / "_pytest_orchestration"
PLANNER = RoleConfig(role="planner", model="gpt-oss:20b", think="high", num_ctx=32768, num_predict=16384)
WORKER = RoleConfig(role="worker", model="qwen2.5-coder:7b", num_ctx=16384, num_predict=2048)

CALC_STUB = "def add(a, b):\n    raise NotImplementedError\n\n\ndef mul(a, b):\n    raise NotImplementedError\n"
CALC_MUL_ONLY = "def add(a, b):\n    raise NotImplementedError\n\n\ndef mul(a, b):\n    return a * b\n"
CALC_ADD_ONLY = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    raise NotImplementedError\n"
CALC_GOOD = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
CALC_TESTS = ("from calc import add, mul\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
              "def test_mul():\n    assert mul(2, 3) == 6\n")
TASK = TaskFixture(
    id="T-CALC", split="dev", category="decomposable", title="Calculator",
    request="Implement add(a, b) and mul(a, b) in calc.py.",
    files={"calc.py": CALC_STUB, "test_calc.py": CALC_TESTS}, public_test_paths=("test_calc.py",),
    hidden_tests={"test_hidden_calc.py": "from calc import add\n\n\ndef test_hidden():\n    assert add(-1, 1) == 0\n"},
)

TEAM_PLAN = """# Plan

## Adder
Implement add(a, b) in calc.py so it returns the sum of both numbers.

## Multiplier
Implement mul(a, b) in calc.py so it returns the product of both numbers.

## Verifier
Run the public tests, inspect calc.py and fix anything that still fails.

## Integration order
1. Multiplier
2. Adder
3. Verifier
"""
ADDER_PLAN = """## Adder
Implement add(a, b) in calc.py so it returns the sum, then run the public tests.
"""
REPLAN = """## Multiplier repair
Implement mul(a, b) in calc.py; keep add(a, b) unchanged and rerun the public tests.
"""


@dataclass
class FakeWorkerSettings:
    max_turns: int = 5
    allow_delegate: bool = False


class SimulatedInterrupt(BaseException):
    """Stands in for a crash / Ctrl-C between checkpoints."""


class FakeChat:
    """Scripted chat_fn keyed by role: planner, clarifier and replanner texts, plus worker replies.

    A scripted reply is a text or `(text, stop_class)`; non stop/length classes simulate runtime failures.
    """

    def __init__(self, plans: list[Any] | None = None, clarify: list[Any] | None = None,
                 replans: list[Any] | None = None, worker_stop: str = "stop", checks: list[Any] | None = None,
                 decisions: list[Any] | None = None, requests: list[Any] | None = None,
                 diagnoses: list[Any] | None = None) -> None:
        self.texts = {"plan": list(plans or []), "clarify": list(clarify or []), "replan": list(replans or []),
                      "checks": list(checks or []), "decide": list(decisions or []),
                      "request": list(requests or []), "diagnose": list(diagnoses or [])}
        self.worker_stop = worker_stop
        self.calls: list[tuple[str, RoleConfig, str]] = []

    def __call__(self, cfg: RoleConfig, messages: list[dict[str, Any]], **kwargs: Any) -> StreamResult:
        prompt = str(messages[-1]["content"])
        if cfg.role == "worker":
            kind, text = "worker", ("DONE\nworked", self.worker_stop)
        elif cfg.role == "check_writer":
            kind, text = "checks", self.texts["checks"].pop(0)
        elif cfg.role == "request_tester":
            kind, text = "request", self.texts["request"].pop(0)
        elif cfg.role == "diagnoser":
            kind, text = "diagnose", self.texts["diagnose"].pop(0)
        elif cfg.role == "decider":
            assert kwargs["response_format"]["required"] == ["rule", "calculation", "value"]
            kind, text = "decide", self.texts["decide"].pop(0)
        elif prompt.startswith("Restate the plan below"):
            kind, text = "clarify", self.texts["clarify"].pop(0)
        elif "Your earlier plan was executed" in prompt:
            kind, text = "replan", self.texts["replan"].pop(0)
        else:
            kind, text = "plan", self.texts["plan"].pop(0)
        self.calls.append((kind, cfg, prompt))
        content, stop = text if isinstance(text, tuple) else (text, "stop")
        ok = stop in ("stop", "length")
        return StreamResult(ok=ok, role=cfg.role, model=cfg.model, stop_class=stop, content=content if ok or kind == "decide" else "",
                            done_reason=stop if ok else None, prompt_eval_count=11, eval_count=7,
                            error=None if ok else f"simulated {stop}")

    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.calls]


class FakeSwitcher:
    def __init__(self) -> None:
        self.order: list[str] = []
        self.released = 0

    def switch_to(self, cfg: RoleConfig) -> SwitchEvent:
        self.order.append(cfg.model)
        return SwitchEvent(target=cfg.model, ok=True, target_digest=f"sha256-{cfg.model}", load_ms=5.0)

    def release_all(self) -> list[dict[str, Any]]:
        self.released += 1
        return [{"name": "all", "ok": True}]


class FakeWorker:
    """Writes scripted files into the workspace and returns a WorkerSessionResult; calls chat_fn once."""

    def __init__(self, files: dict[str, dict[str, str]] | None = None, statuses: dict[str, list[str]] | None = None,
                 on_call: Callable[[dict[str, Any]], None] | None = None, crash_on_call: int | None = None) -> None:
        self.files = files or {}
        self.statuses = statuses or {}
        self.on_call = on_call
        self.crash_on_call = crash_on_call
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kw: Any) -> WorkerSessionResult:
        assignment = kw["assignment"]
        if self.crash_on_call is not None and len(self.calls) + 1 == self.crash_on_call:
            raise SimulatedInterrupt("crash during a worker session")
        previous = sum(1 for c in self.calls if c["heading"] == assignment.heading)
        self.calls.append({**kw, "heading": assignment.heading, "brief": assignment.brief,
                           "handoff_ids": [h["session_id"] for h in kw["handoffs"]]})
        kw["chat_fn"](kw["cfg"], [{"role": "user", "content": assignment.brief}], cancel_event=kw["cancel_event"])
        if self.on_call is not None:
            self.on_call(kw)
        written = self.files.get(assignment.heading, {})
        for rel, content in written.items():
            (Path(kw["workspace"]) / rel).write_text(content, encoding="utf-8")
        script = self.statuses.get(assignment.heading) or []
        status = script[previous] if previous < len(script) else "done"
        return WorkerSessionResult(
            session_id=kw["session_id"], assignment_index=assignment.index, heading=assignment.heading,
            model=kw["cfg"].model, model_digest=kw["model_digest"], status=status, turns_used=3, max_turns=5,
            changed_files=sorted(written), diffs={rel: f"+{rel}\n" for rel in written},
            handoff_note=f"note from {assignment.heading}", input_tokens=100, output_tokens=40,
            errors=["ran out of turns"] if status != "done" else [], system_prompt_version="w1",
        )


def fake_evaluate(task: TaskFixture, workspace: Path) -> SealedEvaluation:
    ok = (Path(workspace) / "calc.py").read_text(encoding="utf-8") == CALC_GOOD
    return SealedEvaluation(task_id=task.id, passed=ok, public={"all_passed": ok}, hidden={"all_passed": ok},
                            protected_ok=True)


@pytest.fixture
def sandbox() -> Any:
    root = TEST_ROOT / uuid.uuid4().hex[:10]
    root.mkdir(parents=True)
    yield root
    remove_tree(root)
    try:
        TEST_ROOT.rmdir()
    except OSError:
        pass


@pytest.fixture
def store(sandbox: Path) -> ExperimentStore:
    return ExperimentStore(sandbox / "exp8_test.db", sandbox / "raw")


def _run(store: ExperimentStore, sandbox: Path, *, arm: str = ARM_ADAPTIVE, chat: FakeChat | None = None,
         worker: FakeWorker | None = None, switcher: FakeSwitcher | None = None, planner: RoleConfig | None = PLANNER,
         task: Any = TASK, **kwargs: Any) -> dict[str, Any]:
    settings = kwargs.pop("settings", None) or RunSettings(arm=arm, worker=FakeWorkerSettings())
    return run_task(task, planner_cfg=planner, worker_cfg=WORKER, settings=settings, store=store,
                    chat_fn=chat or FakeChat(), switcher=switcher or FakeSwitcher(), worker_fn=worker or FakeWorker(),
                    evaluate_fn=fake_evaluate, workspace_root=sandbox / "ws", **kwargs)


def _step_keys(store: ExperimentStore, run_id: str) -> list[str]:
    return [step["step_key"] for step in store.list_steps(run_id)]


def _assert_calls_identified(store: ExperimentStore, run_id: str) -> None:
    calls = store.list_model_calls(run_id)
    assert calls
    for call in calls:
        assert call["role"] in ROLES
        assert call["model"] in (PLANNER.model, WORKER.model)
        assert call["digest"] == f"sha256-{call['model']}"
        assert call["effective_request"]["role_config_matches"] is True


# ---------------------------------------------------------------------------------------------------------------
# Orchestrator


def test_adaptive_run_dispatches_each_assignment_in_order_with_handoffs(store: ExperimentStore, sandbox: Path) -> None:
    chat, switcher = FakeChat(plans=[TEAM_PLAN]), FakeSwitcher()
    worker = FakeWorker(files={"Multiplier": {"calc.py": CALC_MUL_ONLY}, "Adder": {"calc.py": CALC_GOOD}})
    summary = _run(store, sandbox, chat=chat, worker=worker, switcher=switcher)

    assert summary["status"] == "completed"
    assert [c["heading"] for c in worker.calls] == ["Multiplier", "Adder", "Verifier"]
    plan = parse_plan(TEAM_PLAN)
    assert [c["brief"] for c in worker.calls] == [plan.assignments[i].brief for i in (1, 0, 2)]
    ids = [s["session_id"] for s in summary["sessions"]]
    assert len(set(ids)) == 3
    assert [c["handoff_ids"] for c in worker.calls] == [[], ids[:1], ids[:2]]
    assert all(c["cfg"] is WORKER and c["delegate_fn"] is None for c in worker.calls)
    assert [cfg for kind, cfg, _ in chat.calls if kind == "plan"] == [PLANNER]
    assert TASK.request in chat.calls[0][2]
    assert switcher.order == [PLANNER.model, WORKER.model] and switcher.released == 1

    round0 = summary["rounds"][0]
    assert round0["assignments"] == ["Adder", "Multiplier", "Verifier"]
    assert [s["source"] for s in round0["write_scopes"]] == ["policy_none"] * 3  # default policy: unrestricted
    assert all(c["write_scope"] is None and c["owner_map"] is None for c in worker.calls)
    assert round0["dispatch_order"] == [1, 0, 2] and round0["parse_method"] == PARSE_ATX
    assert round0["visible"] is True and round0["usable"] is True and round0["plan_text"] == TEAM_PLAN
    assert round0["prompt_version"] == "v1"
    assert summary["planner_effort"] == "high" and summary["worker_model"] == WORKER.model
    assert summary["task_category"] == "decomposable"
    assert summary["integration"][0]["all_passed"] is True
    assert summary["sealed"]["passed"] is True and summary["final_files"]["calc.py"] == CALC_GOOD
    session = summary["sessions"][0]
    for key in ("handoff_note", "round", "assignment_index", "attempt", "diffs", "input_tokens", "output_tokens",
                "turns_used", "system_prompt_version"):
        assert key in session
    assert session["diffs"] == {"calc.py": "+calc.py\n"} and session["host_changed_files"] == ["calc.py"]
    assert [t["section"] for t in summary["trace"]] == ["Multiplier", "Adder", "Verifier"]
    assert all(t["digest"] == f"sha256-{WORKER.model}" for t in summary["trace"])
    assert summary["tokens_by_role"]["planner"]["calls"] == 1 and summary["tokens_by_role"]["worker"]["calls"] == 3
    workspace = Path(summary["workspace_path"])
    assert PROJECT_ROOT.resolve() not in workspace.resolve().parents
    assert store.get_run(summary["run_id"])["summary"]["status"] == "completed"
    _assert_calls_identified(store, summary["run_id"])


@pytest.mark.parametrize("reply, failure", [(("## Partial", "length"), "length_truncated"),
                                            (("", "stop"), "empty_visible_answer")])
def test_unusable_planner_answer_stops_without_any_worker(store: ExperimentStore, sandbox: Path, reply: Any,
                                                          failure: str) -> None:
    chat, worker, switcher = FakeChat(plans=[reply]), FakeWorker(), FakeSwitcher()
    summary = _run(store, sandbox, chat=chat, worker=worker, switcher=switcher)
    assert summary["status"] == "planner_failed" and failure in summary["failure"]
    assert worker.calls == [] and chat.kinds() == ["plan"]
    assert switcher.order == [PLANNER.model]
    assert not [k for k in _step_keys(store, summary["run_id"]) if k.startswith(("worker", "switch:worker"))]
    assert summary["rounds"][0]["usable"] is False and summary["sessions"] == []


def test_unparseable_plan_is_clarified_by_the_same_planner(store: ExperimentStore, sandbox: Path) -> None:
    chat, worker = FakeChat(plans=[NO_HEADING_PLAN], clarify=[ADDER_PLAN]), FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    summary = _run(store, sandbox, chat=chat, worker=worker)
    assert summary["status"] == "completed"
    assert chat.kinds() == ["plan", "clarify", "worker"]
    assert all(cfg is PLANNER for kind, cfg, _ in chat.calls if kind != "worker")
    keys = _step_keys(store, summary["run_id"])
    assert keys.index("parse:0") < keys.index("clarify:0") < keys.index("parse:0:clarified")
    assert summary["rounds"][0]["clarification"]["usable"] is True
    assert summary["rounds"][0]["plan_text"] == NO_HEADING_PLAN
    assert [c["heading"] for c in worker.calls] == ["Adder"]
    assert {c["role"] for c in store.list_model_calls(summary["run_id"])} == {"planner", "clarifier", "worker"}

    no_clarify = _run(store, sandbox, chat=FakeChat(plans=[NO_HEADING_PLAN]), worker=(idle := FakeWorker()),
                      settings=RunSettings(clarify_on_parse_failure=False))
    assert no_clarify["status"] == "plan_unparseable" and idle.calls == []


def test_public_failure_triggers_replan_and_keeps_completed_work(store: ExperimentStore, sandbox: Path) -> None:
    chat, switcher = FakeChat(plans=[ADDER_PLAN], replans=[REPLAN]), FakeSwitcher()
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_ADD_ONLY, "NOTES.md": "adder notes\n"},
                               "Multiplier repair": {"calc.py": CALC_GOOD}})
    summary = _run(store, sandbox, chat=chat, worker=worker, switcher=switcher)

    assert summary["status"] == "completed" and summary["replans_used"] == 1
    assert [i["all_passed"] for i in summary["integration"]] == [False, True]
    assert switcher.order == [PLANNER.model, WORKER.model, PLANNER.model, WORKER.model]
    replan_prompt = next(prompt for kind, _, prompt in chat.calls if kind == "replan")
    for fragment in ("Adder", "Status: done", "calc.py", "note from Adder", "test_mul", ADDER_PLAN.strip()):
        assert fragment in replan_prompt
    assert "test_hidden" not in replan_prompt
    repair_call = worker.calls[-1]
    assert repair_call["heading"] == "Multiplier repair"
    assert repair_call["handoff_ids"] == [summary["sessions"][0]["session_id"], "host:integration:0"]
    assert "test_mul" in repair_call["handoffs"][-1]["note"]
    assert summary["final_files"]["NOTES.md"] == "adder notes\n"
    assert summary["rounds"][1]["kind"] == "replan" and summary["rounds"][1]["assignments"] == ["Multiplier repair"]
    keys = _step_keys(store, summary["run_id"])
    for key in ("switch:planner:1", "replan:1", "parse:1", "switch:worker:1", "worker:1:0:0", "integration:1"):
        assert key in keys
    _assert_calls_identified(store, summary["run_id"])


def test_worker_sessions_receive_the_round_team_view(store: ExperimentStore, sandbox: Path) -> None:
    inner = FakeWorker(files={"Multiplier": {"calc.py": CALC_MUL_ONLY}, "Adder": {"calc.py": CALC_GOOD}},
                       statuses={"Adder": ["turns_exhausted", "done"]})
    captured: list[tuple[str, Any]] = []

    def team_worker(*, team: list[dict[str, Any]] | None = None, **kw: Any) -> WorkerSessionResult:
        captured.append((kw["assignment"].heading, team))
        return inner(**kw)

    summary = _run(store, sandbox, chat=FakeChat(plans=[TEAM_PLAN]), worker=team_worker)
    assert summary["status"] == "completed"
    multiplier_done = team_item(1, "Multiplier", "done", "done", ["calc.py"])
    assert captured == [
        ("Multiplier", [team_item(1, "Multiplier", "current"), team_item(0, "Adder", "pending"),
                        team_item(2, "Verifier", "pending")]),
        ("Adder", [multiplier_done, team_item(0, "Adder", "current"), team_item(2, "Verifier", "pending")]),
        ("Adder", [multiplier_done, team_item(0, "Adder", "current"), team_item(2, "Verifier", "pending")]),
        ("Verifier", [multiplier_done, team_item(0, "Adder", "done", "done", ["calc.py"]),
                      team_item(2, "Verifier", "current")]),
    ]
    assert store.get_step(summary["run_id"], "worker:0:2:0")["payload"]["team"] == captured[-1][1]

    # Direct rounds get a one-item team; a worker_fn without a `team` parameter is called without it.
    strict_calls: list[str] = []

    def strict_worker(*, session_id: str, cfg: RoleConfig, workspace: Path, request: str, assignment: Any,
                      handoffs: list[dict[str, Any]], protected_paths: Any, settings: Any, chat_fn: Any,
                      transcript_path: Any, resume_transcript: Any, delegate_fn: Any, cancel_event: Any,
                      model_digest: Any) -> WorkerSessionResult:
        strict_calls.append(assignment.heading)
        (Path(workspace) / "calc.py").write_text(CALC_GOOD, encoding="utf-8")
        return WorkerSessionResult(session_id=session_id, assignment_index=assignment.index,
                                   heading=assignment.heading, model=cfg.model, model_digest=model_digest,
                                   status="done", turns_used=1, max_turns=5)

    direct = _run(store, sandbox, arm=ARM_DIRECT, planner=None, worker=strict_worker)
    assert direct["status"] == "completed" and strict_calls == [DIRECT_HEADING]
    payload = store.get_step(direct["run_id"], "worker:0:0:0")["payload"]
    assert payload["team"] == [team_item(0, DIRECT_HEADING, "current")] and payload["team_passed"] is False


SCOPED_PLAN = """## Adder
Owns: `calc.py`
Implement add(a, b) in calc.py and run the public tests.

## Multiplier
Owns: calc.py and test_calc.py
Implement mul(a, b) in calc.py and run the public tests.

## Verifier
Owns: nothing; review only.
Run the public tests and report the result.

## Integration order
1. Adder
2. Multiplier
3. Verifier
"""
SCOPED_REPLAN = """## Notes keeper
Owns: NOTES.md
Record the fix in NOTES.md and make the public tests pass.
"""


def test_plan_owns_write_scopes_follow_the_plan(store: ExperimentStore, sandbox: Path) -> None:
    inner = FakeWorker(files={"Adder": {"calc.py": CALC_ADD_ONLY, "NOTES.md": "notes\n"},
                              "Notes keeper": {"calc.py": CALC_GOOD, "NOTES.md": "fixed mul\n"}},
                       statuses={"Adder": ["turns_exhausted", "done"]})
    captured: list[tuple[str, Any, Any]] = []

    def scoped_worker(*, write_scope: list[str] | None = None, owner_map: dict[str, str] | None = None,
                      **kw: Any) -> WorkerSessionResult:
        captured.append((kw["assignment"].heading, write_scope, owner_map))
        return inner(**kw)

    settings = RunSettings(scope_policy="plan_owns", worker=FakeWorkerSettings())
    summary = _run(store, sandbox, chat=FakeChat(plans=[SCOPED_PLAN], replans=[SCOPED_REPLAN]), worker=scoped_worker,
                   settings=settings)
    assert summary["status"] == "completed" and summary["replans_used"] == 1
    owners = {"calc.py": "Adder / Multiplier"}
    assert captured == [
        ("Adder", ["calc.py"], owners), ("Adder", ["calc.py"], owners),  # the retry reuses the scope
        ("Multiplier", ["calc.py"], owners),  # protected test_calc.py is never owned
        ("Verifier", None, owners),  # names no existing file: unrestricted
        ("Notes keeper", ["NOTES.md"], {"NOTES.md": "Notes keeper"}),  # file created in round 0 is now owned
    ]
    rounds = summary["rounds"]
    assert [s["source"] for s in rounds[0]["write_scopes"]] == ["owns_field", "owns_field",
                                                                "unrestricted_no_owned_files"]
    assert rounds[1]["write_scopes"][0]["allowed_existing"] == ["NOTES.md"] and rounds[1]["scope_policy"] == "plan_owns"
    run_id = summary["run_id"]
    assert store.get_step(run_id, "parse:1")["payload"]["write_scopes"] == rounds[1]["write_scopes"]
    step = store.get_step(run_id, "worker:0:1:0")["payload"]
    assert (step["write_scope"], step["write_scope_source"], step["scope_passed"]) == (["calc.py"], "owns_field", True)
    assert [(s["write_scope"], s["write_scope_source"]) for s in summary["sessions"]] == [
        (["calc.py"], "owns_field"), (["calc.py"], "owns_field"), (["calc.py"], "owns_field"),
        (None, "unrestricted_no_owned_files"), (["NOTES.md"], "owns_field")]

    # Host-defined arms always get None, even under plan_owns.
    captured.clear()
    inner.files[DIRECT_HEADING] = {"calc.py": CALC_GOOD}
    direct = _run(store, sandbox, arm=ARM_DIRECT, planner=None, worker=scoped_worker,
                  settings=RunSettings(arm=ARM_DIRECT, scope_policy="plan_owns"))
    assert captured == [(DIRECT_HEADING, None, None)]
    assert direct["sessions"][0]["write_scope_source"] == "host_defined" and direct["rounds"][0]["write_scopes"] is None

    with pytest.raises(ValueError, match="scope policy"):
        _run(store, sandbox, settings=RunSettings(scope_policy="owners_only"))


def test_retry_keeps_the_planner_brief_verbatim(store: ExperimentStore, sandbox: Path) -> None:
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}, statuses={"Adder": ["turns_exhausted", "done"]})
    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=worker)
    original = parse_plan(ADDER_PLAN).assignments[0].brief
    first, second = (c["brief"] for c in worker.calls)
    assert first == original
    assert second.startswith(original + "\n\n" + PREVIOUS_ATTEMPT_HEADER)
    assert "turns_exhausted" in second and "ran out of turns" in second
    assert [s["attempt"] for s in summary["sessions"]] == [0, 1]
    stored = store.get_step(summary["run_id"], "parse:0")["payload"]["parsed"]["assignments"][0]["brief"]
    assert stored == original
    assert {"worker:0:0:0", "worker:0:0:1"} <= set(_step_keys(store, summary["run_id"]))


def test_resume_after_interruption_skips_completed_steps(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Multiplier": {"calc.py": CALC_MUL_ONLY}, "Adder": {"calc.py": CALC_GOOD}}
    crashed = FakeSwitcher()
    with pytest.raises(SimulatedInterrupt):
        _run(store, sandbox, chat=FakeChat(plans=[TEAM_PLAN]), worker=FakeWorker(files=files, crash_on_call=2),
             switcher=crashed, run_id="exp8_resume_case")
    assert store.get_run("exp8_resume_case")["status"] == "interrupted"
    assert store.get_step("exp8_resume_case", "worker:0:0:0")["status"] == "running"
    assert crashed.released == 1  # models are unloaded even when the run is interrupted

    chat, worker, switcher = FakeChat(), FakeWorker(files=files), FakeSwitcher()
    summary = _run(store, sandbox, chat=chat, worker=worker, switcher=switcher, run_id="exp8_resume_case", resume=True)
    assert summary["status"] == "completed" and summary["resumed"] is True
    assert "plan" not in chat.kinds()
    assert [c["heading"] for c in worker.calls] == ["Adder", "Verifier"]
    assert {"plan:0", "parse:0", "worker:0:1:0"} <= set(summary["skipped_steps"])
    assert switcher.order == [WORKER.model]
    assert "switch:worker:0:resume:0" in _step_keys(store, "exp8_resume_case")
    assert [s["heading"] for s in summary["sessions"]] == ["Multiplier", "Adder", "Verifier"]
    assert summary["integration"][0]["all_passed"] is True


def test_direct_arm_with_matched_generic_repair_round(store: ExperimentStore, sandbox: Path) -> None:
    switcher = FakeSwitcher()
    worker = FakeWorker(files={DIRECT_HEADING: {"calc.py": CALC_ADD_ONLY}, GENERIC_REPAIR_V1[0]: {"calc.py": CALC_GOOD}})
    summary = _run(store, sandbox, arm=ARM_DIRECT, planner=None, worker=worker, switcher=switcher)
    assert summary["status"] == "completed" and summary["repair_rounds_used"] == 1
    assert [(c["heading"], c["brief"]) for c in worker.calls] == [(DIRECT_HEADING, TASK.request), GENERIC_REPAIR_V1]
    assert worker.calls[1]["handoff_ids"][-1] == "host:integration:0"
    assert switcher.order == [WORKER.model, WORKER.model]
    assert summary["planner"] is None and summary["planner_effort"] is None
    assert [r["kind"] for r in summary["rounds"]] == ["direct", "generic_repair"]


def test_generic_team_arm_uses_the_fixed_team(store: ExperimentStore, sandbox: Path) -> None:
    chat = FakeChat()
    worker = FakeWorker(files={GENERIC_TEAM_V1[0][0]: {"calc.py": CALC_GOOD}})
    summary = _run(store, sandbox, arm=ARM_GENERIC_TEAM, planner=None, chat=chat, worker=worker)
    assert summary["status"] == "completed"
    assert [(c["heading"], c["brief"]) for c in worker.calls] == GENERIC_TEAM_V1
    assert chat.kinds() == ["worker"] * 3


def test_plan_replay_arm_dispatches_the_saved_plan(store: ExperimentStore, sandbox: Path) -> None:
    chat = FakeChat()
    worker = FakeWorker(files={"Multiplier": {"calc.py": CALC_MUL_ONLY}, "Adder": {"calc.py": CALC_GOOD}})
    saved = parse_plan(TEAM_PLAN)
    summary = _run(store, sandbox, arm=ARM_PLAN_REPLAY, planner=None, chat=chat, worker=worker, replay_plan=saved)
    assert summary["status"] == "completed" and "plan" not in chat.kinds()
    assert [c["heading"] for c in worker.calls] == ["Multiplier", "Adder", "Verifier"]
    assert summary["rounds"][0]["source"] == "replay"
    assert summary["rounds"][0]["dispatched_plan_sha256"] == saved.plan_sha256

    delegating = FakeWorker(files={"Multiplier": {"calc.py": CALC_MUL_ONLY}, "Adder": {"calc.py": CALC_GOOD}},
                            on_call=lambda kw: kw["delegate_fn"] and kw["delegate_fn"]("Adder", "Do the Adder part."))
    settings = RunSettings(arm=ARM_PLAN_REPLAY, worker=FakeWorkerSettings(), replay_dispatch="free_delegation",
                           scope_policy="plan_owns")
    free = _run(store, sandbox, planner=None, chat=FakeChat(), worker=delegating, replay_plan=saved, settings=settings)
    root, child = delegating.calls
    assert free["status"] == "completed" and root["heading"] == FREE_DELEGATION_HEADING
    assert root["brief"] == saved.plan_text and root["delegate_fn"] is not None and child["heading"] == "Adder"
    assert free["rounds"][0]["free_delegation"] is True and free["rounds"][0]["write_scopes"] is None
    with pytest.raises(ValueError, match="replay_dispatch"):
        _run(store, sandbox, settings=RunSettings(worker=FakeWorkerSettings(), replay_dispatch="free_delegation"))


def test_free_delegation_runs_one_root_session_with_recorded_children(store: ExperimentStore, sandbox: Path) -> None:
    def delegate_twice(kw: dict[str, Any]) -> None:
        if kw["delegate_fn"] is not None:
            for title in ("Multiplier", "Adder"):
                outcome = kw["delegate_fn"](title, f"Do the {title} part.")
                assert outcome["status"] == "done" and outcome["changed_files"] == ["calc.py"]

    worker = FakeWorker(files={"Multiplier": {"calc.py": CALC_MUL_ONLY}, "Adder": {"calc.py": CALC_GOOD}},
                        on_call=delegate_twice)
    summary = _run(store, sandbox, arm=ARM_FREE_DELEGATION, chat=FakeChat(plans=[TEAM_PLAN]), worker=worker)
    assert summary["status"] == "completed"
    root, first, second = worker.calls
    assert root["heading"] == FREE_DELEGATION_HEADING and root["brief"] == TEAM_PLAN
    assert root["settings"].allow_delegate is True and root["delegate_fn"] is not None
    assert first["settings"].allow_delegate is False and first["delegate_fn"] is None
    assert [first["session_id"], second["session_id"]] == [root["session_id"] + ".c1", root["session_id"] + ".c2"]
    assert second["handoff_ids"] == [first["session_id"]]
    keys = _step_keys(store, summary["run_id"])
    assert {"worker:0:0:0", "worker:0:0:0:child:1", "worker:0:0:0:child:2"} <= set(keys)
    root_entry = next(s for s in summary["sessions"] if s["session_id"] == root["session_id"])
    assert root_entry["children"] == [first["session_id"], second["session_id"]]
    assert root["team"] == [team_item(0, FREE_DELEGATION_HEADING, "current")]
    assert "team" not in first and "team" not in second  # helper sessions get no team view
    assert all(c["write_scope"] is None and c["owner_map"] is None for c in (root, first, second))
    assert store.get_step(summary["run_id"], "worker:0:0:0:child:1")["payload"]["write_scope_source"] == \
        "free_delegation_child"
    assert summary["rounds"][0]["assignments"] == ["Adder", "Multiplier", "Verifier"]
    _assert_calls_identified(store, summary["run_id"])


def test_invalid_configurations_are_refused(store: ExperimentStore, sandbox: Path) -> None:
    with pytest.raises(ValueError, match="outside the checkout"):
        run_task(TASK, planner_cfg=PLANNER, worker_cfg=WORKER, settings=RunSettings(), store=store,
                 chat_fn=FakeChat(), switcher=FakeSwitcher(), worker_fn=FakeWorker(),
                 workspace_root=PROJECT_ROOT / "results")
    with pytest.raises(ValueError, match="planner RoleConfig"):
        _run(store, sandbox, planner=None)
    with pytest.raises(ValueError, match="delegation"):
        _run(store, sandbox, settings=RunSettings(worker=FakeWorkerSettings(allow_delegate=True)))


def test_cancelled_run_dispatches_nothing(store: ExperimentStore, sandbox: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    worker = FakeWorker()
    summary = _run(store, sandbox, chat=FakeChat(plans=[TEAM_PLAN]), worker=worker, cancel_event=cancel)
    assert summary["status"] == "cancelled" and worker.calls == [] and summary["sealed"] is None


def test_planner_runtime_failure_is_a_resumable_error_not_a_planner_outcome(store: ExperimentStore,
                                                                            sandbox: Path) -> None:
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    first = _run(store, sandbox, chat=FakeChat(plans=[("", "stall")]), worker=worker, run_id="exp8_planner_stall")
    assert first["status"] == "error" and "stall" in first["failure"]
    assert first["sealed"] is None and worker.calls == []
    assert store.get_step("exp8_planner_stall", "plan:0")["status"] == "error"
    assert "evaluation" not in _step_keys(store, "exp8_planner_stall")

    chat, switcher = FakeChat(plans=[ADDER_PLAN]), FakeSwitcher()
    second = _run(store, sandbox, chat=chat, worker=worker, switcher=switcher, run_id="exp8_planner_stall",
                  resume=True)
    assert second["status"] == "completed" and chat.kinds() == ["plan", "worker"]
    assert switcher.order == [PLANNER.model, WORKER.model]
    assert second["sealed"]["passed"] is True

    for stop in ("http_error", "connection_error", "protocol_error", "ceiling"):
        assert _run(store, sandbox, chat=FakeChat(plans=[("", stop)]))["status"] == "error"


def test_runs_recorded_before_a_worker_setting_existed_stay_resumable(store: ExperimentStore, sandbox: Path) -> None:
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    _run(store, sandbox, chat=FakeChat(plans=[("", "stall")]), worker=worker, run_id="exp8_old_worker_settings")
    config = store.get_run("exp8_old_worker_settings")["config"]
    del config["settings"]["worker"]["allow_delegate"]  # as if recorded before the field was added
    store.update_run("exp8_old_worker_settings", config=config)
    resumed = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=worker,
                   run_id="exp8_old_worker_settings", resume=True)
    assert resumed["status"] == "completed"

    _run(store, sandbox, chat=FakeChat(plans=[("", "stall")]), run_id="exp8_changed_worker_settings")
    with pytest.raises(ValueError, match="settings differs"):  # a changed value is still refused
        _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), run_id="exp8_changed_worker_settings", resume=True,
             settings=RunSettings(worker=FakeWorkerSettings(max_turns=9)))


def test_worker_runtime_failure_is_not_locked_in_as_completed_work(store: ExperimentStore, sandbox: Path) -> None:
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_ADD_ONLY}}, statuses={"Adder": ["stalled"]})
    first = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN], worker_stop="stall"), worker=worker,
                 run_id="exp8_worker_stall")
    assert first["status"] == "error" and "worker:0:0:0" in first["failure"]
    assert first["sealed"] is None and len(worker.calls) == 1  # no retry attempt and no integration
    assert first["integration"] == []
    assert store.get_step("exp8_worker_stall", "worker:0:0:0")["status"] == "error"

    resumed = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    second = _run(store, sandbox, chat=FakeChat(), worker=resumed, run_id="exp8_worker_stall", resume=True)
    assert second["status"] == "completed"
    assert [c["session_id"] for c in resumed.calls] == ["exp8_worker_stall.r0.a0.t0"]  # same session re-run
    assert [s["status"] for s in second["sessions"]] == ["done"]
    assert second["sealed"]["passed"] is True

    # A stalled status without a runtime failure in the session's model calls stays a worker outcome (retried).
    plain = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}, statuses={"Adder": ["stalled", "done"]})
    third = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=plain)
    assert third["status"] == "completed" and [s["attempt"] for s in third["sessions"]] == [0, 1]


OOM_ERROR = 'HTTP 500: {"error":"an error was encountered while running the model: CUDA error: out of memory"}'


class FlakyChat(FakeChat):
    """FakeChat whose first `failures` calls of `role` end with a runtime error instead of the scripted reply."""

    def __init__(self, *args: Any, role: str, failures: int, error: str = OOM_ERROR, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fail_role, self.failures, self.error = role, failures, error

    def __call__(self, cfg: RoleConfig, messages: list[dict[str, Any]], **kwargs: Any) -> StreamResult:
        if cfg.role == self.fail_role and self.failures > 0:
            self.failures -= 1
            self.calls.append(("failed", cfg, str(messages[-1]["content"])))
            return StreamResult(ok=False, role=cfg.role, model=cfg.model, stop_class="http_error", error=self.error,
                                http_status=500)
        return super().__call__(cfg, messages, **kwargs)


def test_transient_runtime_failures_are_re_sent_unchanged_when_retries_are_enabled(store: ExperimentStore,
                                                                                   sandbox: Path) -> None:
    settings = RunSettings(runtime_retries=2, runtime_retry_wait_s=0, worker=FakeWorkerSettings())
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    chat = FlakyChat(plans=[ADDER_PLAN], role="worker", failures=2)
    summary = _run(store, sandbox, chat=chat, worker=worker, settings=settings)
    assert summary["status"] == "completed" and summary["sealed"]["passed"] is True
    assert chat.kinds() == ["plan", "failed", "failed", "worker"] and len(worker.calls) == 1
    assert all(cfg == WORKER for kind, cfg, _ in chat.calls if kind != "plan")  # the same request every time
    calls = store.list_model_calls(summary["run_id"], "worker:0:0:0")
    assert [c["response"]["stop_class"] for c in calls] == ["http_error", "http_error", "stop"]
    assert [c["effective_request"].get("runtime_retry") for c in calls] == [None, 1, 2]
    assert [(f["step_key"], f["retryable"]) for f in summary["runtime_failures"]] == [("worker:0:0:0", True)] * 2

    exhausted = _run(store, sandbox, chat=FlakyChat(plans=[ADDER_PLAN], role="worker", failures=3),
                     worker=FakeWorker(statuses={"Adder": ["model_error"]}), settings=settings)
    assert exhausted["status"] == "error" and len(exhausted["runtime_failures"]) == 3

    bad_request = FlakyChat(plans=[ADDER_PLAN], role="planner", failures=1, error='HTTP 400: {"error":"bad option"}')
    assert _run(store, sandbox, chat=bad_request, settings=settings)["status"] == "error"
    assert bad_request.kinds() == ["failed"]  # not transient: never re-sent
    default = FlakyChat(plans=[ADDER_PLAN], role="planner", failures=1)
    assert _run(store, sandbox, chat=default)["status"] == "error" and default.kinds() == ["failed"]  # off by default


def test_fit_output_budget_caps_planner_calls_to_the_context_left_after_the_prompt(store: ExperimentStore,
                                                                                  sandbox: Path) -> None:
    long_task = replace(TASK, request=TASK.request + " Keep the public behaviour of calc.py unchanged." * 1400)
    settings = RunSettings(output_budget="fit", worker=FakeWorkerSettings())
    chat = FakeChat(plans=[ADDER_PLAN])
    summary = _run(store, sandbox, chat=chat, task=long_task, settings=settings,
                   worker=FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}))
    assert summary["status"] == "completed"
    (prompt, sent), = [(p, cfg) for kind, cfg, p in chat.calls if kind == "plan"]
    call, = store.list_model_calls(summary["run_id"], "plan:0")
    budget = call["effective_request"]["output_budget"]
    assert budget["capped"] is True and sent.num_predict == budget["num_predict"] < PLANNER.num_predict
    assert budget["estimated_prompt_tokens"] >= len(prompt) / 3.5  # measured gpt-oss prompts: 3.5-4.4 chars/token
    assert budget["estimated_prompt_tokens"] + sent.num_predict <= PLANNER.num_ctx
    assert call["effective_request"]["role_config_matches"] is True
    assert [cfg for kind, cfg, _ in chat.calls if kind == "worker"] == [WORKER]  # workers keep their budget

    short = FakeChat(plans=[ADDER_PLAN])
    good = {"Adder": {"calc.py": CALC_GOOD}}
    assert _run(store, sandbox, chat=short, settings=settings, worker=FakeWorker(files=good))["status"] == "completed"
    assert [cfg for kind, cfg, _ in short.calls if kind == "plan"] == [PLANNER]  # room left: unchanged
    fixed = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), task=long_task, worker=FakeWorker(files=good))
    assert "output_budget" not in store.list_model_calls(fixed["run_id"], "plan:0")[0]["effective_request"]
    with pytest.raises(ValueError, match="output budget"):
        _run(store, sandbox, settings=RunSettings(output_budget="huge"))


def test_planner_resamples_resend_an_over_budget_plan_with_a_new_seed(store: ExperimentStore, sandbox: Path) -> None:
    from experiments.local_adaptive.orchestrator import PLANNER_RESAMPLE_SEED_STEP

    good = {"Adder": {"calc.py": CALC_GOOD}}
    settings = RunSettings(planner_resamples=1, worker=FakeWorkerSettings())
    chat = FakeChat(plans=[("", "length"), ADDER_PLAN], worker_stop="length")
    summary = _run(store, sandbox, chat=chat, settings=settings, worker=FakeWorker(files=good))
    assert summary["status"] == "completed" and summary["sealed"]["passed"] is True
    seed = PLANNER.sampling.seed or 0
    assert [cfg.sampling.seed for kind, cfg, _ in chat.calls if kind == "plan"] == [
        PLANNER.sampling.seed, seed + PLANNER_RESAMPLE_SEED_STEP]
    first, second = store.list_model_calls(summary["run_id"], "plan:0")
    assert (first["response"]["stop_class"], second["response"]["stop_class"]) == ("length", "stop")
    assert "planner_resample" not in first["effective_request"]
    assert second["effective_request"]["planner_resample"] == {
        "attempt": 1, "seed": seed + PLANNER_RESAMPLE_SEED_STEP, "configured_seed": PLANNER.sampling.seed,
        "previous_eval_count": 7}
    assert second["effective_request"]["role_config_matches"] is True  # only the seed differs
    assert chat.kinds().count("worker") == 1  # a worker reply that stopped at its limit is never resampled

    default = FakeChat(plans=[("", "length"), ADDER_PLAN])  # off by default: the first outcome stands
    assert _run(store, sandbox, chat=default)["status"] == "planner_failed" and default.kinds() == ["plan"]
    twice = FakeChat(plans=[("", "length"), ("", "length"), ADDER_PLAN])
    assert _run(store, sandbox, chat=twice, settings=settings)["status"] == "planner_failed"
    assert twice.kinds() == ["plan", "plan"]  # at most planner_resamples extra samples
    empty = FakeChat(plans=[("", "stop"), ADDER_PLAN])  # a natural stop without visible text is resampled too
    assert _run(store, sandbox, chat=empty, settings=settings, worker=FakeWorker(files=good))["status"] == "completed"
    assert empty.kinds()[:2] == ["plan", "plan"]
    with pytest.raises(ValueError, match="planner_resamples"):
        _run(store, sandbox, settings=RunSettings(planner_resamples=-1))


def test_plan_owns_shared_passes_files_no_assignment_owns_to_scoped_workers(store: ExperimentStore,
                                                                           sandbox: Path) -> None:
    task = replace(TASK, files={**TASK.files, "helpers.py": "def twice(x):\n    return 2 * x\n"})
    inner = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    captured: list[tuple[str, Any, Any]] = []

    def scoped_worker(*, write_scope: list[str] | None = None, shared_files: list[str] | None = None,
                      **kw: Any) -> WorkerSessionResult:
        captured.append((kw["assignment"].heading, write_scope, shared_files))
        return inner(**kw)

    settings = RunSettings(scope_policy="plan_owns_shared", worker=FakeWorkerSettings())
    summary = _run(store, sandbox, chat=FakeChat(plans=[SCOPED_PLAN]), worker=scoped_worker, settings=settings,
                   task=task)
    assert summary["status"] == "completed"
    assert captured == [("Adder", ["calc.py"], ["helpers.py"]), ("Multiplier", ["calc.py"], ["helpers.py"]),
                        ("Verifier", None, None)]  # an unrestricted assignment needs no shared list
    scopes = summary["rounds"][0]["write_scopes"]
    assert [s.get("shared_existing") for s in scopes] == [["helpers.py"], ["helpers.py"], None]
    assert [s.get("shared_files") for s in summary["sessions"]] == [["helpers.py"], ["helpers.py"], None]

    # A repair round never shares files earlier rounds owned (completed work) or files workers created.
    repair = FakeWorker(files={"Adder": {"calc.py": CALC_ADD_ONLY, "NOTES.md": "notes\n"},
                               "Notes keeper": {"calc.py": CALC_GOOD, "NOTES.md": "fixed mul\n"}},
                        statuses={"Adder": ["turns_exhausted", "done"]})
    captured.clear()
    inner.files, inner.statuses = repair.files, repair.statuses
    replanned = _run(store, sandbox, chat=FakeChat(plans=[SCOPED_PLAN], replans=[SCOPED_REPLAN]),
                     worker=scoped_worker, settings=settings, task=task)
    assert replanned["replans_used"] == 1
    assert captured[-1] == ("Notes keeper", ["NOTES.md"], ["helpers.py"])  # not calc.py (owned in round 0)


def test_escalated_worker_calls_are_recorded_and_retries_start_escalated(store: ExperimentStore,
                                                                        sandbox: Path) -> None:
    from experiments.local_adaptive.worker import WorkerSettings

    inner = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}, statuses={"Adder": ["stagnated", "done"]})
    seen: list[int] = []

    def worker(**kw: Any) -> WorkerSessionResult:
        seen.append(kw["settings"].escalation_after)
        hot = replace(kw["cfg"], sampling=replace(kw["cfg"].sampling, temperature=0.7, top_p=1.0))
        kw["chat_fn"](hot, [{"role": "user", "content": "stuck"}], cancel_event=kw["cancel_event"])
        return inner(**kw)

    settings = RunSettings(worker=WorkerSettings(stagnation_limit=3, escalation_temperature=0.7, escalation_top_p=1.0))
    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=worker, settings=settings)
    assert summary["status"] == "completed" and seen == [2, 0]  # the retry samples hot from its first turn
    calls = [c["effective_request"] for c in store.list_model_calls(summary["run_id"]) if c["role"] == "worker"]
    assert [c.get("sampling_escalation") for c in calls] == [
        {"temperature": 0.7, "configured_temperature": WORKER.sampling.temperature, "top_p": 1.0,
         "configured_top_p": WORKER.sampling.top_p}, None] * 2
    assert all(c["role_config_matches"] for c in calls)


def test_host_test_runner_failures_end_the_run_as_resumable_errors(store: ExperimentStore, sandbox: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    import experiments.local_adaptive.workspace as ws

    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}, statuses={"Adder": ["tooling_error"]})
    first = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=worker, run_id="exp8_tooling")
    assert first["status"] == "error" and "test runner unavailable" in first["failure"]
    assert first["sealed"] is None and len(worker.calls) == 1 and first["integration"] == []  # no retry, no scoring
    assert store.get_step("exp8_tooling", "worker:0:0:0")["status"] == "error"
    second = _run(store, sandbox, chat=FakeChat(), worker=FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}),
                  run_id="exp8_tooling", resume=True)
    assert second["status"] == "completed" and second["sealed"]["passed"] is True

    def broken_evaluate(task: TaskFixture, workspace: Path) -> SealedEvaluation:
        broken = {"all_passed": False, "runner_error": "HIVO_TEST_RUNNER_UNAVAILABLE: No module named 'pytest'"}
        return SealedEvaluation(task_id=task.id, passed=False, public=broken, hidden=broken, protected_ok=True)

    evaluated = run_task(TASK, planner_cfg=PLANNER, worker_cfg=WORKER, settings=RunSettings(worker=FakeWorkerSettings()),
                         store=store, chat_fn=FakeChat(plans=[ADDER_PLAN]), switcher=FakeSwitcher(),
                         worker_fn=FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}), evaluate_fn=broken_evaluate,
                         workspace_root=sandbox / "ws", run_id="exp8_tooling_eval")
    assert evaluated["status"] == "error" and evaluated["failure"].startswith("evaluation: test runner unavailable")
    assert store.get_step("exp8_tooling_eval", "evaluation")["status"] == "error"

    monkeypatch.setattr(ws, "run_pytest", lambda root, targets=None, *, timeout_s=0.0: TestRunSummary(
        exit_code=97, runner_error="HIVO_TEST_RUNNER_UNAVAILABLE: No module named 'pytest'"))
    integrated = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]),
                      worker=FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}), run_id="exp8_tooling_integration")
    assert integrated["status"] == "error" and integrated["failure"].startswith("integration:0: test runner unavailable")
    assert integrated["sealed"] is None


def test_resume_refuses_a_different_task(store: ExperimentStore, sandbox: Path) -> None:
    _run(store, sandbox, chat=FakeChat(plans=[("", "stall")]), run_id="exp8_task_check")
    for changed in (replace(TASK, request=TASK.request + " Also add sub(a, b)."),
                    replace(TASK, hidden_tests={"test_hidden_calc.py": "def test_other():\n    pass\n"})):
        with pytest.raises(ValueError, match="task"):
            _run(store, sandbox, task=changed, run_id="exp8_task_check", resume=True)


def test_switch_summary_shows_foreign_resident_models(store: ExperimentStore, sandbox: Path) -> None:
    class ForeignSwitcher(FakeSwitcher):
        def switch_to(self, cfg: RoleConfig) -> SwitchEvent:
            event = super().switch_to(cfg)
            event.foreign_present, event.foreign_wait_s = ["llama3:8b"], 3.0
            return event

    summary = _run(store, sandbox, chat=FakeChat(plans=[("", "stop")]), switcher=ForeignSwitcher())
    assert summary["switches"][0]["foreign_present"] == ["llama3:8b"]
    assert summary["switches"][0]["foreign_wait_s"] == 3.0


# ---------------------------------------------------------------------------------------------------------------
# Store and user tasks


CHECKED_PLAN = '''## Adder
Implement add(a, b) in calc.py.

```python
from calc import add


def test_add_negative():
    assert add(-1, 1) == 0


def test_add_needs_two_arguments():
    with pytest.raises(TypeError):
        add(1)
```

## Notes writer
Write notes; example only:
```python
print("not a test")
```

## Formatter
```python
def test_x(:
    pass
```

## Acceptance checks
```python
from calc import mul


def test_mul():
    assert mul(2, 3) == 6
```
'''


def test_extract_plan_checks_reads_pytest_blocks_per_assignment() -> None:
    from experiments.local_adaptive.plan_checks import extract_plan_checks

    plan = parse_plan(CHECKED_PLAN)
    items = {item["path"]: item for item in extract_plan_checks(plan.assignments, plan.acceptance_checks)}
    assert sorted(items) == ["plan_checks/test_plan_a0_adder.py", "plan_checks/test_plan_a2_formatter.py",
                             "plan_checks/test_plan_acceptance.py"]
    adder = items["plan_checks/test_plan_a0_adder.py"]
    assert adder["source"].startswith("import pytest\n\nfrom calc import add") and adder["tests"] == 2
    assert items["plan_checks/test_plan_a2_formatter.py"]["source"] is None
    assert items["plan_checks/test_plan_a2_formatter.py"]["error"].startswith("SyntaxError at line 1")
    assert items["plan_checks/test_plan_acceptance.py"]["tests"] == 1

    from experiments.local_adaptive.plan_metrics import code_content

    code = code_content(CHECKED_PLAN)
    assert (code["test_blocks"], code["definitions_outside_tests"]) == (3, [])  # checks only, no implementation
    assert code_content("## A\n```python\ndef add(a, b):\n    return a + b\n```\n")["definitions_outside_tests"] == \
        ["def add(a, b):"]


def test_planner_checks_are_protected_test_files_that_gate_integration(store: ExperimentStore, sandbox: Path) -> None:
    wrong = ("## Adder\nImplement add(a, b) in calc.py.\n\n```python\nfrom calc import add\n\n\n"
             "def test_add_twos():\n    assert add(2, 2) == 5\n```\n")
    right = wrong.replace("== 5", "== 4")
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    chat = FakeChat(plans=[wrong], replans=[right])
    summary = _run(store, sandbox, chat=chat, worker=worker,
                   settings=RunSettings(worker=FakeWorkerSettings(), plan_checks=True))

    assert summary["status"] == "completed" and summary["replans_used"] == 1  # public passed, planner check did not
    first, second = summary["integration"]
    assert first["all_passed"] is True and first["gate_passed"] is False and first["plan_checks"]["failed"] == 1
    assert second["gate_passed"] is True and second["plan_checks"]["passed"] == 1
    check = Path(summary["workspace_path"]) / "plan_checks" / "test_plan_a0_adder.py"
    assert check.read_text(encoding="utf-8").endswith("assert add(2, 2) == 4\n")  # the revised plan's check
    assert worker.calls[0]["protected_paths"] == ["test_calc.py", "plan_checks/test_plan_a0_adder.py"]
    replan_prompt = next(prompt for kind, _, prompt in chat.calls if kind == "replan")
    assert "Planner checks (plan_checks/, written from your earlier plan) after round 0: 0 passed, 1 failed" in replan_prompt
    assert [r["plan_checks"][0]["tests"] for r in summary["rounds"]] == [1, 1]
    plain = _run(store, sandbox, chat=FakeChat(plans=[wrong]), worker=FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}))
    assert plain["replans_used"] == 0 and plain["integration"][0]["plan_checks"] is None  # off by default


def test_check_writer_writes_checks_for_code_changing_assignments_only(store: ExperimentStore, sandbox: Path) -> None:
    plan = ("## Adder\nImplement add(a, b) in calc.py.\n\nFiles you may change: calc.py\n\n"
            "## Reviewer\nReview calc.py against the request.\n\nFiles you may change: none\n")
    check = "```python\nfrom calc import add\n\n\ndef test_add_twos():\n    assert add(2, 2) == 4\n```"
    writer = replace(PLANNER, role="check_writer", think="medium", num_predict=2048, label="check_writer_medium")
    settings = RunSettings(worker=FakeWorkerSettings(), plan_checks=True, scope_policy="plan_owns")
    chat, switcher = FakeChat(plans=[plan], checks=[check]), FakeSwitcher()
    worker = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}})
    summary = run_task(TASK, planner_cfg=PLANNER, worker_cfg=WORKER, settings=settings, store=store, chat_fn=chat,
                       switcher=switcher, worker_fn=worker, evaluate_fn=fake_evaluate, workspace_root=sandbox / "ws",
                       check_writer_cfg=writer, run_id="exp8_checkwriter")

    assert summary["status"] == "completed" and chat.kinds() == ["plan", "checks", "worker", "worker"]
    assert switcher.order == [PLANNER.model, WORKER.model]  # the resident planner instance wrote the checks
    assert "Assignment: Adder" in chat.calls[1][2] and "Reviewer" not in chat.calls[1][2]
    calls = [c for c in store.list_model_calls("exp8_checkwriter") if c["role"] == "check_writer"]
    assert len(calls) == 1 and calls[0]["step_key"] == "checkwrite:0:0"
    assert calls[0]["effective_request"]["role_config_matches"] is True
    assert (Path(summary["workspace_path"]) / "plan_checks" / "test_plan_a0_adder.py").is_file()
    assert summary["integration"][0]["gate_passed"] is True and summary["integration"][0]["plan_checks"]["passed"] == 1
    assert summary["rounds"][0]["plan_checks"][0]["tests"] == 1

    replay_switcher = FakeSwitcher()
    replayed = run_task(TASK, planner_cfg=None, worker_cfg=WORKER, store=store, chat_fn=FakeChat(checks=[check]),
                        settings=replace(settings, arm=ARM_PLAN_REPLAY), switcher=replay_switcher,
                        worker_fn=FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}), evaluate_fn=fake_evaluate,
                        workspace_root=sandbox / "ws", check_writer_cfg=writer, replay_plan=parse_plan(plan))
    assert replayed["status"] == "completed" and replay_switcher.order == [PLANNER.model, WORKER.model]
    with pytest.raises(ValueError, match="check writer needs settings.plan_checks"):
        run_task(TASK, planner_cfg=PLANNER, worker_cfg=WORKER, settings=RunSettings(worker=FakeWorkerSettings()),
                 store=store, chat_fn=FakeChat(), switcher=FakeSwitcher(), worker_fn=FakeWorker(),
                 workspace_root=sandbox / "ws", check_writer_cfg=writer)


TEAM_TEST_WRONG = "from calc import add\n\n\ndef test_team_add():\n    assert add(1, 1) == 3\n"
TEAM_TEST_FIXED = "from calc import add\n\n\ndef test_team_add():\n    assert add(1, 1) == 2\n"


def test_team_tests_gate_integration_and_reach_the_replanner(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Adder": {"calc.py": CALC_GOOD, "test_team.py": TEAM_TEST_WRONG},
             "Multiplier repair": {"test_team.py": TEAM_TEST_FIXED}}
    chat = FakeChat(plans=[ADDER_PLAN], replans=[REPLAN])
    summary = _run(store, sandbox, chat=chat, worker=FakeWorker(files=files),
                   settings=RunSettings(team_tests=True, worker=FakeWorkerSettings()))
    assert summary["status"] == "completed" and summary["replans_used"] == 1
    first, second = summary["integration"]
    assert (first["all_passed"], first["gate_passed"]) == (True, False)  # public tests passed, the team test failed
    assert first["team_tests"]["targets"] == ["test_team.py"] and first["team_tests"]["failed"] == 1
    assert second["gate_passed"] is True and second["team_tests"]["failed"] == 0
    replan_prompt = next(prompt for kind, _, prompt in chat.calls if kind == "replan")
    assert "Team tests (test files written by workers during this run" in replan_prompt
    assert "test_team_add" in replan_prompt and "the test is wrong: have it corrected" in replan_prompt
    assert summary["sealed"]["passed"] is True  # team tests are never scored

    plain = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=FakeWorker(files=files))
    assert plain["replans_used"] == 0 and plain["integration"][0]["team_tests"] is None  # off by default


DECIDER = replace(PLANNER, role="decider", think="low", num_predict=4096)


def _answer(value: str) -> str:
    return json.dumps({"rule": "r", "calculation": "c", "value": value})


def test_a_team_test_judged_wrong_leaves_the_gate_without_a_replan(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Adder": {"calc.py": CALC_GOOD, "test_team.py": TEAM_TEST_WRONG}}
    settings = RunSettings(team_tests=True, worker=FakeWorkerSettings())
    chat, switcher = FakeChat(plans=[ADDER_PLAN], decisions=[_answer("2")]), FakeSwitcher()
    summary = _run(store, sandbox, chat=chat, worker=FakeWorker(files=files), switcher=switcher, settings=settings,
                   decider_cfg=DECIDER, run_id="exp8_decide")
    assert summary["status"] == "completed" and (summary["replans_used"], summary["decision_fixes_used"]) == (0, 0)
    first = summary["integration"][0]
    assert first["gate_passed"] is True and first["team_tests"]["failed"] == 1
    assert first["decision"]["tests"] == {"test_team::test_team_add": "test_wrong"}
    prompt = next(prompt for kind, _, prompt in chat.calls if kind == "decide")
    assert TASK.request in prompt and "add(1, 1)" in prompt and "3" not in prompt.split("# Request")[1]
    assert switcher.order == [PLANNER.model, WORKER.model, PLANNER.model]
    _assert_calls_identified(store, "exp8_decide")


def test_a_confirmed_bug_goes_to_a_worker_before_a_replan(store: ExperimentStore, sandbox: Path) -> None:
    bad = CALC_GOOD.replace("a + b", "a + b if a > 1 else 0")  # passes the public test, fails the team test
    files = {"Adder": {"calc.py": bad, "test_team.py": TEAM_TEST_FIXED}, "Fix the confirmed bugs": {"calc.py": CALC_GOOD}}
    settings = RunSettings(team_tests=True, worker=FakeWorkerSettings())
    worker, chat = FakeWorker(files=files), FakeChat(plans=[ADDER_PLAN], decisions=[_answer("2")])
    summary = _run(store, sandbox, chat=chat, worker=worker, settings=settings, decider_cfg=DECIDER)
    assert summary["status"] == "completed" and (summary["replans_used"], summary["decision_fixes_used"]) == (0, 1)
    assert "`add(1, 1)` must be 2, but the code gives 0" in worker.calls[1]["brief"]
    assert summary["rounds"][1]["kind"] == "decision_fix" and summary["final_files"]["calc.py"] == CALC_GOOD

    files["Fix the confirmed bugs"] = {}  # the fix fails: the replanner gets the decision, and no question is asked twice
    chat = FakeChat(plans=[ADDER_PLAN], replans=[REPLAN], decisions=[_answer("2")])
    summary = _run(store, sandbox, chat=chat, worker=FakeWorker(files=files), decider_cfg=DECIDER,
                   settings=replace(settings, max_decision_fixes=1, max_replans=1))
    assert chat.kinds().count("decide") == 1 and summary["replans_used"] == 1
    assert "CODE wrong: test_team_add" in next(prompt for kind, _, prompt in chat.calls if kind == "replan")


def test_failing_given_tests_go_to_one_worker_with_the_values_before_a_replan(store: ExperimentStore,
                                                                              sandbox: Path) -> None:
    """J83: 12 of 23 High replans (median 106 minutes) started from a failing given test."""
    raising = CALC_GOOD.replace("    return a + b", "    limit = 1\n    if a > limit:\n        raise ValueError('too big')\n    return a + b")
    assert raising != CALC_GOOD
    files = {"Adder": {"calc.py": raising}, "Fix the failing given tests": {"calc.py": CALC_GOOD}}
    settings = RunSettings(public_fixes=1, worker=FakeWorkerSettings())
    worker = FakeWorker(files=files)
    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=worker, settings=settings, run_id="exp8_fix")
    assert (summary["replans_used"], summary["public_fixes_used"], summary["rounds"][1]["kind"]) == (0, 1, "public_fix")
    assert summary["sealed"]["passed"] is True
    brief = worker.calls[1]["brief"]
    assert "- test_calc::test_add (uses calc.py)" in brief
    assert "They are correct and cannot be changed" in brief and "limit = 1" in brief and "ValueError: too big" in brief

    files["Fix the failing given tests"] = {}  # no help: the replanner is next, and its round gets one fix of its own
    chat = FakeChat(plans=[ADDER_PLAN], replans=[REPLAN])
    summary = _run(store, sandbox, chat=chat, worker=FakeWorker(files=files), settings=replace(settings, max_replans=1))
    assert [r["kind"] for r in summary["rounds"]] == ["plan", "public_fix", "replan", "public_fix"]
    assert "limit = 1" in next(prompt for kind, _, prompt in chat.calls if kind == "replan")

    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN], replans=[REPLAN, REPLAN]), worker=FakeWorker(files=files))
    assert summary["public_fixes_used"] == 0 and "values" not in summary["integration"][0]  # off by default


def test_fix_rounds_continue_only_while_more_given_tests_pass(store: ExperimentStore, sandbox: Path) -> None:
    """J85: no second attempt with the same diagnosis helped; a round that made progress earns another one."""
    steps = iter([CALC_ADD_ONLY, CALC_GOOD])
    fixing = FakeWorker(files={"Adder": {"calc.py": CALC_STUB}}, statuses={"Fix the failing given tests": ["stagnated"]},
                        on_call=lambda kw: fixing.files.update({kw["assignment"].heading: {"calc.py": next(steps)}})
                        if kw["assignment"].heading != "Adder" else None)
    settings = RunSettings(team_tests=True, public_fixes=3, max_replans=0, worker=FakeWorkerSettings())
    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=fixing, settings=settings)
    assert [r["kind"] for r in summary["rounds"]] == ["plan", "public_fix", "public_fix"] and len(fixing.calls) == 3
    assert summary["sealed"]["passed"] is True

    stuck = FakeWorker(files={"Adder": {"calc.py": CALC_ADD_ONLY, "test_team.py": TEAM_TEST_WRONG}},
                       statuses={"Fix the failing given tests": ["stagnated"] * 4})
    chat = FakeChat(plans=[ADDER_PLAN], replans=[REPLAN], decisions=[_answer("2")])
    summary = _run(store, sandbox, chat=chat, worker=stuck, settings=replace(settings, max_replans=1), decider_cfg=DECIDER)
    assert [r["kind"] for r in summary["rounds"]] == ["plan", "public_fix", "replan", "public_fix"]
    assert chat.kinds()[:4] == ["plan", "worker", "worker", "decide"]  # the team test is judged after the fix round only


def _cause(**changes: Any) -> str:
    cause = {"file": "calc.py", "line": 2, "rule": "Implement add(a, b)", "wrong": "It subtracts.",
             "needed": "It must add both numbers. Use `return a + b` here."}
    return json.dumps({"causes": [{**cause, **changes}]})


def test_a_diagnosis_reaches_the_fix_worker_and_the_replanner_without_code(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Adder": {"calc.py": CALC_GOOD.replace("return a + b", "return a - b")}}
    settings = RunSettings(team_tests=True, public_fixes=1, diagnose=True, max_replans=1, worker=FakeWorkerSettings())
    worker, switcher = FakeWorker(files=files), FakeSwitcher()
    invented = _cause(line=99)  # not in the file: asked once more
    chat = FakeChat(plans=[ADDER_PLAN], replans=[REPLAN], diagnoses=[invented, _cause(), _cause(), _cause(), _cause()])
    summary = _run(store, sandbox, chat=chat, worker=worker, settings=settings, decider_cfg=DECIDER, switcher=switcher,
                   run_id="exp8_diagnose")
    assert [r["kind"] for r in summary["rounds"]] == ["plan", "public_fix", "replan", "public_fix"]
    replan_prompt = next(prompt for kind, _, prompt in chat.calls if kind == "replan")
    for text in (worker.calls[1]["brief"], replan_prompt):
        assert "calc.py, line" in text and "`return a - b`" in text and "It must add both numbers." in text
        assert "return a + b" not in text  # a suggested fix would be the planner model's code, not the worker's
    assert chat.kinds()[2:4] == ["diagnose", "diagnose"] and "def test_add" not in chat.calls[2][2].split("# Program")[1]
    _assert_calls_identified(store, "exp8_diagnose")

    with pytest.raises(ValueError, match="needs a decider"):
        _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), settings=settings)


def test_fresh_worker_sessions_reload_the_model_between_sessions_only(store: ExperimentStore, sandbox: Path) -> None:
    """J84: the server keeps up to 8 GB of finished conversations and pushed the 14B out of memory."""
    class Switcher(FakeSwitcher):
        def switch_to(self, cfg: RoleConfig, *, fresh: bool = False) -> SwitchEvent:
            self.order.append(cfg.model + (" fresh" if fresh else ""))
            return SwitchEvent(target=cfg.model, ok=True, target_digest=f"sha256-{cfg.model}", load_ms=5.0)

    switcher = Switcher()
    files = {"Adder": {"calc.py": CALC_GOOD}}
    summary = _run(store, sandbox, chat=FakeChat(plans=[TEAM_PLAN]), worker=FakeWorker(files=files), switcher=switcher,
                   settings=RunSettings(fresh_worker_sessions=True, worker=FakeWorkerSettings()))
    assert switcher.order == [PLANNER.model, WORKER.model, *[WORKER.model + " fresh"] * 2]  # three sessions, two reloads
    assert summary["status"] == "completed"


def test_diagnosis_keeps_only_real_lines_and_words() -> None:
    from experiments.local_adaptive.diagnosis import parse_diagnosis, words_only

    files = {"a.py": "x = 1\nif x == 1:\n    y = 2\n\n", "tests/test_a.py": "x = 9\n",
             "b.py": "def f(v):\n    if v:\n        raise ValueError\n    return v * 2\n\n\ndef g(v):\n    return v\n"}

    def kept(*causes: tuple[str, Any], stopped: int = 0) -> list[tuple[str, int, str]]:
        content = {"causes": [{"file": file, "line": line, "rule": "", "wrong": "w", "needed": "n"} for file, line in causes]}
        values = {"t": {"file": "b.py", "line": stopped, "function": "f", "values": []}} if stopped else None
        found, dropped = parse_diagnosis(json.dumps(content), files, values=values)
        assert dropped == len(causes) - len(found)
        return [(c["file"], c["line_number"], c["line"]) for c in found]

    assert kept(("./a.py", 2), ("a.py", 4), ("a.py", 9), ("a.py", "2"), ("tests/test_a.py", 1)) == [("a.py", 2, "if x == 1:")]
    assert parse_diagnosis("no json", files) == ([], 0)
    assert [line for _, line, _ in kept(("b.py", 2), ("b.py", 4), ("b.py", 8))] == [2, 4, 8]
    assert [line for _, line, _ in kept(("b.py", 2), ("b.py", 4), ("b.py", 8), stopped=3)] == [2, 8]  # 4 never ran (J84)
    text = "`x` must be `10` or `*`. Write `x = max(x, 10)`! Keep `y = 2`. ```python\nx = 3\n```"
    assert words_only(text, files["a.py"]) == ("`x` must be `10` or `*`. Write [code removed]! Keep `y = 2`. "
                                               "[code removed]")
    leaks = {"Add half and truncate (i.e. use int(amount + 0.5) or math.floor(amount + 0.5)).":  # J85: no backticks
             "Add half and truncate (i.e. use [code removed] or [code removed]).",
             "It should be r'^[A-Z]{2}[0-9]{9}$' or ^[A-Z]{2}\\d{9}$ instead.": "It should be [code removed] or [code removed] instead.",
             "Set total = net + tax, then stop.": "Set [code removed], then stop.",
             "You must return a + b here.": "You must [code removed].",
             "Strip first (e.g. `f'{value:.2f}'.rstrip('0').rstrip('.')`).": "Strip first (e.g. [code removed])."}  # J86
    for said, kept_text in leaks.items():
        assert words_only(said, "") == kept_text
    for prose in ("Return the date that was counted, not the next day.", "round(10.5) gives 10, so the digit(s) differ.",
                  "150 * 7 / 100 = 10.5 rounds to 10 (bankers rounding).", "It must return the larger of the two."):
        assert words_only(prose, "") == prose


def test_a_worker_that_leaves_its_given_test_failing_gets_its_next_attempt(store: ExperimentStore, sandbox: Path) -> None:
    inner, unfinished = FakeWorker(files={"Adder": {"calc.py": CALC_GOOD}}), [["test_calc::test_add"], []]

    def worker(**kw: Any) -> WorkerSessionResult:
        return replace(inner(**kw), unfinished_tests=unfinished[len(inner.calls) - 1])

    settings = RunSettings(retry_unfinished=True, worker=FakeWorkerSettings())
    _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN]), worker=worker, settings=settings)
    assert len(inner.calls) == 2 and "these given tests still fail: test_calc::test_add" in inner.calls[1]["brief"]


REQUEST_TESTS = """```python
import pytest
from calc import add, mul

def test_negative():
    \"\"\"Implement add(a, b)\"\"\"
    assert add(-4, 1) == -3

def test_mul():
    assert mul(2, 2) == 5
```"""


def test_request_tests_find_a_missed_rule_and_send_it_to_a_worker(store: ExperimentStore, sandbox: Path) -> None:
    """J80: every test passed, but no test tried a rule the request states."""
    bad = CALC_GOOD.replace("a + b", "abs(a) + b")
    files = {"Adder": {"calc.py": bad}, "Fix the confirmed bugs": {"calc.py": CALC_GOOD}}
    settings = RunSettings(team_tests=True, request_tests="q1", worker=FakeWorkerSettings())
    chat = FakeChat(plans=[ADDER_PLAN], requests=[REQUEST_TESTS], decisions=[_answer("-3"), _answer("4")])
    worker, switcher = FakeWorker(files=files), FakeSwitcher()
    summary = _run(store, sandbox, chat=chat, worker=worker, switcher=switcher, settings=settings, decider_cfg=DECIDER,
                   run_id="exp8_request")
    assert summary["status"] == "completed" and (summary["replans_used"], summary["decision_fixes_used"]) == (0, 1)
    first, second = summary["integration"]
    assert (first["all_passed"], first["gate_passed"], second["gate_passed"]) == (True, False, True)
    assert [c["verdict"] for c in first["request_check"]["checks"]] == ["code_wrong", "test_wrong"]  # its own error is dropped
    brief = worker.calls[1]["brief"]
    assert "`add(-4, 1)` must be -3, but the code gives 5. Rule in the request: \"Implement add(a, b)\"" in brief
    assert "hivo_outcome" not in brief and "mul(2, 2)" not in brief
    assert chat.kinds() == ["plan", "worker", "request", "decide", "decide", "worker"]  # written once, no question twice
    prompt = next(prompt for kind, _, prompt in chat.calls if kind == "request")
    assert TASK.request in prompt and "def add(a, b): ..." in prompt and "abs(a)" not in prompt
    assert "test_hivo_request.py" not in summary["final_files"] and summary["sealed"]["passed"] is True
    assert switcher.order == [PLANNER.model, WORKER.model, PLANNER.model, WORKER.model, PLANNER.model]

    files["Fix the confirmed bugs"] = {}  # the worker changes nothing: the finding may be a misreading (J87)
    chat = FakeChat(plans=[ADDER_PLAN], requests=[REQUEST_TESTS], decisions=[_answer("-3"), _answer("4")])
    worker = FakeWorker(files=files)
    summary = _run(store, sandbox, chat=chat, worker=worker, settings=replace(settings, max_replans=2), decider_cfg=DECIDER)
    assert (summary["replans_used"], len(worker.calls)) == (0, 2)  # one worker round, never a planner replan
    last = summary["integration"][-1]
    assert last["gate_passed"] is True and last["request_check"]["checks"][0]["verdict"] == "code_wrong"  # still on record

    with pytest.raises(ValueError, match="need a decider"):
        _run(store, sandbox, settings=settings)


def test_a_fix_that_breaks_another_rule_of_the_request_is_undone_and_tried_again(store: ExperimentStore,
                                                                                 sandbox: Path) -> None:
    """J88: a worker fixed one confirmed rule, broke two others and the run went on with the worse program."""
    tests = REQUEST_TESTS.replace("assert mul(2, 2) == 5", "assert mul(2, 2) == 4")
    bad = CALC_GOOD.replace("a + b", "abs(a) + b")
    worse = CALC_GOOD.replace("a * b", "a * b if a > 2 or b > 2 else 0")  # passes the public tests, breaks mul(2, 2)
    steps = iter([worse, CALC_GOOD])
    worker = FakeWorker(files={"Adder": {"calc.py": bad}}, on_call=lambda kw: worker.files.update(
        {"Fix the confirmed bugs": {"calc.py": next(steps)}}) if kw["assignment"].heading != "Adder" else None)
    settings = RunSettings(team_tests=True, request_tests="q1", undo_regressions=True, worker=FakeWorkerSettings())
    chat = FakeChat(plans=[ADDER_PLAN], requests=[tests], decisions=[_answer("-3")])
    summary = _run(store, sandbox, chat=chat, worker=worker, settings=settings, decider_cfg=DECIDER)
    assert len(worker.calls) == 3 and (summary["replans_used"], summary["decision_fixes_used"]) == (0, 1)
    retry = worker.calls[2]["brief"]
    assert "broke behaviour that followed the user request: `mul(2, 2)` must be 4, but the code gives 0" in retry
    assert summary["final_files"]["calc.py"] == CALC_GOOD and summary["sealed"]["passed"] is True


def test_a_second_ask_accepts_plain_values() -> None:
    from experiments.local_adaptive.decider import parse_answer

    for value, text in ((0, "0"), (True, "True"), (["a", 1], "['a', 1]"), ("x", "x"), (None, None), ("", None)):
        assert parse_answer(json.dumps({"rule": "r", "calculation": "c", "value": value})) == text


def test_only_failing_given_tests_lead_to_a_replan(store: ExperimentStore, sandbox: Path) -> None:
    """J88: 12 High replans after the given tests passed changed the hidden score by 2 in total, for 30 hours."""
    settings = RunSettings(team_tests=True, request_tests="q1", replan_on="given", worker=FakeWorkerSettings())
    files = {"Adder": {"calc.py": CALC_GOOD, "test_team.py": TEAM_TEST_WRONG}}
    chat = FakeChat(plans=[ADDER_PLAN], requests=[REQUEST_TESTS], decisions=[_answer("7"), _answer("4")])
    summary = _run(store, sandbox, chat=chat, worker=FakeWorker(files=files), settings=settings, decider_cfg=DECIDER)
    only = summary["integration"][0]
    assert (summary["replans_used"], only["gate_passed"], only["team_tests"]["failed"]) == (0, True, 1)
    assert list(only["decision"]["tests"].values()) == ["undecided"] and only["request_check"]["tests"] == 2  # it still ran

    bad = CALC_GOOD.replace("a + b", "a + b if a > 1 else 0")  # a confirmed team-test bug that the worker does not fix
    files = {"Adder": {"calc.py": bad, "test_team.py": TEAM_TEST_FIXED}, "Fix the confirmed bugs": {}}
    worker = FakeWorker(files=files)
    chat = FakeChat(plans=[ADDER_PLAN], decisions=[_answer("2")])
    summary = _run(store, sandbox, chat=chat, worker=worker, decider_cfg=DECIDER,
                   settings=replace(settings, request_tests="off"))
    assert (summary["replans_used"], summary["decision_fixes_used"], len(worker.calls)) == (0, 1, 2)

    files = {"Adder": {"calc.py": CALC_STUB}, "Multiplier repair": {"calc.py": CALC_GOOD}}
    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN], replans=[REPLAN]), worker=FakeWorker(files=files),
                   settings=replace(settings, request_tests="off"), decider_cfg=DECIDER)
    assert summary["replans_used"] == 1 and summary["sealed"]["passed"] is True  # failing given tests still do


def test_an_answer_that_says_nothing_is_asked_again_once(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Adder": {"calc.py": CALC_GOOD, "test_team.py": TEAM_TEST_WRONG}}
    settings = RunSettings(team_tests=True, max_replans=0, worker=FakeWorkerSettings())
    chat = FakeChat(plans=[ADDER_PLAN], decisions=[_answer("}"), _answer("2")])
    summary = _run(store, sandbox, chat=chat, worker=FakeWorker(files=files), settings=settings, decider_cfg=DECIDER,
                   run_id="exp8_again")
    assert summary["integration"][0]["gate_passed"] is True
    temperatures = [cfg.sampling.temperature for kind, cfg, _ in chat.calls if kind == "decide"]
    assert temperatures == [DECIDER.sampling.temperature, 0.7]
    _assert_calls_identified(store, "exp8_again")
    # A usable answer that matches neither side is an answer: it is not asked again.
    chat = FakeChat(plans=[ADDER_PLAN], decisions=[_answer("7")])
    _run(store, sandbox, chat=chat, worker=FakeWorker(files=files), settings=settings, decider_cfg=DECIDER)
    assert chat.kinds().count("decide") == 1


def test_undecided_failures_and_decider_outages_never_open_the_gate(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Adder": {"calc.py": CALC_GOOD, "test_team.py": TEAM_TEST_WRONG}}
    settings = RunSettings(team_tests=True, max_replans=0, worker=FakeWorkerSettings())
    summary = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN], decisions=["not json", "not json"]),
                   worker=FakeWorker(files=files), settings=settings, decider_cfg=DECIDER)
    assert summary["integration"][0]["gate_passed"] is False
    looped = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN], decisions=[('{"rule": "......', "http_error")] * 2),
                  worker=FakeWorker(files=files), settings=settings, decider_cfg=DECIDER)
    assert looped["status"] != "error" and looped["integration"][0]["gate_passed"] is False
    stalled = _run(store, sandbox, chat=FakeChat(plans=[ADDER_PLAN], decisions=[("", "stall")]),
                   worker=FakeWorker(files=files), settings=settings, decider_cfg=DECIDER, run_id="exp8_decide_stall")
    assert stalled["status"] == "error"
    resumed = _run(store, sandbox, chat=FakeChat(decisions=[_answer("2")]), worker=FakeWorker(files=files),
                   settings=settings, decider_cfg=DECIDER, run_id="exp8_decide_stall", resume=True)
    assert resumed["status"] == "completed" and resumed["integration"][0]["gate_passed"] is True


def test_undo_regressions_restores_the_files_of_a_session_that_breaks_passing_public_tests(
        store: ExperimentStore, sandbox: Path) -> None:
    """J69: a later worker broke a fix that already passed the public tests, and the run never recovered."""
    files = {"Multiplier": {"calc.py": CALC_GOOD}, "Adder": {"calc.py": CALC_ADD_ONLY, "notes.txt": "scratch"}}
    worker, chat = FakeWorker(files=files), FakeChat(plans=[TEAM_PLAN])
    summary = _run(store, sandbox, chat=chat, worker=worker, run_id="exp8_undo",
                   settings=RunSettings(undo_regressions=True, worker=FakeWorkerSettings()))

    assert summary["status"] == "completed" and summary["replans_used"] == 0
    assert summary["final_files"]["calc.py"] == CALC_GOOD and "notes.txt" not in summary["final_files"]
    assert summary["sealed"]["passed"] is True and summary["integration"][0]["passed"] == 2
    assert [c["heading"] for c in worker.calls] == ["Multiplier", "Adder", "Adder", "Verifier"]  # one retry
    undone = summary["sessions"][1]["undone"]
    assert undone == {"files": ["calc.py", "notes.txt"], "public_before": 2, "public_after": 1,
                      "newly_failing": ["test_calc::test_mul"]}
    assert "undone" not in summary["sessions"][0]
    assert "The host undid this attempt's changes" in worker.calls[2]["brief"]
    assert "test_calc::test_mul" in worker.calls[2]["brief"]
    last_handoffs = worker.calls[3]["handoffs"]
    assert "undid" in last_handoffs[-1]["note"] and last_handoffs[-1]["changed_files"] == []
    assert "guard:0:0:0" in _step_keys(store, "exp8_undo")

    plain = _run(store, sandbox, chat=FakeChat(plans=[TEAM_PLAN]), worker=FakeWorker(files=files),
                 settings=RunSettings(max_replans=0, worker=FakeWorkerSettings()))
    assert plain["final_files"]["calc.py"] == CALC_ADD_ONLY  # off by default


def test_undo_regressions_keeps_progress_and_survives_a_restart(store: ExperimentStore, sandbox: Path) -> None:
    files = {"Multiplier": {"calc.py": CALC_GOOD}, "Adder": {"calc.py": CALC_ADD_ONLY}}
    settings = RunSettings(undo_regressions=True, worker=FakeWorkerSettings())
    with pytest.raises(SimulatedInterrupt):
        _run(store, sandbox, chat=FakeChat(plans=[TEAM_PLAN]), run_id="exp8_undo_resume", settings=settings,
             worker=FakeWorker(files=files, crash_on_call=2))
    path = Path(store.get_step("exp8_undo_resume", "workspace")["payload"]["path"])
    (path / "calc.py").chmod(0o666)
    (path / "calc.py").write_text(CALC_ADD_ONLY, encoding="utf-8")  # the interrupted session had already broken it
    summary = _run(store, sandbox, chat=FakeChat(), run_id="exp8_undo_resume", settings=settings,
                   worker=FakeWorker(files=files), resume=True)
    assert summary["final_files"]["calc.py"] == CALC_GOOD and summary["sealed"]["passed"] is True


def test_planner_prompt_versions_used_in_measured_runs_are_pinned() -> None:
    import re

    from experiments.local_adaptive.planner import CHECK_WRITER_PROMPTS, PLANNER_PROMPTS, REPLAN_PROMPTS
    from experiments.local_adaptive.types import sha256_text

    assignment = (PROJECT_ROOT / "EXPERIMENT_8_COPILOT_PROMPT.md").read_text(encoding="utf-8")
    block = re.search(r"```text\n(You are the lead planner.*?)\n```", assignment, re.S)
    assert block is not None and PLANNER_PROMPTS["v1"] == block.group(1)  # v1 is the assignment's text verbatim
    pinned = {
        "v2": "8b090b2f324b661f1fb26186a6d945d2c5e214637e3dd484c0769b879cdccd5a",
        "v3": "d7505121f2c9511a3b06db0a5a61a6f9d75b5e4e093dbd85e6635f21ee33b998",
        "r1": "f1a05c6b998c0299e592c5a071863e94b613ae9b33ee9c30855f5ef9aa9f36af",
        "r2": "0c17f5c5589657bd8ee2263cbe2e30d3fd1ca55212646944b6fcbcb7b81e0511",
        "r3": "d3f734a0060f79fa91044872192a1286de2428937c30423431f0b486cbf168bd",
        "k1": "b4860baa434fa4e31f380c3ef4956ab4fa63b1fc3bc25966b712f0d233225a8c",
        "k2": "9f5ff9483f6b9b83ca28541a9b60265019cc90ab24c0a462633b17d171b10519",
        "k3": "b782a7c0aebe1af8a6193c432de74a0a05563c37f913bddac7af226985f66ae9",
        "k4": "49e6a0af5332df7231e92964cd83e7bd493be9e40b1b7bea93802d0cefe17525",
        "r5": "ab3c484c68c06fff1c9102ff75600caaecb7f63e1bef0b07dce16a69a4535923",  # replan bench (J49-J53)
    }
    for key, digest in pinned.items():
        assert sha256_text({**PLANNER_PROMPTS, **REPLAN_PROMPTS, **CHECK_WRITER_PROMPTS}[key]) == digest, key


def test_preset_expands_to_the_evaluated_flags_and_explicit_flags_still_win() -> None:
    from experiments.local_adaptive.cli import _planner_cfg_from_args, _settings_from_args, build_parser, expand_preset
    from experiments.local_adaptive.freeze import CANDIDATE_FLAGS

    argv = expand_preset(["--base-url", "http://127.0.0.1:11434", "submit", "--repo", "x", "--request", "do it",
                          "--preset", "candidate2", "--worker", "qwen2.5-coder:7b"])
    assert argv[:3] == ["--base-url", "http://127.0.0.1:11434", "submit"]
    args = build_parser().parse_args(argv)
    settings, planner = _settings_from_args(args, "adaptive"), _planner_cfg_from_args(args)
    assert (planner.think, planner.num_predict, settings.prompt_version, settings.replan_version) == ("high", 30720,
                                                                                                     "v3", "r3")
    assert (settings.output_budget, settings.scope_policy, settings.plan_checks, settings.runtime_retries) == (
        "fit", "plan_owns_shared", False, 2)
    assert (settings.worker.feedback_version, settings.worker.escalation_top_p, args.worker) == ("f4", 1.0,
                                                                                                 "qwen2.5-coder:7b")
    first = build_parser().parse_args(expand_preset(["run", "--task", "DEV-CONTROL", "--preset", "candidate1"]))
    assert (first.check_writer_effort, first.scope_policy) == ("medium", "plan_owns")
    third = build_parser().parse_args(expand_preset(["run", "--task", "DEV-CONTROL", "--preset", "candidate3"]))
    from experiments.local_adaptive.cli import _worker_cfg_from_args

    settings3, planner3 = _settings_from_args(third, "adaptive"), _planner_cfg_from_args(third)
    assert (planner3.num_ctx, planner3.num_predict, planner3.hard_ceiling_s, settings3.planner_resamples) == (
        49152, 45056, 60000.0, 1)
    assert (settings3.replan_version, settings3.team_tests, _worker_cfg_from_args(third).hard_ceiling_s) == (
        "r3", True, 9000.0)
    assert settings3.worker.spec_review == "off" and CANDIDATE_FLAGS["3"]["worker"].count("--spec-review") == 1
    fourth = build_parser().parse_args(expand_preset(["run", "--task", "DEV-CONTROL", "--preset", "candidate4"]))
    from experiments.local_adaptive.cli import _decider_cfg_from_args

    settings4, planner4 = _settings_from_args(fourth, "adaptive"), _planner_cfg_from_args(fourth)
    decider4 = _decider_cfg_from_args(fourth)
    assert planner4 == planner3 and _decider_cfg_from_args(third) is None
    assert (decider4.role, decider4.model, decider4.think, decider4.sampling.temperature) == ("decider", "gpt-oss:20b",
                                                                                              "low", 0.0)
    assert (decider4.num_ctx, decider4.placement) == (planner4.num_ctx, planner4.placement)  # no reload before a replan
    assert (settings4.worker.done_check_mode, settings4.undo_regressions, settings4.max_decision_fixes) == ("given", True, 2)
    assert (settings4.worker.feedback_version, settings4.retry_unfinished, settings4.public_fixes, settings4.diagnose,
            settings4.worker.stop_on_repeat, settings4.fresh_worker_sessions) == ("f5", True, 3, True, True, True)
    assert _worker_cfg_from_args(fourth).placement == {"num_gpu": 18, "use_mmap": True}
    assert (settings3.public_fixes, settings3.diagnose, settings3.worker.stop_on_repeat) == (0, False, False)
    assert (settings4.replan_on, settings3.replan_on) == ("given", "any")
    assert (settings4.request_tests, settings3.request_tests) == ("q1", "off")
    assert set(CANDIDATE_FLAGS) == {"1", "2", "3", "4"}
    assert expand_preset(["list"]) == ["list"]
    for bad in (["run", "--preset", "best"], ["list", "--preset", "candidate2"]):
        with pytest.raises(SystemExit):
            expand_preset(bad)


def test_candidate_4_batches_run_exactly_the_preset() -> None:
    """J86: the batch builder had its own, outdated copy of the flags."""
    from experiments.local_adaptive import cli
    from experiments.local_adaptive.batches.make_batches import confirmation_candidate4, dev_candidate4

    def parsed(argv: list[str]) -> tuple[Any, ...]:
        args = cli.build_parser().parse_args(cli.expand_preset(argv))
        planner = cli._planner_cfg_from_args(args)
        return (args.arm, cli._settings_from_args(args, args.arm), cli._worker_cfg_from_args(args), cli._decider_cfg_from_args(args),
                replace(planner, sampling=replace(planner.sampling, seed=None)))

    preset = parsed(["run", "--task", "HO2-B", "--preset", "candidate4"])
    items = [i["args"] for spec in (dev_candidate4(), confirmation_candidate4(), confirmation_candidate4(2)) for i in spec["items"]]
    adaptive = [args for args in items if "adaptive" in args]
    assert len(adaptive) == 11 and all(parsed(args) == preset for args in adaptive)
    for args in (args for args in items if args not in adaptive):  # the direct reference: same worker, no planner model
        arm, settings, worker, decider, _ = parsed(args)
        assert (arm, worker, decider, settings.worker) == ("direct", preset[2], None, preset[1].worker)
        assert (settings.diagnose, settings.public_fixes, settings.request_tests) == (False, 0, "off")


def test_hard_ceiling_flags_reach_the_role_configs_and_the_transport_ceiling() -> None:
    from experiments.local_adaptive.cli import _planner_cfg_from_args, _worker_cfg_from_args, build_parser
    from experiments.local_adaptive.transport import derive_ceiling_s

    default = build_parser().parse_args(["run", "--task", "DEV-CONTROL"])
    assert derive_ceiling_s(_worker_cfg_from_args(default)) == 4096 / 2.0 + 300.0  # unchanged default (J48)
    assert derive_ceiling_s(_planner_cfg_from_args(default)) == 16384 / 2.0 + 900.0
    args = build_parser().parse_args(["run", "--task", "DEV-CONTROL", "--worker-hard-ceiling", "9000",
                                      "--planner-hard-ceiling", "60000"])
    worker, planner = _worker_cfg_from_args(args), _planner_cfg_from_args(args)
    assert (worker.hard_ceiling_s, planner.hard_ceiling_s) == (9000.0, 60000.0)
    assert (derive_ceiling_s(worker), derive_ceiling_s(planner)) == (9000.0, 60000.0)
    # The ceiling is a transport limit only: the payload sent to the model is the same with or without it.
    from experiments.local_adaptive.transport import build_chat_payload

    assert build_chat_payload(worker, [{"role": "user", "content": "x"}]) == build_chat_payload(
        _worker_cfg_from_args(default), [{"role": "user", "content": "x"}])


def test_batch_skips_finished_runs_and_resumes_interrupted_ones(store: ExperimentStore) -> None:
    from experiments.local_adaptive.batch import plan_item

    run = {"label": "x", "args": ["run", "--task", "DEV-CONTROL", "--run-id", "exp8_batch_a"]}
    assert plan_item(run, store) == ("run", run["args"], "new run")
    for status, expected in (("completed", "skip"), ("planner_failed", "skip"), ("error", "resume"),
                             ("interrupted", "resume"), ("running", "resume"), ("invalid_tooling", "skip")):
        store.create_run(f"exp8_batch_{status}", arm=ARM_ADAPTIVE, task_id="T", status=status)
        item = {"label": status, "args": ["replay-plan", "--run-id", f"exp8_batch_{status}"]}
        action, argv, _ = plan_item(item, store)
        assert action == expected
        assert argv == (["resume", "--run-id", f"exp8_batch_{status}"] if expected == "resume" else None)
    with pytest.raises(ValueError, match="explicit --run-id"):
        plan_item({"label": "y", "args": ["run", "--task", "DEV-CONTROL"]}, store)


def test_store_runs_steps_calls_and_raw_files(store: ExperimentStore, sandbox: Path) -> None:
    store.create_run("r1", kind="fixture", arm=ARM_DIRECT, task_id="T", config={"a": 1})
    with pytest.raises(ValueError):
        store.create_run("r1")
    store.put_step("r1", "plan:0", "plan", "running", {}, started_at=1.0)
    store.put_step("r1", "plan:0", "plan", "done", {"x": "ü"}, finished_at=3.5)
    step = store.get_step("r1", "plan:0")
    assert (step["status"], step["started_at"], step["finished_at"], step["payload"]) == ("done", 1.0, 3.5, {"x": "ü"})
    assert store.record_model_call("r1", "plan:0", "planner", "m", "d", {"model": "m"}, {"ok": True}) == "c00001"
    assert store.record_model_call("r1", "plan:0", "planner", "m", "d", None, None) == "c00002"
    store.update_run("r1", status="completed", summary={"ok": True})
    assert store.get_run("r1")["summary"] == {"ok": True}
    assert [r["run_id"] for r in store.list_runs(kind="fixture")] == ["r1"]
    path = store.write_raw_text("r1", "plans/plan_0.md", "text")
    assert path == sandbox / "raw" / "r1" / "plans" / "plan_0.md" and path.read_text(encoding="utf-8") == "text"
    with pytest.raises(ValueError):
        store.raw_path("r1", "../escape.txt")
    with pytest.raises(ValueError):
        ExperimentStore(PROJECT_ROOT / "results" / "hivo_lab.db", sandbox / "raw")


def test_load_user_task_reads_text_sources_and_protects_tests(store: ExperimentStore, sandbox: Path) -> None:
    repo = sandbox / "repo"
    for rel, content in {"app.py": "def run():\n    return 0\n", "tests/test_app.py": "def test_run():\n    pass\n",
                         "pkg/x_test.py": "def test_x():\n    pass\n", "conftest.py": "\n", ".git/config": "[core]\n",
                         ".venv/pyvenv.cfg": "home = x\n", "node_modules/a.js": "x\n", ".env": "TOKEN=secret\n",
                         "big.txt": "x" * (300 * 1024)}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(content, encoding="utf-8")
    (repo / "blob.bin").write_bytes(b"\x00\x01binary")
    task = load_user_task(repo, "Make run() return 1.")
    assert set(task.files) == {"app.py", "tests/test_app.py", "pkg/x_test.py", "conftest.py"}
    assert task.public_test_paths == ("pkg/x_test.py", "tests/test_app.py")
    assert task.protected_paths == ("conftest.py",)
    assert {".git/", ".venv/", "node_modules/", ".env", "big.txt", "blob.bin"} <= set(task.skipped_files)
    assert task.id.startswith("user_repo_")

    worker = FakeWorker(files={DIRECT_HEADING: {"app.py": "def run():\n    return 1\n"}})
    summary = _run(store, sandbox, arm=ARM_DIRECT, planner=None, worker=worker, task=task)
    assert summary["status"] == "completed" and summary["task_kind"] == "user" and summary["sealed"] is None
    assert worker.calls[0]["protected_paths"] == ["conftest.py", "pkg/x_test.py", "tests/test_app.py"]
