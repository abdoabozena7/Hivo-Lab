"""Thin FastAPI server exposing Hivo Lab experiments, live SSE events, and persisted runs."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import queue
import re
from statistics import median
import threading
from typing import Any, Callable, Literal
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.metrics import capture_resources, get_run, list_runs
from core.models import DEFAULT_OLLAMA_URL, list_ollama_models
from core.observability import FAILURE_TAXONOMY
from core.tools import TOOL_SPECS
from experiments.coding_benchmark.cases import CASES as CODING_CASES
from experiments.coding_benchmark.experiment import (
    EXPERIMENT_ID as CODING_ID,
    EXPERIMENT_META as CODING_META,
    run_experiment as run_coding,
)
from experiments.code_editing.cases import CASES as EXP3_CASES
from experiments.code_editing.experiment import (
    EXPERIMENT_ID as EXP3_ID,
    EXPERIMENT_META as EXP3_META,
    run_experiment as run_exp3,
)
from experiments.decomposition.cases import CASES as EXP2_CASES
from experiments.decomposition.experiment import (
    EXPERIMENT_ID as EXP2_ID,
    EXPERIMENT_META as EXP2_META,
    run_experiment as run_exp2,
)
from experiments.qualification.cases import CAPABILITIES, CASES as QUALIFICATION_CASES, STRATEGIES as CONTEXT_MODES
from experiments.qualification.experiment import (
    EXPERIMENT_ID as QUALIFICATION_ID,
    EXPERIMENT_META as QUALIFICATION_META,
    RUNTIME_QUALIFICATION_PATH,
    _blocked_reason,
    _outcome_counts,
    canonical_json,
    case_capability,
    case_seed,
    compute_qualification_profile,
    load_runtime_report,
    qualification_case_rows,
    run_experiment as run_qualification,
    runtime_model_evidence,
    sha256,
)
from experiments.tool_calling.cases import CASES as EXP1_CASES
from experiments.tool_calling.experiment import (
    EXPERIMENT_ID as EXP1_ID,
    EXPERIMENT_META as EXP1_META,
    run_experiment as run_exp1,
)

UI_DIST_DIR = Path(__file__).resolve().parent / "ui" / "dist"


class RunRequest(BaseModel):
    experiment: str
    model: str = "qwen2.5-coder:1.5b"
    orchestrator_model: str | None = None
    provider: str = "ollama"
    base_url: str = DEFAULT_OLLAMA_URL
    api_key: str | None = None
    strategies: list[str] | None = None
    case_ids: list[str] | None = None
    split: str | None = None
    allowed_tools: list[str] | None = None
    max_retries: int = Field(default=1, ge=0, le=5)
    trials: int = Field(default=1, ge=1, le=5)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    budget_mode: Literal["equal_budget", "practical"] = "equal_budget"
    num_ctx: int = Field(default=4096, gt=0)
    reasoning_effort: str | None = None
    extra_options: dict[str, Any] | None = None
    ablation_only: bool = False
    resume_run_id: str | None = None


@dataclass
class ActiveRun:
    run_id: str
    experiment: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    events: list[dict[str, Any]] = field(default_factory=list)
    subscribers: list[queue.Queue[dict[str, Any] | None]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    done: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None

    def publish(self, payload: dict[str, Any]) -> None:
        with self.lock:
            self.events.append(payload)
            for sub in list(self.subscribers):
                sub.put(payload)

    def finish(self, result: dict[str, Any] | None = None, error: str | None = None) -> None:
        with self.lock:
            self.done = True
            self.result = result
            self.error = error
            done_msg = {"type": "run_complete", "run_id": self.run_id, "result": result, "error": error}
            self.events.append(done_msg)
            for sub in list(self.subscribers):
                sub.put(done_msg)
                sub.put(None)

    def subscribe(self) -> tuple[list[dict[str, Any]], queue.Queue[dict[str, Any] | None], bool]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        with self.lock:
            snapshot = list(self.events)
            already_done = self.done
            if not already_done:
                self.subscribers.append(q)
        return snapshot, q, already_done

    def unsubscribe(self, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)


def _registry() -> dict[str, dict[str, Any]]:
    return {
        EXP1_ID: {
            "meta": EXP1_META,
            "cases": [c.to_metadata() for c in EXP1_CASES],
            "runner": _dispatch_exp1,
        },
        EXP2_ID: {
            "meta": EXP2_META,
            "cases": [c.to_metadata() for c in EXP2_CASES],
            "runner": lambda req, on_ev, cancel_ev, rid: run_exp2(
                worker_model=req.model,
                orchestrator_model=req.orchestrator_model or "qwen2.5-coder:7b",
                provider=req.provider,
                base_url=req.base_url,
                api_key=req.api_key,
                strategies=req.strategies,
                case_ids=req.case_ids,
                split=None if req.split in (None, "all") else req.split,
                max_retries=req.max_retries,
                trials=req.trials,
                temperature=req.temperature,
                num_ctx=req.num_ctx,
                persist=True,
                on_event=on_ev,
                cancel_event=cancel_ev,
                run_id=rid,
            ),
        },
        EXP3_ID: {
            "meta": EXP3_META,
            "cases": [c.to_metadata() for c in EXP3_CASES],
            "runner": lambda req, on_ev, cancel_ev, rid: run_exp3(
                model=req.model,
                provider=req.provider,
                base_url=req.base_url,
                api_key=req.api_key,
                strategies=req.strategies,
                case_ids=req.case_ids,
                split=None if req.split in (None, "all") else req.split,
                max_retries=req.max_retries,
                trials=req.trials,
                temperature=req.temperature,
                num_ctx=req.num_ctx,
                persist=True,
                on_event=on_ev,
                cancel_event=cancel_ev,
                run_id=rid,
            ),
        },
        QUALIFICATION_ID: {
            "meta": QUALIFICATION_META,
            "cases": [case.to_metadata() for case in QUALIFICATION_CASES],
            "runner": _dispatch_controlled,
        },
        CODING_ID: {
            "meta": CODING_META,
            "cases": [case.to_metadata() for case in CODING_CASES],
            "runner": _dispatch_controlled,
        },
    }


def _dispatch_controlled(
    req: RunRequest,
    on_event: Callable[[dict[str, Any]], None],
    cancel_event: threading.Event,
    run_id: str,
) -> dict[str, Any]:
    shared = {
        "model": req.model, "provider": req.provider, "base_url": req.base_url, "api_key": req.api_key,
        "strategies": req.strategies, "case_ids": req.case_ids, "split": req.split, "num_ctx": req.num_ctx,
        "temperature": req.temperature, "trials": req.trials, "reasoning_effort": req.reasoning_effort,
        "extra_options": req.extra_options, "persist": True, "on_event": on_event,
        "cancel_event": cancel_event, "run_id": run_id, "resume_run_id": req.resume_run_id,
    }
    if req.experiment == QUALIFICATION_ID:
        return run_qualification(**shared)
    return run_coding(**shared, orchestrator_model=req.orchestrator_model, budget_mode=req.budget_mode,
                      ablation_only=req.ablation_only)


def _dispatch_exp1(
    req: RunRequest,
    on_event: Callable[[dict[str, Any]], None],
    cancel_event: threading.Event,
    run_id: str,
) -> dict[str, Any]:
    return run_exp1(
        model=req.model,
        provider=req.provider,
        base_url=req.base_url,
        api_key=req.api_key,
        strategies=req.strategies,
        case_ids=req.case_ids,
        split=None if req.split in (None, "all") else req.split,
        allowed_tools=req.allowed_tools,
        max_retries=req.max_retries,
        trials=req.trials,
        temperature=req.temperature,
        num_ctx=req.num_ctx,
        persist=True,
        on_event=on_event,
        cancel_event=cancel_event,
        run_id=run_id,
    )


ACTIVE_RUNS: dict[str, ActiveRun] = {}
_ACTIVE_LOCK = threading.Lock()

app = FastAPI(title="Hivo Lab", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    ollama_ok = True
    models: list[dict[str, Any]] = []
    ollama_error: str | None = None
    try:
        models = list_ollama_models()
    except Exception as exc:
        ollama_ok = False
        ollama_error = str(exc)

    return {
        "ok": True,
        "ollama_reachable": ollama_ok,
        "ollama_error": ollama_error,
        "models": models,
        "tools": list(TOOL_SPECS.keys()),
        "resources": capture_resources().to_dict(),
    }


@app.get("/api/experiments")
def api_experiments() -> dict[str, Any]:
    reg = _registry()
    items = []
    for exp_id, entry in reg.items():
        recent = list_runs(experiment=exp_id, limit=15)
        comparison_runs = [r for r in recent if len(r.get("strategies") or []) > 1]
        latest = comparison_runs[0] if comparison_runs else (recent[0] if recent else None)
        items.append(
            {
                **entry["meta"],
                "cases": entry["cases"],
                "status": "verified" if latest else "ready",
                "latest_run": latest,
            }
        )
    return {"experiments": items}


@app.get("/api/runs")
def api_list_runs(experiment: str | None = None, limit: int = 30) -> dict[str, Any]:
    return {"runs": list_runs(experiment=experiment, limit=limit)}


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str) -> dict[str, Any]:
    active = ACTIVE_RUNS.get(run_id)
    record = get_run(run_id)
    if record is not None and (active is None or active.done):
        return record
    if active is not None:
        return {
            "run_id": run_id,
            "experiment": active.experiment,
            "status": "running" if not active.done else "completed",
            "events": active.events,
            "result": active.result,
        }
    raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")


@app.post("/api/runs")
def api_start_run(req: RunRequest) -> dict[str, Any]:
    reg = _registry()
    if req.experiment not in reg:
        raise HTTPException(status_code=400, detail=f"Unknown experiment '{req.experiment}'.")

    if req.resume_run_id is not None and (
        req.experiment not in (QUALIFICATION_ID, CODING_ID)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", req.resume_run_id)
    ):
        raise HTTPException(status_code=400, detail="Checkpoint resume requires a valid controlled-experiment run ID.")
    if req.experiment == QUALIFICATION_ID and req.budget_mode != "equal_budget":
        raise HTTPException(status_code=400, detail="Qualification has a fixed equal budget.")
    run_id = req.resume_run_id or uuid.uuid4().hex[:12]
    with _ACTIVE_LOCK:
        existing = ACTIVE_RUNS.get(run_id)
        if existing is not None and not existing.done:
            raise HTTPException(status_code=409, detail="This run is already active.")
        active = ActiveRun(run_id=run_id, experiment=req.experiment)
        ACTIVE_RUNS[run_id] = active
    runner_fn = reg[req.experiment]["runner"]

    def _worker() -> None:
        try:
            active.publish({"type": "run_started", "run_id": run_id, "experiment": req.experiment})
            record = runner_fn(
                req,
                lambda ev: active.publish({"type": "trace_event", "run_id": run_id, **ev}),
                active.cancel_event,
                run_id,
            )
            active.finish(result=record)
        except Exception as exc:
            active.finish(error=str(exc))

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return {"run_id": run_id, "status": "running"}


@app.post("/api/runs/{run_id}/cancel")
def api_cancel_run(run_id: str) -> dict[str, Any]:
    active = ACTIVE_RUNS.get(run_id)
    if active is None:
        raise HTTPException(status_code=404, detail=f"Active run '{run_id}' not found.")
    active.cancel_event.set()
    active.publish({"type": "cancel_requested", "run_id": run_id})
    return {"run_id": run_id, "cancelling": True}


@app.get("/api/runs/{run_id}/stream")
def api_stream_run(run_id: str) -> StreamingResponse:
    active = ACTIVE_RUNS.get(run_id)
    if active is None:
        record = get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")

        def _done_stream():
            msg = {"type": "run_complete", "run_id": run_id, "result": record, "error": None}
            yield f"data: {json.dumps(msg)}\n\n"

        return StreamingResponse(_done_stream(), media_type="text/event-stream")

    snapshot, q, already_done = active.subscribe()

    def _event_stream():
        try:
            for item in snapshot:
                yield f"data: {json.dumps(item)}\n\n"
            if already_done:
                return
            while True:
                try:
                    msg = q.get(timeout=15.0)
                except queue.Empty:
                    yield ": keepalive\n\n"
                    continue
                if msg is None:
                    break
                yield f"data: {json.dumps(msg)}\n\n"
        finally:
            active.unsubscribe(q)

    return StreamingResponse(_event_stream(), media_type="text/event-stream")


def _run_records(*experiments: str) -> list[dict[str, Any]]:
    indexes = (
        [row for experiment in experiments for row in list_runs(experiment=experiment, limit=-1)]
        if experiments else list_runs(limit=-1)
    )
    records = [record for row in indexes if (record := get_run(row["run_id"])) is not None]
    return sorted(records, key=lambda run: run.get("created_at", ""), reverse=True)


def _run_profile(run: dict[str, Any]) -> dict[str, Any]:
    config = run.get("config") or {}
    profile = config.get("model_profile") or {}
    return {
        "provider": config.get("provider"), "base_url": config.get("base_url"),
        "num_ctx": config.get("num_ctx"), "manifest_hash": config.get("manifest_hash") or run.get("manifest_hash"),
        "artifact_digest": profile.get("artifact_digest"), "adapter": profile.get("adapter"),
        "temperature": config.get("temperature"), "residency": config.get("residency"),
        "runtime_options": profile.get("extra_options"), "reasoning_effort": profile.get("reasoning_effort"),
    }


def _run_model(run: dict[str, Any]) -> str:
    config = run.get("config") or {}
    return config.get("model") or config.get("worker_model") or run.get("model") or "unknown"


def _matrix_profiles(records: list[dict[str, Any]], runtime: dict[str, Any]) -> list[dict[str, Any]]:
    selected_profiles = {}
    model_rows: dict[str, dict[tuple[str, str, int], dict[str, Any]]] = defaultdict(dict)
    for run in records:
        base_name, signature = _run_model(run), _run_profile(run)
        effort = signature.get("reasoning_effort")
        name = f"{base_name} [think={effort}]" if effort and effort != "low" else base_name
        if selected_profiles.setdefault(name, signature) != signature:
            continue
        for row in qualification_case_rows(run):
            if row.get("case_id") and row.get("strategy") in CONTEXT_MODES:
                key = row["case_id"], row["strategy"], case_seed(row)
                previous = model_rows[name].get(key)
                if previous is None or previous.get("missing_reason") == "cancelled":
                    model_rows[name][key] = row
    ladder_missing = {"qwen2.5-coder:32b": "resource_exhaustion", "devstral:24b": "not_installed"}
    models = []
    for name in sorted(set(selected_profiles) | set(ladder_missing)):
        rows = list(model_rows[name].values())
        profile = compute_qualification_profile(rows)
        reasons = profile["missing_reasons"]
        missing = max(reasons, key=reasons.get) if reasons else None
        if name not in selected_profiles:
            missing = _blocked_reason(runtime_model_evidence(runtime, name)) or ladder_missing[name]
        cells = {}
        for cap in CAPABILITIES:
            capability = cap["id"]
            cell = {"capability_id": capability, "diagnosis": profile["capabilities"][capability]["diagnosis"]}
            for mode in CONTEXT_MODES:
                values = sorted((row for row in rows if case_capability(row) == capability and row["strategy"] == mode),
                                key=lambda row: (row["case_id"], case_seed(row)))
                cell[mode] = {
                    **_outcome_counts(values),
                    "cases": [{
                        "run_id": row["run_id"], "case_id": row["case_id"], "split": row["split"],
                        "strategy": row["strategy"], "task_success": row.get("task_success"),
                        "failure_cause": ((row.get("failure_attribution") or {}).get("primary_cause") or
                                          row.get("failure_category")) if row.get("task_success") is not True else None,
                        "duration_ms": row.get("duration_ms"),
                    } for row in values],
                }
            cells[capability] = cell
        models.append({"model": name, "qualification_status": profile["qualification_status"], "missing_reason": missing,
                       "normal_summary": profile["normal_summary"], "cells": cells})
    return models


@app.get("/api/capability-matrix")
def api_capability_matrix() -> dict[str, Any]:
    return {
        "capabilities": CAPABILITIES, "context_modes": CONTEXT_MODES,
        "models": _matrix_profiles(_run_records(QUALIFICATION_ID), load_runtime_report(RUNTIME_QUALIFICATION_PATH)),
    }


_SINGLE_STRATEGY = {
    CODING_ID: {"single_agent", "direct_single"}, EXP2_ID: {"direct_small"},
}
_DELEGATED_STRATEGY = {
    CODING_ID: {"hivo_orchestrated", "capability_aware_verified", "symmetric_delegation",
                "asymmetric_delegation", "capability_aware"},
    EXP2_ID: {"symmetric_decomposition", "asymmetric_delegation"},
}
_STRATEGY_ALIAS = {"direct_single": "single_agent", "capability_aware_verified": "hivo_orchestrated"}
_COMPARISON_FIELDS = (
    "budget_mode", "split", "num_ctx", "manifest_hash", "provider", "base_url",
    "artifact_digest", "adapter", "temperature", "residency", "runtime_options", "reasoning_effort",
    "case_ids", "seeds", "ablation_only",
)
_CODING_CASE_METADATA = {case.case_id: case for case in CODING_CASES}


def _split(config: dict[str, Any], cases: list[dict[str, Any]]) -> str:
    splits = {row["split"] for row in cases if row.get("split")}
    return config.get("split") or (next(iter(splits)) if len(splits) == 1 else "all")


def _mixed_planner(run: dict[str, Any], strategy: str) -> str | None:
    planner = (run.get("config") or {}).get("orchestrator_model")
    other_delegation = (run["experiment"] == CODING_ID and strategy in _DELEGATED_STRATEGY[CODING_ID]
                        and "asymmetric_delegation" not in run.get("summaries", {}))
    if (strategy == "asymmetric_delegation" or other_delegation) and planner != _run_model(run):
        return planner
    return None


def _comparison_dims(run: dict[str, Any], cases: list[dict[str, Any]]) -> dict[str, Any]:
    config = run.get("config") or {}
    return {
        **_run_profile(run),
        "budget_mode": config.get("budget_mode") or ("historical" if run["experiment"] == EXP2_ID else "equal_budget"),
        "split": _split(config, cases),
        "case_ids": sorted(config.get("case_ids") or {row["case_id"] for row in cases if row.get("case_id")}),
        "seeds": sorted(config.get("seeds") or {case_seed(row) for row in cases}),
        "ablation_only": bool(config.get("ablation_only")),
    }


def _num(value: Any) -> float | None:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _maximum(*values: Any) -> float | None:
    return max((value for value in values if _num(value) is not None), default=None)


def _pct(new: Any, old: Any) -> float | None:
    return round(100 * (new - old) / old, 2) if _num(new) is not None and _num(old) is not None and old != 0 else None


def _category(row: dict[str, Any]) -> str:
    case = _CODING_CASE_METADATA.get(row.get("case_id"))
    return row.get("category") or (row.get("extra") or {}).get("category") or (case.category if case else "uncategorized")


def _paired_rates(
    single: list[dict[str, Any]], delegated: list[dict[str, Any]],
) -> tuple[float | None, float | None, int]:
    left = {(row.get("case_id"), case_seed(row)): row["task_success"] for row in single if row.get("task_success") is not None}
    right = {(row.get("case_id"), case_seed(row)): row["task_success"] for row in delegated if row.get("task_success") is not None}
    keys = left.keys() & right.keys()
    if not keys:
        return None, None, 0
    return sum(left[key] is True for key in keys) / len(keys), sum(right[key] is True for key in keys) / len(keys), len(keys)


def _comparison_row(
    single: dict[str, Any] | None, hivo: dict[str, Any] | None, warnings: list[str],
) -> dict[str, Any]:
    arm = single or hivo
    experiment, model, dims = arm["experiment"], arm["model"], arm["dims"]
    left, right = (single or {}).get("summary", {}), (hivo or {}).get("summary", {})
    a, b = left.get("task_success_rate"), right.get("task_success_rate")
    single_cases, hivo_cases = (single or {}).get("cases", []), (hivo or {}).get("cases", [])
    if single_cases and hivo_cases:
        a, b, paired = _paired_rates(single_cases, hivo_cases)
        if paired < max(len(single_cases), len(hivo_cases)):
            warnings.append(f"Only {paired} common evaluable task/seed pairs; success deltas use those pairs.")
    elif single and hivo:
        warnings.append("Case-level pairing evidence is unavailable for this comparison.")
    categories = {}
    for category in sorted({_category(row) for row in single_cases + hivo_cases}):
        left_rows = [row for row in single_cases if _category(row) == category]
        right_rows = [row for row in hivo_cases if _category(row) == category]
        r1, r2, n = (_paired_rates(left_rows, right_rows) if left_rows and right_rows else
                     (_outcome_counts(left_rows)["pass_rate"], _outcome_counts(right_rows)["pass_rate"], 0))
        categories[category] = {
            "single_rate": r1, "hivo_rate": r2,
            "single_planned": len(left_rows), "hivo_planned": len(right_rows), "paired_evaluable": n,
            "delta_pp": round(100 * (r2 - r1), 2) if r1 is not None and r2 is not None else None,
        }
    single_strategy = (single or {}).get("strategy") or ("direct_small" if experiment == EXP2_ID else "single_agent")
    hivo_strategy = (hivo or {}).get("strategy") or ("symmetric_decomposition" if experiment == EXP2_ID else "hivo_orchestrated")
    orchestrator = (hivo or {}).get("orchestrator_model")
    if orchestrator:
        warnings.append(f"Mixed-model orchestrator_model differs from the worker ({orchestrator} vs {model}).")
    if experiment == EXP2_ID:
        warnings.append("Historical decomposition; its editing, verification and budget protocol differs from Phase 4.")
    return {
        "group_key": sha256(canonical_json([experiment, model, dims, _STRATEGY_ALIAS.get(hivo_strategy, hivo_strategy), orchestrator])),
        "experiment": experiment, "model": model, "orchestrator_model": orchestrator,
        "budget_mode": dims["budget_mode"], "split": dims["split"], "manifest_hash": dims["manifest_hash"],
        "single_run_id": (single or {}).get("run_id"), "hivo_run_id": (hivo or {}).get("run_id"),
        "single_strategy": single_strategy, "hivo_strategy": hivo_strategy,
        "single_success_rate": a, "hivo_success_rate": b,
        "delta_pp": round(100 * (b - a), 2) if a is not None and b is not None else None,
        "relative_improvement_pct": _pct(b, a),
        "single_avg_duration_ms": left.get("avg_duration_ms"), "hivo_avg_duration_ms": right.get("avg_duration_ms"),
        "latency_overhead_pct": _pct(right.get("avg_duration_ms"), left.get("avg_duration_ms")),
        "single_total_tokens": left.get("total_tokens"), "hivo_total_tokens": right.get("total_tokens"),
        "token_overhead_pct": _pct(right.get("total_tokens"), left.get("total_tokens")),
        "single_success_per_min": left.get("success_per_minute"), "hivo_success_per_min": right.get("success_per_minute"),
        "peak_ram_mb": _maximum(left.get("peak_system_ram_mb"), right.get("peak_system_ram_mb")),
        "peak_vram_mib": _maximum(left.get("peak_vram_mib"), right.get("peak_vram_mib")),
        "category_breakdown": categories, "comparability_warnings": warnings,
    }


@app.get("/api/orchestration-comparison")
def api_orchestration_comparison() -> dict[str, Any]:
    catalogue: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    strategy_runs = []
    for run in _run_records(CODING_ID, EXP2_ID):
        experiment, model = run["experiment"], _run_model(run)
        for strategy, summary in run.get("summaries", {}).items():
            cases = [row for row in run.get("cases", []) if row.get("strategy") == strategy]
            dims, planner = _comparison_dims(run, cases), _mixed_planner(run, strategy)
            entry = {
                "experiment": experiment, "model": model, "run_id": run["run_id"], "strategy": strategy,
                "orchestrator_model": planner, **dims, "summary": summary, "created_at": run.get("created_at"),
            }
            strategy_runs.append(entry)
            key = canonical_json([dims, _STRATEGY_ALIAS.get(strategy, strategy), planner])
            catalogue[experiment, model].setdefault(key, {**entry, "cases": cases, "dims": dims})

    rows = []
    for (experiment, _), entries in sorted(catalogue.items()):
        singles = [entry for entry in entries.values() if entry["strategy"] in _SINGLE_STRATEGY[experiment]]
        delegated = [entry for entry in entries.values() if entry["strategy"] in _DELEGATED_STRATEGY[experiment]]
        used = set()
        for target in delegated:
            same = next((base for base in singles if base["dims"] == target["dims"]), None)
            warnings = []
            if same:
                used.add((same["run_id"], same["strategy"]))
            else:
                warnings.append("No comparable single-agent run.")
                if singles:
                    warnings.extend(f"{key} differs from the nearest single-agent run."
                                    for key in _COMPARISON_FIELDS if singles[0][key] != target[key])
            rows.append(_comparison_row(same, target, warnings))
        for base in singles:
            if (base["run_id"], base["strategy"]) not in used:
                warnings = ["No comparable orchestration run."]
                if delegated:
                    warnings.extend(f"{key} differs from the nearest orchestration run."
                                    for key in _COMPARISON_FIELDS if delegated[0][key] != base[key])
                rows.append(_comparison_row(base, None, warnings))
    return {"rows": rows, "strategy_runs": strategy_runs}


def _failure_pair_key(run: dict[str, Any], row: dict[str, Any]) -> str:
    config = run.get("config") or {}
    return canonical_json([run["experiment"], _run_model(run), _run_profile(run), config.get("budget_mode"),
                           row.get("case_id"), row.get("split"), case_seed(row)])


@app.get("/api/failures")
def api_failures() -> dict[str, Any]:
    records = _run_records()
    successes = defaultdict(list)
    for run in records:
        for row in run.get("cases", []):
            if row.get("task_success") is True:
                successes[_failure_pair_key(run, row)].append({
                    "run_id": run["run_id"], "strategy": row["strategy"], "model": _run_model(run),
                    "duration_ms": row.get("duration_ms"),
                })
    failures = []
    for run in records:
        for row in run.get("cases", []):
            if row.get("task_success") is not False:
                continue
            attribution = row.get("failure_attribution") or {}
            cause = attribution.get("primary_cause") or row.get("failure_category") or "unknown"
            if cause not in FAILURE_TAXONOMY:
                cause = {"tests_failed": "verification_failure", "validation_failed": "verification_failure",
                         "invalid_arguments": "tool_syntax_failure"}.get(cause, "unknown")
            paired = next((match for match in successes[_failure_pair_key(run, row)]
                           if _STRATEGY_ALIAS.get(match["strategy"], match["strategy"])
                           != _STRATEGY_ALIAS.get(row["strategy"], row["strategy"])), None)
            failures.append({
                "run_id": run["run_id"], "experiment": run["experiment"], "case_id": row["case_id"],
                "category": _category(row), "split": row.get("split") or "unknown", "model": _run_model(run),
                "strategy": row["strategy"], "trial": row.get("trial") or 1, "primary_cause": cause,
                "contributing_causes": attribution.get("contributing_causes") or [],
                "claimed_success": attribution.get("claimed_success"),
                "verified_success": attribution.get("verified_success", False),
                "explanation": attribution.get("explanation") or FAILURE_TAXONOMY[cause],
                "evidence_refs": attribution.get("evidence_refs") or [],
                "duration_ms": row.get("duration_ms"), "paired_success": paired,
            })
    counted = Counter(row["primary_cause"] for row in failures)
    return {"taxonomy": FAILURE_TAXONOMY,
            "summary_by_cause": [{"cause": cause, "count": count} for cause, count in sorted(counted.items(), key=lambda x: (-x[1], x[0]))],
            "failures": failures}


def _first(*values: Any) -> Any:
    return next((value for value in values if value is not None), None)


def _deployment_observations(records: list[dict[str, Any]], model: str) -> tuple[list[dict[str, Any]], str]:
    candidates = []
    for run in records:
        if _run_model(run) != model or (run.get("config") or {}).get("budget_mode", "equal_budget") != "equal_budget":
            continue
        for row in run.get("cases", ()):
            if row.get("strategy") in ("normal_context", "single_agent", "hivo_orchestrated", "direct_single", "capability_aware_verified"):
                priority = (run["experiment"] == CODING_ID, row.get("split") == "held_out",
                            row["strategy"] in ("hivo_orchestrated", "capability_aware_verified"))
                candidates.append((priority, run, row))
    if not candidates:
        return [], ""
    # Prefer measured case cohorts; an unstarted held-out block must not replace available evidence.
    usable = [candidate for candidate in candidates if candidate[2].get("task_success") is not None or
              _num(candidate[2].get("duration_ms")) is not None]
    _, anchor, cell = max(usable or candidates, key=lambda item: item[0])
    strategy = _STRATEGY_ALIAS.get(cell["strategy"], cell["strategy"])
    selected = {}
    for _, run, row in candidates:
        if (run["experiment"] == anchor["experiment"] and row["split"] == cell["split"]
                and _run_profile(run) == _run_profile(anchor) and _STRATEGY_ALIAS.get(row["strategy"], row["strategy"]) == strategy
                and row["split"] != "diagnostic"):
            selected.setdefault((row["case_id"], case_seed(row)), row)
    return list(selected.values()), f"{anchor['experiment']} / {cell['split']} / {strategy} / equal_budget"


@app.get("/api/runtime-qualification")
def api_runtime_qualification() -> dict[str, Any]:
    report = load_runtime_report(RUNTIME_QUALIFICATION_PATH)
    qualification_runs = _run_records(QUALIFICATION_ID)
    coding_runs = _run_records(CODING_ID)
    matrix_profiles = {entry["model"]: entry for entry in _matrix_profiles(qualification_runs, report)}
    host = report.get("host") or report.get("hardware") or {}
    ollama = report.get("ollama") or {}
    measurements = defaultdict(list)
    for entry in report.get("runtime_matrix") or []:
        if entry.get("model") and str(entry.get("runtime", "ollama")).lower().startswith("ollama"):
            measurements[entry["model"]].append(entry)
    reported = {row["model"]: row for row in report.get("deployment_summary", ()) if row.get("model")}
    names = (set(matrix_profiles) | set(measurements) | set(reported) | set(ollama.get("models") or {})
             | {_run_model(run) for run in coding_runs})
    summary = []
    for name in sorted(names):
        entry = reported.get(name, {})
        observed = max(measurements[name], default={}, key=lambda row: (
            "pinned" in row.get("config", ""), "settled" in row.get("config", "")))
        facts = (ollama.get("models") or {}).get(name, {})
        profile = (ollama.get("profiles") or {}).get(name) or facts.get("profile") or {}
        warm = facts.get("warm") or {}
        feasibility = runtime_model_evidence(report, name)
        registry = (report.get("registry") or {}).get(name) or feasibility.get("registry") or {}
        rows, cohort = _deployment_observations(coding_runs + qualification_runs, name)
        success = _outcome_counts(rows)
        latencies = sorted(value for row in rows if (value := _num(row.get("duration_ms"))) is not None)
        p95 = latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None
        weights_bytes = _first(profile.get("file_size_bytes"), registry.get("model_layer_bytes"))
        ram_total = _num(host.get("ram_total_bytes"))
        min_ram_gib = _num(observed.get("ram_available_min_gib"))
        historical_ram = max(0, ram_total / (1024 ** 2) - min_ram_gib * 1024) if ram_total and min_ram_gib is not None else None
        memory = [row.get("hardware_telemetry") or {} for row in rows]
        active = profile.get("active_parameters")
        tier = _first(entry.get("evidence_tier"), "MEASURED" if observed or facts or success["evaluable"] else None,
                      "NULL" if name in matrix_profiles and matrix_profiles[name]["missing_reason"] else "UNVALIDATED")
        notes = (_first(entry.get("notes"), feasibility.get("why_not_measured"), feasibility.get("status"),
                        facts.get("notes"), observed.get("config"), "") or "")
        if cohort:
            notes = f"{notes} Verified case cohort: {cohort}.".strip()
        summary.append({
            "model": name,
            "architecture": _first(entry.get("architecture"), profile.get("architecture"),
                                   "Dense" if name.startswith("qwen2.5-coder:") else "Unknown"),
            "parameters": str(_first(entry.get("parameters"), profile.get("total_parameters_label"),
                                     name.split(":")[-1].upper() if re.fullmatch(r"[\d.]+b", name.split(":")[-1]) else "Unknown")),
            "active_parameters": _first(entry.get("active_parameters"), f"{active / 1e9:.1f}B" if _num(active) else None),
            "quantization": _first(entry.get("quantization"), profile.get("quantization")),
            "weights_gib": _first(entry.get("weights_gib"), round(weights_bytes / (1024 ** 3), 3) if _num(weights_bytes) else None),
            "loads_successfully": _first(entry.get("loads_successfully"), observed.get("generation_ok"), facts.get("generation_ok")),
            "inference_stable": _first(entry.get("inference_stable"), warm.get("ok")),
            "multistep_practical": entry.get("multistep_practical"),
            "peak_ram_mb": _first(_maximum(*(m.get("peak_system_ram_mb") for m in memory)), entry.get("peak_ram_mb"), historical_ram),
            "peak_vram_mib": _first(_maximum(*(m.get("peak_vram_mib") for m in memory)), entry.get("peak_vram_mib"),
                                   observed.get("vram_used_max_mib")),
            "eval_tps": _first(entry.get("eval_tps"), observed.get("warm_eval_tok_s"), warm.get("eval_tps")),
            "prompt_tps": _first(entry.get("prompt_tps"), observed.get("warm_prompt_tok_s"), warm.get("prompt_tps")),
            "median_latency_ms": _first(median(latencies) if latencies else None, entry.get("median_latency_ms")),
            "p95_latency_ms": _first(p95, entry.get("p95_latency_ms")),
            "qualification_status": _first((matrix_profiles.get(name) or {}).get("qualification_status"), entry.get("qualification_status")),
            "verified_success_rate": _first(success["pass_rate"], entry.get("verified_success_rate")),
            "evidence_tier": tier, "notes": str(notes),
        })
    hardware_tiers = report.get("hardware_tiers")
    if hardware_tiers is None:
        hardware_tiers = [
            {"label": "6 GiB VRAM / 15.25 GiB RAM", "vram_gib": 6, "ram_gib": 15.25,
             "evidence_tier": "MEASURED" if host else "NULL", "notes": "Phase 2 host; deployability requires verified case evidence."},
            {"label": "12 GiB VRAM", "vram_gib": 12, "ram_gib": 24, "evidence_tier": "UNVALIDATED",
             "notes": "Measure whether 14B can remain GPU-resident with headroom."},
            {"label": "24 GiB VRAM", "vram_gib": 24, "ram_gib": None, "evidence_tier": "UNVALIDATED",
             "notes": "Measure 32B and GPT-OSS with pinned context and resource limits."},
        ]
    return {
        "host": host, "deployment_summary": summary, "hardware_tiers": hardware_tiers,
        "offload_sweeps": report.get("offload_sweeps") or (report.get("llama_cpp") or {}).get("sweeps") or {},
        "airllm": report.get("airllm") or {},
        "paired_backend_probe": report.get("paired_backend_probe") or report.get("paired_runtime_probe") or {},
    }


if (UI_DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(UI_DIST_DIR / "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_ui(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found.")
    index_file = UI_DIST_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"message": "Hivo Lab API is running. Build the frontend in ui/ to serve the visual playground."}
