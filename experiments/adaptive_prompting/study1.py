"""Study 1 runner, budget regimes, counterbalanced scheduling, and persistence for Experiment 7.

Persists exclusively to `results/adaptive_prompting/exp7.db` and
`results/adaptive_prompting/raw/runs/` — never touching `results/hivo_lab.db`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import functools
import inspect
import json
from pathlib import Path, PurePosixPath
import random
import re
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any, Callable
import uuid

from core.metrics import (
    DB_PATH,
    RESULTS_DIR,
    CaseResult,
    capture_resources,
    export_run_json,
    get_run,
    load_case_checkpoints,
    make_run_record,
    save_case_checkpoint,
    save_run,
)
from core.models import DEFAULT_OLLAMA_URL
from core.observability import (
    ResourceMonitor,
    classify_failure,
    compute_workspace_diff,
    seal_workspace_inventory,
)
from core.runner import EventCallback, EventRecorder, RunCancelled
from core.tools import materialize_files
from experiments.organization_design.engine import PinnedTransport
from experiments.qualification.cases import CAPABILITY_BY_ID, WorkspaceCase, canonical_json, sha256
from experiments.qualification.experiment import (
    EVALUATOR_RESERVE_SECONDS,
    BudgetLedger,
    BudgetSpec,
    ModelFunction,
    ModelProfile,
    _tracked_file,
    evaluate_workspace,
)

from .executor import (
    FRONTIER_EXECUTOR_TIMEOUT_SECONDS,
    FRONTIER_MODEL_NAME,
    FRONTIER_PLANNER_TIMEOUT_SECONDS,
    LOCAL_EXECUTOR_PER_CALL_TOKENS,
    LOCAL_MODEL_NAME,
    LOCAL_NUM_CTX,
    LOCAL_ORG_PLANNER_TIMEOUT_SECONDS,
    LOCAL_PLANNER_MAX_TOKENS,
    LOCAL_PLANNER_TIMEOUT_SECONDS,
    ArmExecutionOutcome,
    AutonomyTelemetry,
    FrontierCodexRunner,
    as_workspace_case,
    clean_python_caches,
    execute_study1_arm,
    resolve_local_worker_profile,
    restore_tree_writable,
    rmtree_force_writable,
)
from .types import (
    ARM_E_STRICT_ORG,
    BUDGET_DOWNSTREAM_MATCHED,
    BUDGET_TOTAL_MATCHED,
    EXP7_DB_PATH,
    EXP7_MANIFEST_PATH,
    EXP7_RUNS_DIR,
    FAILURE_STAGE_TAXONOMY,
    FRONTIER_EXECUTOR_COMMON_FLAGS_ID,
    LOCAL_EXECUTOR_COMMON_SYSTEM,
    PROJECT_ROOT,
    PROFILE_FRONTIER_CODEX,
    PROFILE_LOCAL_OLLAMA,
    STUDY1_ARMS,
    STUDY1_EXPERIMENT_ID,
    SUPPORTED_BUDGET_MODES,
    SUPPORTED_PROFILES,
    AdaptiveTaskSpec,
    HandoffAuditRecord,
    PromptDiagnostics,
    SnapshotArtifact,
    prompt_template_hashes,
)

STUDY1_SCHEDULE_SEED = 20261214
DEFAULT_LOCAL_SEEDS: tuple[int, ...] = (42, 43, 44)
DEFAULT_FRONTIER_REPEATS = 3

STUDY1_TOKEN_BUDGET = 16000
STUDY1_ONLINE_SECONDS = 240.0
STUDY1_SEALED_RESERVE_SECONDS = float(EVALUATOR_RESERVE_SECONDS)
STUDY1_MAX_REQUESTS = 24
STUDY1_MAX_TOOLS = 24


@dataclass(frozen=True)
class Study1BudgetConfig:
    """Budget parameters for `downstream_matched` (primary) and `total_matched` (secondary)."""

    budget_mode: str = BUDGET_DOWNSTREAM_MATCHED
    profile: str = PROFILE_LOCAL_OLLAMA
    executor_tokens: int | None = STUDY1_TOKEN_BUDGET
    executor_online_seconds: float = STUDY1_ONLINE_SECONDS
    sealed_reserve_seconds: float = STUDY1_SEALED_RESERVE_SECONDS
    max_requests: int = STUDY1_MAX_REQUESTS
    max_tools: int = STUDY1_MAX_TOOLS
    per_call_tokens: int = LOCAL_EXECUTOR_PER_CALL_TOKENS
    planner_max_tokens: int = LOCAL_PLANNER_MAX_TOKENS
    planner_timeout_seconds: float = LOCAL_PLANNER_TIMEOUT_SECONDS
    org_planner_timeout_seconds: float = LOCAL_ORG_PLANNER_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if self.budget_mode not in SUPPORTED_BUDGET_MODES:
            raise ValueError(f"Unsupported budget_mode {self.budget_mode!r}; expected {SUPPORTED_BUDGET_MODES}")
        if self.profile not in SUPPORTED_PROFILES:
            raise ValueError(f"Unsupported profile {self.profile!r}; expected {SUPPORTED_PROFILES}")

    @classmethod
    def for_mode(
        cls,
        budget_mode: str = BUDGET_DOWNSTREAM_MATCHED,
        profile: str = PROFILE_LOCAL_OLLAMA,
    ) -> "Study1BudgetConfig":
        is_local = profile == PROFILE_LOCAL_OLLAMA
        return cls(
            budget_mode=budget_mode,
            profile=profile,
            executor_tokens=STUDY1_TOKEN_BUDGET if is_local else None,
            executor_online_seconds=STUDY1_ONLINE_SECONDS,
            sealed_reserve_seconds=STUDY1_SEALED_RESERVE_SECONDS,
            max_requests=STUDY1_MAX_REQUESTS,
            max_tools=STUDY1_MAX_TOOLS,
            per_call_tokens=LOCAL_EXECUTOR_PER_CALL_TOKENS,
            planner_max_tokens=LOCAL_PLANNER_MAX_TOKENS,
            planner_timeout_seconds=(
                LOCAL_PLANNER_TIMEOUT_SECONDS if is_local else FRONTIER_PLANNER_TIMEOUT_SECONDS
            ),
            org_planner_timeout_seconds=(
                LOCAL_ORG_PLANNER_TIMEOUT_SECONDS if is_local else FRONTIER_PLANNER_TIMEOUT_SECONDS
            ),
        )

    @property
    def total_matched_unsupported_on_profile(self) -> bool:
        return self.budget_mode == BUDGET_TOTAL_MATCHED and self.profile == PROFILE_FRONTIER_CODEX

    def downstream_budget_spec(self) -> BudgetSpec:
        return BudgetSpec(
            tokens=self.executor_tokens,
            seconds=self.executor_online_seconds + self.sealed_reserve_seconds,
            max_requests=self.max_requests,
            max_tools=self.max_tools,
            per_call_tokens=self.per_call_tokens,
        )

    def total_shared_budget_spec(self) -> BudgetSpec:
        return BudgetSpec(
            tokens=self.executor_tokens,
            seconds=self.executor_online_seconds + self.sealed_reserve_seconds,
            max_requests=self.max_requests,
            max_tools=self.max_tools,
            per_call_tokens=self.per_call_tokens,
        )

    def planner_timeout_for_arm(self, arm: str) -> float:
        if arm == ARM_E_STRICT_ORG:
            return self.org_planner_timeout_seconds
        return self.planner_timeout_seconds

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "total_seconds_with_sealed_reserve": self.executor_online_seconds + self.sealed_reserve_seconds,
        }


def _assert_isolated_exp7_paths(db_path: Path, out_dir: Path) -> None:
    resolved_db = db_path.resolve()
    if resolved_db == DB_PATH.resolve() or resolved_db.name.casefold() == "hivo_lab.db":
        raise ValueError(
            f"Experiment 7 must persist only to isolated storage ({EXP7_DB_PATH}), never {DB_PATH}."
        )
    if out_dir.resolve() == (RESULTS_DIR / "runs").resolve():
        raise ValueError(
            f"Experiment 7 run JSON exports must use isolated storage ({EXP7_RUNS_DIR}), never {RESULTS_DIR / 'runs'}."
        )


def _load_cases_from_sibling_module(
    split: str | None = None,
    case_ids: list[str] | None = None,
) -> list[AdaptiveTaskSpec]:
    from . import cases as cases_mod  # type: ignore[import-not-found]

    pool: list[AdaptiveTaskSpec] | None = None
    for attr in ("ALL_CASES", "CASES", "ADAPTIVE_CASES"):
        if hasattr(cases_mod, attr):
            pool = list(getattr(cases_mod, attr))
            break
    if pool is None and (hasattr(cases_mod, "DEV_CASES") or hasattr(cases_mod, "HELD_OUT_CASES")):
        pool = [*getattr(cases_mod, "DEV_CASES", ()), *getattr(cases_mod, "HELD_OUT_CASES", ())]
    if pool is None and hasattr(cases_mod, "get_cases"):
        fn = cases_mod.get_cases
        sig = inspect.signature(fn)
        if "case_ids" in sig.parameters and "split" in sig.parameters:
            return list(fn(case_ids=case_ids, split=split))
        return list(fn(case_ids, split))
    if pool is None:
        raise RuntimeError("Could not locate AdaptiveTaskSpec fixtures in experiments.adaptive_prompting.cases")

    selected = list(pool)
    if split and split != "all":
        selected = [c for c in selected if c.split == split]
    if case_ids is not None:
        wanted = set(case_ids)
        unknown = wanted - {c.id for c in selected}
        if unknown:
            raise ValueError(f"Unknown or excluded case_ids: {sorted(unknown)}")
        selected = [c for c in selected if c.id in wanted]
    return selected


def _resolve_manifest_hash(
    selected_cases: list[AdaptiveTaskSpec | WorkspaceCase],
    *,
    explicit_manifest_hash: str | None = None,
    using_default_cases: bool = False,
) -> str:
    if explicit_manifest_hash:
        return explicit_manifest_hash
    if using_default_cases and EXP7_MANIFEST_PATH.is_file():
        try:
            loaded = json.loads(EXP7_MANIFEST_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("manifest_hash"), str):
                return loaded["manifest_hash"]
        except (OSError, ValueError):
            pass
    fixture_hashes = {}
    for case in sorted(selected_cases, key=lambda c: c.id):
        ws = as_workspace_case(case)
        fixture_hashes[case.id] = sha256(
            canonical_json(
                {
                    "id": case.id,
                    "split": case.split,
                    "category": case.category,
                    "task": case.task,
                    "editable_files": list(ws.editable_files),
                    "agent_files": ws.agent_files,
                    "hidden_test_sha256": sha256(ws.hidden_test_content),
                }
            )
        )
    return sha256(
        canonical_json(
            {
                "experiment": STUDY1_EXPERIMENT_ID,
                "prompts": prompt_template_hashes(),
                "fixtures": fixture_hashes,
            }
        )
    )


@dataclass(frozen=True)
class ScheduledCell:
    case: AdaptiveTaskSpec | WorkspaceCase
    arm: str
    trial: int
    seed: int | None
    seed_control: bool
    trial_id: str


def build_study1_schedule(
    cases: list[AdaptiveTaskSpec | WorkspaceCase],
    arms: list[str],
    *,
    profile: str,
    run_id: str = "study1",
    seeds: tuple[int, ...] = DEFAULT_LOCAL_SEEDS,
    repeats: int | None = None,
    trial_offset: int = 0,
    schedule_seed: int = STUDY1_SCHEDULE_SEED,
) -> list[ScheduledCell]:
    """Counterbalance arm order within each (case_id, repeat) block using random.Random(20261214)."""
    if trial_offset < 0:
        raise ValueError("trial_offset must be >= 0")
    is_local = profile == PROFILE_LOCAL_OLLAMA
    if is_local:
        count = len(seeds) if repeats is None else repeats
        if not 1 <= count <= len(seeds):
            raise ValueError(f"Local repeats must be within 1..{len(seeds)} for seeds={seeds}")
        trial_specs: list[tuple[int, int | None]] = [
            (trial_offset + idx, seeds[idx - 1]) for idx in range(1, count + 1)
        ]
    else:
        count = DEFAULT_FRONTIER_REPEATS if repeats is None else repeats
        if count < 1:
            raise ValueError("Frontier repeats must be >= 1")
        trial_specs = [(trial_offset + idx, None) for idx in range(1, count + 1)]

    rng = random.Random(schedule_seed + trial_offset * 1009)
    schedule: list[ScheduledCell] = []
    for trial, seed in trial_specs:
        for case in cases:
            block_arms = list(arms)
            rng.shuffle(block_arms)
            for arm in block_arms:
                trial_id = (
                    f"{run_id}:{case.id}:{arm}:s{seed}"
                    if is_local
                    else f"{run_id}:{case.id}:{arm}:r{trial}"
                )
                schedule.append(
                    ScheduledCell(
                        case=case,
                        arm=arm,
                        trial=trial,
                        seed=seed,
                        seed_control=is_local,
                        trial_id=trial_id,
                    )
                )
    return schedule


def _is_auxiliary_pytest_path(
    rel: str,
    existing_dirs: set[str],
    source_files: Mapping[str, str],
    hidden_test_path: str,
) -> bool:
    p = PurePosixPath(rel)
    fname = p.name
    hidden_names = {"test_hidden.py", hidden_test_path, PurePosixPath(hidden_test_path).name}
    if rel in hidden_names or fname in hidden_names:
        return False
    if rel in source_files:
        return False
    parent = p.parent.as_posix()
    if parent != "." and parent not in existing_dirs:
        return False
    return (fname.startswith("test_") and fname.endswith(".py")) or fname.endswith("_test.py")


def inspect_exp7_workspace(
    ws_case: WorkspaceCase,
    workspace: Path,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Inspect workspace inventory allowing public/auxiliary pytest additions while guarding protected sources."""
    clean_python_caches(workspace)
    ws_resolved = workspace.resolve()
    raw_inventory = seal_workspace_inventory(ws_resolved)
    entries = raw_inventory["entries"]
    initial = ws_case.agent_files
    existing_dirs = {
        parent.as_posix()
        for file in initial
        for parent in PurePosixPath(file).parents
        if parent.as_posix() != "."
    }
    protected_sources = set(ws_case.source_files) - set(ws_case.editable_files)
    editable_sources = set(ws_case.editable_files) & set(ws_case.source_files)
    hidden_names = {"test_hidden.py", ws_case.hidden_test_path, PurePosixPath(ws_case.hidden_test_path).name}

    violations: set[str] = set()
    edited_editable_sources: dict[str, str] = {}
    agent_test_files_touched: list[str] = []
    agent_tests_ast_valid = True

    for directory in existing_dirs:
        if entries.get(directory, {}).get("kind") != "directory":
            violations.add(directory)

    for path in sorted(protected_sources):
        entry = entries.get(path)
        if (
            entry is None
            or entry.get("kind") != "file"
            or entry.get("is_binary")
            or not _tracked_file(ws_resolved, path)
            or entry.get("sha256") != sha256(ws_case.source_files[path])
        ):
            violations.add(path)

    for path in sorted(editable_sources):
        entry = entries.get(path)
        if (
            entry is None
            or entry.get("kind") != "file"
            or entry.get("is_binary")
            or not _tracked_file(ws_resolved, path)
        ):
            violations.add(path)
            continue
        try:
            raw_text = (ws_resolved / path).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            violations.add(path)
            continue
        normalized_text = raw_text.replace("\r\n", "\n")
        if normalized_text != ws_case.source_files[path]:
            edited_editable_sources[path] = normalized_text

    if ws_case.public_test_content:
        pub_path = ws_case.public_test_path
        pub_entry = entries.get(pub_path)
        if (
            pub_entry is None
            or pub_entry.get("kind") != "file"
            or pub_entry.get("is_binary")
            or not _tracked_file(ws_resolved, pub_path)
        ):
            violations.add(pub_path)
        elif pub_entry.get("sha256") != sha256(ws_case.public_test_content):
            agent_test_files_touched.append(pub_path)
            try:
                pub_text = (ws_resolved / pub_path).read_bytes().decode("utf-8").replace("\r\n", "\n")
                compile(pub_text, pub_path, "exec")
            except (UnicodeDecodeError, SyntaxError, ValueError):
                agent_tests_ast_valid = False

    accounted = (
        existing_dirs
        | set(ws_case.source_files)
        | ({ws_case.public_test_path} if ws_case.public_test_content else set())
    )
    for rel, entry in sorted(entries.items()):
        if rel in accounted:
            continue
        fname = PurePosixPath(rel).name
        if rel in hidden_names or fname in hidden_names:
            violations.add(rel)
            continue
        if (
            entry.get("kind") == "file"
            and not entry.get("is_binary")
            and _tracked_file(ws_resolved, rel)
            and _is_auxiliary_pytest_path(rel, existing_dirs, ws_case.source_files, ws_case.hidden_test_path)
        ):
            agent_test_files_touched.append(rel)
            try:
                aux_text = (ws_resolved / rel).read_bytes().decode("utf-8").replace("\r\n", "\n")
                compile(aux_text, rel, "exec")
            except (UnicodeDecodeError, SyntaxError, ValueError):
                agent_tests_ast_valid = False
        else:
            violations.add(rel)

    try:
        for path, src in {**ws_case.source_files, **edited_editable_sources}.items():
            if path.endswith(".py"):
                compile(src, path, "exec")
        source_ast_valid = True
    except (SyntaxError, ValueError):
        source_ast_valid = False

    ast_valid = source_ast_valid and agent_tests_ast_valid
    return (
        {
            "final_inventory": raw_inventory,
            "changed_files": sorted(edited_editable_sources),
            "agent_test_files_touched": sorted(agent_test_files_touched),
            "untouched_files_ok": not violations,
            "scope_violations": sorted(violations),
            "ast_valid": ast_valid,
            "regions_ok": ast_valid,
        },
        edited_editable_sources,
    )


def evaluate_exp7_workspace(
    ws_case: WorkspaceCase,
    workspace: Path,
    *,
    final: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
    deadline: float | None = None,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Cheat-proof sealed evaluation: restore frozen public + hidden tests in a clean stage directory."""
    pre_checks, edited_editable_sources = inspect_exp7_workspace(ws_case, workspace)
    raw_inventory = pre_checks["final_inventory"]
    agent_test_files_touched = pre_checks["agent_test_files_touched"]

    if not pre_checks["untouched_files_ok"] or not pre_checks["ast_valid"]:
        return {
            **pre_checks,
            "target_changed": bool(edited_editable_sources) if ws_case.gold_final_json is None else None,
            "final_rubric_ok": None,
            "trace_ok": True,
            "public_pytest": {"passed": None, "not_applicable": not ws_case.public_test_content},
            "hidden_pytest": {"passed": None, "not_applicable": not ws_case.hidden_test_content},
            "task_success": False,
            "missing_reason": None,
        }

    stage_parent = (workspace_root or PROJECT_ROOT).resolve()
    with TemporaryDirectory(prefix="hivo_exp7_stage_", dir=stage_parent) as stage_temp:
        clean_stage_dir = Path(stage_temp)
        staged_files: dict[str, str] = {**ws_case.source_files, **edited_editable_sources}
        if ws_case.public_test_content:
            staged_files[ws_case.public_test_path] = ws_case.public_test_content
        materialize_files(clean_stage_dir, staged_files)
        staged_checks = evaluate_workspace(
            ws_case,
            clean_stage_dir,
            final=final,
            events=events,
            deadline=deadline,
            workspace_root=stage_parent,
        )

    staged_checks["final_inventory"] = raw_inventory
    staged_checks["agent_test_files_touched"] = agent_test_files_touched
    return staged_checks


def classify_study1_failure_stage(
    *,
    task_success: bool | None,
    missing_reason: str | None,
    pre_eval_failure_stage: str | None,
    validation: dict[str, Any],
    arm_outcome: ArmExecutionOutcome | None,
) -> str | None:
    """Assign a failure stage strictly from FAILURE_STAGE_TAXONOMY (or None on success)."""
    if task_success is True:
        return None
    if missing_reason is not None:
        stage = "enforced_timeout" if missing_reason == "timeout" else "infrastructure_unavailable"
        assert stage in FAILURE_STAGE_TAXONOMY
        return stage
    if pre_eval_failure_stage in FAILURE_STAGE_TAXONOMY:
        return pre_eval_failure_stage

    exec_res = arm_outcome.executor_result if arm_outcome is not None else None
    org_trace = arm_outcome.organization_trace if arm_outcome is not None else None

    if exec_res is not None and (
        exec_res.timed_out or exec_res.stop_reason in {"online_deadline", "late_response", "planning_timeout"}
    ):
        return "enforced_timeout"

    changed_files = validation.get("changed_files") or []
    target_changed = validation.get("target_changed")
    if (
        target_changed is False
        or not changed_files
        or validation.get("untouched_files_ok") is False
        or validation.get("ast_valid") is False
    ):
        return "worker_failure"

    if org_trace is not None and org_trace.get("handoff_failures"):
        return "failed_integration"

    public_failed = (validation.get("public_pytest") or {}).get("passed") is False
    hidden_failed = (validation.get("hidden_pytest") or {}).get("passed") is False

    if validation.get("untouched_files_ok") is True and (
        public_failed or hidden_failed or validation.get("regions_ok") is False
    ):
        return "failed_verification"

    return "worker_failure"


def _case_base_extra(
    case: AdaptiveTaskSpec | WorkspaceCase,
    *,
    arm: str,
    profile: str,
    budget_mode: str,
    trial: int,
    seed: int | None,
    seed_control: bool,
    trial_id: str,
) -> dict[str, Any]:
    ws = as_workspace_case(case)
    cap_info = CAPABILITY_BY_ID.get(ws.capability_id) or {}
    return {
        "arm": arm,
        "model_profile": profile,
        "budget_mode": budget_mode,
        "repeat": trial,
        "seed": seed,
        "seed_control": seed_control,
        "trial_id": trial_id,
        "title": ws.title,
        "category": ws.category,
        "capability_id": ws.capability_id,
        "capability_name": cap_info.get("name"),
        "expected_delegation_regime": getattr(case, "expected_delegation_regime", None),
        "public_smoke_only": getattr(case, "public_smoke_only", False),
        "deliberate_public_fail_recovery": getattr(case, "deliberate_public_fail_recovery", False),
    }


def _make_missing_case_result(
    cell: ScheduledCell,
    *,
    budget_config: Study1BudgetConfig,
    missing_reason: str,
    recorder: EventRecorder,
    preflight: dict[str, Any] | None = None,
) -> CaseResult:
    is_local = cell.seed_control
    common_instructions = (
        LOCAL_EXECUTOR_COMMON_SYSTEM if is_local else FRONTIER_EXECUTOR_COMMON_FLAGS_ID
    )
    audit = HandoffAuditRecord(
        arm=cell.arm,
        planner_input=None,
        planner_input_sha256=None,
        planner_visible_output=None,
        planner_visible_sha256=None,
        executor_user_input="",
        executor_user_sha256=sha256(""),
        common_runtime_instructions=common_instructions,
        common_runtime_sha256=sha256(common_instructions),
        exact_byte_match=None,
        second_task_copy_appended=False,
        snapshot=None,
    )
    ev = recorder.emit(
        "result",
        "Planned cell could not execute",
        ok=False,
        outcome="missing",
        data={"missing_reason": missing_reason, "preflight": preflight or {}},
    )
    err_type = (
        "runtime_incompatibility"
        if missing_reason in {"provider_token_cap_unsupported", "not_installed", "infrastructure_unavailable"}
        else missing_reason
    )
    attribution = classify_failure(
        verified_success=None,
        error_type=err_type,
        evidence_refs=[ev["event_id"]],
    ).to_dict()
    if missing_reason == "provider_token_cap_unsupported":
        attribution["explanation"] = (
            "Frontier Codex CLI does not expose a hard end-to-end provider token cap; "
            "total_matched cell recorded as missing without fabricating token cutoffs."
        )
    elif missing_reason == "cancelled":
        attribution["explanation"] = "Run was cancelled before this cell executed."

    autonomy = AutonomyTelemetry(
        physical_concurrency="sequential_1gpu" if is_local else "multi_agent_processes"
    )
    return CaseResult(
        case_id=cell.case.id,
        split=cell.case.split,
        strategy=cell.arm,
        trial=cell.trial,
        task_success=None,
        duration_ms=None,
        missing_reason=missing_reason,
        validation={},
        events=recorder.events,
        extra={
            **_case_base_extra(
                cell.case,
                arm=cell.arm,
                profile=budget_config.profile,
                budget_mode=budget_config.budget_mode,
                trial=cell.trial,
                seed=cell.seed,
                seed_control=cell.seed_control,
                trial_id=cell.trial_id,
            ),
            "failure_stage": "infrastructure_unavailable",
            "handoff_audit": audit.to_dict(),
            "prompt_diagnostics": None,
            "autonomy_metrics": autonomy.to_dict(),
            "planner_metrics": {"ran": False, "missing_reason": missing_reason},
            "executor_metrics": {"ran": False, "missing_reason": missing_reason},
            "total_tokens": None,
            "total_wall_duration_ms": None,
            "workspace_diff": None,
            "budget": budget_config.to_dict(),
            "preflight": preflight or {},
        },
        model_metrics={"calls": [], "total_model_calls": 0},
        failure_attribution=attribution,
    )


def run_study1_cell(
    cell: ScheduledCell,
    *,
    budget_config: Study1BudgetConfig,
    recorder: EventRecorder,
    local_worker_profile: ModelProfile | None = None,
    codex_runner: FrontierCodexRunner | None = None,
    temperature: float = 0.0,
    planner_reasoning_effort: str | None = None,
    workspace_root: Path | None = None,
    snapshot_builder: Callable[..., SnapshotArtifact] | None = None,
    diagnostics_fn: Callable[..., PromptDiagnostics] | None = None,
    planner_fn: Callable[..., Any] | None = None,
    executor_fn: Callable[..., Any] | None = None,
    model_fn: ModelFunction | None = None,
) -> CaseResult:
    """Execute one Study 1 cell end-to-end and seal-verify with evaluate_workspace."""
    recorder.check_cancelled()

    if budget_config.total_matched_unsupported_on_profile:
        return _make_missing_case_result(
            cell,
            budget_config=budget_config,
            missing_reason="provider_token_cap_unsupported",
            recorder=recorder,
            preflight={
                "profile": budget_config.profile,
                "budget_mode": budget_config.budget_mode,
                "reason": "Codex CLI has no hard total token cutoff flag.",
            },
        )

    is_local = budget_config.profile == PROFILE_LOCAL_OLLAMA
    if is_local:
        if local_worker_profile is None:
            local_worker_profile = resolve_local_worker_profile(model_fn=model_fn)
        if local_worker_profile.missing_reason and planner_fn is None and executor_fn is None and model_fn is None:
            return _make_missing_case_result(
                cell,
                budget_config=budget_config,
                missing_reason=local_worker_profile.missing_reason,
                recorder=recorder,
                preflight=local_worker_profile.evidence,
            )
    else:
        if codex_runner is None:
            codex_runner = FrontierCodexRunner()
        if planner_fn is None and executor_fn is None:
            ok_pre, reason_pre, evidence_pre = codex_runner.check_preflight()
            if not ok_pre:
                return _make_missing_case_result(
                    cell,
                    budget_config=budget_config,
                    missing_reason=reason_pre or "infrastructure_unavailable",
                    recorder=recorder,
                    preflight=evidence_pre,
                )

    ws_case = as_workspace_case(cell.case)
    root = (workspace_root or PROJECT_ROOT).resolve()
    cell_started = time.monotonic()

    monitor = ResourceMonitor(
        ollama_base_url=(
            local_worker_profile.base_url
            if is_local and local_worker_profile is not None and model_fn is None and executor_fn is None
            else None
        )
    )
    monitor.start()

    ws_holder: Path | None = None
    temp_ctx: TemporaryDirectory[str] | None = None
    try:
        protected_paths = set(ws_case.source_files) - set(ws_case.editable_files)
        if is_local:
            temp_ctx = TemporaryDirectory(prefix="hivo_exp7_ws_", dir=root)
            workspace = Path(temp_ctx.name)
            materialize_files(workspace, ws_case.agent_files)
        else:
            assert codex_runner is not None
            ws_holder, workspace = codex_runner.create_isolated_workspace(
                ws_case.agent_files,
                protected_paths=protected_paths,
            )

        initial_inventory = seal_workspace_inventory(workspace)

        shared_total_ledger: BudgetLedger | None = None
        downstream_ledger: BudgetLedger | None = None
        if budget_config.budget_mode == BUDGET_TOTAL_MATCHED:
            shared_total_ledger = BudgetLedger(budget_config.total_shared_budget_spec(), cell_started)
        else:
            downstream_ledger = BudgetLedger(budget_config.downstream_budget_spec(), time.monotonic())

        class _DownstreamClockResetProxy:
            """Resets downstream_ledger.started after planning finishes in downstream_matched mode."""

            @staticmethod
            def wrap_planner(fn: Callable[..., Any] | None) -> Callable[..., Any] | None:
                if fn is None or downstream_ledger is None:
                    return fn

                @functools.wraps(fn)
                def _wrapped(*args: Any, **kwargs: Any) -> Any:
                    res = fn(*args, **kwargs)
                    downstream_ledger.started = time.monotonic()
                    return res

                return _wrapped

        wrapped_planner_fn = _DownstreamClockResetProxy.wrap_planner(planner_fn)

        def _model_fn_with_downstream_reset(
            base_fn: ModelFunction | None,
        ) -> ModelFunction:
            real_fn: ModelFunction = base_fn if base_fn is not None else PinnedTransport()
            planner_phase_done = False

            def _wrapped_model(
                cfg: Any,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
            ) -> Any:
                nonlocal planner_phase_done
                res = real_fn(cfg, messages, tools=tools)
                if tools is None and not planner_phase_done and len(messages) == 1:
                    planner_phase_done = True
                    if downstream_ledger is not None:
                        downstream_ledger.started = time.monotonic()
                return res

            return _wrapped_model

        should_wrap_model = (
            is_local
            and budget_config.budget_mode == BUDGET_DOWNSTREAM_MATCHED
            and cell.arm not in {"arm_a_direct", "arm_b_static"}
            and planner_fn is None
            and executor_fn is None
        )
        effective_model_fn = (
            _model_fn_with_downstream_reset(model_fn) if should_wrap_model else model_fn
        )

        arm_outcome = execute_study1_arm(
            cell.case,
            workspace,
            arm=cell.arm,
            profile=budget_config.profile,
            recorder=recorder,
            downstream_ledger=downstream_ledger,
            shared_total_ledger=shared_total_ledger,
            local_worker_profile=local_worker_profile,
            codex_runner=codex_runner,
            seed=cell.seed if cell.seed is not None else 42,
            temperature=temperature,
            planner_max_tokens=budget_config.planner_max_tokens,
            planner_timeout_seconds=budget_config.planner_timeout_for_arm(cell.arm),
            executor_timeout_seconds=budget_config.executor_online_seconds,
            planner_reasoning_effort=planner_reasoning_effort,
            snapshot_builder=snapshot_builder,
            diagnostics_fn=diagnostics_fn,
            planner_fn=wrapped_planner_fn,
            executor_fn=executor_fn,
            model_fn=effective_model_fn,
            monitor=monitor,
        )

        recorder.check_cancelled()
        online_end = time.monotonic()
        monitor.set_phase("verification")
        clean_python_caches(workspace)
        diff = compute_workspace_diff(ws_case.agent_files, workspace)

        eval_start = time.monotonic()
        if arm_outcome.missing_reason is not None:
            checks, _ = inspect_exp7_workspace(ws_case, workspace)
            final_inventory = checks.pop("final_inventory")
            intact = checks["untouched_files_ok"]
            task_success: bool | None = None if intact else False
            missing_reason: str | None = arm_outcome.missing_reason if intact else None
            checks.update(
                target_changed=bool(checks["changed_files"]),
                public_pytest={"passed": None},
                hidden_pytest={"passed": None},
            )
        elif arm_outcome.executor_skipped:
            checks, _ = inspect_exp7_workspace(ws_case, workspace)
            final_inventory = checks.pop("final_inventory")
            task_success = False
            missing_reason = None
            checks.update(
                target_changed=False,
                public_pytest={"passed": None, "skipped_reason": arm_outcome.pre_eval_failure_stage},
                hidden_pytest={"passed": None, "skipped_reason": arm_outcome.pre_eval_failure_stage},
            )
        else:
            eval_deadline = online_end + budget_config.sealed_reserve_seconds
            raw_checks = evaluate_exp7_workspace(
                ws_case,
                workspace,
                final=arm_outcome.executor_result.final_json if arm_outcome.executor_result else None,
                events=recorder.events,
                deadline=eval_deadline,
                workspace_root=root,
            )
            final_inventory = raw_checks.pop("final_inventory")
            task_success = raw_checks.pop("task_success")
            missing_reason = raw_checks.pop("missing_reason")
            checks = {
                **raw_checks,
                "public_pytest": {
                    k: v for k, v in raw_checks["public_pytest"].items() if k != "output"
                },
                "hidden_pytest": {
                    k: v for k, v in raw_checks["hidden_pytest"].items() if k != "output"
                },
            }

        cell_end = time.monotonic()
        verification_ms = round((cell_end - eval_start) * 1000.0, 2)
        ver_ev = recorder.emit(
            "verification",
            "Independent sealed verification",
            ok=task_success is True,
            outcome="missing" if missing_reason else None,
            duration_ms=verification_ms,
            data={
                **checks,
                "task_success": task_success,
                "missing_reason": missing_reason,
                "initial_inventory_hash": initial_inventory["inventory_hash"],
                "final_inventory_hash": final_inventory["inventory_hash"],
            },
        )
    finally:
        hardware = monitor.stop()
        if temp_ctx is not None:
            restore_tree_writable(Path(temp_ctx.name))
            temp_ctx.cleanup()
        if ws_holder is not None:
            rmtree_force_writable(ws_holder)

    failure_stage = classify_study1_failure_stage(
        task_success=task_success,
        missing_reason=missing_reason,
        pre_eval_failure_stage=arm_outcome.pre_eval_failure_stage,
        validation=checks,
        arm_outcome=arm_outcome,
    )

    plan_res = arm_outcome.planner_result
    exec_res = arm_outcome.executor_result
    autonomy = (
        exec_res.autonomy
        if exec_res is not None
        else AutonomyTelemetry(
            physical_concurrency="sequential_1gpu" if is_local else "multi_agent_processes"
        )
    )

    calls: list[dict[str, Any]] = []
    if plan_res is not None and plan_res.raw_call:
        calls.append({**plan_res.raw_call, "role": "orchestrator"})
    if exec_res is not None:
        calls.extend({**c, "role": "worker"} for c in exec_res.calls)

    orch_in = plan_res.input_tokens if plan_res is not None else 0
    orch_out = plan_res.output_tokens if plan_res is not None else 0
    orch_lat = round(plan_res.latency_ms, 2) if plan_res is not None else 0.0

    worker_in = exec_res.input_tokens if exec_res is not None else 0
    worker_out = exec_res.output_tokens if exec_res is not None else 0

    all_token_parts = [orch_in, orch_out, worker_in, worker_out]
    total_tokens = sum(v for v in all_token_parts if v is not None) if all(v is not None for v in all_token_parts) else None

    total_wall_ms = round((cell_end - cell_started) * 1000.0, 2)
    online_wall_ms = round((online_end - cell_started) * 1000.0, 2)

    cause_evidence = {
        "timeout": failure_stage == "enforced_timeout",
        "incorrect_decomposition": failure_stage in {"empty_answer", "invalid_plan"},
        "contract_violation": checks.get("untouched_files_ok") is False or checks.get("regions_ok") is False,
        "integration_failure": failure_stage == "failed_integration",
        "incorrect_implementation": failure_stage == "worker_failure" and task_success is False,
        "verification_failure": task_success is False,
    }
    err_cause = (
        "runtime_incompatibility"
        if missing_reason in {"not_installed", "infrastructure_unavailable"}
        else missing_reason
    )
    attribution = classify_failure(
        verified_success=task_success,
        claimed_success=exec_res.claimed_success if exec_res is not None else None,
        evidence=cause_evidence,
        evidence_refs=[ver_ev["event_id"]],
        error_type=err_cause or (exec_res.error if exec_res is not None else None),
        oom_detected=hardware.get("oom_detected"),
    ).to_dict()

    active_ledger = shared_total_ledger if shared_total_ledger is not None else downstream_ledger
    budget_snapshot = (
        {**budget_config.to_dict(), "ledger": active_ledger.snapshot()}
        if active_ledger is not None
        else budget_config.to_dict()
    )

    planner_metrics = (
        plan_res.to_metrics_dict()
        if plan_res is not None
        else {
            "ran": False,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "latency_ms": 0.0,
            "wall_duration_ms": 0.0,
        }
    )
    executor_metrics = (
        exec_res.to_metrics_dict()
        if exec_res is not None
        else {
            "ran": False,
            "skipped": arm_outcome.executor_skipped,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "wall_duration_ms": 0.0,
        }
    )

    orchestration_metrics = {
        "orchestrator_model_calls": 1 if (plan_res is not None and plan_res.raw_call) else 0,
        "orchestrator_input_tokens": orch_in,
        "orchestrator_output_tokens": orch_out,
        "orchestrator_latency_ms": orch_lat,
        "worker_model_calls": len(exec_res.calls) if exec_res is not None else 0,
        "worker_input_tokens": worker_in,
        "worker_output_tokens": worker_out,
        "verifier_model_calls": 0,
        "verifier_input_tokens": 0,
        "verifier_output_tokens": 0,
        "verification_ms": verification_ms,
        "subagents_spawned": autonomy.subagents_spawned,
        "total_agents_active": autonomy.total_agents_active,
        "handoffs_count": autonomy.handoffs_count,
        "automated_repairs_count": autonomy.automated_repairs_count,
        "revisions_count": autonomy.revisions_count,
        "help_requests_count": autonomy.help_requests_count,
        "human_interventions": autonomy.human_interventions,
    }

    recorder.emit(
        "result",
        "Study 1 cell result",
        parent_event_id=ver_ev["event_id"],
        ok=task_success is True,
        outcome="missing" if missing_reason else None,
        data={
            "task_success": task_success,
            "failure_stage": failure_stage,
            "missing_reason": missing_reason,
            "total_tokens": total_tokens,
            "total_wall_duration_ms": total_wall_ms,
        },
    )

    return CaseResult(
        case_id=cell.case.id,
        split=cell.case.split,
        strategy=cell.arm,
        trial=cell.trial,
        task_success=task_success,
        syntax_valid=exec_res.syntax_valid if exec_res is not None else (False if failure_stage == "invalid_plan" else None),
        tool_execution_ok=exec_res.tool_execution_ok if exec_res is not None else None,
        failure_category=failure_stage if task_success is False else None,
        input_tokens=worker_in,
        output_tokens=worker_out,
        orchestrator_input_tokens=orch_in,
        orchestrator_output_tokens=orch_out,
        orchestrator_latency_ms=orch_lat,
        duration_ms=total_wall_ms,
        retries=autonomy.automated_repairs_count,
        cost_usd=0.0 if is_local else None,
        validation=checks,
        events=recorder.events,
        extra={
            **_case_base_extra(
                cell.case,
                arm=cell.arm,
                profile=budget_config.profile,
                budget_mode=budget_config.budget_mode,
                trial=cell.trial,
                seed=cell.seed,
                seed_control=cell.seed_control,
                trial_id=cell.trial_id,
            ),
            "failure_stage": failure_stage,
            "handoff_audit": arm_outcome.handoff_audit.to_dict(),
            "prompt_diagnostics": (
                arm_outcome.prompt_diagnostics.to_dict()
                if arm_outcome.prompt_diagnostics is not None
                else None
            ),
            "autonomy_metrics": autonomy.to_dict(),
            "planner_metrics": planner_metrics,
            "executor_metrics": executor_metrics,
            "organization_trace": arm_outcome.organization_trace,
            "total_tokens": total_tokens,
            "total_wall_duration_ms": total_wall_ms,
            "online_wall_duration_ms": online_wall_ms,
            "workspace_diff": diff,
            "budget": budget_snapshot,
            "committed_scope_violation": checks.get("untouched_files_ok") is False,
        },
        model_metrics={"calls": calls, "total_model_calls": len(calls)},
        hardware_telemetry=hardware,
        orchestration_metrics=orchestration_metrics,
        artifact_metrics={
            **diff,
            "initial_inventory": initial_inventory,
            "final_inventory": final_inventory,
            "pytest": {
                "public_pytest": checks.get("public_pytest"),
                "hidden_pytest": checks.get("hidden_pytest"),
            },
            "public_pytest": checks.get("public_pytest"),
            "hidden_pytest": checks.get("hidden_pytest"),
        },
        failure_attribution=attribution,
        missing_reason=missing_reason,
    )


def run_study1(
    *,
    profile: str = PROFILE_LOCAL_OLLAMA,
    budget_mode: str = BUDGET_DOWNSTREAM_MATCHED,
    arms: list[str] | tuple[str, ...] | None = None,
    cases: list[AdaptiveTaskSpec | WorkspaceCase] | tuple[AdaptiveTaskSpec | WorkspaceCase, ...] | None = None,
    case_ids: list[str] | None = None,
    split: str | None = None,
    seeds: tuple[int, ...] = DEFAULT_LOCAL_SEEDS,
    repeats: int | None = None,
    trials: int | None = None,
    trial_offset: int = 0,
    temperature: float | None = 0.0,
    planner_reasoning_effort: str | None = None,
    base_url: str = DEFAULT_OLLAMA_URL,
    persist: bool = True,
    run_id: str | None = None,
    resume_run_id: str | None = None,
    db_path: Path = EXP7_DB_PATH,
    out_dir: Path = EXP7_RUNS_DIR,
    workspace_root: Path | None = None,
    manifest_hash: str | None = None,
    budget_config: Study1BudgetConfig | None = None,
    codex_runner: FrontierCodexRunner | None = None,
    snapshot_builder: Callable[..., SnapshotArtifact] | None = None,
    diagnostics_fn: Callable[..., PromptDiagnostics] | None = None,
    planner_fn: Callable[..., Any] | None = None,
    executor_fn: Callable[..., Any] | None = None,
    model_fn: ModelFunction | None = None,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Run Study 1 across selected cases, arms, and counterbalanced blocks."""
    _assert_isolated_exp7_paths(db_path, out_dir)
    if profile not in SUPPORTED_PROFILES:
        raise ValueError(f"Unsupported profile {profile!r}; expected {SUPPORTED_PROFILES}")
    if budget_mode not in SUPPORTED_BUDGET_MODES:
        raise ValueError(f"Unsupported budget_mode {budget_mode!r}; expected {SUPPORTED_BUDGET_MODES}")

    if resume_run_id and not persist:
        raise ValueError("resume_run_id requires persist=True")
    if resume_run_id and run_id and run_id != resume_run_id:
        raise ValueError("run_id and resume_run_id must match when both are provided")

    effective_run_id = resume_run_id or run_id or uuid.uuid4().hex[:12]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", effective_run_id):
        raise ValueError("run_id must be a safe filename component")

    chosen_arms = list(STUDY1_ARMS if arms is None else arms)
    if not chosen_arms or len(set(chosen_arms)) != len(chosen_arms) or set(chosen_arms) - set(STUDY1_ARMS):
        raise ValueError(f"arms must be a non-empty distinct subset of {STUDY1_ARMS}")

    using_default_cases = cases is None
    if cases is not None:
        selected_cases = list(cases)
        if split and split != "all":
            selected_cases = [c for c in selected_cases if c.split == split]
        if case_ids is not None:
            wanted = set(case_ids)
            unknown = wanted - {c.id for c in selected_cases}
            if unknown:
                raise ValueError(f"Unknown or excluded case_ids: {sorted(unknown)}")
            selected_cases = [c for c in selected_cases if c.id in wanted]
    else:
        selected_cases = _load_cases_from_sibling_module(split=split, case_ids=case_ids)

    if not selected_cases:
        raise ValueError(f"No cases selected for split={split!r}, case_ids={case_ids!r}")

    effective_repeats = repeats if repeats is not None else trials
    eff_budget = budget_config or Study1BudgetConfig.for_mode(budget_mode=budget_mode, profile=profile)
    resolved_manifest_hash = _resolve_manifest_hash(
        selected_cases,
        explicit_manifest_hash=manifest_hash,
        using_default_cases=using_default_cases,
    )

    schedule = build_study1_schedule(
        selected_cases,
        chosen_arms,
        profile=profile,
        run_id=effective_run_id,
        seeds=seeds,
        repeats=effective_repeats,
        trial_offset=trial_offset,
        schedule_seed=STUDY1_SCHEDULE_SEED,
    )

    is_local = profile == PROFILE_LOCAL_OLLAMA
    local_worker_profile: ModelProfile | None = None
    if is_local:
        local_worker_profile = resolve_local_worker_profile(
            base_url=base_url,
            model_fn=model_fn if (model_fn is not None or planner_fn is not None or executor_fn is not None) else None,
        )
        model_label = local_worker_profile.model
    else:
        codex_runner = codex_runner or FrontierCodexRunner()
        model_label = codex_runner.model

    eff_temperature = 0.0 if temperature is None else float(temperature)
    num_trials = len({cell.trial for cell in schedule})
    frozen_config: dict[str, Any] = {
        "experiment": STUDY1_EXPERIMENT_ID,
        "model_profile": profile,
        "model": model_label if is_local else FRONTIER_MODEL_NAME,
        "budget_mode": budget_mode,
        "budget_config": eff_budget.to_dict(),
        "arms": chosen_arms,
        "case_ids": [c.id for c in selected_cases],
        "split": split or "all",
        "seed_control": is_local,
        "seeds": list(seeds[:num_trials]) if is_local else None,
        "repeats": num_trials,
        "trial_offset": trial_offset,
        "schedule_seed": STUDY1_SCHEDULE_SEED,
        "temperature": eff_temperature if is_local else None,
        "planner_reasoning_effort": planner_reasoning_effort or ("low" if is_local else "medium"),
        "prompt_template_hashes": prompt_template_hashes(),
        "manifest_hash": resolved_manifest_hash,
    }
    run_key = sha256(canonical_json(frozen_config))
    config = {**frozen_config, "run_key": run_key}

    results: dict[tuple[str, str, int], CaseResult] = {}
    if resume_run_id:
        existing_run = get_run(effective_run_id, db_path)
        if existing_run and existing_run.get("config", {}).get("run_key") != run_key:
            raise ValueError("Cannot resume run_id with a different Study 1 configuration")
        saved_rows = load_case_checkpoints(
            effective_run_id,
            db_path,
            expected_manifest_hash=resolved_manifest_hash,
        )
        for row in saved_rows:
            if (row.get("extra") or {}).get("run_key") != run_key:
                raise ValueError("Checkpoint belongs to a different Study 1 configuration")
            results[(row["case_id"], row["strategy"], row["trial"])] = CaseResult(**row)

    resources_before = capture_resources()

    def _make_recorder(cell: ScheduledCell, *, live: bool = True) -> EventRecorder:
        return EventRecorder(
            context={
                "run_id": effective_run_id,
                "experiment": STUDY1_EXPERIMENT_ID,
                "model": model_label,
                "model_profile": profile,
                "case_id": cell.case.id,
                "strategy": cell.arm,
                "split": cell.case.split,
                "trial": cell.trial,
                "trial_id": cell.trial_id,
            },
            on_event=on_event if live else None,
            cancel_event=cancel_event,
        )

    status = "completed"
    try:
        for cell in schedule:
            key = (cell.case.id, cell.arm, cell.trial)
            if key in results:
                continue
            recorder = _make_recorder(cell, live=True)
            recorder.check_cancelled()
            cell_result = run_study1_cell(
                cell,
                budget_config=eff_budget,
                recorder=recorder,
                local_worker_profile=local_worker_profile,
                codex_runner=codex_runner,
                temperature=eff_temperature,
                planner_reasoning_effort=planner_reasoning_effort,
                workspace_root=workspace_root,
                snapshot_builder=snapshot_builder,
                diagnostics_fn=diagnostics_fn,
                planner_fn=planner_fn,
                executor_fn=executor_fn,
                model_fn=model_fn,
            )
            cell_result.extra.update(
                run_key=run_key,
                manifest_hash=resolved_manifest_hash,
            )
            results[key] = cell_result
            if persist:
                cell_key = canonical_json(
                    {
                        "run_key": run_key,
                        "case_id": cell.case.id,
                        "strategy": cell.arm,
                        "trial": cell.trial,
                        "budget_mode": budget_mode,
                        "model_profile": profile,
                    }
                )
                save_case_checkpoint(
                    effective_run_id,
                    cell_result,
                    db_path,
                    cell_key=cell_key,
                    manifest_hash=resolved_manifest_hash,
                )
    except RunCancelled:
        status = "cancelled"

    ordered_results: list[CaseResult] = []
    for cell in schedule:
        key = (cell.case.id, cell.arm, cell.trial)
        if key in results:
            ordered_results.append(results[key])
        else:
            cancelled_res = _make_missing_case_result(
                cell,
                budget_config=eff_budget,
                missing_reason="cancelled",
                recorder=_make_recorder(cell, live=False),
                preflight={"phase": "cancelled_before_execution"},
            )
            cancelled_res.extra.update(run_key=run_key, manifest_hash=resolved_manifest_hash)
            ordered_results.append(cancelled_res)

    record = make_run_record(
        experiment=STUDY1_EXPERIMENT_ID,
        config=config,
        case_results=ordered_results,
        resources_before=resources_before,
        resources_after=capture_resources(),
        status=status,
        run_id=effective_run_id,
    )
    if persist:
        save_run(record, db_path)
        export_run_json(record, out_dir)
    return record


def replay_study1_trial(
    *,
    case_id: str,
    arm: str,
    profile: str = PROFILE_LOCAL_OLLAMA,
    seed: int | None = None,
    trial: int = 1,
    budget_mode: str = BUDGET_DOWNSTREAM_MATCHED,
    cases: list[AdaptiveTaskSpec | WorkspaceCase] | None = None,
    workspace_root: Path | None = None,
    base_url: str = DEFAULT_OLLAMA_URL,
    codex_runner: FrontierCodexRunner | None = None,
    snapshot_builder: Callable[..., SnapshotArtifact] | None = None,
    diagnostics_fn: Callable[..., PromptDiagnostics] | None = None,
    planner_fn: Callable[..., Any] | None = None,
    executor_fn: Callable[..., Any] | None = None,
    model_fn: ModelFunction | None = None,
) -> CaseResult:
    """Replay a single Study 1 trial in an ephemeral workspace with persist=False."""
    if cases is not None:
        matched = [c for c in cases if c.id == case_id]
        if not matched:
            raise ValueError(f"Unknown case_id: {case_id!r}")
        target_case = matched[0]
    else:
        target_case = _load_cases_from_sibling_module(case_ids=[case_id])[0]

    is_local = profile == PROFILE_LOCAL_OLLAMA
    eff_seed = (seed if seed is not None else DEFAULT_LOCAL_SEEDS[0]) if is_local else None
    trial_id = (
        f"replay:{case_id}:{arm}:s{eff_seed}"
        if is_local
        else f"replay:{case_id}:{arm}:r{trial}"
    )
    cell = ScheduledCell(
        case=target_case,
        arm=arm,
        trial=trial,
        seed=eff_seed,
        seed_control=is_local,
        trial_id=trial_id,
    )
    eff_budget = Study1BudgetConfig.for_mode(budget_mode=budget_mode, profile=profile)
    recorder = EventRecorder(
        context={
            "run_id": "ephemeral_replay",
            "experiment": STUDY1_EXPERIMENT_ID,
            "model_profile": profile,
            "case_id": case_id,
            "strategy": arm,
            "split": target_case.split,
            "trial": trial,
            "trial_id": trial_id,
        }
    )
    local_prof = (
        resolve_local_worker_profile(
            base_url=base_url,
            model_fn=model_fn if (model_fn is not None or planner_fn is not None or executor_fn is not None) else None,
        )
        if is_local
        else None
    )
    return run_study1_cell(
        cell,
        budget_config=eff_budget,
        recorder=recorder,
        local_worker_profile=local_prof,
        codex_runner=codex_runner if not is_local else None,
        workspace_root=workspace_root,
        snapshot_builder=snapshot_builder,
        diagnostics_fn=diagnostics_fn,
        planner_fn=planner_fn,
        executor_fn=executor_fn,
        model_fn=model_fn,
    )


run_experiment = run_study1
