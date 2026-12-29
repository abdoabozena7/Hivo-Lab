"""Shared contracts, frozen prompt templates, and deterministic hashes for Experiment 7.

Experiment 7 tests adaptive natural-language prompt generation (Study 1) and
diagnoses reasoning effort, output format, generation caps, and call timeouts (Study 2)
without modifying Experiments 1-6 or their historical artifacts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from experiments.qualification.cases import WorkspaceCase, canonical_json, sha256

STUDY1_EXPERIMENT_ID = "adaptive_prompting_study1"
STUDY2_EXPERIMENT_ID = "adaptive_prompting_study2"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXP7_RESULTS_DIR = PROJECT_ROOT / "results" / "adaptive_prompting"
EXP7_DB_PATH = EXP7_RESULTS_DIR / "exp7.db"
EXP7_RAW_DIR = EXP7_RESULTS_DIR / "raw"
EXP7_RUNS_DIR = EXP7_RAW_DIR / "runs"
EXP7_ROLLOUTS_DIR = EXP7_RAW_DIR / "rollouts"
EXP7_PACKAGE_DIR = EXP7_RESULTS_DIR / "package"
EXP7_MANIFEST_PATH = Path(__file__).resolve().parent / "manifest.json"

ARM_A_DIRECT = "arm_a_direct"
ARM_B_STATIC = "arm_b_static"
ARM_C_TASK_ONLY = "arm_c_task_only"
ARM_D_CONTEXT_AWARE = "arm_d_context_aware"
ARM_E_STRICT_ORG = "arm_e_strict_org"

STUDY1_ARMS: tuple[str, ...] = (
    ARM_A_DIRECT,
    ARM_B_STATIC,
    ARM_C_TASK_ONLY,
    ARM_D_CONTEXT_AWARE,
    ARM_E_STRICT_ORG,
)
PRIMARY_WORKFLOW_ARMS: tuple[str, ...] = (
    ARM_A_DIRECT,
    ARM_B_STATIC,
    ARM_C_TASK_ONLY,
    ARM_D_CONTEXT_AWARE,
)

PROFILE_FRONTIER_CODEX = "frontier_codex_gpt62sol"
PROFILE_LOCAL_OLLAMA = "local_ollama_gpt_oss_20b"
SUPPORTED_PROFILES: tuple[str, ...] = (PROFILE_FRONTIER_CODEX, PROFILE_LOCAL_OLLAMA)

BUDGET_DOWNSTREAM_MATCHED = "downstream_matched"
BUDGET_TOTAL_MATCHED = "total_matched"
SUPPORTED_BUDGET_MODES: tuple[str, ...] = (BUDGET_DOWNSTREAM_MATCHED, BUDGET_TOTAL_MATCHED)

TASK_CATEGORIES: tuple[str, ...] = (
    "localized_fix",
    "multi_file_contract",
    "independent_workstreams",
    "debugging_regression",
)

FAILURE_STAGE_TAXONOMY: tuple[str, ...] = (
    "enforced_timeout",
    "empty_answer",
    "invalid_plan",
    "worker_failure",
    "failed_integration",
    "failed_verification",
    "infrastructure_unavailable",
)

# Exact frozen reusable instruction for Arm B (verbatim from specification).
STATIC_INSTRUCTION_B = (
    "Complete the task below autonomously. Inspect the repository and its conventions first. "
    "Delegate independent work when useful, coordinate shared interfaces, integrate the changes, "
    "run relevant tests, and correct problems you find. Preserve existing behavior outside the "
    "requested scope. Report what changed, what you verified and any unresolved issues. Ask for "
    "help only when genuinely blocked."
)

# Exact frozen planner prompt for Arm C (verbatim from specification).
PLANNER_PROMPT_TEMPLATE_C = (
    "I have a coding agent that can inspect a repository, edit files, run tests,\n"
    "and delegate work to multiple agents.\n\n"
    "Read my task and write the single best prompt I can paste into that coding\n"
    "agent so it can complete the work correctly with minimal supervision.\n\n"
    "Choose a strategy that fits this particular task. Decide when one agent is\n"
    "enough and when multiple agents would help. Where useful, explain who should\n"
    "own what, what can happen in parallel, what depends on other work, and how\n"
    "to integrate and verify the result. Let the coding agent adapt after it\n"
    "inspects the repository or encounters unexpected evidence.\n\n"
    "Preserve all requirements and constraints. Do not invent repository details.\n"
    "Do not solve the task, write code, or ask me questions.\n"
    "Return only the ready-to-paste prompt in natural language.\n\n"
    "My task follows.\n"
    "{task}"
)

SNAPSHOT_DELIMITER_START = "--- PUBLIC REPOSITORY SNAPSHOT (deterministic, size-capped) ---"
SNAPSHOT_DELIMITER_END = "--- END PUBLIC REPOSITORY SNAPSHOT ---"
SNAPSHOT_MAX_BYTES = 4096
SNAPSHOT_RULE_ID = "lexicographic_tree_ast_and_head_4096b_v1"

# Common runtime system instructions kept identical across Arms A-D within each profile.
LOCAL_EXECUTOR_COMMON_SYSTEM = (
    "You are an autonomous coding agent working in an isolated repository workspace. "
    "You can inspect files, edit files, run pytest via run_tests, and delegate bounded subtasks "
    "to fresh specialist agents via delegate_agent when helpful, or work directly when one agent "
    "is sufficient. Preserve read-only modules and existing behavior outside the requested scope. "
    "Call submit_final when finished."
)

FRONTIER_EXECUTOR_COMMON_FLAGS_ID = "codex_exec_isolated_multi_agent_v2_no_host_skills_v1"
FRONTIER_PLANNER_COMMON_FLAGS_ID = "codex_exec_isolated_toolless_readonly_no_host_skills_v1"


def format_arm_b_input(task: str) -> str:
    """Format Arm B (Static) downstream coding agent prompt."""
    return f"{STATIC_INSTRUCTION_B}\n\n{task}"


def format_planner_c_input(task: str) -> str:
    """Format Arm C (Task-only adaptive) planner input using exact placeholder replacement."""
    if "{task}" not in PLANNER_PROMPT_TEMPLATE_C:
        raise ValueError("PLANNER_PROMPT_TEMPLATE_C is missing the {task} placeholder")
    return PLANNER_PROMPT_TEMPLATE_C.replace("{task}", task, 1)


def format_planner_d_input(task: str, snapshot_text: str) -> str:
    """Format Arm D (Context-aware adaptive) planner input with delimited public snapshot."""
    base = format_planner_c_input(task)
    return f"{base}\n\n{SNAPSHOT_DELIMITER_START}\n{snapshot_text}\n{SNAPSHOT_DELIMITER_END}"


def verify_verbatim_handoff(
    planner_visible_output: str,
    executor_user_input: str,
    *,
    original_task: str | None = None,
) -> dict[str, Any]:
    """Byte-for-byte check that the executor received the planner's exact visible output."""
    planner_bytes = planner_visible_output.encode("utf-8")
    executor_bytes = executor_user_input.encode("utf-8")
    exact_match = planner_bytes == executor_bytes
    second_copy_appended = False
    if original_task and not exact_match and original_task in executor_user_input:
        second_copy_appended = executor_user_input != planner_visible_output
    return {
        "planner_visible_bytes": len(planner_bytes),
        "executor_user_bytes": len(executor_bytes),
        "planner_visible_sha256": sha256(planner_visible_output),
        "executor_user_sha256": sha256(executor_user_input),
        "exact_byte_match": exact_match,
        "second_task_copy_appended": second_copy_appended,
    }


@dataclass(frozen=True)
class AdaptiveTaskSpec:
    """Task fixture specification for Experiment 7."""

    id: str
    split: str  # "dev" | "held_out"
    category: str  # one of TASK_CATEGORIES
    title: str
    task: str
    source_files: dict[str, str]
    editable_files: tuple[str, ...]
    gold_files: dict[str, str]
    public_test_content: str
    hidden_test_content: str
    requirement_markers: dict[str, tuple[str, ...]]
    edit_regions: dict[str, tuple[str, str]] = field(default_factory=dict)
    public_test_path: str = "test_public.py"
    hidden_test_path: str = "test_hidden.py"
    capability_id: str = "Q07"
    public_smoke_only: bool = False
    deliberate_public_fail_recovery: bool = False
    expected_delegation_regime: str = "single_sufficient"  # "single_sufficient" | "optional_specialist" | "parallel_workstreams"

    @property
    def agent_files(self) -> dict[str, str]:
        files = dict(self.source_files)
        if self.public_test_content:
            files[self.public_test_path] = self.public_test_content
        return files

    def to_workspace_case(self) -> WorkspaceCase:
        spans = {
            path: (1, max(1, len(self.source_files[path].splitlines())))
            for path in self.editable_files
            if path in self.source_files
        }
        return WorkspaceCase(
            case_id=self.id,
            capability_id=self.capability_id,
            split=self.split,
            category=self.category,
            title=self.title,
            task=self.task,
            source_files=dict(self.source_files),
            editable_files=tuple(self.editable_files),
            relevant_spans=spans,
            edit_regions=dict(self.edit_regions),
            public_initially_green=self.public_smoke_only,
            public_test_path=self.public_test_path,
            public_test_content=self.public_test_content,
            hidden_test_path=self.hidden_test_path,
            hidden_test_content=self.hidden_test_content,
            gold_files=dict(self.gold_files),
        )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "split": self.split,
            "category": self.category,
            "title": self.title,
            "task": self.task,
            "editable_files": list(self.editable_files),
            "public_files": sorted(self.agent_files),
            "requirement_ids": sorted(self.requirement_markers),
            "public_smoke_only": self.public_smoke_only,
            "deliberate_public_fail_recovery": self.deliberate_public_fail_recovery,
            "expected_delegation_regime": self.expected_delegation_regime,
            "edit_regions": {k: list(v) for k, v in self.edit_regions.items()},
        }


@dataclass(frozen=True)
class SnapshotArtifact:
    """Deterministic, size-capped public repository snapshot for Arm D."""

    rule_id: str
    text: str
    byte_length: int
    max_bytes: int
    sha256: str
    included_files: tuple[str, ...]
    truncated_files: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PromptDiagnostics:
    """Deterministic quality diagnostics on a generated planner prompt (Arms C and D)."""

    requirement_ids: tuple[str, ...]
    preserved_requirements: tuple[str, ...]
    lost_requirements: tuple[str, ...]
    lost_requirements_count: int
    requirement_coverage_rate: float
    invented_identifiers: tuple[str, ...]
    invented_constraints_count: int
    has_verification_steps: bool
    missing_verification_steps: bool
    proposes_delegation: bool
    proposed_agent_count_hint: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PlanRubricScore:
    """Format-independent 6-criterion plan quality rubric for Study 2."""

    format_kind: str  # "natural_language" | "strict_json"
    requirement_preservation: bool
    appropriate_delegation: bool
    dependencies: bool
    integration: bool
    verification: bool
    recovery: bool
    rubric_score: int
    semantically_useful: bool
    execution_could_begin: bool
    json_syntax_valid: bool | None = None
    json_admitted: bool | None = None
    json_error_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class HandoffAuditRecord:
    """Full provenance of planner input, visible answer, and executor handoff."""

    arm: str
    planner_input: str | None
    planner_input_sha256: str | None
    planner_visible_output: str | None
    planner_visible_sha256: str | None
    executor_user_input: str
    executor_user_sha256: str
    common_runtime_instructions: str
    common_runtime_sha256: str
    exact_byte_match: bool | None
    second_task_copy_appended: bool
    snapshot: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def prompt_template_hashes() -> dict[str, str]:
    """Cryptographic pins of all frozen Experiment 7 prompt templates."""
    return {
        "static_instruction_b_sha256": sha256(STATIC_INSTRUCTION_B),
        "planner_prompt_c_sha256": sha256(PLANNER_PROMPT_TEMPLATE_C),
        "local_executor_system_sha256": sha256(LOCAL_EXECUTOR_COMMON_SYSTEM),
        "snapshot_rule_id": SNAPSHOT_RULE_ID,
        "snapshot_max_bytes": str(SNAPSHOT_MAX_BYTES),
        "canonical_bundle_sha256": sha256(
            canonical_json(
                {
                    "b": STATIC_INSTRUCTION_B,
                    "c": PLANNER_PROMPT_TEMPLATE_C,
                    "local_system": LOCAL_EXECUTOR_COMMON_SYSTEM,
                    "snapshot_rule": SNAPSHOT_RULE_ID,
                    "snapshot_max_bytes": SNAPSHOT_MAX_BYTES,
                }
            )
        ),
    }
