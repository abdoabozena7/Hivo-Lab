"""Planner and executor implementations for Experiment 7 (Study 1).

Implements:
- Five Study 1 arms (ARM_A_DIRECT, ARM_B_STATIC, ARM_C_TASK_ONLY,
  ARM_D_CONTEXT_AWARE, ARM_E_STRICT_ORG) across Local Ollama and Frontier Codex.
- Verbatim byte-for-byte planner -> executor handoff verification with zero
  prompt cleanup, zero task duplication, and strict failure staging on timeout
  or empty planner answers.
- LocalDelegatingCodingAgent: gpt-oss:20b native tool loop with bounded depth-1
  sequential specialist delegation (`delegate_agent`) sharing one BudgetLedger.
- FrontierCodexRunner: isolated per-invocation Codex CLI sandbox with host
  skills disabled, scrubbed environment, empty-directory toolless planner, and
  multi_agent_v2 rollout telemetry extraction.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
import difflib
from http.client import HTTPException
import inspect
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
from typing import Any, Callable
import uuid

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

from core.models import DEFAULT_OLLAMA_URL, ModelConfig, ModelResponse
from core.observability import redact_secrets, snapshot_workspace_files
from core.runner import EventRecorder
from core.tools import (
    IGNORED_DIRS,
    TOOL_SPECS,
    ToolResult,
    ToolSpec,
    execute_tool,
    materialize_files,
)
from experiments.organization_design.cases import PLANNING_WORKER, decode_final_object
from experiments.organization_design.engine import (
    FINAL_ONLY_INSTRUCTION,
    OrganizationExecutor,
    PinnedTransport,
    _bounded,
    _matches,
    execute_organization,
    new_trace,
    render_source,
    render_sources,
    repair_edit_anchor,
    reserve_input_tokens,
)
from experiments.organization_design.experiment import _EXECUTION_PATTERNS, _ORG_TEMPLATE
from experiments.organization_design.schema import (
    ORGANIZATION_TOOLS,
    OrganizationSpec,
    ValidationResult,
    validate_organization,
)
from experiments.qualification.cases import WorkspaceCase, canonical_json, sha256
from experiments.qualification.experiment import (
    BudgetLedger,
    ModelFunction,
    ModelProfile,
    _model_error,
    _relative_path,
    _strip_json_fence,
    _tracked_file,
    inspect_workspace,
    resolve_model_profile,
    run_fixture_pytest,
)

from .types import (
    ARM_A_DIRECT,
    ARM_B_STATIC,
    ARM_C_TASK_ONLY,
    ARM_D_CONTEXT_AWARE,
    ARM_E_STRICT_ORG,
    FRONTIER_EXECUTOR_COMMON_FLAGS_ID,
    FRONTIER_PLANNER_COMMON_FLAGS_ID,
    LOCAL_EXECUTOR_COMMON_SYSTEM,
    PROJECT_ROOT,
    PROFILE_FRONTIER_CODEX,
    PROFILE_LOCAL_OLLAMA,
    SNAPSHOT_MAX_BYTES,
    SNAPSHOT_RULE_ID,
    STUDY1_ARMS,
    AdaptiveTaskSpec,
    HandoffAuditRecord,
    PromptDiagnostics,
    SnapshotArtifact,
    format_arm_b_input,
    format_planner_c_input,
    format_planner_d_input,
    verify_verbatim_handoff,
)

LOCAL_MODEL_NAME = "gpt-oss:20b"
FRONTIER_MODEL_NAME = "gpt-6.2-sol"
LOCAL_NUM_CTX = 16384
LOCAL_EXTRA_OPTIONS: dict[str, Any] = {"num_gpu": 10, "use_mmap": True}
LOCAL_EXECUTOR_PER_CALL_TOKENS = 1536
LOCAL_PLANNER_MAX_TOKENS = 2048
LOCAL_PLANNER_TIMEOUT_SECONDS = 120.0
LOCAL_ORG_PLANNER_TIMEOUT_SECONDS = 180.0
FRONTIER_PLANNER_TIMEOUT_SECONDS = 120.0
FRONTIER_EXECUTOR_TIMEOUT_SECONDS = 240.0

SYSTEM_SKILL_NAMES: tuple[str, ...] = (
    "imagegen",
    "openai-docs",
    "review-agent",
    "skill-creator",
    "skill-installer",
)

DELEGATE_AGENT_SPEC = ToolSpec(
    name="delegate_agent",
    description=(
        "Spawn a fresh, isolated specialist subagent to handle a bounded subtask sequentially "
        "against the workspace. Specialists cannot delegate further."
    ),
    parameters={
        "type": "object",
        "properties": {
            "role": {
                "type": "string",
                "description": "Specialist role name (e.g., investigator, implementer, reviewer).",
            },
            "subtask": {
                "type": "string",
                "description": "Self-contained instructions and acceptance checks for the specialist.",
            },
            "target_files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of editable relative file paths the specialist may modify.",
            },
            "read_only": {
                "type": "boolean",
                "description": "If true, omit edit_file so the specialist is strictly read-only.",
            },
            "max_turns": {
                "type": "integer",
                "description": "Maximum turns for the specialist (clamped to 1..8, default 5).",
            },
        },
        "required": ["role", "subtask"],
        "additionalProperties": False,
    },
)

SUBMIT_FINAL_SPEC = ToolSpec(
    name="submit_final",
    description="Finish the task and report what changed, what was verified, and any unresolved issues.",
    parameters={
        "type": "object",
        "properties": {
            "summary": {
                "type": "string",
                "description": "Concise summary of changes and verification results.",
            },
            "result_json": {
                "type": "string",
                "description": "Optional JSON object string.",
            },
            "success": {
                "type": "boolean",
                "description": "Optional completion status.",
            },
        },
        "required": [],
        "additionalProperties": True,
    },
)

EXP7_TOOL_SPECS: dict[str, ToolSpec] = {
    **TOOL_SPECS,
    "delegate_agent": DELEGATE_AGENT_SPEC,
    "submit_final": SUBMIT_FINAL_SPEC,
}

PARENT_TOOL_NAMES: tuple[str, ...] = (
    "list_files",
    "read_file",
    "edit_file",
    "run_tests",
    "delegate_agent",
    "submit_final",
)
CHILD_WRITABLE_TOOL_NAMES: tuple[str, ...] = (
    "list_files",
    "read_file",
    "edit_file",
    "run_tests",
    "submit_final",
)
CHILD_READONLY_TOOL_NAMES: tuple[str, ...] = (
    "list_files",
    "read_file",
    "run_tests",
    "submit_final",
)

_HELP_REQUEST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:could you|can you|would you|please)\s+(?:clarify|confirm|specify|provide|let me know|tell me)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:need clarification|genuinely blocked|cannot proceed without|need more information|"
        r"awaiting your confirmation|which approach would you prefer|do you want me to)\b",
        re.IGNORECASE,
    ),
)

_PYTEST_CMD_RE = re.compile(r"\b(?:pytest|py\.test|unittest)\b", re.IGNORECASE)


def as_workspace_case(case: AdaptiveTaskSpec | WorkspaceCase) -> WorkspaceCase:
    """Convert AdaptiveTaskSpec or WorkspaceCase into a clean WorkspaceCase."""
    if isinstance(case, WorkspaceCase):
        if not isinstance(case.relevant_spans, dict):
            return replace(case, relevant_spans={})
        return case
    try:
        ws = case.to_workspace_case()
        if not isinstance(ws.relevant_spans, dict):
            ws = replace(ws, relevant_spans={})
        return ws
    except TypeError:
        return WorkspaceCase(
            case_id=case.id,
            title=case.title,
            task=case.task,
            split=case.split,
            category=case.category,
            capability_id=getattr(case, "capability_id", "Q07"),
            source_files=dict(case.source_files),
            editable_files=tuple(case.editable_files),
            public_test_path=getattr(case, "public_test_path", "test_public.py"),
            public_test_content=getattr(case, "public_test_content", ""),
            hidden_test_path=getattr(case, "hidden_test_path", "test_hidden.py"),
            hidden_test_content=getattr(case, "hidden_test_content", ""),
            gold_files=dict(getattr(case, "gold_files", {})),
            edit_regions=dict(getattr(case, "edit_regions", {})),
            relevant_spans={},
        )


def set_protected_files_readonly(workspace: Path, protected_paths: Iterable[str]) -> list[str]:
    """Mark protected non-editable source files read-only on the host filesystem."""
    applied: list[str] = []
    root = workspace.resolve()
    for raw_rel in sorted(set(protected_paths)):
        rel = _relative_path(raw_rel)
        if rel is None:
            continue
        target = root / rel
        if target.is_file() and not target.is_symlink():
            try:
                os.chmod(target, stat.S_IREAD)
                applied.append(rel)
            except OSError:
                pass
    return applied


def restore_tree_writable(root: Path) -> None:
    """Restore write permissions on non-link files/directories under root before cleanup."""
    if not root.exists() or root.is_symlink():
        return
    if hasattr(root, "is_junction") and root.is_junction():  # type: ignore[attr-defined]
        return
    try:
        os.chmod(root, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in dirnames:
            dpath = base / dname
            if dpath.is_symlink() or (hasattr(dpath, "is_junction") and dpath.is_junction()):  # type: ignore[attr-defined]
                continue
            kept_dirs.append(dname)
            try:
                os.chmod(dpath, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            except OSError:
                pass
        dirnames[:] = kept_dirs
        for fname in filenames:
            fpath = base / fname
            if fpath.is_symlink():
                continue
            try:
                os.chmod(fpath, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass


def rmtree_force_writable(path: Path) -> None:
    """Remove a directory tree safely on Windows even when protected files are S_IREAD."""
    if not path.exists():
        return
    restore_tree_writable(path)

    def _onerror(func: Callable[..., Any], failed_path: str, _exc_info: Any) -> None:
        try:
            os.chmod(failed_path, stat.S_IWRITE | stat.S_IREAD)
            func(failed_path)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


def clean_python_caches(workspace: Path) -> list[str]:
    """Remove standard Python/pytest bytecode cache directories before sealed inspection."""
    removed: list[str] = []
    if not workspace.exists():
        return removed
    root = workspace.resolve()
    cache_dir_names = {"__pycache__", ".pytest_cache"}
    for item in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        try:
            rel = item.relative_to(root).as_posix()
        except ValueError:
            continue
        if item.is_symlink():
            continue
        if item.is_dir() and item.name in cache_dir_names:
            shutil.rmtree(item, ignore_errors=True)
            removed.append(rel)
        elif item.is_file() and item.suffix in {".pyc", ".pyo"}:
            item.unlink(missing_ok=True)
            removed.append(rel)
    return sorted(removed)


def detect_help_request(
    text: str,
    *,
    completed_edits: bool = False,
    claimed_blocked: bool = False,
) -> bool:
    """Return True if final output asks the user a clarifying question without completing."""
    if claimed_blocked:
        return True
    stripped = (text or "").strip()
    if not stripped:
        return False
    if any(pattern.search(stripped) for pattern in _HELP_REQUEST_PATTERNS):
        if not completed_edits or "?" in stripped:
            return True
    if not completed_edits and stripped.endswith("?"):
        return True
    return False


def _ast_outline(path: str, content: str) -> str:
    if not path.endswith(".py"):
        return ""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return "  symbols: <syntax_error>"
    symbols: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            symbols.append(f"def {node.name}({', '.join(args)})")
        elif isinstance(node, ast.ClassDef):
            methods = [
                n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            suffix = f" [{', '.join(methods[:6])}]" if methods else ""
            symbols.append(f"class {node.name}{suffix}")
    return f"  symbols: {'; '.join(symbols)}" if symbols else ""


def build_fallback_public_snapshot(
    case: AdaptiveTaskSpec | WorkspaceCase,
    *,
    max_bytes: int = SNAPSHOT_MAX_BYTES,
) -> SnapshotArtifact:
    """Deterministic, public-only snapshot fallback when .cases is not yet imported."""
    public_files = dict(sorted(case.agent_files.items()))
    editable = set(case.editable_files)
    tree_lines = ["Public files:"]
    for rel_path in sorted(public_files):
        tag = "editable" if rel_path in editable else "read-only"
        line_count = len(public_files[rel_path].splitlines())
        tree_lines.append(f"- {rel_path} ({tag}, {line_count} lines)")
        outline = _ast_outline(rel_path, public_files[rel_path])
        if outline:
            tree_lines.append(outline)

    sections: list[str] = ["\n".join(tree_lines)]
    included: list[str] = []
    truncated: list[str] = []

    current_text = sections[0]
    for rel_path, content in sorted(public_files.items()):
        lines = content.splitlines()
        head_lines = lines[:25]
        was_truncated = len(lines) > 25
        snippet = "\n".join(head_lines)
        block = f"\n\n# {rel_path}\n{snippet}"
        if was_truncated:
            block += "\n# ... (truncated)"
        candidate = current_text + block
        if len(candidate.encode("utf-8")) <= max_bytes:
            current_text = candidate
            included.append(rel_path)
            if was_truncated:
                truncated.append(rel_path)
        else:
            remaining = max_bytes - len(current_text.encode("utf-8"))
            header = f"\n\n# {rel_path}\n"
            if remaining > len(header.encode("utf-8")) + 24:
                budget = remaining - len(header.encode("utf-8")) - len("\n# ... (truncated)")
                clipped = snippet.encode("utf-8")[: max(0, budget)].decode("utf-8", errors="ignore")
                if clipped.strip():
                    current_text = current_text + header + clipped + "\n# ... (truncated)"
                    included.append(rel_path)
            truncated.append(rel_path)

    encoded = current_text.encode("utf-8")
    if len(encoded) > max_bytes:
        current_text = encoded[:max_bytes].decode("utf-8", errors="ignore")
        encoded = current_text.encode("utf-8")

    return SnapshotArtifact(
        rule_id=SNAPSHOT_RULE_ID,
        text=current_text,
        byte_length=len(encoded),
        max_bytes=max_bytes,
        sha256=sha256(current_text),
        included_files=tuple(dict.fromkeys(included)),
        truncated_files=tuple(dict.fromkeys(truncated)),
    )


def resolve_public_snapshot(
    case: AdaptiveTaskSpec | WorkspaceCase,
    *,
    snapshot_builder: Callable[..., SnapshotArtifact] | None = None,
) -> SnapshotArtifact:
    """Build deterministic public snapshot via injected builder, .cases.build_public_snapshot, or fallback."""
    builder = snapshot_builder
    if builder is None:
        try:
            from .cases import build_public_snapshot as cases_snapshot_builder  # type: ignore[import-not-found]

            builder = cases_snapshot_builder
        except (ImportError, AttributeError):
            builder = build_fallback_public_snapshot
    snap = builder(case)
    if isinstance(snap, SnapshotArtifact):
        return snap
    if isinstance(snap, dict):
        return SnapshotArtifact(**snap)
    raise TypeError(f"snapshot_builder must return SnapshotArtifact, got {type(snap)!r}")


def fallback_analyze_generated_prompt(
    case: AdaptiveTaskSpec | WorkspaceCase,
    prompt_text: str,
) -> PromptDiagnostics:
    """Deterministic prompt diagnostics fallback matching types.PromptDiagnostics."""
    markers_map: dict[str, tuple[str, ...]] = getattr(case, "requirement_markers", None) or {}
    req_ids = tuple(sorted(markers_map))
    lower_prompt = prompt_text.lower()
    preserved: list[str] = []
    lost: list[str] = []
    for req_id in req_ids:
        markers = markers_map.get(req_id) or ()
        if not markers or any(m.lower() in lower_prompt for m in markers if m):
            preserved.append(req_id)
        else:
            lost.append(req_id)

    coverage = round(len(preserved) / len(req_ids), 4) if req_ids else 1.0

    known_corpus = "\n".join([case.task, *case.agent_files.keys(), *case.agent_files.values()])
    known_tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_./-]*", known_corpus))
    backticked = re.findall(r"`([A-Za-z_][A-Za-z0-9_]*(?:\.py|\(\)))`", prompt_text)
    invented: list[str] = []
    for item in backticked:
        bare = item.removesuffix("()")
        if bare not in known_tokens and item not in known_tokens and bare not in {"pytest", "test_public.py"}:
            if item not in invented:
                invented.append(item)

    has_verification = bool(
        re.search(r"\b(?:pytest|test_public|run_tests|run\s+.*tests?|verify|verification)\b", lower_prompt)
    )
    proposes_delegation = bool(
        re.search(
            r"\b(?:delegate|delegate_agent|subagent|sub-agent|specialist|parallel\s+agents?|"
            r"multiple\s+agents?|workstreams?)\b",
            lower_prompt,
        )
    )
    agent_hint = 1
    if proposes_delegation:
        count_match = re.search(r"\b([2-6])\s+(?:agents?|specialists?|subagents?|workers?)\b", lower_prompt)
        agent_hint = int(count_match.group(1)) if count_match else 2

    return PromptDiagnostics(
        requirement_ids=req_ids,
        preserved_requirements=tuple(preserved),
        lost_requirements=tuple(lost),
        lost_requirements_count=len(lost),
        requirement_coverage_rate=coverage,
        invented_identifiers=tuple(invented),
        invented_constraints_count=len(invented),
        has_verification_steps=has_verification,
        missing_verification_steps=not has_verification,
        proposes_delegation=proposes_delegation,
        proposed_agent_count_hint=agent_hint,
    )


def resolve_prompt_diagnostics(
    case: AdaptiveTaskSpec | WorkspaceCase,
    prompt_text: str,
    *,
    diagnostics_fn: Callable[..., PromptDiagnostics] | None = None,
) -> PromptDiagnostics:
    """Run analyze_generated_prompt via injected function, sibling module, or deterministic fallback."""
    fn = diagnostics_fn
    if fn is None:
        for mod_name in (".cases", ".diagnostics", ".analysis", ".rubric"):
            try:
                module = __import__(f"{__package__}{mod_name}", fromlist=["analyze_generated_prompt"])
                candidate = getattr(module, "analyze_generated_prompt", None)
                if callable(candidate):
                    fn = candidate
                    break
            except ImportError:
                continue
    if fn is None:
        return fallback_analyze_generated_prompt(case, prompt_text)

    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        params = []

    if len(params) >= 2 and params[0].name in {"prompt", "prompt_text", "generated_prompt", "text"}:
        diag = fn(prompt_text, case)
    else:
        diag = fn(case, prompt_text)

    if isinstance(diag, PromptDiagnostics):
        return diag
    if isinstance(diag, dict):
        return PromptDiagnostics(**diag)
    raise TypeError(f"analyze_generated_prompt must return PromptDiagnostics, got {type(diag)!r}")


@dataclass
class PlannerRunResult:
    """Observable outcome of a single planner call."""

    ok: bool
    visible_output: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_input_tokens: int | None = None
    latency_ms: float = 0.0
    wall_duration_ms: float = 0.0
    timed_out: bool = False
    empty_output: bool = False
    planner_isolation_verified: bool = True
    stop_reason: str | None = None
    error: str | None = None
    error_type: str | None = None
    missing_reason: str | None = None
    model: str = ""
    provider: str = ""
    raw_call: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)

    def to_metrics_dict(self) -> dict[str, Any]:
        return {
            "ran": True,
            "ok": self.ok,
            "model": self.model,
            "provider": self.provider,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": round(self.latency_ms, 2),
            "wall_duration_ms": round(self.wall_duration_ms, 2),
            "timed_out": self.timed_out,
            "empty_output": self.empty_output,
            "planner_isolation_verified": self.planner_isolation_verified,
            "stop_reason": self.stop_reason,
            "error": self.error,
            "error_type": self.error_type,
            "missing_reason": self.missing_reason,
        }


@dataclass
class AutonomyTelemetry:
    """Supervision and delegation telemetry across local and frontier runs."""

    subagents_spawned: int = 0
    total_agents_active: int = 1
    logical_delegations: int = 0
    physical_concurrency: str = "sequential_1gpu"
    handoffs_count: int = 0
    revisions_count: int = 0
    automated_repairs_count: int = 0
    help_requests_count: int = 0
    human_interventions: int = 0
    delegation_events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExecutorRunResult:
    """Observable outcome of downstream coding execution."""

    ok: bool
    final_output: str = ""
    final_json: dict[str, Any] | None = None
    claimed_success: bool | None = None
    input_tokens: int | None = 0
    output_tokens: int | None = 0
    reasoning_tokens: int | None = 0
    cached_input_tokens: int | None = 0
    wall_duration_ms: float = 0.0
    turns_used: int = 0
    tool_calls_count: int = 0
    syntax_valid: bool | None = None
    tool_execution_ok: bool | None = None
    timed_out: bool = False
    stop_reason: str | None = None
    missing_reason: str | None = None
    error: str | None = None
    execution_mode: str = "local_delegating_agent"
    autonomy: AutonomyTelemetry = field(default_factory=AutonomyTelemetry)
    calls: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)

    def to_metrics_dict(self) -> dict[str, Any]:
        return {
            "ran": True,
            "ok": self.ok,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "total_tokens": self.total_tokens,
            "wall_duration_ms": round(self.wall_duration_ms, 2),
            "turns_used": self.turns_used,
            "tool_calls_count": self.tool_calls_count,
            "timed_out": self.timed_out,
            "stop_reason": self.stop_reason,
            "missing_reason": self.missing_reason,
            "execution_mode": self.execution_mode,
            "error": self.error,
        }


@dataclass
class ArmExecutionOutcome:
    """Unified planner + handoff + executor result before sealed evaluation."""

    arm: str
    profile: str
    handoff_audit: HandoffAuditRecord
    planner_result: PlannerRunResult | None = None
    executor_result: ExecutorRunResult | None = None
    prompt_diagnostics: PromptDiagnostics | None = None
    organization_trace: dict[str, Any] | None = None
    pre_eval_failure_stage: str | None = None
    missing_reason: str | None = None
    executor_skipped: bool = False


class Exp7OrganizationExecutor(OrganizationExecutor):
    """OrganizationExecutor honoring 16384 context for gpt-oss:20b without touching engine.py."""

    def _config(self, profile: ModelProfile, effort: str | None) -> ModelConfig:
        default_ctx = LOCAL_NUM_CTX if profile.model == LOCAL_MODEL_NAME else 4096
        context = self.contexts.get(profile.model, default_ctx)
        return replace(
            profile.config(
                api_key=self.api_key,
                num_ctx=context,
                seed=self.seed,
                temperature=self.temperature,
            ),
            reasoning_effort=effort,
            extra_options=dict(profile.extra_options) or None,
        )


def resolve_local_worker_profile(
    *,
    model: str = LOCAL_MODEL_NAME,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_URL,
    reasoning_effort: str = "low",
    num_ctx: int = LOCAL_NUM_CTX,
    extra_options: dict[str, Any] | None = None,
    model_fn: ModelFunction | None = None,
) -> ModelProfile:
    """Resolve the local Ollama profile, skipping live /api/tags probing when model_fn is injected."""
    merged_extra = {**LOCAL_EXTRA_OPTIONS, **(extra_options or {})}
    profile = resolve_model_profile(
        model,
        provider,
        base_url,
        check_installation=model_fn is None,
        reasoning_effort=reasoning_effort,
        extra_options=merged_extra,
        min_max_tokens=256,
        num_ctx=num_ctx,
    )
    clean_opts = {
        k: v
        for k, v in (profile.extra_options or merged_extra).items()
        if k not in {"num_ctx", "num_predict", "temperature", "seed"}
    }
    if provider == "ollama":
        clean_opts.setdefault("num_gpu", 10)
        clean_opts.setdefault("use_mmap", True)
    return replace(profile, extra_options=clean_opts, reasoning_effort=reasoning_effort)


def _validate_exp7_tool_args(spec: ToolSpec, arguments: Any) -> str | None:
    if not isinstance(arguments, dict):
        return "Tool arguments must be a JSON object."
    props = spec.parameters.get("properties", {})
    required = spec.parameters.get("required", [])
    for key in required:
        if key not in arguments:
            return f"Missing required argument '{key}'."
    if spec.parameters.get("additionalProperties") is False:
        unknown = [k for k in arguments if k not in props]
        if unknown:
            return f"Unexpected argument(s): {', '.join(unknown)}."
    for key, val in arguments.items():
        if val is None and key not in required:
            continue
        prop = props.get(key) or {}
        expected = prop.get("type")
        if expected == "string":
            if not isinstance(val, str):
                return f"Argument '{key}' must be a string."
            if key in {"role", "subtask", "path"} and not val.strip():
                return f"Argument '{key}' must be a non-empty string."
        elif expected == "integer":
            if not isinstance(val, int) or isinstance(val, bool):
                return f"Argument '{key}' must be an integer."
        elif expected == "boolean":
            if not isinstance(val, bool):
                return f"Argument '{key}' must be a boolean."
        elif expected == "array":
            if not isinstance(val, list):
                return f"Argument '{key}' must be an array."
            item_type = (prop.get("items") or {}).get("type")
            if item_type == "string" and any(not isinstance(item, str) for item in val):
                return f"Argument '{key}' items must all be strings."
    return None


def _build_openai_tools(tool_names: tuple[str, ...]) -> list[dict[str, Any]]:
    return [EXP7_TOOL_SPECS[name].to_openai_tool() for name in tool_names]


def _parse_call_object(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError("Tool arguments must decode to a JSON object.")
        return parsed
    raise ValueError("Tool arguments must be a JSON object or JSON string.")


@dataclass
class _ParsedTurnActions:
    kind: str  # "tools" | "final" | "text_only" | "error"
    calls: list[dict[str, Any]] = field(default_factory=list)
    final_json: dict[str, Any] | None = None
    final_text: str = ""
    error: str | None = None


def _decode_agent_turn(response: ModelResponse) -> _ParsedTurnActions:
    """Decode native tool calls, CALL/FINAL fallback, or natural-language final response."""
    if response.tool_calls:
        parsed_calls: list[dict[str, Any]] = []
        for idx, raw in enumerate(response.tool_calls):
            fn = raw.get("function") if isinstance(raw, dict) else None
            name = fn.get("name") if isinstance(fn, dict) else None
            if not isinstance(name, str) or not name:
                return _ParsedTurnActions(kind="error", error="Invalid native tool call envelope.")
            try:
                args = _parse_call_object(fn.get("arguments", {}))
            except (ValueError, json.JSONDecodeError) as exc:
                return _ParsedTurnActions(kind="error", error=f"Malformed JSON arguments for '{name}': {exc}")
            call_id = raw.get("id") if isinstance(raw.get("id"), str) and raw.get("id") else f"call_{idx}"
            parsed_calls.append({"id": call_id, "name": name, "arguments": args, "raw": raw})
        return _ParsedTurnActions(kind="tools", calls=parsed_calls)

    content = (response.content or "").strip()
    if not content:
        return _ParsedTurnActions(kind="error", error="Empty model response with no tool call.")

    unwrapped = _strip_json_fence(content)
    prefix, sep, tail = unwrapped.partition(" ")
    if prefix == "FINAL" and sep:
        try:
            obj = _parse_call_object(_strip_json_fence(tail))
            return _ParsedTurnActions(kind="final", final_json=obj, final_text=content)
        except (ValueError, json.JSONDecodeError):
            return _ParsedTurnActions(kind="final", final_json=None, final_text=tail.strip())

    if prefix == "CALL" and sep:
        match = re.fullmatch(r"([a-z_][a-z_0-9]*)\s+(.+)", tail.lstrip(), flags=re.DOTALL)
        if match:
            try:
                args = _parse_call_object(_strip_json_fence(match.group(2)))
                return _ParsedTurnActions(
                    kind="tools",
                    calls=[{"id": "call_0", "name": match.group(1), "arguments": args, "raw": None}],
                )
            except (ValueError, json.JSONDecodeError) as exc:
                return _ParsedTurnActions(kind="error", error=f"Malformed CALL arguments: {exc}")

    return _ParsedTurnActions(kind="text_only", final_text=response.content)


class LocalDelegatingCodingAgent:
    """Shared local gpt-oss:20b executor for Arms A-D with sequential depth-1 delegation."""

    def __init__(
        self,
        case: AdaptiveTaskSpec | WorkspaceCase,
        workspace: Path,
        *,
        budget: BudgetLedger,
        profile: ModelProfile,
        recorder: EventRecorder,
        seed: int = 42,
        temperature: float = 0.0,
        num_ctx: int = LOCAL_NUM_CTX,
        api_key: str | None = None,
        model_fn: ModelFunction | None = None,
        monitor: Any = None,
    ) -> None:
        self.raw_case = case
        self.case = as_workspace_case(case)
        self.workspace = workspace.resolve()
        self.budget = budget
        self.profile = profile
        self.recorder = recorder
        self.seed = seed
        self.temperature = temperature
        self.num_ctx = num_ctx
        self.api_key = api_key
        self.model_fn: ModelFunction = model_fn if model_fn is not None else PinnedTransport()
        self.monitor = monitor

        self.protected_source_files: set[str] = set(self.case.source_files) - set(self.case.editable_files)
        self.forbidden_test_paths: set[str] = {
            self.case.hidden_test_path,
            "test_hidden.py",
        }
        editable = set(self.case.editable_files) - self.protected_source_files - self.forbidden_test_paths
        if self.case.public_test_path and self.case.public_test_content:
            editable.add(self.case.public_test_path)
        self.parent_edit_scope: set[str] = editable
        self.read_scope: set[str] = set(self.case.agent_files) | editable

        self.calls: list[dict[str, Any]] = []
        self.tool_outcomes: list[bool] = []
        self.syntax_seen = False
        self.last_error: str | None = None
        self.missing_reason: str | None = None
        self.timed_out = False
        self.claimed_success: bool | None = None
        self.final_output = ""
        self.final_json: dict[str, Any] | None = None

        self.edited_files_seen: set[str] = set()
        self.failed_test_pending = False
        self.failed_check_pending = False
        self.last_test_passed = False

        self.autonomy = AutonomyTelemetry(
            subagents_spawned=0,
            total_agents_active=1,
            logical_delegations=0,
            physical_concurrency="sequential_1gpu",
            handoffs_count=0,
            revisions_count=0,
            automated_repairs_count=0,
            help_requests_count=0,
            human_interventions=0,
            delegation_events=[],
        )

    def _phase(self, phase: str) -> None:
        if self.monitor is not None:
            self.monitor.set_phase(phase)

    def _model_config(self, *, max_tokens: int, timeout_seconds: float) -> ModelConfig:
        base = self.profile.config(
            api_key=self.api_key,
            num_ctx=self.num_ctx,
            seed=self.seed,
            temperature=self.temperature,
        )
        return replace(
            base,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            reasoning_effort=self.profile.reasoning_effort,
            extra_options=dict(self.profile.extra_options) or None,
        )

    def _call_model_bounded(
        self,
        base_messages: list[dict[str, Any]],
        turn_groups: list[list[dict[str, Any]]],
        *,
        tools: list[dict[str, Any]],
        agent_label: str,
        parent_event_id: str | None,
    ) -> tuple[ModelResponse | None, str | None]:
        self.recorder.check_cancelled()
        ledger = self.budget
        if self.missing_reason is not None:
            return None, parent_event_id
        if ledger.requests >= ledger.spec.max_requests:
            ledger.stop_reason = ledger.stop_reason or "request_limit"
            return None, parent_event_id
        if ledger.spec.tokens is not None and ledger.spent >= ledger.spec.tokens:
            ledger.stop_reason = ledger.stop_reason or "token_limit"
            return None, parent_event_id
        remaining_sec = ledger.time_left()
        if remaining_sec <= 0:
            ledger.stop_reason = ledger.stop_reason or "online_deadline"
            self.timed_out = True
            return None, parent_event_id

        per_call_cap = ledger.spec.per_call_tokens or LOCAL_EXECUTOR_PER_CALL_TOKENS
        if ledger.spec.tokens is not None:
            per_call_cap = min(per_call_cap, max(1, ledger.spec.tokens - ledger.spent))

        kept_groups = list(turn_groups)
        probe_cfg = self._model_config(max_tokens=per_call_cap, timeout_seconds=remaining_sec)
        while True:
            messages = base_messages + [msg for grp in kept_groups for msg in grp]
            est_in = reserve_input_tokens(probe_cfg, messages, tools)
            ctx_room = self.num_ctx - est_in
            if ctx_room >= 128 or not kept_groups:
                break
            kept_groups.pop(0)

        if ctx_room <= 0:
            ledger.stop_reason = "context_capacity"
            return None, parent_event_id

        effective_max_tokens = max(1, min(per_call_cap, ctx_room))
        remaining_sec = ledger.time_left()
        if remaining_sec <= 0:
            ledger.stop_reason = ledger.stop_reason or "online_deadline"
            self.timed_out = True
            return None, parent_event_id

        cfg = self._model_config(max_tokens=effective_max_tokens, timeout_seconds=remaining_sec)
        self._phase("inference")
        req_ev = self.recorder.emit(
            "model_request",
            f"{agent_label} request",
            parent_event_id=parent_event_id,
            agent_id=agent_label,
            model_id=cfg.model,
            data={
                "role": "worker",
                "agent_id": agent_label,
                "model": cfg.model,
                "config": cfg.to_dict(),
                "message_count": len(messages),
                "tool_names": [t["function"]["name"] for t in tools],
            },
        )
        ledger.requests += 1
        call_start = time.monotonic()
        try:
            response = self.model_fn(cfg, messages, tools=tools)
        except (OSError, HTTPException, TimeoutError) as exc:
            is_timeout = isinstance(exc, TimeoutError) or "timed out" in str(exc).lower()
            response = ModelResponse(
                ok=False,
                provider=cfg.provider,
                model=cfg.model,
                error=str(exc),
                error_type="timeout" if is_timeout else "connection_error",
            )
        wall_ms = round((time.monotonic() - call_start) * 1000.0, 2)

        in_tok = response.input_tokens if type(response.input_tokens) is int and response.input_tokens >= 0 else None
        out_tok = response.output_tokens if type(response.output_tokens) is int and response.output_tokens >= 0 else None
        ledger.usage_complete &= in_tok is not None and out_tok is not None
        ledger.spent += (in_tok or 0) + (out_tok or 0)

        call_record = {
            **{
                k: v
                for k, v in response.to_dict().items()
                if k not in {"raw_request", "raw_response", "thinking_content"}
            },
            "role": "worker",
            "agent_id": agent_label,
            "request_event_id": req_ev["event_id"],
            "artifact_digest": self.profile.artifact_digest,
            "wall_duration_ms": wall_ms,
        }
        self.calls.append(call_record)
        resp_ev = self.recorder.emit(
            "model_response",
            f"{agent_label} response",
            parent_event_id=req_ev["event_id"],
            ok=response.ok,
            duration_ms=wall_ms,
            agent_id=agent_label,
            model_id=cfg.model,
            data=call_record,
        )
        self.recorder.check_cancelled()

        if not response.ok:
            if response.error_type == "timeout" or ledger.time_left() <= 0:
                self.timed_out = True
                ledger.stop_reason = "online_deadline"
                return None, resp_ev["event_id"]
            if response.http_status == 500 and "tool call" in (response.error or "").lower():
                return response, resp_ev["event_id"]
            self.missing_reason = _model_error(response)
            if self.monitor is not None and self.missing_reason == "resource_exhaustion":
                self.monitor.mark_oom()
            ledger.stop_reason = "model_error"
            return None, resp_ev["event_id"]

        if ledger.time_left() <= 0:
            self.timed_out = True
            ledger.stop_reason = "online_deadline"
            return None, resp_ev["event_id"]

        if ledger.spec.tokens is not None and ledger.spent > ledger.spec.tokens:
            ledger.stop_reason = "token_limit"
            return None, resp_ev["event_id"]

        return response, resp_ev["event_id"]

    def _exec_list_files(self, args: dict[str, Any]) -> ToolResult:
        raw = args.get("path") or "."
        rel = _relative_path(raw)
        if rel is None or (self.workspace / rel).resolve() != (self.workspace / rel):
            return ToolResult(False, "list_files", error="Directory is outside workspace scope.", error_code="scope_violation")
        target_dir = self.workspace / rel
        if not target_dir.exists() or not target_dir.is_dir():
            return ToolResult(False, "list_files", error=f"Directory not found: {rel}", error_code="not_found")
        files: list[str] = []
        for item in sorted(target_dir.rglob("*")):
            rel_parts = item.relative_to(self.workspace).parts
            if any(part in IGNORED_DIRS for part in rel_parts):
                continue
            rel_posix = item.relative_to(self.workspace).as_posix()
            if item.is_file() and _tracked_file(self.workspace, rel_posix):
                files.append(rel_posix)
        return ToolResult(
            True,
            "list_files",
            output="\n".join(files) if files else "(empty)",
            evidence={"directory": rel, "files": files, "count": len(files)},
        )

    def _exec_read_file(self, args: dict[str, Any]) -> ToolResult:
        rel = _relative_path(args["path"])
        if rel is None or not _tracked_file(self.workspace, rel):
            return ToolResult(False, "read_file", error="Path is outside workspace read scope.", error_code="scope_violation")
        raw = (self.workspace / rel).read_bytes().decode("utf-8")
        lines = raw.splitlines(keepends=True)
        start_line = args.get("start_line")
        end_line = args.get("end_line")
        span: tuple[int, int] | None = None
        if start_line is not None or end_line is not None:
            first = 1 if start_line is None else start_line
            last = len(lines) if end_line is None else min(end_line, len(lines))
            if first < 1 or (lines and first > last):
                return ToolResult(
                    False,
                    "read_file",
                    error=f"Invalid inclusive line range: start_line={start_line}, end_line={end_line}.",
                    error_code="invalid_arguments",
                )
            raw = "".join(lines[first - 1 : last])
            span = (first, max(first, last))
        return ToolResult(
            True,
            "read_file",
            output=render_source(rel, raw, span=span),
            evidence={"path": rel, "total_lines": len(lines)},
        )

    def _exec_edit_file(self, args: dict[str, Any], *, allowed_edit_scope: set[str]) -> ToolResult:
        rel = _relative_path(args["path"])
        if rel is None or not _tracked_file(self.workspace, rel):
            return ToolResult(False, "edit_file", error="Path is outside workspace.", error_code="scope_violation")
        if rel in self.forbidden_test_paths or PurePosixPath(rel).name == "test_hidden.py":
            return ToolResult(
                False,
                "edit_file",
                error="Modifying hidden test files is strictly disallowed.",
                error_code="scope_violation",
            )
        if rel in self.protected_source_files:
            return ToolResult(
                False,
                "edit_file",
                error=f"Path '{rel}' is a protected read-only source file.",
                error_code="scope_violation",
            )
        if rel not in allowed_edit_scope:
            return ToolResult(
                False,
                "edit_file",
                error=f"Path '{rel}' is outside allowed editable files {sorted(allowed_edit_scope)}.",
                error_code="scope_violation",
            )
        before_bytes = (self.workspace / rel).read_bytes()
        old_text = args["old_text"].replace("\r\n", "\n")
        new_text = args["new_text"].replace("\r\n", "\n")
        if not old_text or old_text == new_text:
            return ToolResult(
                False,
                "edit_file",
                error="'old_text' must be non-empty and differ from 'new_text'.",
                error_code="invalid_edit",
                evidence={"path": rel},
            )
        source = before_bytes.decode("utf-8").replace("\r\n", "\n")
        exact = _matches(source, old_text)
        if len(exact) > 1:
            return ToolResult(
                False,
                "edit_file",
                error=f"'old_text' matched multiple locations in {rel}; supply a unique anchor.",
                error_code="ambiguous_match",
                evidence={"path": rel},
            )
        repaired = False
        if not exact:
            fix = repair_edit_anchor(source, old_text, new_text)
            if fix is not None:
                old_text, new_text = fix
                repaired = True
        if old_text == new_text:
            return ToolResult(
                False,
                "edit_file",
                error="Normalized edit makes no change.",
                error_code="invalid_edit",
                evidence={"path": rel},
            )
        result = execute_tool(
            self.workspace,
            "edit_file",
            {"path": rel, "old_text": old_text, "new_text": new_text},
        )
        if result.ok and self.budget.time_left() <= 0:
            (self.workspace / rel).write_bytes(before_bytes)
            self.timed_out = True
            return ToolResult(
                False,
                "edit_file",
                error="Edit exceeded online deadline and was rolled back.",
                error_code="timeout",
                evidence={"path": rel},
            )
        if result.ok and result.evidence.get("changed"):
            if repaired:
                result.evidence["anchor_repaired"] = True
            if rel in self.edited_files_seen:
                self.autonomy.revisions_count += 1
            self.edited_files_seen.add(rel)
            if self.failed_test_pending or self.failed_check_pending:
                self.autonomy.automated_repairs_count += 1
                self.failed_check_pending = False
        return result

    def _exec_run_tests(self, args: dict[str, Any]) -> ToolResult:
        target = args.get("target") or self.case.public_test_path
        if _relative_path(target) != self.case.public_test_path:
            return ToolResult(
                False,
                "run_tests",
                error=f"Only {self.case.public_test_path} can be executed.",
                error_code="scope_violation",
            )
        if not self.case.public_test_content:
            return ToolResult(False, "run_tests", error="No public test exists for this task.", error_code="not_found")

        # Verify protected non-editable source files and hidden test paths remain intact.
        for prot in self.protected_source_files:
            if (
                not _tracked_file(self.workspace, prot)
                or sha256((self.workspace / prot).read_bytes().decode("utf-8", errors="replace"))
                != sha256(self.case.source_files[prot])
            ):
                self.failed_test_pending = True
                return ToolResult(False, "run_tests", error="Protected source file modified.", error_code="scope_violation")
        for hid in self.forbidden_test_paths:
            if hid and (self.workspace / hid).exists():
                self.failed_test_pending = True
                return ToolResult(False, "run_tests", error="Hidden test path is disallowed.", error_code="scope_violation")

        pub_file = self.workspace / self.case.public_test_path
        if not _tracked_file(self.workspace, self.case.public_test_path):
            self.failed_test_pending = True
            return ToolResult(False, "run_tests", error="Public test file missing or invalid.", error_code="scope_violation")
        try:
            live_public_content = pub_file.read_bytes().decode("utf-8").replace("\r\n", "\n")
            ast.parse(live_public_content)
        except (UnicodeDecodeError, SyntaxError) as exc:
            self.failed_test_pending = True
            self.last_test_passed = False
            return ToolResult(
                True,
                "run_tests",
                output=f"SyntaxError in {self.case.public_test_path}: {exc}",
                evidence={"target": self.case.public_test_path, "passed": False, "exit_code": 2},
            )

        live_case = replace(self.case, public_test_content=live_public_content)
        parsed = run_fixture_pytest(self.workspace, live_case, timeout=self.budget.time_left())
        output = _bounded(parsed.pop("output", ""), 1500)
        if parsed.get("isolation_violations"):
            self.failed_test_pending = True
            return ToolResult(
                False,
                "run_tests",
                error="Test process attempted an out-of-scope action.",
                error_code="scope_violation",
                evidence=parsed,
            )
        err_code = parsed.get("error_code")
        passed = parsed.get("passed") is True
        if passed:
            self.failed_test_pending = False
            self.last_test_passed = True
        else:
            self.failed_test_pending = True
            self.last_test_passed = False
        return ToolResult(
            err_code is None,
            "run_tests",
            output=output,
            error=err_code,
            error_code=err_code,
            evidence=parsed,
        )

    def _exec_delegate_agent(self, args: dict[str, Any], *, parent_event_id: str) -> ToolResult:
        role = args["role"].strip()
        subtask = args["subtask"]
        read_only = bool(args.get("read_only", False))
        raw_targets = args.get("target_files")
        raw_turns = args.get("max_turns")
        max_turns = max(1, min(8, 5 if raw_turns is None else int(raw_turns)))

        if read_only:
            child_edit_scope: set[str] = set()
            child_tool_names = CHILD_READONLY_TOOL_NAMES
        elif raw_targets:
            normalized_targets = {
                norm for p in raw_targets if (norm := _relative_path(p)) is not None
            }
            child_edit_scope = normalized_targets & self.parent_edit_scope
            child_tool_names = CHILD_WRITABLE_TOOL_NAMES
        else:
            child_edit_scope = set(self.parent_edit_scope)
            child_tool_names = CHILD_WRITABLE_TOOL_NAMES

        scope_clause = (
            "You are operating in READ-ONLY mode; do NOT modify any files. "
            if read_only
            else (
                f"You may ONLY edit these file(s): {', '.join(sorted(child_edit_scope)) or 'none'}. "
                if raw_targets
                else ""
            )
        )
        child_system = (
            f"You are a specialist '{role}' agent working in an isolated repository workspace. "
            f"{scope_clause}"
            "Inspect relevant files, complete your bounded subtask accurately, never modify test files "
            "unless instructed, and call submit_final with a concise summary when finished."
        )

        delegation_idx = len(self.autonomy.delegation_events) + 1
        agent_label = f"subagent_{delegation_idx}_{role}"
        self.autonomy.subagents_spawned += 1
        self.autonomy.total_agents_active = 1 + self.autonomy.subagents_spawned
        self.autonomy.logical_delegations += 1
        self.autonomy.handoffs_count += 1

        sub_ev = self.recorder.emit(
            "subtask",
            f"Delegate to specialist: {role}",
            parent_event_id=parent_event_id,
            agent_id=agent_label,
            data={
                "delegation_index": delegation_idx,
                "role": role,
                "subtask": subtask,
                "read_only": read_only,
                "target_files": list(raw_targets) if raw_targets is not None else None,
                "effective_write_scope": sorted(child_edit_scope),
                "max_turns": max_turns,
                "logical_delegation": True,
                "physical_concurrency": "sequential_1gpu",
            },
        )

        before_files = snapshot_workspace_files(self.workspace)
        calls_before = len(self.calls)
        spent_before = self.budget.spent

        child_done, child_summary, _ = self._run_agent_loop(
            system_prompt=child_system,
            user_prompt=subtask,
            tool_names=child_tool_names,
            edit_scope=child_edit_scope,
            max_turns=max_turns,
            agent_label=agent_label,
            allow_delegation=False,
            parent_event_id=sub_ev["event_id"],
        )

        after_files = snapshot_workspace_files(self.workspace)
        changed_files = sorted(
            path
            for path in (before_files.keys() | after_files.keys())
            if before_files.get(path) != after_files.get(path)
        )
        turns_used = len(self.calls) - calls_before
        tokens_used = self.budget.spent - spent_before
        summary_text = child_summary or (
            f"Stopped due to {self.budget.stop_reason or 'max_turns'}." if not child_done else "Completed."
        )
        if not child_done:
            self.failed_check_pending = True

        event_record = {
            "delegation_index": delegation_idx,
            "role": role,
            "subtask": subtask,
            "read_only": read_only,
            "target_files": list(raw_targets) if raw_targets is not None else None,
            "effective_write_scope": sorted(child_edit_scope),
            "max_turns": max_turns,
            "turns_used": turns_used,
            "tokens_used": tokens_used,
            "changed_files": changed_files,
            "completed": child_done,
            "summary": summary_text,
            "logical_delegation": True,
            "physical_concurrency": "sequential_1gpu",
        }
        self.autonomy.delegation_events.append(event_record)
        self.recorder.emit(
            "subtask",
            f"Specialist {role} finished",
            parent_event_id=sub_ev["event_id"],
            agent_id=agent_label,
            ok=child_done,
            data=event_record,
        )
        payload = canonical_json(
            {
                "role": role,
                "completed": child_done,
                "turns_used": turns_used,
                "tokens_used": tokens_used,
                "changed_files": changed_files,
                "summary": summary_text,
            }
        )
        return ToolResult(True, "delegate_agent", output=payload, evidence=event_record)

    def _run_agent_loop(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tool_names: tuple[str, ...],
        edit_scope: set[str],
        max_turns: int,
        agent_label: str,
        allow_delegation: bool,
        parent_event_id: str | None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        base_messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        tools = _build_openai_tools(tool_names)
        allowed_set = set(tool_names)
        turn_groups: list[list[dict[str, Any]]] = []
        nudges_used = 0

        for _ in range(max_turns):
            response, resp_event_id = self._call_model_bounded(
                base_messages,
                turn_groups,
                tools=tools,
                agent_label=agent_label,
                parent_event_id=parent_event_id,
            )
            if response is None:
                return False, "", None

            parsed = _decode_agent_turn(response)
            if parsed.kind == "error":
                self.last_error = "tool_syntax_failure"
                self.failed_check_pending = True
                self.recorder.emit(
                    "tool_call",
                    "Rejected action envelope",
                    ok=False,
                    parent_event_id=resp_event_id,
                    agent_id=agent_label,
                    data={"error_code": "invalid_action", "error": parsed.error},
                )
                if nudges_used >= 2:
                    return False, response.content or "", None
                nudges_used += 1
                turn_groups.append(
                    [
                        {"role": "assistant", "content": response.content or ""},
                        {
                            "role": "user",
                            "content": f"Action rejected: {parsed.error} Call one of the declared tools or submit_final.",
                        },
                    ]
                )
                continue

            if parsed.kind == "final":
                self.syntax_seen = True
                summary = parsed.final_text
                if isinstance(parsed.final_json, dict):
                    if isinstance(parsed.final_json.get("summary"), str):
                        summary = parsed.final_json["summary"]
                    else:
                        summary = canonical_json(parsed.final_json)
                return True, summary, parsed.final_json

            if parsed.kind == "text_only":
                text = parsed.final_text or ""
                if detect_help_request(text, completed_edits=bool(self.edited_files_seen)):
                    return True, text, None
                if self.edited_files_seen and self.last_test_passed:
                    self.syntax_seen = True
                    return True, text, None
                if nudges_used >= 1:
                    return True, text, None
                nudges_used += 1
                turn_groups.append(
                    [
                        {"role": "assistant", "content": text},
                        {
                            "role": "user",
                            "content": (
                                "Use the declared workspace tools to inspect/edit/verify files, "
                                "then call submit_final when finished."
                            ),
                        },
                    ]
                )
                continue

            self.syntax_seen = True
            assistant_msg: dict[str, Any] = {"role": "assistant", "content": response.content or ""}
            native_calls = [c["raw"] for c in parsed.calls if c["raw"] is not None]
            if native_calls:
                assistant_msg["tool_calls"] = native_calls
                if self.profile.provider == "ollama" and response.thinking_content:
                    assistant_msg["thinking"] = response.thinking_content

            group_msgs: list[dict[str, Any]] = [assistant_msg]
            submitted_final = False
            final_summary = ""
            final_payload: dict[str, Any] | None = None

            for call in parsed.calls:
                name = call["name"]
                args = call["arguments"]
                call_id = call["id"]

                if name == "submit_final" and "submit_final" in allowed_set:
                    err = _validate_exp7_tool_args(SUBMIT_FINAL_SPEC, args)
                    if err is None:
                        submitted_final = True
                        if "result_json" in args and isinstance(args["result_json"], str):
                            try:
                                final_payload = _parse_call_object(_strip_json_fence(args["result_json"]))
                            except (ValueError, json.JSONDecodeError):
                                final_payload = {"summary": args["result_json"]}
                        else:
                            final_payload = dict(args)
                        if isinstance(args.get("summary"), str) and args["summary"].strip():
                            final_summary = args["summary"]
                        elif final_payload:
                            final_summary = canonical_json(final_payload)
                        else:
                            final_summary = response.content or "Completed."
                        break

                if name not in allowed_set or (name == "delegate_agent" and not allow_delegation):
                    self.last_error = "tool_syntax_failure"
                    self.failed_check_pending = True
                    result = ToolResult(
                        False,
                        name,
                        error=f"Tool '{name}' is not allowed in this role (allowed: {sorted(allowed_set)}).",
                        error_code="tool_not_allowed",
                    )
                    self.tool_outcomes.append(False)
                    self.recorder.emit(
                        "tool_call",
                        f"Disallowed tool: {name}",
                        ok=False,
                        parent_event_id=resp_event_id,
                        agent_id=agent_label,
                        data={"tool": name, "arguments": args, "error_code": "tool_not_allowed"},
                    )
                else:
                    spec = EXP7_TOOL_SPECS[name]
                    arg_err = _validate_exp7_tool_args(spec, args)
                    if arg_err is not None:
                        self.last_error = "tool_syntax_failure"
                        self.failed_check_pending = True
                        result = ToolResult(False, name, error=arg_err, error_code="invalid_arguments")
                        self.tool_outcomes.append(False)
                        self.recorder.emit(
                            "tool_call",
                            f"Invalid arguments for {name}",
                            ok=False,
                            parent_event_id=resp_event_id,
                            agent_id=agent_label,
                            data={"tool": name, "arguments": args, "error": arg_err, "error_code": "invalid_arguments"},
                        )
                    else:
                        if self.budget.tools >= self.budget.spec.max_tools:
                            self.budget.stop_reason = self.budget.stop_reason or "tool_limit"
                            return False, "", None
                        if self.budget.time_left() <= 0:
                            self.budget.stop_reason = self.budget.stop_reason or "online_deadline"
                            self.timed_out = True
                            return False, "", None

                        call_ev = self.recorder.emit(
                            "tool_call",
                            name,
                            parent_event_id=resp_event_id,
                            agent_id=agent_label,
                            data={"tool": name, "arguments": args},
                        )
                        self._phase("tool_execution")
                        self.budget.tools += 1
                        t0 = time.monotonic()
                        try:
                            if name == "list_files":
                                result = self._exec_list_files(args)
                            elif name == "read_file":
                                result = self._exec_read_file(args)
                            elif name == "edit_file":
                                result = self._exec_edit_file(args, allowed_edit_scope=edit_scope)
                            elif name == "run_tests":
                                result = self._exec_run_tests(args)
                            elif name == "delegate_agent":
                                result = self._exec_delegate_agent(args, parent_event_id=call_ev["event_id"])
                            else:
                                result = ToolResult(False, name, error=f"Unsupported tool {name!r}", error_code="unknown_tool")
                        except (OSError, UnicodeError, RuntimeError) as exc:
                            result = ToolResult(False, name, error=str(exc), error_code="workspace_io_error")
                        result.duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
                        self.tool_outcomes.append(result.ok)
                        if not result.ok:
                            self.failed_check_pending = True
                            self.last_error = (
                                "contract_violation"
                                if result.error_code == "scope_violation"
                                else "tool_execution_failure"
                            )
                        else:
                            self.last_error = None
                        self.recorder.emit(
                            "tool_execution",
                            name,
                            parent_event_id=call_ev["event_id"],
                            ok=result.ok,
                            duration_ms=result.duration_ms,
                            agent_id=agent_label,
                            evidence_ref=result.evidence.get("path") or result.evidence.get("target"),
                            data={**result.to_dict(), "arguments": args},
                        )

                if result.ok:
                    obs_dict: dict[str, Any] = {"ok": True, "output": result.output}
                    if name == "run_tests":
                        obs_dict["passed"] = result.evidence.get("passed")
                else:
                    obs_dict = {"ok": False, "error_code": result.error_code, "error": result.error}
                obs_text = canonical_json(obs_dict)

                if call["raw"] is not None:
                    tool_msg: dict[str, Any] = {"role": "tool", "content": obs_text}
                    if self.profile.provider == "ollama":
                        tool_msg["tool_name"] = name
                    else:
                        tool_msg["tool_call_id"] = call_id
                    group_msgs.append(tool_msg)
                else:
                    group_msgs.append({"role": "user", "content": f"Tool result ({name}): {obs_text}"})

                if self.budget.stop_reason is not None or self.missing_reason is not None:
                    break

            if submitted_final:
                return True, final_summary, final_payload

            turn_groups.append(group_msgs)
            if self.budget.stop_reason is not None or self.missing_reason is not None:
                return False, "", None

        if self.budget.requests >= self.budget.spec.max_requests and self.budget.stop_reason is None:
            self.budget.stop_reason = "request_limit"
        return False, "", None

    def run(self, executor_user_input: str) -> ExecutorRunResult:
        """Execute parent coordinator loop starting from exact verbatim executor_user_input."""
        start = time.monotonic()
        root_ev = self.recorder.emit(
            "input",
            "Executor user prompt",
            data={
                "executor_user_sha256": sha256(executor_user_input),
                "executor_user_bytes": len(executor_user_input.encode("utf-8")),
                "common_system_sha256": sha256(LOCAL_EXECUTOR_COMMON_SYSTEM),
                "budget": self.budget.spec.to_dict(),
            },
        )
        completed, summary, final_payload = self._run_agent_loop(
            system_prompt=LOCAL_EXECUTOR_COMMON_SYSTEM,
            user_prompt=executor_user_input,
            tool_names=PARENT_TOOL_NAMES,
            edit_scope=self.parent_edit_scope,
            max_turns=self.budget.spec.max_requests,
            agent_label="coordinator",
            allow_delegation=True,
            parent_event_id=root_ev["event_id"],
        )
        wall_ms = round((time.monotonic() - start) * 1000.0, 2)
        self.final_output = summary
        self.final_json = final_payload
        if isinstance(final_payload, dict) and isinstance(final_payload.get("success"), bool):
            self.claimed_success = final_payload["success"]
        elif completed:
            self.claimed_success = True

        claimed_blocked = isinstance(final_payload, dict) and final_payload.get("success") is False
        self.autonomy.help_requests_count = (
            1
            if detect_help_request(
                summary,
                completed_edits=bool(self.edited_files_seen),
                claimed_blocked=claimed_blocked,
            )
            else 0
        )

        in_vals = [c.get("input_tokens") for c in self.calls]
        out_vals = [c.get("output_tokens") for c in self.calls]
        reas_vals = [c.get("reasoning_tokens") for c in self.calls]
        input_tokens = sum(v for v in in_vals if isinstance(v, int)) if any(isinstance(v, int) for v in in_vals) else 0
        output_tokens = (
            sum(v for v in out_vals if isinstance(v, int)) if any(isinstance(v, int) for v in out_vals) else 0
        )
        reasoning_tokens = (
            sum(v for v in reas_vals if isinstance(v, int)) if any(isinstance(v, int) for v in reas_vals) else None
        )

        return ExecutorRunResult(
            ok=completed and self.missing_reason is None and not self.timed_out,
            final_output=summary,
            final_json=final_payload,
            claimed_success=self.claimed_success,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            cached_input_tokens=0,
            wall_duration_ms=wall_ms,
            turns_used=len(self.calls),
            tool_calls_count=len(self.tool_outcomes),
            syntax_valid=(
                True
                if self.syntax_seen
                else (False if self.last_error == "tool_syntax_failure" else None)
            ),
            tool_execution_ok=(any(self.tool_outcomes) if self.tool_outcomes else None),
            timed_out=self.timed_out or self.budget.stop_reason == "online_deadline",
            stop_reason=self.budget.stop_reason,
            missing_reason=self.missing_reason,
            error=self.last_error,
            execution_mode="local_delegating_agent",
            autonomy=self.autonomy,
            calls=list(self.calls),
        )


def run_local_planner(
    planner_input: str,
    *,
    profile: ModelProfile,
    recorder: EventRecorder,
    seed: int = 42,
    temperature: float = 0.0,
    num_ctx: int = LOCAL_NUM_CTX,
    max_tokens: int = LOCAL_PLANNER_MAX_TOKENS,
    timeout_seconds: float = LOCAL_PLANNER_TIMEOUT_SECONDS,
    reasoning_effort: str = "low",
    api_key: str | None = None,
    model_fn: ModelFunction | None = None,
    shared_ledger: BudgetLedger | None = None,
    monitor: Any = None,
) -> PlannerRunResult:
    """Execute an isolated toolless Local Ollama planner call."""
    recorder.check_cancelled()
    transport: ModelFunction = model_fn if model_fn is not None else PinnedTransport()

    effective_timeout = timeout_seconds
    effective_max_tokens = max_tokens
    if shared_ledger is not None:
        if shared_ledger.requests >= shared_ledger.spec.max_requests:
            shared_ledger.stop_reason = "request_limit"
            return PlannerRunResult(
                ok=False,
                timed_out=False,
                stop_reason="request_limit",
                error="Request budget exhausted before planner call.",
                model=profile.model,
                provider=profile.provider,
            )
        rem_sec = shared_ledger.time_left()
        if rem_sec <= 0:
            shared_ledger.stop_reason = "online_deadline"
            return PlannerRunResult(
                ok=False,
                timed_out=True,
                stop_reason="online_deadline",
                error="Wall-clock budget expired before planner call.",
                error_type="timeout",
                model=profile.model,
                provider=profile.provider,
            )
        effective_timeout = min(timeout_seconds, rem_sec)
        if shared_ledger.spec.tokens is not None:
            rem_tok = shared_ledger.spec.tokens - shared_ledger.spent
            if rem_tok <= 0:
                shared_ledger.stop_reason = "token_limit"
                return PlannerRunResult(
                    ok=False,
                    stop_reason="token_limit",
                    error="Token budget exhausted before planner call.",
                    model=profile.model,
                    provider=profile.provider,
                )
            effective_max_tokens = min(max_tokens, rem_tok)

    cfg = replace(
        profile.config(api_key=api_key, num_ctx=num_ctx, seed=seed, temperature=temperature),
        max_tokens=effective_max_tokens,
        timeout_seconds=effective_timeout,
        reasoning_effort=reasoning_effort,
        extra_options=dict(profile.extra_options) or None,
    )
    messages = [{"role": "user", "content": planner_input}]
    if monitor is not None:
        monitor.set_phase("inference")

    req_ev = recorder.emit(
        "model_request",
        "Isolated planner request",
        agent_id="planner",
        model_id=cfg.model,
        data={
            "role": "orchestrator",
            "model": cfg.model,
            "config": cfg.to_dict(),
            "planner_input_sha256": sha256(planner_input),
            "planner_input_bytes": len(planner_input.encode("utf-8")),
            "tools": None,
        },
    )
    if shared_ledger is not None:
        shared_ledger.requests += 1

    start = time.monotonic()
    try:
        resp = transport(cfg, messages, tools=None)
    except (OSError, HTTPException, TimeoutError) as exc:
        is_timeout = isinstance(exc, TimeoutError) or "timed out" in str(exc).lower()
        resp = ModelResponse(
            ok=False,
            provider=cfg.provider,
            model=cfg.model,
            error=str(exc),
            error_type="timeout" if is_timeout else "connection_error",
        )
    wall_ms = round((time.monotonic() - start) * 1000.0, 2)

    in_tok = resp.input_tokens if type(resp.input_tokens) is int and resp.input_tokens >= 0 else None
    out_tok = resp.output_tokens if type(resp.output_tokens) is int and resp.output_tokens >= 0 else None
    if shared_ledger is not None:
        shared_ledger.usage_complete &= in_tok is not None and out_tok is not None
        shared_ledger.spent += (in_tok or 0) + (out_tok or 0)
        if shared_ledger.spec.tokens is not None and shared_ledger.spent > shared_ledger.spec.tokens:
            shared_ledger.stop_reason = "token_limit"

    raw_call = {
        **{
            k: v
            for k, v in resp.to_dict().items()
            if k not in {"raw_request", "raw_response", "thinking_content"}
        },
        "role": "orchestrator",
        "agent_id": "planner",
        "request_event_id": req_ev["event_id"],
        "artifact_digest": profile.artifact_digest,
        "wall_duration_ms": wall_ms,
    }
    recorder.emit(
        "model_response",
        "Isolated planner response",
        parent_event_id=req_ev["event_id"],
        ok=resp.ok,
        duration_ms=wall_ms,
        agent_id="planner",
        model_id=cfg.model,
        data=raw_call,
    )
    recorder.check_cancelled()

    timed_out = bool(
        not resp.ok and resp.error_type == "timeout"
        or (shared_ledger is not None and shared_ledger.time_left() <= 0)
    )
    missing_reason: str | None = None
    if not resp.ok and not timed_out:
        mapped = _model_error(resp)
        missing_reason = "infrastructure_unavailable" if mapped == "runtime_incompatibility" and resp.error_type == "connection_error" else mapped
        if monitor is not None and missing_reason == "resource_exhaustion":
            monitor.mark_oom()

    visible = resp.content if isinstance(resp.content, str) else ""
    empty_output = bool(resp.ok and not visible.strip())

    return PlannerRunResult(
        ok=resp.ok and not timed_out and not empty_output,
        visible_output=visible,
        input_tokens=in_tok,
        output_tokens=out_tok,
        reasoning_tokens=resp.reasoning_tokens,
        cached_input_tokens=0,
        latency_ms=resp.latency_ms or wall_ms,
        wall_duration_ms=wall_ms,
        timed_out=timed_out,
        empty_output=empty_output,
        planner_isolation_verified=not bool(resp.tool_calls),
        stop_reason=resp.stop_reason,
        error=resp.error,
        error_type=resp.error_type,
        missing_reason=missing_reason,
        model=cfg.model,
        provider=cfg.provider,
        raw_call=raw_call,
    )


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if psutil is not None:
        try:
            parent = psutil.Process(proc.pid)
            members = [*parent.children(recursive=True), parent]
            for m in members:
                try:
                    m.kill()
                except psutil.Error:
                    pass
            psutil.wait_procs(members, timeout=5.0)
            return
        except psutil.Error:
            pass
    try:
        proc.kill()
        proc.wait(timeout=5.0)
    except (OSError, subprocess.SubprocessError):
        pass


def _create_directory_junction(target: Path, junction_path: Path) -> bool:
    """Create a directory junction on Windows (or symlink elsewhere) without mutating target."""
    if not target.is_dir():
        return False
    if os.name == "nt":
        try:
            import _winapi  # type: ignore[import-not-found]

            _winapi.CreateJunction(str(target.resolve()), str(junction_path))
            return True
        except Exception:
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(junction_path), str(target.resolve())],
                capture_output=True,
                text=True,
                check=False,
            )
            return proc.returncode == 0
    try:
        os.symlink(str(target.resolve()), str(junction_path), target_is_directory=True)
        return True
    except OSError:
        return False


def _remove_directory_junction(junction_path: Path) -> None:
    """Safely remove a Windows directory junction without traversing into its target."""
    if not (junction_path.exists() or junction_path.is_symlink()):
        try:
            junction_path.lstat()
        except OSError:
            return
    if os.name == "nt":
        try:
            os.rmdir(junction_path)
            return
        except OSError:
            subprocess.run(
                ["cmd", "/c", "rmdir", str(junction_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            return
    try:
        junction_path.unlink(missing_ok=True)
    except OSError:
        try:
            os.rmdir(junction_path)
        except OSError:
            pass


def _extract_agent_message_text(item: dict[str, Any]) -> str | None:
    if isinstance(item.get("text"), str):
        return item["text"]
    content = item.get("content")
    if isinstance(content, list):
        parts = [
            part["text"]
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        if parts:
            return "".join(parts)
    return None


def _extract_usage_counts(usage: dict[str, Any]) -> dict[str, int]:
    in_tok = usage.get("input_tokens")
    cached_tok = usage.get("cached_input_tokens")
    out_tok = usage.get("output_tokens")
    reas_tok = usage.get("reasoning_output_tokens")
    if reas_tok is None and isinstance(usage.get("output_tokens_details"), dict):
        reas_tok = usage["output_tokens_details"].get("reasoning_tokens")
    return {
        "input_tokens": in_tok if type(in_tok) is int and in_tok >= 0 else 0,
        "cached_input_tokens": cached_tok if type(cached_tok) is int and cached_tok >= 0 else 0,
        "output_tokens": out_tok if type(out_tok) is int and out_tok >= 0 else 0,
        "reasoning_output_tokens": reas_tok if type(reas_tok) is int and reas_tok >= 0 else 0,
    }


def parse_codex_telemetry(
    stdout_text: str,
    rollout_files: list[Path],
) -> dict[str, Any]:
    """Parse Codex --json stdout stream and codex_home/sessions/**/*.jsonl rollout files."""
    root_thread_id: str | None = None
    ordered_thread_ids: list[str] = []
    receiver_thread_ids: list[str] = []
    last_agent_message: str | None = None
    collab_calls: list[dict[str, Any]] = []
    command_executions: list[dict[str, Any]] = []
    file_changes: list[dict[str, Any]] = []
    stdout_turns_usage: list[dict[str, int]] = []
    errors: list[str] = []

    failed_test_active = False
    automated_repairs_count = 0
    revisions_count = 0
    seen_changed_paths: set[str] = set()

    def _note_thread(tid: Any) -> None:
        if isinstance(tid, str) and tid and tid not in ordered_thread_ids:
            ordered_thread_ids.append(tid)

    def _note_receiver(tid: Any) -> None:
        if isinstance(tid, str) and tid:
            _note_thread(tid)
            if tid not in receiver_thread_ids:
                receiver_thread_ids.append(tid)

    def _record_file_edit(paths: list[str]) -> None:
        nonlocal automated_repairs_count, revisions_count
        if failed_test_active:
            automated_repairs_count += 1
        for p in paths:
            norm = p.replace("\\", "/")
            if norm in seen_changed_paths:
                revisions_count += 1
            seen_changed_paths.add(norm)

    def _record_command(cmd_text: str, exit_code: int | None, status: str | None, output_text: str = "") -> None:
        nonlocal failed_test_active
        command_executions.append(
            {"command": cmd_text, "exit_code": exit_code, "status": status}
        )
        if _PYTEST_CMD_RE.search(cmd_text or ""):
            failed = (
                (exit_code is not None and exit_code != 0)
                or status == "failed"
                or bool(re.search(r"\bFAILED\b|\bERROR\b", output_text))
            )
            if failed:
                failed_test_active = True
            elif exit_code == 0 or status == "completed":
                failed_test_active = False

    for raw_line in (stdout_text or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue

        ev_type = ev.get("type")
        if ev_type == "thread.started":
            tid = ev.get("thread_id")
            if isinstance(tid, str) and tid:
                root_thread_id = root_thread_id or tid
                _note_thread(tid)
        elif ev_type == "turn.completed" and isinstance(ev.get("usage"), dict):
            stdout_turns_usage.append(_extract_usage_counts(ev["usage"]))
        elif ev_type in {"turn.failed", "error"}:
            err_obj = ev.get("error")
            msg = err_obj.get("message") if isinstance(err_obj, dict) else (ev.get("message") or str(err_obj or ""))
            if msg:
                errors.append(str(msg))
        elif ev_type == "item.completed" and isinstance(ev.get("item"), dict):
            item = ev["item"]
            itype = item.get("type")
            if itype == "agent_message":
                msg_text = _extract_agent_message_text(item)
                if msg_text is not None:
                    last_agent_message = msg_text
            elif itype == "command_execution":
                _record_command(
                    str(item.get("command") or ""),
                    item.get("exit_code") if isinstance(item.get("exit_code"), int) else None,
                    item.get("status") if isinstance(item.get("status"), str) else None,
                    str(item.get("aggregated_output") or ""),
                )
            elif itype == "file_change":
                changes = item.get("changes") if isinstance(item.get("changes"), list) else []
                paths = [
                    str(c.get("path"))
                    for c in changes
                    if isinstance(c, dict) and isinstance(c.get("path"), str)
                ]
                file_changes.append({"changes": changes, "status": item.get("status")})
                _record_file_edit(paths or ["<unknown>"])
            elif itype == "collab_tool_call":
                rec_ids = item.get("receiver_thread_ids")
                if isinstance(rec_ids, list):
                    for rid in rec_ids:
                        _note_receiver(rid)
                _note_receiver(item.get("receiver_thread_id"))
                _note_receiver(item.get("new_thread_id"))
                collab_calls.append(
                    {
                        "tool": item.get("tool") or item.get("name"),
                        "sender_thread_id": item.get("sender_thread_id"),
                        "receiver_thread_ids": rec_ids if isinstance(rec_ids, list) else (
                            [item["receiver_thread_id"]] if isinstance(item.get("receiver_thread_id"), str) else []
                        ),
                        "status": item.get("status"),
                    }
                )

    rollout_usage_by_key: dict[str, dict[str, int]] = {}
    rollout_thread_ids: list[str] = []
    pending_calls_by_id: dict[str, str] = {}

    for idx, rpath in enumerate(sorted(rollout_files)):
        try:
            raw_content = rpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        file_thread_id: str | None = None
        latest_cumulative_usage: dict[str, int] | None = None
        summed_turn_usage = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}
        saw_turn_usage = False

        for raw_line in raw_content.splitlines():
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue

            rtype = rec.get("type")
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}

            if rtype == "session_meta":
                tid = payload.get("id") or rec.get("thread_id")
                if isinstance(tid, str) and tid:
                    file_thread_id = tid
                    _note_thread(tid)
                    if payload.get("forked_from_id") or (
                        isinstance(payload.get("source"), dict) and "subagent" in payload["source"]
                    ):
                        _note_receiver(tid)
                    elif root_thread_id is None:
                        root_thread_id = tid
            elif rtype == "thread.started":
                tid = rec.get("thread_id")
                if isinstance(tid, str) and tid:
                    file_thread_id = file_thread_id or tid
                    _note_thread(tid)
            elif rtype == "event_msg" and payload.get("type") == "token_count":
                info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                total_u = info.get("total_token_usage")
                if isinstance(total_u, dict):
                    latest_cumulative_usage = _extract_usage_counts(total_u)
            elif rtype == "turn.completed" and isinstance(rec.get("usage"), dict):
                u = _extract_usage_counts(rec["usage"])
                for k in summed_turn_usage:
                    summed_turn_usage[k] += u[k]
                saw_turn_usage = True
            elif rtype == "response_item":
                ptype = payload.get("type")
                if ptype in {"function_call", "custom_tool_call"}:
                    fn_name = str(payload.get("name") or "")
                    call_id = str(payload.get("call_id") or "")
                    raw_args = str(payload.get("arguments") or payload.get("input") or "")
                    if fn_name in {"spawn_agent", "send_input", "wait", "close_agent"}:
                        if not collab_calls or file_thread_id != root_thread_id:
                            collab_calls.append(
                                {
                                    "tool": fn_name,
                                    "sender_thread_id": file_thread_id,
                                    "receiver_thread_ids": [],
                                    "status": "completed",
                                }
                            )
                    elif fn_name in {"exec_command", "shell", "shell_command", "container.exec"} and call_id:
                        pending_calls_by_id[call_id] = raw_args
                    elif fn_name == "apply_patch" and file_thread_id != root_thread_id:
                        patched = re.findall(r"\*\*\* (?:Update|Add) File:\s*([^\r\n]+)", raw_args)
                        file_changes.append(
                            {"changes": [{"path": p.strip(), "kind": "update"} for p in patched], "status": "completed"}
                        )
                        _record_file_edit([p.strip() for p in patched] or ["<subagent_patch>"])
                elif ptype == "function_call_output":
                    call_id = str(payload.get("call_id") or "")
                    cmd_args = pending_calls_by_id.pop(call_id, "")
                    out_str = str(payload.get("output") or "")
                    if cmd_args and file_thread_id != root_thread_id:
                        exit_match = re.search(r"Process exited with code (\d+)", out_str)
                        exit_code = int(exit_match.group(1)) if exit_match else None
                        _record_command(cmd_args, exit_code, "failed" if exit_code else "completed", out_str)

        key = file_thread_id or f"rollout_{idx}_{rpath.stem}"
        if file_thread_id:
            rollout_thread_ids.append(file_thread_id)
        if latest_cumulative_usage is not None:
            rollout_usage_by_key[key] = latest_cumulative_usage
        elif saw_turn_usage:
            rollout_usage_by_key[key] = summed_turn_usage

    stdout_sum = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}
    for u in stdout_turns_usage:
        for k in stdout_sum:
            stdout_sum[k] += u[k]

    total_usage = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}
    root_covered_in_rollouts = bool(root_thread_id and root_thread_id in rollout_usage_by_key)
    if not rollout_usage_by_key:
        total_usage = dict(stdout_sum)
    else:
        for u in rollout_usage_by_key.values():
            for k in total_usage:
                total_usage[k] += u[k]
        if not root_covered_in_rollouts and any(stdout_sum.values()):
            if len(rollout_files) == 1 and not rollout_thread_ids:
                for k in total_usage:
                    total_usage[k] = max(total_usage[k], stdout_sum[k])
            else:
                for k in total_usage:
                    total_usage[k] += stdout_sum[k]

    child_threads = [
        tid for tid in ordered_thread_ids if tid and tid != root_thread_id
    ]
    for rid in receiver_thread_ids:
        if rid != root_thread_id and rid not in child_threads:
            child_threads.append(rid)

    rollout_subagents = max(0, len(rollout_files) - 1)
    subagents_spawned = max(rollout_subagents, len(child_threads))

    return {
        "root_thread_id": root_thread_id,
        "thread_ids": ordered_thread_ids,
        "child_thread_ids": child_threads,
        "rollout_files_count": len(rollout_files),
        "subagents_spawned": subagents_spawned,
        "total_agents_active": 1 + subagents_spawned,
        "collab_calls": collab_calls,
        "handoffs_count": len(collab_calls),
        "command_executions": command_executions,
        "file_changes": file_changes,
        "automated_repairs_count": automated_repairs_count,
        "revisions_count": revisions_count,
        "last_agent_message": last_agent_message,
        "usage": total_usage,
        "errors": errors,
    }


class FrontierCodexRunner:
    """Isolated Codex CLI runner for PROFILE_FRONTIER_CODEX."""

    def __init__(
        self,
        *,
        model: str = FRONTIER_MODEL_NAME,
        codex_bin: str | Path | None = None,
        auth_json_path: Path | None = None,
        home_dir: Path | None = None,
        sandbox_root: Path | None = None,
        venv_dir: Path | None = None,
    ) -> None:
        self.model = model
        self._explicit_codex_bin = str(codex_bin) if codex_bin is not None else None
        self.home_dir = (home_dir or Path.home()).resolve()
        self.auth_json_path = auth_json_path or (self.home_dir / ".codex" / "auth.json")
        if sandbox_root is not None:
            self.sandbox_root = sandbox_root
        else:
            sibling_root = PROJECT_ROOT.parent / "_hivo_exp7_sandbox"
            self.sandbox_root = sibling_root if os.access(PROJECT_ROOT.parent, os.W_OK) else (
                Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "hivo_exp7_sandbox"
            )
        self.venv_dir = venv_dir or (PROJECT_ROOT / ".venv")

    def resolve_codex_bin(self) -> str | None:
        if self._explicit_codex_bin:
            return self._explicit_codex_bin
        found = shutil.which("codex.cmd") or shutil.which("codex")
        if found:
            return found
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidate = Path(appdata) / "npm" / "codex.cmd"
            if candidate.is_file():
                return str(candidate)
        return None

    def check_preflight(self) -> tuple[bool, str | None, dict[str, Any]]:
        codex_bin = self.resolve_codex_bin()
        auth_exists = self.auth_json_path.is_file()
        evidence = {
            "codex_bin_found": codex_bin is not None,
            "codex_bin": codex_bin,
            "auth_json_present": auth_exists,
            "model": self.model,
        }
        if codex_bin is None:
            return False, "infrastructure_unavailable", {**evidence, "reason": "codex executable not found"}
        if not auth_exists:
            return False, "infrastructure_unavailable", {**evidence, "reason": "~/.codex/auth.json not present"}
        return True, None, evidence

    def discover_skill_paths(self, codex_home: Path) -> list[Path]:
        """Enumerate all host SKILL.md files plus standard .system skills for disabling."""
        discovered: list[Path] = []
        seen: set[str] = set()

        def _add(p: Path) -> None:
            norm = str(p).replace("/", "\\") if os.name == "nt" else str(p)
            key = norm.casefold() if os.name == "nt" else norm
            if key not in seen:
                seen.add(key)
                discovered.append(p)

        roots = (
            self.home_dir / ".agents" / "skills",
            self.home_dir / ".copilot" / "skills",
            self.home_dir / ".codex" / "skills",
        )
        for root in roots:
            if root.is_dir():
                for skill_md in sorted(root.rglob("SKILL.md")):
                    if skill_md.is_file():
                        _add(skill_md)

        for sys_skill in SYSTEM_SKILL_NAMES:
            _add(codex_home / "skills" / ".system" / sys_skill / "SKILL.md")

        return discovered

    def build_config_toml(self, codex_home: Path) -> str:
        lines = [
            f"model = {json.dumps(self.model)}",
            'web_search = "disabled"',
            "suppress_unstable_features_warning = true",
        ]
        for skill_path in self.discover_skill_paths(codex_home):
            lines.extend(
                [
                    "",
                    "[[skills.config]]",
                    f"path = {json.dumps(str(skill_path))}",
                    "enabled = false",
                ]
            )
        return "\n".join(lines) + "\n"

    def build_scrubbed_env(
        self,
        codex_home: Path,
        py_env: Path,
        *,
        base_env: dict[str, str] | None = None,
    ) -> dict[str, str]:
        source_env = os.environ if base_env is None else base_env
        project_norm = str(PROJECT_ROOT.resolve()).casefold()
        env: dict[str, str] = {}
        for key, val in source_env.items():
            upper = key.upper()
            if upper.startswith(("HIVO_", "COPILOT_")) or upper in {"VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME"}:
                continue
            env[key] = val

        raw_path = source_env.get("PATH", "")
        kept_entries: list[str] = []
        for entry in raw_path.split(os.pathsep):
            if not entry:
                continue
            low = entry.casefold()
            if "hivo lab" in low or project_norm in low:
                continue
            kept_entries.append(entry)

        scripts_dir = py_env / ("Scripts" if os.name == "nt" else "bin")
        env["PATH"] = os.pathsep.join([str(scripts_dir), *kept_entries])
        env["CODEX_HOME"] = str(codex_home)
        return env

    def _prepare_sandbox(self) -> tuple[Path, Path, Path, dict[str, str]]:
        sandbox = self.sandbox_root / uuid.uuid4().hex
        codex_home = sandbox / "codex_home"
        codex_home.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.auth_json_path, codex_home / "auth.json")
        (codex_home / "config.toml").write_text(self.build_config_toml(codex_home), encoding="utf-8")
        py_env = sandbox / "py_env"
        _create_directory_junction(self.venv_dir, py_env)
        child_env = self.build_scrubbed_env(codex_home, py_env)
        return sandbox, codex_home, py_env, child_env

    @staticmethod
    def _cleanup_sandbox(sandbox: Path, codex_home: Path, py_env: Path) -> None:
        try:
            (codex_home / "auth.json").unlink(missing_ok=True)
        except OSError:
            pass
        _remove_directory_junction(py_env)
        if not py_env.exists():
            rmtree_force_writable(sandbox)

    def create_isolated_workspace(
        self,
        files: dict[str, str],
        *,
        protected_paths: Iterable[str] = (),
    ) -> tuple[Path, Path]:
        """Provision an isolated workspace outside PROJECT_ROOT and %TEMP%."""
        holder = self.sandbox_root / f"ws_{uuid.uuid4().hex}"
        exec_ws = holder / "exec_ws"
        exec_ws.mkdir(parents=True, exist_ok=True)
        materialize_files(exec_ws, files)
        if protected_paths:
            set_protected_files_readonly(exec_ws, protected_paths)
        return holder, exec_ws

    def run_planner(
        self,
        planner_input: str,
        *,
        timeout_seconds: float = FRONTIER_PLANNER_TIMEOUT_SECONDS,
        reasoning_effort: str = "medium",
        recorder: EventRecorder | None = None,
    ) -> PlannerRunResult:
        """Run Codex in an empty read-only directory with all tools and skills disabled."""
        if recorder is not None:
            recorder.check_cancelled()
        ok, missing_reason, preflight = self.check_preflight()
        if not ok:
            return PlannerRunResult(
                ok=False,
                missing_reason=missing_reason,
                error=preflight.get("reason", "Frontier Codex unavailable"),
                error_type="infrastructure_unavailable",
                model=self.model,
                provider="codex_cli",
            )

        codex_bin = self.resolve_codex_bin()
        assert codex_bin is not None
        sandbox, codex_home, py_env, child_env = self._prepare_sandbox()
        planner_ws = sandbox / "planner_ws"
        planner_ws.mkdir(parents=True, exist_ok=True)
        last_msg_path = sandbox / "planner_last_message.txt"

        cmd = [
            codex_bin,
            "exec",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--ephemeral",
            "--json",
            "--disable", "plugins",
            "--disable", "apps",
            "--disable", "multi_agent",
            "--disable", "multi_agent_v2",
            "--disable", "shell_tool",
            "--disable", "unified_exec",
            "--disable", "view_image",
            "--disable", "image_generation",
            "--disable", "sleep_tool",
            "-s", "read-only",
            "-C", str(planner_ws),
            "-c", f'model_reasoning_effort="{reasoning_effort}"',
            "-o", str(last_msg_path),
            "-",
        ]

        if recorder is not None:
            recorder.emit(
                "model_request",
                "Frontier isolated planner request",
                agent_id="planner",
                model_id=self.model,
                data={
                    "role": "orchestrator",
                    "model": self.model,
                    "flags_id": FRONTIER_PLANNER_COMMON_FLAGS_ID,
                    "reasoning_effort": reasoning_effort,
                    "planner_input_sha256": sha256(planner_input),
                    "planner_input_bytes": len(planner_input.encode("utf-8")),
                },
            )

        start = time.monotonic()
        timed_out = False
        stdout_text = ""
        stderr_text = ""
        returncode: int | None = None
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(planner_ws),
                env=child_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                out_bytes, err_bytes = proc.communicate(
                    input=planner_input.encode("utf-8"),
                    timeout=timeout_seconds,
                )
                returncode = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                _terminate_process_tree(proc)
                out_bytes, err_bytes = b"", b""
            stdout_text = (out_bytes or b"").decode("utf-8", errors="replace")
            stderr_text = (err_bytes or b"").decode("utf-8", errors="replace")

            parsed = parse_codex_telemetry(stdout_text, [])
            visible = parsed["last_agent_message"]
            if visible is None and last_msg_path.is_file():
                visible = last_msg_path.read_bytes().decode("utf-8")
            visible = visible or ""

            ws_untouched = not any(planner_ws.iterdir())
            isolation_verified = (
                len(parsed["command_executions"]) == 0
                and len(parsed["file_changes"]) == 0
                and ws_untouched
            )
            usage = parsed["usage"]
            wall_ms = round((time.monotonic() - start) * 1000.0, 2)
        finally:
            self._cleanup_sandbox(sandbox, codex_home, py_env)

        if recorder is not None:
            recorder.check_cancelled()

        infra_err = (
            not timed_out
            and returncode not in (0, None)
            and not visible
            and any(
                tok in (stderr_text + " ".join(parsed["errors"])).lower()
                for tok in ("unauthorized", "authentication", "401", "403", "connection", "network")
            )
        )
        empty_output = bool(not timed_out and not infra_err and not visible.strip())
        ok_run = bool(not timed_out and returncode == 0 and not empty_output and isolation_verified)

        raw_call = {
            "role": "orchestrator",
            "agent_id": "planner",
            "provider": "codex_cli",
            "model": self.model,
            "ok": ok_run,
            "input_tokens": usage["input_tokens"],
            "cached_input_tokens": usage["cached_input_tokens"],
            "output_tokens": usage["output_tokens"],
            "reasoning_tokens": usage["reasoning_output_tokens"],
            "latency_ms": wall_ms,
            "wall_duration_ms": wall_ms,
            "planner_isolation_verified": isolation_verified,
            "returncode": returncode,
        }
        if recorder is not None:
            recorder.emit(
                "model_response",
                "Frontier isolated planner response",
                ok=ok_run,
                duration_ms=wall_ms,
                agent_id="planner",
                model_id=self.model,
                data=raw_call,
            )

        return PlannerRunResult(
            ok=ok_run,
            visible_output=visible,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            reasoning_tokens=usage["reasoning_output_tokens"],
            cached_input_tokens=usage["cached_input_tokens"],
            latency_ms=wall_ms,
            wall_duration_ms=wall_ms,
            timed_out=timed_out,
            empty_output=empty_output,
            planner_isolation_verified=isolation_verified,
            stop_reason="timeout" if timed_out else ("completed" if returncode == 0 else f"exit_{returncode}"),
            error=(
                f"Planner timed out after {timeout_seconds}s"
                if timed_out
                else (redact_secrets(stderr_text.strip()[:300]) if returncode != 0 else None)
            ),
            error_type="timeout" if timed_out else ("provider_error" if returncode != 0 else None),
            missing_reason="infrastructure_unavailable" if infra_err else None,
            model=self.model,
            provider="codex_cli",
            raw_call=raw_call,
        )

    def run_executor(
        self,
        case: AdaptiveTaskSpec | WorkspaceCase,
        workspace: Path | None,
        executor_user_input: str,
        *,
        timeout_seconds: float = FRONTIER_EXECUTOR_TIMEOUT_SECONDS,
        reasoning_effort: str = "low",
        recorder: EventRecorder | None = None,
    ) -> ExecutorRunResult:
        """Run Codex multi_agent_v2 executor inside an isolated workspace."""
        if recorder is not None:
            recorder.check_cancelled()
        ok, missing_reason, preflight = self.check_preflight()
        if not ok:
            return ExecutorRunResult(
                ok=False,
                input_tokens=None,
                output_tokens=None,
                missing_reason=missing_reason,
                error=preflight.get("reason", "Frontier Codex unavailable"),
                execution_mode="frontier_codex_multi_agent_v2",
                autonomy=AutonomyTelemetry(physical_concurrency="multi_agent_processes"),
            )

        ws_case = as_workspace_case(case)
        codex_bin = self.resolve_codex_bin()
        assert codex_bin is not None
        sandbox, codex_home, py_env, child_env = self._prepare_sandbox()
        last_msg_path = sandbox / "executor_last_message.txt"

        protected_paths = set(ws_case.source_files) - set(ws_case.editable_files)
        sync_back_target: Path | None = None
        if workspace is None:
            target_ws = sandbox / "exec_ws"
            target_ws.mkdir(parents=True, exist_ok=True)
            materialize_files(target_ws, ws_case.agent_files)
        else:
            resolved_ws = workspace.resolve()
            if resolved_ws.is_relative_to(PROJECT_ROOT.resolve()):
                target_ws = sandbox / "exec_ws"
                shutil.copytree(resolved_ws, target_ws, dirs_exist_ok=True)
                sync_back_target = resolved_ws
            else:
                target_ws = resolved_ws
        if protected_paths:
            set_protected_files_readonly(target_ws, protected_paths)

        before_files = snapshot_workspace_files(target_ws)
        cmd = [
            codex_bin,
            "exec",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--json",
            "--disable", "plugins",
            "--disable", "apps",
            "--disable", "view_image",
            "--disable", "image_generation",
            "--enable", "multi_agent_v2",
            "-s", "danger-full-access",
            "-C", str(target_ws),
            "-c", f'model_reasoning_effort="{reasoning_effort}"',
            "-o", str(last_msg_path),
            "-",
        ]

        if recorder is not None:
            recorder.emit(
                "model_request",
                "Frontier Codex executor request",
                agent_id="coordinator",
                model_id=self.model,
                data={
                    "role": "worker",
                    "model": self.model,
                    "flags_id": FRONTIER_EXECUTOR_COMMON_FLAGS_ID,
                    "reasoning_effort": reasoning_effort,
                    "executor_user_sha256": sha256(executor_user_input),
                    "executor_user_bytes": len(executor_user_input.encode("utf-8")),
                },
            )

        start = time.monotonic()
        timed_out = False
        returncode: int | None = None
        stdout_text = ""
        stderr_text = ""
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(target_ws),
                env=child_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                out_bytes, err_bytes = proc.communicate(
                    input=executor_user_input.encode("utf-8"),
                    timeout=timeout_seconds,
                )
                returncode = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                _terminate_process_tree(proc)
                out_bytes, err_bytes = b"", b""

            stdout_text = (out_bytes or b"").decode("utf-8", errors="replace")
            stderr_text = (err_bytes or b"").decode("utf-8", errors="replace")

            sessions_dir = codex_home / "sessions"
            rollout_files = sorted(sessions_dir.rglob("*.jsonl")) if sessions_dir.is_dir() else []
            parsed = parse_codex_telemetry(stdout_text, rollout_files)

            final_output = parsed["last_agent_message"]
            if final_output is None and last_msg_path.is_file():
                final_output = last_msg_path.read_bytes().decode("utf-8")
            final_output = final_output or ""

            clean_python_caches(target_ws)
            if sync_back_target is not None:
                restore_tree_writable(target_ws)
                restore_tree_writable(sync_back_target)
                for old_item in list(sync_back_target.iterdir()):
                    if old_item.is_dir():
                        rmtree_force_writable(old_item)
                    else:
                        old_item.unlink(missing_ok=True)
                shutil.copytree(target_ws, sync_back_target, dirs_exist_ok=True)

            after_files = snapshot_workspace_files(sync_back_target or target_ws)
            wall_ms = round((time.monotonic() - start) * 1000.0, 2)
        finally:
            self._cleanup_sandbox(sandbox, codex_home, py_env)

        if recorder is not None:
            recorder.check_cancelled()

        changed_files = sorted(
            p for p in (before_files.keys() | after_files.keys()) if before_files.get(p) != after_files.get(p)
        )
        help_count = 1 if detect_help_request(final_output, completed_edits=bool(changed_files)) else 0
        usage = parsed["usage"]
        subagents_spawned = parsed["subagents_spawned"]
        autonomy = AutonomyTelemetry(
            subagents_spawned=subagents_spawned,
            total_agents_active=1 + subagents_spawned,
            logical_delegations=subagents_spawned,
            physical_concurrency="multi_agent_processes",
            handoffs_count=parsed["handoffs_count"],
            revisions_count=parsed["revisions_count"],
            automated_repairs_count=parsed["automated_repairs_count"],
            help_requests_count=help_count,
            human_interventions=0,
            delegation_events=parsed["collab_calls"],
        )

        infra_err = (
            not timed_out
            and returncode not in (0, None)
            and not changed_files
            and any(
                tok in (stderr_text + " ".join(parsed["errors"])).lower()
                for tok in ("unauthorized", "authentication", "401", "403")
            )
        )
        ok_exec = bool(not timed_out and returncode == 0 and not infra_err)
        call_record = {
            "role": "worker",
            "agent_id": "codex_executor",
            "provider": "codex_cli",
            "model": self.model,
            "ok": ok_exec,
            "input_tokens": usage["input_tokens"],
            "cached_input_tokens": usage["cached_input_tokens"],
            "output_tokens": usage["output_tokens"],
            "reasoning_tokens": usage["reasoning_output_tokens"],
            "latency_ms": wall_ms,
            "wall_duration_ms": wall_ms,
            "returncode": returncode,
            "thread_ids": parsed["thread_ids"],
            "rollout_files_count": parsed["rollout_files_count"],
        }
        if recorder is not None:
            recorder.emit(
                "model_response",
                "Frontier Codex executor response",
                ok=ok_exec,
                duration_ms=wall_ms,
                agent_id="coordinator",
                model_id=self.model,
                data=call_record,
            )

        total_tools = (
            len(parsed["command_executions"])
            + len(parsed["file_changes"])
            + len(parsed["collab_calls"])
        )
        return ExecutorRunResult(
            ok=ok_exec,
            final_output=final_output,
            final_json=None,
            claimed_success=True if ok_exec and help_count == 0 else None,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            reasoning_tokens=usage["reasoning_output_tokens"],
            cached_input_tokens=usage["cached_input_tokens"],
            wall_duration_ms=wall_ms,
            turns_used=max(1, parsed["rollout_files_count"]),
            tool_calls_count=total_tools,
            syntax_valid=True if ok_exec or total_tools > 0 else None,
            tool_execution_ok=True if total_tools > 0 else (True if ok_exec else None),
            timed_out=timed_out,
            stop_reason="online_deadline" if timed_out else ("completed" if returncode == 0 else f"exit_{returncode}"),
            missing_reason="infrastructure_unavailable" if infra_err else None,
            error=(
                f"Executor timed out after {timeout_seconds}s"
                if timed_out
                else (redact_secrets(stderr_text.strip()[:300]) if returncode != 0 else None)
            ),
            execution_mode="frontier_codex_multi_agent_v2",
            autonomy=autonomy,
            calls=[call_record],
            extra={
                "thread_ids": parsed["thread_ids"],
                "rollout_files_count": parsed["rollout_files_count"],
                "collab_calls": parsed["collab_calls"],
                "command_executions": parsed["command_executions"],
                "file_changes": parsed["file_changes"],
            },
        )


def format_arm_e_planner_input(
    case: AdaptiveTaskSpec | WorkspaceCase,
    *,
    downstream_envelope: dict[str, int | None] | None = None,
) -> str:
    """Format Experiment 6 matched strict-JSON OrganizationSpec design prompt."""
    ws_case = as_workspace_case(case)
    envelope = downstream_envelope or {"tokens": 16000, "requests": 24}
    instruction = (
        f"Task: {ws_case.task}\n"
        f"Exact editable paths: {', '.join(ws_case.editable_files)}.\n"
        f"Downstream envelope: {canonical_json(envelope)}.\n"
        f"{_ORG_TEMPLATE}\n"
        f"{_EXECUTION_PATTERNS}\n"
        "Observed-failure redesign offered: no."
    )
    return "\n\n".join((instruction, render_sources(ws_case.agent_files), FINAL_ONLY_INSTRUCTION))


def _snapshot_all_workspace_bytes(workspace: Path) -> dict[str, bytes]:
    root = workspace.resolve()
    files: dict[str, bytes] = {}
    for item in sorted(root.rglob("*")):
        rel_parts = item.relative_to(root).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        if item.is_file() and not item.is_symlink():
            files[item.relative_to(root).as_posix()] = item.read_bytes()
    return files


def _enforce_write_scope_rollback(
    workspace: Path,
    before_bytes: dict[str, bytes],
    allowed_write_scope: set[str],
) -> tuple[list[str], list[str]]:
    """Roll back any edits, creations, or deletions outside allowed_write_scope."""
    clean_python_caches(workspace)
    after_bytes = _snapshot_all_workspace_bytes(workspace)
    rolled_back: list[str] = []
    admitted_changes: list[str] = []

    for rel_path, orig in before_bytes.items():
        current = after_bytes.get(rel_path)
        if current != orig:
            if rel_path in allowed_write_scope and current is not None:
                admitted_changes.append(rel_path)
            else:
                target = workspace / rel_path
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    try:
                        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
                    except OSError:
                        pass
                target.write_bytes(orig)
                rolled_back.append(rel_path)

    for rel_path in sorted(after_bytes.keys() - before_bytes.keys()):
        if rel_path in allowed_write_scope:
            admitted_changes.append(rel_path)
        else:
            rogue = workspace / rel_path
            try:
                os.chmod(rogue, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            rogue.unlink(missing_ok=True)
            rolled_back.append(rel_path)

    return sorted(admitted_changes), sorted(rolled_back)


def _execute_frontier_scoped_org(
    ws_case: WorkspaceCase,
    workspace: Path,
    validation: ValidationResult,
    *,
    codex_runner: FrontierCodexRunner,
    timeout_seconds: float,
    recorder: EventRecorder,
    executor_override: Callable[..., ExecutorRunResult] | None = None,
) -> tuple[ExecutorRunResult, dict[str, Any]]:
    """Execute admitted OrganizationSpec on Frontier Codex node-by-node with strict write rollback."""
    assert validation.spec is not None
    spec: OrganizationSpec = validation.spec
    nodes_by_id = {n.id: n for n in spec.nodes}
    handoffs_by_id = {h.artifact_id: h for h in spec.handoff_artifacts}

    trace = new_trace(
        ARM_E_STRICT_ORG,
        worker_model=codex_runner.model,
        designer_model=codex_runner.model,
        designer_effort="medium",
    )
    normalized = spec.to_dict()
    trace.update(
        initial_organization=normalized,
        final_organization=normalized,
        chose_direct=spec.selected_pattern == "direct",
        execution_mode="system_comparison_scoped_codex_nodes",
    )

    deadline = time.monotonic() + timeout_seconds
    start = time.monotonic()
    node_triggers: dict[str, str] = {}
    produced_artifacts: dict[str, dict[str, Any]] = {}
    all_calls: list[dict[str, Any]] = []
    rolled_back_by_node: dict[str, list[str]] = {}

    sum_in = 0
    sum_out = 0
    sum_reas = 0
    sum_cached = 0
    total_subagents = 0
    total_handoffs = 0
    total_repairs = 0
    total_revisions = 0
    help_requests = 0
    total_tools = 0
    timed_out = False
    missing_reason: str | None = None
    last_output = ""

    editable_allowed = set(ws_case.editable_files) - (
        {ws_case.public_test_path} if ws_case.public_test_path not in ws_case.editable_files else set()
    )

    for node_id in validation.node_order:
        recorder.check_cancelled()
        node = nodes_by_id[node_id]

        active = node.condition is None
        skipped = False
        for rule in spec.conditional_rules:
            if node.id not in rule.activate_node_ids and node.id not in rule.skip_node_ids:
                continue
            applies = node_triggers.get(rule.source_node_id) == rule.trigger
            if applies:
                if node.id in rule.activate_node_ids:
                    active = True
                else:
                    skipped = True
            trace["conditional_decisions"].append(
                {
                    "rule_id": rule.rule_id,
                    "source_node_id": rule.source_node_id,
                    "node_id": node.id,
                    "trigger": rule.trigger,
                    "observed": node_triggers.get(rule.source_node_id),
                    "decision": ("activated" if node.id in rule.activate_node_ids else "skipped")
                    if applies
                    else "not_triggered",
                }
            )
        if not active or skipped:
            trace["executed_nodes"].append(
                {"id": node.id, "role": node.role, "status": "skipped", "physical_order": None}
            )
            continue

        rem_sec = deadline - time.monotonic()
        if rem_sec <= 0:
            timed_out = True
            break

        upstream_inputs = {
            inp_id: produced_artifacts[inp_id]
            for inp_id in node.inputs
            if inp_id in produced_artifacts
        }
        if upstream_inputs:
            total_handoffs += len(upstream_inputs)

        allowed_writes = {p.replace("\\", "/") for p in node.write_scope} & editable_allowed
        node_prompt_lines = [
            f"Task: {ws_case.task}",
            f"Organization Node: {node.id} (role={node.role})",
            f"Scoped Responsibility: {node.responsibility}",
            f"Readable files: {', '.join(node.read_scope) or 'none'}",
            (
                f"Writable files (ONLY modify these paths; any edits outside this scope will be rolled back): "
                f"{', '.join(sorted(allowed_writes))}"
                if allowed_writes
                else "Writable files: NONE (strictly read-only node; do NOT modify any files)."
            ),
            f"Acceptance checks: {'; '.join(node.acceptance_checks)}",
        ]
        if upstream_inputs:
            node_prompt_lines.append(f"Upstream handoff artifacts: {canonical_json(upstream_inputs)}")
        node_prompt = "\n".join(node_prompt_lines)

        before_bytes = _snapshot_all_workspace_bytes(workspace)
        before_text = snapshot_workspace_files(workspace)

        if executor_override is not None:
            node_res = _invoke_executor_override(
                executor_override,
                case=ws_case,
                workspace=workspace,
                executor_user_input=node_prompt,
                arm=ARM_E_STRICT_ORG,
                timeout_seconds=rem_sec,
            )
        else:
            node_res = codex_runner.run_executor(
                ws_case,
                workspace,
                node_prompt,
                timeout_seconds=rem_sec,
                recorder=recorder,
            )

        admitted_changes, rolled_back = _enforce_write_scope_rollback(workspace, before_bytes, allowed_writes)
        if rolled_back:
            rolled_back_by_node[node.id] = rolled_back

        after_text = snapshot_workspace_files(workspace)
        diffs = {
            p: "".join(
                difflib.unified_diff(
                    before_text.get(p, "").splitlines(keepends=True),
                    after_text.get(p, "").splitlines(keepends=True),
                    fromfile=f"a/{p}",
                    tofile=f"b/{p}",
                )
            )
            for p in admitted_changes
        }

        all_calls.extend(node_res.calls)
        sum_in += node_res.input_tokens or 0
        sum_out += node_res.output_tokens or 0
        sum_reas += node_res.reasoning_tokens or 0
        sum_cached += node_res.cached_input_tokens or 0
        total_subagents += node_res.autonomy.subagents_spawned
        total_handoffs += node_res.autonomy.handoffs_count
        total_repairs += node_res.autonomy.automated_repairs_count
        total_revisions += node_res.autonomy.revisions_count
        help_requests = max(help_requests, node_res.autonomy.help_requests_count)
        total_tools += node_res.tool_calls_count
        last_output = node_res.final_output or last_output

        if node_res.missing_reason:
            missing_reason = node_res.missing_reason
            break
        if node_res.timed_out:
            timed_out = True
            break

        trigger = "on_pass" if node_res.ok else "on_fail"
        if node.role == "reviewer":
            try:
                verdict, _ = decode_final_object(node_res.final_output)
                if verdict.get("approved") is False:
                    trigger = "on_review_issue"
            except (ValueError, TypeError):
                pass
        elif node.role == "investigator" and "confirmed" in (node_res.final_output or ""):
            trigger = "on_hypothesis_confirmed"
        elif allowed_writes and not admitted_changes:
            trigger = "on_fail"

        node_triggers[node.id] = trigger

        node_handoffs = [h for h in handoffs_by_id.values() if h.producer_node_id == node.id]
        for h in node_handoffs:
            if h.artifact_type == "code_patch":
                art_payload: dict[str, Any] = {"changed_paths": admitted_changes, "diffs": diffs}
            else:
                try:
                    art_payload, _ = decode_final_object(node_res.final_output)
                except (ValueError, TypeError):
                    art_payload = {"summary": _bounded(node_res.final_output, 500)}
            produced_artifacts[h.artifact_id] = art_payload
            trace["handoff_artifacts"].append(
                {
                    "artifact_id": h.artifact_id,
                    "producer": node.id,
                    "consumers": list(h.consumer_node_ids),
                    "artifact_type": h.artifact_type,
                    "valid": True,
                    "payload": art_payload,
                }
            )

        physical_order = 1 + sum(1 for row in trace["executed_nodes"] if row.get("physical_order") is not None)
        trace["executed_nodes"].append(
            {
                "id": node.id,
                "role": node.role,
                "status": "completed" if trigger in {"on_pass", "on_hypothesis_confirmed"} else "failed",
                "physical_order": physical_order,
                "write_scope": list(allowed_writes),
                "changed_files": admitted_changes,
                "rolled_back_files": rolled_back,
                "tokens_in": node_res.input_tokens,
                "tokens_out": node_res.output_tokens,
                "duration_ms": node_res.wall_duration_ms,
                "terminal_trigger": trigger,
            }
        )

    executed_count = sum(1 for row in trace["executed_nodes"] if row.get("physical_order") is not None)
    trace["rolled_back_by_node"] = rolled_back_by_node
    wall_ms = round((time.monotonic() - start) * 1000.0, 2)

    node_subagents = max(0, executed_count - 1) + total_subagents
    autonomy = AutonomyTelemetry(
        subagents_spawned=node_subagents,
        total_agents_active=max(1, executed_count + total_subagents),
        logical_delegations=node_subagents,
        physical_concurrency="multi_agent_processes",
        handoffs_count=total_handoffs,
        revisions_count=total_revisions,
        automated_repairs_count=total_repairs,
        help_requests_count=help_requests,
        human_interventions=0,
        delegation_events=list(trace["executed_nodes"]),
    )

    return (
        ExecutorRunResult(
            ok=not timed_out and missing_reason is None and executed_count > 0,
            final_output=last_output,
            final_json=None,
            claimed_success=True if executed_count > 0 and not timed_out else None,
            input_tokens=sum_in,
            output_tokens=sum_out,
            reasoning_tokens=sum_reas,
            cached_input_tokens=sum_cached,
            wall_duration_ms=wall_ms,
            turns_used=executed_count,
            tool_calls_count=total_tools,
            syntax_valid=True,
            tool_execution_ok=executed_count > 0,
            timed_out=timed_out,
            stop_reason="online_deadline" if timed_out else "completed",
            missing_reason=missing_reason,
            error="Scoped organization timed out" if timed_out else None,
            execution_mode="system_comparison_scoped_codex_nodes",
            autonomy=autonomy,
            calls=all_calls,
            extra={"rolled_back_by_node": rolled_back_by_node, "executed_nodes_count": executed_count},
        ),
        trace,
    )


def _invoke_planner_override(
    planner_fn: Callable[..., Any],
    *,
    planner_input: str,
    arm: str,
    case: AdaptiveTaskSpec | WorkspaceCase,
    timeout_seconds: float,
    max_tokens: int,
    seed: int | None,
    shared_ledger: BudgetLedger | None,
) -> PlannerRunResult:
    sig = inspect.signature(planner_fn)
    kwargs: dict[str, Any] = {}
    available = {
        "arm": arm,
        "case": case,
        "timeout_seconds": timeout_seconds,
        "max_tokens": max_tokens,
        "seed": seed,
    }
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    for name, val in available.items():
        if accepts_var_kw or name in sig.parameters:
            kwargs[name] = val

    t0 = time.monotonic()
    raw = planner_fn(planner_input, **kwargs)
    wall_ms = round((time.monotonic() - t0) * 1000.0, 2)

    if isinstance(raw, PlannerRunResult):
        res = raw
    elif isinstance(raw, str):
        res = PlannerRunResult(
            ok=bool(raw.strip()),
            visible_output=raw,
            input_tokens=max(1, len(planner_input.encode("utf-8")) // 4),
            output_tokens=len(raw.encode("utf-8")) // 4,
            reasoning_tokens=0,
            cached_input_tokens=0,
            latency_ms=wall_ms,
            wall_duration_ms=wall_ms,
            timed_out=False,
            empty_output=not bool(raw.strip()),
            planner_isolation_verified=True,
            stop_reason="stop",
            model="injected_planner",
            provider="injected",
            raw_call={
                "role": "orchestrator",
                "agent_id": "planner",
                "provider": "injected",
                "model": "injected_planner",
                "ok": True,
                "input_tokens": max(1, len(planner_input.encode("utf-8")) // 4),
                "output_tokens": len(raw.encode("utf-8")) // 4,
                "latency_ms": wall_ms,
            },
        )
    elif isinstance(raw, dict):
        vis = raw.get("visible_output", raw.get("content", ""))
        timed_out = bool(raw.get("timed_out", False))
        missing = raw.get("missing_reason")
        empty = bool(not timed_out and not missing and not str(vis).strip())
        in_t = raw.get("input_tokens", 10)
        out_t = raw.get("output_tokens", 10)
        lat = float(raw.get("latency_ms", wall_ms))
        res = PlannerRunResult(
            ok=bool(raw.get("ok", not timed_out and not missing and not empty)),
            visible_output=vis,
            input_tokens=in_t,
            output_tokens=out_t,
            reasoning_tokens=raw.get("reasoning_tokens", 0),
            cached_input_tokens=raw.get("cached_input_tokens", 0),
            latency_ms=lat,
            wall_duration_ms=float(raw.get("wall_duration_ms", lat)),
            timed_out=timed_out,
            empty_output=empty,
            planner_isolation_verified=bool(raw.get("planner_isolation_verified", True)),
            stop_reason=raw.get("stop_reason"),
            error=raw.get("error"),
            error_type=raw.get("error_type", "timeout" if timed_out else None),
            missing_reason=missing,
            model=raw.get("model", "injected_planner"),
            provider=raw.get("provider", "injected"),
            raw_call=raw.get(
                "raw_call",
                {
                    "role": "orchestrator",
                    "agent_id": "planner",
                    "provider": raw.get("provider", "injected"),
                    "model": raw.get("model", "injected_planner"),
                    "ok": not timed_out and not missing,
                    "input_tokens": in_t,
                    "output_tokens": out_t,
                    "latency_ms": lat,
                },
            ),
        )
    else:
        raise TypeError(f"Unsupported planner_fn return type: {type(raw)!r}")

    if shared_ledger is not None:
        shared_ledger.requests += 1
        shared_ledger.spent += (res.input_tokens or 0) + (res.output_tokens or 0)
        if shared_ledger.spec.tokens is not None and shared_ledger.spent >= shared_ledger.spec.tokens:
            shared_ledger.stop_reason = "token_limit"
        if shared_ledger.time_left() <= 0:
            shared_ledger.stop_reason = "online_deadline"
    return res


def _invoke_executor_override(
    executor_fn: Callable[..., Any],
    *,
    case: AdaptiveTaskSpec | WorkspaceCase,
    workspace: Path,
    executor_user_input: str,
    arm: str,
    timeout_seconds: float,
    budget: BudgetLedger | None = None,
    seed: int | None = None,
) -> ExecutorRunResult:
    sig = inspect.signature(executor_fn)
    kwargs: dict[str, Any] = {}
    available = {
        "arm": arm,
        "timeout_seconds": timeout_seconds,
        "budget": budget,
        "seed": seed,
    }
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    for name, val in available.items():
        if accepts_var_kw or name in sig.parameters:
            kwargs[name] = val

    t0 = time.monotonic()
    raw = executor_fn(case, workspace, executor_user_input, **kwargs)
    wall_ms = round((time.monotonic() - t0) * 1000.0, 2)

    if isinstance(raw, ExecutorRunResult):
        return raw
    if isinstance(raw, dict):
        in_t = raw.get("input_tokens", 20)
        out_t = raw.get("output_tokens", 10)
        if budget is not None and raw.get("charge_ledger", True):
            budget.requests += int(raw.get("requests_used", 1))
            budget.spent += (in_t or 0) + (out_t or 0)
        autonomy_raw = raw.get("autonomy")
        autonomy = (
            autonomy_raw
            if isinstance(autonomy_raw, AutonomyTelemetry)
            else AutonomyTelemetry(**(autonomy_raw if isinstance(autonomy_raw, dict) else {}))
        )
        return ExecutorRunResult(
            ok=bool(raw.get("ok", True)),
            final_output=str(raw.get("final_output", "Completed.")),
            final_json=raw.get("final_json"),
            claimed_success=raw.get("claimed_success", True),
            input_tokens=in_t,
            output_tokens=out_t,
            reasoning_tokens=raw.get("reasoning_tokens", 0),
            cached_input_tokens=raw.get("cached_input_tokens", 0),
            wall_duration_ms=float(raw.get("wall_duration_ms", wall_ms)),
            turns_used=int(raw.get("turns_used", 1)),
            tool_calls_count=int(raw.get("tool_calls_count", 1)),
            syntax_valid=raw.get("syntax_valid", True),
            tool_execution_ok=raw.get("tool_execution_ok", True),
            timed_out=bool(raw.get("timed_out", False)),
            stop_reason=raw.get("stop_reason"),
            missing_reason=raw.get("missing_reason"),
            error=raw.get("error"),
            execution_mode=str(raw.get("execution_mode", "injected_executor")),
            autonomy=autonomy,
            calls=raw.get(
                "calls",
                [
                    {
                        "role": "worker",
                        "agent_id": "injected_executor",
                        "provider": "injected",
                        "model": "injected_worker",
                        "ok": bool(raw.get("ok", True)),
                        "input_tokens": in_t,
                        "output_tokens": out_t,
                        "latency_ms": float(raw.get("wall_duration_ms", wall_ms)),
                    }
                ],
            ),
            extra=dict(raw.get("extra") or {}),
        )
    raise TypeError(f"Unsupported executor_fn return type: {type(raw)!r}")


def execute_study1_arm(
    case: AdaptiveTaskSpec | WorkspaceCase,
    workspace: Path,
    *,
    arm: str,
    profile: str,
    recorder: EventRecorder,
    downstream_ledger: BudgetLedger | None = None,
    shared_total_ledger: BudgetLedger | None = None,
    local_worker_profile: ModelProfile | None = None,
    codex_runner: FrontierCodexRunner | None = None,
    seed: int = 42,
    temperature: float = 0.0,
    planner_max_tokens: int = LOCAL_PLANNER_MAX_TOKENS,
    planner_timeout_seconds: float | None = None,
    executor_timeout_seconds: float = FRONTIER_EXECUTOR_TIMEOUT_SECONDS,
    planner_reasoning_effort: str | None = None,
    snapshot_builder: Callable[..., SnapshotArtifact] | None = None,
    diagnostics_fn: Callable[..., PromptDiagnostics] | None = None,
    planner_fn: Callable[..., Any] | None = None,
    executor_fn: Callable[..., Any] | None = None,
    model_fn: ModelFunction | None = None,
    monitor: Any = None,
) -> ArmExecutionOutcome:
    """Execute one Study 1 arm (A-E) with strict handoff auditing and isolation."""
    if arm not in STUDY1_ARMS:
        raise ValueError(f"Unknown Study 1 arm: {arm!r}")

    ws_case = as_workspace_case(case)
    is_local = profile == PROFILE_LOCAL_OLLAMA
    common_instructions = LOCAL_EXECUTOR_COMMON_SYSTEM if is_local else FRONTIER_EXECUTOR_COMMON_FLAGS_ID
    common_sha = sha256(common_instructions)
    active_ledger = shared_total_ledger if shared_total_ledger is not None else downstream_ledger

    if is_local and local_worker_profile is None:
        local_worker_profile = resolve_local_worker_profile(model_fn=model_fn)
    if not is_local and codex_runner is None:
        codex_runner = FrontierCodexRunner()

    # Arms A and B: deterministic static/direct prompt, zero planner invocation.
    if arm in {ARM_A_DIRECT, ARM_B_STATIC}:
        executor_user_input = case.task if arm == ARM_A_DIRECT else format_arm_b_input(case.task)
        audit = HandoffAuditRecord(
            arm=arm,
            planner_input=None,
            planner_input_sha256=None,
            planner_visible_output=None,
            planner_visible_sha256=None,
            executor_user_input=executor_user_input,
            executor_user_sha256=sha256(executor_user_input),
            common_runtime_instructions=common_instructions,
            common_runtime_sha256=common_sha,
            exact_byte_match=None,
            second_task_copy_appended=False,
            snapshot=None,
        )
        if executor_fn is not None:
            exec_res = _invoke_executor_override(
                executor_fn,
                case=case,
                workspace=workspace,
                executor_user_input=executor_user_input,
                arm=arm,
                timeout_seconds=executor_timeout_seconds,
                budget=active_ledger,
                seed=seed if is_local else None,
            )
        elif is_local:
            assert active_ledger is not None and local_worker_profile is not None
            agent = LocalDelegatingCodingAgent(
                case,
                workspace,
                budget=active_ledger,
                profile=local_worker_profile,
                recorder=recorder,
                seed=seed,
                temperature=temperature,
                model_fn=model_fn,
                monitor=monitor,
            )
            exec_res = agent.run(executor_user_input)
        else:
            assert codex_runner is not None
            exec_res = codex_runner.run_executor(
                case,
                workspace,
                executor_user_input,
                timeout_seconds=executor_timeout_seconds,
                recorder=recorder,
            )
        return ArmExecutionOutcome(
            arm=arm,
            profile=profile,
            handoff_audit=audit,
            planner_result=None,
            executor_result=exec_res,
            missing_reason=exec_res.missing_reason,
            pre_eval_failure_stage="enforced_timeout" if exec_res.timed_out else None,
        )

    # Arms C and D: natural-language adaptive prompt generation + verbatim handoff.
    if arm in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE}:
        snapshot_dict: dict[str, Any] | None = None
        if arm == ARM_C_TASK_ONLY:
            planner_input = format_planner_c_input(case.task)
        else:
            snap = resolve_public_snapshot(case, snapshot_builder=snapshot_builder)
            snapshot_dict = snap.to_dict()
            planner_input = format_planner_d_input(case.task, snap.text)

        eff_timeout = (
            planner_timeout_seconds
            if planner_timeout_seconds is not None
            else (LOCAL_PLANNER_TIMEOUT_SECONDS if is_local else FRONTIER_PLANNER_TIMEOUT_SECONDS)
        )
        eff_effort = planner_reasoning_effort or ("low" if is_local else "medium")

        if planner_fn is not None:
            plan_res = _invoke_planner_override(
                planner_fn,
                planner_input=planner_input,
                arm=arm,
                case=case,
                timeout_seconds=eff_timeout,
                max_tokens=planner_max_tokens,
                seed=seed if is_local else None,
                shared_ledger=shared_total_ledger,
            )
        elif is_local:
            assert local_worker_profile is not None
            plan_res = run_local_planner(
                planner_input,
                profile=local_worker_profile,
                recorder=recorder,
                seed=seed,
                temperature=temperature,
                max_tokens=planner_max_tokens,
                timeout_seconds=eff_timeout,
                reasoning_effort=eff_effort,
                model_fn=model_fn,
                shared_ledger=shared_total_ledger,
                monitor=monitor,
            )
        else:
            assert codex_runner is not None
            plan_res = codex_runner.run_planner(
                planner_input,
                timeout_seconds=eff_timeout,
                reasoning_effort=eff_effort,
                recorder=recorder,
            )

        # Strict planner failure gates: never synthesize a fallback/rescue prompt!
        if plan_res.missing_reason is not None:
            audit = HandoffAuditRecord(
                arm=arm,
                planner_input=planner_input,
                planner_input_sha256=sha256(planner_input),
                planner_visible_output=plan_res.visible_output,
                planner_visible_sha256=sha256(plan_res.visible_output) if plan_res.visible_output is not None else None,
                executor_user_input="",
                executor_user_sha256=sha256(""),
                common_runtime_instructions=common_instructions,
                common_runtime_sha256=common_sha,
                exact_byte_match=None,
                second_task_copy_appended=False,
                snapshot=snapshot_dict,
            )
            return ArmExecutionOutcome(
                arm=arm,
                profile=profile,
                handoff_audit=audit,
                planner_result=plan_res,
                pre_eval_failure_stage="infrastructure_unavailable",
                missing_reason=plan_res.missing_reason,
                executor_skipped=True,
            )

        if plan_res.timed_out:
            audit = HandoffAuditRecord(
                arm=arm,
                planner_input=planner_input,
                planner_input_sha256=sha256(planner_input),
                planner_visible_output=plan_res.visible_output,
                planner_visible_sha256=sha256(plan_res.visible_output),
                executor_user_input="",
                executor_user_sha256=sha256(""),
                common_runtime_instructions=common_instructions,
                common_runtime_sha256=common_sha,
                exact_byte_match=None,
                second_task_copy_appended=False,
                snapshot=snapshot_dict,
            )
            return ArmExecutionOutcome(
                arm=arm,
                profile=profile,
                handoff_audit=audit,
                planner_result=plan_res,
                pre_eval_failure_stage="enforced_timeout",
                executor_skipped=True,
            )

        if plan_res.empty_output or not plan_res.visible_output.strip():
            plan_res.empty_output = True
            plan_res.ok = False
            audit = HandoffAuditRecord(
                arm=arm,
                planner_input=planner_input,
                planner_input_sha256=sha256(planner_input),
                planner_visible_output=plan_res.visible_output,
                planner_visible_sha256=sha256(plan_res.visible_output),
                executor_user_input="",
                executor_user_sha256=sha256(""),
                common_runtime_instructions=common_instructions,
                common_runtime_sha256=common_sha,
                exact_byte_match=None,
                second_task_copy_appended=False,
                snapshot=snapshot_dict,
            )
            return ArmExecutionOutcome(
                arm=arm,
                profile=profile,
                handoff_audit=audit,
                planner_result=plan_res,
                pre_eval_failure_stage="empty_answer",
                executor_skipped=True,
            )

        # Verbatim byte-for-byte handoff: NO .strip(), NO cleanup, NO second task copy!
        planner_visible_output = plan_res.visible_output
        executor_user_input = planner_visible_output
        handoff_check = verify_verbatim_handoff(
            planner_visible_output,
            executor_user_input,
            original_task=case.task,
        )
        if not handoff_check["exact_byte_match"] or handoff_check["second_task_copy_appended"]:
            raise AssertionError("Verbatim planner -> executor handoff invariant violated")

        audit = HandoffAuditRecord(
            arm=arm,
            planner_input=planner_input,
            planner_input_sha256=sha256(planner_input),
            planner_visible_output=planner_visible_output,
            planner_visible_sha256=handoff_check["planner_visible_sha256"],
            executor_user_input=executor_user_input,
            executor_user_sha256=handoff_check["executor_user_sha256"],
            common_runtime_instructions=common_instructions,
            common_runtime_sha256=common_sha,
            exact_byte_match=handoff_check["exact_byte_match"],
            second_task_copy_appended=handoff_check["second_task_copy_appended"],
            snapshot=snapshot_dict,
        )
        recorder.emit(
            "planning",
            "Verified verbatim planner-to-executor handoff",
            data={**handoff_check, "arm": arm},
        )
        diagnostics = resolve_prompt_diagnostics(case, planner_visible_output, diagnostics_fn=diagnostics_fn)

        if executor_fn is not None:
            exec_res = _invoke_executor_override(
                executor_fn,
                case=case,
                workspace=workspace,
                executor_user_input=executor_user_input,
                arm=arm,
                timeout_seconds=executor_timeout_seconds,
                budget=active_ledger,
                seed=seed if is_local else None,
            )
        elif is_local:
            assert active_ledger is not None and local_worker_profile is not None
            agent = LocalDelegatingCodingAgent(
                case,
                workspace,
                budget=active_ledger,
                profile=local_worker_profile,
                recorder=recorder,
                seed=seed,
                temperature=temperature,
                model_fn=model_fn,
                monitor=monitor,
            )
            exec_res = agent.run(executor_user_input)
        else:
            assert codex_runner is not None
            exec_res = codex_runner.run_executor(
                case,
                workspace,
                executor_user_input,
                timeout_seconds=executor_timeout_seconds,
                recorder=recorder,
            )

        return ArmExecutionOutcome(
            arm=arm,
            profile=profile,
            handoff_audit=audit,
            planner_result=plan_res,
            executor_result=exec_res,
            prompt_diagnostics=diagnostics,
            missing_reason=exec_res.missing_reason,
            pre_eval_failure_stage="enforced_timeout" if exec_res.timed_out else None,
        )

    # Arm E: Matched Experiment 6 strict-JSON OrganizationSpec reference.
    if shared_total_ledger is not None and shared_total_ledger.spec.tokens is not None:
        prompt_envelope: dict[str, int | None] = {
            "tokens": max(1000, shared_total_ledger.spec.tokens - planner_max_tokens),
            "requests": max(1, shared_total_ledger.spec.max_requests - 1),
        }
    else:
        prompt_envelope = {"tokens": 16000, "requests": 24}

    planner_input = format_arm_e_planner_input(ws_case, downstream_envelope=prompt_envelope)
    eff_org_timeout = (
        planner_timeout_seconds
        if planner_timeout_seconds is not None
        else (LOCAL_ORG_PLANNER_TIMEOUT_SECONDS if is_local else FRONTIER_PLANNER_TIMEOUT_SECONDS)
    )
    eff_org_effort = planner_reasoning_effort or ("low" if is_local else "medium")

    if planner_fn is not None:
        plan_res = _invoke_planner_override(
            planner_fn,
            planner_input=planner_input,
            arm=arm,
            case=case,
            timeout_seconds=eff_org_timeout,
            max_tokens=planner_max_tokens,
            seed=seed if is_local else None,
            shared_ledger=shared_total_ledger,
        )
    elif is_local:
        assert local_worker_profile is not None
        plan_res = run_local_planner(
            planner_input,
            profile=local_worker_profile,
            recorder=recorder,
            seed=seed,
            temperature=temperature,
            max_tokens=planner_max_tokens,
            timeout_seconds=eff_org_timeout,
            reasoning_effort=eff_org_effort,
            model_fn=model_fn,
            shared_ledger=shared_total_ledger,
            monitor=monitor,
        )
    else:
        assert codex_runner is not None
        plan_res = codex_runner.run_planner(
            planner_input,
            timeout_seconds=eff_org_timeout,
            reasoning_effort=eff_org_effort,
            recorder=recorder,
        )

    org_common = "organization_design_v2_strict_json"
    if plan_res.missing_reason is not None or plan_res.timed_out or plan_res.empty_output or not plan_res.visible_output.strip():
        stage = (
            "infrastructure_unavailable"
            if plan_res.missing_reason is not None
            else ("enforced_timeout" if plan_res.timed_out else "empty_answer")
        )
        if stage == "empty_answer":
            plan_res.empty_output = True
            plan_res.ok = False
        audit = HandoffAuditRecord(
            arm=arm,
            planner_input=planner_input,
            planner_input_sha256=sha256(planner_input),
            planner_visible_output=plan_res.visible_output,
            planner_visible_sha256=sha256(plan_res.visible_output),
            executor_user_input="",
            executor_user_sha256=sha256(""),
            common_runtime_instructions=org_common,
            common_runtime_sha256=sha256(org_common),
            exact_byte_match=None,
            second_task_copy_appended=False,
            snapshot=None,
        )
        return ArmExecutionOutcome(
            arm=arm,
            profile=profile,
            handoff_audit=audit,
            planner_result=plan_res,
            pre_eval_failure_stage=stage,
            missing_reason=plan_res.missing_reason,
            executor_skipped=True,
        )

    try:
        proposal, decoder_tolerated = decode_final_object(plan_res.visible_output)
    except (ValueError, TypeError, RecursionError) as exc:
        trace = new_trace(ARM_E_STRICT_ORG)
        trace["rejected_organizations"].append(
            {"stage": "initial_decode", "error_codes": ["invalid_json"], "errors": [str(exc)]}
        )
        audit = HandoffAuditRecord(
            arm=arm,
            planner_input=planner_input,
            planner_input_sha256=sha256(planner_input),
            planner_visible_output=plan_res.visible_output,
            planner_visible_sha256=sha256(plan_res.visible_output),
            executor_user_input="",
            executor_user_sha256=sha256(""),
            common_runtime_instructions=org_common,
            common_runtime_sha256=sha256(org_common),
            exact_byte_match=None,
            second_task_copy_appended=False,
            snapshot=None,
        )
        return ArmExecutionOutcome(
            arm=arm,
            profile=profile,
            handoff_audit=audit,
            planner_result=plan_res,
            organization_trace=trace,
            pre_eval_failure_stage="invalid_plan",
            executor_skipped=True,
        )

    if is_local:
        assert active_ledger is not None
        rem_budget: dict[str, int | None] = {
            "tokens": (
                max(0, active_ledger.spec.tokens - active_ledger.spent)
                if active_ledger.spec.tokens is not None
                else None
            ),
            "requests": max(0, active_ledger.spec.max_requests - active_ledger.requests),
        }
    else:
        rem_budget = {"tokens": None, "requests": 24}

    validation = validate_organization(
        proposal,
        agent_files=ws_case.agent_files,
        editable_files=ws_case.editable_files,
        available_profiles=(PLANNING_WORKER,),
        allowed_tools=ORGANIZATION_TOOLS,
        remaining_budget=rem_budget,
    )
    if validation.spec and validation.spec.budget_allocation.max_restructurings:
        validation = ValidationResult(
            False,
            ["restructuring_disabled"],
            ["Arm E runs one-shot strict OrganizationSpec admission without redesign."],
        )

    if not validation.ok or validation.spec is None:
        trace = new_trace(ARM_E_STRICT_ORG)
        trace["rejected_organizations"].append(
            {
                "stage": "initial_admission",
                "raw": proposal,
                "error_codes": validation.error_codes,
                "errors": validation.errors,
                "decoder_tolerated": decoder_tolerated,
            }
        )
        audit = HandoffAuditRecord(
            arm=arm,
            planner_input=planner_input,
            planner_input_sha256=sha256(planner_input),
            planner_visible_output=plan_res.visible_output,
            planner_visible_sha256=sha256(plan_res.visible_output),
            executor_user_input="",
            executor_user_sha256=sha256(""),
            common_runtime_instructions=org_common,
            common_runtime_sha256=sha256(org_common),
            exact_byte_match=None,
            second_task_copy_appended=False,
            snapshot=None,
        )
        return ArmExecutionOutcome(
            arm=arm,
            profile=profile,
            handoff_audit=audit,
            planner_result=plan_res,
            organization_trace=trace,
            pre_eval_failure_stage="invalid_plan",
            executor_skipped=True,
        )

    admitted_json = canonical_json(validation.spec.to_dict())
    audit = HandoffAuditRecord(
        arm=arm,
        planner_input=planner_input,
        planner_input_sha256=sha256(planner_input),
        planner_visible_output=plan_res.visible_output,
        planner_visible_sha256=sha256(plan_res.visible_output),
        executor_user_input=admitted_json,
        executor_user_sha256=sha256(admitted_json),
        common_runtime_instructions=org_common,
        common_runtime_sha256=sha256(org_common),
        exact_byte_match=plan_res.visible_output == admitted_json,
        second_task_copy_appended=False,
        snapshot=None,
    )

    if is_local and executor_fn is not None:
        org_trace = new_trace(ARM_E_STRICT_ORG, worker_model=LOCAL_MODEL_NAME, designer_model=LOCAL_MODEL_NAME)
        normalized_spec = validation.spec.to_dict()
        org_trace.update(
            initial_organization=normalized_spec,
            final_organization=normalized_spec,
            chose_direct=validation.spec.selected_pattern == "direct",
            execution_mode="injected_executor_org_spec",
        )
        exec_res = _invoke_executor_override(
            executor_fn,
            case=case,
            workspace=workspace,
            executor_user_input=admitted_json,
            arm=arm,
            timeout_seconds=executor_timeout_seconds,
            budget=active_ledger,
            seed=seed,
        )
    elif is_local:
        assert active_ledger is not None and local_worker_profile is not None
        exec_start = time.monotonic()
        org_exec = Exp7OrganizationExecutor(
            ws_case,
            workspace,
            budget=active_ledger,
            profiles={PLANNING_WORKER: local_worker_profile},
            recorder=recorder,
            arm=ARM_E_STRICT_ORG,
            contexts={local_worker_profile.model: LOCAL_NUM_CTX},
            seed=seed,
            temperature=temperature,
            model_fn=model_fn,
            monitor=monitor,
        )
        org_trace = execute_organization(validation.spec, executor=org_exec, allow_restructure=False)
        exec_wall_ms = round((time.monotonic() - exec_start) * 1000.0, 2)

        executed_nodes = [n for n in org_trace["executed_nodes"] if n.get("physical_order") is not None]
        subagents_count = max(0, len(executed_nodes) - 1)
        handoffs_count = sum(1 for h in org_trace["handoff_artifacts"] if h.get("consumers"))
        autonomy = AutonomyTelemetry(
            subagents_spawned=subagents_count,
            total_agents_active=max(1, len(executed_nodes)),
            logical_delegations=subagents_count,
            physical_concurrency="sequential_1gpu",
            handoffs_count=handoffs_count,
            revisions_count=org_exec.repair_passes,
            automated_repairs_count=org_exec.repair_passes,
            help_requests_count=0,
            human_interventions=0,
            delegation_events=executed_nodes,
        )
        in_tok = sum(c.get("input_tokens") or 0 for c in org_exec.calls)
        out_tok = sum(c.get("output_tokens") or 0 for c in org_exec.calls)
        reas_tok = sum(c.get("reasoning_tokens") or 0 for c in org_exec.calls)
        org_calls = [{**c, "role": "worker"} for c in org_exec.calls]
        timed_out_exec = active_ledger.stop_reason in {"online_deadline", "late_response"}

        exec_res = ExecutorRunResult(
            ok=org_exec.missing_reason is None and not timed_out_exec and org_trace.get("initial_failure") is None,
            final_output=canonical_json(org_exec.final_reply) if org_exec.final_reply else "",
            final_json=org_exec.final_reply,
            claimed_success=org_exec.claimed_success,
            input_tokens=in_tok,
            output_tokens=out_tok,
            reasoning_tokens=reas_tok,
            cached_input_tokens=0,
            wall_duration_ms=exec_wall_ms,
            turns_used=len(org_exec.calls),
            tool_calls_count=len(org_exec.tool_outcomes),
            syntax_valid=True if org_exec.syntax_seen else None,
            tool_execution_ok=any(org_exec.tool_outcomes) if org_exec.tool_outcomes else None,
            timed_out=timed_out_exec,
            stop_reason=active_ledger.stop_reason,
            missing_reason=org_exec.missing_reason,
            error=org_exec.last_error,
            execution_mode="organization_executor_v2",
            autonomy=autonomy,
            calls=org_calls,
            extra={"initial_failure": org_trace.get("initial_failure")},
        )
    else:
        assert codex_runner is not None
        exec_res, org_trace = _execute_frontier_scoped_org(
            ws_case,
            workspace,
            validation,
            codex_runner=codex_runner,
            timeout_seconds=executor_timeout_seconds,
            recorder=recorder,
            executor_override=executor_fn,
        )

    return ArmExecutionOutcome(
        arm=arm,
        profile=profile,
        handoff_audit=audit,
        planner_result=plan_res,
        executor_result=exec_res,
        organization_trace=org_trace,
        missing_reason=exec_res.missing_reason,
        pre_eval_failure_stage="enforced_timeout" if exec_res.timed_out else None,
    )
