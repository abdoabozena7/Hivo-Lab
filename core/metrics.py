"""Measured metrics, resource snapshots, and SQLite persistence for Hivo Lab."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
from typing import Any
import uuid

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
DB_PATH = RESULTS_DIR / "hivo_lab.db"


@dataclass
class ResourceSnapshot:
    """Measured host resource usage. Unavailable values stay None (never estimated)."""

    process_ram_mb: float | None = None
    system_ram_used_mb: float | None = None
    system_ram_total_mb: float | None = None
    gpu_name: str | None = None
    vram_used_mib: float | None = None
    vram_total_mib: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def capture_resources() -> ResourceSnapshot:
    snap = ResourceSnapshot()
    if psutil is not None:
        try:
            proc = psutil.Process()
            snap.process_ram_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            vm = psutil.virtual_memory()
            snap.system_ram_used_mb = round(vm.used / (1024 * 1024), 1)
            snap.system_ram_total_mb = round(vm.total / (1024 * 1024), 1)
        except Exception:
            pass

    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            shell=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first_line = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) == 3:
                snap.gpu_name = parts[0]
                snap.vram_used_mib = float(parts[1])
                snap.vram_total_mib = float(parts[2])
    except Exception:
        pass

    return snap


@dataclass
class CaseResult:
    case_id: str
    split: str  # "dev" | "held_out"
    strategy: str
    trial: int
    task_success: bool
    syntax_valid: bool | None = None
    tool_execution_ok: bool | None = None
    failure_category: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    orchestrator_input_tokens: int | None = None
    orchestrator_output_tokens: int | None = None
    orchestrator_latency_ms: float | None = None
    duration_ms: float = 0.0
    retries: int = 0
    cost_usd: float | None = None
    validation: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sum_optional_ints(values: list[int | None]) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _sum_optional_floats(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return round(sum(present), 6) if present else None


def summarize_strategy(strategy: str, results: list[CaseResult]) -> dict[str, Any]:
    total = len(results)
    if total == 0:
        return {
            "strategy": strategy,
            "total_cases": 0,
            "task_success_rate": None,
            "tool_call_validity_rate": None,
            "tool_execution_success_rate": None,
            "input_tokens": None,
            "output_tokens": None,
            "orchestrator_input_tokens": None,
            "orchestrator_output_tokens": None,
            "orchestrator_latency_ms": None,
            "avg_duration_ms": None,
            "total_duration_ms": 0.0,
            "total_retries": 0,
            "cost_usd": None,
            "failure_categories": {},
            "split_breakdown": {},
        }

    successes = sum(1 for r in results if r.task_success)
    syntax_measured = [r for r in results if r.syntax_valid is not None]
    exec_measured = [r for r in results if r.tool_execution_ok is not None]

    failures: dict[str, int] = {}
    for r in results:
        if not r.task_success:
            cat = r.failure_category or "unknown_failure"
            failures[cat] = failures.get(cat, 0) + 1

    splits: dict[str, dict[str, Any]] = {}
    for split_name in sorted({r.split for r in results}):
        sub = [r for r in results if r.split == split_name]
        splits[split_name] = {
            "total": len(sub),
            "passed": sum(1 for r in sub if r.task_success),
            "success_rate": round(sum(1 for r in sub if r.task_success) / len(sub), 4),
        }

    total_duration = round(sum(r.duration_ms for r in results), 2)
    return {
        "strategy": strategy,
        "total_cases": total,
        "passed_cases": successes,
        "task_success_rate": round(successes / total, 4),
        "tool_call_validity_rate": (
            round(sum(1 for r in syntax_measured if r.syntax_valid) / len(syntax_measured), 4)
            if syntax_measured
            else None
        ),
        "tool_execution_success_rate": (
            round(sum(1 for r in exec_measured if r.tool_execution_ok) / len(exec_measured), 4)
            if exec_measured
            else None
        ),
        "input_tokens": _sum_optional_ints([r.input_tokens for r in results]),
        "output_tokens": _sum_optional_ints([r.output_tokens for r in results]),
        "orchestrator_input_tokens": _sum_optional_ints([r.orchestrator_input_tokens for r in results]),
        "orchestrator_output_tokens": _sum_optional_ints([r.orchestrator_output_tokens for r in results]),
        "orchestrator_latency_ms": _sum_optional_floats([r.orchestrator_latency_ms for r in results]),
        "avg_duration_ms": round(total_duration / total, 2),
        "total_duration_ms": total_duration,
        "total_retries": sum(r.retries for r in results),
        "cost_usd": _sum_optional_floats([r.cost_usd for r in results]),
        "failure_categories": failures,
        "split_breakdown": splits,
    }


def make_run_record(
    *,
    experiment: str,
    config: dict[str, Any],
    case_results: list[CaseResult],
    resources_before: ResourceSnapshot,
    resources_after: ResourceSnapshot,
    status: str = "completed",
    run_id: str | None = None,
) -> dict[str, Any]:
    strategies_order: list[str] = []
    for r in case_results:
        if r.strategy not in strategies_order:
            strategies_order.append(r.strategy)

    summaries = {
        strat: summarize_strategy(strat, [r for r in case_results if r.strategy == strat])
        for strat in strategies_order
    }
    return {
        "run_id": run_id or uuid.uuid4().hex[:12],
        "experiment": experiment,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "config": config,
        "resources": {
            "before": resources_before.to_dict(),
            "after": resources_after.to_dict(),
        },
        "summaries": summaries,
        "cases": [r.to_dict() for r in case_results],
    }


def _connect_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            experiment TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL,
            model TEXT,
            strategies_json TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )
    return conn


def save_run(run_record: dict[str, Any], db_path: Path = DB_PATH) -> str:
    """Persist a completed or cancelled experiment run to SQLite."""
    conn = _connect_db(db_path)
    try:
        strategies = list((run_record.get("summaries") or {}).keys())
        model_name = (run_record.get("config") or {}).get("model")
        conn.execute(
            """
            INSERT OR REPLACE INTO runs
            (run_id, experiment, created_at, status, model, strategies_json, summary_json, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_record["run_id"],
                run_record["experiment"],
                run_record["created_at"],
                run_record["status"],
                model_name,
                json.dumps(strategies),
                json.dumps(run_record.get("summaries") or {}),
                json.dumps(run_record),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return str(run_record["run_id"])


def list_runs(experiment: str | None = None, limit: int = 50, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    conn = _connect_db(db_path)
    try:
        if experiment:
            rows = conn.execute(
                """
                SELECT run_id, experiment, created_at, status, model, strategies_json, summary_json
                FROM runs WHERE experiment = ? ORDER BY created_at DESC LIMIT ?
                """,
                (experiment, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT run_id, experiment, created_at, status, model, strategies_json, summary_json
                FROM runs ORDER BY created_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
    finally:
        conn.close()

    return [
        {
            "run_id": row[0],
            "experiment": row[1],
            "created_at": row[2],
            "status": row[3],
            "model": row[4],
            "strategies": json.loads(row[5]),
            "summaries": json.loads(row[6]),
        }
        for row in rows
    ]


def get_run(run_id: str, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    if not db_path.exists():
        return None
    conn = _connect_db(db_path)
    try:
        row = conn.execute("SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None
