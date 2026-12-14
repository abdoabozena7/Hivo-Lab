"""Thin FastAPI server exposing Hivo Lab experiments, live SSE events, and persisted runs."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import queue
import random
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
from core.runtime import plan_experiment_execution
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
from experiments.organization_design.cases import CODING_ORG_CASES, PLANNING_CASES
from experiments.organization_design.experiment import (
    EXPERIMENT_ID as ORGANIZATION_ID,
    EXPERIMENT_META as ORGANIZATION_META,
    GPT_CONTEXT as ORGANIZATION_GPT_CONTEXT,
    HISTORICAL_STRATEGIES as ORGANIZATION_HISTORICAL_STRATEGIES,
    MIXED_ALIAS as ORGANIZATION_MIXED_ALIAS,
    MIXED_STRATEGY as ORGANIZATION_MIXED_STRATEGY,
    PLANNING_EXPERIMENT_ID as PLANNING_ID,
    PLANNING_EXPERIMENT_META as PLANNING_META,
    STRATEGIES as ORGANIZATION_STRATEGIES,
    run_experiment as run_organization,
    run_planning_qualification as run_planning,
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
    designer_temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    budget_mode: Literal["equal_budget", "practical"] = "equal_budget"
    num_ctx: int = Field(default=4096, gt=0)
    reasoning_effort: str | None = None
    extra_options: dict[str, Any] | None = None
    ablation_only: bool = False
    resume_run_id: str | None = None
    harness_isolation: bool = False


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
        PLANNING_ID: {
            "meta": PLANNING_META,
            "cases": [case.to_metadata() for case in PLANNING_CASES],
            "runner": _dispatch_controlled,
        },
        ORGANIZATION_ID: {
            "meta": ORGANIZATION_META,
            "cases": [case.to_metadata() for case in CODING_ORG_CASES],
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
    if req.experiment in (PLANNING_ID, ORGANIZATION_ID):
        if "model" not in req.model_fields_set:
            shared["model"] = "gpt-oss:20b"
        if "trials" not in req.model_fields_set:
            shared.pop("trials")
    if req.experiment == PLANNING_ID:
        return run_planning(**shared)
    if req.experiment == ORGANIZATION_ID:
        return run_organization(**shared, budget_mode=req.budget_mode, designer_temperature=req.designer_temperature,
                                harness_isolation=req.harness_isolation)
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
        req.experiment not in (QUALIFICATION_ID, CODING_ID, PLANNING_ID, ORGANIZATION_ID)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", req.resume_run_id)
    ):
        raise HTTPException(status_code=400, detail="Checkpoint resume requires a valid controlled-experiment run ID.")
    if req.experiment == QUALIFICATION_ID and req.budget_mode != "equal_budget":
        raise HTTPException(status_code=400, detail="Qualification has a fixed equal budget.")
    if req.experiment == PLANNING_ID and req.budget_mode != "equal_budget":
        raise HTTPException(status_code=400, detail="Planning budgets are selected by strategy.")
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


def _parse_model_label(label: str) -> tuple[str, str | None]:
    m = re.fullmatch(r"(.+?)\s+\[think=([^\]]+)\]", label)
    return (m.group(1), m.group(2)) if m else (label, None)


def _matrix_profiles(records: list[dict[str, Any]], runtime: dict[str, Any]) -> list[dict[str, Any]]:
    runs_by_sig: dict[str, dict[str, list[tuple[int, dict[str, Any]]]]] = defaultdict(lambda: defaultdict(list))
    sig_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    order_by_key: dict[tuple[str, str], int] = {}
    for idx, run in enumerate(records):
        base_name, signature = _run_model(run), _run_profile(run)
        effort = signature.get("reasoning_effort")
        name = f"{base_name} [think={effort}]" if effort and effort != "low" else base_name
        sig_key = canonical_json(signature)
        sig_by_key.setdefault((name, sig_key), signature)
        order_by_key.setdefault((name, sig_key), idx)
        runs_by_sig[name][sig_key].append((idx, run))

    cohorts: dict[str, dict[str, dict[tuple[str, str, int], dict[str, Any]]]] = defaultdict(lambda: defaultdict(dict))
    for name, sig_map in runs_by_sig.items():
        for sig_key, indexed_runs in sig_map.items():
            evaluable_runs = [
                (idx, run) for idx, run in indexed_runs
                if any(r.get("task_success") is not None for r in qualification_case_rows(run))
            ]
            chosen_runs = evaluable_runs if evaluable_runs else indexed_runs
            bucket = cohorts[name][sig_key]
            for _, run in chosen_runs:
                for row in qualification_case_rows(run):
                    if row.get("case_id") and row.get("strategy") in CONTEXT_MODES:
                        key = row["case_id"], row["strategy"], case_seed(row)
                        previous = bucket.get(key)
                        if (
                            previous is None
                            or previous.get("missing_reason") == "cancelled"
                            or (previous.get("task_success") is None and row.get("task_success") is not None)
                        ):
                            bucket[key] = row

    selected_profiles: dict[str, dict[str, Any]] = {}
    model_rows: dict[str, dict[tuple[str, str, int], dict[str, Any]]] = defaultdict(dict)
    for name, by_sig in cohorts.items():
        # Prefer complete dev+held_out scored normal_context coverage, breaking ties toward the newest cohort
        best_sig = max(
            by_sig,
            key=lambda sk: (
                len({r["case_id"] for r in by_sig[sk].values() if r.get("strategy") == "normal_context" and r.get("split") in ("dev", "held_out") and r.get("task_success") is not None}),
                len(by_sig[sk]),
                -order_by_key[(name, sk)],
            ),
        )
        selected_profiles[name] = sig_by_key[(name, best_sig)]
        model_rows[name] = by_sig[best_sig]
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


_ORG_CASE_METADATA = {case.id: case for case in (*CODING_ORG_CASES, *CODING_CASES)}
_ORG_SINGLE, _ORG_FIXED, _, _ORG_HIGH, _ORG_ADAPTIVE = ORGANIZATION_STRATEGIES


def _org_case_trace(row: dict[str, Any]) -> dict[str, Any]:
    trace = (row.get("extra") or {}).get("organization_trace")
    return trace if isinstance(trace, dict) else {}


def _restructure_admitted(ev: dict[str, Any]) -> bool:
    return bool(ev.get("new_org")) or ev.get("outcome") in {"admitted", "execution_completed"}


def _org_category(row: dict[str, Any]) -> str:
    case = _ORG_CASE_METADATA.get(row.get("case_id"))
    return row.get("category") or (row.get("extra") or {}).get("category") or (case.category if case else "uncategorized")


def _org_tokens(row: dict[str, Any]) -> int | None:
    budget = (row.get("extra") or {}).get("budget") or {}
    if "total_tokens" in budget:
        return budget["total_tokens"]
    calls = (row.get("model_metrics") or {}).get("calls") or []
    counts = [call.get(key) for call in calls for key in ("input_tokens", "output_tokens")]
    if not counts:
        extra_total = (row.get("extra") or {}).get("total_tokens", row.get("total_tokens"))
        if _num(extra_total) is not None:
            return extra_total
        counts = [row.get(key) for key in ("input_tokens", "output_tokens", "orchestrator_input_tokens", "orchestrator_output_tokens")
                  if row.get(key) is not None]
    return sum(counts) if counts and all(_num(value) is not None for value in counts) else None


def _org_sum(values: list[float | int | None]) -> float | int | None:
    return sum(values) if values and all(_num(value) is not None for value in values) else None


def _org_mean(values) -> float | None:
    observed = [value for value in values if _num(value) is not None]
    return sum(observed) / len(observed) if observed else None


def _planning_summaries(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries = []
    for run in runs:
        groups = defaultdict(list)
        for row in run.get("cases", []):
            extra = row.get("extra") or {}
            score = extra.get("planning_evaluation") or {}
            groups[row.get("strategy")].append({
                "case_id": row["case_id"], "seed": case_seed(row), "split": row.get("split"),
                "title": extra.get("title"), "archetype": extra.get("category"), "duration_ms": row.get("duration_ms"),
                "syntax_valid": score.get("syntax_valid", row.get("syntax_valid")),
                "executable_valid": score.get("executable_valid", row.get("tool_execution_ok")),
                "semantic_adequacy": score.get("semantic_adequacy", row.get("task_success")),
                "unnecessary_coordination": (score.get("unnecessary_coordination", extra.get("unnecessary_coordination"))
                                             if score.get("scorable", True) else None),
                "criteria": score.get("criteria"), "organization_spec": extra.get("organization_spec"),
                "reasoning_effort": extra.get("reasoning_effort"), "reasoning_effort_note": extra.get("reasoning_effort_note"),
                "missing_reason": row.get("missing_reason"), "total_tokens": _org_tokens(row),
            })
        for strategy, cases in groups.items():
            def rates(rows):
                n = len(rows)
                scorable = [row for row in rows if type(row["unnecessary_coordination"]) is bool]
                rate = {f"{key}_rate": sum(row[key] is True for row in rows) / n if n else None
                        for key in ("syntax_valid", "executable_valid", "semantic_adequacy")}
                return {
                    **rate, "planned": n, "evaluable": sum(row["semantic_adequacy"] is not None for row in rows),
                    "scorable": len(scorable), "scorable_coverage": len(scorable) / n if n else None,
                    "over_orchestration_rate": _org_mean([int(row["unnecessary_coordination"]) for row in scorable]),
                }

            held_out = rates([row for row in cases if row["split"] == "held_out"])
            qualified = (held_out["syntax_valid_rate"] >= .9 and held_out["executable_valid_rate"] >= .8
                         and held_out["semantic_adequacy_rate"] >= .7 and held_out["scorable_coverage"] >= .8
                         and held_out["over_orchestration_rate"] is not None and held_out["over_orchestration_rate"] <= .2
                         ) if str(strategy).startswith("matched_") and held_out["planned"] == 10 * len(
                             (run.get("config") or {}).get("seeds") or set(row["seed"] for row in cases)) and held_out["planned"] else None
            entries.append({
                "run_id": run["run_id"], "model": _run_model(run), "strategy": strategy,
                "seeds": sorted({row["seed"] for row in cases}),
                **rates(cases), "held_out": held_out, "planning_qualified": qualified, "cases": cases,
                "avg_duration_ms": _org_mean(row["duration_ms"] for row in cases),
                "total_tokens": _org_sum([row["total_tokens"] for row in cases]),
            })
    return entries


def _org_pair(
    base: dict[tuple[str, int], dict[str, Any]], arm: dict[tuple[str, int], dict[str, Any]],
) -> dict[str, Any]:
    keys = sorted(base.keys() | arm.keys())
    matched, rescued, regressed, absent = [], [], [], []
    diffs, lower, upper = defaultdict(list), defaultdict(list), defaultdict(list)
    both_pass = both_fail = base_pass = arm_pass = 0
    for case, seed in keys:
        key = case, seed
        label = f"{case}@{seed}"
        old, new = base.get(key, {}).get("task_success"), arm.get(key, {}).get("task_success")
        lower[case].append(int(new is True) - int(old is not False))
        upper[case].append(int(new is not False) - int(old is True))
        if old is None or new is None:
            absent.append(label)
            continue
        matched.append(key)
        base_pass += int(old)
        arm_pass += int(new)
        diffs[case].append(int(new) - int(old))
        if old and new:
            both_pass += 1
        elif not old and not new:
            both_fail += 1
        elif new:
            rescued.append(label)
        else:
            regressed.append(label)
    n = len(matched)
    delta = _org_mean(_org_mean(diffs[case]) for case in diffs)
    lo, hi = (_org_mean(_org_mean(v) for v in group.values()) for group in (lower, upper))
    return {
        "matched_pairs": n, "planned_pairs": len(keys), "matched_coverage": n / len(keys) if keys else None,
        "base_pass_rate": base_pass / n if n else None, "arm_pass_rate": arm_pass / n if n else None,
        "delta_pp": round(100 * delta, 2) if delta is not None else None, "rescued_cases": rescued,
        "regressed_cases": regressed, "both_pass": both_pass, "both_fail": both_fail, "missing_cases": absent,
        "planned_delta_bounds_pp": [round(100 * lo, 2), round(100 * hi, 2)] if keys else None,
    }


def _org_joint(arm, single, fixed) -> dict[str, Any]:
    common = {key for key in arm.keys() & single.keys() & fixed.keys() if all(
        entries[key].get("task_success") is not None for entries in (arm, single, fixed)
    )}
    matched = {key: arm[key] for key in common}
    pairs = {name: _org_pair({key: rows[key] for key in common}, matched)
             for name, rows in (("single", single), ("fixed", fixed))}
    strata = defaultdict(set)
    for key in common:
        strata[_org_category(arm[key])].add(key[0])
    cluster = {
        case: [_org_mean(int(arm[key]["task_success"]) - int(rows[key]["task_success"])
                         for key in sorted(common) if key[0] == case) for rows in (single, fixed)]
        for case in {key[0] for key in common}
    }
    if cluster:
        rng = random.Random(20261212)
        pools = [sorted(members) for _, members in sorted(strata.items())]
        draws = [[], []]
        for _ in range(10000):
            sample = [case for pool in pools for case in rng.choices(pool, k=len(pool))]
            for position in range(2):
                draws[position].append(sum(cluster[case][position] for case in sample) / len(sample))
        for position, name in enumerate(("single", "fixed")):
            ordered = sorted(draws[position])
            pairs[name]["stratified_bootstrap_97_5_pp"] = [round(100 * ordered[index], 2) for index in (124, 9874)]
    return {"matched_pairs": len(common), "strata": sorted(strata), "single": pairs["single"], "fixed": pairs["fixed"]}


def _org_node_count(trace: dict[str, Any]) -> int:
    return sum(node.get("physical_order") is not None or (
        "physical_order" not in node and node.get("status") not in {"skipped", "blocked", "preserved", "planned"}
    ) for node in trace.get("executed_nodes") or [])


def _org_swap_overhead(trace: dict[str, Any]) -> float | None:
    switches = trace.get("model_switches") or []
    if not switches:
        return None if "mixed" in (trace.get("arm") or "") else 0
    return _org_sum([
        switch["load_duration_ms"] + (switch.get("eviction_duration_ms") or 0)
        if _num(switch.get("load_duration_ms")) is not None else None for switch in switches
    ])


def _org_exposure(row: dict[str, Any]) -> dict[str, int]:
    counts = Counter()
    for event in row.get("events") or []:
        data = event.get("data") or {}
        error = data.get("error_code")
        if event.get("kind") in {"tool_call", "validation"} and error in {"invalid_action", "tool_syntax_failure", "unknown_tool"}:
            counts["tool_protocol_failures"] += 1
        if event.get("kind") == "tool_execution" and error == "edit_not_found":
            counts["exact_anchor_misses"] += 1
        if event.get("kind") == "tool_execution" and (data.get("evidence") or {}).get("anchor_repaired"):
            counts["repaired_anchors"] += 1
    return dict(counts)


@app.get("/api/organization-design")
def api_organization_design() -> dict[str, Any]:
    planning = _planning_summaries(_run_records(PLANNING_ID))
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    entries = []
    catalogue = defaultdict(list)
    for run in _run_records(ORGANIZATION_ID):
        config, model = run.get("config") or {}, _run_model(run)
        strategy_splits = defaultdict(dict)
        for row in run.get("cases") or []:
            case_id, strategy = row.get("case_id"), row.get("strategy")
            if not case_id or not strategy:
                continue
            case = _ORG_CASE_METADATA.get(case_id)
            extra, trace = row.get("extra") or {}, _org_case_trace(row)
            split = row.get("split") or (case.split if case else "unknown")
            title = extra.get("title") or (case.title if case else case_id)
            category = extra.get("category") or (case.category if case else "uncategorized")
            seed = case_seed(row)
            display_model = trace.get("worker_model") or model
            if strategy in {ORGANIZATION_MIXED_STRATEGY, ORGANIZATION_MIXED_ALIAS}:
                display_model = f"{trace.get('designer_model') or 'gpt-oss:20b'} → {display_model}"
            org = trace.get("final_organization") or trace.get("initial_organization") or {}
            effort = trace.get("designer_reasoning_effort") or config.get("designer_reasoning_effort")
            exploratory = strategy == _ORG_ADAPTIVE and effort not in {None, "high"}
            restructure_events = trace.get("restructuring_events") or []
            groups[(case_id, split, title, category)].append({
                "run_id": run["run_id"], "strategy": strategy, "model": display_model, "seed": seed,
                "designer_reasoning_effort": effort, "exploratory": exploratory,
                "task_success": row.get("task_success"), "missing_reason": row.get("missing_reason"),
                "selected_pattern": org.get("selected_pattern"), "rationale": org.get("rationale"),
                "chose_direct": bool(trace.get("chose_direct")), "nodes_count": _org_node_count(trace),
                "rejected_count": len(trace.get("rejected_organizations") or []),
                "restructure_attempted": bool(restructure_events),
                "restructured": any(_restructure_admitted(ev) for ev in restructure_events), "duration_ms": row.get("duration_ms"),
                "total_tokens": _org_tokens(row), "organization_trace": trace,
            })
            historical = (row["case_id"].startswith("CB-") or bool(config.get("harness_isolation"))
                          or strategy in ORGANIZATION_HISTORICAL_STRATEGIES)
            strategy_splits[strategy, split, historical][case_id, seed] = row
        for (strategy, split, historical), rows in strategy_splits.items():
            dims = _run_profile(run)
            dims["residency"] = dims["residency"] or "sequential"
            budget_mode = config.get("budget_mode") or "equal_budget"
            block = canonical_json([model, dims, budget_mode, split, historical])
            designer_effort = config.get("designer_reasoning_effort") or next((
                effort for row in rows.values() if (effort := _org_case_trace(row).get("designer_reasoning_effort"))
            ), None)
            entry = {"run_id": run["run_id"], "model": model, "strategy": strategy, "split": split,
                     "budget_mode": budget_mode, "historical": historical, "block": block, "rows": rows,
                     "designer_reasoning_effort": designer_effort,
                     "designer_temperature": config.get("designer_temperature", config.get("temperature"))}
            entries.append(entry)
            catalogue[block, strategy].append(entry)

    def counterpart(entry, strategy):
        alternatives = catalogue[entry["block"], strategy]
        mixed = entry["strategy"] in {ORGANIZATION_MIXED_STRATEGY, ORGANIZATION_MIXED_ALIAS}
        if strategy == _ORG_HIGH and (mixed or entry["strategy"] == _ORG_ADAPTIVE):
            alternatives = [item for item in alternatives if item["designer_temperature"] == entry["designer_temperature"]]
        # Prefer the same run's experimental block; never replace its nulls with successful reruns.
        same = next((item["rows"] for item in alternatives if item["run_id"] == entry["run_id"]), None)
        merged = {} if same is None else same
        if same is None:
            for item in alternatives:
                for key, value in item["rows"].items():
                    merged.setdefault(key, value)
        return {key: value for key, value in merged.items() if key in entry["rows"]} if mixed else merged

    benchmark, isolation = [], []
    for entry in entries:
        strategy, rows = entry["strategy"], entry["rows"]
        common = {key: entry[key] for key in ("run_id", "model", "split", "budget_mode")}
        if entry["historical"]:
            reverse = dict(zip((_ORG_SINGLE, _ORG_FIXED), ORGANIZATION_HISTORICAL_STRATEGIES))
            if strategy in reverse:
                old = counterpart(entry, reverse[strategy])
                transitions = _org_pair(old, rows)
                isolation.append({
                    **common, **transitions, "historical_strategy": reverse[strategy], "corrected_strategy": strategy,
                    "seeds": sorted({seed for _, seed in old.keys() | rows.keys()}),
                    "historical_pass_rate": transitions["base_pass_rate"], "corrected_pass_rate": transitions["arm_pass_rate"],
                    "historical_exposure": {f"{case}@{seed}": _org_exposure(row) for (case, seed), row in old.items()},
                    "corrected_exposure": {f"{case}@{seed}": _org_exposure(row) for (case, seed), row in rows.items()},
                })
            elif strategy in ORGANIZATION_HISTORICAL_STRATEGIES:
                corrected = _ORG_SINGLE if strategy == ORGANIZATION_HISTORICAL_STRATEGIES[0] else _ORG_FIXED
                if not counterpart(entry, corrected):
                    isolation.append({**common, **_org_pair(rows, {}), "historical_strategy": strategy,
                                      "corrected_strategy": corrected, "seeds": sorted({seed for _, seed in rows})})
            continue
        single, fixed = counterpart(entry, _ORG_SINGLE), counterpart(entry, _ORG_FIXED)
        vs_single, vs_fixed = _org_pair(single, rows), _org_pair(fixed, rows)
        outcomes = [row.get("task_success") for row in rows.values()]
        passed, evaluable = outcomes.count(True), sum(outcome is not None for outcome in outcomes)
        trace = [_org_case_trace(row) for row in rows.values()]
        admitted = [item for item in trace if item.get("initial_organization")]
        direct_admitted = sum(bool(item.get("chose_direct")) for item in admitted)
        restructures = [item for item in trace if item.get("restructuring_events")]
        restructuring_attempts = sum(len(item["restructuring_events"]) for item in restructures)
        restructuring_admitted = sum(_restructure_admitted(ev) for item in restructures for ev in item["restructuring_events"])
        designer_effort = entry["designer_reasoning_effort"]
        exploratory = strategy == _ORG_ADAPTIVE and designer_effort not in {None, "high"}
        joint_key = "joint_exploratory" if exploratory else "joint_primary"
        category_breakdown = {}
        for kind in sorted({_org_category(row) for row in rows.values()}):
            def selection(records):
                return {key: row for key, row in records.items() if _org_category(row) == kind}

            subset = selection(rows)
            scored = [row["task_success"] for row in subset.values() if row.get("task_success") is not None]
            category_breakdown[kind] = {"planned": len(subset), "evaluable": len(scored), "pass_rate": _org_mean(map(int, scored)),
                                        "vs_single": _org_pair(selection(single), subset),
                                        "vs_fixed": _org_pair(selection(fixed), subset)}
        benchmark.append({
            **common, "arm": strategy, "planned": len(rows), "evaluable": evaluable, "passed": passed,
            "designer_reasoning_effort": designer_effort, "exploratory": exploratory,
            "seeds": sorted({seed for _, seed in rows}), "admitted": len(admitted), "direct_admitted": direct_admitted,
            "pass_rate": passed / evaluable if evaluable else None, "verified_yield": passed / len(rows),
            "pass_rates": {"arm": passed / evaluable if evaluable else None,
                           "single_matched": vs_single["base_pass_rate"], "fixed_matched": vs_fixed["base_pass_rate"]},
            "matched_pairs": {"single": vs_single["matched_pairs"], "fixed": vs_fixed["matched_pairs"]},
            "matched_pairs_vs_single": vs_single["matched_pairs"], "matched_pairs_vs_fixed": vs_fixed["matched_pairs"],
            "delta_vs_single_pp": vs_single["delta_pp"], "delta_vs_fixed_pp": vs_fixed["delta_pp"],
            "rescued_cases": {"single": vs_single["rescued_cases"], "fixed": vs_fixed["rescued_cases"]},
            "regressed_cases": {"single": vs_single["regressed_cases"], "fixed": vs_fixed["regressed_cases"]},
            "rescued_vs_single": vs_single["rescued_cases"], "rescued_vs_fixed": vs_fixed["rescued_cases"],
            "regressed_vs_single": vs_single["regressed_cases"], "regressed_vs_fixed": vs_fixed["regressed_cases"],
            "both_pass": {"single": vs_single["both_pass"], "fixed": vs_fixed["both_pass"]},
            "both_fail": {"single": vs_single["both_fail"], "fixed": vs_fixed["both_fail"]},
            "both_pass_vs_single": vs_single["both_pass"], "both_fail_vs_single": vs_single["both_fail"],
            "missing_cases": len(rows) - evaluable, "vs_single": vs_single, "vs_fixed": vs_fixed,
            "direct_choice_rate": _org_mean(int(bool(item.get("chose_direct"))) for item in admitted),
            "direct_choice_rate_over_planned": direct_admitted / len(rows),
            "avg_nodes_executed": _org_mean(_org_node_count(item) for item in admitted),
            "restructuring_attempts": restructuring_attempts, "restructuring_admitted": restructuring_admitted,
            "restructuring_count": restructuring_admitted,
            "restructuring_rescues": sum(any(event.get("verified_after_restructure") is True
                                             and event.get("outcome") == "execution_completed"
                                             for event in item["restructuring_events"]) for item in restructures),
            "avg_latency_ms": _org_mean(row.get("duration_ms") for row in rows.values()),
            "total_tokens": _org_sum([_org_tokens(row) for row in rows.values()]),
            "model_switch_overhead_ms": _org_sum([_org_swap_overhead(item) for item in trace]),
            "category_breakdown": category_breakdown,
            **({"vs_high": _org_pair(counterpart(entry, _ORG_HIGH), rows)}
               if strategy in {_ORG_ADAPTIVE, ORGANIZATION_MIXED_STRATEGY, ORGANIZATION_MIXED_ALIAS} else {}),
            **({joint_key: _org_joint(rows, single, fixed)}
               if strategy == _ORG_ADAPTIVE and entry["split"] == "held_out" and entry["budget_mode"] == "equal_budget" else {}),
        })
    return {
        "planning_runs": planning, "benchmark_comparisons": benchmark, "harness_isolation": isolation,
        "task_organizations": [
            {"case_id": case_id, "split": split, "title": title, "category": category,
             "task": _ORG_CASE_METADATA[case_id].task if case_id in _ORG_CASE_METADATA else None, "arms": arms}
            for (case_id, split, title, category), arms in sorted(groups.items())
        ],
    }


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


def _deployment_observations(records: list[dict[str, Any]], model_label: str) -> tuple[list[dict[str, Any]], str]:
    base_model, effort_filter = _parse_model_label(model_label)
    candidates = []
    for run in records:
        if _run_model(run) != base_model or (run.get("config") or {}).get("budget_mode", "equal_budget") != "equal_budget":
            continue
        run_effort = ((run.get("config") or {}).get("model_profile") or {}).get("reasoning_effort")
        if effort_filter is not None and run_effort != effort_filter:
            continue
        if effort_filter is None and run_effort not in (None, "low"):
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
        base_name, effort_tag = _parse_model_label(name)
        entry = reported.get(name) or (reported.get(base_name, {}) if effort_tag is None else {})
        observed = max(measurements[base_name], default={}, key=lambda row: (
            "pinned" in row.get("config", ""), "settled" in row.get("config", "")))
        facts = (ollama.get("models") or {}).get(base_name, {})
        profile = (ollama.get("profiles") or {}).get(base_name) or facts.get("profile") or {}
        warm = facts.get("warm") or {}
        feasibility = runtime_model_evidence(report, base_name)
        registry = (report.get("registry") or {}).get(base_name) or feasibility.get("registry") or {}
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
        tier = _first(entry.get("evidence_tier"), "MEASURED" if (observed and effort_tag is None) or (facts and effort_tag is None) or success["evaluable"] else None,
                      "NULL" if name in matrix_profiles and matrix_profiles[name]["missing_reason"] else "UNVALIDATED")
        notes = (_first(entry.get("notes"), feasibility.get("why_not_measured"), feasibility.get("status"),
                        facts.get("notes"), observed.get("config"), "") or "")
        if effort_tag:
            notes = f"Reasoning effort={effort_tag}. {notes}".strip()
        if cohort:
            notes = f"{notes} Verified case cohort: {cohort}.".strip()
        loads_ok = _first(entry.get("loads_successfully"), observed.get("generation_ok"), facts.get("generation_ok"))
        stable_ok = _first(entry.get("inference_stable"), warm.get("ok"), True if success["evaluable"] > 0 else None)
        eval_tps_val = _first(entry.get("eval_tps"), observed.get("warm_eval_tok_s"), warm.get("eval_tps"))
        practical_ok = entry.get("multistep_practical")
        if practical_ok is None and loads_ok is not None and stable_ok is not None and _num(eval_tps_val) is not None:
            practical_ok = bool(loads_ok and stable_ok and eval_tps_val >= 2.0 and (effort_tag != "high" or (success["pass_rate"] or 0) >= 0.4))
        summary.append({
            "model": name,
            "architecture": _first(entry.get("architecture"), profile.get("architecture"),
                                   "Dense" if base_name.startswith("qwen2.5-coder:") else "Unknown"),
            "parameters": str(_first(entry.get("parameters"), profile.get("total_parameters_label"),
                                     base_name.split(":")[-1].upper() if re.fullmatch(r"[\d.]+b", base_name.split(":")[-1]) else "Unknown")),
            "active_parameters": _first(entry.get("active_parameters"), f"{active / 1e9:.1f}B" if _num(active) else None),
            "quantization": _first(entry.get("quantization"), profile.get("quantization")),
            "weights_gib": _first(entry.get("weights_gib"), round(weights_bytes / (1024 ** 3), 3) if _num(weights_bytes) else None),
            "loads_successfully": loads_ok,
            "inference_stable": stable_ok,
            "multistep_practical": practical_ok,
            "peak_ram_mb": _first(_maximum(*(m.get("peak_system_ram_mb") for m in memory)), entry.get("peak_ram_mb"), historical_ram),
            "peak_vram_mib": _first(_maximum(*(m.get("peak_vram_mib") for m in memory)), entry.get("peak_vram_mib"),
                                   observed.get("vram_used_max_mib")),
            "eval_tps": eval_tps_val,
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


@app.get("/api/execution-plan")
def api_execution_plan(
    model: str = "qwen2.5-coder:7b",
    experiment: str = "coding_benchmark",
    orchestrator_model: str | None = None,
    base_url: str = DEFAULT_OLLAMA_URL,
    num_ctx: int = 4096,
    case_count: int | None = None,
    strategy_count: int = 1,
    trials: int = 1,
    split: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    reg = _registry()
    resolved_cases = case_count
    if resolved_cases is None:
        cases = (reg.get(experiment) or {}).get("cases") or []
        if split in ("dev", "held_out"):
            cases = [c for c in cases if c.get("split") == split]
        resolved_cases = max(1, len(cases))
    return plan_experiment_execution(
        experiment,
        model,
        orchestrator_model=orchestrator_model or None,
        base_url=base_url,
        num_ctx=(ORGANIZATION_GPT_CONTEXT if experiment in (PLANNING_ID, ORGANIZATION_ID) and model == "gpt-oss:20b"
                 else max(256, num_ctx)),
        case_count=max(1, resolved_cases),
        strategy_count=max(1, strategy_count),
        trials=max(1, trials),
        reasoning_effort=reasoning_effort or None,
    )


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
