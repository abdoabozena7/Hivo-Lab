"""Evaluation, paired statistical contrasts, Study 2 matrix aggregation, and sanitized evidence packaging for Experiment 7."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
import csv
from datetime import datetime, timezone
import hashlib
from io import StringIO
import json
import math
import os
from pathlib import Path, PurePosixPath
import random
import re
import shutil
import sqlite3
import stat
from statistics import median
from typing import Any

from core.metrics import CaseResult
from core.observability import redact_secrets
from experiments.qualification.cases import canonical_json, sha256

from .types import (
    ARM_A_DIRECT,
    ARM_B_STATIC,
    ARM_C_TASK_ONLY,
    ARM_D_CONTEXT_AWARE,
    ARM_E_STRICT_ORG,
    BUDGET_DOWNSTREAM_MATCHED,
    BUDGET_TOTAL_MATCHED,
    EXP7_DB_PATH,
    EXP7_PACKAGE_DIR,
    FAILURE_STAGE_TAXONOMY,
    PROFILE_FRONTIER_CODEX,
    PROFILE_LOCAL_OLLAMA,
    STUDY1_ARMS,
    STUDY1_EXPERIMENT_ID,
    STUDY2_EXPERIMENT_ID,
    TASK_CATEGORIES,
    verify_verbatim_handoff,
)

BOOTSTRAP_SEED = 20261214
BOOTSTRAP_RESAMPLES = 10_000
SMALL_SAMPLE_TASK_THRESHOLD = 12

# Exact protocol priority order for Study 1 paired contrasts (treatment minus base).
STUDY1_CONTRAST_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    ("C vs A", "C_vs_A", ARM_C_TASK_ONLY, ARM_A_DIRECT, "primary"),
    ("C vs B", "C_vs_B", ARM_C_TASK_ONLY, ARM_B_STATIC, "primary"),
    ("D vs C", "D_vs_C", ARM_D_CONTEXT_AWARE, ARM_C_TASK_ONLY, "context_snapshot"),
    ("D vs B", "D_vs_B", ARM_D_CONTEXT_AWARE, ARM_B_STATIC, "supporting_workflow"),
    ("B vs A", "B_vs_A", ARM_B_STATIC, ARM_A_DIRECT, "supporting_workflow"),
    ("C vs E", "C_vs_E", ARM_C_TASK_ONLY, ARM_E_STRICT_ORG, "strict_org_comparison"),
    ("D vs E", "D_vs_E", ARM_D_CONTEXT_AWARE, ARM_E_STRICT_ORG, "strict_org_comparison"),
    ("A vs E", "A_vs_E", ARM_A_DIRECT, ARM_E_STRICT_ORG, "strict_org_comparison"),
    ("B vs E", "B_vs_E", ARM_B_STATIC, ARM_E_STRICT_ORG, "strict_org_comparison"),
)

_ARM_ALIASES: dict[str, str] = {
    "a": ARM_A_DIRECT,
    "arm_a": ARM_A_DIRECT,
    ARM_A_DIRECT: ARM_A_DIRECT,
    "b": ARM_B_STATIC,
    "arm_b": ARM_B_STATIC,
    ARM_B_STATIC: ARM_B_STATIC,
    "c": ARM_C_TASK_ONLY,
    "arm_c": ARM_C_TASK_ONLY,
    ARM_C_TASK_ONLY: ARM_C_TASK_ONLY,
    "d": ARM_D_CONTEXT_AWARE,
    "arm_d": ARM_D_CONTEXT_AWARE,
    ARM_D_CONTEXT_AWARE: ARM_D_CONTEXT_AWARE,
    "e": ARM_E_STRICT_ORG,
    "arm_e": ARM_E_STRICT_ORG,
    ARM_E_STRICT_ORG: ARM_E_STRICT_ORG,
}

_UNRUN_REASONS = frozenset({"unrun", "not_run", "skipped_schedule", "cancelled_before_start", "cancelled"})

_EXTRA_SECRET_KEYS = frozenset(
    {
        "api_key",
        "x_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "github_token",
        "gh_token",
        "authorization",
        "auth_token",
        "access_token",
        "refresh_token",
        "session_token",
        "client_secret",
        "private_key",
        "secret",
        "password",
        "cookie",
        "token",
    }
)

_HIDDEN_ORACLE_DICT_KEYS = frozenset(
    {
        "hidden_test_content",
        "gold_files",
        "gold_solution",
        "private_oracle",
        "sealed_test_content",
    }
)

_THINKING_DICT_KEYS = frozenset(
    {
        "thinking_content",
        "thinking",
        "private_reasoning",
        "reasoning_content",
    }
)

_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key_pem",
        re.compile(
            r"-----BEGIN [A-Z0-9 _-]+PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 _-]+PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "bearer_header",
        re.compile(r"""(?i)\b(Bearer[ \t]+)(?!\*\*\*\b|\[REDACTED)[A-Za-z0-9._~+/=-]{6,}"""),
        r"\1***",
    ),
    (
        "openai_sk_token",
        re.compile(r"\bsk-(?:proj-|svcacct-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED_SECRET]",
    ),
    (
        "github_classic_token",
        re.compile(r"\b(?:ghp|ghu|ghs|gho|ghr)_[A-Za-z0-9_]{8,}\b"),
        "[REDACTED_SECRET]",
    ),
    (
        "github_fine_grained_pat",
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{12,}\b"),
        "[REDACTED_SECRET]",
    ),
    (
        "google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"),
        "[REDACTED_SECRET]",
    ),
    (
        "aws_access_key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "[REDACTED_SECRET]",
    ),
    (
        "huggingface_token",
        re.compile(r"\bhf_[A-Za-z0-9]{16,}\b"),
        "[REDACTED_SECRET]",
    ),
)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class SanitizationViolationError(RuntimeError):
    """Raised when strict sanitization fails or a post-write leak is detected."""

    def __init__(self, message: str, violations: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.violations = violations


def _is_number(value: Any) -> bool:
    return type(value) in {int, float} and math.isfinite(value)


def _opt_float(value: Any, *, allow_negative: bool = False) -> float | None:
    if type(value) in {int, float} and math.isfinite(value):
        num = float(value)
        if allow_negative or num >= 0.0:
            return num
    return None


def _opt_int(value: Any) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if type(value) is float and math.isfinite(value) and value >= 0 and value.is_integer():
        return int(value)
    return None


def _mean(values: Iterable[float | int | None]) -> float | None:
    present = [float(v) for v in values if _is_number(v)]
    return sum(present) / len(present) if present else None


def _percentile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    idx = (len(sorted_values) - 1) * q
    lo = math.floor(idx)
    hi = math.ceil(idx)
    return sorted_values[lo] + (idx - lo) * (sorted_values[hi] - sorted_values[lo])


def _round_opt(value: float | None, digits: int = 4) -> float | None:
    return round(value, digits) if value is not None and math.isfinite(value) else None


def normalize_arm_id(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return "unknown_arm"
    cleaned = raw.strip()
    return _ARM_ALIASES.get(cleaned.lower(), cleaned)


def _infer_profile(row: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    for candidate in (
        row.get("execution_profile"),
        row.get("profile"),
        extra.get("execution_profile"),
        extra.get("profile"),
        extra.get("model_profile"),
        config.get("execution_profile"),
        config.get("profile"),
        config.get("model_profile"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()

    model_metrics = row.get("model_metrics") if isinstance(row.get("model_metrics"), Mapping) else {}
    model = str(row.get("model") or model_metrics.get("model") or config.get("model") or "").lower()
    provider = str(row.get("provider") or model_metrics.get("provider") or config.get("provider") or "").lower()
    if "codex" in model or "gpt-6.2-sol" in model or provider in {"codex", "codex_cli", "openai"}:
        return PROFILE_FRONTIER_CODEX
    if "gpt-oss" in model or provider == "ollama":
        return PROFILE_LOCAL_OLLAMA
    return "unknown_profile"


def _infer_split(row: Mapping[str, Any], config: Mapping[str, Any], case_id: str) -> str:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    for candidate in (row.get("split"), extra.get("split"), config.get("split")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    upper = case_id.upper()
    if upper.startswith(("AP-D", "OD-D")):
        return "dev"
    if upper.startswith(("AP-H", "OD-H")):
        return "held_out"
    return "held_out"


def _infer_budget_mode(row: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    for candidate in (row.get("budget_mode"), extra.get("budget_mode"), config.get("budget_mode")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return BUDGET_DOWNSTREAM_MATCHED


def _infer_category(row: Mapping[str, Any], case_metadata: Mapping[str, Mapping[str, Any]]) -> str:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    case_id = str(row.get("case_id") or "")
    meta = case_metadata.get(case_id) or {}
    for candidate in (row.get("category"), extra.get("category"), meta.get("category")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return "uncategorized"


def _load_known_case_metadata() -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Lazily load AdaptiveTaskSpec metadata and hidden oracle strings if `.cases` exists."""
    metadata: dict[str, dict[str, Any]] = {}
    hidden_strings: list[str] = []
    try:
        from . import cases as cases_mod  # type: ignore[attr-defined]
    except Exception:
        return metadata, hidden_strings

    candidates: list[Any] = []
    for attr in ("ADAPTIVE_CASES", "ALL_CASES", "CASES", "STUDY1_CASES", "DEV_CASES", "HELD_OUT_CASES"):
        val = getattr(cases_mod, attr, None)
        if isinstance(val, (list, tuple)):
            candidates.extend(val)
        elif isinstance(val, Mapping):
            candidates.extend(val.values())
    if not candidates and callable(getattr(cases_mod, "get_cases", None)):
        try:
            candidates.extend(cases_mod.get_cases())
        except Exception:
            pass

    seen: set[str] = set()
    for item in candidates:
        case_id = getattr(item, "id", None) or getattr(item, "case_id", None)
        if not isinstance(case_id, str) or case_id in seen:
            continue
        seen.add(case_id)
        if callable(getattr(item, "to_metadata", None)):
            meta = dict(item.to_metadata())
        else:
            meta = {
                "id": case_id,
                "split": getattr(item, "split", None),
                "category": getattr(item, "category", None),
                "title": getattr(item, "title", None),
                "task": getattr(item, "task", None),
            }
        metadata[case_id] = meta
        hidden = getattr(item, "hidden_test_content", None)
        if isinstance(hidden, str) and hidden.strip():
            hidden_strings.append(hidden.strip())
    return metadata, hidden_strings


def _extract_seed(row: Mapping[str, Any]) -> int | None:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    model_metrics = row.get("model_metrics") if isinstance(row.get("model_metrics"), Mapping) else {}
    for candidate in (row.get("seed"), extra.get("seed"), model_metrics.get("seed")):
        parsed = _opt_int(candidate)
        if parsed is not None:
            return parsed
    return None


def _extract_seed_control(row: Mapping[str, Any], config: Mapping[str, Any], profile: str) -> bool | None:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    for candidate in (row.get("seed_control"), extra.get("seed_control"), config.get("seed_control")):
        if isinstance(candidate, bool):
            return candidate
    if profile == PROFILE_FRONTIER_CODEX:
        return False
    if profile == PROFILE_LOCAL_OLLAMA:
        return True if _extract_seed(row) is not None else None
    return None


def _classify_failure_stage(row: Mapping[str, Any]) -> str | None:
    """Map non-passing trials into `FAILURE_STAGE_TAXONOMY`."""
    task_success = row.get("task_success")
    if task_success is True:
        return None

    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    attribution = row.get("failure_attribution") if isinstance(row.get("failure_attribution"), Mapping) else {}
    missing_reason = str(row.get("missing_reason") or extra.get("missing_reason") or "").strip().lower()
    status = str(row.get("status") or extra.get("status") or "").strip().lower()
    if task_success is None and (missing_reason in _UNRUN_REASONS or status == "unrun" or row.get("attempted") is False and missing_reason in {"", "unrun"}):
        return None

    for candidate in (
        row.get("failure_stage"),
        extra.get("failure_stage"),
        attribution.get("failure_stage"),
        row.get("failure_category"),
    ):
        if isinstance(candidate, str) and candidate in FAILURE_STAGE_TAXONOMY:
            return candidate

    if task_success is None:
        return "infrastructure_unavailable"

    signals = " ".join(
        str(part).lower()
        for part in (
            row.get("failure_category"),
            attribution.get("primary_cause"),
            missing_reason,
            extra.get("error_type"),
        )
        if part
    )
    if any(tok in signals for tok in ("timeout", "deadline", "timed_out")):
        return "enforced_timeout"
    if any(tok in signals for tok in ("empty_answer", "empty_response", "empty_output", "empty_plan", "no_visible")):
        return "empty_answer"
    if any(tok in signals for tok in ("invalid_plan", "schema_invalid", "plan_rejected", "incorrect_decomposition", "bad_plan")):
        return "invalid_plan"
    if any(tok in signals for tok in ("failed_integration", "integration_failure", "merge_conflict")):
        return "failed_integration"
    if any(
        tok in signals
        for tok in (
            "worker_failure",
            "tool_syntax_failure",
            "tool_execution_failure",
            "resource_exhaustion",
            "oom",
            "subagent_failed",
        )
    ):
        return "worker_failure"
    if any(tok in signals for tok in ("infrastructure_unavailable", "runtime_incompatibility", "provider_error", "not_installed")):
        return "infrastructure_unavailable"
    return "failed_verification"


def _extract_trial_timings(row: Mapping[str, Any], arm: str) -> tuple[float | None, float | None, float | None]:
    """Return `(planner_time_s, worker_time_s, total_wall_time_s)` for one trial."""
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    orch = row.get("orchestration_metrics") if isinstance(row.get("orchestration_metrics"), Mapping) else {}
    p_metrics = extra.get("planner_metrics") if isinstance(extra.get("planner_metrics"), Mapping) else {}
    e_metrics = extra.get("executor_metrics") if isinstance(extra.get("executor_metrics"), Mapping) else {}

    planner_s = None
    for candidate in (row.get("planner_time_s"), extra.get("planner_time_s"), orch.get("planner_time_s")):
        if (val := _opt_float(candidate)) is not None:
            planner_s = val
            break
    if planner_s is None:
        for ms_candidate in (
            p_metrics.get("wall_duration_ms") if p_metrics.get("ran") is not False else None,
            p_metrics.get("latency_ms") if p_metrics.get("ran") is not False else None,
            row.get("orchestrator_latency_ms"),
            extra.get("planner_latency_ms"),
            orch.get("planner_latency_ms"),
            orch.get("orchestrator_latency_ms"),
        ):
            if (ms := _opt_float(ms_candidate)) is not None:
                planner_s = ms / 1000.0
                break

    worker_s = None
    for candidate in (
        row.get("worker_time_s"),
        extra.get("worker_time_s"),
        orch.get("worker_time_s"),
        extra.get("executor_time_s"),
        orch.get("executor_time_s"),
    ):
        if (val := _opt_float(candidate)) is not None:
            worker_s = val
            break
    if worker_s is None:
        for ms_candidate in (
            e_metrics.get("wall_duration_ms") if e_metrics.get("ran") is not False else None,
            extra.get("worker_latency_ms"),
            orch.get("worker_latency_ms"),
            extra.get("executor_duration_ms"),
        ):
            if (ms := _opt_float(ms_candidate)) is not None:
                worker_s = ms / 1000.0
                break

    total_s = None
    for candidate in (row.get("total_wall_time_s"), extra.get("total_wall_time_s"), orch.get("total_wall_time_s")):
        if (val := _opt_float(candidate)) is not None:
            total_s = val
            break
    if total_s is None and (ms_total := _opt_float(extra.get("total_wall_duration_ms"))) is not None:
        total_s = ms_total / 1000.0

    duration_ms = _opt_float(row.get("duration_ms"))
    duration_s = (duration_ms / 1000.0) if duration_ms is not None and (duration_ms > 0.0 or row.get("task_success") is not None) else None

    if planner_s is None and arm in {ARM_A_DIRECT, ARM_B_STATIC} and (worker_s is not None or total_s is not None or duration_s is not None):
        planner_s = 0.0

    if total_s is None:
        if planner_s is not None and worker_s is not None:
            combined = planner_s + worker_s
            total_s = max(combined, duration_s) if duration_s is not None else combined
        elif duration_s is not None:
            total_s = duration_s
        elif worker_s is not None:
            total_s = worker_s + (planner_s or 0.0)
        elif planner_s is not None:
            total_s = planner_s

    if worker_s is None and total_s is not None:
        worker_s = max(0.0, total_s - (planner_s or 0.0))
    if planner_s is None and total_s is not None and worker_s is not None:
        planner_s = max(0.0, total_s - worker_s)

    return planner_s, worker_s, total_s


def _extract_trial_tokens(row: Mapping[str, Any], arm: str) -> tuple[int | None, int | None, int | None]:
    """Return `(planner_tokens, worker_tokens, total_tokens)` for one trial."""
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    orch = row.get("orchestration_metrics") if isinstance(row.get("orchestration_metrics"), Mapping) else {}
    model_metrics = row.get("model_metrics") if isinstance(row.get("model_metrics"), Mapping) else {}

    planner_tok = None
    for candidate in (row.get("planner_tokens"), extra.get("planner_tokens"), orch.get("planner_tokens")):
        if (val := _opt_int(candidate)) is not None:
            planner_tok = val
            break
    if planner_tok is None:
        p_in = _opt_int(row.get("orchestrator_input_tokens"))
        if p_in is None:
            p_in = _opt_int(extra.get("planner_input_tokens") if "planner_input_tokens" in extra else orch.get("planner_input_tokens"))
        p_out = _opt_int(row.get("orchestrator_output_tokens"))
        if p_out is None:
            p_out = _opt_int(extra.get("planner_output_tokens") if "planner_output_tokens" in extra else orch.get("planner_output_tokens"))
        if p_in is not None and p_out is not None:
            planner_tok = p_in + p_out

    worker_tok = None
    for candidate in (
        row.get("worker_tokens"),
        extra.get("worker_tokens"),
        orch.get("worker_tokens"),
        extra.get("executor_tokens"),
        orch.get("executor_tokens"),
    ):
        if (val := _opt_int(candidate)) is not None:
            worker_tok = val
            break
    if worker_tok is None:
        w_in = _opt_int(row.get("input_tokens"))
        if w_in is None:
            w_in = _opt_int(extra.get("worker_input_tokens") if "worker_input_tokens" in extra else orch.get("worker_input_tokens"))
        w_out = _opt_int(row.get("output_tokens"))
        if w_out is None:
            w_out = _opt_int(extra.get("worker_output_tokens") if "worker_output_tokens" in extra else orch.get("worker_output_tokens"))
        if w_in is not None and w_out is not None:
            worker_tok = w_in + w_out

    if (planner_tok is None or worker_tok is None) and isinstance(model_metrics.get("calls"), list):
        calls = [c for c in model_metrics["calls"] if isinstance(c, Mapping)]
        p_calls = [c for c in calls if c.get("role") in {"planner", "orchestrator", "designer"}]
        w_calls = [c for c in calls if c.get("role") not in {"planner", "orchestrator", "designer"}]
        if planner_tok is None and p_calls and all(_opt_int(c.get("input_tokens")) is not None and _opt_int(c.get("output_tokens")) is not None for c in p_calls):
            planner_tok = sum(int(c["input_tokens"]) + int(c["output_tokens"]) for c in p_calls)
        if worker_tok is None and w_calls and all(_opt_int(c.get("input_tokens")) is not None and _opt_int(c.get("output_tokens")) is not None for c in w_calls):
            worker_tok = sum(int(c["input_tokens"]) + int(c["output_tokens"]) for c in w_calls)

    total_tok = None
    for candidate in (row.get("total_tokens"), extra.get("total_tokens"), orch.get("total_tokens")):
        if (val := _opt_int(candidate)) is not None:
            total_tok = val
            break

    if planner_tok is None and arm in {ARM_A_DIRECT, ARM_B_STATIC} and (worker_tok is not None or total_tok is not None):
        planner_tok = 0

    if total_tok is None and planner_tok is not None and worker_tok is not None:
        total_tok = planner_tok + worker_tok
    elif worker_tok is None and total_tok is not None and planner_tok is not None:
        worker_tok = max(0, total_tok - planner_tok)

    return planner_tok, worker_tok, total_tok


def _extract_autonomy_metrics(row: Mapping[str, Any]) -> dict[str, Any]:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    orch = row.get("orchestration_metrics") if isinstance(row.get("orchestration_metrics"), Mapping) else {}
    auto = extra.get("autonomy_metrics") if isinstance(extra.get("autonomy_metrics"), Mapping) else {}
    sources = (row, extra, orch, auto)

    def pick_int(*keys: str, default: int = 0) -> int:
        for k in keys:
            for src in sources:
                if (val := _opt_int(src.get(k))) is not None:
                    return val
        return default

    subagents = None
    for k in ("subagents_spawned", "actual_subagents_spawned", "agents_spawned", "spawned_agents_count"):
        for src in sources:
            if (val := _opt_int(src.get(k))) is not None:
                subagents = val
                break
        if subagents is not None:
            break
    if subagents is None:
        for list_key in ("subagents", "subagent_runs", "child_sessions", "delegated_runs", "delegation_events"):
            for src in (extra, orch, auto):
                items = src.get(list_key)
                if isinstance(items, list):
                    subagents = len(items)
                    break
            if subagents is not None:
                break
    if subagents is None:
        subagents = 0

    delegated = None
    for k in ("delegated", "used_delegation"):
        for src in sources:
            if isinstance(src.get(k), bool):
                delegated = src[k]
                break
        if delegated is not None:
            break
    if delegated is None:
        delegated = subagents > 0

    handoffs = pick_int("handoffs", "handoffs_count", "handoff_count", "total_handoffs", default=0)
    revisions = pick_int("revisions", "revisions_count", "revision_count", "total_revisions", default=0)
    repairs = pick_int(
        "automated_repairs",
        "automated_repairs_count",
        "auto_repairs",
        "repair_count",
        "total_automated_repairs",
        "retries",
        default=0,
    )
    help_requests = pick_int(
        "help_requests",
        "help_requests_count",
        "blocker_requests",
        "asked_for_help_count",
        "total_help_requests",
        default=0,
    )
    if help_requests == 0 and any(src.get("asked_for_help") is True for src in (extra, orch, auto)):
        help_requests = 1
    human_interventions = pick_int("human_interventions", "total_human_interventions", default=0)

    return {
        "subagents_spawned": subagents,
        "delegated": delegated,
        "handoffs": handoffs,
        "revisions": revisions,
        "automated_repairs": repairs,
        "help_requests": help_requests,
        "human_interventions": human_interventions,
    }


def _extract_prompt_and_handoff(row: Mapping[str, Any], arm: str) -> dict[str, Any]:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    audit_raw = row.get("handoff_audit") or extra.get("handoff_audit")
    audit = dict(audit_raw) if isinstance(audit_raw, Mapping) else {}
    diag_raw = row.get("prompt_diagnostics") or extra.get("prompt_diagnostics")
    diag = dict(diag_raw) if isinstance(diag_raw, Mapping) else {}

    planner_input = (
        audit.get("planner_input")
        or row.get("planner_input")
        or extra.get("planner_input")
    )
    planner_visible = (
        audit.get("planner_visible_output")
        or row.get("generated_prompt")
        or extra.get("generated_prompt")
        or extra.get("planner_visible_output")
    )
    executor_input = (
        audit.get("executor_user_input")
        or row.get("executor_user_input")
        or extra.get("executor_user_input")
    )

    exact_match = audit.get("exact_byte_match")
    if exact_match is None and isinstance(planner_visible, str) and isinstance(executor_input, str):
        computed = verify_verbatim_handoff(
            planner_visible,
            executor_input,
            original_task=row.get("original_task") or extra.get("task") or row.get("task"),
        )
        audit = {**computed, **audit, "exact_byte_match": computed["exact_byte_match"]}
        exact_match = computed["exact_byte_match"]

    lost_req = _opt_int(diag.get("lost_requirements_count"))
    if lost_req is None and isinstance(diag.get("lost_requirements"), (list, tuple)):
        lost_req = len(diag["lost_requirements"])
    if lost_req is None:
        lost_req = _opt_int(row.get("lost_requirements_count") if "lost_requirements_count" in row else extra.get("lost_requirements_count"))

    invented = _opt_int(diag.get("invented_constraints_count"))
    if invented is None and isinstance(diag.get("invented_identifiers"), (list, tuple)):
        invented = len(diag["invented_identifiers"])
    if invented is None:
        invented = _opt_int(row.get("invented_constraints_count") if "invented_constraints_count" in row else extra.get("invented_constraints_count"))

    missing_verif = diag.get("missing_verification_steps")
    if not isinstance(missing_verif, bool) and isinstance(diag.get("has_verification_steps"), bool):
        missing_verif = not diag["has_verification_steps"]
    if not isinstance(missing_verif, bool):
        raw_mv = row.get("missing_verification_steps", extra.get("missing_verification_steps"))
        missing_verif = raw_mv if isinstance(raw_mv, bool) else None

    return {
        "planner_input": planner_input if isinstance(planner_input, str) else None,
        "generated_prompt": planner_visible if isinstance(planner_visible, str) else None,
        "executor_user_input": executor_input if isinstance(executor_input, str) else None,
        "handoff_audit": audit or None,
        "prompt_diagnostics": diag or None,
        "exact_byte_match": exact_match if isinstance(exact_match, bool) else None,
        "lost_requirements_count": lost_req,
        "invented_constraints_count": invented,
        "missing_verification_steps": missing_verif,
        "applicable": arm in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE},
    }


def _normalize_study1_trials(
    runs: Iterable[dict[str, Any] | CaseResult],
) -> list[dict[str, Any]]:
    case_metadata, _ = _load_known_case_metadata()
    normalized: list[dict[str, Any]] = []

    for item in runs:
        if isinstance(item, CaseResult):
            item_dict: dict[str, Any] = item.to_dict()
        elif isinstance(item, Mapping):
            item_dict = dict(item)
        else:
            continue

        experiment = item_dict.get("experiment")
        if experiment == STUDY2_EXPERIMENT_ID:
            continue

        if isinstance(item_dict.get("cases"), list) and "case_id" not in item_dict:
            run_id = str(item_dict.get("run_id") or "run")
            config = item_dict.get("config") if isinstance(item_dict.get("config"), Mapping) else {}
            created_at = item_dict.get("created_at")
            raw_rows = item_dict["cases"]
            seen_scheduled: set[tuple[str, str, int]] = set()
            for raw_row in raw_rows:
                row_dict = raw_row.to_dict() if isinstance(raw_row, CaseResult) else dict(raw_row)
                norm = _normalize_single_study1_row(row_dict, run_id=run_id, config=config, created_at=created_at, case_metadata=case_metadata)
                normalized.append(norm)
                seen_scheduled.add((norm["arm"], norm["case_id"], norm["pair_index"]))

            # Synthesize explicit unrun placeholders when run config declares a frozen schedule with unexecuted cells.
            planned_cells = config.get("planned_cells") or config.get("schedule")
            if isinstance(planned_cells, list):
                for cell in planned_cells:
                    if not isinstance(cell, Mapping):
                        continue
                    c_arm = normalize_arm_id(cell.get("arm") or cell.get("strategy"))
                    c_case = str(cell.get("case_id") or "")
                    c_seed = _opt_int(cell.get("seed"))
                    c_trial = _opt_int(cell.get("trial")) or 1
                    c_profile = _infer_profile(cell, config)
                    c_seed_ctrl = _extract_seed_control(cell, config, c_profile)
                    pair_idx = c_seed if (c_seed_ctrl and c_seed is not None) else c_trial
                    if c_case and c_arm != "unknown_arm" and (c_arm, c_case, pair_idx) not in seen_scheduled:
                        placeholder = {
                            "case_id": c_case,
                            "strategy": c_arm,
                            "split": cell.get("split") or config.get("split"),
                            "trial": c_trial,
                            "seed": c_seed,
                            "task_success": None,
                            "attempted": False,
                            "status": "unrun",
                            "missing_reason": "unrun",
                        }
                        normalized.append(
                            _normalize_single_study1_row(
                                placeholder,
                                run_id=run_id,
                                config=config,
                                created_at=created_at,
                                case_metadata=case_metadata,
                            )
                        )
                        seen_scheduled.add((c_arm, c_case, pair_idx))
        else:
            run_id = str(item_dict.get("run_id") or (item_dict.get("extra") or {}).get("run_id") or "standalone")
            config = item_dict.get("config") if isinstance(item_dict.get("config"), Mapping) else {}
            normalized.append(
                _normalize_single_study1_row(
                    item_dict,
                    run_id=run_id,
                    config=config,
                    created_at=item_dict.get("created_at"),
                    case_metadata=case_metadata,
                )
            )

    return normalized


def _normalize_single_study1_row(
    row: Mapping[str, Any],
    *,
    run_id: str,
    config: Mapping[str, Any],
    created_at: Any,
    case_metadata: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    extra = row.get("extra") if isinstance(row.get("extra"), Mapping) else {}
    case_id = str(row.get("case_id") or extra.get("case_id") or "unknown_case")
    arm = normalize_arm_id(row.get("arm") or row.get("strategy") or extra.get("arm") or extra.get("strategy"))
    profile = _infer_profile(row, config)
    split = _infer_split(row, config, case_id)
    budget_mode = _infer_budget_mode(row, config)
    category = _infer_category(row, case_metadata)

    trial = _opt_int(row.get("trial"))
    if trial is None:
        trial = _opt_int(extra.get("trial")) or 1
    seed = _extract_seed(row)
    seed_control = _extract_seed_control(row, config, profile)
    use_seed_key = bool(seed_control and seed is not None)
    pair_index = int(seed) if use_seed_key and seed is not None else int(trial)

    task_success_raw = row.get("task_success")
    task_success: bool | None = task_success_raw if isinstance(task_success_raw, bool) else None

    missing_reason_raw = row.get("missing_reason") or extra.get("missing_reason")
    missing_reason = str(missing_reason_raw).strip() if missing_reason_raw else None
    status = str(row.get("status") or extra.get("status") or "").strip().lower()

    explicit_attempted = row.get("attempted") if isinstance(row.get("attempted"), bool) else extra.get("attempted")
    is_unrun = (
        task_success is None
        and (
            status == "unrun"
            or (missing_reason is not None and missing_reason.lower() in _UNRUN_REASONS)
            or (explicit_attempted is False and (missing_reason is None or missing_reason.lower() in _UNRUN_REASONS))
        )
    )
    if is_unrun:
        attempted = False
    elif isinstance(explicit_attempted, bool):
        attempted = explicit_attempted
    else:
        attempted = True

    is_unavailable = task_success is None and not is_unrun
    planner_s, worker_s, total_s = _extract_trial_timings(row, arm)
    planner_tok, worker_tok, total_tok = _extract_trial_tokens(row, arm)
    cost_usd = _opt_float(row.get("cost_usd"))
    if cost_usd is None:
        cost_usd = _opt_float(extra.get("cost_usd"))

    autonomy = _extract_autonomy_metrics(row)
    handoff = _extract_prompt_and_handoff(row, arm)
    failure_stage = _classify_failure_stage(row) if not is_unrun else None

    meta = case_metadata.get(case_id) or {}
    original_task = (
        row.get("original_task")
        or extra.get("original_task")
        or row.get("task")
        or extra.get("task")
        or meta.get("task")
    )

    return {
        "raw": dict(row),
        "run_id": run_id,
        "created_at": created_at,
        "execution_profile": profile,
        "split": split,
        "budget_mode": budget_mode,
        "arm": arm,
        "case_id": case_id,
        "category": category,
        "trial": trial,
        "seed": seed,
        "seed_control": bool(seed_control) if seed_control is not None else False,
        "pair_key_kind": "seed" if use_seed_key else "trial",
        "pair_index": pair_index,
        "task_success": task_success,
        "attempted": attempted,
        "is_unrun": is_unrun,
        "is_unavailable": is_unavailable,
        "missing_reason": missing_reason,
        "failure_stage": failure_stage,
        "planner_time_s": planner_s,
        "worker_time_s": worker_s,
        "total_wall_time_s": total_s,
        "planner_tokens": planner_tok,
        "worker_tokens": worker_tok,
        "total_tokens": total_tok,
        "cost_usd": cost_usd,
        "original_task": original_task if isinstance(original_task, str) else None,
        **autonomy,
        **handoff,
    }


def _dedupe_arm_cells(rows: list[dict[str, Any]], *, use_seed: bool) -> dict[tuple[str, int], dict[str, Any]]:
    """Index `(case_id, repeat)` without EVER cherry-picking passing repeats over failing/null repeats."""
    indexed: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        repeat_val = row["seed"] if (use_seed and row["seed"] is not None) else row["trial"]
        key = (row["case_id"], int(repeat_val))
        # Preserve first observed trial deterministically (never overwrite with a later passing rerun).
        indexed.setdefault(key, row)
    return indexed


def summarize_study1_arm(arm: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute complete per-arm counts, failure breakdown, cost, speed, autonomy, and handoff metrics."""
    planned = len(rows)
    unrun = sum(1 for r in rows if r["is_unrun"])
    attempted_rows = [r for r in rows if r["attempted"] and not r["is_unrun"]]
    attempted = len(attempted_rows)
    passed = sum(1 for r in rows if r["task_success"] is True)
    failed = sum(1 for r in rows if r["task_success"] is False)
    evaluable = passed + failed
    unavailable = sum(1 for r in rows if r["is_unavailable"])

    failure_breakdown = {stage: 0 for stage in FAILURE_STAGE_TAXONOMY}
    missing_reasons: dict[str, int] = Counter()
    for r in rows:
        stage = r.get("failure_stage")
        if stage in failure_breakdown:
            failure_breakdown[stage] += 1
        if r["is_unavailable"]:
            reason = r.get("missing_reason") or "infrastructure_unavailable"
            missing_reasons[reason] += 1

    measured_wall = sorted(r["total_wall_time_s"] for r in attempted_rows if r["total_wall_time_s"] is not None)
    planner_times = [r["planner_time_s"] for r in attempted_rows if r["planner_time_s"] is not None]
    worker_times = [r["worker_time_s"] for r in attempted_rows if r["worker_time_s"] is not None]

    total_wall_s = round(sum(measured_wall), 4) if measured_wall else None
    planner_time_s = round(sum(planner_times), 4) if planner_times else (0.0 if attempted > 0 and arm in {ARM_A_DIRECT, ARM_B_STATIC} else None)
    worker_time_s = round(sum(worker_times), 4) if worker_times else None
    median_wall_s = round(float(median(measured_wall)), 4) if measured_wall else None
    p95_wall_s = _round_opt(_percentile(measured_wall, 0.95), 4)

    if attempted_rows and all(r["planner_tokens"] is not None for r in attempted_rows):
        planner_tokens: int | None = sum(int(r["planner_tokens"]) for r in attempted_rows)
    elif attempted > 0 and arm in {ARM_A_DIRECT, ARM_B_STATIC}:
        planner_tokens = 0
    else:
        planner_tokens = None

    if attempted_rows and all(r["worker_tokens"] is not None for r in attempted_rows):
        worker_tokens: int | None = sum(int(r["worker_tokens"]) for r in attempted_rows)
    else:
        worker_tokens = None

    if attempted_rows and all(r["total_tokens"] is not None for r in attempted_rows):
        total_tokens: int | None = sum(int(r["total_tokens"]) for r in attempted_rows)
    elif planner_tokens is not None and worker_tokens is not None and attempted > 0:
        total_tokens = planner_tokens + worker_tokens
    else:
        total_tokens = None

    if attempted_rows and all(r["cost_usd"] is not None for r in attempted_rows):
        cost_usd: float | None = round(sum(float(r["cost_usd"]) for r in attempted_rows), 6)
    else:
        cost_usd = None

    successful_tasks_per_hour = (
        round(passed * 3600.0 / total_wall_s, 4)
        if total_wall_s is not None and total_wall_s > 0.0
        else None
    )

    mean_subagents = _round_opt(_mean(r["subagents_spawned"] for r in attempted_rows), 4) if attempted_rows else None
    delegation_rate = (
        round(sum(1 for r in attempted_rows if r["delegated"]) / len(attempted_rows), 4)
        if attempted_rows
        else None
    )
    total_handoffs = sum(int(r["handoffs"]) for r in attempted_rows) if attempted_rows else 0
    total_revisions = sum(int(r["revisions"]) for r in attempted_rows) if attempted_rows else 0
    total_automated_repairs = sum(int(r["automated_repairs"]) for r in attempted_rows) if attempted_rows else 0
    total_help_requests = sum(int(r["help_requests"]) for r in attempted_rows) if attempted_rows else 0
    human_interventions = sum(int(r["human_interventions"]) for r in attempted_rows) if attempted_rows else 0

    is_adaptive_prompt_arm = arm in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE}
    handoff_checked = [r for r in attempted_rows if r["exact_byte_match"] is not None]
    lost_checked = [r["lost_requirements_count"] for r in attempted_rows if r["lost_requirements_count"] is not None]
    inv_checked = [r["invented_constraints_count"] for r in attempted_rows if r["invented_constraints_count"] is not None]
    verif_checked = [r["missing_verification_steps"] for r in attempted_rows if r["missing_verification_steps"] is not None]

    exact_handoff_match_rate = (
        round(sum(1 for r in handoff_checked if r["exact_byte_match"] is True) / len(handoff_checked), 4)
        if handoff_checked
        else None
    )
    mean_lost_requirements = _round_opt(_mean(lost_checked), 4) if lost_checked else None
    mean_invented_constraints = _round_opt(_mean(inv_checked), 4) if inv_checked else None
    missing_verification_rate = (
        round(sum(1 for v in verif_checked if v is True) / len(verif_checked), 4)
        if verif_checked
        else None
    )
    if not is_adaptive_prompt_arm and not (handoff_checked or lost_checked or inv_checked or verif_checked):
        exact_handoff_match_rate = None
        mean_lost_requirements = None
        mean_invented_constraints = None
        missing_verification_rate = None

    return {
        "arm": arm,
        "planned": planned,
        "attempted": attempted,
        "evaluable": evaluable,
        "passed": passed,
        "failed": failed,
        "unavailable": unavailable,
        "unrun": unrun,
        "planned_yield_rate": round(passed / planned, 4) if planned > 0 else None,
        "evaluable_pass_rate": round(passed / evaluable, 4) if evaluable > 0 else None,
        "failure_breakdown": failure_breakdown,
        "failure_stage_counts": dict(failure_breakdown),
        **failure_breakdown,
        "missing_reasons": dict(missing_reasons),
        "planner_time_s": planner_time_s,
        "worker_time_s": worker_time_s,
        "total_wall_time_s": total_wall_s,
        "median_wall_time_s": median_wall_s,
        "p95_wall_time_s": p95_wall_s,
        "planner_tokens": planner_tokens,
        "worker_tokens": worker_tokens,
        "total_tokens": total_tokens,
        "cost_usd": cost_usd,
        "successful_tasks_per_hour": successful_tasks_per_hour,
        "mean_subagents_spawned": mean_subagents,
        "delegation_rate": delegation_rate,
        "total_handoffs": total_handoffs,
        "total_revisions": total_revisions,
        "total_automated_repairs": total_automated_repairs,
        "total_help_requests": total_help_requests,
        "human_interventions": human_interventions,
        "exact_handoff_match_rate": exact_handoff_match_rate,
        "mean_lost_requirements": mean_lost_requirements,
        "mean_invented_constraints": mean_invented_constraints,
        "missing_verification_rate": missing_verification_rate,
    }


def _cluster_bootstrap_ci(
    task_values: Mapping[str, float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    scale: float = 1.0,
    digits: int = 2,
) -> list[float] | None:
    if not task_values:
        return None
    cases = sorted(task_values.keys())
    values = [task_values[c] for c in cases]
    k = len(values)
    rng = random.Random(seed)
    draws = [sum(rng.choices(values, k=k)) / k for _ in range(resamples)]
    ordered = sorted(draws)
    lo = _percentile(ordered, 0.025)
    hi = _percentile(ordered, 0.975)
    if lo is None or hi is None:
        return None
    return [round(scale * lo, digits), round(scale * hi, digits)]


def compute_paired_contrast(
    base_cells: Mapping[tuple[str, int], Mapping[str, Any]],
    treatment_cells: Mapping[tuple[str, int], Mapping[str, Any]],
    *,
    planned_keys: set[tuple[str, int]] | None = None,
    contrast_label: str | None = None,
    base_arm: str | None = None,
    treatment_arm: str | None = None,
    contrast_group: str | None = None,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Compute exact task-clustered paired contrast (`treatment` minus `base`), bounds, and 95% CI."""
    keys = sorted(set(base_cells.keys()) | set(treatment_cells.keys()) | (planned_keys or set()))
    matched: list[tuple[str, int]] = []
    win_cases: list[str] = []
    loss_cases: list[str] = []
    missing_cases: list[str] = []
    both_pass = 0
    both_fail = 0

    diffs_by_case: dict[str, list[int]] = defaultdict(list)
    base_by_case: dict[str, list[int]] = defaultdict(list)
    treat_by_case: dict[str, list[int]] = defaultdict(list)
    lower_by_case: dict[str, list[int]] = defaultdict(list)
    upper_by_case: dict[str, list[int]] = defaultdict(list)
    time_diff_by_case: dict[str, list[float]] = defaultdict(list)
    sup_diff_by_case: dict[str, list[float]] = defaultdict(list)
    base_sup_total = 0
    treat_sup_total = 0
    repairs_diff_by_case: dict[str, list[float]] = defaultdict(list)

    for case_id, repeat_idx in keys:
        key = (case_id, repeat_idx)
        label = f"{case_id}@{repeat_idx}"
        base_row = base_cells.get(key) or {}
        treat_row = treatment_cells.get(key) or {}
        old = base_row.get("task_success") if isinstance(base_row.get("task_success"), bool) else None
        new = treat_row.get("task_success") if isinstance(treat_row.get("task_success"), bool) else None

        # Worst-case and best-case Manski bounds across all planned pairs (matching server.py `_org_pair`).
        lower_by_case[case_id].append(int(new is True) - int(old is not False))
        upper_by_case[case_id].append(int(new is not False) - int(old is True))

        if old is None or new is None:
            missing_cases.append(label)
            continue

        matched.append(key)
        base_by_case[case_id].append(int(old))
        treat_by_case[case_id].append(int(new))
        diffs_by_case[case_id].append(int(new) - int(old))

        if old and new:
            both_pass += 1
        elif not old and not new:
            both_fail += 1
        elif new and not old:
            win_cases.append(label)
        else:
            loss_cases.append(label)

        b_time = _opt_float(base_row.get("total_wall_time_s"))
        t_time = _opt_float(treat_row.get("total_wall_time_s"))
        if b_time is not None and t_time is not None:
            time_diff_by_case[case_id].append(t_time - b_time)

        b_sup = (_opt_int(base_row.get("help_requests")) or 0) + (_opt_int(base_row.get("human_interventions")) or 0)
        t_sup = (_opt_int(treat_row.get("help_requests")) or 0) + (_opt_int(treat_row.get("human_interventions")) or 0)
        base_sup_total += b_sup
        treat_sup_total += t_sup
        sup_diff_by_case[case_id].append(float(t_sup - b_sup))

        b_rep = _opt_int(base_row.get("automated_repairs")) or 0
        t_rep = _opt_int(treat_row.get("automated_repairs")) or 0
        repairs_diff_by_case[case_id].append(float(t_rep - b_rep))

    planned_pairs = len(keys)
    matched_pairs = len(matched)
    n_tasks = len(diffs_by_case)

    # Average within each `case_id` first, then average across tasks!
    task_mean_diffs = {c: sum(vals) / len(vals) for c, vals in diffs_by_case.items()}
    task_mean_base = {c: sum(vals) / len(vals) for c, vals in base_by_case.items()}
    task_mean_treat = {c: sum(vals) / len(vals) for c, vals in treat_by_case.items()}

    delta = _mean(task_mean_diffs.values())
    base_pass_rate = _round_opt(_mean(task_mean_base.values()), 4)
    treatment_pass_rate = _round_opt(_mean(task_mean_treat.values()), 4)

    lo_bound = _mean(sum(vals) / len(vals) for vals in lower_by_case.values()) if lower_by_case else None
    hi_bound = _mean(sum(vals) / len(vals) for vals in upper_by_case.values()) if upper_by_case else None

    ci_95_pp = _cluster_bootstrap_ci(
        task_mean_diffs,
        resamples=bootstrap_resamples,
        seed=bootstrap_seed,
        scale=100.0,
        digits=2,
    )

    task_mean_time_diff = {c: sum(vals) / len(vals) for c, vals in time_diff_by_case.items()}
    wall_time_delta_s = _round_opt(_mean(task_mean_time_diff.values()), 4)
    wall_time_ci_95_s = _cluster_bootstrap_ci(
        task_mean_time_diff,
        resamples=bootstrap_resamples,
        seed=bootstrap_seed + 1,
        scale=1.0,
        digits=4,
    )

    task_mean_sup_diff = {c: sum(vals) / len(vals) for c, vals in sup_diff_by_case.items()}
    supervision_delta = _round_opt(_mean(task_mean_sup_diff.values()), 4)
    supervision_ci_95 = _cluster_bootstrap_ci(
        task_mean_sup_diff,
        resamples=bootstrap_resamples,
        seed=bootstrap_seed + 2,
        scale=1.0,
        digits=4,
    )
    automated_repairs_delta = _round_opt(
        _mean(sum(vals) / len(vals) for vals in repairs_diff_by_case.values()),
        4,
    ) if repairs_diff_by_case else None

    if n_tasks == 0:
        granularity_note: str | None = "No matched tasks available for task-clustered bootstrap."
    elif n_tasks == 1:
        granularity_note = "Single matched task (n_tasks=1); task-clustered bootstrap has zero between-task variance."
    elif n_tasks <= SMALL_SAMPLE_TASK_THRESHOLD:
        granularity_note = (
            f"Small task cluster sample (n_tasks={n_tasks} <= {SMALL_SAMPLE_TASK_THRESHOLD}): "
            f"1-task shift is {round(100.0 / n_tasks, 2)} pp; interpret percentile CIs alongside exact paired counts and planned bounds."
        )
    else:
        granularity_note = None

    return {
        "contrast": contrast_label,
        "base_arm": base_arm,
        "treatment_arm": treatment_arm,
        "contrast_group": contrast_group,
        "planned_pairs": planned_pairs,
        "matched_pairs": matched_pairs,
        "matched_coverage": round(matched_pairs / planned_pairs, 4) if planned_pairs > 0 else None,
        "n_tasks": n_tasks,
        "wins": len(win_cases),
        "losses": len(loss_cases),
        "both_pass": both_pass,
        "both_fail": both_fail,
        "win_cases": win_cases,
        "loss_cases": loss_cases,
        "rescued_cases": list(win_cases),
        "regressed_cases": list(loss_cases),
        "missing_cases": missing_cases,
        "base_pass_rate": base_pass_rate,
        "treatment_pass_rate": treatment_pass_rate,
        "delta_pp": round(100.0 * delta, 2) if delta is not None else None,
        "planned_bounds_pp": (
            [round(100.0 * lo_bound, 2), round(100.0 * hi_bound, 2)]
            if lo_bound is not None and hi_bound is not None
            else None
        ),
        "bootstrap_ci_95_pp": ci_95_pp,
        "bootstrap_resamples": bootstrap_resamples,
        "bootstrap_seed": bootstrap_seed,
        "granularity_note": granularity_note,
        "wall_time_delta_s": wall_time_delta_s,
        "wall_time_ci_95_s": wall_time_ci_95_s,
        "supervision_delta": supervision_delta,
        "supervision_ci_95": supervision_ci_95,
        "base_supervision_events": base_sup_total if matched_pairs > 0 else None,
        "treatment_supervision_events": treat_sup_total if matched_pairs > 0 else None,
        "automated_repairs_delta": automated_repairs_delta,
    }


def _is_reliable_positive_pp(contrast: Mapping[str, Any]) -> bool:
    delta = _opt_float(contrast.get("delta_pp"), allow_negative=True)
    if delta is None or delta <= 0.0:
        return False
    n_tasks = contrast.get("n_tasks")
    if isinstance(n_tasks, int) and n_tasks < 2:
        return False
    if "bootstrap_ci_95_pp" in contrast:
        ci = contrast.get("bootstrap_ci_95_pp")
        if not isinstance(ci, (list, tuple)) or len(ci) != 2 or _opt_float(ci[0], allow_negative=True) is None:
            return False
        return float(ci[0]) > 0.0
    return True


def _is_reliable_negative_delta(contrast: Mapping[str, Any], delta_key: str, ci_key: str) -> bool:
    delta = _opt_float(contrast.get(delta_key), allow_negative=True)
    if delta is None or delta >= 0.0:
        return False
    n_tasks = contrast.get("n_tasks")
    if isinstance(n_tasks, int) and n_tasks < 2:
        return False
    if ci_key in contrast and contrast.get(ci_key) is not None:
        ci = contrast.get(ci_key)
        if not isinstance(ci, (list, tuple)) or len(ci) != 2 or _opt_float(ci[1], allow_negative=True) is None:
            return False
        return float(ci[1]) < 0.0
    return True


def classify_workflow_verdict(
    c_vs_a: Mapping[str, Any] | None,
    c_vs_b: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Classify correctness, completion speed, and supervision/autonomy separately per protocol Section 1."""
    if not c_vs_a or not c_vs_b:
        return {
            "correctness_verdict": "inconclusive_mixed",
            "completion_speed_verdict": "unavailable",
            "supervision_autonomy_verdict": "unavailable",
            "speed_verdict": "unavailable",
            "supervision_verdict": "unavailable",
            "overall_verdict": "inconclusive_mixed",
            "dimensions_agree": False,
            "rationale": "Missing C vs A or C vs B paired contrast.",
        }

    delta_ca = _opt_float(c_vs_a.get("delta_pp"), allow_negative=True)
    delta_cb = _opt_float(c_vs_b.get("delta_pp"), allow_negative=True)

    if delta_ca is None or delta_cb is None or c_vs_a.get("matched_pairs") == 0 or c_vs_b.get("matched_pairs") == 0:
        correctness_verdict = "inconclusive_mixed"
    else:
        c_gt_a_rel = _is_reliable_positive_pp(c_vs_a)
        c_gt_b_rel = _is_reliable_positive_pp(c_vs_b)
        if c_gt_a_rel and c_gt_b_rel:
            correctness_verdict = "tailoring_supported"
        elif c_gt_a_rel and delta_cb <= 0.0:
            correctness_verdict = "generic_instructions_supported"
        elif delta_ca <= 0.0 and delta_cb <= 0.0:
            correctness_verdict = "no_improvement"
        else:
            correctness_verdict = "inconclusive_mixed"

    # Completion speed verdict (lower wall time is faster -> negative `wall_time_delta_s`).
    t_ca = _opt_float(c_vs_a.get("wall_time_delta_s"), allow_negative=True)
    t_cb = _opt_float(c_vs_b.get("wall_time_delta_s"), allow_negative=True)
    if t_ca is None or t_cb is None:
        speed_verdict = "unavailable"
    else:
        faster_a = _is_reliable_negative_delta(c_vs_a, "wall_time_delta_s", "wall_time_ci_95_s")
        faster_b = _is_reliable_negative_delta(c_vs_b, "wall_time_delta_s", "wall_time_ci_95_s")
        if faster_a and faster_b:
            speed_verdict = "tailoring_faster"
        elif faster_a and t_cb >= 0.0:
            speed_verdict = "generic_instructions_faster_or_tied"
        elif t_ca >= 0.0 and t_cb >= 0.0:
            speed_verdict = "no_speed_improvement"
        else:
            speed_verdict = "inconclusive_mixed"

    # Supervision / autonomy verdict (lower help_requests + human_interventions -> negative `supervision_delta`).
    s_ca = _opt_float(c_vs_a.get("supervision_delta"), allow_negative=True)
    s_cb = _opt_float(c_vs_b.get("supervision_delta"), allow_negative=True)
    if s_ca is None or s_cb is None:
        supervision_verdict = "unavailable"
    else:
        less_sup_a = _is_reliable_negative_delta(c_vs_a, "supervision_delta", "supervision_ci_95")
        less_sup_b = _is_reliable_negative_delta(c_vs_b, "supervision_delta", "supervision_ci_95")
        zero_all = (
            s_ca == 0.0
            and s_cb == 0.0
            and (c_vs_a.get("base_supervision_events") in {0, None})
            and (c_vs_a.get("treatment_supervision_events") in {0, None})
            and (c_vs_b.get("base_supervision_events") in {0, None})
        )
        if less_sup_a and less_sup_b:
            supervision_verdict = "reduced_supervision_supported"
        elif less_sup_a and s_cb >= 0.0:
            supervision_verdict = "generic_instructions_sufficient"
        elif zero_all:
            supervision_verdict = "autonomous_floor_tied"
        elif s_ca >= 0.0 and s_cb >= 0.0:
            supervision_verdict = "no_supervision_reduction"
        else:
            supervision_verdict = "inconclusive_mixed"

    dimensions_agree = (
        correctness_verdict == "tailoring_supported"
        and speed_verdict in {"tailoring_faster", "unavailable"}
        and supervision_verdict in {"reduced_supervision_supported", "autonomous_floor_tied", "unavailable"}
    )
    if correctness_verdict == "tailoring_supported" and speed_verdict == "no_speed_improvement":
        overall_verdict = "tailoring_correctness_with_speed_tradeoff"
    else:
        overall_verdict = correctness_verdict

    return {
        "correctness_verdict": correctness_verdict,
        "completion_speed_verdict": speed_verdict,
        "supervision_autonomy_verdict": supervision_verdict,
        "speed_verdict": speed_verdict,
        "supervision_verdict": supervision_verdict,
        "overall_verdict": overall_verdict,
        "dimensions_agree": dimensions_agree,
        "rationale": (
            f"correctness={correctness_verdict} (C vs A delta_pp={delta_ca}, C vs B delta_pp={delta_cb}); "
            f"speed={speed_verdict} (wall_time_delta_s: vs A={t_ca}, vs B={t_cb}); "
            f"supervision={supervision_verdict} (supervision_delta: vs A={s_ca}, vs B={s_cb})."
        ),
    }


def _compute_stratum_contrasts(
    arm_cells: Mapping[str, Mapping[tuple[str, int], Mapping[str, Any]]],
    *,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_label: dict[str, dict[str, Any]] = {}
    by_slug: dict[str, dict[str, Any]] = {}
    for offset, (label, slug, treat_arm, base_arm, group) in enumerate(STUDY1_CONTRAST_SPECS):
        base_map = arm_cells.get(base_arm, {})
        treat_map = arm_cells.get(treat_arm, {})
        res = compute_paired_contrast(
            base_map,
            treat_map,
            contrast_label=label,
            base_arm=base_arm,
            treatment_arm=treat_arm,
            contrast_group=group,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_seed=bootstrap_seed if offset == 0 else bootstrap_seed,
        )
        by_label[label] = res
        by_slug[slug] = res
    return by_label, by_slug


def _extract_final_diff_text(raw_row: Mapping[str, Any]) -> str:
    extra = raw_row.get("extra") if isinstance(raw_row.get("extra"), Mapping) else {}
    art = raw_row.get("artifact_metrics") if isinstance(raw_row.get("artifact_metrics"), Mapping) else {}
    val = raw_row.get("validation") if isinstance(raw_row.get("validation"), Mapping) else {}
    ws_diff = extra.get("workspace_diff") if isinstance(extra.get("workspace_diff"), Mapping) else {}

    for candidate in (
        raw_row.get("final_diff"),
        extra.get("final_diff"),
        art.get("final_diff"),
        extra.get("unified_diff"),
    ):
        if isinstance(candidate, str):
            return candidate
        if isinstance(candidate, Mapping):
            return "".join(str(candidate[k]) for k in sorted(candidate.keys()))

    for diff_map in (art.get("diffs"), ws_diff.get("diffs"), extra.get("diffs"), val.get("diffs")):
        if isinstance(diff_map, Mapping):
            return "".join(str(diff_map[k]) for k in sorted(diff_map.keys()))
    return ""


def _build_walkthrough_entry(
    c_row: Mapping[str, Any],
    base_row: Mapping[str, Any],
    *,
    compared_against: str,
    transition: str,
) -> dict[str, Any]:
    c_raw = c_row["raw"]
    b_raw = base_row["raw"]
    c_val = c_raw.get("validation") if isinstance(c_raw.get("validation"), Mapping) else {}
    b_val = b_raw.get("validation") if isinstance(b_raw.get("validation"), Mapping) else {}
    c_attr = c_raw.get("failure_attribution") if isinstance(c_raw.get("failure_attribution"), Mapping) else {}
    b_attr = b_raw.get("failure_attribution") if isinstance(b_raw.get("failure_attribution"), Mapping) else {}

    # Summarize decisive verification/execution evidence without including sealed hidden test source.
    def safe_validation_summary(v: Mapping[str, Any]) -> dict[str, Any]:
        return {
            k: v[k]
            for k in (
                "public_passed",
                "hidden_passed",
                "public_pytest",
                "hidden_pytest",
                "ast_valid",
                "syntax_ok",
                "scope_ok",
                "untouched_files_ok",
                "regions_ok",
                "protected_files_intact",
                "public_exit_code",
                "hidden_exit_code",
                "changed_files",
                "modified_files",
            )
            if k in v
        }

    return redact_secrets(
        {
            "case_id": c_row["case_id"],
            "category": c_row["category"],
            "execution_profile": c_row["execution_profile"],
            "split": c_row["split"],
            "budget_mode": c_row["budget_mode"],
            "pair_key": f"{c_row['case_id']}@{c_row['pair_index']}",
            "compared_against": compared_against,
            "transition": transition,
            "original_task": c_row.get("original_task") or base_row.get("original_task") or "",
            "generated_prompt": c_row.get("generated_prompt") or c_row.get("executor_user_input") or "",
            "handoff_audit": c_row.get("handoff_audit") or {
                "arm": c_row["arm"],
                "exact_byte_match": c_row.get("exact_byte_match"),
            },
            "actual_delegation": {
                "arm_c": {
                    "subagents_spawned": c_row["subagents_spawned"],
                    "delegated": c_row["delegated"],
                    "handoffs": c_row["handoffs"],
                    "revisions": c_row["revisions"],
                    "automated_repairs": c_row["automated_repairs"],
                    "help_requests": c_row["help_requests"],
                },
                "baseline": {
                    "arm": compared_against,
                    "subagents_spawned": base_row["subagents_spawned"],
                    "delegated": base_row["delegated"],
                    "handoffs": base_row["handoffs"],
                    "revisions": base_row["revisions"],
                    "automated_repairs": base_row["automated_repairs"],
                    "help_requests": base_row["help_requests"],
                },
            },
            "decisive_evidence": {
                "arm_c_failure_stage": c_row.get("failure_stage"),
                "baseline_failure_stage": base_row.get("failure_stage"),
                "arm_c_attribution": c_attr.get("primary_cause") or c_raw.get("failure_category"),
                "baseline_attribution": b_attr.get("primary_cause") or b_raw.get("failure_category"),
                "arm_c_validation": safe_validation_summary(c_val),
                "baseline_validation": safe_validation_summary(b_val),
            },
            "final_diff": _extract_final_diff_text(c_raw),
            "baseline_final_diff": _extract_final_diff_text(b_raw),
            "independent_verdict": {
                "arm_c_task_success": c_row["task_success"],
                "baseline_arm": compared_against,
                "baseline_task_success": base_row["task_success"],
                "verified_without_human_intervention": (
                    c_row["human_interventions"] == 0 and base_row["human_interventions"] == 0
                ),
            },
        }
    )


def extract_case_walkthroughs(runs: Iterable[dict[str, Any] | CaseResult]) -> dict[str, Any]:
    """Extract paired improvements (`F -> P`) and regressions (`P -> F`) for Arm C vs B/A."""
    normalized = _normalize_study1_trials(runs)
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in normalized:
        grouped[(row["execution_profile"], row["split"], row["budget_mode"])].append(row)

    def stratum_sort_key(key: tuple[str, str, str]) -> tuple[int, int, str]:
        profile, split, budget = key
        return (
            0 if split == "held_out" else 1,
            0 if budget == BUDGET_DOWNSTREAM_MATCHED else 1,
            profile,
        )

    improvements: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []

    for stratum_key in sorted(grouped.keys(), key=stratum_sort_key):
        rows = grouped[stratum_key]
        use_seed = any(r["seed_control"] and r["seed"] is not None for r in rows) and all(
            r["seed"] is not None for r in rows if not r["is_unrun"]
        )
        by_arm: dict[str, dict[tuple[str, int], dict[str, Any]]] = {}
        for arm in (ARM_A_DIRECT, ARM_B_STATIC, ARM_C_TASK_ONLY):
            by_arm[arm] = _dedupe_arm_cells([r for r in rows if r["arm"] == arm], use_seed=use_seed)

        c_cells = by_arm[ARM_C_TASK_ONLY]
        for base_arm in (ARM_B_STATIC, ARM_A_DIRECT):
            base_cells = by_arm[base_arm]
            for pair_key in sorted(c_cells.keys() & base_cells.keys()):
                c_row = c_cells[pair_key]
                b_row = base_cells[pair_key]
                if c_row["task_success"] is True and b_row["task_success"] is False:
                    improvements.append(
                        _build_walkthrough_entry(c_row, b_row, compared_against=base_arm, transition="F -> P")
                    )
                elif c_row["task_success"] is False and b_row["task_success"] is True:
                    regressions.append(
                        _build_walkthrough_entry(c_row, b_row, compared_against=base_arm, transition="P -> F")
                    )

    notes: list[str] = []
    if not improvements:
        notes.append("No paired F -> P improvements for Arm C over Arm A or Arm B were observed.")
    if not regressions:
        notes.append("No paired P -> F regressions for Arm C relative to Arm A or Arm B were observed.")
    note = " ".join(notes) if notes else "Extracted paired improvements and regressions from matched trials."

    return {
        "improvements": improvements,
        "regressions": regressions,
        "note": note,
    }


def analyze_study1_runs(
    runs: Iterable[dict[str, Any] | CaseResult],
    *,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Run Study 1 paired statistical engine strictly stratified by `(execution_profile, split, budget_mode)`."""
    runs_list = list(runs)
    normalized = _normalize_study1_trials(runs_list)

    by_stratum_rows: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in normalized:
        by_stratum_rows[(row["execution_profile"], row["split"], row["budget_mode"])].append(row)

    strata_list: list[dict[str, Any]] = []
    by_stratum_key: dict[str, dict[str, Any]] = {}
    nested_groups: dict[str, dict[str, dict[str, dict[str, Any]]]] = defaultdict(lambda: defaultdict(dict))
    arm_cells_by_stratum: dict[tuple[str, str, str], dict[str, dict[tuple[str, int], dict[str, Any]]]] = {}

    for stratum_tuple in sorted(by_stratum_rows.keys()):
        profile, split, budget_mode = stratum_tuple
        rows = by_stratum_rows[stratum_tuple]
        non_unrun = [r for r in rows if not r["is_unrun"]]
        use_seed = bool(
            non_unrun
            and any(r["seed_control"] for r in non_unrun)
            and all(r["seed"] is not None for r in non_unrun)
        )

        observed_arms = [a for a in STUDY1_ARMS if any(r["arm"] == a for r in rows)]
        extra_arms = sorted({r["arm"] for r in rows if r["arm"] not in STUDY1_ARMS})
        ordered_arms = [*STUDY1_ARMS, *extra_arms]

        arms_summary: dict[str, dict[str, Any]] = {}
        arm_cells: dict[str, dict[tuple[str, int], dict[str, Any]]] = {}
        for arm in ordered_arms:
            arm_rows = [r for r in rows if r["arm"] == arm]
            deduped_map = _dedupe_arm_cells(arm_rows, use_seed=use_seed)
            arm_cells[arm] = deduped_map
            if arm_rows or arm in STUDY1_ARMS:
                arms_summary[arm] = summarize_study1_arm(arm, list(deduped_map.values()))

        arm_cells_by_stratum[stratum_tuple] = arm_cells
        contrasts, contrasts_by_id = _compute_stratum_contrasts(
            arm_cells,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_seed=bootstrap_seed,
        )

        # Category breakdown across TASK_CATEGORIES + any extra observed categories.
        observed_cats = sorted({r["category"] for r in rows if r["category"] not in TASK_CATEGORIES})
        by_category: dict[str, dict[str, Any]] = {}
        for cat in (*TASK_CATEGORIES, *observed_cats):
            cat_rows = [r for r in rows if r["category"] == cat]
            if not cat_rows and cat not in TASK_CATEGORIES:
                continue
            cat_cells = {
                arm: _dedupe_arm_cells([r for r in cat_rows if r["arm"] == arm], use_seed=use_seed)
                for arm in ordered_arms
            }
            cat_arms = {
                arm: summarize_study1_arm(arm, list(cat_cells[arm].values()))
                for arm in ordered_arms
                if arm in STUDY1_ARMS or any(r["arm"] == arm for r in cat_rows)
            }
            cat_contrasts, cat_contrasts_by_id = _compute_stratum_contrasts(
                cat_cells,
                bootstrap_resamples=bootstrap_resamples,
                bootstrap_seed=bootstrap_seed,
            )
            by_category[cat] = {
                "category": cat,
                "arms": cat_arms,
                "contrasts": cat_contrasts,
                "contrasts_by_id": cat_contrasts_by_id,
                "verdict": classify_workflow_verdict(cat_contrasts["C vs A"], cat_contrasts["C vs B"]),
            }

        verdict = classify_workflow_verdict(contrasts["C vs A"], contrasts["C vs B"])
        stratum_id = f"{profile}|{split}|{budget_mode}"
        stratum_payload = {
            "stratum_id": stratum_id,
            "execution_profile": profile,
            "split": split,
            "budget_mode": budget_mode,
            "seed_control": use_seed,
            "pair_key": "(case_id, seed)" if use_seed else "(case_id, trial)",
            "observed_arms": observed_arms + extra_arms,
            "arms": arms_summary,
            "contrast_order": [spec[0] for spec in STUDY1_CONTRAST_SPECS],
            "contrasts": contrasts,
            "contrasts_by_id": contrasts_by_id,
            "by_category": by_category,
            "verdict": verdict,
        }
        strata_list.append(stratum_payload)
        by_stratum_key[stratum_id] = stratum_payload
        nested_groups[profile][split][budget_mode] = stratum_payload

    # Paired `downstream_matched` vs `total_matched` comparison per `(execution_profile, split)` for Arms C and D.
    budget_mode_comparisons: dict[str, dict[str, Any]] = {}
    profile_splits = sorted({(p, s) for p, s, _ in by_stratum_rows.keys()})
    for profile, split in profile_splits:
        down_key = (profile, split, BUDGET_DOWNSTREAM_MATCHED)
        tot_key = (profile, split, BUDGET_TOTAL_MATCHED)
        if down_key not in by_stratum_rows or tot_key not in by_stratum_rows:
            continue

        arm_results: dict[str, Any] = {}
        for arm in (ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE):
            down_cells = arm_cells_by_stratum[down_key].get(arm, {})
            tot_cells = arm_cells_by_stratum[tot_key].get(arm, {})
            tot_rows = [r for r in by_stratum_rows[tot_key] if r["arm"] == arm]

            unsupported = bool(tot_rows) and all(
                r["task_success"] is None and r.get("missing_reason") == "provider_token_cap_unsupported"
                for r in tot_rows
            )
            paired = compute_paired_contrast(
                down_cells,
                tot_cells,
                contrast_label=f"{arm}: {BUDGET_TOTAL_MATCHED} vs {BUDGET_DOWNSTREAM_MATCHED}",
                base_arm=BUDGET_DOWNSTREAM_MATCHED,
                treatment_arm=BUDGET_TOTAL_MATCHED,
                contrast_group="budget_mode_comparison",
                bootstrap_resamples=bootstrap_resamples,
                bootstrap_seed=bootstrap_seed,
            )
            if unsupported:
                arm_results[arm] = {
                    "status": "unavailable",
                    "reason": "provider_token_cap_unsupported",
                    "execution_profile": profile,
                    "split": split,
                    "arm": arm,
                    **paired,
                }
            else:
                arm_results[arm] = {
                    "status": "available" if paired["matched_pairs"] > 0 else "unavailable",
                    "reason": None if paired["matched_pairs"] > 0 else "no_matched_evaluable_pairs",
                    "execution_profile": profile,
                    "split": split,
                    "arm": arm,
                    **paired,
                }

        budget_mode_comparisons[f"{profile}|{split}"] = {
            "execution_profile": profile,
            "split": split,
            "arms": arm_results,
        }

    return {
        "experiment": STUDY1_EXPERIMENT_ID,
        "pooling_policy": "strict_no_pooling_across_profile_split_or_budget_mode",
        "bootstrap_seed": bootstrap_seed,
        "bootstrap_resamples": bootstrap_resamples,
        "total_normalized_trials": len(normalized),
        "strata": strata_list,
        "by_stratum": by_stratum_key,
        "groups": {p: {s: dict(b_map) for s, b_map in s_map.items()} for p, s_map in nested_groups.items()},
        "budget_mode_comparisons": budget_mode_comparisons,
        "walkthroughs": extract_case_walkthroughs(runs_list),
    }


def _normalize_timeout_key(value: Any) -> int | float:
    num = _opt_float(value)
    if num is None:
        return 0
    return int(num) if num.is_integer() else round(num, 3)


def _index_blinded_reviews(
    blinded_reviews: Mapping[str, Any] | Iterable[dict[str, Any]] | None,
) -> dict[str, bool]:
    if blinded_reviews is None:
        return {}
    indexed: dict[str, bool] = {}

    def extract_bool(entry: Any) -> bool | None:
        if isinstance(entry, bool):
            return entry
        if isinstance(entry, Mapping):
            for k in ("blinded_reviewer_useful", "overall_useful", "useful", "semantically_useful", "passed"):
                if isinstance(entry.get(k), bool):
                    return entry[k]
        return None

    if isinstance(blinded_reviews, Mapping):
        # Support `{"reviews": [...]}` or `{"items": [...]}` wrapper as well as `{cell_id: bool | dict}`.
        if isinstance(blinded_reviews.get("reviews"), list) and len(blinded_reviews) <= 4:
            return _index_blinded_reviews(blinded_reviews["reviews"])
        if isinstance(blinded_reviews.get("items"), list) and "protocol" in blinded_reviews:
            return _index_blinded_reviews(blinded_reviews["items"])
        for key, val in blinded_reviews.items():
            verdict = extract_bool(val)
            if verdict is not None:
                indexed[str(key)] = verdict
        return indexed

    for item in blinded_reviews:
        if not isinstance(item, Mapping):
            continue
        verdict = extract_bool(item)
        if verdict is None:
            continue
        for id_key in ("cell_id", "cell_key", "blinded_id", "blind_id", "anon_id", "id"):
            if item.get(id_key) is not None:
                indexed[str(item[id_key])] = verdict
    return indexed


def _normalize_study2_cells(
    runs: Iterable[dict[str, Any] | CaseResult],
    *,
    blinded_lookup: Mapping[str, bool] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    blinded_map = blinded_lookup or {}
    cells: list[dict[str, Any]] = []
    thinking_leak_count = 0

    for item in runs:
        if isinstance(item, CaseResult):
            item_dict: dict[str, Any] = item.to_dict()
        elif isinstance(item, Mapping):
            item_dict = dict(item)
        else:
            continue

        experiment = item_dict.get("experiment")
        if experiment == STUDY1_EXPERIMENT_ID:
            continue

        raw_list: list[Any] | None = None
        config: Mapping[str, Any] = {}
        run_id = str(item_dict.get("run_id") or "study2")
        if isinstance(item_dict.get("study2_cells"), list):
            raw_list = item_dict["study2_cells"]
            config = item_dict.get("config") if isinstance(item_dict.get("config"), Mapping) else {}
        elif isinstance(item_dict.get("cells"), list):
            raw_list = item_dict["cells"]
            config = item_dict.get("config") if isinstance(item_dict.get("config"), Mapping) else {}
        elif isinstance(item_dict.get("cases"), list) and "case_id" not in item_dict:
            raw_list = item_dict["cases"]
            config = item_dict.get("config") if isinstance(item_dict.get("config"), Mapping) else {}

        items_to_process = raw_list if raw_list is not None else [item_dict]
        for idx, raw_cell in enumerate(items_to_process):
            outer_c = raw_cell.to_dict() if isinstance(raw_cell, CaseResult) else dict(raw_cell)
            outer_extra = outer_c.get("extra") if isinstance(outer_c.get("extra"), Mapping) else {}
            if isinstance(outer_extra.get("study2_cell"), Mapping):
                c: dict[str, Any] = {**outer_c, **dict(outer_extra["study2_cell"])}
                extra: Mapping[str, Any] = outer_extra
            else:
                c = outer_c
                extra = outer_extra
            mm = c.get("model_metrics") if isinstance(c.get("model_metrics"), Mapping) else {}
            rubric_raw = c.get("rubric") or c.get("plan_rubric") or extra.get("rubric") or extra.get("plan_rubric")
            if hasattr(rubric_raw, "to_dict"):
                rubric: Mapping[str, Any] = rubric_raw.to_dict()
            elif isinstance(rubric_raw, Mapping):
                rubric = rubric_raw
            else:
                rubric = {}

            for tk in _THINKING_DICT_KEYS:
                if any(isinstance(src.get(tk), str) and src.get(tk) for src in (c, extra, mm)):
                    thinking_leak_count += 1
                    break

            cohort = str(c.get("cohort") or extra.get("cohort") or config.get("cohort") or c.get("step") or "default")
            effort = str(
                c.get("reasoning_effort")
                or c.get("effort")
                or extra.get("reasoning_effort")
                or extra.get("effort")
                or mm.get("reasoning_effort")
                or config.get("reasoning_effort")
                or "unspecified"
            )
            max_tokens = (
                _opt_int(c.get("max_tokens"))
                or _opt_int(extra.get("max_tokens"))
                or _opt_int(mm.get("max_tokens"))
                or _opt_int(config.get("max_tokens"))
                or 0
            )
            format_kind = str(
                c.get("format_kind")
                or extra.get("format_kind")
                or rubric.get("format_kind")
                or config.get("format_kind")
                or "natural_language"
            )
            timeout_seconds = _normalize_timeout_key(
                c.get("timeout_seconds")
                if c.get("timeout_seconds") is not None
                else (
                    extra.get("timeout_seconds")
                    if extra.get("timeout_seconds") is not None
                    else (mm.get("timeout_seconds") if mm.get("timeout_seconds") is not None else config.get("timeout_seconds"))
                )
            )
            case_id = str(c.get("case_id") or extra.get("case_id") or f"cell_{idx}")
            cell_id = str(
                c.get("cell_id")
                or c.get("cell_key")
                or extra.get("cell_id")
                or extra.get("cell_key")
                or f"{run_id}:{cohort}:{case_id}:{effort}:{max_tokens}:{format_kind}:{timeout_seconds}:{idx}"
            )
            blinded_id = (
                c.get("blinded_id")
                or c.get("blind_id")
                or extra.get("blinded_id")
                or extra.get("blind_id")
                or c.get("anon_id")
                or extra.get("anon_id")
            )

            visible_text = (
                c.get("visible_output")
                or c.get("visible_output_text")
                or extra.get("visible_output")
                or extra.get("visible_output_text")
                or c.get("content")
                or ""
            )
            vis_chars = _opt_int(c.get("visible_output_chars") if "visible_output_chars" in c else extra.get("visible_output_chars"))
            if isinstance(c.get("has_visible_answer"), bool):
                has_visible = c["has_visible_answer"]
            elif isinstance(extra.get("has_visible_answer"), bool):
                has_visible = extra["has_visible_answer"]
            elif vis_chars is not None:
                has_visible = vis_chars > 0
            else:
                has_visible = bool(str(visible_text).strip())

            ttfa_ms = None
            for cand in (
                c.get("time_to_first_visible_answer_ms"),
                c.get("ttfa_visible_ms"),
                extra.get("time_to_first_visible_answer_ms"),
                extra.get("ttfa_visible_ms"),
                mm.get("ttft_ms") if has_visible else None,
            ):
                if (val := _opt_float(cand)) is not None:
                    ttfa_ms = val
                    break

            completion_ms = None
            for cand in (
                c.get("completion_ms"),
                c.get("completion_time_ms"),
                c.get("total_completion_ms"),
                c.get("latency_ms"),
                c.get("duration_ms"),
                extra.get("completion_ms"),
                extra.get("completion_time_ms"),
                mm.get("latency_ms"),
            ):
                if (val := _opt_float(cand)) is not None:
                    completion_ms = val
                    break

            input_tokens = _opt_int(c.get("input_tokens"))
            if input_tokens is None:
                input_tokens = _opt_int(extra.get("input_tokens") if "input_tokens" in extra else mm.get("input_tokens"))
            output_tokens = _opt_int(c.get("output_tokens"))
            if output_tokens is None:
                output_tokens = _opt_int(extra.get("output_tokens") if "output_tokens" in extra else mm.get("output_tokens"))

            stop_reason_raw = c.get("stop_reason") or extra.get("stop_reason") or mm.get("stop_reason")
            if not stop_reason_raw:
                err = str(c.get("error_type") or extra.get("error_type") or c.get("failure_category") or "").lower()
                stop_reason = "timeout" if "timeout" in err else "unknown"
            else:
                stop_reason = str(stop_reason_raw).strip().lower()

            eff_cap = _opt_int(c.get("effective_max_tokens") if "effective_max_tokens" in c else extra.get("effective_max_tokens"))
            cap_clipped = bool(
                c.get("cap_silently_clipped")
                or extra.get("cap_silently_clipped")
                or (eff_cap is not None and max_tokens > 0 and eff_cap < max_tokens)
            )

            json_syntax = c.get("json_syntax_valid")
            if not isinstance(json_syntax, bool):
                json_syntax = extra.get("json_syntax_valid") if isinstance(extra.get("json_syntax_valid"), bool) else rubric.get("json_syntax_valid")
            if not isinstance(json_syntax, bool):
                json_syntax = False if format_kind == "strict_json" and not has_visible else None

            json_admitted = c.get("json_admitted")
            if not isinstance(json_admitted, bool):
                json_admitted = extra.get("json_admitted") if isinstance(extra.get("json_admitted"), bool) else rubric.get("json_admitted")
            if not isinstance(json_admitted, bool):
                json_admitted = False if format_kind == "strict_json" and json_syntax is False else None

            rubric_score = _opt_float(c.get("rubric_score"))
            if rubric_score is None:
                rubric_score = _opt_float(extra.get("rubric_score") if "rubric_score" in extra else rubric.get("rubric_score"))

            det_useful = None
            for cand in (
                c.get("deterministic_useful"),
                c.get("semantically_useful"),
                extra.get("deterministic_useful"),
                extra.get("semantically_useful"),
                rubric.get("semantically_useful"),
            ):
                if isinstance(cand, bool):
                    det_useful = cand
                    break

            exec_begin = None
            for cand in (
                c.get("execution_could_begin"),
                extra.get("execution_could_begin"),
                rubric.get("execution_could_begin"),
            ):
                if isinstance(cand, bool):
                    exec_begin = cand
                    break

            blinded_useful: bool | None = None
            for cand in (
                c.get("blinded_reviewer_useful"),
                extra.get("blinded_reviewer_useful"),
                (c.get("blinded_review") or {}).get("overall_useful") if isinstance(c.get("blinded_review"), Mapping) else None,
                (c.get("blinded_review") or {}).get("useful") if isinstance(c.get("blinded_review"), Mapping) else None,
                (extra.get("blinded_review") or {}).get("overall_useful") if isinstance(extra.get("blinded_review"), Mapping) else None,
                (extra.get("blinded_review") or {}).get("useful") if isinstance(extra.get("blinded_review"), Mapping) else None,
            ):
                if isinstance(cand, bool):
                    blinded_useful = cand
                    break
            if cell_id in blinded_map:
                blinded_useful = blinded_map[cell_id]
            elif blinded_id is not None and str(blinded_id) in blinded_map:
                blinded_useful = blinded_map[str(blinded_id)]

            cells.append(
                {
                    "raw": c,
                    "run_id": run_id,
                    "cell_id": cell_id,
                    "blinded_id": str(blinded_id) if blinded_id is not None else None,
                    "case_id": case_id,
                    "cohort": cohort,
                    "reasoning_effort": effort,
                    "max_tokens": max_tokens,
                    "format_kind": format_kind,
                    "timeout_seconds": timeout_seconds,
                    "has_visible_answer": has_visible,
                    "ttfa_visible_ms": ttfa_ms,
                    "completion_ms": completion_ms,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "stop_reason": stop_reason,
                    "cap_silently_clipped": cap_clipped,
                    "json_syntax_valid": json_syntax,
                    "json_admitted": json_admitted,
                    "rubric_score": rubric_score,
                    "deterministic_useful": det_useful,
                    "execution_could_begin": exec_begin,
                    "blinded_reviewer_useful": blinded_useful,
                    "thinking_content": None,
                }
            )
    return cells, thinking_leak_count


def analyze_study2_runs(
    runs: Iterable[dict[str, Any] | CaseResult],
    *,
    blinded_reviews: Mapping[str, Any] | Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate Study 2 diagnostic matrix by `(cohort, reasoning_effort, max_tokens, format_kind, timeout_seconds)`."""
    blinded_lookup = _index_blinded_reviews(blinded_reviews)
    cells, thinking_leak_count = _normalize_study2_cells(runs, blinded_lookup=blinded_lookup)

    grouped: dict[tuple[str, str, int, str, int | float], list[dict[str, Any]]] = defaultdict(list)
    for cell in cells:
        key = (
            cell["cohort"],
            cell["reasoning_effort"],
            cell["max_tokens"],
            cell["format_kind"],
            cell["timeout_seconds"],
        )
        grouped[key].append(cell)

    effort_order = {"low": 0, "medium": 1, "high": 2}
    sorted_keys = sorted(
        grouped.keys(),
        key=lambda k: (k[0], effort_order.get(k[1], 99), k[1], k[2], k[3], float(k[4])),
    )

    matrix: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}

    for key in sorted_keys:
        cohort, effort, max_tokens, format_kind, timeout_seconds = key
        bucket = grouped[key]
        n = len(bucket)

        ttfas = sorted(c["ttfa_visible_ms"] for c in bucket if c["ttfa_visible_ms"] is not None)
        completions = sorted(c["completion_ms"] for c in bucket if c["completion_ms"] is not None)
        in_toks = [c["input_tokens"] for c in bucket if c["input_tokens"] is not None]
        out_toks = [c["output_tokens"] for c in bucket if c["output_tokens"] is not None]
        stop_counts = dict(sorted(Counter(c["stop_reason"] for c in bucket).items()))

        json_syn_vals = [c["json_syntax_valid"] for c in bucket if isinstance(c["json_syntax_valid"], bool)]
        json_adm_vals = [c["json_admitted"] for c in bucket if isinstance(c["json_admitted"], bool)]
        rubric_vals = [c["rubric_score"] for c in bucket if c["rubric_score"] is not None]
        det_vals = [c["deterministic_useful"] for c in bucket if isinstance(c["deterministic_useful"], bool)]
        exec_vals = [c["execution_could_begin"] for c in bucket if isinstance(c["execution_could_begin"], bool)]
        blind_vals = [c["blinded_reviewer_useful"] for c in bucket if isinstance(c["blinded_reviewer_useful"], bool)]

        row_summary = {
            "cohort": cohort,
            "reasoning_effort": effort,
            "max_tokens": max_tokens,
            "format_kind": format_kind,
            "timeout_seconds": timeout_seconds,
            "n": n,
            "visible_answer_rate": round(sum(1 for c in bucket if c["has_visible_answer"]) / n, 4) if n > 0 else None,
            "median_ttfa_visible_ms": round(float(median(ttfas)), 2) if ttfas else None,
            "median_completion_ms": round(float(median(completions)), 2) if completions else None,
            "mean_input_tokens": _round_opt(_mean(in_toks), 2),
            "mean_output_tokens": _round_opt(_mean(out_toks), 2),
            "stop_reason_counts": stop_counts,
            "cap_silently_clipped_count": sum(1 for c in bucket if c["cap_silently_clipped"]),
            "json_syntax_valid_rate": round(sum(1 for v in json_syn_vals if v) / len(json_syn_vals), 4) if json_syn_vals else None,
            "json_admitted_rate": round(sum(1 for v in json_adm_vals if v) / len(json_adm_vals), 4) if json_adm_vals else None,
            "mean_rubric_score": _round_opt(_mean(rubric_vals), 4),
            "deterministic_useful_rate": round(sum(1 for v in det_vals if v) / len(det_vals), 4) if det_vals else None,
            "execution_could_begin_rate": round(sum(1 for v in exec_vals if v) / len(exec_vals), 4) if exec_vals else None,
            "blinded_reviewer_useful_rate": round(sum(1 for v in blind_vals if v) / len(blind_vals), 4) if blind_vals else None,
        }
        matrix.append(row_summary)
        by_key[f"{cohort}|{effort}|{max_tokens}|{format_kind}|{timeout_seconds}"] = row_summary

    blinded_present = sum(1 for c in cells if isinstance(c["blinded_reviewer_useful"], bool))
    return {
        "experiment": STUDY2_EXPERIMENT_ID,
        "total_cells": len(cells),
        "thinking_content_leak_count": thinking_leak_count,
        "blinded_review_scored_cells": blinded_present,
        "blinded_review_coverage": round(blinded_present / len(cells), 4) if cells else None,
        "cells": matrix,
        "matrix": matrix,
        "by_key": by_key,
    }


def _safe_filename_part(value: Any) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", str(value).strip()).strip("._")
    return cleaned or "item"


def _assert_not_symlink_tree(path: Path) -> None:
    """Reject symlinks, junctions, and reparse points anywhere along or beneath `path`."""
    current = path
    ancestors: list[Path] = []
    while True:
        ancestors.append(current)
        if current.parent == current:
            break
        current = current.parent
    for anc in reversed(ancestors):
        if anc.exists():
            info = anc.lstat()
            if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError(f"Refusing symlink or reparse-point destination: {anc}")
    if path.exists() and path.is_dir():
        for root, dirs, files in os.walk(path, followlinks=False):
            base = Path(root)
            for name in (*dirs, *files):
                candidate = base / name
                info = candidate.lstat()
                if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    raise ValueError(f"Refusing symlink or reparse-point inside package directory: {candidate}")


class _EvidenceSanitizer:
    """Scrubs secrets, private thinking traces, and sealed hidden-test / oracle strings while tracking violations."""

    def __init__(self, forbidden_strings: Iterable[str] = ()) -> None:
        # Sort longest-first so multi-line hidden test blocks match before substrings.
        deduped = sorted(
            {s for s in forbidden_strings if isinstance(s, str) and s.strip()},
            key=len,
            reverse=True,
        )
        self.forbidden_strings: tuple[str, ...] = tuple(deduped)
        self.violations: list[dict[str, Any]] = []

    def _record(self, kind: str, location: str, detail: str) -> None:
        self.violations.append({"kind": kind, "location": location, "detail": detail})

    def scrub_text(self, text: str, *, location: str) -> str:
        out = text
        for idx, forbidden in enumerate(self.forbidden_strings):
            if forbidden in out:
                self._record(
                    "forbidden_oracle_string",
                    location,
                    f"Scrubbed forbidden/hidden-test string #{idx} (sha256={sha256(forbidden)[:12]}).",
                )
                out = out.replace(forbidden, "[REDACTED_HIDDEN_ORACLE]")

        for pattern_name, regex, replacement in _CREDENTIAL_PATTERNS:
            if regex.search(out):
                self._record("credential_pattern", location, f"Redacted {pattern_name} credential match.")
                out = regex.sub(replacement, out)

        return redact_secrets(out)

    def scrub_value(self, value: Any, *, location: str, keep_null_thinking: bool = False) -> Any:
        if isinstance(value, Mapping):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                key_str = str(k)
                norm_key = key_str.casefold().replace("-", "_")
                sub_loc = f"{location}.{key_str}"

                if norm_key in _HIDDEN_ORACLE_DICT_KEYS:
                    if v is not None and v != "" and v != {} and v != []:
                        self._record("hidden_test_field", sub_loc, f"Stripped sealed oracle field {key_str!r}.")
                        if isinstance(v, str) and v.strip() and v.strip() not in self.forbidden_strings:
                            self.forbidden_strings = tuple(
                                sorted({*self.forbidden_strings, v.strip()}, key=len, reverse=True)
                            )
                    continue

                if norm_key in _THINKING_DICT_KEYS:
                    if v is not None and v != "":
                        self._record("thinking_content_present", sub_loc, f"Stripped private reasoning field {key_str!r}.")
                    if keep_null_thinking and key_str == "thinking_content":
                        cleaned["thinking_content"] = None
                    continue

                if norm_key in _EXTRA_SECRET_KEYS and v is not None and v != "" and v != "***":
                    self._record("secret_key", sub_loc, f"Masked secret field {key_str!r}.")
                    cleaned[key_str] = "***"
                    continue

                cleaned[key_str] = self.scrub_value(v, location=sub_loc, keep_null_thinking=False)
            if keep_null_thinking and "thinking_content" not in cleaned:
                cleaned["thinking_content"] = None
            return redact_secrets(cleaned)

        if isinstance(value, list):
            return [self.scrub_value(item, location=f"{location}[{i}]") for i, item in enumerate(value)]
        if isinstance(value, tuple):
            return [self.scrub_value(item, location=f"{location}[{i}]") for i, item in enumerate(value)]
        if isinstance(value, str):
            return self.scrub_text(value, location=location)
        return value

    def verify_clean_file(self, path: Path, rel_posix: str) -> list[dict[str, Any]]:
        """Post-write check confirming zero unredacted secrets, hidden tests, or non-null thinking_content."""
        leaks: list[dict[str, Any]] = []
        text = path.read_text(encoding="utf-8")
        for idx, forbidden in enumerate(self.forbidden_strings):
            if forbidden in text:
                leaks.append({"kind": "post_write_forbidden_leak", "location": rel_posix, "detail": f"oracle #{idx}"})
        for pattern_name, regex, _ in _CREDENTIAL_PATTERNS:
            if regex.search(text):
                leaks.append({"kind": "post_write_credential_leak", "location": rel_posix, "detail": pattern_name})
        if rel_posix == "study2_cells.jsonl":
            for line_no, line in enumerate(text.splitlines(), 1):
                if not line.strip():
                    continue
                parsed = json.loads(line)
                if parsed.get("thinking_content") is not None or any(
                    k in parsed and parsed[k] is not None for k in ("thinking", "private_reasoning", "reasoning_content")
                ):
                    leaks.append(
                        {
                            "kind": "post_write_thinking_leak",
                            "location": f"{rel_posix}:{line_no}",
                            "detail": "Non-null thinking content in study2_cells.jsonl",
                        }
                    )
        return leaks


def _load_db_runs(db_path: Path) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "runs" not in tables:
            return []
        rows = conn.execute("SELECT payload_json FROM runs ORDER BY created_at ASC, run_id ASC").fetchall()
    finally:
        conn.close()
    return [json.loads(raw) for (raw,) in rows]


def _write_utf8_lf(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def _sha256_file_bytes(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verify_package_checksums(out_dir: Path | str) -> dict[str, Any]:
    """Verify `SHA256SUMS.txt` against every file in `out_dir` and detect missing, modified, or unexpected files."""
    root = Path(out_dir)
    if not root.exists() or not root.is_dir():
        return {
            "ok": False,
            "valid": False,
            "checked_count": 0,
            "mismatched": [],
            "missing": ["SHA256SUMS.txt"],
            "unexpected": [],
            "invalid_entries": [],
            "checksums_path": str(root / "SHA256SUMS.txt"),
        }

    try:
        _assert_not_symlink_tree(root)
    except ValueError as exc:
        return {
            "ok": False,
            "valid": False,
            "checked_count": 0,
            "mismatched": [],
            "missing": [],
            "unexpected": [],
            "invalid_entries": [str(exc)],
            "checksums_path": str(root / "SHA256SUMS.txt"),
        }

    sums_path = root / "SHA256SUMS.txt"
    if not sums_path.is_file():
        return {
            "ok": False,
            "valid": False,
            "checked_count": 0,
            "mismatched": [],
            "missing": ["SHA256SUMS.txt"],
            "unexpected": [],
            "invalid_entries": [],
            "checksums_path": str(sums_path),
        }

    expected: dict[str, str] = {}
    invalid_entries: list[str] = []
    for line_no, raw_line in enumerate(sums_path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw_line.strip():
            continue
        parts = raw_line.split("  ", 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            invalid_entries.append(f"line_{line_no}")
            continue
        digest_hex, rel_str = parts
        posix = PurePosixPath(rel_str)
        if posix.is_absolute() or ".." in posix.parts or rel_str == "SHA256SUMS.txt" or rel_str in expected:
            invalid_entries.append(rel_str)
            continue
        expected[rel_str] = digest_hex

    actual_files: set[str] = set()
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for name in filenames:
            full = base / name
            rel = full.relative_to(root).as_posix()
            if rel != "SHA256SUMS.txt":
                actual_files.add(rel)

    missing = sorted(expected.keys() - actual_files)
    unexpected = sorted(actual_files - expected.keys())
    mismatched: list[str] = []
    checked = 0
    for rel in sorted(expected.keys() & actual_files):
        checked += 1
        if _sha256_file_bytes(root / Path(PurePosixPath(rel))) != expected[rel]:
            mismatched.append(rel)

    ok = not (missing or unexpected or mismatched or invalid_entries)
    return {
        "ok": ok,
        "valid": ok,
        "checked_count": checked,
        "mismatched": mismatched,
        "missing": missing,
        "unexpected": unexpected,
        "invalid_entries": invalid_entries,
        "checksums_path": str(sums_path),
    }


def _partition_input_records(
    records: Iterable[dict[str, Any] | CaseResult],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    study1_items: list[dict[str, Any]] = []
    study2_items: list[dict[str, Any]] = []
    for item in records:
        d = item.to_dict() if isinstance(item, CaseResult) else dict(item)
        extra = d.get("extra") if isinstance(d.get("extra"), Mapping) else {}
        exp = d.get("experiment")
        if exp == STUDY2_EXPERIMENT_ID:
            study2_items.append(d)
        elif exp == STUDY1_EXPERIMENT_ID:
            study1_items.append(d)
        elif isinstance(d.get("study2_cells"), list) or isinstance(d.get("cells"), list):
            study2_items.append(d)
        elif (
            isinstance(extra.get("study2_cell"), Mapping)
            or "format_kind" in d
            or "format_kind" in extra
            or "cohort" in d
            or "cohort" in extra
            or ("reasoning_effort" in d and "strategy" not in d and "arm" not in d)
        ):
            study2_items.append(d)
        else:
            study1_items.append(d)
    return study1_items, study2_items


def _collect_inline_oracle_strings(obj: Any, acc: set[str]) -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            norm = str(k).casefold().replace("-", "_")
            if norm in {"hidden_test_content", "private_oracle", "sealed_test_content"} and isinstance(v, str) and v.strip():
                acc.add(v.strip())
            else:
                _collect_inline_oracle_strings(v, acc)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_inline_oracle_strings(item, acc)


def build_sanitized_evidence_package(
    out_dir: Path | str = EXP7_PACKAGE_DIR,
    *,
    db_path: Path | str = EXP7_DB_PATH,
    records: Iterable[dict[str, Any] | CaseResult] | None = None,
    study2_records: Iterable[dict[str, Any] | CaseResult] | None = None,
    blinded_reviews: Mapping[str, Any] | Iterable[dict[str, Any]] | None = None,
    forbidden_strings: Iterable[str] | None = None,
    raise_on_violation: bool = False,
) -> dict[str, Any]:
    """Write a complete, sanitized, checksum-sealed local evidence package for Experiment 7."""
    pkg_dir = Path(out_dir)
    _assert_not_symlink_tree(pkg_dir)

    raw_all = list(records) if records is not None else _load_db_runs(Path(db_path))
    study1_raw, study2_raw = _partition_input_records(raw_all)
    if study2_records is not None:
        study2_raw.extend(r.to_dict() if isinstance(r, CaseResult) else dict(r) for r in study2_records)

    _, known_hidden_tests = _load_known_case_metadata()
    oracle_pool: set[str] = set(known_hidden_tests)
    if forbidden_strings is not None:
        oracle_pool.update(s for s in forbidden_strings if isinstance(s, str) and s.strip())
    _collect_inline_oracle_strings(study1_raw, oracle_pool)
    _collect_inline_oracle_strings(study2_raw, oracle_pool)

    sanitizer = _EvidenceSanitizer(oracle_pool)

    # Pre-sanitize raw records before computing tables/walkthroughs so derived fields are also clean.
    clean_study1_raw = [sanitizer.scrub_value(r, location=f"study1[{i}]") for i, r in enumerate(study1_raw)]
    clean_study2_raw = [sanitizer.scrub_value(r, location=f"study2[{i}]") for i, r in enumerate(study2_raw)]

    study1_analysis = sanitizer.scrub_value(analyze_study1_runs(clean_study1_raw), location="study1_analysis")
    study2_analysis = sanitizer.scrub_value(
        analyze_study2_runs(clean_study2_raw, blinded_reviews=blinded_reviews),
        location="study2_analysis",
    )

    pkg_dir.mkdir(parents=True, exist_ok=True)
    for subdir in ("prompts", "traces", "diffs"):
        target_sub = pkg_dir / subdir
        if target_sub.exists():
            _assert_not_symlink_tree(target_sub)
            shutil.rmtree(target_sub)
        target_sub.mkdir(parents=True, exist_ok=True)

    # Build Study 1 per-trial artifacts (`prompts/`, `traces/`, `diffs/`, and `trials.jsonl`).
    norm_trials = _normalize_study1_trials(clean_study1_raw)
    trial_lines: list[str] = []
    used_stems: Counter[str] = Counter()

    for idx, t in enumerate(norm_trials):
        stem_base = (
            f"{_safe_filename_part(t['run_id'])}__{_safe_filename_part(t['case_id'])}__"
            f"{_safe_filename_part(t['arm'])}__t{_safe_filename_part(t['pair_index'])}"
        )
        used_stems[stem_base] += 1
        stem = stem_base if used_stems[stem_base] == 1 else f"{stem_base}_{used_stems[stem_base]}"

        prompt_rel: str | None = None
        if t["arm"] in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE} or t.get("generated_prompt") or t.get("executor_user_input"):
            prompt_rel = f"prompts/{stem}.txt"
            sections: list[str] = [
                f"# run_id: {t['run_id']}",
                f"# case_id: {t['case_id']}",
                f"# arm: {t['arm']}",
                f"# profile: {t['execution_profile']}",
                f"# split: {t['split']}",
                f"# budget_mode: {t['budget_mode']}",
                f"# pair_index: {t['pair_index']}",
                f"# exact_byte_match: {t.get('exact_byte_match')}",
                "",
            ]
            if t.get("planner_input") is not None:
                sections.extend(
                    [
                        "=== PLANNER INPUT ===",
                        sanitizer.scrub_text(str(t["planner_input"]), location=f"{prompt_rel}:planner_input"),
                        "",
                    ]
                )
            if t.get("generated_prompt") is not None:
                sections.extend(
                    [
                        "=== GENERATED PROMPT (PLANNER VISIBLE OUTPUT) ===",
                        sanitizer.scrub_text(str(t["generated_prompt"]), location=f"{prompt_rel}:generated_prompt"),
                        "",
                    ]
                )
            delivered = t.get("executor_user_input")
            if delivered is not None:
                sections.extend(
                    [
                        "=== DELIVERED EXECUTOR INPUT ===",
                        sanitizer.scrub_text(str(delivered), location=f"{prompt_rel}:executor_input"),
                        "",
                    ]
                )
            else:
                # No executor ran (unavailable cell, planner timeout, rejected plan): never present the task as delivered.
                reason = t.get("missing_reason") or t.get("failure_stage") or "no_executor_run"
                sections.extend(["=== DELIVERED EXECUTOR INPUT ===", f"(none delivered: {reason})", ""])
                if t.get("original_task") is not None:
                    sections.extend(
                        [
                            "=== ORIGINAL TASK (NOT DELIVERED) ===",
                            sanitizer.scrub_text(str(t["original_task"]), location=f"{prompt_rel}:original_task"),
                            "",
                        ]
                    )
            _write_utf8_lf(pkg_dir / Path(PurePosixPath(prompt_rel)), "\n".join(sections))

        trace_rel = f"traces/{stem}.json"
        raw_row = t["raw"]
        trace_payload = sanitizer.scrub_value(
            {
                "run_id": t["run_id"],
                "case_id": t["case_id"],
                "arm": t["arm"],
                "execution_profile": t["execution_profile"],
                "split": t["split"],
                "budget_mode": t["budget_mode"],
                "trial": t["trial"],
                "seed": t["seed"],
                "task_success": t["task_success"],
                "failure_stage": t["failure_stage"],
                "missing_reason": t["missing_reason"],
                "handoff_audit": t["handoff_audit"],
                "prompt_diagnostics": t["prompt_diagnostics"],
                "model_metrics": raw_row.get("model_metrics") or {},
                "orchestration_metrics": raw_row.get("orchestration_metrics") or {},
                "hardware_telemetry": raw_row.get("hardware_telemetry") or {},
                "failure_attribution": raw_row.get("failure_attribution") or {},
                "events": raw_row.get("events") or [],
                "validation": raw_row.get("validation") or {},
            },
            location=trace_rel,
        )
        _write_utf8_lf(pkg_dir / Path(PurePosixPath(trace_rel)), json.dumps(trace_payload, ensure_ascii=False, indent=2) + "\n")

        diff_rel = f"diffs/{stem}.diff"
        diff_text = sanitizer.scrub_text(_extract_final_diff_text(raw_row), location=diff_rel)
        _write_utf8_lf(pkg_dir / Path(PurePosixPath(diff_rel)), diff_text if diff_text.endswith("\n") or not diff_text else f"{diff_text}\n")

        trial_record = sanitizer.scrub_value(
            {
                "run_id": t["run_id"],
                "execution_profile": t["execution_profile"],
                "split": t["split"],
                "budget_mode": t["budget_mode"],
                "case_id": t["case_id"],
                "category": t["category"],
                "arm": t["arm"],
                "trial": t["trial"],
                "seed": t["seed"],
                "seed_control": t["seed_control"],
                "attempted": t["attempted"],
                "task_success": t["task_success"],
                "failure_stage": t["failure_stage"],
                "missing_reason": t["missing_reason"],
                "planner_time_s": t["planner_time_s"],
                "worker_time_s": t["worker_time_s"],
                "total_wall_time_s": t["total_wall_time_s"],
                "planner_tokens": t["planner_tokens"],
                "worker_tokens": t["worker_tokens"],
                "total_tokens": t["total_tokens"],
                "cost_usd": t["cost_usd"],
                "subagents_spawned": t["subagents_spawned"],
                "delegated": t["delegated"],
                "handoffs": t["handoffs"],
                "revisions": t["revisions"],
                "automated_repairs": t["automated_repairs"],
                "help_requests": t["help_requests"],
                "human_interventions": t["human_interventions"],
                "exact_byte_match": t["exact_byte_match"],
                "lost_requirements_count": t["lost_requirements_count"],
                "invented_constraints_count": t["invented_constraints_count"],
                "missing_verification_steps": t["missing_verification_steps"],
                "prompt_path": prompt_rel,
                "trace_path": trace_rel,
                "diff_path": diff_rel,
            },
            location=f"trials.jsonl[{idx}]",
        )
        trial_lines.append(canonical_json(trial_record))

    _write_utf8_lf(pkg_dir / "trials.jsonl", ("\n".join(trial_lines) + "\n") if trial_lines else "")

    # Write `study2_cells.jsonl` verifying `thinking_content` is strictly None/absent.
    blinded_lookup = _index_blinded_reviews(blinded_reviews)
    norm_s2_cells, _ = _normalize_study2_cells(clean_study2_raw, blinded_lookup=blinded_lookup)
    s2_lines: list[str] = []
    for idx, cell in enumerate(norm_s2_cells):
        raw_c = dict(cell["raw"])
        raw_c.pop("raw", None)
        s2_entry = sanitizer.scrub_value(
            {
                "run_id": cell["run_id"],
                "cell_id": cell["cell_id"],
                "blinded_id": cell["blinded_id"],
                "case_id": cell["case_id"],
                "cohort": cell["cohort"],
                "reasoning_effort": cell["reasoning_effort"],
                "max_tokens": cell["max_tokens"],
                "format_kind": cell["format_kind"],
                "timeout_seconds": cell["timeout_seconds"],
                "has_visible_answer": cell["has_visible_answer"],
                "ttfa_visible_ms": cell["ttfa_visible_ms"],
                "completion_ms": cell["completion_ms"],
                "input_tokens": cell["input_tokens"],
                "output_tokens": cell["output_tokens"],
                "stop_reason": cell["stop_reason"],
                "cap_silently_clipped": cell["cap_silently_clipped"],
                "json_syntax_valid": cell["json_syntax_valid"],
                "json_admitted": cell["json_admitted"],
                "rubric_score": cell["rubric_score"],
                "deterministic_useful": cell["deterministic_useful"],
                "execution_could_begin": cell["execution_could_begin"],
                "blinded_reviewer_useful": cell["blinded_reviewer_useful"],
                "visible_output": raw_c.get("visible_output") or raw_c.get("visible_output_text") or raw_c.get("content") or "",
                "thinking_content": None,
            },
            location=f"study2_cells.jsonl[{idx}]",
            keep_null_thinking=True,
        )
        s2_entry["thinking_content"] = None
        s2_lines.append(canonical_json(s2_entry))

    _write_utf8_lf(pkg_dir / "study2_cells.jsonl", ("\n".join(s2_lines) + "\n") if s2_lines else "")

    # Write flat `summary.csv` per `(execution_profile, split, budget_mode, arm)`.
    csv_columns = [
        "execution_profile",
        "split",
        "budget_mode",
        "arm",
        "planned",
        "attempted",
        "evaluable",
        "passed",
        "failed",
        "unavailable",
        "unrun",
        "planned_yield_rate",
        "evaluable_pass_rate",
        *FAILURE_STAGE_TAXONOMY,
        "planner_time_s",
        "worker_time_s",
        "total_wall_time_s",
        "median_wall_time_s",
        "p95_wall_time_s",
        "planner_tokens",
        "worker_tokens",
        "total_tokens",
        "cost_usd",
        "successful_tasks_per_hour",
        "mean_subagents_spawned",
        "delegation_rate",
        "total_handoffs",
        "total_revisions",
        "total_automated_repairs",
        "total_help_requests",
        "human_interventions",
        "exact_handoff_match_rate",
        "mean_lost_requirements",
        "mean_invented_constraints",
        "missing_verification_rate",
    ]
    csv_buf = StringIO()
    writer = csv.DictWriter(csv_buf, fieldnames=csv_columns, lineterminator="\n")
    writer.writeheader()
    for stratum in study1_analysis["strata"]:
        for arm, arm_stats in stratum["arms"].items():
            row_out = {
                "execution_profile": stratum["execution_profile"],
                "split": stratum["split"],
                "budget_mode": stratum["budget_mode"],
                "arm": arm,
            }
            for col in csv_columns[4:]:
                val = arm_stats.get(col)
                row_out[col] = "" if val is None else sanitizer.scrub_value(val, location=f"summary.csv:{arm}.{col}")
            writer.writerow(row_out)
    _write_utf8_lf(pkg_dir / "summary.csv", csv_buf.getvalue())

    # Write `analysis_summary.json` and `run_index.json`.
    analysis_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "study1": study1_analysis,
        "study2": study2_analysis,
    }
    _write_utf8_lf(pkg_dir / "analysis_summary.json", json.dumps(analysis_summary, ensure_ascii=False, indent=2) + "\n")

    run_inventory: list[dict[str, Any]] = []
    for raw_item in (*clean_study1_raw, *clean_study2_raw):
        if isinstance(raw_item, Mapping) and ("run_id" in raw_item or "cases" in raw_item or "cells" in raw_item):
            cfg = raw_item.get("config") if isinstance(raw_item.get("config"), Mapping) else {}
            run_inventory.append(
                {
                    "run_id": raw_item.get("run_id"),
                    "experiment": raw_item.get("experiment") or STUDY1_EXPERIMENT_ID,
                    "created_at": raw_item.get("created_at"),
                    "status": raw_item.get("status") or "completed",
                    "execution_profile": cfg.get("execution_profile") or cfg.get("profile"),
                    "model": cfg.get("model") or raw_item.get("model"),
                    "split": cfg.get("split"),
                    "budget_mode": cfg.get("budget_mode"),
                    "case_count": len(raw_item.get("cases") or raw_item.get("cells") or []),
                }
            )

    run_index = {
        "package_version": "1.0",
        "generated_at": analysis_summary["generated_at"],
        "db_path": str(db_path),
        "runs": run_inventory,
        "counts": {
            "study1_trials": len(norm_trials),
            "study1_strata": len(study1_analysis["strata"]),
            "study2_cells": len(norm_s2_cells),
            "study2_matrix_groups": len(study2_analysis["cells"]),
            "sanitization_violations_caught": len(sanitizer.violations),
        },
        "sanitization_violations": list(sanitizer.violations),
        "study1_verdicts": {
            s["stratum_id"]: s["verdict"] for s in study1_analysis["strata"]
        },
    }
    _write_utf8_lf(pkg_dir / "run_index.json", json.dumps(run_index, ensure_ascii=False, indent=2) + "\n")

    # Post-write leak verification across every packaged file before sealing checksums.
    all_rel_files: list[str] = []
    post_write_leaks: list[dict[str, Any]] = []
    for dirpath, _, filenames in os.walk(pkg_dir, followlinks=False):
        base = Path(dirpath)
        for name in filenames:
            rel = (base / name).relative_to(pkg_dir).as_posix()
            if rel == "SHA256SUMS.txt":
                continue
            all_rel_files.append(rel)
            post_write_leaks.extend(sanitizer.verify_clean_file(base / name, rel))

    if post_write_leaks:
        raise SanitizationViolationError(
            "Unredacted secret, hidden test content, or thinking_content detected in packaged output.",
            [*sanitizer.violations, *post_write_leaks],
        )

    if raise_on_violation and sanitizer.violations:
        raise SanitizationViolationError(
            f"Sanitization caught {len(sanitizer.violations)} leak(s) in raw records under strict mode.",
            list(sanitizer.violations),
        )

    # Write sorted `SHA256SUMS.txt`.
    sums_lines = [
        f"{_sha256_file_bytes(pkg_dir / Path(PurePosixPath(rel)))}  {rel}"
        for rel in sorted(all_rel_files)
    ]
    _write_utf8_lf(pkg_dir / "SHA256SUMS.txt", ("\n".join(sums_lines) + "\n") if sums_lines else "")

    verification = verify_package_checksums(pkg_dir)
    return {
        "out_dir": str(pkg_dir),
        "files_written": [*sorted(all_rel_files), "SHA256SUMS.txt"],
        "study1_trials_count": len(norm_trials),
        "study2_cells_count": len(norm_s2_cells),
        "sanitization_violations": list(sanitizer.violations),
        "checksum_verification": verification,
        "study1_analysis": study1_analysis,
        "study2_analysis": study2_analysis,
    }


__all__ = [
    "BOOTSTRAP_RESAMPLES",
    "BOOTSTRAP_SEED",
    "STUDY1_CONTRAST_SPECS",
    "SanitizationViolationError",
    "analyze_study1_runs",
    "analyze_study2_runs",
    "build_sanitized_evidence_package",
    "classify_workflow_verdict",
    "compute_paired_contrast",
    "extract_case_walkthroughs",
    "normalize_arm_id",
    "summarize_study1_arm",
    "verify_package_checksums",
]
