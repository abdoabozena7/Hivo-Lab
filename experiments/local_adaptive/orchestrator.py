"""Experiment 8 host orchestrator: plan -> parse -> sequential fresh worker sessions -> integration -> replan.

Host code owns scheduling, file permissions, residency switches, validation and checkpoints; the local planner owns
work allocation. The host never manufactures assignments, never collapses a team to one worker, never substitutes
another planner effort or prompt, and never falls back to a hard-coded team in the adaptive arm. Planner and worker
identities are the two `RoleConfig` objects passed in, end to end; every model call is recorded with its role, model
and the digest reported by the latest residency switch.

Step keys (each checkpointed; `resume=True` skips completed steps and rebuilds state from the store and the
workspace on disk):

    workspace                        materialize the task in a sandbox workspace outside the checkout
    switch:planner:<r>               load the planner for round r (0 = first plan, r > 0 = replan rounds)
    plan:0 | replan:<r>              planner / replanner call (same planner RoleConfig)
    parse:<r>                        plan_reader result, or the fixed host plan of the direct/generic/replay arms
    clarify:<r>, parse:<r>:clarified logged clarification by the same planner when no assignment was found
    switch:worker:<r>                load the worker model for round r
    worker:<r>:<i>:<a>               fresh worker session for assignment index i, attempt a
    worker:<r>:<i>:<a>:child:<n>     free-delegation helper session n started by that session
    switch:<role>:<r>:resume:<k>     residency re-check before the first model step executed after a resume
    integration:<r>                  public tests (explicit public test paths) on the integrated workspace
    release[:<k>]                    unload every Hivo-owned model (also when the run is interrupted)
    evaluation                       sealed evaluation (hidden tests) when an evaluator and hidden tests exist

Runtime failures (stream stop classes http_error / connection_error / protocol_error / stall / ceiling, and worker
`model_error` / `stalled` sessions caused by them) are not task outcomes: their step is stored with status `error`,
the run ends as `error` without sealed evaluation, and `resume=True` re-runs that step. Host tooling failures (the
test runner cannot start: worker status `tooling_error`, or a `runner_error` during integration or sealed evaluation)
are handled the same way. With `RunSettings.runtime_retries` > 0, a call that hit a transient runtime failure (out
of memory, crashed runner) is first re-sent unchanged after `runtime_retry_wait_s`; every attempt is recorded and the
summary lists all runtime failures (`runtime_failures`).

Output budget (`RunSettings.output_budget`): "fixed" sends every role's num_predict as configured; "fit" caps the
num_predict of planner-model calls (planner, replanner, clarifier, check writer) at the loaded context minus a
conservative prompt estimate and records the budget in the call's effective request. With
`RunSettings.planner_resamples` > 0, a plan or replan call that stopped at its output budget or returned no visible
answer is re-sent with another seed (recorded as `planner_resample`); the first answer is used.

Team tests (`RunSettings.team_tests`): integration also runs the test files workers created during the run; the round
passes only when public tests, planner checks (if any) and team tests pass. Team tests are ordinary workspace files,
so a wrong one can be corrected in a later round; the sealed evaluator never runs or scores them.

Write scopes (`RunSettings.scope_policy`): every planner/replay round derives per-assignment scopes from its parsed
plan, the workspace files at parse time and the protected paths (`ownership.derive_write_scopes`), stores them with
the parse step and the round summary, and passes `write_scope` / `owner_map` to workers that accept them (retries
reuse the scope; under `plan_owns_shared` also `shared_files`, the files no assignment owns). Host-defined rounds
and free-delegation sessions get None.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import itertools
import json
import re
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import decider as decider_mod
from . import diagnosis as diagnosis_mod
from . import planner as planner_mod
from . import request_tests as request_mod
from . import workspace as ws
from .attribution import attribute_failures, is_test_file
from .ownership import SCOPE_NONE, SCOPE_PLAN_OWNS_SHARED, SCOPE_POLICIES, derive_write_scopes
from .plan_checks import CHECKS_DIR, checks_source, extract_plan_checks
from .plan_reader import ORDER_PLAN, parse_plan, parsed_plan_from_dict
from .residency import ModelSwitcher
from .store import ExperimentStore, elapsed_s, safe_component
from .transport import StreamResult, build_chat_payload, effective_request_record, stream_chat
from .types import (
    ARM_ADAPTIVE,
    ARM_DIRECT,
    ARM_FORCED_TEAM,
    ARM_FREE_DELEGATION,
    ARM_GENERIC_TEAM,
    ARM_PLAN_REPLAY,
    ARMS,
    EXPERIMENT_ID,
    PROJECT_ROOT,
    ROLE_CHECK_WRITER,
    ROLE_DECIDER,
    ROLE_DIAGNOSER,
    ROLE_REQUEST_TESTER,
    ROLE_CLARIFIER,
    ROLE_PLANNER,
    ROLE_REPLANNER,
    ROLE_WORKER,
    Assignment,
    ParsedPlan,
    RoleConfig,
    SealedEvaluation,
    TaskFixture,
    WorkerSessionResult,
    canonical_json,
    sha256_text,
)

if TYPE_CHECKING:
    from .worker import WorkerSettings

ChatFn = Callable[..., StreamResult]
WorkerFn = Callable[..., WorkerSessionResult]
EvaluateFn = Callable[[TaskFixture, Path], SealedEvaluation]

RUN_RUNNING = "running"
RUN_COMPLETED = "completed"
RUN_PLANNER_FAILED = "planner_failed"
RUN_PLAN_UNPARSEABLE = "plan_unparseable"
RUN_CANCELLED = "cancelled"
RUN_ERROR = "error"
RUN_INTERRUPTED = "interrupted"  # left by an interruption (e.g. KeyboardInterrupt); resumable

STEP_RUNNING = "running"
STEP_DONE = "done"
STEP_FAILED = "failed"  # a model outcome (kept on resume)
STEP_CANCELLED = "cancelled"
STEP_ERROR = "error"  # transport/runtime failure: never reused, re-run on resume

# Stream stop classes that describe the runtime, not the model's answer (see transport.StreamResult).
TRANSPORT_STOP_CLASSES = frozenset({"http_error", "connection_error", "protocol_error", "stall", "ceiling"})
TRANSPORT_WORKER_STATUSES = frozenset({"model_error", "stalled"})
TOOLING_WORKER_STATUS = "tooling_error"

PLANNER_ARMS = (ARM_ADAPTIVE, ARM_FORCED_TEAM, ARM_FREE_DELEGATION)
REPLAY_DISPATCH_MODES = ("host", "free_delegation")
GENERIC_ARMS = (ARM_DIRECT, ARM_GENERIC_TEAM)

OUTPUT_BUDGET_FIXED = "fixed"
OUTPUT_BUDGET_FIT = "fit"
OUTPUT_BUDGETS = (OUTPUT_BUDGET_FIXED, OUTPUT_BUDGET_FIT)
# Conservative prompt estimate for the "fit" budget: measured gpt-oss prompts run 3.5-4.4 characters per token
# (template included), so characters / 3 over-estimates; the margin leaves room for the chat template.
BUDGET_CHARS_PER_TOKEN = 3.0
BUDGET_MESSAGE_OVERHEAD_TOKENS = 64
BUDGET_MARGIN_TOKENS = 384
BUDGET_MIN_TOKENS = 1024
# Runtime failures worth re-sending unchanged: the runner ran out of (GPU or host) memory or crashed.
RETRYABLE_RUNTIME_ERROR = re.compile(r"(?i)out of memory|cuda error|cudamalloc|runner process (?:has )?(?:terminated|"
                                     r"exited)|unexpectedly stopped|model runner")
# Seed offset per planner resample (RunSettings.planner_resamples): attempt k uses the configured seed + k * step.
PLANNER_RESAMPLE_SEED_STEP = 1000

DIRECT_HEADING = "Complete the user request"
FREE_DELEGATION_HEADING = "Carry out the team plan"
DECISION_FIX_HEADING = "Fix the confirmed bugs"
PUBLIC_FIX_HEADING = "Fix the failing given tests"
DIAGNOSIS_PREDICT = 8192
REQUEST_TESTS_PREDICT = 8192
PREVIOUS_ATTEMPT_HEADER = "## Previous attempt evidence"
NOTE_CHARS = 1500
EVIDENCE_OUTPUT_CHARS = 3000
MAX_USER_FILE_BYTES = ws.MAX_FILE_BYTES

# Fixed generic team for ARM_GENERIC_TEAM: identical for every task, no planner involved.
GENERIC_TEAM_V1: list[tuple[str, str]] = [
    ("Implementer",
     "Implement the user request in the repository. Inspect the relevant files first, make a complete set of code "
     "changes that satisfies every requirement, and run the public tests. Do not edit protected test files. Hand off "
     "a short note listing the files you changed, what you implemented and anything left unfinished."),
    ("Tester",
     "Check the current implementation against every requirement in the user request. Read the changed files and "
     "the public tests, run the tests and look for requirements or edge cases the code does not handle yet. Fix the "
     "defects you find in the source files, never in protected test files. Hand off a note listing the problems "
     "found, the fixes made and any remaining failures."),
    ("Integrator and reviewer",
     "Make sure the whole repository works together and satisfies the user request. Review the earlier handoff "
     "notes and the changed files, resolve inconsistencies between modules, run the full public test suite and fix "
     "remaining failures in the source files. Hand off a final note summarizing the state of the repository and the "
     "test results."),
]
# Fixed repair assignment for the direct/generic parity rounds (public check results arrive as a host handoff).
GENERIC_REPAIR_V1: tuple[str, str] = (
    "Repair the failing public checks",
    "The integrated repository does not pass the public checks yet. Read the public check results and the earlier "
    "handoff notes, inspect the relevant source files, find the cause of each failure and fix it in the source "
    "files without editing protected test files. Keep the work that already passes. Run the public tests until they "
    "pass, then hand off a note listing the causes and the fixes.",
)

_PHASES = {
    "workspace": "workspace", "switch": "switching", "release": "switching", "plan": "planning",
    "replan": "planning", "clarify": "planning", "parse": "parsing", "worker": "workers",
    "integration": "integration", "evaluation": "evaluation", "decide": "deciding",
    "request_tests": "deciding", "request_check": "deciding", "diagnose": "deciding",
}
_NESTED_STEP_TYPES = {"delegate"}  # child sessions run inside a parent session's wall time

_SKIP_DIRS = frozenset({".git", ".hg", ".svn", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
                        ".ruff_cache", ".tox", ".nox", ".cache", ".eggs", ".ipynb_checkpoints", "htmlcov", ".venv",
                        "venv", "env", "virtualenv", ".idea", ".vscode"})


@dataclass
class RunSettings:
    arm: str = ARM_ADAPTIVE
    prompt_version: str = "v1"
    replan_version: str = "r1"
    max_replans: int = 2
    clarify_on_parse_failure: bool = True
    max_attempts_per_assignment: int = 2
    generic_repair_rounds: int = 2  # parity rounds for direct/generic arms (a fixed generic repair assignment)
    forced_min_workers: int | None = None  # only for ARM_FORCED_TEAM, uses prompt "<prompt_version>_forced"
    worker: "WorkerSettings | None" = None
    test_timeout_s: float = 180.0
    scope_policy: str = SCOPE_NONE  # ownership.SCOPE_* : plan-derived write scopes for planner/replay rounds
    # plan_replay only: "free_delegation" gives the saved plan to one root worker that may DELEGATE (matched
    # comparison with host dispatch of the same plan); "host" dispatches each assignment.
    replay_dispatch: str = "host"
    # Planner checks (prompt v4 / r4): save the pytest blocks of each planner/replay round as protected test files
    # under plan_checks/, run them at integration and require them (with the public tests) to end the run early.
    # With a check-writer RoleConfig the checks come from one check-writer call per code-changing assignment.
    plan_checks: bool = False
    check_writer_version: str = "k1"
    # Team tests: integration also runs the test files workers created during this run; the round passes only when
    # they pass too, and their failures (labelled as worker-written, possibly wrong) reach the replanner and workers.
    team_tests: bool = False
    # Output budget of planner-model calls (planner, replanner, clarifier, check writer): "fixed" sends each role's
    # num_predict as configured; "fit" caps it at the context left after the estimated prompt, so a long prompt
    # (a replan with evidence) never asks for more tokens than the loaded context can hold.
    output_budget: str = OUTPUT_BUDGET_FIXED
    # Re-send a model call after a transient runtime failure (out of memory, crashed runner): same request, after
    # `runtime_retry_wait_s`. Every attempt is recorded; 0 keeps the failure as a resumable run error.
    runtime_retries: int = 0
    runtime_retry_wait_s: float = 30.0
    # Re-send a plan or replan call that stopped at its output budget (`length`) or ended without visible text, with
    # the seed moved by PLANNER_RESAMPLE_SEED_STEP per attempt: High's output length varies widely between samples of
    # the same input (J45, J49, J52). Every attempt is recorded (`planner_resample`); 0 keeps the first outcome.
    planner_resamples: int = 0
    # Undo a worker session after which fewer public tests pass than before it: restore the files, tell the worker and
    # the later ones why, and let the assignment use its next attempt. Without it a later session can break a fix
    # that already worked, and the run keeps the latest workspace instead of the best one (J69, J72, J76). Once request
    # tests are written, a session is also undone when one that agreed with the code no longer does (J88).
    undo_regressions: bool = False
    # With a decider RoleConfig (decider.py): at most this many rounds send the bugs it confirmed straight to one worker,
    # with the required values, before a planner replan is used.
    max_decision_fixes: int = 2
    # Before the gate opens, the decider's model writes tests from the request alone (prompt version; "off" = none). A
    # difference that the blind decider confirms goes to a worker once (request_tests.py). It never starts a planner replan
    # and does not hold the gate afterwards: both answers can share a misreading, and a replan that followed one broke a
    # finished program (J87).
    request_tests: str = "off"
    # "any": every closed gate can lead to a planner replan. "given": only failing given tests can. With them passing, a
    # confirmed finding about a team test goes to a worker once and an open one stays on record: in 12 stored rounds that
    # began with a High replan after the given tests passed, the hidden score rose by 2 in total, for 30 hours (J88).
    replan_on: str = "any"
    # Given tests are always right, so a failing one needs no judgement (J83). A worker that finishes while a given test
    # that uses only its files still fails gets its next attempt. After each plan at most `public_fixes` rounds send
    # failing given tests, with the values at the failing line, to one worker before a planner replan is used.
    # Such a round has one attempt, and another one follows only when it made more given tests pass: on the bench no second
    # attempt with the same diagnosis helped (0 of 10), while progress changes what is left to diagnose (J85).
    retry_unfinished: bool = False
    public_fixes: int = 0
    # When given tests fail, the decider's model names the faulty lines in words (diagnosis.py). The fix worker and the
    # replanner get them; the diagnosis contains no code.
    diagnose: bool = False
    # Reload the worker's model before every session but the first after a switch (see ModelSwitcher.switch_to, `fresh`).
    fresh_worker_sessions: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = {k: v for k, v in asdict(self).items() if k != "worker"}
        worker = self.worker
        data["worker"] = asdict(worker) if is_dataclass(worker) else (dict(vars(worker)) if worker is not None else None)
        return data


@dataclass
class UserTask:
    """A new real request without hidden tests (submitted with `load_user_task`)."""

    id: str
    request: str
    files: dict[str, str]
    public_test_paths: tuple[str, ...]
    protected_paths: tuple[str, ...] = ()
    skipped_files: tuple[str, ...] = ()


def _is_venv(path: Path) -> bool:
    return path.name in ("venv", ".venv", "env", "virtualenv") or (path / "pyvenv.cfg").is_file()


def load_user_task(repo_dir: Path, request: str, task_id: str | None = None) -> UserTask:
    """Read a repository as a `UserTask`: UTF-8 text files only.

    Skips VCS directories, virtual environments, caches, node_modules, binaries, `.env` secret files and files over
    256 KB. `test_*.py` / `*_test.py` become public tests (protected); `conftest.py` files are protected too.
    """
    root = Path(repo_dir).resolve()
    if not root.is_dir():
        raise ValueError(f"not a directory: {repo_dir}")
    if not request or not request.strip():
        raise ValueError("the request must not be empty")
    files: dict[str, str] = {}
    skipped: list[str] = []
    stack = [root]
    while stack:
        folder = stack.pop()
        for entry in sorted(folder.iterdir(), key=lambda p: p.name, reverse=True):
            rel = entry.relative_to(root).as_posix()
            if entry.is_symlink():
                skipped.append(rel)
            elif entry.is_dir():
                if entry.name in _SKIP_DIRS or entry.name.endswith(".egg-info") or _is_venv(entry):
                    skipped.append(rel + "/")
                else:
                    stack.append(entry)
            elif entry.is_file():
                if entry.name == ".env" or entry.name.startswith(".env.") or entry.suffix in (".pyc", ".pyo"):
                    skipped.append(rel)
                    continue
                try:
                    ws.safe_relpath(rel)
                    data = entry.read_bytes() if entry.stat().st_size <= MAX_USER_FILE_BYTES else None
                    text = data.decode("utf-8") if data is not None and b"\x00" not in data[:8192] else None
                except (ws.WorkspacePathError, UnicodeDecodeError, OSError):
                    text = None
                if text is None:
                    skipped.append(rel)
                else:
                    files[rel] = text
    if not files:
        raise ValueError(f"no readable text files under {root}")
    names = {rel: rel.rsplit("/", 1)[-1] for rel in files}
    public = tuple(sorted(rel for rel, name in names.items()
                          if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))))
    protected = tuple(sorted(rel for rel, name in names.items() if name == "conftest.py"))
    ident = task_id or f"user_{safe_component(root.name)}_{sha256_text(request)[:8]}"
    return UserTask(id=ident, request=request, files=dict(sorted(files.items())), public_test_paths=public,
                    protected_paths=protected, skipped_files=tuple(sorted(skipped)))


class _RunStop(Exception):
    def __init__(self, status: str, failure: str | None = None) -> None:
        super().__init__(failure or status)
        self.status = status
        self.failure = failure


@dataclass
class _StepRecord:
    payload: dict[str, Any]
    status: str
    reused: bool


def _bounded(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " [truncated]"


def _test_line(result: dict[str, Any] | None) -> str:
    if not result:
        return "no tests were run"
    line = (f"{result.get('passed', 0)} passed, {result.get('failed', 0)} failed, {result.get('errors', 0)} errors"
            f"{', timed out' if result.get('timed_out') else ''}")
    failing = [str(t) for t in result.get("failing_tests") or []]
    if failing:
        line += "; failing: " + ", ".join(failing[:10]) + (" ..." if len(failing) > 10 else "")
    return line


def undone_text(undone: dict[str, Any], who: str) -> str:
    """Why the host restored the files (public tests only; never sealed results)."""
    failing = [str(t) for t in undone.get("newly_failing") or []]
    if undone.get("broken_rules"):
        return (f"The host undid {who}'s changes ({', '.join(undone.get('files') or [])}), because they broke behaviour that "
                "followed the user request: " + "; ".join(undone["broken_rules"][:6]) + ". The files are back to their earlier "
                "versions; keep this behaviour.")
    return (f"The host undid {who}'s changes ({', '.join(undone.get('files') or [])}): before them "
            f"{undone.get('public_before')} public tests passed, after them only {undone.get('public_after')}."
            + (f" They broke: {', '.join(failing[:10])}." if failing else "")
            + " The files are back to their earlier versions; keep these tests passing.")


def previous_attempt_section(record: dict[str, Any]) -> str:
    """Host-written factual evidence appended after the planner's verbatim brief for a retry."""
    result = record.get("result") or {}
    undone = record.get("undone")
    changed = [] if undone else result.get("changed_files") or record.get("host_changed_files") or []
    errors = [str(e) for e in result.get("errors") or []]
    note = str(result.get("handoff_note") or "").strip()
    lines = [
        PREVIOUS_ATTEMPT_HEADER,
        f"Written by the host after attempt {record.get('attempt', 0) + 1} of this assignment "
        f"(session {record.get('session_id')}).",
        f"- Status: {result.get('status')} after {result.get('turns_used')} of {result.get('max_turns')} turns",
        f"- Files changed: {', '.join(changed) or 'none'}",
        f"- Last test result: {_test_line(result.get('last_test_result'))}",
        f"- Errors: {_bounded('; '.join(errors[-5:]), 800) if errors else 'none'}",
        f"- Handoff note: {_bounded(note, 800) if note else 'none'}",
        *([f"- {undone_text(undone, 'this attempt')}"] if undone else []),
        *(["- It finished although these given tests still fail: " + ", ".join(result["unfinished_tests"][:10])
           + ". They are correct and use only files of this assignment, so the cause is in those files. Do not send the "
             "same code again."] if result.get("unfinished_tests") else []),
    ]
    return "\n".join(lines)


def _same_load(a: RoleConfig | None, b: RoleConfig | None) -> bool:
    """True when two role configs would be served by the same loaded model instance (no reload)."""
    return (a is not None and b is not None and a.model == b.model and a.base_url == b.base_url
            and a.num_ctx == b.num_ctx and a.placement == b.placement)


def estimate_prompt_tokens(messages: list[dict[str, Any]]) -> int:
    """Upper-bound token estimate of a chat prompt for the "fit" output budget (no tokenizer call needed)."""
    chars = sum(len(str(m.get("content") or "")) for m in messages)
    return int(chars / BUDGET_CHARS_PER_TOKEN) + 1 + BUDGET_MESSAGE_OVERHEAD_TOKENS * max(1, len(messages))


def fit_output_budget(cfg: RoleConfig, messages: list[dict[str, Any]]) -> tuple[RoleConfig, dict[str, Any]]:
    """`cfg` with num_predict capped at the context left after the estimated prompt, plus the budget record."""
    estimate = estimate_prompt_tokens(messages)
    room = max(BUDGET_MIN_TOKENS, int(cfg.num_ctx) - estimate - BUDGET_MARGIN_TOKENS)
    capped = room < int(cfg.num_predict)
    record = {"policy": OUTPUT_BUDGET_FIT, "configured_num_predict": cfg.num_predict, "num_ctx": cfg.num_ctx,
              "estimated_prompt_tokens": estimate, "num_predict": room if capped else cfg.num_predict,
              "capped": capped}
    return (replace(cfg, num_predict=room) if capped else cfg), record


def _matches_except(cfg: RoleConfig, expected: RoleConfig | None, *, budget: bool, seed: bool) -> bool:
    """True when `cfg` equals the role's configured `expected` apart from a fitted num_predict and/or a resample seed."""
    if expected is None or not (budget or seed):
        return False
    if budget:
        cfg = replace(cfg, num_predict=expected.num_predict)
    if seed:
        cfg = replace(cfg, sampling=replace(cfg.sampling, seed=expected.sampling.seed))
    return cfg == expected


def _resample_wanted(result: Any) -> bool:
    """A planner-model answer worth another sample: it stopped at its output budget, or it stopped naturally with no
    visible text (gpt-oss can end after its reasoning without writing the answer; J25, J53). Runtime failures are
    handled by runtime retries instead."""
    stop = getattr(result, "stop_class", None)
    return stop == "length" or (stop == "stop" and not getattr(result, "visible", True))


def retryable_runtime_failure(result: Any) -> bool:
    """A transient runtime failure (out of memory, crashed runner) that may succeed when re-sent unchanged.

    `result` is a StreamResult or its recorded dict form."""
    get = result.get if isinstance(result, dict) else (lambda name: getattr(result, name, None))
    return get("stop_class") == "http_error" and bool(RETRYABLE_RUNTIME_ERROR.search(str(get("error") or "")))


def plan_checks_evidence_text(checks: dict[str, Any], round_: int) -> str:
    """Results of the planner's own checks (plan_checks/), labelled as such for the replanner and workers."""
    head = (f"Planner checks (plan_checks/, written from your earlier plan) after round {round_}: "
            f"{checks.get('passed', 0)} passed, {checks.get('failed', 0)} failed, {checks.get('errors', 0)} errors, "
            f"{checks.get('collected', 0)} collected.")
    parts = [head]
    failing = [str(t) for t in checks.get("failing_tests") or []]
    if failing:
        parts.append("Failing planner checks:\n" + "\n".join(f"- {t}" for t in failing[:30]))
    excerpt = str(checks.get("output_excerpt") or "").strip()
    if excerpt and not checks.get("all_passed"):
        parts.append("Output excerpt:\n" + excerpt[-EVIDENCE_OUTPUT_CHARS:])
    return "\n\n".join(parts)


def team_tests_evidence_text(team: dict[str, Any], round_: int) -> str:
    """Results of the test files workers wrote during this run, labelled as such for the replanner and workers."""
    head = (f"Team tests (test files written by workers during this run; a team test can itself be wrong) after round "
            f"{round_}: {team.get('passed', 0)} passed, {team.get('failed', 0)} failed, {team.get('errors', 0)} errors, "
            f"{team.get('collected', 0)} collected{', timed out' if team.get('timed_out') else ''}.")
    parts = [head]
    failing = [str(t) for t in team.get("failing_tests") or []]
    if failing:
        parts.append("Failing team tests:\n" + "\n".join(f"- {t}" for t in failing[:30]))
    excerpt = str(team.get("output_excerpt") or "").strip()
    if excerpt and not team.get("all_passed"):
        parts.append("Output excerpt:\n" + excerpt[-EVIDENCE_OUTPUT_CHARS:])
    if not team.get("all_passed"):
        parts.append("Where a team test contradicts the user request, the test is wrong: have it corrected instead of "
                     "changing code that follows the request.")
    return "\n\n".join(parts)


def _checks_brief(checks: dict[str, Any] | None) -> dict[str, Any] | None:
    if checks is None:
        return None
    keys = ("passed", "failed", "errors", "collected", "all_passed", "failing_tests", "output_excerpt", "targets")
    return {k: checks.get(k) for k in keys}


def evidence_text(summary: dict[str, Any], round_: int) -> str:
    """Public integration evidence only (never sealed or hidden-test results)."""
    head = (f"Public tests after round {round_}: {summary.get('passed', 0)} passed, {summary.get('failed', 0)} failed, "
            f"{summary.get('errors', 0)} errors, {summary.get('collected', 0)} collected"
            f"{', timed out' if summary.get('timed_out') else ''} (exit code {summary.get('exit_code')}).")
    parts = [head]
    failing = [str(t) for t in summary.get("failing_tests") or []]
    if failing:
        parts.append("Failing tests:\n" + "\n".join(f"- {t}" for t in failing[:30]))
    excerpt = str(summary.get("output_excerpt") or "").strip()
    if excerpt:
        parts.append("Output excerpt:\n" + excerpt[-EVIDENCE_OUTPUT_CHARS:])
    if summary.get("values"):
        parts.append(ws.values_text(summary["values"]))
    if summary.get("causes"):
        parts.append(diagnosis_mod.diagnosis_text(summary["causes"]))
    return "\n\n".join(part for part in parts if part)


def outcomes_text(sessions: list[dict[str, Any]]) -> str:
    """Factual summary of every worker session so far: heading, status, changed files and handoff note."""
    if not sessions:
        return "No worker sessions ran."
    blocks = []
    for item in sessions:
        result = item.get("result") or {}
        undone = item.get("undone")
        changed = [] if undone else result.get("changed_files") or item.get("host_changed_files") or []
        note = undone_text(undone, "this session") if undone else str(result.get("handoff_note") or "").strip()
        owner = (f"helper of {item['parent_session_id']}" if item.get("parent_session_id")
                 else f"assignment {item.get('assignment_index')}")
        blocks.append("\n".join([
            f"- Round {item.get('round')}, {owner}, attempt {item.get('attempt', 0) + 1}: {item.get('heading')}",
            f"  Status: {result.get('status')} ({result.get('turns_used')} turns)",
            f"  Changed files: {', '.join(changed) or 'none'}",
            f"  Handoff note: {_bounded(note, NOTE_CHARS) if note else '(none)'}",
        ]))
    return "\n".join(blocks)


def fixed_plan(items: list[tuple[str, str]], *, method: str = "host_fixed") -> ParsedPlan:
    """A host-defined plan (direct/generic arms); not a planner output and never used by the adaptive arm."""
    text = "\n\n".join(f"## {heading}\n\n{brief}" for heading, brief in items)
    assignments = [Assignment(index=i, heading=h, brief=b, source_line=None) for i, (h, b) in enumerate(items)]
    return ParsedPlan(plan_text=text, plan_sha256=sha256_text(text), assignments=assignments,
                      dispatch_order=list(range(len(items))), dispatch_order_method=ORDER_PLAN, parse_method=method)


def _read_transcript(path: Path) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            break  # torn last line from an interruption
    return records or None


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if is_dataclass(value):
        return asdict(value)
    return dict(value)


def _worker_settings_with(base: Any, allow_delegate: bool) -> Any:
    if base is None:
        if not allow_delegate:
            return None
        from .worker import WorkerSettings  # lazy: keeps the orchestrator importable without the worker

        return WorkerSettings(allow_delegate=True)
    if getattr(base, "allow_delegate", None) == allow_delegate:
        return base
    if is_dataclass(base):
        return replace(base, allow_delegate=allow_delegate)
    clone = copy.copy(base)
    clone.allow_delegate = allow_delegate
    return clone


def _default_run_id(arm: str, task_id: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"exp8_{arm}_{safe_component(task_id)}_{stamp}"


def task_fingerprint(task: TaskFixture | UserTask) -> str:
    """Full task identity used to refuse resuming a run with a different task."""
    if isinstance(task, TaskFixture):
        return task.fingerprint()
    return sha256_text(canonical_json({"request": task.request, "files": task.files,
                                       "public_test_paths": list(task.public_test_paths),
                                       "protected_paths": list(task.protected_paths)}))


def _inside_checkout(path: Path) -> bool:
    resolved, project = path.resolve(), PROJECT_ROOT.resolve()
    return resolved == project or project in resolved.parents


def _accepts_keyword(fn: Callable[..., Any], name: str) -> bool:
    """True when `fn` can be called with keyword argument `name` (explicitly or through **kwargs)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    param = params.get(name)
    if param is not None and param.kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def team_item(index: int, heading: str, state: str, status: str | None = None,
              changed_files: list[str] | None = None) -> dict[str, Any]:
    """One entry of the `team` view given to worker sessions (worker prompt "w2")."""
    return {"index": index, "heading": heading, "state": state, "status": status,
            "changed_files": list(changed_files or [])}


def owner_map_from(scopes: list[dict[str, Any]] | None) -> dict[str, str] | None:
    """Owned path -> heading(s) of the owning assignment(s), joined with " / " (None when nothing is owned)."""
    owners: dict[str, list[str]] = {}
    for scope in scopes or []:
        for path in scope.get("allowed_existing") or []:
            owners.setdefault(path, []).append(str(scope.get("heading")))
    return {path: " / ".join(dict.fromkeys(names)) for path, names in sorted(owners.items())} or None


def decision_fix_brief(bugs: list[dict[str, Any]]) -> str:
    lines = []
    for bug in bugs:
        said = request_mod.readable(bug)
        source = (f" Rule in the request: \"{bug['rule']}\"" if bug.get("rule") else
                  f" ({bug['file']}, {bug['test']})" if bug["file"] != request_mod.TESTS_FILE else "")
        lines.append(f"- After the setup below, `{said['expression']}` must {said['required']}, but the code {said['found']}."
                     f"{source}\n```python\n{said['setup']}\n```")
    return ("The code does not do what the user request says in the cases below. Each required value was worked out from the "
            "request. Find the module that causes each case and correct it; keep everything else working. Do not change "
            "these values.\n\n" + "\n".join(lines))


def public_evidence(root: Path, targets: list[str], timeout_s: float) -> dict[str, Any]:
    """The public result plus what a fix needs: values where the program stopped and the program files each test uses."""
    values: dict[str, dict[str, Any]] = {}
    summary = ws.run_pytest(root, targets, timeout_s=timeout_s, values=values)
    return {**summary.to_dict(), "values": values,
            "attribution": attribute_failures(root, summary.failing_tests, summary.output_excerpt)}


def public_failures_text(summary: dict[str, Any]) -> str:
    """Which given tests fail, how, the program files they use and the values where the program stopped."""
    from .worker import extract_failure_details  # lazy: keeps the orchestrator importable without the worker

    failing, uses = [str(t) for t in summary.get("failing_tests") or []], summary.get("attribution") or {}
    details = extract_failure_details(str(summary.get("output_excerpt") or ""), failing_tests=failing, max_tests=8,
                                      limit=4000)
    tests = "\n".join(f"- {t}" + (f" (uses {', '.join(uses[t])})" if uses.get(t) else "") for t in failing[:30])
    return "\n\n".join(part for part in (tests, details, ws.values_text(summary.get("values") or {})) if part)


def public_fix_brief(summary: dict[str, Any], causes: list[dict[str, Any]] | None = None) -> str:
    diagnosis = diagnosis_mod.diagnosis_text(causes or [])
    start = ("Start at the line where the program stopped: read the condition that led there and check it against the "
             "values above and the user request." if ws.values_text(summary.get("values") or {}) else
             "Start in the function the failing line calls and compare what it returns with the value the test expects.")
    return ("These tests came with the task. They are correct and cannot be changed, but the program does not pass them:\n"
            f"{public_failures_text(summary)}\n\n" + (f"{diagnosis}\n\n" if diagnosis else "") +
            f"Several failures can have one cause. {start} Correct the module that causes the failure and keep everything else "
            "working.")


class _DeciderFailure(RuntimeError):
    """The decider call failed in the runtime (not an answer); the step is re-run on resume."""


class _TaskRun:
    """State of one run_task invocation; rebuilt step by step from the store when resuming."""

    def __init__(self, task: TaskFixture | UserTask, *, planner_cfg: RoleConfig | None, worker_cfg: RoleConfig,
                 settings: RunSettings, store: ExperimentStore, run_id: str | None, chat_fn: ChatFn,
                 switcher: Any, worker_fn: WorkerFn | None, evaluate_fn: EvaluateFn | None,
                 replay_plan: ParsedPlan | None, workspace_root: Path | None,
                 cancel_event: threading.Event | None, resume: bool,
                 check_writer_cfg: RoleConfig | None = None, decider_cfg: RoleConfig | None = None) -> None:
        arm = settings.arm
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}")
        if worker_cfg.role != ROLE_WORKER:
            raise ValueError(f"worker_cfg must have role {ROLE_WORKER!r}, got {worker_cfg.role!r}")
        if check_writer_cfg is not None:
            if check_writer_cfg.role != ROLE_CHECK_WRITER:
                raise ValueError(f"check_writer_cfg must have role {ROLE_CHECK_WRITER!r}")
            if not settings.plan_checks or arm not in (*PLANNER_ARMS, ARM_PLAN_REPLAY):
                raise ValueError("a check writer needs settings.plan_checks and a planner or plan_replay arm")
            if settings.check_writer_version not in planner_mod.CHECK_WRITER_PROMPTS:
                raise ValueError(f"unknown check writer prompt version {settings.check_writer_version!r}")
        self.check_writer_cfg = check_writer_cfg
        if decider_cfg is not None:
            if decider_cfg.role != ROLE_DECIDER:
                raise ValueError(f"decider_cfg must have role {ROLE_DECIDER!r}")
            if not settings.team_tests:
                raise ValueError("a decider judges failing team tests and needs settings.team_tests")
        self.decider_cfg = decider_cfg
        self.diagnoser_cfg = None
        if settings.diagnose:
            if decider_cfg is None:
                raise ValueError("a diagnosis is made by the decider's model and needs a decider")
            self.diagnoser_cfg = replace(decider_cfg, role=ROLE_DIAGNOSER, num_predict=DIAGNOSIS_PREDICT, label="diagnoser")
        self.request_tester_cfg = None
        if settings.request_tests != "off":
            if settings.request_tests not in request_mod.REQUEST_TEST_PROMPTS:
                raise ValueError(f"unknown request test prompt version {settings.request_tests!r}")
            if decider_cfg is None:
                raise ValueError("request tests need a decider to confirm them")
            self.request_tester_cfg = replace(decider_cfg, role=ROLE_REQUEST_TESTER, num_predict=REQUEST_TESTS_PREDICT,
                                              label="request_tester")
        if arm in PLANNER_ARMS:
            if planner_cfg is None or planner_cfg.role != ROLE_PLANNER:
                raise ValueError(f"arm {arm!r} needs a planner RoleConfig with role {ROLE_PLANNER!r}")
            version = self._planner_version(settings)
            if version not in planner_mod.PLANNER_PROMPTS:
                raise ValueError(f"unknown planner prompt version {version!r}")
            if settings.replan_version not in planner_mod.REPLAN_PROMPTS:
                raise ValueError(f"unknown replan prompt version {settings.replan_version!r}")
        if arm == ARM_FORCED_TEAM:
            if settings.forced_min_workers is None or settings.forced_min_workers < 2:
                raise ValueError("the forced_team arm needs settings.forced_min_workers >= 2")
        elif settings.forced_min_workers is not None:
            raise ValueError("forced_min_workers is only valid for the forced_team arm")
        if arm == ARM_PLAN_REPLAY and (replay_plan is None or not replay_plan.assignments):
            raise ValueError("the plan_replay arm needs a replay_plan with at least one assignment")
        if arm != ARM_FREE_DELEGATION and getattr(settings.worker, "allow_delegate", False):
            raise ValueError("worker delegation is only allowed in the free_delegation arm")
        if settings.replan_on not in ("any", "given"):
            raise ValueError(f"unknown replan_on {settings.replan_on!r}; expected any or given")
        if settings.scope_policy not in SCOPE_POLICIES:
            raise ValueError(f"unknown scope policy {settings.scope_policy!r}; expected one of {SCOPE_POLICIES}")
        if settings.replay_dispatch not in REPLAY_DISPATCH_MODES:
            raise ValueError(f"unknown replay dispatch {settings.replay_dispatch!r}")
        if settings.replay_dispatch != "host" and arm != ARM_PLAN_REPLAY:
            raise ValueError("replay_dispatch is only valid for the plan_replay arm")
        if settings.output_budget not in OUTPUT_BUDGETS:
            raise ValueError(f"unknown output budget {settings.output_budget!r}; expected one of {OUTPUT_BUDGETS}")
        if settings.runtime_retries < 0 or settings.runtime_retry_wait_s < 0:
            raise ValueError("runtime_retries and runtime_retry_wait_s must be >= 0")
        if settings.planner_resamples < 0:
            raise ValueError("planner_resamples must be >= 0")
        if workspace_root is not None and _inside_checkout(Path(workspace_root)):
            raise ValueError(f"workspaces must live outside the checkout: {workspace_root}")
        if switcher is None and planner_cfg is not None and arm in PLANNER_ARMS \
                and planner_cfg.base_url.rstrip("/") != worker_cfg.base_url.rstrip("/"):
            raise ValueError("planner and worker must use the same local runtime for sequential residency")

        self.task = task
        self.planner_cfg = planner_cfg
        self.worker_cfg = worker_cfg
        self.settings = settings
        self.store = store
        self.chat_fn = chat_fn
        self.evaluate_fn = evaluate_fn
        self.replay_plan = replay_plan
        self.workspace_root = Path(workspace_root) if workspace_root is not None else None
        self.cancel_event = cancel_event
        self.resume = resume
        if worker_fn is None:
            from .worker import run_worker_session  # lazy import

            worker_fn = run_worker_session
        self.worker_fn = worker_fn
        self.worker_accepts_team = _accepts_keyword(worker_fn, "team")
        self.worker_accepts_scope = _accepts_keyword(worker_fn, "write_scope")
        self.worker_accepts_owner_map = _accepts_keyword(worker_fn, "owner_map")
        self.worker_accepts_shared = _accepts_keyword(worker_fn, "shared_files")
        if switcher is None:
            owned = {m for m in (worker_cfg.model, planner_cfg.model if planner_cfg else None) if m} if resume else None
            switcher = ModelSwitcher(worker_cfg.base_url, owned=owned)
        self.switcher = switcher
        if run_id is None:
            base = _default_run_id(arm, task.id)
            run_id, n = base, 1
            while store.get_run(run_id) is not None:
                n += 1
                run_id = f"{base}_{n}"
        self.run_id = run_id
        self.protected = tuple(sorted(set(task.public_test_paths) | set(task.protected_paths)))

        self.workspace: Path | None = None
        self.baseline: dict[str, str] = {}
        self.digests: dict[str, str] = {}
        self.resident: str | None = None
        self.last_target: str | None = None
        self.switched_here = False
        self.rounds: list[dict[str, Any]] = []
        self.sessions: list[dict[str, Any]] = []
        self.handoff_log: list[dict[str, Any]] = []
        self.switches: list[dict[str, Any]] = []
        self.integrations: list[dict[str, Any]] = []
        self.latest_plan_text = ""
        self.replans_used = 0
        self.repairs_used = 0
        self.decision_fixes_used = 0
        self.public_fixes_used = 0
        self.public_fixes_since_plan = 0
        self.public_before_fix = 0  # given tests that passed before the latest fix round
        self.worker_used = False  # a worker session has run since the worker's model was loaded
        self.request_files: list[dict[str, Any]] = []  # the written request tests, once there are any
        self.bugs_sent: set[str] = set()  # confirmed bugs that a worker has already been given
        self.decision_answers: dict[str, str | None] = {}  # question sha -> value the decider gave
        self.sealed: dict[str, Any] | None = None
        self.final_files: dict[str, str] | None = None
        self.executed_steps: list[str] = []
        self.skipped_steps: list[str] = []
        self.error_trace: str | None = None
        self.resumed = False
        self.last_stop: dict[str, str | None] = {}  # step key -> stop class of its latest model call
        self.round_scopes: dict[int, list[dict[str, Any]] | None] = {}  # round -> scopes in assignment order
        self.check_files: dict[str, str] = {}  # planner checks of the current round: path -> source

    # ----------------------------------------------------------------------------------------- framework

    @staticmethod
    def _planner_version(settings: RunSettings) -> str:
        return f"{settings.prompt_version}_forced" if settings.arm == ARM_FORCED_TEAM else settings.prompt_version

    def _config(self) -> dict[str, Any]:
        task = self.task
        return {
            "experiment": EXPERIMENT_ID,
            "arm": self.settings.arm,
            "settings": self.settings.to_dict(),
            "planner": self.planner_cfg.to_dict() if self.planner_cfg else None,
            "worker": self.worker_cfg.to_dict(),
            "planner_config_sha256": sha256_text(canonical_json(self.planner_cfg.to_dict())) if self.planner_cfg else None,
            "worker_config_sha256": sha256_text(canonical_json(self.worker_cfg.to_dict())),
            "check_writer": self.check_writer_cfg.to_dict() if self.check_writer_cfg else None,
            "check_writer_config_sha256": (sha256_text(canonical_json(self.check_writer_cfg.to_dict()))
                                           if self.check_writer_cfg else None),
            "decider": self.decider_cfg.to_dict() if self.decider_cfg else None,
            "decider_config_sha256": (sha256_text(canonical_json(self.decider_cfg.to_dict()))
                                      if self.decider_cfg else None),
            "task": {
                "id": task.id,
                "kind": "fixture" if isinstance(task, TaskFixture) else "user",
                "category": getattr(task, "category", None),
                "request_sha256": sha256_text(task.request),
                "files_sha256": sha256_text(canonical_json(task.files)),
                "fingerprint": task_fingerprint(task),
                "public_test_paths": list(task.public_test_paths),
                "protected_paths": list(self.protected),
            },
            "replay_plan_sha256": self.replay_plan.plan_sha256 if self.replay_plan else None,
        }

    def _open(self) -> None:
        config = self._config()
        existing = self.store.get_run(self.run_id)
        if existing is None:
            self.store.create_run(self.run_id, kind=config["task"]["kind"], arm=self.settings.arm,
                                  task_id=self.task.id, config=config)
            return
        if not self.resume:
            raise ValueError(f"run {self.run_id!r} already exists; pass resume=True to continue it")
        old = existing["config"] or {}
        # Settings added after a run started default to their old behavior, so older runs stay resumable (the
        # nested worker settings too: a worker field added later takes its default).
        old_settings = {**RunSettings().to_dict(), **(old.get("settings") or {})}
        worker = self.settings.worker
        if is_dataclass(worker) and isinstance(old_settings.get("worker"), dict):
            old_settings["worker"] = {**asdict(type(worker)()), **old_settings["worker"]}
        old = {**old, "settings": old_settings}
        for key in ("arm", "settings", "planner_config_sha256", "worker_config_sha256", "replay_plan_sha256",
                    "check_writer_config_sha256", "decider_config_sha256"):
            if old.get(key) != config.get(key):
                raise ValueError(f"cannot resume {self.run_id!r}: {key} differs from the stored run")
        old_task = old.get("task") or {}
        for key in ("id", "request_sha256", "files_sha256", "fingerprint"):
            if old_task.get(key) != config["task"][key]:
                raise ValueError(f"cannot resume {self.run_id!r}: the task ({key}) differs from the stored run")
        self.resumed = True
        self.store.update_run(self.run_id, status=RUN_RUNNING)

    def _step(self, key: str, step_type: str, fn: Callable[[], tuple[str, dict[str, Any]]], *,
              needs: str | None = None, round_: int = 0, rerun_failed: bool = False) -> _StepRecord:
        existing = self.store.get_step(self.run_id, key)
        if existing is not None and (existing["status"] == STEP_DONE
                                     or (existing["status"] == STEP_FAILED and not rerun_failed)):
            self.skipped_steps.append(key)
            return _StepRecord(existing["payload"] or {}, existing["status"], True)
        if needs is not None:
            self._require(needs, round_)
        started = time.time()
        self.store.put_step(self.run_id, key, step_type, STEP_RUNNING, {}, started_at=started)
        self.executed_steps.append(key)
        status, payload = fn()
        self.store.put_step(self.run_id, key, step_type, status, payload, started_at=started, finished_at=time.time())
        return _StepRecord(payload, status, False)

    def _free_key(self, base: str, start: int = 0) -> str:
        k = start
        while self.store.get_step(self.run_id, f"{base}:{k}") is not None:
            k += 1
        return f"{base}:{k}"

    def _cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def _check_cancel(self) -> None:
        if self._cancelled():
            raise _RunStop(RUN_CANCELLED, "cancelled by caller")

    # ----------------------------------------------------------------------------------- model residency

    def _switch(self, key: str, cfg: RoleConfig, role: str) -> None:
        def run() -> tuple[str, dict[str, Any]]:
            started = time.monotonic()
            event = _as_dict(self.switcher.switch_to(cfg))
            ms = round((time.monotonic() - started) * 1000, 1)
            payload = {"role": role, "from": self.last_target, "to": cfg.model, "ms": ms, "event": event}
            return (STEP_DONE if event.get("ok") else STEP_FAILED), payload

        record = self._step(key, "switch", run, rerun_failed=True)
        event = record.payload.get("event") or {}
        if event.get("target_digest"):
            self.digests[cfg.model] = str(event["target_digest"])
        self.switches.append({
            "step_key": key, "role": role, "from": record.payload.get("from"), "to": cfg.model,
            "ok": bool(event.get("ok")), "ms": record.payload.get("ms"), "load_ms": event.get("load_ms"),
            "digest": event.get("target_digest"), "error": event.get("error"),
            "runtime_version": event.get("runtime_version"),
            "unloaded": [u.get("name") for u in event.get("unloaded") or [] if isinstance(u, dict)],
            "foreign_present": list(event.get("foreign_present") or []),
            "foreign_wait_s": event.get("foreign_wait_s"),
            "reused": record.reused,
        })
        self.last_target = cfg.model
        if not record.reused:
            self.switched_here = True
            self.worker_used = False
            self.resident = role if event.get("ok") else None
        if not event.get("ok"):
            raise _RunStop(RUN_ERROR, f"{key}: could not load {cfg.model}: {event.get('error')}")

    def _require(self, role: str, round_: int) -> None:
        """Before a model step runs after a resume, re-establish residency (it is unknown after an interruption)."""
        if self.resident == role:
            return
        if role == ROLE_CHECK_WRITER and self.resident == ROLE_PLANNER \
                and _same_load(self.planner_cfg, self.check_writer_cfg):
            return  # the resident planner instance serves the check writer (same model, context and placement)
        cfg = self._cfg_for(role)
        assert cfg is not None
        self._switch(self._free_key(f"switch:{role}:{round_}:resume"), cfg, role)

    def _cfg_for(self, role: str) -> RoleConfig | None:
        if role == ROLE_WORKER:
            return self.worker_cfg
        if role == ROLE_CHECK_WRITER:
            return self.check_writer_cfg
        if role == ROLE_DECIDER:
            return self.decider_cfg
        if role == ROLE_REQUEST_TESTER:
            return self.request_tester_cfg
        if role == ROLE_DIAGNOSER:
            return self.diagnoser_cfg
        return self.planner_cfg

    def _chat(self, role: str, step_key: str) -> ChatFn:
        """Wrap chat_fn so every model call is recorded with role, model and the latest switch digest.

        With the "fit" output budget, planner-model calls get num_predict capped at the context left after the
        estimated prompt (recorded as `output_budget` in the effective request). With `runtime_retries`, a call that
        hit a transient runtime failure is re-sent unchanged after a pause; every attempt is its own recorded call.
        With `planner_resamples`, a plan or replan call that stopped at its output budget or returned no visible answer
        is re-sent with the seed moved by PLANNER_RESAMPLE_SEED_STEP per attempt (recorded as `planner_resample`).
        """
        expected = self._cfg_for(role)
        escalation = getattr(self.settings.worker, "escalation_temperature", None) if role == ROLE_WORKER else None
        escalation_top_p = getattr(self.settings.worker, "escalation_top_p", None) if escalation is not None else None
        escalated_cfg = None
        if escalation is not None and expected is not None:
            sampling = replace(expected.sampling, temperature=escalation)
            if escalation_top_p is not None:
                sampling = replace(sampling, top_p=escalation_top_p)
            escalated_cfg = replace(expected, sampling=sampling)
        resamples = self.settings.planner_resamples if role in (ROLE_PLANNER, ROLE_REPLANNER) else 0

        def send(cfg: RoleConfig, messages: list[dict[str, Any]], resample: dict[str, Any] | None,
                 **kwargs: Any) -> StreamResult:
            budget: dict[str, Any] | None = None
            if self.settings.output_budget == OUTPUT_BUDGET_FIT and role != ROLE_WORKER:
                cfg, budget = fit_output_budget(cfg, messages)
            escalated = escalated_cfg is not None and cfg != expected and cfg == escalated_cfg
            attempt = 0
            while True:
                result = self.chat_fn(cfg, messages, **kwargs)
                self.last_stop[step_key] = getattr(result, "stop_class", None)
                effective = dict(getattr(result, "effective_request", None) or {})
                if not effective:
                    effective = effective_request_record(cfg, build_chat_payload(cfg, messages,
                                                                                 tools=kwargs.get("tools"),
                                                                                 response_format=kwargs.get("response_format")))
                    effective["reconstructed_by_host"] = True
                effective["host_role"] = role
                asked_again = role in (ROLE_DECIDER, ROLE_DIAGNOSER) and expected is not None and _matches_except(
                    cfg, decider_mod.ask_again_config(expected), budget=True, seed=False)
                if asked_again:
                    effective["decider_asked_again"] = True
                effective["role_config_matches"] = cfg is expected or cfg == expected or escalated or asked_again or (
                    _matches_except(cfg, expected, budget=budget is not None, seed=resample is not None))
                if budget is not None:
                    effective["output_budget"] = budget
                if escalated:
                    effective["sampling_escalation"] = {"temperature": escalation,
                                                        "configured_temperature": expected.sampling.temperature}
                    if escalation_top_p is not None:
                        effective["sampling_escalation"].update(top_p=escalation_top_p,
                                                                configured_top_p=expected.sampling.top_p)
                if resample is not None:
                    effective["planner_resample"] = resample
                if attempt:
                    effective["runtime_retry"] = attempt
                response = _as_dict(result)
                response.pop("effective_request", None)
                self.store.record_model_call(self.run_id, step_key, role, cfg.model, self.digests.get(cfg.model),
                                             effective, response)
                if (attempt >= self.settings.runtime_retries or not retryable_runtime_failure(result)
                        or self._cancelled()):
                    return result
                attempt += 1
                self._wait_before_retry()

        def chat(cfg: RoleConfig, messages: list[dict[str, Any]], **kwargs: Any) -> StreamResult:
            result = send(cfg, messages, None, **kwargs)
            for number in range(1, resamples + 1):
                if not _resample_wanted(result) or self._cancelled():
                    break
                seed = (cfg.sampling.seed or 0) + PLANNER_RESAMPLE_SEED_STEP * number
                record = {"attempt": number, "seed": seed, "configured_seed": cfg.sampling.seed,
                          "previous_eval_count": getattr(result, "eval_count", None)}
                result = send(replace(cfg, sampling=replace(cfg.sampling, seed=seed)), messages, record, **kwargs)
            return result

        return chat

    def _wait_before_retry(self) -> None:
        """Pause after a transient runtime failure (the runtime frees the failed runner's memory meanwhile)."""
        deadline = time.monotonic() + float(self.settings.runtime_retry_wait_s)
        while not self._cancelled():
            left = deadline - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(1.0, left))

    # -------------------------------------------------------------------------------------------- flow

    def run(self) -> dict[str, Any]:
        self._open()
        started = time.monotonic()
        status, failure = RUN_COMPLETED, None
        try:
            try:
                self._flow()
            except _RunStop as stop:
                status, failure = stop.status, stop.failure
            self._capture_final_files()
            self._release()
            if status in (RUN_COMPLETED, RUN_PLANNER_FAILED, RUN_PLAN_UNPARSEABLE):
                try:
                    self._evaluate()
                except _RunStop as stop:
                    status, failure = stop.status, stop.failure
        except Exception as exc:  # noqa: BLE001 - host failures are recorded as run errors, never as model failures
            status, failure = RUN_ERROR, f"{type(exc).__name__}: {exc}"
            self.error_trace = traceback.format_exc(limit=12)
            try:
                self._capture_final_files()
                self._release()
            except Exception:  # noqa: BLE001
                pass
        except BaseException:
            # Interrupted (e.g. KeyboardInterrupt): keep the run resumable, but never leave models loaded.
            self.store.update_run(self.run_id, status=RUN_INTERRUPTED)
            try:
                self._release()
            except Exception:  # noqa: BLE001 - best effort while unwinding
                pass
            raise
        summary = self._summary(status, failure, round(time.monotonic() - started, 3))
        self.store.update_run(self.run_id, status=status, summary=summary)
        self.store.write_raw_json(self.run_id, "summary.json", summary)
        return summary

    def _flow(self) -> None:
        self._workspace_step()
        self._check_cancel()
        arm = self.settings.arm
        round_ = 0
        parsed = self._planner_round(0) if arm in PLANNER_ARMS else self._fixed_round(0)
        while True:
            self._dispatch(round_, parsed)
            result = self._integration(round_)
            if result is None or result.get("gate_passed", result.get("all_passed")):
                return
            bugs = result.get("team_bugs") or []
            bugs += result.get("request_bugs") or []
            failing = result if not result.get("all_passed") else None
            fix_bugs = bool(bugs) and self.decision_fixes_used < self.settings.max_decision_fixes
            fix_public = self._public_fix_next(result)
            if fix_bugs or fix_public:
                round_ += 1
                self.decision_fixes_used += int(fix_bugs)
                self.public_fixes_used += int(fix_public)
                self.public_fixes_since_plan += int(fix_public)
                self.public_before_fix = int(result.get("passed") or 0)
                parsed = self._fix_round(round_, bugs if fix_bugs else [], failing if fix_public else None)
            elif arm in PLANNER_ARMS and self.replans_used < self.settings.max_replans:
                round_ += 1
                self.replans_used += 1
                self.public_fixes_since_plan = 0
                parsed = self._planner_round(round_)
            elif arm in GENERIC_ARMS and self.repairs_used < self.settings.generic_repair_rounds:
                round_ += 1
                self.repairs_used += 1
                parsed = self._fixed_round(round_)
            else:
                return

    def _public_fix_next(self, summary: dict[str, Any]) -> bool:
        """Failing given tests go to a fix round next: the first after a plan, or one after a round that made progress."""
        return (not summary.get("all_passed") and self.public_fixes_since_plan < self.settings.public_fixes
                and (self.public_fixes_since_plan == 0 or int(summary.get("passed") or 0) > self.public_before_fix))

    def _workspace_step(self) -> None:
        def run() -> tuple[str, dict[str, Any]]:
            path = ws.new_workspace(self.run_id, root=self.workspace_root)
            ws.materialize(dict(self.task.files), path, protected=self.protected)
            return STEP_DONE, {"path": str(path), "baseline_snapshot": ws.snapshot(path),
                               "protected": list(self.protected), "file_count": len(self.task.files)}

        record = self._step("workspace", "workspace", run)
        self.workspace = Path(record.payload["path"])
        self.baseline = dict(record.payload.get("baseline_snapshot") or {})
        if not self.workspace.is_dir():
            raise _RunStop(RUN_ERROR, f"workspace missing on resume: {self.workspace}")

    # --------------------------------------------------------------------------------------- planning

    def _planner_step(self, key: str, role: str, round_: int, invoke: Callable[[ChatFn], Any], plan_file: str,
                      extra: dict[str, Any] | None = None) -> _StepRecord:
        step_type = {ROLE_PLANNER: "plan", ROLE_REPLANNER: "replan", ROLE_CLARIFIER: "clarify",
                     ROLE_CHECK_WRITER: "checkwrite"}[role]

        def run() -> tuple[str, dict[str, Any]]:
            outcome = invoke(self._chat(role, key))
            data = outcome.to_dict()
            path = self.store.write_raw_text(self.run_id, plan_file, outcome.plan_text) if outcome.plan_text else None
            stop_class = (data.get("stream") or {}).get("stop_class")
            if outcome.usable:
                status = STEP_DONE
            elif stop_class == "cancelled" or self._cancelled():
                status = STEP_CANCELLED
            elif stop_class in TRANSPORT_STOP_CLASSES or outcome.failure in TRANSPORT_STOP_CLASSES:
                status = STEP_ERROR  # runtime failure, not a planner outcome: re-run on resume
            else:
                status = STEP_FAILED
            return status, {"role": role, "outcome": data, "plan_path": str(path) if path else None, **(extra or {})}

        return self._step(key, step_type, run, needs=ROLE_CHECK_WRITER if role == ROLE_CHECK_WRITER else ROLE_PLANNER,
                          round_=round_)

    def _stop_on_planner_status(self, key: str, record: _StepRecord, view: dict[str, Any]) -> None:
        if record.status == STEP_CANCELLED:
            raise _RunStop(RUN_CANCELLED, f"{key} cancelled")
        if record.status == STEP_ERROR:
            stream = (record.payload.get("outcome") or {}).get("stream") or {}
            raise _RunStop(RUN_ERROR, f"{key}: runtime failure {view['stop_class']}: {stream.get('error')}; "
                                      "resume re-runs this step")

    @staticmethod
    def _outcome_view(record: _StepRecord) -> dict[str, Any]:
        outcome = record.payload.get("outcome") or {}
        stream = outcome.get("stream") or {}
        text = outcome.get("plan_text") or ""
        return {
            "kind": outcome.get("kind"), "prompt_version": outcome.get("prompt_version"),
            "visible": bool(stream.get("visible", bool(text.strip()))), "usable": bool(outcome.get("usable")),
            "failure": outcome.get("failure"), "stop_class": stream.get("stop_class"),
            "done_reason": stream.get("done_reason"), "plan_text": text, "plan_sha256": sha256_text(text),
            "messages_sha256": outcome.get("messages_sha256"), "prompt_eval_count": stream.get("prompt_eval_count"),
            "eval_count": stream.get("eval_count"), "wall_ms": stream.get("wall_ms"),
            "thinking": stream.get("thinking"), "plan_path": record.payload.get("plan_path"),
        }

    def _planner_round(self, round_: int) -> ParsedPlan:
        self._check_cancel()
        assert self.planner_cfg is not None
        cfg = self.planner_cfg
        self._switch(f"switch:planner:{round_}", cfg, ROLE_PLANNER)
        if round_ == 0:
            version = self._planner_version(self.settings)
            min_workers = self.settings.forced_min_workers if self.settings.arm == ARM_FORCED_TEAM else None
            record = self._planner_step(
                "plan:0", ROLE_PLANNER, 0,
                lambda chat: planner_mod.run_planner(cfg, self.task.request, version=version, chat_fn=chat,
                                                     cancel_event=self.cancel_event, min_workers=min_workers),
                "plan_0.md", {"min_workers": min_workers})
            kind, role = "plan", ROLE_PLANNER
        else:
            version = self.settings.replan_version
            previous = self.latest_plan_text
            outcomes, evidence = outcomes_text(self.sessions), self._latest_evidence()
            record = self._planner_step(
                f"replan:{round_}", ROLE_REPLANNER, round_,
                lambda chat: planner_mod.run_replanner(cfg, self.task.request, previous, outcomes, evidence,
                                                       version=version, chat_fn=chat, cancel_event=self.cancel_event),
                f"plan_{round_}.md",
                {"previous_plan_sha256": sha256_text(previous), "outcomes_text": outcomes, "evidence_text": evidence})
            kind, role = "replan", ROLE_REPLANNER
        view = self._outcome_view(record)
        info: dict[str, Any] = {
            "round": round_, "kind": kind, "source": role, "prompt_version": version, "planner": view,
            "visible": view["visible"], "usable": view["usable"], "failure": view["failure"],
            "plan_text": view["plan_text"], "plan_sha256": view["plan_sha256"], "clarification": None,
            "assignments": [], "dispatch_order": [], "dispatch_order_method": None, "parse_method": None,
            "warnings": [], "dispatched_plan_sha256": None, "free_delegation": self.settings.arm == ARM_FREE_DELEGATION,
            "scope_policy": None, "write_scopes": None,
        }
        self.rounds.append(info)
        key = "plan:0" if round_ == 0 else f"replan:{round_}"
        self._stop_on_planner_status(key, record, view)
        if not view["usable"]:
            raise _RunStop(RUN_PLANNER_FAILED, f"{key}: {view['failure']}")
        parsed, scopes = self._parse_step(f"parse:{round_}", view["plan_text"], role)
        if not parsed.assignments and self.settings.arm != ARM_FREE_DELEGATION:
            self._set_round_plan(info, parsed)
            if not self.settings.clarify_on_parse_failure:
                raise _RunStop(RUN_PLAN_UNPARSEABLE, f"parse:{round_}: no assignments found ({parsed.parse_method})")
            plan_text = view["plan_text"]
            clar = self._planner_step(
                f"clarify:{round_}", ROLE_CLARIFIER, round_,
                lambda chat: planner_mod.run_clarifier(cfg, plan_text, chat_fn=chat, cancel_event=self.cancel_event),
                f"plan_{round_}_clarified.md")
            clar_view = self._outcome_view(clar)
            info["clarification"] = clar_view
            self._stop_on_planner_status(f"clarify:{round_}", clar, clar_view)
            if not clar_view["usable"]:
                raise _RunStop(RUN_PLAN_UNPARSEABLE, f"clarify:{round_}: {clar_view['failure']}")
            parsed, scopes = self._parse_step(f"parse:{round_}:clarified", clar_view["plan_text"], ROLE_CLARIFIER)
            if not parsed.assignments:
                self._set_round_plan(info, parsed)
                raise _RunStop(RUN_PLAN_UNPARSEABLE, f"parse:{round_}:clarified: no assignments found")
        self._set_round_plan(info, parsed)
        info.update({"scope_policy": self.settings.scope_policy, "write_scopes": scopes})
        self.round_scopes[round_] = scopes
        if self.settings.arm == ARM_FORCED_TEAM:
            info["forced_min_workers"] = self.settings.forced_min_workers
            info["forced_min_workers_met"] = len(parsed.assignments) >= (self.settings.forced_min_workers or 0)
        self.latest_plan_text = parsed.plan_text
        self._checks_step(round_, parsed, info)
        return parsed

    def _checks_step(self, round_: int, parsed: ParsedPlan, info: dict[str, Any]) -> None:
        """Save this round's planner checks as protected test files (replacing earlier rounds' checks)."""
        if not self.settings.plan_checks or self.workspace is None:
            return
        written = self._written_checks(round_, parsed) if self.check_writer_cfg is not None else None

        def run() -> tuple[str, dict[str, Any]]:
            if written is not None:
                return STEP_DONE, {"round": round_, "checks": written, "source": "check_writer"}
            items = extract_plan_checks(parsed.assignments, parsed.acceptance_checks)
            return STEP_DONE, {"round": round_, "checks": items, "source": "plan"}

        items = self._step(f"checks:{round_}", "checks", run).payload.get("checks") or []
        files = {item["path"]: item["source"] for item in items if item.get("source")}
        for rel in sorted(set(self.check_files) - set(files)):  # earlier rounds' checks are superseded
            ws.remove_file(self.workspace, rel)
        if files:
            ws.materialize(files, self.workspace, protected=list(files))
        self.check_files = files
        info["plan_checks"] = [{k: item.get(k) for k in ("index", "heading", "path", "tests", "error", "sha256")}
                               for item in items]

    def _written_checks(self, round_: int, parsed: ParsedPlan) -> list[dict[str, Any]]:
        """One check-writer call per assignment that may change an existing non-test file (or is unscoped)."""
        cfg = self.check_writer_cfg
        assert cfg is not None
        scopes = self.round_scopes.get(round_)
        if not (self.resident == ROLE_CHECK_WRITER
                or (self.resident == ROLE_PLANNER and _same_load(self.planner_cfg, cfg))):
            self._switch(f"switch:check_writer:{round_}", cfg, ROLE_CHECK_WRITER)
        items: list[dict[str, Any]] = []
        for index, assignment in enumerate(parsed.assignments):
            allowed = (scopes[index] or {}).get("allowed_existing") if scopes else None
            if allowed is not None and not any(not is_test_file(path) for path in allowed):
                continue  # inspection, verification and test-writing roles change no existing source
            key = f"checkwrite:{round_}:{index}"
            record = self._planner_step(
                key, ROLE_CHECK_WRITER, round_,
                lambda chat, a=assignment: planner_mod.run_check_writer(
                    cfg, self.task.request, a.heading, a.brief, version=self.settings.check_writer_version,
                    chat_fn=chat, cancel_event=self.cancel_event),
                f"checks_{round_}_a{index}.md", {"assignment_index": index, "heading": assignment.heading})
            view = self._outcome_view(record)
            self._stop_on_planner_status(key, record, view)
            source, error = checks_source(view["plan_text"]) if view["usable"] else (None, f"check writer: {view['failure']}")
            if source is None and error is None:
                error = "check writer returned no pytest test functions"
            slug = re.sub(r"[^a-z0-9]+", "_", assignment.heading.lower()).strip("_")[:40] or "assignment"
            items.append({"index": index, "heading": assignment.heading, "source": source, "error": error,
                          "path": f"{CHECKS_DIR}/test_plan_a{index}_{slug}.py",
                          "tests": len(re.findall(r"^\s*(?:async\s+)?def test_\w*\s*\(", source or "", re.M)),
                          "sha256": sha256_text(source) if source else None, "check_writer_step": key})
        return items

    def _scopes_for(self, parsed: ParsedPlan) -> list[dict[str, Any]]:
        """Write scopes for the plan's assignments, from the current workspace files and the protected paths.

        Under plan_owns_shared only the task's baseline files that no earlier round owned may become shared."""
        assert self.workspace is not None
        files = sorted(ws.read_tree(self.workspace))
        indexed = [replace(a, index=i) for i, a in enumerate(parsed.assignments)]
        shareable = None
        if self.settings.scope_policy == SCOPE_PLAN_OWNS_SHARED:
            owned_before = {path for scopes in self.round_scopes.values() for scope in scopes or []
                            for path in scope.get("allowed_existing") or []}
            shareable = sorted(f for f in self.task.files if f not in owned_before)
        scopes = derive_write_scopes(indexed, files, policy=self.settings.scope_policy, protected=self.protected,
                                     shareable=shareable)
        return [scopes[i].to_dict() for i in range(len(indexed))]

    def _parse_step(self, key: str, plan_text: str, source: str) -> tuple[ParsedPlan, list[dict[str, Any]]]:
        def run() -> tuple[str, dict[str, Any]]:
            parsed = parse_plan(plan_text)
            return STEP_DONE, {"source": source, "parsed": parsed.to_dict(), "write_scopes": self._scopes_for(parsed)}

        payload = self._step(key, "parse", run).payload
        parsed = parsed_plan_from_dict(payload["parsed"])
        scopes = payload.get("write_scopes")
        return parsed, scopes if scopes is not None else self._scopes_for(parsed)

    @staticmethod
    def _valid_order(parsed: ParsedPlan) -> list[int]:
        order = list(parsed.dispatch_order)
        return order if sorted(order) == list(range(len(parsed.assignments))) else list(range(len(parsed.assignments)))

    def _set_round_plan(self, info: dict[str, Any], parsed: ParsedPlan) -> None:
        order = self._valid_order(parsed)
        info.update({
            "assignments": [a.heading for a in parsed.assignments],
            "assignment_briefs_sha256": [sha256_text(a.brief) for a in parsed.assignments],
            "dispatch_order": order, "dispatch_order_method": parsed.dispatch_order_method,
            "parse_method": parsed.parse_method, "warnings": list(parsed.warnings),
            "integration_order": parsed.integration_order, "acceptance_checks": parsed.acceptance_checks,
            "dispatched_plan_sha256": parsed.plan_sha256,
        })
        if order != list(parsed.dispatch_order):
            info["warnings"].append("dispatch order was not a permutation of the assignments; using plan order")

    def _fix_round(self, round_: int, bugs: list[dict[str, Any]], failing: dict[str, Any] | None) -> ParsedPlan:
        """One worker fixes the bugs the decider confirmed and/or the failing given tests (`failing`: the public result);
        no planner call. The last plan stays the one to replan."""
        self._check_cancel()
        kind = "decision_fix" if failing is None else "public_fix"

        def run() -> tuple[str, dict[str, Any]]:
            briefs = ([public_fix_brief(failing, failing.get("causes"))] if failing is not None else []) + ([decision_fix_brief(bugs)] if bugs else [])
            heading = DECISION_FIX_HEADING if failing is None else PUBLIC_FIX_HEADING
            built = fixed_plan([(heading, "\n\n".join(briefs))], method=f"host_{kind}")
            return STEP_DONE, {"source": kind, "parsed": built.to_dict(), "write_scopes": None}

        parsed = parsed_plan_from_dict(self._step(f"parse:{round_}", "parse", run).payload["parsed"])
        info: dict[str, Any] = {
            "round": round_, "kind": kind, "source": kind, "prompt_version": None, "planner": None,
            "visible": None, "usable": None, "failure": None, "plan_text": parsed.plan_text,
            "plan_sha256": parsed.plan_sha256, "clarification": None, "free_delegation": False,
            "scope_policy": None, "write_scopes": None,
        }
        self._set_round_plan(info, parsed)
        self.rounds.append(info)
        self.round_scopes[round_] = None
        return parsed

    def _fixed_round(self, round_: int) -> ParsedPlan:
        self._check_cancel()
        arm = self.settings.arm
        if arm == ARM_PLAN_REPLAY:
            kind, source = "replay", "replay"
            build: Callable[[], ParsedPlan] = lambda: copy.deepcopy(self.replay_plan)  # type: ignore[arg-type,return-value]
        elif round_ == 0 and arm == ARM_DIRECT:
            kind, source = "direct", "host_direct"
            build = lambda: fixed_plan([(DIRECT_HEADING, self.task.request)])
        elif round_ == 0:
            kind, source = "generic_team", "generic_team_v1"
            build = lambda: fixed_plan(GENERIC_TEAM_V1)
        else:
            kind, source = "generic_repair", "generic_repair_v1"
            build = lambda: fixed_plan([GENERIC_REPAIR_V1])

        def run() -> tuple[str, dict[str, Any]]:
            built = build()
            scopes = self._scopes_for(built) if arm == ARM_PLAN_REPLAY and not self._free_delegation() else None
            return STEP_DONE, {"source": source, "parsed": built.to_dict(), "write_scopes": scopes}

        payload = self._step(f"parse:{round_}", "parse", run).payload
        parsed = parsed_plan_from_dict(payload["parsed"])
        scopes = payload.get("write_scopes")
        if scopes is None and arm == ARM_PLAN_REPLAY and not self._free_delegation():
            scopes = self._scopes_for(parsed)
        info: dict[str, Any] = {
            "round": round_, "kind": kind, "source": source, "prompt_version": None, "planner": None,
            "visible": None, "usable": None, "failure": None, "plan_text": parsed.plan_text,
            "plan_sha256": parsed.plan_sha256, "clarification": None, "free_delegation": self._free_delegation(),
            "scope_policy": self.settings.scope_policy if scopes is not None else None, "write_scopes": scopes,
        }
        self._set_round_plan(info, parsed)
        self.rounds.append(info)
        self.round_scopes[round_] = scopes  # host-defined rounds (direct, generic team, repair): no scopes
        self.latest_plan_text = parsed.plan_text
        if arm == ARM_PLAN_REPLAY:
            self._checks_step(round_, parsed, info)
        return parsed

    # ---------------------------------------------------------------------------------------- dispatch

    def _free_delegation(self) -> bool:
        return self.settings.arm == ARM_FREE_DELEGATION or self.settings.replay_dispatch == "free_delegation"

    def _dispatch(self, round_: int, parsed: ParsedPlan) -> None:
        self._check_cancel()
        self._switch(f"switch:worker:{round_}", self.worker_cfg, ROLE_WORKER)
        if self._free_delegation():
            root = Assignment(index=0, heading=FREE_DELEGATION_HEADING, brief=parsed.plan_text, source_line=None)
            self._run_assignment(round_, 0, root, delegate=True, team=[team_item(0, root.heading, "current")],
                                 scope=(None, "free_delegation"))
            return
        scopes = self.round_scopes.get(round_)
        owner_map = owner_map_from(scopes)
        order = self._valid_order(parsed)
        for step, position in enumerate(order):
            self._check_cancel()
            original = parsed.assignments[position]
            shared: list[str] = []
            if scopes is None:
                scope: tuple[list[str] | None, str] = (None, "host_defined")
            else:
                scope = (scopes[position].get("allowed_existing"), str(scopes[position].get("source")))
                shared = list(scopes[position].get("shared_existing") or [])
            self._run_assignment(round_, position, replace(original, index=position),
                                 team=self._team(round_, parsed, order, step), scope=scope, owner_map=owner_map,
                                 shared=shared)

    def _team(self, round_: int, parsed: ParsedPlan, order: list[int], current: int) -> list[dict[str, Any]]:
        """The round's assignments in dispatch order: earlier ones done (latest attempt), this one current."""
        team = []
        for step, position in enumerate(order):
            heading = parsed.assignments[position].heading
            if step < current:
                attempts = [s for s in self.sessions if s.get("round") == round_
                            and s.get("assignment_index") == position and not s.get("parent_session_id")]
                result = (attempts[-1].get("result") or {}) if attempts else {}
                changed = result.get("changed_files") or (attempts[-1].get("host_changed_files") if attempts else [])
                team.append(team_item(position, heading, "done", result.get("status"), changed))
            else:
                team.append(team_item(position, heading, "current" if step == current else "pending"))
        return team

    def _run_assignment(self, round_: int, position: int, assignment: Assignment, *, delegate: bool = False,
                        team: list[dict[str, Any]] | None = None,
                        scope: tuple[list[str] | None, str] = (None, "host_defined"),
                        owner_map: dict[str, str] | None = None, shared: list[str] | None = None) -> None:
        previous: dict[str, Any] | None = None
        attempts = 1 if self.rounds and self.rounds[-1].get("kind") == "public_fix" else self.settings.max_attempts_per_assignment
        for attempt in range(max(1, int(attempts))):
            self._check_cancel()
            brief = assignment.brief if previous is None else (
                assignment.brief + "\n\n" + previous_attempt_section(previous))
            delivered = replace(assignment, brief=brief)
            key = f"worker:{round_}:{position}:{attempt}"
            record = self._session(key, f"{self.run_id}.r{round_}.a{position}.t{attempt}", round_, position, attempt,
                                   delivered, assignment, delegate=delegate, team=team, write_scope=scope[0],
                                   scope_source=scope[1], owner_map=owner_map, shared_files=shared)
            status = (record.get("result") or {}).get("status")
            if status == "cancelled":
                raise _RunStop(RUN_CANCELLED, f"{key} cancelled")
            unfinished = self.settings.retry_unfinished and (record.get("result") or {}).get("unfinished_tests")
            if status == "done" and not record.get("undone") and not unfinished:
                return
            previous = record

    def _session(self, key: str, session_id: str, round_: int, position: int | None, attempt: int,
                 delivered: Assignment, original: Assignment, *, delegate: bool = False,
                 parent: str | None = None, request_sha256: str | None = None,
                 team: list[dict[str, Any]] | None = None, write_scope: list[str] | None = None,
                 scope_source: str = "free_delegation_child",
                 owner_map: dict[str, str] | None = None, shared_files: list[str] | None = None) -> dict[str, Any]:
        handoffs = [dict(item) for item in self.handoff_log]
        children: list[str] = []
        child_errors: list[str] = []
        guard = self._guard_state(key) if self.settings.undo_regressions and parent is None else None

        def run() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            transcript = self.store.raw_path(self.run_id, "sessions", f"{safe_component(session_id)}.jsonl")
            resume_records = _read_transcript(transcript)
            settings = _worker_settings_with(self.settings.worker, delegate)
            if parent is None and self.rounds and self.rounds[-1].get("kind") == "public_fix" and hasattr(settings, "finish_on_given"):
                settings = replace(settings, finish_on_given=True)
            if attempt > 0 and getattr(settings, "escalation_temperature", None) is not None and is_dataclass(settings):
                settings = replace(settings, escalation_after=0)  # a retry samples at the escalation temperature
            delegate_fn = self._delegate_fn(key, session_id, round_, children, child_errors) if delegate else None
            extra: dict[str, Any] = {}
            if team is not None and self.worker_accepts_team:
                extra["team"] = team
            if self.worker_accepts_scope:
                extra["write_scope"] = list(write_scope) if write_scope is not None else None
            if self.worker_accepts_owner_map:
                extra["owner_map"] = dict(owner_map) if owner_map else None
            if shared_files and write_scope is not None and self.worker_accepts_shared:
                extra["shared_files"] = list(shared_files)
            reload = None
            if self.settings.fresh_worker_sessions and parent is None and self.worker_used:
                reload = _as_dict(self.switcher.switch_to(self.worker_cfg, fresh=True))
                if not reload.get("ok"):
                    self.resident = None
                    return STEP_ERROR, {"infrastructure_error": f"{key}: could not reload {self.worker_cfg.model}: "
                                                                f"{reload.get('error')}; resume re-runs this session"}
            self.worker_used = True
            before = ws.snapshot(self.workspace)
            started = time.monotonic()
            self.last_stop.pop(key, None)
            result = self.worker_fn(
                session_id=session_id, cfg=self.worker_cfg, workspace=self.workspace, request=self.task.request,
                assignment=delivered, handoffs=handoffs, protected_paths=[*self.protected, *sorted(self.check_files)],
                settings=settings,
                chat_fn=self._chat(ROLE_WORKER, key), transcript_path=transcript, resume_transcript=resume_records,
                delegate_fn=delegate_fn, cancel_event=self.cancel_event,
                model_digest=self.digests.get(self.worker_cfg.model), **extra)
            host_wall = round(time.monotonic() - started, 3)
            data = _as_dict(result)
            after = ws.snapshot(self.workspace)
            changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
            violations = sorted(p for p in self.protected if after.get(p) != self.baseline.get(p))
            if violations:  # host-owned file permissions: restore protected files byte-for-byte and record it
                ws.materialize({p: self.task.files[p] for p in violations}, self.workspace, protected=violations)
            check_violations = sorted(p for p, text in self.check_files.items()
                                      if after.get(p) != hashlib.sha256(text.encode("utf-8")).hexdigest())
            if check_violations:  # planner checks are host-owned too
                ws.materialize({p: self.check_files[p] for p in check_violations}, self.workspace,
                               protected=check_violations)
                violations = sorted([*violations, *check_violations])
            infrastructure_error = None
            last_stop = self.last_stop.get(key)
            if data.get("status") in TRANSPORT_WORKER_STATUSES and last_stop in TRANSPORT_STOP_CLASSES:
                infrastructure_error = (f"{key}: worker session {data.get('status')} after a runtime failure "
                                        f"({last_stop}); resume re-runs this session")
            elif data.get("status") == TOOLING_WORKER_STATUS:
                detail = next((e for e in reversed(data.get("errors") or []) if "test runner" in str(e)), "")
                infrastructure_error = (f"{key}: host tooling failure (test runner unavailable) {detail}; "
                                        "resume re-runs this session").replace("  ", " ")
            elif child_errors:
                infrastructure_error = f"{key}: a helper session hit a runtime failure ({child_errors[0]})"
            payload = {
                "session_id": session_id, "round": round_, "assignment_index": position, "attempt": attempt,
                "parent_session_id": parent, "heading": delivered.heading, "assignment": delivered.to_dict(),
                "brief_sha256": sha256_text(delivered.brief), "original_brief_sha256": sha256_text(original.brief),
                "brief_is_original": delivered.brief == original.brief, "request_sha256": request_sha256,
                "handoffs_in": [h.get("session_id") for h in handoffs], "result": data,
                "host_changed_files": changed, "protected_violations": violations, "children": children,
                "transcript_path": str(transcript), "resumed_from_transcript": bool(resume_records),
                "worker_settings": _as_dict(settings) if settings is not None else None,
                "model": self.worker_cfg.model, "digest": self.digests.get(self.worker_cfg.model),
                "host_wall_s": host_wall, "last_stop_class": last_stop, "infrastructure_error": infrastructure_error,
                "team": team, "team_passed": "team" in extra, "write_scope": write_scope,
                "write_scope_source": scope_source, "owner_map": owner_map, "scope_passed": "write_scope" in extra,
                **({"shared_files": list(shared_files), "shared_passed": "shared_files" in extra}
                   if shared_files else {}),
                **({"reload": {k: reload.get(k) for k in ("load_ms", "ram_avail_mb_before", "ram_avail_mb_after",
                                                          "runtime_version")}} if reload is not None else {}),
            }
            if guard is not None and data.get("status") != "cancelled" and not infrastructure_error:
                undone = self._undo_regression(guard)
                if undone:
                    payload["undone"] = undone
            if data.get("status") == "cancelled":
                return STEP_CANCELLED, payload
            return (STEP_ERROR if infrastructure_error else STEP_DONE), payload

        step_type = "delegate" if parent else "worker"
        record = self._step(key, step_type, run, needs=ROLE_WORKER, round_=round_)
        payload = record.payload
        self.sessions.append(payload)
        if record.status == STEP_ERROR:
            # Runtime failure, not completed work: no handoff, and the run ends as a resumable error. A helper
            # session reports back to its parent, whose own step then ends the run.
            if parent is None:
                raise _RunStop(RUN_ERROR, payload.get("infrastructure_error"))
            return payload
        result = payload.get("result") or {}
        self.handoff_log.append({
            "session_id": payload.get("session_id"), "heading": payload.get("heading"),
            "note": (undone_text(payload["undone"], "this session") if payload.get("undone")
                     else result.get("handoff_note") or ""),
            "changed_files": ([] if payload.get("undone") else
                              list(result.get("changed_files") or payload.get("host_changed_files") or [])),
            "status": result.get("status"),
        })
        return payload

    def _request_mismatches(self) -> dict[str, str]:
        """The comparisons of the request tests that the current code does not meet: identity -> plain words."""
        assert self.workspace is not None
        found: dict[str, str] = {}
        for file in self.request_files:
            for check in request_mod.disagreements(self.workspace, file["source"], file["tests"],
                                                   timeout_s=self.settings.test_timeout_s):
                said = request_mod.readable(check.to_dict())
                found[canonical_json([check.test, check.line, check.expression])] = (
                    f"`{said['expression']}` must {said['required']}, but the code {said['found']}")
        return found

    def _guard_state(self, key: str) -> dict[str, Any] | None:
        """Files and public test result before a session. A step of its own, so a session that is resumed after a crash
        is still compared with the state before its first turn."""
        targets = list(self.task.public_test_paths)
        if not targets:
            return None

        def run() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            summary = ws.run_pytest(self.workspace, targets, timeout_s=self.settings.test_timeout_s)
            if summary.runner_error:
                return STEP_ERROR, {"infrastructure_error": f"guard for {key}: test runner unavailable: {summary.runner_error}"}
            return STEP_DONE, {"passed": summary.passed, "failing": list(summary.failing_tests),
                               "files": ws.read_tree(self.workspace), "snapshot": ws.snapshot(self.workspace),
                               **({"request_open": sorted(self._request_mismatches())} if self.request_files else {})}

        record = self._step("guard:" + key.removeprefix("worker:"), "guard", run)
        if record.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, record.payload.get("infrastructure_error"))
        return record.payload

    def _undo_regression(self, guard: dict[str, Any]) -> dict[str, Any] | None:
        """Restore the files from before the session when fewer public tests pass after it, or when a request test that
        agreed with the code before no longer does."""
        assert self.workspace is not None
        before, after = guard["snapshot"], ws.snapshot(self.workspace)
        changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
        if not changed or any(p in before and p not in guard["files"] for p in changed):  # nothing to undo, or a
            return None  # changed file that is not stored as text and could not be restored
        summary = ws.run_pytest(self.workspace, list(self.task.public_test_paths), timeout_s=self.settings.test_timeout_s)
        if summary.runner_error:
            return None
        broken = ([text for key, text in self._request_mismatches().items() if key not in set(guard["request_open"])]
                  if "request_open" in guard else [])
        if summary.passed >= int(guard["passed"]) and not broken:
            return None
        for path in changed:
            if path not in before:
                ws.remove_file(self.workspace, path)
        ws.materialize({p: guard["files"][p] for p in changed if p in before}, self.workspace)
        return {"files": changed, "public_before": int(guard["passed"]), "public_after": summary.passed,
                "newly_failing": [t for t in summary.failing_tests if t not in set(guard["failing"])],
                **({"broken_rules": broken} if broken and summary.passed >= int(guard["passed"]) else {})}

    def _delegate_fn(self, parent_key: str, parent_session_id: str, round_: int, children: list[str],
                     child_errors: list[str]) -> Callable[[str, str], dict[str, Any]]:
        counter = itertools.count(1)

        def delegate(title: str, brief: str) -> dict[str, Any]:
            n = next(counter)
            request_sha = sha256_text(canonical_json([title, brief]))
            key, suffix, rev = f"{parent_key}:child:{n}", "", 0
            while True:  # reuse a completed identical child on resume; never overwrite a different one
                existing = self.store.get_step(self.run_id, key + suffix)
                if existing is None or existing["status"] != STEP_DONE \
                        or (existing["payload"] or {}).get("request_sha256") == request_sha:
                    break
                rev += 1
                suffix = f":rev{rev}"
            session_id = f"{parent_session_id}.c{n}" + (f".rev{rev}" if rev else "")
            child = Assignment(index=n, heading=title, brief=brief, source_line=None)
            record = self._session(key + suffix, session_id, round_, None, 0, child, child, delegate=False,
                                   parent=parent_session_id, request_sha256=request_sha)
            children.append(session_id)
            if record.get("infrastructure_error"):
                child_errors.append(str(record["infrastructure_error"]))
            result = record.get("result") or {}
            return {
                "session_id": session_id, "status": result.get("status"),
                "changed_files": list(result.get("changed_files") or record.get("host_changed_files") or []),
                "handoff_note": result.get("handoff_note"), "turns_used": result.get("turns_used"),
                "last_test_result": result.get("last_test_result"), "errors": list(result.get("errors") or [])[-5:],
            }

        return delegate

    # ------------------------------------------------------------------------------- integration & end

    def _latest_evidence(self) -> str:
        for item in reversed(self.integrations):
            if not item.get("skipped"):
                text = evidence_text(item, item["round"])
                if item.get("plan_checks") is not None:
                    text += "\n\n" + plan_checks_evidence_text(item["plan_checks"], item["round"])
                if item.get("team_tests") is not None:
                    text += "\n\n" + team_tests_evidence_text(item["team_tests"], item["round"])
                if item.get("decision"):
                    text += "\n\n" + decider_mod.decisions_text(item["decision"])
                bugs = [c for c in (item.get("request_check") or {}).get("checks") or []
                        if c["verdict"] == decider_mod.CODE_WRONG]
                if bugs:
                    text += "\n\n" + request_mod.confirmed_text(bugs)
                return text
        return "No public check results are available."

    def _team_test_files(self) -> list[str]:
        """Python test files that workers created during this run (not baseline, protected or planner-check files)."""
        assert self.workspace is not None
        return sorted(rel for rel in ws.snapshot(self.workspace)
                      if rel.endswith(".py") and is_test_file(rel) and rel.rsplit("/", 1)[-1] != "conftest.py"
                      and rel not in self.task.files and rel not in self.check_files and rel not in self.protected)

    def _decide(self, round_: int, team: dict[str, Any]) -> dict[str, Any] | None:
        """Let the decider judge this round's failing team tests (one step; earlier answers are reused)."""
        cfg = self.decider_cfg
        failing = [str(t) for t in team.get("failing_tests") or []]
        if cfg is None or not failing:
            return None
        key = f"decide:{round_}"
        self._load_decider(key, round_)
        ask = self._decider_ask(key)

        def run() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            try:
                decision = decider_mod.decide_failures(self.workspace, list(team.get("targets") or []), failing, ask,
                                                       timeout_s=self.settings.test_timeout_s)
            except _DeciderFailure as exc:
                return STEP_ERROR, {"infrastructure_error": f"{key}: runtime failure {exc}; resume re-runs this step"}
            return STEP_DONE, {"round": round_, "decision": decision}

        record = self._step(key, "decide", run)
        if record.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, record.payload.get("infrastructure_error"))
        self._remember(record.payload["decision"]["checks"])
        return record.payload["decision"]

    def _diagnose(self, round_: int, summary: dict[str, Any]) -> list[dict[str, Any]]:
        """The faulty lines behind this round's failing given tests, named by the decider's model (one step)."""
        cfg = self.diagnoser_cfg
        if cfg is None or summary.get("all_passed"):
            return []
        key = f"diagnose:{round_}"
        self._load_decider(key, round_)

        def run() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            files, failures = ws.read_tree(self.workspace), public_failures_text(summary)
            messages = diagnosis_mod.diagnosis_messages(self.task.request, files, failures)
            chat = self._chat(ROLE_DIAGNOSER, key)
            for asked in (cfg, decider_mod.ask_again_config(cfg)):  # an answer without a usable cause is asked once more
                self._check_cancel()
                result = chat(asked, messages, cancel_event=self.cancel_event, response_format=diagnosis_mod.DIAGNOSIS_SCHEMA)
                if getattr(result, "stop_class", None) in TRANSPORT_STOP_CLASSES and not (result.content or "").strip():
                    return STEP_ERROR, {"infrastructure_error": f"{key}: runtime failure {result.stop_class}; resume "
                                                                "re-runs this step"}
                causes, dropped = diagnosis_mod.parse_diagnosis(result.content, files, self.task.request + "\n" + failures,
                                                                summary.get("values"))
                if causes:
                    break
            return STEP_DONE, {"round": round_, "causes": causes, "dropped": dropped}

        record = self._step(key, "diagnose", run)
        if record.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, record.payload.get("infrastructure_error"))
        return record.payload["causes"]

    def _load_decider(self, key: str, round_: int) -> None:
        """Load the decider's model before step `key`, unless the step is done or the model is already resident."""
        existing = self.store.get_step(self.run_id, key)
        if (existing is None or existing["status"] != STEP_DONE) and self.resident != ROLE_DECIDER:
            self._switch(self._free_key(f"switch:decider:{round_}"), self.decider_cfg, ROLE_DECIDER)

    def _remember(self, checks: list[dict[str, Any]]) -> None:
        for item in checks:  # after a resume the answers come from the stored step
            self.decision_answers.setdefault((item.get("call") or {}).get("question_sha256") or "", item.get("answer"))

    def _decider_ask(self, key: str) -> Callable[[decider_mod.FailingCheck], tuple[str | None, dict[str, Any]]]:
        cfg, chat = self.decider_cfg, self._chat(ROLE_DECIDER, key)
        assert cfg is not None
        again = decider_mod.ask_again_config(cfg)

        def ask(check: decider_mod.FailingCheck) -> tuple[str | None, dict[str, Any]]:
            messages = decider_mod.decision_messages(self.task.request, check)
            question = sha256_text(canonical_json(messages))
            if question in self.decision_answers:
                return self.decision_answers[question], {"question_sha256": question, "reused": True}
            for asked in (cfg, again):
                self._check_cancel()
                result = chat(asked, messages, cancel_event=self.cancel_event, response_format=(
                    decider_mod.DECISION_SCHEMA if asked is cfg else decider_mod.DECISION_SCHEMA_AGAIN))
                # An error after text has arrived is a bad answer (a repetition loop ends as an HTTP error), not an outage.
                if getattr(result, "stop_class", None) in TRANSPORT_STOP_CLASSES and not (result.content or "").strip():
                    raise _DeciderFailure(f"{result.stop_class}: {getattr(result, 'error', None)}")
                answer = decider_mod.parse_answer(result.content)
                if decider_mod.usable_answer(check, answer):
                    break  # only an answer that says nothing is asked again, once, with sampling
            self.decision_answers[question] = answer
            return self.decision_answers[question], {"question_sha256": question, "reused": False,
                                                     "asked_again": asked is again,
                                                     "wall_ms": getattr(result, "wall_ms", None),
                                                     "eval_count": getattr(result, "eval_count", None)}

        return ask

    def _request_check(self, round_: int) -> dict[str, Any] | None:
        """Tests written once from the request alone, compared with this round's code; the decider confirms differences."""
        cfg = self.request_tester_cfg
        if cfg is None:
            return None
        self._load_decider("request_tests", round_)

        def write() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            chat, files = self._chat(ROLE_REQUEST_TESTER, "request_tests"), []
            for messages in request_mod.request_test_messages(self.task.request, ws.read_tree(self.workspace),
                                                              version=self.settings.request_tests):
                self._check_cancel()
                result = chat(cfg, messages, cancel_event=self.cancel_event)
                if getattr(result, "stop_class", None) in TRANSPORT_STOP_CLASSES and not (result.content or "").strip():
                    return STEP_ERROR, {"infrastructure_error": f"request_tests: runtime failure {result.stop_class}; "
                                                                "resume re-runs this step"}
                source, names = request_mod.request_tests_source(result.content)
                files.append({"source": source, "tests": names, "stop_class": getattr(result, "stop_class", None)})
            return STEP_DONE, {"version": self.settings.request_tests, "files": files}

        written = self._step("request_tests", "request_tests", write)
        if written.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, written.payload.get("infrastructure_error"))
        files = self.request_files = [f for f in written.payload["files"] if f["source"] is not None]
        total = sum(len(f["tests"]) for f in files)
        if not files:
            return {"tests": 0, "checks": []}
        key = f"request_check:{round_}"
        self._load_decider(key, round_)
        ask = self._decider_ask(key)

        def run() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            judged: list[dict[str, Any]] = []
            try:
                for file in files:
                    quoted = request_mod.rules(file["source"])
                    for check in request_mod.disagreements(self.workspace, file["source"], file["tests"],
                                                           timeout_s=self.settings.test_timeout_s):
                        answer, call = ask(check)
                        judged.append({**check.to_dict(), "rule": quoted.get(check.test) or "", "answer": answer,
                                       "verdict": decider_mod.verdict_for(check, answer), "call": call})
            except _DeciderFailure as exc:
                return STEP_ERROR, {"infrastructure_error": f"{key}: runtime failure {exc}; resume re-runs this step"}
            return STEP_DONE, {"round": round_, "tests": total, "checks": judged}

        record = self._step(key, "request_check", run)
        if record.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, record.payload.get("infrastructure_error"))
        self._remember(record.payload["checks"])
        return {"tests": record.payload["tests"], "checks": record.payload["checks"]}

    def _integration(self, round_: int) -> dict[str, Any] | None:
        targets = list(self.task.public_test_paths)
        if not targets:
            self.integrations.append({"round": round_, "skipped": True, "reason": "no public tests",
                                      "all_passed": None})
            return None

        def run() -> tuple[str, dict[str, Any]]:
            assert self.workspace is not None
            timeout = self.settings.test_timeout_s
            summary = (public_evidence(self.workspace, targets, timeout) if self.settings.public_fixes
                       else ws.run_pytest(self.workspace, targets, timeout_s=timeout).to_dict())
            payload = {"round": round_, "targets": targets, "summary": summary}
            if summary["runner_error"]:
                payload["infrastructure_error"] = (f"integration:{round_}: test runner unavailable: "
                                                   f"{summary['runner_error']}")
                return STEP_ERROR, payload
            if self.check_files:
                checks = ws.run_pytest(self.workspace, sorted(self.check_files), timeout_s=self.settings.test_timeout_s)
                payload["plan_checks"] = {**checks.to_dict(), "targets": sorted(self.check_files)}
            team_files = self._team_test_files() if self.settings.team_tests else []
            if team_files:
                team = ws.run_pytest(self.workspace, team_files, timeout_s=self.settings.test_timeout_s)
                payload["team_tests"] = {**team.to_dict(), "targets": team_files}
            return STEP_DONE, payload

        record = self._step(f"integration:{round_}", "integration", run)
        if record.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, record.payload.get("infrastructure_error"))
        summary = dict(record.payload["summary"])
        checks = record.payload.get("plan_checks")
        team = record.payload.get("team_tests")
        # Team tests are judged once the given tests pass or go to the planner; before a fix round they would be judged on
        # code that is about to change.
        judge = team is not None and not team.get("all_passed") and not self._public_fix_next(summary)
        decision = self._decide(round_, team) if judge else None
        team_bugs = [c for c in (decision or {}).get("checks") or [] if c["verdict"] == decider_mod.CODE_WRONG]
        if self.settings.replan_on == "given":
            team_bugs = self._to_send(team_bugs)
            team_ok = not team_bugs
        else:
            team_ok = (team is None or bool(team.get("all_passed"))  # a test judged wrong no longer holds the gate
                       or (decision is not None and set(decision["tests"].values()) == {decider_mod.TEST_WRONG}))
        gate = (bool(summary.get("all_passed")) and (checks is None or bool(checks.get("all_passed"))) and team_ok)
        requested = self._request_check(round_) if gate else None
        request_bugs = [c for c in (requested or {}).get("checks") or [] if c["verdict"] == decider_mod.CODE_WRONG]
        request_bugs = self._to_send(request_bugs)
        gate = gate and not request_bugs
        causes = self._diagnose(round_, summary)
        if causes:
            summary["causes"] = causes
        self.integrations.append({"round": round_, "targets": targets, **summary, "gate_passed": gate,
                                  "plan_checks": _checks_brief(checks), "team_tests": _checks_brief(team),
                                  **({"decision": decision} if decision is not None else {}),
                                  **({"request_check": requested} if requested is not None else {})})
        if not gate:
            note = evidence_text(summary, round_)
            if checks is not None:
                note += "\n\n" + plan_checks_evidence_text(checks, round_)
            if team is not None:
                note += "\n\n" + team_tests_evidence_text(team, round_)
            if decision is not None:
                note += "\n\n" + decider_mod.decisions_text(decision)
            if request_bugs:
                note += "\n\n" + request_mod.confirmed_text(request_bugs)
            self.handoff_log.append({
                "session_id": f"host:integration:{round_}",
                "heading": (f"{'Public check' if checks is None and team is None else 'Check'} results after round "
                            f"{round_}"),
                "note": note, "changed_files": [], "status": "failed",
            })
        return {**summary, "gate_passed": gate, "team_bugs": team_bugs, "request_bugs": request_bugs}

    def _to_send(self, bugs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The confirmed bugs that go to a worker next: each one once, none when the fix rounds are used up."""
        if self.decision_fixes_used >= self.settings.max_decision_fixes:
            return []
        named = {canonical_json([c["setup"], c["expression"], c["expected"]]): c for c in bugs}
        fresh = [key for key in named if key not in self.bugs_sent]
        self.bugs_sent.update(fresh)
        return [named[key] for key in fresh]

    def _capture_final_files(self) -> None:
        if self.workspace is not None and self.workspace.is_dir():
            self.final_files = ws.read_tree(self.workspace)

    def _release(self) -> None:
        existing = self.store.get_step(self.run_id, "release")
        if existing is not None and existing["status"] == STEP_DONE and not self.switched_here:
            return
        key = "release" if existing is None or existing["status"] != STEP_DONE else self._free_key("release", 1)

        def run() -> tuple[str, dict[str, Any]]:
            return STEP_DONE, {"released": self.switcher.release_all()}

        self._step(key, "release", run)
        self.resident = None
        self.switched_here = False

    def _evaluate(self) -> None:
        if self.evaluate_fn is None or not getattr(self.task, "hidden_tests", None) or self.workspace is None:
            return

        def run() -> tuple[str, dict[str, Any]]:
            evaluation = _as_dict(self.evaluate_fn(self.task, self.workspace))  # type: ignore[misc,arg-type]
            broken = [f"{name}: {suite['runner_error']}" for name in ("public", "hidden")
                      if isinstance(suite := (evaluation or {}).get(name), dict) and suite.get("runner_error")]
            if broken:  # no verdict without a working test runner
                return STEP_ERROR, {"evaluation": evaluation,
                                    "infrastructure_error": "evaluation: test runner unavailable: " + "; ".join(broken)}
            return STEP_DONE, {"evaluation": evaluation}

        record = self._step("evaluation", "evaluation", run)
        if record.status == STEP_ERROR:
            raise _RunStop(RUN_ERROR, record.payload.get("infrastructure_error"))
        self.sealed = record.payload.get("evaluation")

    # ----------------------------------------------------------------------------------------- summary

    @staticmethod
    def _session_entry(item: dict[str, Any]) -> dict[str, Any]:
        result = item.get("result") or {}
        return {
            "session_id": item.get("session_id"), "round": item.get("round"),
            "assignment_index": item.get("assignment_index"), "attempt": item.get("attempt"),
            "parent_session_id": item.get("parent_session_id"), "children": list(item.get("children") or []),
            "heading": item.get("heading"), "brief_sha256": item.get("brief_sha256"),
            "brief_is_original": item.get("brief_is_original"), "status": result.get("status"),
            "turns_used": result.get("turns_used"), "max_turns": result.get("max_turns"),
            "changed_files": list(result.get("changed_files") or []),
            "host_changed_files": list(item.get("host_changed_files") or []),
            "files_written": list(result.get("files_written") or []), "diffs": dict(result.get("diffs") or {}),
            "tests_run": result.get("tests_run"), "last_test_result": result.get("last_test_result"),
            "handoff_note": result.get("handoff_note"), "input_tokens": result.get("input_tokens", 0),
            "output_tokens": result.get("output_tokens", 0), "wall_s": result.get("wall_s"),
            "errors": list(result.get("errors") or []), "system_prompt_version": result.get("system_prompt_version"),
            "model": item.get("model"), "digest": item.get("digest"),
            "write_scope": item.get("write_scope"), "write_scope_source": item.get("write_scope_source"),
            **({"shared_files": list(item["shared_files"])} if item.get("shared_files") else {}),
            **({"undone": dict(item["undone"])} if item.get("undone") else {}),
            "protected_violations": list(item.get("protected_violations") or []),
            "handoffs_in": list(item.get("handoffs_in") or []),
            "resumed_from_transcript": item.get("resumed_from_transcript"),
        }

    def _trace(self) -> list[dict[str, Any]]:
        passed = {i["round"]: i.get("gate_passed", i.get("all_passed")) for i in self.integrations}
        entries: list[dict[str, Any]] = []

        def entry(info: dict[str, Any], section: str, position: int | None, item: dict[str, Any] | None) -> None:
            result = (item or {}).get("result") or {}
            entries.append({
                "round": info["round"], "plan_sha256": info.get("dispatched_plan_sha256"), "section": section,
                "assignment_index": position, "session_id": item.get("session_id") if item else None,
                "attempt": item.get("attempt") if item else None,
                "parent_session_id": item.get("parent_session_id") if item else None,
                "model": item.get("model") if item else None, "digest": item.get("digest") if item else None,
                "status": result.get("status") if item else "not_dispatched",
                "files_changed": list(item.get("host_changed_files") or []) if item else [],
                "test_outcome": _test_line(result.get("last_test_result")) if item else None,
                "handoff": result.get("handoff_note") if item else None,
                "integration_passed": passed.get(info["round"]),
            })

        for info in self.rounds:
            in_round = [s for s in self.sessions if s.get("round") == info["round"]]
            if info.get("free_delegation"):
                for item in in_round:
                    entry(info, item.get("heading") or "", item.get("assignment_index"), item)
                continue
            headings = info.get("assignments") or []
            for position in info.get("dispatch_order") or []:
                matched = [s for s in in_round if s.get("assignment_index") == position and not s.get("parent_session_id")]
                for item in matched or [None]:
                    entry(info, headings[position], position, item)
        return entries

    def _summary(self, status: str, failure: str | None, wall_s: float) -> dict[str, Any]:
        steps = self.store.list_steps(self.run_id)
        phases: dict[str, float] = {}
        for step in steps:
            name = _PHASES.get(step["step_type"], "delegated_sessions" if step["step_type"] in _NESTED_STEP_TYPES
                               else step["step_type"])
            phases[name] = round(phases.get(name, 0.0) + elapsed_s(step), 3)
        phases["total"] = round(sum(v for k, v in phases.items() if k != "delegated_sessions"), 3)
        tokens: dict[str, dict[str, int]] = {}
        runtime_failures: list[dict[str, Any]] = []
        for call in self.store.list_model_calls(self.run_id):
            response = call.get("response") or {}
            bucket = tokens.setdefault(call["role"], {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                                      "total_tokens": 0})
            bucket["calls"] += 1
            bucket["input_tokens"] += int(response.get("prompt_eval_count") or 0)
            bucket["output_tokens"] += int(response.get("eval_count") or 0)
            bucket["total_tokens"] = bucket["input_tokens"] + bucket["output_tokens"]
            if response.get("stop_class") in TRANSPORT_STOP_CLASSES:
                runtime_failures.append({"call_id": call.get("call_id"), "step_key": call.get("step_key"),
                                         "role": call["role"], "stop_class": response.get("stop_class"),
                                         "error": str(response.get("error") or "")[:300],
                                         "retryable": retryable_runtime_failure(response)})
        planner_used = self.planner_cfg is not None and self.settings.arm in (*PLANNER_ARMS, ARM_PLAN_REPLAY)
        first = self.rounds[0] if self.rounds else None
        planner_view = None
        if self.planner_cfg is not None and first is not None and first.get("planner") is not None:
            planner_view = {
                **first["planner"], "model": self.planner_cfg.model, "effort": self.planner_cfg.think,
                "think": self.planner_cfg.think, "label": self.planner_cfg.label,
                "config": self.planner_cfg.to_dict(), "clarified": first.get("clarification") is not None,
            }
        category = getattr(self.task, "category", None)
        sessions = [self._session_entry(item) for item in self.sessions]
        return {
            "run_id": self.run_id, "experiment": EXPERIMENT_ID, "arm": self.settings.arm, "task_id": self.task.id,
            "task_kind": "fixture" if isinstance(self.task, TaskFixture) else "user",
            "task_category": category, "category": category, "status": status, "failure": failure,
            "planner": planner_view, "planner_used": planner_used,
            "planner_model": self.planner_cfg.model if planner_used and self.planner_cfg else None,
            "planner_effort": self.planner_cfg.think if planner_used and self.planner_cfg else None,
            "planner_config": self.planner_cfg.to_dict() if planner_used and self.planner_cfg else None,
            "worker_model": self.worker_cfg.model, "worker_think": self.worker_cfg.think,
            "worker_config": self.worker_cfg.to_dict(),
            "planner_answered": planner_view["visible"] if planner_view else None,
            "plan_usable": (bool(planner_view["usable"]) and bool(first and first.get("assignments")))
            if planner_view else None,
            "rounds": self.rounds, "sessions": sessions, "switches": self.switches,
            "integration": self.integrations, "replans_used": self.replans_used,
            "repair_rounds_used": self.repairs_used, "decision_fixes_used": self.decision_fixes_used,
            "public_fixes_used": self.public_fixes_used, "sealed": self.sealed,
            "sealed_passed": bool(self.sealed.get("passed")) if self.sealed else None,
            "phase_wall_s": phases, "wall_s": wall_s, "total_wall_s": phases["total"],
            "tokens_by_role": tokens, "tokens_total": sum(b["total_tokens"] for b in tokens.values()),
            "runtime_failures": runtime_failures,
            "trace": self._trace(), "protected_paths": list(self.protected),
            "workspace_path": str(self.workspace) if self.workspace else None, "final_files": self.final_files,
            "human_interventions": 0, "resumed": self.resumed, "executed_steps": self.executed_steps,
            "skipped_steps": self.skipped_steps, "settings": self.settings.to_dict(), "error_trace": self.error_trace,
        }


def run_task(task: TaskFixture | UserTask, *, planner_cfg: RoleConfig | None, worker_cfg: RoleConfig,
             settings: RunSettings, store: ExperimentStore, run_id: str | None = None, chat_fn: ChatFn = stream_chat,
             switcher: Any = None, worker_fn: WorkerFn | None = None, evaluate_fn: EvaluateFn | None = None,
             replay_plan: ParsedPlan | None = None, workspace_root: Path | None = None,
             cancel_event: threading.Event | None = None, resume: bool = False,
             check_writer_cfg: RoleConfig | None = None, decider_cfg: RoleConfig | None = None) -> dict[str, Any]:
    """Run (or resume) one task end to end and return the run summary (also stored in `runs.summary_json`)."""
    return _TaskRun(task, planner_cfg=planner_cfg, worker_cfg=worker_cfg, settings=settings, store=store,
                    run_id=run_id, chat_fn=chat_fn, switcher=switcher, worker_fn=worker_fn, evaluate_fn=evaluate_fn,
                    replay_plan=replay_plan, workspace_root=workspace_root, cancel_event=cancel_event,
                    resume=resume, check_writer_cfg=check_writer_cfg, decider_cfg=decider_cfg).run()


__all__ = [
    "DECISION_FIX_HEADING", "DIRECT_HEADING", "FREE_DELEGATION_HEADING", "GENERIC_REPAIR_V1", "GENERIC_TEAM_V1", "PREVIOUS_ATTEMPT_HEADER",
    "RUN_CANCELLED", "RUN_COMPLETED", "RUN_ERROR", "RUN_INTERRUPTED", "RUN_PLANNER_FAILED", "RUN_PLAN_UNPARSEABLE",
    "RunSettings", "TRANSPORT_STOP_CLASSES", "UserTask", "evidence_text", "fixed_plan", "load_user_task",
    "outcomes_text", "owner_map_from", "previous_attempt_section", "run_task", "task_fingerprint", "team_item",
]
