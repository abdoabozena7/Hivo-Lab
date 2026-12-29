"""Experiment 7 — Study 2: Reasoning Effort, Output Format, Generation Cap & Timeout Diagnostics.

Diagnoses why `gpt-oss:20b` `think="high"` produced `0` usable `OrganizationSpec` plans in
Experiment 6 (`68e98a1ec45c`, `27c6b7540b0c`, `fe714ea29dbf`) without collecting or storing
private chain-of-thought text, and separates generation-cap truncation, local call timeouts,
context-window clipping, and strict JSON schema gating from natural-language planning quality.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from http.client import HTTPException
from importlib import import_module
import inspect
import json
import math
from pathlib import Path
import random
import re
import socket
import sqlite3
from statistics import median
import time
from typing import Any
from urllib import error as urlerror
import uuid

from core.metrics import (
    DB_PATH,
    CaseResult,
    capture_resources,
    export_run_json,
    load_case_checkpoints,
    make_run_record,
    save_case_checkpoint,
    save_run,
)
from core.models import (
    DEFAULT_OLLAMA_URL,
    ModelConfig,
    ModelResponse,
    _before_deadline,
    _build_ollama_request,
    _duration_ms,
    _json_or_text,
    _open_post,
    _reported_int,
    _reported_text,
    _stream_frames,
    _tokens_per_second,
)
from core.observability import ResourceMonitor, classify_failure, query_ollama_ps, redact_secrets
from core.runner import EventRecorder, RunCancelled
from core.runtime import RuntimeRequestError, SEQUENTIAL_COORDINATOR
from experiments.organization_design import engine as exp6_engine
from experiments.organization_design import experiment as exp6_experiment
from experiments.organization_design.cases import (
    CODING_ORG_CASES,
    PLANNING_EXECUTION_BUDGET,
    PLANNING_WORKER,
    FinalOnlyToolCall,
    decode_final_object,
)
from experiments.organization_design.engine import (
    FINAL_ONLY_INSTRUCTION,
    render_sources,
    reserve_input_tokens,
)
from experiments.organization_design.experiment import _EXECUTION_PATTERNS, _ORG_TEMPLATE
from experiments.organization_design.schema import ORGANIZATION_TOOLS, validate_organization
from experiments.qualification.cases import WorkspaceCase, canonical_json, sha256

from .types import (
    EXP7_DB_PATH,
    EXP7_RUNS_DIR,
    STUDY2_EXPERIMENT_ID,
    AdaptiveTaskSpec,
    PlanRubricScore,
    format_planner_c_input,
)

COHORT_CONTROL_EXP6_REPLAY = "control_exp6_replay"
COHORT_DEADLINE_CONTRAST_1536 = "deadline_contrast_1536"
COHORT_FACTORIAL_SWEEP = "factorial_sweep"
STUDY2_COHORTS: tuple[str, ...] = (
    COHORT_CONTROL_EXP6_REPLAY,
    COHORT_DEADLINE_CONTRAST_1536,
    COHORT_FACTORIAL_SWEEP,
)

EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high")
GENERATION_CAPS: tuple[int, ...] = (1536, 4096, 8192)
FORMAT_NATURAL_LANGUAGE = "natural_language"
FORMAT_STRICT_JSON = "strict_json"
FORMAT_KINDS: tuple[str, ...] = (FORMAT_NATURAL_LANGUAGE, FORMAT_STRICT_JSON)

EXP6_NUM_CTX = 8192
STUDY2_NUM_CTX = 16384
STUDY2_MAX_GENERATION_CAP = 8192
EXP6_PLANNING_TIMEOUT_SECONDS = 150.0
DEFAULT_GENEROUS_TIMEOUT_SECONDS = 600.0
MIN_GENEROUS_TIMEOUT_SECONDS = 600.0
MAX_GENEROUS_TIMEOUT_SECONDS = 900.0
CALIBRATION_TEMPLATE_OVERHEAD_TOKENS = 512
CALIBRATION_MAX_PROMPT_FLOOR_TOKENS = 3000

DEFAULT_STUDY2_MODEL = "gpt-oss:20b"
DEFAULT_STUDY2_EXTRA_OPTIONS: dict[str, Any] = {"num_gpu": 10, "use_mmap": True}
DEFAULT_CORE_CASE_IDS: tuple[str, ...] = ("AP-D01", "AP-D03")
DEFAULT_REPLAY_CASE_IDS: tuple[str, ...] = ("OD-D01", "OD-D02")

DIAGNOSTIC_SOURCE_DELIMITER_START = "--- PUBLIC WORKSPACE FILES (verbatim, matched to strict_json) ---"
DIAGNOSTIC_SOURCE_DELIMITER_END = "--- END PUBLIC WORKSPACE FILES ---"

RUBRIC_CRITERIA: tuple[str, ...] = (
    "requirement_preservation",
    "appropriate_delegation",
    "dependencies",
    "integration",
    "verification",
    "recovery",
)

EXP6_REPORT_REFERENCE: dict[str, Any] = {
    "source": "EXP6_INDEPENDENT_AUDIT_REPORT.md & ORGANIZATION_DESIGN_REPORT.md (seed=42)",
    "68e98a1ec45c": {
        "experiment": "organization_design",
        "strategies": ["dynamic_org_high", "adaptive_org"],
        "total_cells": 24,
        "length_stop_count": 13,
        "planning_timeout_count": 11,
        "dynamic_org_high": {"cells": 12, "length_stop_count": 5, "planning_timeout_count": 7},
        "adaptive_org": {"cells": 12, "length_stop_count": 8, "planning_timeout_count": 4},
        "admitted_organization_count": 0,
        "worker_call_count": 0,
        "requested_max_tokens": [1536],
        "requested_timeout_seconds": [150.0],
        "requested_num_ctx": [8192],
    },
    "27c6b7540b0c": {
        "experiment": "organization_design",
        "strategies": ["dynamic_org_high"],
        "budget_mode": "practical",
        "whole_task_online_seconds": 600,
        "total_cells": 6,
        "length_stop_count": 6,
        "planning_timeout_count": 0,
        "admitted_organization_count": 0,
        "worker_call_count": 0,
        "requested_max_tokens": [1536],
        "requested_timeout_seconds": [150.0],
        "requested_num_ctx": [8192],
    },
    "fe714ea29dbf": {
        "experiment": "planning_qualification",
        "high_strategies": ["matched_budget_high", "extended_budget_high"],
        "high_effort_cells": 32,
        "matched_high_cells": 16,
        "extended_high_cells": 16,
        "length_stop_count": 32,
        "matched_max_tokens_range": [158, 315],
        "extended_max_tokens": 2048,
        "requested_num_ctx": [8192],
    },
}


# ---------------------------------------------------------------------------
# 1. Experiment 6 Trace & Code-Mechanism Verification
# ---------------------------------------------------------------------------


def _connect_sqlite_readonly(db_path: Path) -> tuple[sqlite3.Connection, str]:
    resolved = db_path.resolve()
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only=ON")
    return conn, uri


def _extract_request_configs(case_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for event in case_payload.get("events") or []:
        if not isinstance(event, Mapping) or event.get("kind") != "model_request":
            continue
        data = event.get("data")
        if isinstance(data, Mapping) and isinstance(data.get("config"), Mapping):
            configs.append(dict(data["config"]))
    return configs


def _extract_calls(case_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    metrics = case_payload.get("model_metrics")
    if isinstance(metrics, Mapping) and isinstance(metrics.get("calls"), list):
        return [dict(c) for c in metrics["calls"] if isinstance(c, Mapping)]
    calls: list[dict[str, Any]] = []
    for event in case_payload.get("events") or []:
        if isinstance(event, Mapping) and event.get("kind") == "model_response":
            data = event.get("data")
            if isinstance(data, Mapping):
                calls.append(dict(data))
    return calls


def _summarize_org_high_cells(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    length_stops = 0
    planning_timeouts = 0
    admitted = 0
    visible_nonempty = 0
    worker_calls = 0
    max_tokens_vals: list[int] = []
    timeout_vals: list[float] = []
    num_ctx_vals: list[int] = []

    for cell in cases:
        extra = cell.get("extra") if isinstance(cell.get("extra"), Mapping) else {}
        trace = extra.get("organization_trace") if isinstance(extra.get("organization_trace"), Mapping) else {}
        if trace.get("initial_organization") is not None:
            admitted += 1
        for cfg in _extract_request_configs(cell):
            if type(cfg.get("max_tokens")) is int:
                max_tokens_vals.append(cfg["max_tokens"])
            if isinstance(cfg.get("timeout_seconds"), (int, float)):
                timeout_vals.append(round(float(cfg["timeout_seconds"]), 4))
            if type(cfg.get("num_ctx")) is int:
                num_ctx_vals.append(cfg["num_ctx"])
        for call in _extract_calls(cell):
            org_role = call.get("organization_role") or call.get("role")
            if org_role not in {"designer", "planner", "orchestrator"}:
                worker_calls += 1
            if call.get("stop_reason") == "length":
                length_stops += 1
            if call.get("error_code") == "planning_timeout":
                planning_timeouts += 1
            if isinstance(call.get("content"), str) and call["content"].strip():
                visible_nonempty += 1

    return {
        "total_cells": len(cases),
        "length_stop_count": length_stops,
        "cap_stop_count": length_stops,
        "planning_timeout_count": planning_timeouts,
        "admitted_organization_count": admitted,
        "visible_content_nonempty_count": visible_nonempty,
        "worker_call_count": worker_calls,
        "requested_max_tokens": sorted(set(max_tokens_vals)),
        "requested_max_tokens_all": max_tokens_vals,
        "requested_timeout_seconds": sorted(set(timeout_vals)),
        "requested_timeout_seconds_all": timeout_vals,
        "requested_num_ctx": sorted(set(num_ctx_vals)),
    }


def verify_exp6_high_effort_traces(db_path: Path = DB_PATH) -> dict[str, Any]:
    """Verify Experiment 6 `gpt-oss:20b` high-effort failure modes from read-only SQLite + source."""
    designer_cap = int(exp6_engine.DESIGNER_TOKEN_CAP)
    planning_timeout = float(exp6_engine.PLANNING_CALL_TIMEOUT_SECONDS)
    planning_headroom = float(exp6_engine.PLANNING_TIMEOUT_HEADROOM_SECONDS)
    worker_cap = int(exp6_engine.WORKER_TOKEN_CAP)
    gpt_context = int(exp6_experiment.GPT_CONTEXT)

    source_constants = {
        "designer_token_cap": designer_cap,
        "planning_call_timeout_seconds": planning_timeout,
        "planning_timeout_headroom_seconds": planning_headroom,
        "worker_token_cap": worker_cap,
        "gpt_context": gpt_context,
        "mechanisms_confirmed": (
            designer_cap == 1536 and planning_timeout == 150.0 and gpt_context == 8192
        ),
        "code_mechanisms": {
            "designer_cap_clamp": "OrganizationExecutor.request_final clamps `cap = min(cap, DESIGNER_TOKEN_CAP)` when `execution_planning` is True.",
            "planning_timeout_clamp": "OrganizationExecutor._request clamps `timeout = min(seconds, PLANNING_CALL_TIMEOUT_SECONDS)` when `limit_planning_time` is True.",
            "gpt_context_pin": "OrganizationExecutor._config pins `num_ctx = 8192` (`GPT_CONTEXT`) for `gpt-oss:20b`.",
        },
    }

    target_path = Path(db_path)
    if not target_path.is_file():
        return {
            "db_present": False,
            "db_path": str(target_path),
            "read_only_enforced": True,
            "verified_against_live_db": False,
            "all_runs_verified": False,
            "source_constants": source_constants,
            "report_reference": deepcopy(EXP6_REPORT_REFERENCE),
            "live_db_observations": None,
        }

    conn, uri = _connect_sqlite_readonly(target_path)
    try:
        query_only_row = conn.execute("PRAGMA query_only").fetchone()
        query_only_on = bool(query_only_row and query_only_row[0] == 1)

        def _fetch_payload(run_id: str) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT payload_json FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            return json.loads(row[0]) if row else None

        payload_68 = _fetch_payload("68e98a1ec45c")
        payload_27 = _fetch_payload("27c6b7540b0c")
        payload_fe = _fetch_payload("fe714ea29dbf")
    finally:
        conn.close()

    obs_68: dict[str, Any] = {"present": payload_68 is not None}
    if payload_68 is not None:
        cases_68 = [c for c in payload_68.get("cases", []) if isinstance(c, Mapping)]
        dyn_cases = [c for c in cases_68 if c.get("strategy") == "dynamic_org_high"]
        adp_cases = [c for c in cases_68 if c.get("strategy") == "adaptive_org"]
        overall_68 = _summarize_org_high_cells(cases_68)
        by_strategy_68 = {
            "dynamic_org_high": _summarize_org_high_cells(dyn_cases),
            "adaptive_org": _summarize_org_high_cells(adp_cases),
        }
        obs_68.update(
            **overall_68,
            by_strategy=by_strategy_68,
            matches_expected=(
                overall_68["total_cells"] == 24
                and overall_68["length_stop_count"] == 13
                and overall_68["planning_timeout_count"] == 11
                and overall_68["admitted_organization_count"] == 0
                and overall_68["visible_content_nonempty_count"] == 0
                and overall_68["worker_call_count"] == 0
                and all(tok <= designer_cap for tok in overall_68["requested_max_tokens_all"])
                and bool(overall_68["requested_max_tokens_all"])
            ),
        )

    obs_27: dict[str, Any] = {"present": payload_27 is not None}
    if payload_27 is not None:
        cases_27 = [c for c in payload_27.get("cases", []) if isinstance(c, Mapping)]
        overall_27 = _summarize_org_high_cells(cases_27)
        online_budgets: list[int | float] = []
        token_budgets: list[Any] = []
        for cell in cases_27:
            extra = cell.get("extra") if isinstance(cell.get("extra"), Mapping) else {}
            budget = extra.get("budget") if isinstance(extra.get("budget"), Mapping) else {}
            if isinstance(budget.get("seconds"), (int, float)):
                reserve = budget.get("verification_reserve_seconds", 0) or 0
                online_budgets.append(budget["seconds"] - reserve)
            token_budgets.append(budget.get("tokens"))
        all_le_cap = bool(overall_27["requested_max_tokens_all"]) and all(
            tok <= designer_cap for tok in overall_27["requested_max_tokens_all"]
        )
        all_eq_timeout = bool(overall_27["requested_timeout_seconds_all"]) and all(
            math.isclose(t, planning_timeout, abs_tol=0.05)
            for t in overall_27["requested_timeout_seconds_all"]
        )
        obs_27.update(
            **overall_27,
            whole_task_online_seconds=sorted(set(online_budgets)),
            whole_task_token_caps=token_budgets,
            all_max_tokens_le_designer_cap=all_le_cap,
            all_timeout_eq_planning_timeout=all_eq_timeout,
            matches_expected=(
                overall_27["total_cells"] == 6
                and overall_27["length_stop_count"] == 6
                and overall_27["planning_timeout_count"] == 0
                and overall_27["admitted_organization_count"] == 0
                and overall_27["worker_call_count"] == 0
                and all_le_cap
                and all_eq_timeout
            ),
        )

    obs_fe: dict[str, Any] = {"present": payload_fe is not None}
    if payload_fe is not None:
        all_fe_cases = [c for c in payload_fe.get("cases", []) if isinstance(c, Mapping)]
        matched_high = [c for c in all_fe_cases if c.get("strategy") == "matched_budget_high"]
        extended_high = [c for c in all_fe_cases if c.get("strategy") == "extended_budget_high"]
        high_cases = [*matched_high, *extended_high]

        def _summarize_pq_high(cells: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
            cap_stops = 0
            syntax_ok = 0
            admitted_ok = 0
            max_toks: list[int] = []
            ctxs: list[int] = []
            timeouts: list[float] = []
            for cell in cells:
                if cell.get("syntax_valid") is True:
                    syntax_ok += 1
                if cell.get("tool_execution_ok") is True:
                    admitted_ok += 1
                for cfg in _extract_request_configs(cell):
                    if type(cfg.get("max_tokens")) is int:
                        max_toks.append(cfg["max_tokens"])
                    if type(cfg.get("num_ctx")) is int:
                        ctxs.append(cfg["num_ctx"])
                    if isinstance(cfg.get("timeout_seconds"), (int, float)):
                        timeouts.append(round(float(cfg["timeout_seconds"]), 2))
                for call in _extract_calls(cell):
                    if call.get("stop_reason") == "length":
                        cap_stops += 1
            return {
                "cells": len(cells),
                "length_stop_count": cap_stops,
                "syntax_valid_count": syntax_ok,
                "admitted_organization_count": admitted_ok,
                "max_tokens_min": min(max_toks) if max_toks else None,
                "max_tokens_max": max(max_toks) if max_toks else None,
                "requested_max_tokens": sorted(set(max_toks)),
                "requested_num_ctx": sorted(set(ctxs)),
                "requested_timeout_seconds": sorted(set(timeouts)),
            }

        m_summary = _summarize_pq_high(matched_high)
        e_summary = _summarize_pq_high(extended_high)
        all_high_summary = _summarize_pq_high(high_cases)
        obs_fe.update(
            total_run_cells=len(all_fe_cases),
            high_effort_cells=len(high_cases),
            matched_high_cells=len(matched_high),
            extended_high_cells=len(extended_high),
            length_stop_count=all_high_summary["length_stop_count"],
            cap_stop_count=all_high_summary["length_stop_count"],
            syntax_valid_count=all_high_summary["syntax_valid_count"],
            admitted_organization_count=all_high_summary["admitted_organization_count"],
            requested_num_ctx=all_high_summary["requested_num_ctx"],
            matched_high=m_summary,
            extended_high=e_summary,
            matches_expected=(
                len(high_cases) == 32
                and len(matched_high) == 16
                and len(extended_high) == 16
                and all_high_summary["length_stop_count"] == 32
                and all_high_summary["syntax_valid_count"] == 0
                and all_high_summary["admitted_organization_count"] == 0
                and m_summary["max_tokens_min"] == 158
                and m_summary["max_tokens_max"] == 315
                and e_summary["requested_max_tokens"] == [2048]
                and all_high_summary["requested_num_ctx"] == [8192]
            ),
        )

    live_observations = {
        "read_only_uri": uri,
        "query_only_pragma": query_only_on,
        "68e98a1ec45c": obs_68,
        "27c6b7540b0c": obs_27,
        "fe714ea29dbf": obs_fe,
    }
    all_verified = bool(
        query_only_on
        and source_constants["mechanisms_confirmed"]
        and obs_68.get("matches_expected") is True
        and obs_27.get("matches_expected") is True
        and obs_fe.get("matches_expected") is True
    )
    return {
        "db_present": True,
        "db_path": str(target_path),
        "read_only_enforced": query_only_on,
        "verified_against_live_db": True,
        "all_runs_verified": all_verified,
        "source_constants": source_constants,
        "report_reference": deepcopy(EXP6_REPORT_REFERENCE),
        "live_db_observations": live_observations,
    }


# ---------------------------------------------------------------------------
# 2. Streaming CoT-Safe Diagnostic Caller (`call_diagnostic_streaming`)
# ---------------------------------------------------------------------------


def _compute_cap_silently_clipped(
    *,
    requested_max_tokens: int,
    effective_options: Mapping[str, Any],
    input_tokens: int | None,
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    num_predict = effective_options.get("num_predict")
    num_ctx = effective_options.get("num_ctx")
    if type(num_predict) is int and num_predict < requested_max_tokens:
        reasons.append(f"num_predict({num_predict}) < requested_max_tokens({requested_max_tokens})")
    if (
        input_tokens is not None
        and type(num_ctx) is int
        and input_tokens + requested_max_tokens > num_ctx
    ):
        reasons.append(
            f"input_tokens({input_tokens}) + requested_max_tokens({requested_max_tokens}) > num_ctx({num_ctx})"
        )
    return bool(reasons), reasons


def _invoke_stream_fn(
    stream_fn: Callable[..., Any],
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    deadline: float,
) -> tuple[int, Iterable[Any]]:
    sig = inspect.signature(stream_fn)
    params = list(sig.parameters.values())
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if has_varargs or len(positional) >= 4:
        raw = stream_fn(url, payload, headers, deadline)
    elif len(positional) == 3:
        raw = stream_fn(url, payload, headers)
    elif len(positional) == 2:
        raw = stream_fn(payload, deadline)
    elif len(positional) == 1:
        raw = stream_fn(payload)
    else:
        raw = stream_fn()

    if (
        isinstance(raw, tuple)
        and len(raw) == 2
        and type(raw[0]) is int
        and not isinstance(raw[1], (bytes, str, Mapping))
    ):
        return raw[0], raw[1]
    return 200, raw


def _iter_normalized_frames(chunks: Iterable[Any], *, deadline: float, clock: Callable[[], float]) -> Iterable[Any]:
    for item in chunks:
        if clock() >= deadline:
            raise TimeoutError("Whole-call deadline exceeded")
        if isinstance(item, Mapping):
            yield dict(item)
            continue
        if isinstance(item, bytes):
            text = item.decode("utf-8", errors="replace")
        elif isinstance(item, str):
            text = item
        else:
            yield item
            continue
        for line in text.splitlines():
            if clock() >= deadline:
                raise TimeoutError("Whole-call deadline exceeded")
            stripped = line.strip()
            if stripped:
                yield _json_or_text(stripped)


def _explicit_reasoning_tokens(metadata: Mapping[str, Any]) -> int | None:
    """Return explicit integer reasoning_tokens ONLY if provided by the provider; never estimate."""
    direct = metadata.get("reasoning_tokens")
    if type(direct) is int and direct >= 0:
        return direct
    usage = metadata.get("usage")
    if isinstance(usage, Mapping):
        if type(usage.get("reasoning_tokens")) is int and usage["reasoning_tokens"] >= 0:
            return usage["reasoning_tokens"]
        details = usage.get("completion_tokens_details")
        if isinstance(details, Mapping) and type(details.get("reasoning_tokens")) is int and details["reasoning_tokens"] >= 0:
            return details["reasoning_tokens"]
    return None


def call_diagnostic_streaming(
    config: ModelConfig,
    messages: list[dict[str, Any]],
    *,
    stream_fn: Callable[..., Any] | None = None,
    model_fn: Callable[..., Any] | None = None,
    collect_resources: bool = False,
    evict_competing_models: bool = True,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    """Stream an Ollama `/api/chat` call under `SEQUENTIAL_COORDINATOR` without storing CoT text."""
    clean_messages = [
        {k: v for k, v in msg.items() if k not in {"thinking", "reasoning", "reasoning_content"}}
        for msg in messages
    ]
    requested_settings = {
        "model": config.model,
        "reasoning_effort": config.reasoning_effort,
        "max_tokens": config.max_tokens,
        "num_ctx": config.num_ctx,
        "timeout_seconds": config.timeout_seconds,
        "temperature": config.temperature,
        "seed": config.seed,
        "extra_options": deepcopy(config.extra_options) if config.extra_options is not None else None,
    }

    effective_cfg = replace(config, stream=True)
    if effective_cfg.provider != "ollama":
        return {
            "ok": False,
            "provider": effective_cfg.provider,
            "model": effective_cfg.model,
            "requested_settings": requested_settings,
            "effective_provider_request": {
                "model": effective_cfg.model,
                "think": effective_cfg.reasoning_effort,
                "stream": True,
                "options": {},
                "cap_silently_clipped": False,
                "clip_reasons": [],
            },
            "cap_silently_clipped": False,
            "first_activity_ms": None,
            "time_to_first_visible_answer_ms": None,
            "completion_time_ms": 0.0,
            "thinking_content_collected": False,
            "saw_thinking_activity": False,
            "reasoning_tokens": None,
            "input_tokens": None,
            "output_tokens": None,
            "visible_output_text": "",
            "visible_output_chars": 0,
            "visible_output_bytes": 0,
            "stop_reason": None,
            "error": f"Unsupported provider for Study 2 diagnostic streaming: {effective_cfg.provider!r}",
            "error_type": "config_error",
            "http_status": None,
            "timed_out": False,
            "load_duration_ms": None,
            "prompt_eval_duration_ms": None,
            "eval_duration_ms": None,
            "provider_total_duration_ms": None,
            "prompt_tps": None,
            "eval_tps": None,
            "peak_vram_mib": None,
            "peak_system_ram_mb": None,
            "resident_models": None,
            "hardware_telemetry": None,
        }

    url, wire_payload, headers = _build_ollama_request(effective_cfg, clean_messages)
    effective_options = deepcopy(wire_payload.get("options") or {})

    lock = SEQUENTIAL_COORDINATOR._lock
    lock_timeout = max(0.01, float(effective_cfg.timeout_seconds))
    if not lock.acquire(timeout=lock_timeout):
        clipped, clip_reasons = _compute_cap_silently_clipped(
            requested_max_tokens=config.max_tokens,
            effective_options=effective_options,
            input_tokens=None,
        )
        return {
            "ok": False,
            "provider": effective_cfg.provider,
            "model": effective_cfg.model,
            "requested_settings": requested_settings,
            "effective_provider_request": {
                "url": url,
                "model": wire_payload.get("model"),
                "think": wire_payload.get("think"),
                "stream": wire_payload.get("stream"),
                "options": effective_options,
                "message_count": len(clean_messages),
                "messages_sha256": sha256(canonical_json(clean_messages)),
                "cap_silently_clipped": clipped,
                "clip_reasons": clip_reasons,
            },
            "cap_silently_clipped": clipped,
            "first_activity_ms": None,
            "time_to_first_visible_answer_ms": None,
            "completion_time_ms": 0.0,
            "thinking_content_collected": False,
            "saw_thinking_activity": False,
            "reasoning_tokens": None,
            "input_tokens": None,
            "output_tokens": None,
            "visible_output_text": "",
            "visible_output_chars": 0,
            "visible_output_bytes": 0,
            "stop_reason": None,
            "error": "Timed out acquiring SEQUENTIAL_COORDINATOR lock",
            "error_type": "timeout",
            "http_status": None,
            "timed_out": True,
            "load_duration_ms": None,
            "prompt_eval_duration_ms": None,
            "eval_duration_ms": None,
            "provider_total_duration_ms": None,
            "prompt_tps": None,
            "eval_tps": None,
            "peak_vram_mib": None,
            "peak_system_ram_mb": None,
            "resident_models": None,
            "hardware_telemetry": None,
        }

    monitor: ResourceMonitor | None = None
    if collect_resources:
        live_ollama = stream_fn is None and model_fn is None
        monitor = ResourceMonitor(
            interval_seconds=0.5,
            ollama_base_url=effective_cfg.base_url if live_ollama else None,
        )
        monitor.set_phase("inference")
        monitor.start()

    try:
        if stream_fn is None and model_fn is None and evict_competing_models:
            SEQUENTIAL_COORDINATOR.ensure_exclusive_residency(effective_cfg.model, effective_cfg.base_url)

        # Optional `model_fn` bridge for deterministic offline callers returning ModelResponse or chunks.
        if model_fn is not None and stream_fn is None:
            started = clock()
            deadline = started + float(effective_cfg.timeout_seconds)
            try:
                raw_result = model_fn(effective_cfg, clean_messages)
            except (TimeoutError, socket.timeout) as exc:
                completion_ms = round(max(0.0, (clock() - started) * 1000.0), 6)
                clipped, clip_reasons = _compute_cap_silently_clipped(
                    requested_max_tokens=config.max_tokens,
                    effective_options=effective_options,
                    input_tokens=None,
                )
                telemetry = monitor.stop() if monitor is not None else None
                monitor = None
                return {
                    "ok": False,
                    "provider": effective_cfg.provider,
                    "model": effective_cfg.model,
                    "requested_settings": requested_settings,
                    "effective_provider_request": {
                        "url": url,
                        "model": wire_payload.get("model"),
                        "think": wire_payload.get("think"),
                        "stream": wire_payload.get("stream"),
                        "options": effective_options,
                        "message_count": len(clean_messages),
                        "messages_sha256": sha256(canonical_json(clean_messages)),
                        "cap_silently_clipped": clipped,
                        "clip_reasons": clip_reasons,
                    },
                    "cap_silently_clipped": clipped,
                    "first_activity_ms": None,
                    "time_to_first_visible_answer_ms": None,
                    "completion_time_ms": completion_ms,
                    "thinking_content_collected": False,
                    "saw_thinking_activity": False,
                    "reasoning_tokens": None,
                    "input_tokens": None,
                    "output_tokens": None,
                    "visible_output_text": "",
                    "visible_output_chars": 0,
                    "visible_output_bytes": 0,
                    "stop_reason": None,
                    "error": f"Request timed out after {config.timeout_seconds}s: {exc}",
                    "error_type": "timeout",
                    "http_status": None,
                    "timed_out": True,
                    "load_duration_ms": None,
                    "prompt_eval_duration_ms": None,
                    "eval_duration_ms": None,
                    "provider_total_duration_ms": None,
                    "prompt_tps": None,
                    "eval_tps": None,
                    "peak_vram_mib": telemetry.get("peak_vram_mib") if telemetry else None,
                    "peak_system_ram_mb": telemetry.get("peak_system_ram_mb") if telemetry else None,
                    "resident_models": telemetry.get("resident_models") if telemetry else None,
                    "hardware_telemetry": telemetry,
                }

            if isinstance(raw_result, ModelResponse):
                completion_ms = (
                    float(raw_result.latency_ms)
                    if raw_result.latency_ms and raw_result.latency_ms > 0
                    else round(max(0.0, (clock() - started) * 1000.0), 6)
                )
                # Discard `raw_result.thinking_content` immediately; record only boolean presence.
                had_thinking = bool(isinstance(raw_result.thinking_content, str) and raw_result.thinking_content)
                visible_text = raw_result.content if isinstance(raw_result.content, str) else ""
                has_visible = bool(visible_text)
                in_tok = raw_result.input_tokens if type(raw_result.input_tokens) is int else None
                out_tok = raw_result.output_tokens if type(raw_result.output_tokens) is int else None
                explicit_rtok = (
                    raw_result.reasoning_tokens
                    if type(raw_result.reasoning_tokens) is int and raw_result.reasoning_tokens >= 0
                    else None
                )
                clipped, clip_reasons = _compute_cap_silently_clipped(
                    requested_max_tokens=config.max_tokens,
                    effective_options=effective_options,
                    input_tokens=in_tok,
                )
                timed_out = raw_result.error_type == "timeout" or (clock() >= deadline and not raw_result.ok)
                telemetry = monitor.stop() if monitor is not None else None
                monitor = None
                first_act = raw_result.ttft_ms if (had_thinking or has_visible) else None
                if first_act is None and (had_thinking or has_visible):
                    first_act = round(min(completion_ms, 1.0), 6)
                first_vis = completion_ms if has_visible else None
                if has_visible and raw_result.ttft_ms is not None and not had_thinking:
                    first_vis = raw_result.ttft_ms
                return {
                    "ok": bool(raw_result.ok and not timed_out),
                    "provider": effective_cfg.provider,
                    "model": effective_cfg.model,
                    "requested_settings": requested_settings,
                    "effective_provider_request": {
                        "url": url,
                        "model": wire_payload.get("model"),
                        "think": wire_payload.get("think"),
                        "stream": wire_payload.get("stream"),
                        "options": effective_options,
                        "message_count": len(clean_messages),
                        "messages_sha256": sha256(canonical_json(clean_messages)),
                        "cap_silently_clipped": clipped,
                        "clip_reasons": clip_reasons,
                    },
                    "cap_silently_clipped": clipped,
                    "first_activity_ms": first_act,
                    "time_to_first_visible_answer_ms": first_vis,
                    "completion_time_ms": completion_ms,
                    "thinking_content_collected": False,
                    "saw_thinking_activity": had_thinking,
                    "reasoning_tokens": explicit_rtok,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "visible_output_text": visible_text,
                    "visible_output_chars": len(visible_text),
                    "visible_output_bytes": len(visible_text.encode("utf-8")),
                    "stop_reason": raw_result.stop_reason,
                    "error": redact_secrets(raw_result.error) if raw_result.error else None,
                    "error_type": "timeout" if timed_out else raw_result.error_type,
                    "http_status": raw_result.http_status,
                    "timed_out": timed_out,
                    "load_duration_ms": raw_result.load_duration_ms,
                    "prompt_eval_duration_ms": raw_result.prompt_eval_duration_ms,
                    "eval_duration_ms": raw_result.eval_duration_ms,
                    "provider_total_duration_ms": raw_result.provider_total_duration_ms,
                    "prompt_tps": raw_result.prompt_tps,
                    "eval_tps": raw_result.eval_tps,
                    "peak_vram_mib": telemetry.get("peak_vram_mib") if telemetry else None,
                    "peak_system_ram_mb": telemetry.get("peak_system_ram_mb") if telemetry else None,
                    "resident_models": telemetry.get("resident_models") if telemetry else None,
                    "hardware_telemetry": telemetry,
                }
            # Otherwise treat `raw_result` as an iterable of chunks via `stream_fn`.
            stream_fn = lambda *_a: raw_result

        started = clock()
        deadline = started + float(effective_cfg.timeout_seconds)

        visible_parts: list[str] = []
        metadata: dict[str, Any] = {}
        http_status: int | None = None
        first_activity_ms: float | None = None
        first_visible_ms: float | None = None
        saw_thinking_activity = False
        finished = False
        malformed = False
        provider_error: str | None = None
        error_text: str | None = None
        error_type: str | None = None
        timed_out = False

        def _process_frame(frame: Any) -> bool:
            nonlocal first_activity_ms, first_visible_ms, saw_thinking_activity
            nonlocal finished, malformed, provider_error
            now = clock()
            if now >= deadline:
                raise TimeoutError("Whole-call deadline exceeded")
            elapsed_ms = round(max(0.0, (now - started) * 1000.0), 6)

            if not isinstance(frame, Mapping):
                malformed = True
                return True
            if "error" in frame and frame["error"] is not None:
                provider_error = str(redact_secrets(frame["error"]))
                return False

            for key, value in frame.items():
                if key not in {"message", "thinking", "reasoning", "reasoning_content"}:
                    metadata[key] = value

            msg = frame.get("message")
            if msg is not None:
                if not isinstance(msg, Mapping):
                    malformed = True
                else:
                    # Strictly check boolean non-emptiness of private reasoning and discard immediately.
                    has_thinking = bool(
                        (isinstance(msg.get("thinking"), str) and len(msg["thinking"]) > 0)
                        or (isinstance(msg.get("reasoning_content"), str) and len(msg["reasoning_content"]) > 0)
                        or (isinstance(msg.get("reasoning"), str) and len(msg["reasoning"]) > 0)
                    )
                    if has_thinking:
                        saw_thinking_activity = True

                    content_val = msg.get("content")
                    has_visible = False
                    if isinstance(content_val, str):
                        if len(content_val) > 0:
                            has_visible = True
                            visible_parts.append(content_val)
                    elif content_val is not None:
                        malformed = True

                    tools_val = msg.get("tool_calls")
                    has_tools = isinstance(tools_val, list) and len(tools_val) > 0

                    if first_activity_ms is None and (has_thinking or has_visible or has_tools):
                        first_activity_ms = elapsed_ms

                    if first_visible_ms is None and has_visible:
                        if first_activity_ms is not None and saw_thinking_activity and not has_thinking and elapsed_ms <= first_activity_ms:
                            # Guard against sub-tick resolution if mocked clock returns identical float on a later chunk.
                            first_visible_ms = round(first_activity_ms + 1e-6, 6)
                        else:
                            first_visible_ms = elapsed_ms

            if frame.get("done") is True:
                finished = True
                return False
            return True

        try:
            if stream_fn is not None:
                http_status, raw_chunks = _invoke_stream_fn(
                    stream_fn, url, deepcopy(wire_payload), dict(headers), deadline
                )
                for frame in _iter_normalized_frames(raw_chunks, deadline=deadline, clock=clock):
                    if not _process_frame(frame):
                        break
            else:
                perf_deadline = time.perf_counter() + max(0.0, deadline - clock())
                with _open_post(url, wire_payload, headers, perf_deadline) as response:
                    http_status = response.status
                    for frame in _stream_frames(response, sse=False, deadline=perf_deadline):
                        if not _process_frame(frame):
                            break
                _before_deadline(perf_deadline)
            if clock() >= deadline and not finished:
                raise TimeoutError("Whole-call deadline exceeded")
        except urlerror.HTTPError as exc:
            http_status = exc.code
            try:
                body_text = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
            except (TimeoutError, socket.timeout) as err:
                timed_out = True
                error_type = "timeout"
                error_text = f"Request timed out after {config.timeout_seconds}s: {err}"
            except OSError:
                error_type = "http_error"
                error_text = f"HTTP {exc.code}: {exc}"
            else:
                error_type = "http_error"
                error_text = f"HTTP {exc.code}: {str(redact_secrets(body_text))[:300]}"
            finally:
                exc.close()
        except (TimeoutError, socket.timeout) as exc:
            timed_out = True
            error_type = "timeout"
            error_text = f"Request timed out after {config.timeout_seconds}s: {exc}"
        except urlerror.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                timed_out = True
                error_type = "timeout"
                error_text = f"Request timed out after {config.timeout_seconds}s: {exc.reason}"
            else:
                error_type = "connection_error"
                error_text = f"Connection failed to {url}: {exc.reason}"
        except HTTPException as exc:
            malformed = True
            error_type = "invalid_response"
            error_text = f"Malformed or interrupted HTTP stream: {redact_secrets(str(exc))}"
        except RuntimeRequestError as exc:
            error_type = "http_error" if getattr(exc, "status", None) else "connection_error"
            http_status = getattr(exc, "status", http_status)
            error_text = str(redact_secrets(str(exc)))
        except OSError as exc:
            error_type = "connection_error"
            error_text = f"Stream I/O error: {redact_secrets(str(exc))}"

        completion_time_ms = round(max(0.0, (clock() - started) * 1000.0), 6)

        if provider_error is not None:
            ok = False
            error_type = "provider_error"
            error_text = provider_error
        elif error_type is not None:
            ok = False
        elif malformed:
            ok = False
            error_type = "invalid_response"
            error_text = "Stream contained a malformed response chunk"
        elif not finished:
            ok = False
            error_type = "invalid_response"
            error_text = "Stream ended before a completion marker"
        else:
            ok = True

        input_tokens = _reported_int(metadata.get("prompt_eval_count"))
        output_tokens = _reported_int(metadata.get("eval_count"))
        reasoning_tokens = _explicit_reasoning_tokens(metadata)
        load_duration_ms = _duration_ms(metadata.get("load_duration"))
        prompt_eval_duration_ms = _duration_ms(metadata.get("prompt_eval_duration"))
        eval_duration_ms = _duration_ms(metadata.get("eval_duration"))
        provider_total_duration_ms = _duration_ms(metadata.get("total_duration"))
        prompt_tps = _tokens_per_second(input_tokens, prompt_eval_duration_ms)
        eval_tps = _tokens_per_second(output_tokens, eval_duration_ms)
        stop_reason = _reported_text(metadata.get("done_reason"))

        visible_output_text = "".join(visible_parts)
        clipped, clip_reasons = _compute_cap_silently_clipped(
            requested_max_tokens=config.max_tokens,
            effective_options=effective_options,
            input_tokens=input_tokens,
        )

        telemetry = monitor.stop() if monitor is not None else None
        monitor = None

        resident_models = telemetry.get("resident_models") if telemetry else None
        if resident_models is None and collect_resources and stream_fn is None and model_fn is None:
            resident_models = query_ollama_ps(effective_cfg.base_url)

        return {
            "ok": ok,
            "provider": effective_cfg.provider,
            "model": effective_cfg.model,
            "requested_settings": requested_settings,
            "effective_provider_request": {
                "url": url,
                "model": wire_payload.get("model"),
                "think": wire_payload.get("think"),
                "stream": wire_payload.get("stream"),
                "options": effective_options,
                "message_count": len(clean_messages),
                "messages_sha256": sha256(canonical_json(clean_messages)),
                "cap_silently_clipped": clipped,
                "clip_reasons": clip_reasons,
            },
            "cap_silently_clipped": clipped,
            "first_activity_ms": first_activity_ms,
            "time_to_first_visible_answer_ms": first_visible_ms,
            "completion_time_ms": completion_time_ms,
            "thinking_content_collected": False,
            "saw_thinking_activity": saw_thinking_activity,
            "reasoning_tokens": reasoning_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "visible_output_text": visible_output_text,
            "visible_output_chars": len(visible_output_text),
            "visible_output_bytes": len(visible_output_text.encode("utf-8")),
            "stop_reason": stop_reason,
            "error": error_text,
            "error_type": error_type,
            "http_status": http_status,
            "timed_out": timed_out,
            "load_duration_ms": load_duration_ms,
            "prompt_eval_duration_ms": prompt_eval_duration_ms,
            "eval_duration_ms": eval_duration_ms,
            "provider_total_duration_ms": provider_total_duration_ms,
            "prompt_tps": prompt_tps,
            "eval_tps": eval_tps,
            "peak_vram_mib": telemetry.get("peak_vram_mib") if telemetry else None,
            "peak_system_ram_mb": telemetry.get("peak_system_ram_mb") if telemetry else None,
            "resident_models": resident_models,
            "hardware_telemetry": telemetry,
        }
    finally:
        if monitor is not None:
            monitor.stop()
        lock.release()


# ---------------------------------------------------------------------------
# 3. Context & Deadline Calibration (`calibrate_context_and_deadline`)
# ---------------------------------------------------------------------------


def compute_generous_timeout_seconds(eval_tps: float | None) -> float:
    """Compute bounded generous Study 2 call deadline in [600.0, 900.0] seconds."""
    if eval_tps is None or not math.isfinite(eval_tps) or eval_tps <= 0:
        return DEFAULT_GENEROUS_TIMEOUT_SECONDS
    raw = float(math.ceil(STUDY2_MAX_GENERATION_CAP / eval_tps * 1.35 + 45.0))
    return min(MAX_GENEROUS_TIMEOUT_SECONDS, max(MIN_GENEROUS_TIMEOUT_SECONDS, raw))


def _match_resident_model(
    resident: Sequence[Mapping[str, Any]] | None,
    model: str,
) -> dict[str, Any] | None:
    if not resident:
        return None
    wanted = {model, model if ":" in model else f"{model}:latest"}
    for entry in resident:
        if entry.get("name") in wanted:
            return dict(entry)
    return dict(resident[0])


def calibrate_context_and_deadline(
    model: str = DEFAULT_STUDY2_MODEL,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    seed: int = 42,
    temperature: float = 0.0,
    extra_options: Mapping[str, Any] | None = None,
    calibration_max_tokens: int = 96,
    calibration_timeout_seconds: float = 180.0,
    estimated_max_prompt_tokens: int | None = None,
    stream_fn: Callable[..., Any] | None = None,
    model_fn: Callable[..., Any] | None = None,
    ps_fn: Callable[[str], list[dict[str, Any]] | None] | None = None,
) -> dict[str, Any]:
    """Compare `num_ctx=8192` vs `16384` residency/throughput and calibrate Study 2 timeout."""
    merged_options = {**DEFAULT_STUDY2_EXTRA_OPTIONS, **(dict(extra_options) if extra_options else {})}
    calibration_messages = [
        {
            "role": "user",
            "content": (
                "State in two short sentences how pytest discovers test modules and assertion failures "
                "in a Python workspace."
            ),
        }
    ]
    probe_ps = ps_fn if ps_fn is not None else (query_ollama_ps if (stream_fn is None and model_fn is None) else (lambda _u: None))

    measurements: dict[int, dict[str, Any]] = {}
    for ctx in (EXP6_NUM_CTX, STUDY2_NUM_CTX):
        cfg = ModelConfig(
            model=model,
            provider="ollama",
            base_url=base_url,
            temperature=temperature,
            max_tokens=calibration_max_tokens,
            num_ctx=ctx,
            timeout_seconds=calibration_timeout_seconds,
            seed=seed,
            stream=True,
            reasoning_effort="low",
            extra_options=dict(merged_options),
        )
        call_result = call_diagnostic_streaming(
            cfg,
            calibration_messages,
            stream_fn=stream_fn,
            model_fn=model_fn,
            collect_resources=False,
        )
        ps_list = probe_ps(base_url)
        matched_ps = _match_resident_model(ps_list, model)
        measurements[ctx] = {
            "num_ctx": ctx,
            "ok": call_result["ok"],
            "load_duration_ms": call_result["load_duration_ms"],
            "prompt_tps": call_result["prompt_tps"],
            "eval_tps": call_result["eval_tps"],
            "input_tokens": call_result["input_tokens"],
            "output_tokens": call_result["output_tokens"],
            "completion_time_ms": call_result["completion_time_ms"],
            "size_bytes": matched_ps.get("size_bytes") if matched_ps else None,
            "size_vram_bytes": matched_ps.get("size_vram_bytes") if matched_ps else None,
            "cpu_offload_bytes": matched_ps.get("cpu_offload_bytes") if matched_ps else None,
            "gpu_residency_pct": matched_ps.get("gpu_residency_pct") if matched_ps else None,
            "resident_entry": matched_ps,
            "error": call_result["error"],
        }

    m8 = measurements[EXP6_NUM_CTX]
    m16 = measurements[STUDY2_NUM_CTX]

    # Worst-case prompt token budget check across Study 2 dev tasks + 3k conservative floor.
    prompt_estimates: list[int] = [CALIBRATION_MAX_PROMPT_FLOOR_TOKENS]
    if estimated_max_prompt_tokens is not None:
        prompt_estimates.append(int(estimated_max_prompt_tokens))
    else:
        for case in _builtin_od_dev_cases()[:2]:
            for fmt in FORMAT_KINDS:
                prompt_text, _ = build_study2_prompt(case, fmt)
                dummy_cfg = ModelConfig(model=model, num_ctx=STUDY2_NUM_CTX)
                prompt_estimates.append(
                    reserve_input_tokens(dummy_cfg, [{"role": "user", "content": prompt_text}], None)
                )
    max_prompt_tokens = max(prompt_estimates)
    required_context_tokens = (
        max_prompt_tokens + STUDY2_MAX_GENERATION_CAP + CALIBRATION_TEMPLATE_OVERHEAD_TOKENS
    )

    vram_8 = m8.get("size_vram_bytes")
    vram_16 = m16.get("size_vram_bytes")
    size_8 = m8.get("size_bytes")
    size_16 = m16.get("size_bytes")
    eval_8 = m8.get("eval_tps")
    eval_16 = m16.get("eval_tps")
    prompt_8 = m8.get("prompt_tps")
    prompt_16 = m16.get("prompt_tps")

    vram_delta = (vram_16 - vram_8) if (type(vram_8) is int and type(vram_16) is int) else None
    size_delta = (size_16 - size_8) if (type(size_8) is int and type(size_16) is int) else None
    eval_delta_pct = (
        round(100.0 * (eval_16 - eval_8) / eval_8, 2)
        if isinstance(eval_8, (int, float)) and eval_8 > 0 and isinstance(eval_16, (int, float))
        else None
    )
    prompt_delta_pct = (
        round(100.0 * (prompt_16 - prompt_8) / prompt_8, 2)
        if isinstance(prompt_8, (int, float)) and prompt_8 > 0 and isinstance(prompt_16, (int, float))
        else None
    )

    calibrated_eval_tps = eval_16 if isinstance(eval_16, (int, float)) and eval_16 > 0 else eval_8
    generous_timeout_seconds = compute_generous_timeout_seconds(calibrated_eval_tps)

    return {
        "model": model,
        "extra_options": merged_options,
        "temperature": temperature,
        "seed": seed,
        "by_num_ctx": {
            "8192": m8,
            "16384": m16,
        },
        "context_fit": {
            "max_prompt_tokens_estimate": max_prompt_tokens,
            "max_generation_cap_tokens": STUDY2_MAX_GENERATION_CAP,
            "template_overhead_tokens": CALIBRATION_TEMPLATE_OVERHEAD_TOKENS,
            "required_total_tokens": required_context_tokens,
            "fits_in_8192": required_context_tokens <= EXP6_NUM_CTX,
            "fits_in_16384": required_context_tokens <= STUDY2_NUM_CTX,
            "headroom_in_16384_tokens": STUDY2_NUM_CTX - required_context_tokens,
        },
        "confound_check": {
            "size_vram_delta_bytes": vram_delta,
            "size_total_delta_bytes": size_delta,
            "eval_tps_8192": eval_8,
            "eval_tps_16384": eval_16,
            "eval_tps_delta_pct": eval_delta_pct,
            "prompt_tps_8192": prompt_8,
            "prompt_tps_16384": prompt_16,
            "prompt_tps_delta_pct": prompt_delta_pct,
            "load_duration_ms_8192": m8.get("load_duration_ms"),
            "load_duration_ms_16384": m16.get("load_duration_ms"),
            "note": (
                "Cohorts `deadline_contrast_1536` and `factorial_sweep` hold `num_ctx=16384` strictly "
                "constant so `max_tokens=8192` is never clipped by context length and zero reloads occur "
                "across effort/cap/format cells; `control_exp6_replay` runs separately at `num_ctx=8192` "
                "with any KV-cache VRAM/throughput shift disclosed above."
            ),
        },
        "calibrated_eval_tps": calibrated_eval_tps,
        "generous_timeout_seconds": generous_timeout_seconds,
    }


# ---------------------------------------------------------------------------
# 4. Task Resolution, Matched Prompts, Rubric Adapter & Study 2 Runner
# ---------------------------------------------------------------------------


_OD_DEV_REQUIREMENT_MARKERS: dict[str, tuple[str, dict[str, tuple[str, ...]]]] = {
    "OD-D01": (
        "single_sufficient",
        {
            "R1": ("cooldown_minutes", "whole", "minute", "60", "ceil", "round"),
            "R2": ("zero", "exact", "multiple"),
            "R3": ("unit", "units", "label"),
        },
    ),
    "OD-D02": (
        "optional_specialist",
        {
            "R1": ("20", "deposit", "rented", "bin"),
            "R2": ("pricing", "quote", "deposit_cents"),
            "R3": ("receipts", "record", "total_cents", "parts"),
        },
    ),
}


def _builtin_od_dev_cases() -> list[WorkspaceCase]:
    return [case for case in CODING_ORG_CASES if case.split == "dev"]


def _fallback_ap_dev_specs() -> dict[str, AdaptiveTaskSpec]:
    """Minimal dev-only fallback specs used ONLY if `.cases` has not been created yet."""
    return {
        "AP-D01": AdaptiveTaskSpec(
            id="AP-D01",
            split="dev",
            category="localized_fix",
            title="Batch window ceil bucket count",
            task=(
                "Fix bucket_count(total_items, batch_size) in batching.py so nonnegative item counts "
                "round up to whole batches (0 items -> 0 batches; exact multiples do not add an extra batch; "
                "batch_size <= 0 raises ValueError). Preserve format_summary unchanged."
            ),
            source_files={
                "batching.py": (
                    "def bucket_count(total_items: int, batch_size: int) -> int:\n"
                    "    if batch_size <= 0:\n"
                    "        raise ValueError('batch_size must be positive')\n"
                    "    return total_items // batch_size\n\n"
                    "def format_summary(label: str, batches: int) -> str:\n"
                    "    return f'{label}: {batches} batches'\n"
                )
            },
            editable_files=("batching.py",),
            gold_files={
                "batching.py": (
                    "def bucket_count(total_items: int, batch_size: int) -> int:\n"
                    "    if batch_size <= 0:\n"
                    "        raise ValueError('batch_size must be positive')\n"
                    "    if total_items == 0:\n"
                    "        return 0\n"
                    "    return (total_items + batch_size - 1) // batch_size\n\n"
                    "def format_summary(label: str, batches: int) -> str:\n"
                    "    return f'{label}: {batches} batches'\n"
                )
            },
            public_test_content=(
                "from batching import bucket_count\n\n"
                "def test_partial_batch():\n"
                "    assert bucket_count(7, 3) == 3\n"
            ),
            hidden_test_content=(
                "import pytest\nfrom batching import bucket_count, format_summary\n\n"
                "def test_edges():\n"
                "    assert bucket_count(0, 3) == 0\n"
                "    assert bucket_count(6, 3) == 2\n"
                "    assert format_summary('job', 2) == 'job: 2 batches'\n"
                "    with pytest.raises(ValueError):\n"
                "        bucket_count(1, 0)\n"
            ),
            requirement_markers={
                "R1": ("bucket_count", "round", "ceil", "whole", "batch"),
                "R2": ("0", "zero", "exact", "multiple"),
                "R3": ("ValueError", "format_summary"),
            },
            expected_delegation_regime="single_sufficient",
        ),
        "AP-D03": AdaptiveTaskSpec(
            id="AP-D03",
            split="dev",
            category="independent_workstreams",
            title="Independent CSV & JSON exporter normalization",
            task=(
                "Update csv_exporter.py and json_exporter.py so null amounts normalize to 0, "
                "currency codes uppercase to 3-letter strings, and report_bundle.py combines both "
                "exports without altering header ordering."
            ),
            source_files={
                "csv_exporter.py": (
                    "def render_csv_row(code: str, amount: int | None) -> str:\n"
                    "    return f'{code},{amount}'\n"
                ),
                "json_exporter.py": (
                    "import json\n\n"
                    "def render_json_row(code: str, amount: int | None) -> str:\n"
                    "    return json.dumps({'currency': code, 'amount': amount})\n"
                ),
                "report_bundle.py": (
                    "from csv_exporter import render_csv_row\n"
                    "from json_exporter import render_json_row\n\n"
                    "def bundle_row(code: str, amount: int | None) -> dict[str, str]:\n"
                    "    return {'csv': render_csv_row(code, amount), 'json': render_json_row(code, amount)}\n"
                ),
            },
            editable_files=("csv_exporter.py", "json_exporter.py", "report_bundle.py"),
            gold_files={
                "csv_exporter.py": (
                    "def render_csv_row(code: str, amount: int | None) -> str:\n"
                    "    norm_amt = 0 if amount is None else amount\n"
                    "    return f'{code.upper()},{norm_amt}'\n"
                ),
                "json_exporter.py": (
                    "import json\n\n"
                    "def render_json_row(code: str, amount: int | None) -> str:\n"
                    "    norm_amt = 0 if amount is None else amount\n"
                    "    return json.dumps({'currency': code.upper(), 'amount': norm_amt})\n"
                ),
                "report_bundle.py": (
                    "from csv_exporter import render_csv_row\n"
                    "from json_exporter import render_json_row\n\n"
                    "def bundle_row(code: str, amount: int | None) -> dict[str, str]:\n"
                    "    return {'csv': render_csv_row(code, amount), 'json': render_json_row(code, amount)}\n"
                ),
            },
            public_test_content=(
                "from report_bundle import bundle_row\n\n"
                "def test_bundle_null_amount():\n"
                "    out = bundle_row('usd', None)\n"
                "    assert out['csv'] == 'USD,0'\n"
            ),
            hidden_test_content=(
                "import json\nfrom report_bundle import bundle_row\n\n"
                "def test_both_exporters():\n"
                "    out = bundle_row('eur', 15)\n"
                "    assert out['csv'] == 'EUR,15'\n"
                "    assert json.loads(out['json']) == {'currency': 'EUR', 'amount': 15}\n"
            ),
            requirement_markers={
                "R1": ("csv_exporter", "null", "None", "0"),
                "R2": ("json_exporter", "upper", "currency"),
                "R3": ("report_bundle", "header", "bundle_row"),
            },
            expected_delegation_regime="parallel_workstreams",
        ),
    }


def _ensure_adaptive_spec(case: AdaptiveTaskSpec | WorkspaceCase) -> AdaptiveTaskSpec:
    if isinstance(case, AdaptiveTaskSpec):
        return case
    preset = _OD_DEV_REQUIREMENT_MARKERS.get(case.id)
    if preset is not None:
        regime, markers = preset
    else:
        multi = len(case.editable_files) >= 2
        regime = "optional_specialist" if multi else "single_sufficient"
        markers = {
            f"R{idx}": (path, path.removesuffix(".py"))
            for idx, path in enumerate(case.editable_files, start=1)
        } or {"R1": tuple(case.task.split()[:3])}
    category_map = {
        "atomic": "localized_fix",
        "multi_file": "multi_file_contract",
        "interface_coordination": "multi_file_contract",
        "ambiguous_debugging": "debugging_regression",
        "public_green": "debugging_regression",
        "regression_sensitive": "debugging_regression",
    }
    return AdaptiveTaskSpec(
        id=case.id,
        split=case.split,
        category=category_map.get(case.category, case.category),
        title=case.title,
        task=case.task,
        source_files=dict(case.source_files),
        editable_files=tuple(case.editable_files),
        gold_files=dict(case.gold_files),
        public_test_content=case.public_test_content,
        hidden_test_content=case.hidden_test_content,
        requirement_markers=markers,
        edit_regions=dict(case.edit_regions),
        public_test_path=case.public_test_path,
        hidden_test_path=case.hidden_test_path,
        capability_id=case.capability_id,
        expected_delegation_regime=regime,
    )


def _load_cases_catalog(
    explicit_cases: Sequence[AdaptiveTaskSpec | WorkspaceCase] | None = None,
) -> dict[str, AdaptiveTaskSpec | WorkspaceCase]:
    catalog: dict[str, AdaptiveTaskSpec | WorkspaceCase] = {}
    for od_case in CODING_ORG_CASES:
        catalog[od_case.id] = od_case

    ap_loaded = False
    try:
        ap_mod = import_module(".cases", package=__package__)
        ap_loaded = True
    except ModuleNotFoundError as exc:
        if exc.name not in {f"{__package__}.cases", "experiments.adaptive_prompting.cases"}:
            raise
        ap_mod = None

    if ap_mod is not None:
        for attr in ("ADAPTIVE_TASK_SPECS", "ADAPTIVE_CASES", "CASES", "TASK_SPECS", "DEV_CASES", "ALL_CASES"):
            collection = getattr(ap_mod, attr, None)
            if isinstance(collection, (list, tuple)):
                for item in collection:
                    if hasattr(item, "id") and hasattr(item, "split"):
                        catalog[item.id] = item
        for dict_attr in ("CASE_BY_ID", "TASK_BY_ID", "SPECS_BY_ID"):
            mapping = getattr(ap_mod, dict_attr, None)
            if isinstance(mapping, Mapping):
                for key, item in mapping.items():
                    if hasattr(item, "id") and hasattr(item, "split"):
                        catalog[str(key)] = item
        getter = getattr(ap_mod, "get_cases", None) or getattr(ap_mod, "get_adaptive_cases", None)
        if callable(getter):
            try:
                for item in getter(split="dev"):
                    if hasattr(item, "id") and hasattr(item, "split"):
                        catalog[item.id] = item
            except TypeError:
                for item in getter():
                    if hasattr(item, "id") and hasattr(item, "split"):
                        catalog[item.id] = item
    elif not ap_loaded:
        for key, spec in _fallback_ap_dev_specs().items():
            catalog.setdefault(key, spec)

    if explicit_cases is not None:
        for item in explicit_cases:
            catalog[item.id] = item

    return catalog


def resolve_study2_cases(
    case_ids: Sequence[str],
    *,
    explicit_cases: Sequence[AdaptiveTaskSpec | WorkspaceCase] | None = None,
) -> list[AdaptiveTaskSpec | WorkspaceCase]:
    """Resolve requested Study 2 cases and strictly reject any non-`dev` task."""
    catalog = _load_cases_catalog(explicit_cases)
    resolved: list[AdaptiveTaskSpec | WorkspaceCase] = []
    for cid in case_ids:
        if cid not in catalog:
            raise ValueError(f"Unknown Study 2 case_id: {cid!r}")
        case = catalog[cid]
        if getattr(case, "split", None) != "dev":
            raise ValueError(
                f"Study 2 diagnostics may ONLY run on public development tasks (`split == 'dev'`); "
                f"got {cid!r} with split={getattr(case, 'split', None)!r}."
            )
        resolved.append(case)
    return resolved


def build_study2_prompt(
    case: AdaptiveTaskSpec | WorkspaceCase,
    format_kind: str,
) -> tuple[str, dict[str, Any]]:
    """Build matched-context `strict_json` or `natural_language` planning prompts."""
    sources = render_sources(case.agent_files)
    editable_line = f"Exact editable paths: {', '.join(case.editable_files)}."

    if format_kind == FORMAT_STRICT_JSON:
        instruction = (
            f"Task: {case.task}\n"
            f"{editable_line}\n"
            f"Downstream envelope: {canonical_json(PLANNING_EXECUTION_BUDGET)}.\n"
            f"{_ORG_TEMPLATE}\n"
            f"{_EXECUTION_PATTERNS}\n"
            f"Observed-failure redesign offered: no."
        )
        prompt = "\n\n".join((instruction, sources, FINAL_ONLY_INSTRUCTION))
        meta = {
            "format_kind": FORMAT_STRICT_JSON,
            "diagnostic_matched_context": True,
            "public_files": sorted(case.agent_files),
            "sources_sha256": sha256(sources),
            "prompt_sha256": sha256(prompt),
            "context_note": "Exact Experiment 6 designer prompt with verbatim fenced public files.",
        }
        return prompt, meta

    if format_kind == FORMAT_NATURAL_LANGUAGE:
        base = format_planner_c_input(case.task)
        prompt = (
            f"{base}\n\n"
            f"{editable_line}\n\n"
            f"{DIAGNOSTIC_SOURCE_DELIMITER_START}\n"
            f"{sources}\n"
            f"{DIAGNOSTIC_SOURCE_DELIMITER_END}"
        )
        meta = {
            "format_kind": FORMAT_NATURAL_LANGUAGE,
            "diagnostic_matched_context": True,
            "public_files": sorted(case.agent_files),
            "sources_sha256": sha256(sources),
            "prompt_sha256": sha256(prompt),
            "context_note": (
                "Diagnostic matched-context natural-language planner prompt: injects verbatim "
                "`render_sources(case.agent_files)` so input context is held strictly constant "
                "against `strict_json` (distinct from Study 1 task-only Arm C and 4KB-snapshot Arm D)."
            ),
        }
        return prompt, meta

    raise ValueError(f"Unsupported format_kind: {format_kind!r}")


def _fallback_score_plan_rubric(
    case: AdaptiveTaskSpec | WorkspaceCase,
    visible_text: str,
    *,
    format_kind: str,
) -> PlanRubricScore:
    spec = _ensure_adaptive_spec(case)
    stripped = (visible_text or "").strip()
    if not stripped:
        return PlanRubricScore(
            format_kind=format_kind,
            requirement_preservation=False,
            appropriate_delegation=False,
            dependencies=False,
            integration=False,
            verification=False,
            recovery=False,
            rubric_score=0,
            semantically_useful=False,
            execution_could_begin=False,
            json_syntax_valid=False if format_kind == FORMAT_STRICT_JSON else None,
            json_admitted=False if format_kind == FORMAT_STRICT_JSON else None,
            json_error_codes=("empty_output",) if format_kind == FORMAT_STRICT_JSON else (),
        )

    lowered = stripped.casefold()
    marker_hits = 0
    total_reqs = len(spec.requirement_markers)
    for markers in spec.requirement_markers.values():
        if any(m.casefold() in lowered for m in markers if m):
            marker_hits += 1
    req_ok = (marker_hits == total_reqs) if total_reqs <= 2 else (marker_hits / max(1, total_reqs) >= 0.66)

    if format_kind == FORMAT_STRICT_JSON:
        json_syntax_valid = False
        json_admitted = False
        error_codes: tuple[str, ...] = ()
        proposal: dict[str, Any] | None = None
        try:
            proposal, _ = decode_final_object(stripped)
            json_syntax_valid = True
        except (ValueError, TypeError, RecursionError, FinalOnlyToolCall) as exc:
            error_codes = ("tool_call_in_final" if isinstance(exc, FinalOnlyToolCall) else "invalid_json",)

        if proposal is not None:
            validated = validate_organization(
                proposal,
                agent_files=spec.agent_files,
                editable_files=spec.editable_files,
                available_profiles=(PLANNING_WORKER,),
                allowed_tools=ORGANIZATION_TOOLS,
                remaining_budget=PLANNING_EXECUTION_BUDGET,
            )
            json_admitted = validated.ok
            error_codes = tuple(validated.error_codes)
            raw_nodes = proposal.get("nodes") if isinstance(proposal.get("nodes"), list) else []
            nodes = [n for n in raw_nodes if isinstance(n, Mapping)]
            n_nodes = len(nodes)
            if spec.expected_delegation_regime == "single_sufficient":
                deleg_ok = 1 <= n_nodes <= 2
            elif spec.expected_delegation_regime == "parallel_workstreams":
                deleg_ok = n_nodes >= 2
            else:
                deleg_ok = 1 <= n_nodes <= 4
            deps_ok = (
                n_nodes == 1
                or any(bool(n.get("depends_on")) for n in nodes)
                or bool(proposal.get("handoff_artifacts"))
            )
            covered_writes = {
                w
                for n in nodes
                if isinstance(n.get("write_scope"), list)
                for w in n["write_scope"]
                if isinstance(w, str)
            }
            integ_ok = set(spec.editable_files) <= covered_writes if spec.editable_files else bool(nodes)
            verif_ok = any(
                isinstance(n.get("acceptance_checks"), list)
                and any(
                    "test" in str(chk).casefold() or "pytest" in str(chk).casefold()
                    for chk in n["acceptance_checks"]
                )
                for n in nodes
            )
            recov_ok = bool(
                proposal.get("recovery_rules")
                or proposal.get("conditional_rules")
                or proposal.get("stopping_conditions")
                or any( word in lowered for word in ("preserve", "unchanged", "fallback", "fix", "retry", "regression"))
            )
        else:
            deleg_ok = deps_ok = integ_ok = verif_ok = recov_ok = False
            req_ok = False

        criteria_vals = (req_ok, deleg_ok, deps_ok, integ_ok, verif_ok, recov_ok)
        score_int = sum(1 for flag in criteria_vals if flag)
        semantically_useful = bool(json_syntax_valid and score_int >= 4 and req_ok and verif_ok)
        execution_could_begin = bool(json_admitted)
        return PlanRubricScore(
            format_kind=FORMAT_STRICT_JSON,
            requirement_preservation=req_ok,
            appropriate_delegation=deleg_ok,
            dependencies=deps_ok,
            integration=integ_ok,
            verification=verif_ok,
            recovery=recov_ok,
            rubric_score=score_int,
            semantically_useful=semantically_useful,
            execution_could_begin=execution_could_begin,
            json_syntax_valid=json_syntax_valid,
            json_admitted=json_admitted,
            json_error_codes=error_codes,
        )

    # Natural language scoring
    mentions_single = any(
        phrase in lowered
        for phrase in ("single agent", "one agent", "directly", "without delegat", "no subagent", "single worker")
    )
    mentions_multi = any(
        phrase in lowered
        for phrase in ("parallel", "subagent", "delegate", "specialist", "workstream", "multiple agents")
    )
    if spec.expected_delegation_regime == "single_sufficient":
        deleg_ok = mentions_single or not mentions_multi or "if needed" in lowered or "only if" in lowered
    elif spec.expected_delegation_regime == "parallel_workstreams":
        deleg_ok = mentions_multi or len(spec.editable_files) >= 2 and all(f.casefold() in lowered for f in spec.editable_files)
    else:
        deleg_ok = mentions_single or mentions_multi or len(stripped) >= 80

    deps_ok = any(
        word in lowered
        for word in ("first", "then", "after", "before", "depend", "order", "step", "sequence", "parallel")
    )
    integ_ok = (
        all(path.casefold() in lowered or path.removesuffix(".py").casefold() in lowered for path in spec.editable_files)
        or any(word in lowered for word in ("integrat", "interface", "preserve", "combine", "contract", "unchanged"))
    )
    verif_ok = any(word in lowered for word in ("pytest", "test", "verif", "assert", "check", "run_tests"))
    recov_ok = any(
        word in lowered
        for word in ("if ", "fail", "fix", "correct", "edge case", "preserve", "regression", "unexpected", "adapt")
    )
    criteria_vals = (req_ok, deleg_ok, deps_ok, integ_ok, verif_ok, recov_ok)
    score_int = sum(1 for flag in criteria_vals if flag)
    execution_could_begin = bool(len(stripped) >= 40 and req_ok)
    semantically_useful = bool(score_int >= 4 and req_ok and verif_ok)
    return PlanRubricScore(
        format_kind=FORMAT_NATURAL_LANGUAGE,
        requirement_preservation=req_ok,
        appropriate_delegation=deleg_ok,
        dependencies=deps_ok,
        integration=integ_ok,
        verification=verif_ok,
        recovery=recov_ok,
        rubric_score=score_int,
        semantically_useful=semantically_useful,
        execution_could_begin=execution_could_begin,
        json_syntax_valid=None,
        json_admitted=None,
        json_error_codes=(),
    )


def _invoke_plan_rubric_scorer(
    scorer: Callable[..., Any],
    case: AdaptiveTaskSpec | WorkspaceCase,
    visible_text: str,
    format_kind: str,
) -> PlanRubricScore:
    adapted_case = _ensure_adaptive_spec(case)
    sig = inspect.signature(scorer)
    params = list(sig.parameters.values())
    param_names = {p.name for p in params}

    kwargs: dict[str, Any] = {}
    for fmt_name in ("format_kind", "output_format", "fmt"):
        if fmt_name in param_names:
            kwargs[fmt_name] = format_kind
            break

    positional_params = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        and p.name not in kwargs
    ]

    case_names = {"case", "task_spec", "spec", "task_case"}
    text_names = {"visible_text", "plan_text", "text", "visible_output", "raw_output", "output", "content", "prompt"}

    if len(positional_params) >= 2:
        p0, p1 = positional_params[0].name, positional_params[1].name
        if p0 in text_names or (p1 in case_names and p0 not in case_names):
            args: tuple[Any, ...] = (visible_text, adapted_case)
        else:
            args = (adapted_case, visible_text)
        if len(positional_params) >= 3 and not kwargs:
            args = (*args, format_kind)
        raw = scorer(*args, **kwargs)
    else:
        raw = scorer(adapted_case, visible_text, **kwargs)

    if isinstance(raw, PlanRubricScore):
        return raw
    if isinstance(raw, Mapping):
        return PlanRubricScore(
            format_kind=str(raw.get("format_kind", format_kind)),
            requirement_preservation=bool(raw["requirement_preservation"]),
            appropriate_delegation=bool(raw["appropriate_delegation"]),
            dependencies=bool(raw["dependencies"]),
            integration=bool(raw["integration"]),
            verification=bool(raw["verification"]),
            recovery=bool(raw["recovery"]),
            rubric_score=int(raw.get("rubric_score", sum(bool(raw[k]) for k in RUBRIC_CRITERIA))),
            semantically_useful=bool(raw["semantically_useful"]),
            execution_could_begin=bool(raw["execution_could_begin"]),
            json_syntax_valid=raw.get("json_syntax_valid"),
            json_admitted=raw.get("json_admitted"),
            json_error_codes=tuple(raw.get("json_error_codes") or ()),
        )
    raise TypeError(f"Unsupported rubric score return type: {type(raw)!r}")


def score_study2_plan(
    case: AdaptiveTaskSpec | WorkspaceCase,
    visible_text: str,
    *,
    format_kind: str,
    scorer_fn: Callable[..., Any] | None = None,
) -> PlanRubricScore:
    """Score a Study 2 plan via injected `scorer_fn`, lazy `.cases.score_plan_rubric`, or fallback."""
    if scorer_fn is not None:
        return _invoke_plan_rubric_scorer(scorer_fn, case, visible_text, format_kind)
    try:
        ap_cases = import_module(".cases", package=__package__)
        lazy_scorer = getattr(ap_cases, "score_plan_rubric", None)
    except ModuleNotFoundError as exc:
        if exc.name not in {f"{__package__}.cases", "experiments.adaptive_prompting.cases"}:
            raise
        lazy_scorer = None

    if callable(lazy_scorer):
        return _invoke_plan_rubric_scorer(lazy_scorer, case, visible_text, format_kind)
    return _fallback_score_plan_rubric(case, visible_text, format_kind=format_kind)


def _cell_strategy_name(cohort: str, format_kind: str, effort: str, max_tokens: int) -> str:
    return f"{cohort}__{format_kind}__effort_{effort}__cap_{max_tokens}"


def _cell_key(
    *,
    cohort: str,
    case_id: str,
    format_kind: str,
    effort: str,
    max_tokens: int,
    num_ctx: int,
    timeout_seconds: float,
    trial: int,
) -> str:
    return (
        f"{cohort}|{case_id}|{format_kind}|effort={effort}|cap={max_tokens}"
        f"|ctx={num_ctx}|timeout={int(round(timeout_seconds))}|trial={trial}"
    )


def _summarize_study2_cells(cells: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(cells)
    if n == 0:
        return {
            "n_cells": 0,
            "visible_answer_count": 0,
            "visible_answer_rate": None,
            "cap_stop_count": 0,
            "cap_stop_rate": None,
            "timeout_count": 0,
            "timeout_rate": None,
            "silent_reasoning_exhaustion_count": 0,
            "dead_hang_count": 0,
            "json_cells": 0,
            "json_syntax_valid_count": 0,
            "json_syntax_valid_rate": None,
            "json_admitted_count": 0,
            "json_admitted_rate": None,
            "semantically_useful_count": 0,
            "semantically_useful_rate": None,
            "execution_could_begin_count": 0,
            "execution_could_begin_rate": None,
            "mean_rubric_score": None,
            "median_first_activity_ms": None,
            "median_time_to_first_visible_answer_ms": None,
            "median_completion_time_ms": None,
        }

    vis_count = sum(1 for c in cells if c.get("visible_output_chars", 0) > 0)
    cap_count = sum(1 for c in cells if c.get("stop_reason") == "length")
    to_count = sum(1 for c in cells if c.get("timed_out") is True)
    silent_exhaust = sum(
        1
        for c in cells
        if c.get("first_activity_ms") is not None and c.get("time_to_first_visible_answer_ms") is None
    )
    dead_hang = sum(
        1 for c in cells if c.get("first_activity_ms") is None and c.get("timed_out") is True
    )
    json_cells = [c for c in cells if c.get("format_kind") == FORMAT_STRICT_JSON]
    json_syn = sum(1 for c in json_cells if c.get("json_syntax_valid") is True)
    json_adm = sum(1 for c in json_cells if c.get("json_admitted") is True)
    useful = sum(1 for c in cells if c.get("semantically_useful") is True)
    exec_begin = sum(1 for c in cells if c.get("execution_could_begin") is True)
    rubric_scores = [
        int(c["rubric"]["rubric_score"])
        for c in cells
        if isinstance(c.get("rubric"), Mapping) and type(c["rubric"].get("rubric_score")) is int
    ]
    first_acts = [float(c["first_activity_ms"]) for c in cells if isinstance(c.get("first_activity_ms"), (int, float))]
    first_vis = [
        float(c["time_to_first_visible_answer_ms"])
        for c in cells
        if isinstance(c.get("time_to_first_visible_answer_ms"), (int, float))
    ]
    comp_ms = [float(c["completion_time_ms"]) for c in cells if isinstance(c.get("completion_time_ms"), (int, float))]

    return {
        "n_cells": n,
        "visible_answer_count": vis_count,
        "visible_answer_rate": round(vis_count / n, 4),
        "cap_stop_count": cap_count,
        "cap_stop_rate": round(cap_count / n, 4),
        "timeout_count": to_count,
        "timeout_rate": round(to_count / n, 4),
        "silent_reasoning_exhaustion_count": silent_exhaust,
        "dead_hang_count": dead_hang,
        "json_cells": len(json_cells),
        "json_syntax_valid_count": json_syn,
        "json_syntax_valid_rate": round(json_syn / len(json_cells), 4) if json_cells else None,
        "json_admitted_count": json_adm,
        "json_admitted_rate": round(json_adm / len(json_cells), 4) if json_cells else None,
        "semantically_useful_count": useful,
        "semantically_useful_rate": round(useful / n, 4),
        "execution_could_begin_count": exec_begin,
        "execution_could_begin_rate": round(exec_begin / n, 4),
        "mean_rubric_score": round(sum(rubric_scores) / len(rubric_scores), 3) if rubric_scores else None,
        "median_first_activity_ms": round(float(median(first_acts)), 3) if first_acts else None,
        "median_time_to_first_visible_answer_ms": round(float(median(first_vis)), 3) if first_vis else None,
        "median_completion_time_ms": round(float(median(comp_ms)), 3) if comp_ms else None,
    }


def _build_deadline_contrast_pairs(cells: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    short_by_key: dict[tuple[str, str, str, int], Mapping[str, Any]] = {}
    generous_by_key: dict[tuple[str, str, str, int], Mapping[str, Any]] = {}
    for cell in cells:
        k = (
            str(cell.get("case_id")),
            str(cell.get("effort")),
            str(cell.get("format_kind")),
            int(cell.get("trial", 1)),
        )
        if cell.get("cohort") == COHORT_DEADLINE_CONTRAST_1536 and cell.get("max_tokens") == 1536:
            short_by_key[k] = cell
        elif cell.get("cohort") == COHORT_FACTORIAL_SWEEP and cell.get("max_tokens") == 1536:
            generous_by_key[k] = cell

    pairs: list[dict[str, Any]] = []
    for k in sorted(short_by_key.keys() & generous_by_key.keys()):
        short_c = short_by_key[k]
        gen_c = generous_by_key[k]
        pairs.append(
            {
                "case_id": k[0],
                "effort": k[1],
                "format_kind": k[2],
                "trial": k[3],
                "timeout_150s": {
                    "timed_out": short_c.get("timed_out"),
                    "stop_reason": short_c.get("stop_reason"),
                    "visible_output_chars": short_c.get("visible_output_chars"),
                    "semantically_useful": short_c.get("semantically_useful"),
                    "execution_could_begin": short_c.get("execution_could_begin"),
                },
                "timeout_generous": {
                    "timeout_seconds": gen_c.get("timeout_seconds"),
                    "timed_out": gen_c.get("timed_out"),
                    "stop_reason": gen_c.get("stop_reason"),
                    "visible_output_chars": gen_c.get("visible_output_chars"),
                    "semantically_useful": gen_c.get("semantically_useful"),
                    "execution_could_begin": gen_c.get("execution_could_begin"),
                },
                "rescued_by_longer_deadline": (
                    not bool(short_c.get("semantically_useful")) and bool(gen_c.get("semantically_useful"))
                ),
                "converted_timeout_to_cap_stop": (
                    bool(short_c.get("timed_out")) and gen_c.get("stop_reason") == "length"
                ),
            }
        )
    return pairs


def _extract_study2_cell_from_case_dict(case_dict: Mapping[str, Any]) -> dict[str, Any]:
    extra = case_dict.get("extra") if isinstance(case_dict.get("extra"), Mapping) else {}
    stored = extra.get("study2_cell")
    if isinstance(stored, Mapping):
        return dict(stored)
    raise ValueError("Invalid Study 2 checkpoint payload: missing `extra.study2_cell`.")


def run_study2_reasoning(
    model: str = DEFAULT_STUDY2_MODEL,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    case_ids: Sequence[str] | None = None,
    control_case_ids: Sequence[str] | None = None,
    cases: Sequence[AdaptiveTaskSpec | WorkspaceCase | str] | None = None,
    cohorts: Sequence[str] | None = STUDY2_COHORTS,
    efforts: Sequence[str] = EFFORT_LEVELS,
    max_tokens_grid: Sequence[int] = GENERATION_CAPS,
    formats: Sequence[str] = FORMAT_KINDS,
    generous_timeout_seconds: float | None = None,
    run_calibration: bool = False,
    verify_exp6_db_path: Path | None = DB_PATH,
    trials: int = 1,
    seed: int = 42,
    temperature: float = 0.0,
    extra_options: Mapping[str, Any] | None = None,
    db_path: Path = EXP7_DB_PATH,
    out_dir: Path | None = None,
    persist: bool = True,
    run_id: str | None = None,
    export_blinded: bool | str | Path = False,
    collect_resources: bool = False,
    stream_fn: Callable[..., Any] | None = None,
    model_fn: Callable[..., Any] | None = None,
    scorer_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Execute Study 2 diagnostic cohorts on public `dev` tasks with checkpoint resume."""
    active_cohorts = tuple(cohorts) if cohorts is not None else STUDY2_COHORTS
    for cohort in active_cohorts:
        if cohort not in STUDY2_COHORTS:
            raise ValueError(f"Unsupported Study 2 cohort: {cohort!r}")
    for effort in efforts:
        if effort not in EFFORT_LEVELS:
            raise ValueError(f"Unsupported reasoning effort: {effort!r}")
    for fmt in formats:
        if fmt not in FORMAT_KINDS:
            raise ValueError(f"Unsupported format_kind: {fmt!r}")
    if trials < 1:
        raise ValueError("trials must be >= 1")

    explicit_case_objs: list[AdaptiveTaskSpec | WorkspaceCase] | None = None
    inferred_case_ids = case_ids
    if cases is not None:
        str_ids = [item for item in cases if isinstance(item, str)]
        obj_items = [item for item in cases if not isinstance(item, str)]
        if str_ids and inferred_case_ids is None:
            inferred_case_ids = str_ids
        if obj_items:
            explicit_case_objs = obj_items
            if inferred_case_ids is None and not str_ids:
                inferred_case_ids = [item.id for item in obj_items]

    core_ids = tuple(inferred_case_ids) if inferred_case_ids is not None else DEFAULT_CORE_CASE_IDS
    replay_ids = (
        tuple(control_case_ids)
        if control_case_ids is not None
        else (tuple(inferred_case_ids) if inferred_case_ids is not None else DEFAULT_REPLAY_CASE_IDS)
    )

    core_cases = (
        resolve_study2_cases(core_ids, explicit_cases=explicit_case_objs)
        if any(c in active_cohorts for c in (COHORT_DEADLINE_CONTRAST_1536, COHORT_FACTORIAL_SWEEP))
        else []
    )
    replay_cases = (
        resolve_study2_cases(replay_ids, explicit_cases=explicit_case_objs)
        if COHORT_CONTROL_EXP6_REPLAY in active_cohorts
        else []
    )

    merged_options = {**DEFAULT_STUDY2_EXTRA_OPTIONS, **(dict(extra_options) if extra_options else {})}

    exp6_verification = (
        verify_exp6_high_effort_traces(verify_exp6_db_path) if verify_exp6_db_path is not None else None
    )

    calibration: dict[str, Any] | None = None
    if run_calibration:
        calibration = calibrate_context_and_deadline(
            model,
            base_url=base_url,
            seed=seed,
            temperature=temperature,
            extra_options=merged_options,
            stream_fn=stream_fn,
            model_fn=model_fn,
        )

    effective_generous_timeout = (
        float(generous_timeout_seconds)
        if generous_timeout_seconds is not None
        else (
            float(calibration["generous_timeout_seconds"])
            if calibration is not None
            else DEFAULT_GENEROUS_TIMEOUT_SECONDS
        )
    )

    # Build deterministic planned cell schedule (grouped by num_ctx=8192 first, then num_ctx=16384).
    planned_cells: list[dict[str, Any]] = []
    for trial_idx in range(1, trials + 1):
        trial_seed = seed + (trial_idx - 1)
        if COHORT_CONTROL_EXP6_REPLAY in active_cohorts and FORMAT_STRICT_JSON in formats:
            for case in replay_cases:
                for effort in efforts:
                    planned_cells.append(
                        {
                            "cohort": COHORT_CONTROL_EXP6_REPLAY,
                            "case": case,
                            "format_kind": FORMAT_STRICT_JSON,
                            "effort": effort,
                            "max_tokens": int(exp6_engine.DESIGNER_TOKEN_CAP),
                            "num_ctx": EXP6_NUM_CTX,
                            "timeout_seconds": EXP6_PLANNING_TIMEOUT_SECONDS,
                            "trial": trial_idx,
                            "seed": trial_seed,
                        }
                    )
        if COHORT_DEADLINE_CONTRAST_1536 in active_cohorts:
            for case in core_cases:
                for effort in efforts:
                    for fmt in formats:
                        planned_cells.append(
                            {
                                "cohort": COHORT_DEADLINE_CONTRAST_1536,
                                "case": case,
                                "format_kind": fmt,
                                "effort": effort,
                                "max_tokens": 1536,
                                "num_ctx": STUDY2_NUM_CTX,
                                "timeout_seconds": EXP6_PLANNING_TIMEOUT_SECONDS,
                                "trial": trial_idx,
                                "seed": trial_seed,
                            }
                        )
        if COHORT_FACTORIAL_SWEEP in active_cohorts:
            for case in core_cases:
                for effort in efforts:
                    for cap in max_tokens_grid:
                        for fmt in formats:
                            planned_cells.append(
                                {
                                    "cohort": COHORT_FACTORIAL_SWEEP,
                                    "case": case,
                                    "format_kind": fmt,
                                    "effort": effort,
                                    "max_tokens": int(cap),
                                    "num_ctx": STUDY2_NUM_CTX,
                                    "timeout_seconds": effective_generous_timeout,
                                    "trial": trial_idx,
                                    "seed": trial_seed,
                                }
                            )

    protocol_pin = {
        "experiment": STUDY2_EXPERIMENT_ID,
        "model": model,
        "cohorts": list(active_cohorts),
        "core_case_ids": [c.id for c in core_cases],
        "replay_case_ids": [c.id for c in replay_cases],
        "efforts": list(efforts),
        "max_tokens_grid": [int(x) for x in max_tokens_grid],
        "formats": list(formats),
        "generous_timeout_seconds": effective_generous_timeout,
        "trials": trials,
        "seed": seed,
        "temperature": temperature,
        "extra_options": merged_options,
    }
    manifest_hash = sha256(canonical_json(protocol_pin))
    effective_run_id = run_id or uuid.uuid4().hex[:12]
    target_db_path = Path(db_path)

    saved_by_key: dict[str, dict[str, Any]] = {}
    if persist and target_db_path.is_file():
        loaded = load_case_checkpoints(
            effective_run_id,
            db_path=target_db_path,
            expected_manifest_hash=manifest_hash,
        )
        for payload in loaded:
            extra = payload.get("extra") if isinstance(payload.get("extra"), Mapping) else {}
            ck = extra.get("cell_key")
            if isinstance(ck, str):
                saved_by_key[ck] = payload

    resources_before = capture_resources()
    case_results: list[CaseResult] = []
    study2_cells: list[dict[str, Any]] = []

    for spec in planned_cells:
        case = spec["case"]
        cohort = spec["cohort"]
        fmt = spec["format_kind"]
        effort = spec["effort"]
        cap = spec["max_tokens"]
        ctx = spec["num_ctx"]
        timeout_s = spec["timeout_seconds"]
        trial_idx = spec["trial"]
        trial_seed = spec["seed"]

        ck = _cell_key(
            cohort=cohort,
            case_id=case.id,
            format_kind=fmt,
            effort=effort,
            max_tokens=cap,
            num_ctx=ctx,
            timeout_seconds=timeout_s,
            trial=trial_idx,
        )
        if ck in saved_by_key:
            restored_payload = deepcopy(saved_by_key[ck])
            cell_record = _extract_study2_cell_from_case_dict(restored_payload)
            cell_record["resumed_from_checkpoint"] = True
            study2_cells.append(cell_record)
            case_results.append(CaseResult(**{
                field_name: restored_payload.get(field_name)
                for field_name in CaseResult.__dataclass_fields__
            }))
            continue

        prompt_text, prompt_meta = build_study2_prompt(case, fmt)
        cfg = ModelConfig(
            model=model,
            provider="ollama",
            base_url=base_url,
            temperature=temperature,
            max_tokens=cap,
            num_ctx=ctx,
            timeout_seconds=timeout_s,
            seed=trial_seed,
            stream=True,
            reasoning_effort=effort,
            extra_options=dict(merged_options),
        )
        messages = [{"role": "user", "content": prompt_text}]

        recorder = EventRecorder()
        root_evt = recorder.emit(
            "input",
            "Study 2 diagnostic planning input",
            data={
                "case_id": case.id,
                "split": case.split,
                "cohort": cohort,
                "format_kind": fmt,
                "diagnostic_matched_context": True,
                "prompt_sha256": prompt_meta["prompt_sha256"],
                "sources_sha256": prompt_meta["sources_sha256"],
            },
        )
        req_evt = recorder.emit(
            "model_request",
            "diagnostic_planner request",
            parent_event_id=root_evt["event_id"],
            agent_id="diagnostic_planner",
            model_id=model,
            data={
                "role": "planner",
                "config": cfg.to_dict(),
                "prompt_sha256": prompt_meta["prompt_sha256"],
            },
        )

        diag = call_diagnostic_streaming(
            cfg,
            messages,
            stream_fn=stream_fn,
            model_fn=model_fn,
            collect_resources=collect_resources,
        )
        # Verify CoT non-collection invariant unconditionally.
        assert diag["thinking_content_collected"] is False

        rubric = score_study2_plan(
            case,
            diag["visible_output_text"],
            format_kind=fmt,
            scorer_fn=scorer_fn,
        )
        rubric_dict = rubric.to_dict()

        resp_evt = recorder.emit(
            "model_response",
            "diagnostic_planner response",
            parent_event_id=req_evt["event_id"],
            agent_id="diagnostic_planner",
            model_id=model,
            ok=diag["ok"],
            duration_ms=diag["completion_time_ms"],
            data={
                "role": "orchestrator",
                "ok": diag["ok"],
                "input_tokens": diag["input_tokens"],
                "output_tokens": diag["output_tokens"],
                "reasoning_tokens": diag["reasoning_tokens"],
                "thinking_content_collected": False,
                "first_activity_ms": diag["first_activity_ms"],
                "time_to_first_visible_answer_ms": diag["time_to_first_visible_answer_ms"],
                "completion_time_ms": diag["completion_time_ms"],
                "stop_reason": diag["stop_reason"],
                "timed_out": diag["timed_out"],
                "error_type": diag["error_type"],
                "visible_output_chars": diag["visible_output_chars"],
            },
        )
        recorder.emit(
            "result",
            "Study 2 plan rubric scored",
            parent_event_id=resp_evt["event_id"],
            ok=rubric.semantically_useful,
            data=rubric_dict,
        )

        cell_record = {
            "cell_id": ck,
            "cell_key": ck,
            "cohort": cohort,
            "case_id": case.id,
            "split": case.split,
            "title": case.title,
            "category": case.category,
            "task": case.task,
            "editable_files": list(case.editable_files),
            "public_files": sorted(case.agent_files),
            "format_kind": fmt,
            "diagnostic_matched_context": True,
            "context_note": prompt_meta["context_note"],
            "effort": effort,
            "reasoning_effort": effort,
            "max_tokens": cap,
            "num_ctx": ctx,
            "timeout_seconds": timeout_s,
            "trial": trial_idx,
            "seed": trial_seed,
            "prompt_sha256": prompt_meta["prompt_sha256"],
            "sources_sha256": prompt_meta["sources_sha256"],
            "requested_settings": diag["requested_settings"],
            "effective_provider_request": diag["effective_provider_request"],
            "cap_silently_clipped": diag["cap_silently_clipped"],
            "ok": diag["ok"],
            "has_visible_answer": diag["visible_output_chars"] > 0,
            "first_activity_ms": diag["first_activity_ms"],
            "time_to_first_visible_answer_ms": diag["time_to_first_visible_answer_ms"],
            "completion_time_ms": diag["completion_time_ms"],
            "completion_ms": diag["completion_time_ms"],
            "thinking_content_collected": False,
            "saw_thinking_activity": diag["saw_thinking_activity"],
            "reasoning_tokens": diag["reasoning_tokens"],
            "input_tokens": diag["input_tokens"],
            "output_tokens": diag["output_tokens"],
            "visible_output": diag["visible_output_text"],
            "visible_output_text": diag["visible_output_text"],
            "visible_output_chars": diag["visible_output_chars"],
            "visible_output_bytes": diag["visible_output_bytes"],
            "stop_reason": diag["stop_reason"],
            "error": diag["error"],
            "error_type": diag["error_type"],
            "timed_out": diag["timed_out"],
            "load_duration_ms": diag["load_duration_ms"],
            "prompt_tps": diag["prompt_tps"],
            "eval_tps": diag["eval_tps"],
            "peak_vram_mib": diag["peak_vram_mib"],
            "peak_system_ram_mb": diag["peak_system_ram_mb"],
            "resident_models": diag["resident_models"],
            "rubric": rubric_dict,
            "rubric_score": rubric.rubric_score,
            "json_syntax_valid": rubric.json_syntax_valid,
            "json_admitted": rubric.json_admitted,
            "semantically_useful": rubric.semantically_useful,
            "execution_could_begin": rubric.execution_could_begin,
            "resumed_from_checkpoint": False,
        }

        strategy_name = _cell_strategy_name(cohort, fmt, effort, cap)
        failure_attr = classify_failure(
            verified_success=rubric.semantically_useful,
            error_type="timeout" if diag["timed_out"] else diag["error_type"],
            syntax_valid=rubric.json_syntax_valid,
            evidence={
                "context_truncation": diag["cap_silently_clipped"],
                "incorrect_decomposition": not rubric.semantically_useful and not diag["timed_out"],
            },
            evidence_refs=[resp_evt["event_id"]],
        ).to_dict()

        call_metric_row = {
            "role": "orchestrator",
            "provider": "ollama",
            "model": model,
            "ok": diag["ok"],
            "input_tokens": diag["input_tokens"],
            "output_tokens": diag["output_tokens"],
            "reasoning_tokens": diag["reasoning_tokens"],
            "latency_ms": diag["completion_time_ms"],
            "load_duration_ms": diag["load_duration_ms"],
            "prompt_tps": diag["prompt_tps"],
            "eval_tps": diag["eval_tps"],
            "stop_reason": diag["stop_reason"],
            "error_type": diag["error_type"],
        }

        case_res = CaseResult(
            case_id=case.id,
            split=case.split,
            strategy=strategy_name,
            trial=trial_idx,
            task_success=rubric.semantically_useful,
            syntax_valid=rubric.json_syntax_valid,
            tool_execution_ok=rubric.execution_could_begin,
            failure_category=None if rubric.semantically_useful else failure_attr["primary_cause"],
            orchestrator_input_tokens=diag["input_tokens"],
            orchestrator_output_tokens=diag["output_tokens"],
            orchestrator_latency_ms=diag["completion_time_ms"],
            duration_ms=diag["completion_time_ms"],
            cost_usd=0.0,
            validation=rubric_dict,
            events=recorder.events,
            extra={
                "cell_id": ck,
                "cell_key": ck,
                "cohort": cohort,
                "format_kind": fmt,
                "effort": effort,
                "reasoning_effort": effort,
                "max_tokens": cap,
                "num_ctx": ctx,
                "timeout_seconds": timeout_s,
                "diagnostic_matched_context": True,
                "has_visible_answer": diag["visible_output_chars"] > 0,
                "visible_output": diag["visible_output_text"],
                "visible_output_chars": diag["visible_output_chars"],
                "first_activity_ms": diag["first_activity_ms"],
                "time_to_first_visible_answer_ms": diag["time_to_first_visible_answer_ms"],
                "completion_ms": diag["completion_time_ms"],
                "input_tokens": diag["input_tokens"],
                "output_tokens": diag["output_tokens"],
                "stop_reason": diag["stop_reason"],
                "error_type": diag["error_type"],
                "cap_silently_clipped": diag["cap_silently_clipped"],
                "rubric": rubric_dict,
                "rubric_score": rubric.rubric_score,
                "json_syntax_valid": rubric.json_syntax_valid,
                "json_admitted": rubric.json_admitted,
                "semantically_useful": rubric.semantically_useful,
                "execution_could_begin": rubric.execution_could_begin,
                "study2_cell": cell_record,
            },
            model_metrics={"calls": [call_metric_row], "total_model_calls": 1},
            hardware_telemetry=diag["hardware_telemetry"] or {},
            orchestration_metrics={
                "orchestrator_model_calls": 1,
                "worker_model_calls": 0,
                "verifier_model_calls": 0,
                "orchestrator_input_tokens": diag["input_tokens"],
                "orchestrator_output_tokens": diag["output_tokens"],
            },
            failure_attribution=failure_attr,
        )

        if persist:
            save_case_checkpoint(
                effective_run_id,
                case_res,
                db_path=target_db_path,
                cell_key=ck,
                manifest_hash=manifest_hash,
            )

        study2_cells.append(cell_record)
        case_results.append(case_res)

    resources_after = capture_resources()

    cohort_summaries = {
        cohort: _summarize_study2_cells([c for c in study2_cells if c["cohort"] == cohort])
        for cohort in active_cohorts
    }
    factorial_grid_summary: dict[str, dict[str, Any]] = {}
    for effort in efforts:
        for cap in max_tokens_grid:
            for fmt in formats:
                sub = [
                    c
                    for c in study2_cells
                    if c["cohort"] == COHORT_FACTORIAL_SWEEP
                    and c["effort"] == effort
                    and c["max_tokens"] == int(cap)
                    and c["format_kind"] == fmt
                ]
                if sub:
                    factorial_grid_summary[f"{effort}|cap_{int(cap)}|{fmt}"] = _summarize_study2_cells(sub)

    deadline_contrast_pairs = _build_deadline_contrast_pairs(study2_cells)

    run_record = make_run_record(
        experiment=STUDY2_EXPERIMENT_ID,
        config={
            **protocol_pin,
            "manifest_hash": manifest_hash,
            "thinking_content_collected": False,
        },
        case_results=case_results,
        resources_before=resources_before,
        resources_after=resources_after,
        status="completed",
        run_id=effective_run_id,
    )
    run_record["study2_cells"] = study2_cells
    run_record["cells"] = study2_cells
    run_record["cohort_summaries"] = cohort_summaries
    run_record["factorial_grid_summary"] = factorial_grid_summary
    run_record["deadline_contrast_pairs"] = deadline_contrast_pairs
    run_record["exp6_verification"] = exp6_verification
    run_record["calibration"] = calibration

    effective_out_dir = (
        out_dir
        if out_dir is not None
        else (
            EXP7_RUNS_DIR
            if target_db_path.resolve() == EXP7_DB_PATH.resolve()
            else target_db_path.parent / "raw" / "runs"
        )
    )
    if persist:
        save_run(run_record, db_path=target_db_path)
        export_path = export_run_json(run_record, out_dir=effective_out_dir)
        run_record["export_path"] = str(export_path)

    if export_blinded:
        blinded_packet, secret_key_map = prepare_blinded_review_packet(run_record)
        if isinstance(export_blinded, (str, Path)):
            pkt_path = Path(export_blinded)
            key_path = pkt_path.with_name(f"{pkt_path.stem}.key_map.json")
        else:
            pkt_path = effective_out_dir / f"{effective_run_id}_blinded_packet.json"
            key_path = effective_out_dir / f"{effective_run_id}_blinded_key_map.json"
        pkt_path.parent.mkdir(parents=True, exist_ok=True)
        pkt_path.write_text(json.dumps(blinded_packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        key_path.write_text(json.dumps(secret_key_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        run_record["blinded_packet_path"] = str(pkt_path)
        run_record["blinded_key_map_path"] = str(key_path)

    return run_record


def run_study2(
    model: str = DEFAULT_STUDY2_MODEL,
    *,
    cohorts: Sequence[str] | None = None,
    cases: Sequence[AdaptiveTaskSpec | WorkspaceCase | str] | None = None,
    case_ids: Sequence[str] | None = None,
    control_case_ids: Sequence[str] | None = None,
    efforts: Sequence[str] | None = None,
    reasoning_efforts: Sequence[str] | None = None,
    caps: Sequence[int] | None = None,
    max_tokens_list: Sequence[int] | None = None,
    max_tokens_grid: Sequence[int] | None = None,
    formats: Sequence[str] | None = None,
    timeouts: Sequence[int | float] | None = None,
    generous_timeout_seconds: float | None = None,
    run_id: str | None = None,
    export_blinded: bool | str | Path = False,
    db_path: Path = EXP7_DB_PATH,
    persist: bool = True,
    resume: bool = False,  # noqa: ARG001 - checkpoint resume is enabled automatically via `run_id`
    **kwargs: Any,
) -> dict[str, Any]:
    """CLI-compatible entrypoint delegating to `run_study2_reasoning`."""
    resolved_efforts = efforts or reasoning_efforts or EFFORT_LEVELS
    resolved_caps = max_tokens_grid or caps or max_tokens_list or GENERATION_CAPS
    resolved_formats = formats or FORMAT_KINDS
    resolved_timeout = generous_timeout_seconds
    if resolved_timeout is None and timeouts:
        numeric = [float(t) for t in timeouts if float(t) > EXP6_PLANNING_TIMEOUT_SECONDS]
        if numeric:
            resolved_timeout = max(numeric)
    supported_extra = {
        k: v
        for k, v in kwargs.items()
        if k
        in {
            "base_url",
            "run_calibration",
            "verify_exp6_db_path",
            "trials",
            "seed",
            "temperature",
            "extra_options",
            "out_dir",
            "collect_resources",
            "stream_fn",
            "model_fn",
            "scorer_fn",
        }
    }
    return run_study2_reasoning(
        model,
        cohorts=cohorts,
        cases=cases,
        case_ids=case_ids,
        control_case_ids=control_case_ids,
        efforts=resolved_efforts,
        max_tokens_grid=resolved_caps,
        formats=resolved_formats,
        generous_timeout_seconds=resolved_timeout,
        run_id=run_id,
        export_blinded=export_blinded,
        db_path=db_path,
        persist=persist,
        **supported_extra,
    )


execute_study2 = run_study2


def resume_study2(run_id: str, *, db_path: Path = EXP7_DB_PATH, **kwargs: Any) -> dict[str, Any]:
    """Resume an interrupted Study 2 run by `run_id` from `db_path` checkpoints."""
    return run_study2(run_id=run_id, db_path=db_path, resume=True, **kwargs)


# ---------------------------------------------------------------------------
# 5. Blinded Reviewer Packet & Score Merger
# ---------------------------------------------------------------------------


_FENCE_STRIP_RE = re.compile(r"^\s*```(?:json|markdown|md|text)?\s*|\s*```\s*$", re.IGNORECASE)


def render_format_neutral_plan(visible_text: str, format_kind: str) -> str:
    """Render either `strict_json` or `natural_language` plans into uniform plain text."""
    stripped = (visible_text or "").strip()
    if not stripped:
        return ""

    if format_kind == FORMAT_STRICT_JSON:
        parsed: dict[str, Any] | None = None
        try:
            parsed, _ = decode_final_object(stripped)
        except (ValueError, TypeError, RecursionError, FinalOnlyToolCall):
            try:
                candidate = json.loads(_FENCE_STRIP_RE.sub("", stripped))
                if isinstance(candidate, dict):
                    parsed = candidate
            except ValueError:
                parsed = None

        if isinstance(parsed, Mapping):
            lines: list[str] = ["Plan Proposal:"]
            rationale = parsed.get("rationale")
            pattern = parsed.get("selected_pattern")
            if isinstance(rationale, str) and rationale.strip():
                lines.append(f"Approach: {rationale.strip()}")
            elif isinstance(pattern, str) and pattern.strip():
                lines.append(f"Approach: {pattern.replace('_', ' ')} workflow.")

            raw_nodes = parsed.get("nodes") if isinstance(parsed.get("nodes"), list) else []
            nodes = [n for n in raw_nodes if isinstance(n, Mapping)]
            if nodes:
                lines.append("Steps and Ownership:")
                for idx, node in enumerate(nodes, start=1):
                    title = node.get("title") or node.get("role") or f"Step {idx}"
                    resp = str(node.get("responsibility") or "").strip()
                    writes = [str(x) for x in (node.get("write_scope") or []) if isinstance(x, str)]
                    reads = [str(x) for x in (node.get("read_scope") or []) if isinstance(x, str)]
                    deps = [str(x) for x in (node.get("depends_on") or []) if isinstance(x, str)]
                    checks = [str(x) for x in (node.get("acceptance_checks") or []) if isinstance(x, str)]
                    parts = [f"{idx}. [{title}] {resp}".rstrip()]
                    if writes:
                        parts.append(f"Editable targets: {', '.join(writes)}.")
                    if reads:
                        parts.append(f"Inspect files: {', '.join(reads)}.")
                    if deps:
                        parts.append(f"Depends on earlier step(s): {', '.join(deps)}.")
                    if checks:
                        parts.append(f"Verification checks: {', '.join(checks)}.")
                    lines.append(" ".join(parts))

            handoffs = parsed.get("handoff_artifacts") if isinstance(parsed.get("handoff_artifacts"), list) else []
            valid_handoffs = [h for h in handoffs if isinstance(h, Mapping)]
            if valid_handoffs:
                lines.append("Coordination and Integration:")
                for h in valid_handoffs:
                    prod = h.get("producer_node_id", "upstream")
                    cons = ", ".join(str(c) for c in (h.get("consumer_node_ids") or []))
                    kind = str(h.get("artifact_type") or "artifact").replace("_", " ")
                    lines.append(f"- Pass {kind} from {prod} to {cons or 'downstream'}.")

            rules = [
                *(r for r in (parsed.get("conditional_rules") or []) if isinstance(r, Mapping)),
                *(r for r in (parsed.get("recovery_rules") or []) if isinstance(r, Mapping)),
            ]
            if rules:
                lines.append("Contingency and Recovery:")
                for r in rules:
                    trig = str(r.get("trigger") or "issue").replace("_", " ")
                    act = str(r.get("action") or r.get("activate_node_ids") or "adapt").replace("_", " ")
                    lines.append(f"- When {trig}: {act}.")
            return "\n".join(lines)

    cleaned = _FENCE_STRIP_RE.sub("", stripped).strip()
    if cleaned.upper().startswith("FINAL "):
        cleaned = cleaned[6:].strip()
    return f"Plan Proposal:\n{cleaned}"


def _extract_study2_cells_from_record(study2_record: Mapping[str, Any]) -> list[dict[str, Any]]:
    if isinstance(study2_record.get("study2_cells"), list):
        return [dict(c) for c in study2_record["study2_cells"] if isinstance(c, Mapping)]
    if isinstance(study2_record.get("cells"), list):
        return [dict(c) for c in study2_record["cells"] if isinstance(c, Mapping)]
    extracted: list[dict[str, Any]] = []
    for case_item in study2_record.get("cases") or []:
        if isinstance(case_item, Mapping):
            extracted.append(_extract_study2_cell_from_case_dict(case_item))
    return extracted


def prepare_blinded_review_packet(
    study2_record: Mapping[str, Any],
    *,
    seed: int = 20261214,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create a metadata-free blinded review packet and its secret unblinding key map."""
    cells = _extract_study2_cells_from_record(study2_record)

    reviewable: list[dict[str, Any]] = []
    empty_cells: list[dict[str, Any]] = []
    for cell in cells:
        vis_text = str(cell.get("visible_output_text") or "")
        if vis_text.strip():
            reviewable.append(cell)
        else:
            empty_cells.append(cell)

    rng = random.Random(seed)
    shuffled_reviewable = list(reviewable)
    rng.shuffle(shuffled_reviewable)
    shuffled_empty = list(empty_cells)
    rng.shuffle(shuffled_empty)

    blinded_items: list[dict[str, Any]] = []
    secret_mapping: dict[str, dict[str, Any]] = {}

    for idx, cell in enumerate(shuffled_reviewable, start=1):
        blind_id = f"BLIND-{idx:03d}"
        neutral_plan = render_format_neutral_plan(
            str(cell.get("visible_output_text") or ""),
            str(cell.get("format_kind") or FORMAT_NATURAL_LANGUAGE),
        )
        blinded_items.append(
            {
                "blind_id": blind_id,
                "case_id": str(cell["case_id"]),
                "task": str(cell.get("task") or ""),
                "editable_files": list(cell.get("editable_files") or []),
                "public_files": list(cell.get("public_files") or []),
                "plan_text": neutral_plan,
            }
        )
        secret_mapping[blind_id] = {
            "cell_key": cell["cell_key"],
            "case_id": cell["case_id"],
            "cohort": cell["cohort"],
            "format_kind": cell["format_kind"],
            "effort": cell["effort"],
            "max_tokens": cell["max_tokens"],
            "num_ctx": cell["num_ctx"],
            "timeout_seconds": cell["timeout_seconds"],
            "trial": cell.get("trial", 1),
            "stop_reason": cell.get("stop_reason"),
            "timed_out": cell.get("timed_out"),
            "semantically_useful": cell.get("semantically_useful"),
            "json_admitted": cell.get("json_admitted"),
        }

    blinded_empty: list[dict[str, Any]] = []
    secret_empty: dict[str, dict[str, Any]] = {}
    for idx, cell in enumerate(shuffled_empty, start=1):
        empty_id = f"EMPTY-{idx:03d}"
        blinded_empty.append(
            {
                "unreviewable_id": empty_id,
                "case_id": str(cell["case_id"]),
                "reason": "empty_visible_output",
            }
        )
        secret_empty[empty_id] = {
            "cell_key": cell["cell_key"],
            "case_id": cell["case_id"],
            "cohort": cell["cohort"],
            "format_kind": cell["format_kind"],
            "effort": cell["effort"],
            "max_tokens": cell["max_tokens"],
            "num_ctx": cell["num_ctx"],
            "timeout_seconds": cell["timeout_seconds"],
            "trial": cell.get("trial", 1),
            "stop_reason": cell.get("stop_reason"),
            "timed_out": cell.get("timed_out"),
        }

    blinded_packet = {
        "protocol": "study2_blinded_plan_review_v1",
        "instructions": (
            "Score each plan independently against the public task and editable files using the six "
            "boolean rubric criteria plus `overall_useful` (bool) and brief `notes` (str)."
        ),
        "rubric_criteria": list(RUBRIC_CRITERIA),
        "required_item_fields": [*RUBRIC_CRITERIA, "overall_useful", "notes"],
        "reviewable_count": len(blinded_items),
        "empty_unreviewable_count": len(blinded_empty),
        "items": blinded_items,
        "empty_unreviewable": blinded_empty,
    }
    secret_key_map = {
        "protocol": "study2_blinded_key_map_v1",
        "shuffle_seed": seed,
        "run_id": study2_record.get("run_id"),
        "mapping": secret_mapping,
        "empty_unreviewable": secret_empty,
    }
    return blinded_packet, secret_key_map


def merge_blinded_review_scores(
    study2_record: Mapping[str, Any],
    key_map: Mapping[str, Any],
    reviewer_items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Validate blinded reviewer ratings, unblind via `key_map`, and compute usefulness & agreement."""
    mapping = key_map.get("mapping")
    if not isinstance(mapping, Mapping):
        raise ValueError("key_map must contain a `mapping` object")

    seen_ids: set[str] = set()
    validated_by_cell_key: dict[str, dict[str, Any]] = {}

    for item in reviewer_items:
        if not isinstance(item, Mapping):
            raise ValueError("Each reviewer item must be a dict")
        blind_id = item.get("blind_id")
        if not isinstance(blind_id, str) or blind_id not in mapping:
            raise ValueError(f"Unknown or missing blind_id: {blind_id!r}")
        if blind_id in seen_ids:
            raise ValueError(f"Duplicate reviewer entry for blind_id: {blind_id!r}")
        seen_ids.add(blind_id)

        criteria_dict: dict[str, bool] = {}
        for crit in RUBRIC_CRITERIA:
            val = item.get(crit)
            if type(val) is not bool:
                raise ValueError(f"Reviewer item {blind_id} criterion {crit!r} must be a bool")
            criteria_dict[crit] = val

        overall_useful = item.get("overall_useful")
        if type(overall_useful) is not bool:
            raise ValueError(f"Reviewer item {blind_id} `overall_useful` must be a bool")

        notes = item.get("notes")
        if not isinstance(notes, str):
            raise ValueError(f"Reviewer item {blind_id} `notes` must be a str")

        target_meta = mapping[blind_id]
        validated_by_cell_key[str(target_meta["cell_key"])] = {
            "blind_id": blind_id,
            "status": "reviewed",
            "criteria": criteria_dict,
            "blinded_rubric_score": sum(1 for v in criteria_dict.values() if v),
            "overall_useful": overall_useful,
            "useful": overall_useful,
            "notes": notes,
        }

    missing_ids = sorted(set(mapping.keys()) - seen_ids)
    if missing_ids:
        raise ValueError(f"Missing reviewer scores for blind_id(s): {missing_ids}")

    merged = deepcopy(dict(study2_record))
    cells = _extract_study2_cells_from_record(merged)

    reviewed_agreements: list[bool] = []
    all_cell_agreements: list[bool] = []
    criterion_agreements: dict[str, list[bool]] = {c: [] for c in RUBRIC_CRITERIA}

    for cell in cells:
        ck = str(cell["cell_key"])
        auto_useful = bool(cell.get("semantically_useful"))
        auto_rubric = cell.get("rubric") if isinstance(cell.get("rubric"), Mapping) else {}
        if ck in validated_by_cell_key:
            rev = deepcopy(validated_by_cell_key[ck])
            agrees = rev["overall_useful"] == auto_useful
            rev["agrees_with_automated_useful"] = agrees
            cell["blinded_id"] = rev["blind_id"]
            cell["blinded_reviewer_useful"] = rev["overall_useful"]
            cell["blinded_review"] = rev
            reviewed_agreements.append(agrees)
            all_cell_agreements.append(agrees)
            for crit in RUBRIC_CRITERIA:
                if type(auto_rubric.get(crit)) is bool:
                    criterion_agreements[crit].append(rev["criteria"][crit] == auto_rubric[crit])
        else:
            agrees = False == auto_useful
            cell["blinded_id"] = None
            cell["blinded_reviewer_useful"] = False
            cell["blinded_review"] = {
                "blind_id": None,
                "status": "empty_unreviewable",
                "criteria": dict.fromkeys(RUBRIC_CRITERIA, False),
                "blinded_rubric_score": 0,
                "overall_useful": False,
                "useful": False,
                "notes": "Empty visible output (unreviewable).",
                "agrees_with_automated_useful": agrees,
            }
            all_cell_agreements.append(agrees)

    merged["study2_cells"] = cells
    merged["cells"] = cells

    # Also sync `cases[].extra.study2_cell` if present.
    if isinstance(merged.get("cases"), list):
        by_ck = {str(c["cell_key"]): c for c in cells}
        for case_item in merged["cases"]:
            if isinstance(case_item, dict) and isinstance(case_item.get("extra"), dict):
                ck = case_item["extra"].get("cell_key")
                if ck in by_ck:
                    case_item["extra"]["study2_cell"] = by_ck[ck]
                    case_item["extra"]["blinded_id"] = by_ck[ck]["blinded_id"]
                    case_item["extra"]["blinded_reviewer_useful"] = by_ck[ck]["blinded_reviewer_useful"]
                    case_item["extra"]["blinded_review"] = by_ck[ck]["blinded_review"]

    def _group_usefulness(sub: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        n_total = len(sub)
        rev_sub = [c for c in sub if c["blinded_review"]["status"] == "reviewed"]
        n_rev = len(rev_sub)
        n_useful = sum(1 for c in sub if c["blinded_review"]["overall_useful"] is True)
        scores = [int(c["blinded_review"]["blinded_rubric_score"]) for c in sub]
        return {
            "n_total": n_total,
            "n_reviewed": n_rev,
            "n_empty_unreviewable": n_total - n_rev,
            "n_useful": n_useful,
            "useful_rate_over_total": round(n_useful / n_total, 4) if n_total else None,
            "useful_rate_over_reviewed": round(n_useful / n_rev, 4) if n_rev else None,
            "mean_blinded_rubric_score": round(sum(scores) / len(scores), 3) if scores else None,
        }

    by_effort = {
        eff: _group_usefulness([c for c in cells if c.get("effort") == eff])
        for eff in sorted({str(c.get("effort")) for c in cells})
    }
    by_cap = {
        str(cap): _group_usefulness([c for c in cells if c.get("max_tokens") == cap])
        for cap in sorted({int(c["max_tokens"]) for c in cells if type(c.get("max_tokens")) is int})
    }
    by_format = {
        fmt: _group_usefulness([c for c in cells if c.get("format_kind") == fmt])
        for fmt in sorted({str(c.get("format_kind")) for c in cells})
    }
    by_effort_cap_format: dict[str, dict[str, Any]] = {}
    combos = sorted(
        {(str(c.get("effort")), int(c["max_tokens"]), str(c.get("format_kind"))) for c in cells}
    )
    for eff, cap, fmt in combos:
        sub = [
            c
            for c in cells
            if c.get("effort") == eff and c.get("max_tokens") == cap and c.get("format_kind") == fmt
        ]
        by_effort_cap_format[f"{eff}|cap_{cap}|{fmt}"] = _group_usefulness(sub)

    merged["blinded_review_summary"] = {
        "reviewed_count": len(validated_by_cell_key),
        "empty_unreviewable_count": len(cells) - len(validated_by_cell_key),
        "total_cells": len(cells),
        "automated_agreement_rate_reviewed": (
            round(sum(reviewed_agreements) / len(reviewed_agreements), 4)
            if reviewed_agreements
            else None
        ),
        "automated_agreement_rate_all_cells": (
            round(sum(all_cell_agreements) / len(all_cell_agreements), 4)
            if all_cell_agreements
            else None
        ),
        "criterion_agreement_rates": {
            crit: (round(sum(vals) / len(vals), 4) if vals else None)
            for crit, vals in criterion_agreements.items()
        },
        "by_effort": by_effort,
        "by_max_tokens": by_cap,
        "by_format_kind": by_format,
        "by_effort_cap_format": by_effort_cap_format,
    }
    return merged


__all__ = [
    "COHORT_CONTROL_EXP6_REPLAY",
    "COHORT_DEADLINE_CONTRAST_1536",
    "COHORT_FACTORIAL_SWEEP",
    "DEFAULT_GENEROUS_TIMEOUT_SECONDS",
    "DEFAULT_STUDY2_EXTRA_OPTIONS",
    "DEFAULT_STUDY2_MODEL",
    "DIAGNOSTIC_SOURCE_DELIMITER_END",
    "DIAGNOSTIC_SOURCE_DELIMITER_START",
    "EFFORT_LEVELS",
    "EXP6_NUM_CTX",
    "EXP6_PLANNING_TIMEOUT_SECONDS",
    "EXP6_REPORT_REFERENCE",
    "FORMAT_KINDS",
    "FORMAT_NATURAL_LANGUAGE",
    "FORMAT_STRICT_JSON",
    "GENERATION_CAPS",
    "RUBRIC_CRITERIA",
    "STUDY2_COHORTS",
    "STUDY2_MAX_GENERATION_CAP",
    "STUDY2_NUM_CTX",
    "build_study2_prompt",
    "calibrate_context_and_deadline",
    "call_diagnostic_streaming",
    "compute_generous_timeout_seconds",
    "execute_study2",
    "merge_blinded_review_scores",
    "prepare_blinded_review_packet",
    "render_format_neutral_plan",
    "resolve_study2_cases",
    "resume_study2",
    "run_study2",
    "run_study2_reasoning",
    "score_study2_plan",
    "verify_exp6_high_effort_traces",
]
