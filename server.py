"""Thin FastAPI server exposing Hivo Lab experiments, live SSE events, and persisted runs."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import queue
import threading
from typing import Any, Callable
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.metrics import capture_resources, get_run, list_runs
from core.models import DEFAULT_OLLAMA_URL, list_ollama_models
from core.tools import TOOL_SPECS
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
                persist=True,
                on_event=on_ev,
                cancel_event=cancel_ev,
                run_id=rid,
            ),
        },
    }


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
        persist=True,
        on_event=on_event,
        cancel_event=cancel_event,
        run_id=run_id,
    )


ACTIVE_RUNS: dict[str, ActiveRun] = {}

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
    record = get_run(run_id)
    if record is not None:
        return record
    active = ACTIVE_RUNS.get(run_id)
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

    run_id = uuid.uuid4().hex[:12]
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
