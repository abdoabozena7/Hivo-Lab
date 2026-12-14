"""Measured metrics, resource snapshots, and SQLite persistence for Hivo Lab."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
from statistics import median
import subprocess
from typing import Any
import uuid

from .observability import FAILURE_TAXONOMY, redact_secrets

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
    task_success: bool | None
    syntax_valid: bool | None = None
    tool_execution_ok: bool | None = None
    failure_category: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    orchestrator_input_tokens: int | None = None
    orchestrator_output_tokens: int | None = None
    orchestrator_latency_ms: float | None = None
    duration_ms: float | None = 0.0
    retries: int = 0
    cost_usd: float | None = None
    validation: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    model_metrics: dict[str, Any] = field(default_factory=dict)
    hardware_telemetry: dict[str, Any] = field(default_factory=dict)
    orchestration_metrics: dict[str, Any] = field(default_factory=dict)
    artifact_metrics: dict[str, Any] = field(default_factory=dict)
    failure_attribution: dict[str, Any] = field(default_factory=dict)
    missing_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sum_optional_ints(values: list[int | None]) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _sum_optional_floats(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return round(sum(present), 6) if present else None


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _measurement(value: Any) -> float | None:
    return float(value) if type(value) in {int, float} and math.isfinite(value) and value >= 0 else None


_MODEL_ROLES = ("worker", "orchestrator", "verifier")
_TOKEN_FIELDS = ("input_tokens", "output_tokens")


def _model_calls(result: CaseResult) -> list[dict[str, Any]] | None:
    metrics = result.model_metrics
    calls = metrics.get("calls")
    if isinstance(calls, list):
        return [call if isinstance(call, dict) else {} for call in calls]
    if "provider" in metrics and "model" in metrics:
        return [metrics]
    return None


def _call_role(record: dict[str, Any]) -> str:
    role = record.get("role")
    if role in ("planner", "orchestrator"):
        return "orchestrator"
    return "verifier" if role == "verifier" else "worker"


def _role_counter(result: CaseResult, role: str, counter: str) -> int | None:
    metrics = result.orchestration_metrics
    value = _count(metrics.get(f"{role}_{counter}"))
    if value is None and role == "orchestrator":
        value = _count(metrics.get(f"planner_{counter}"))
    return value


def _incomplete_usage(record: dict[str, Any]) -> bool:
    return any(_count(record.get(field)) is None for field in _TOKEN_FIELDS)


def _case_token_usage(
    result: CaseResult, calls: list[dict[str, Any]] | None
) -> tuple[int | None, dict[str, int | None], set[str]]:
    requests = 0
    responses = []
    for event in result.events:
        if not isinstance(event, dict):
            continue
        if event.get("kind") == "model_request":
            requests += 1
        elif event.get("kind") == "model_response":
            data = event.get("data")
            responses.append(data if isinstance(data, dict) else {})

    role_counts = {role: _role_counter(result, role, "model_calls") for role in _MODEL_ROLES}
    counted_roles = _sum_optional_ints(list(role_counts.values()))
    explicit = _count(result.model_metrics.get("total_model_calls"))
    if explicit is not None:
        count = explicit
    elif calls is not None:
        count = len(calls)
    elif counted_roles is not None:
        count = counted_roles
    else:
        count = max(requests, len(responses)) or None

    has_case_rollups = any(
        _count(getattr(result, field if role == "worker" else f"{role}_{field}", None)) is not None
        or _role_counter(result, role, field) is not None
        for role in _MODEL_ROLES
        for field in _TOKEN_FIELDS
    )
    # Older traces can describe the same planner call already charged to a worker rollup.
    usage_records = calls if calls is not None else ([] if has_case_rollups else responses)
    observed = {}
    incomplete: set[str] = set()
    known_role_gaps = 0
    for role, role_count in role_counts.items():
        details = [call for call in usage_records if _call_role(call) == role]
        counters = []
        for direction in _TOKEN_FIELDS:
            legacy_key = direction if role == "worker" else f"{role}_{direction}"
            value = _count(getattr(result, legacy_key, None))
            if value is None:
                value = _role_counter(result, role, direction)
            if value is None:
                value = _sum_optional_ints([_count(call.get(direction)) for call in details])
            counters.append(value)
        observed[role] = _sum_optional_ints(counters)
        role_gap = max(0, (role_count or 0) - len(details)) if calls is not None else 0
        known_role_gaps += role_gap
        if (
            role_gap
            or any(_incomplete_usage(call) for call in details)
            or ((role_count or details or observed[role] is not None) and any(v is None for v in counters))
        ):
            incomplete.add(role)

    # Older recorders may log unmeasured attempts even when case rollups have some tokens.
    if calls is None:
        incomplete.update(_call_role(response) for response in responses if _incomplete_usage(response))
    expected = max(count or 0, counted_roles or 0, requests, len(responses))
    detailed_count = len(calls) if calls is not None else len(responses) if responses else None
    if detailed_count is None:
        unknown_coverage = (
            (counted_roles is not None and counted_roles < expected)
            or (all(value is None for value in observed.values())
                and (expected > 0 or (count is None and result.task_success is not None)))
        )
    else:
        unknown_coverage = detailed_count + known_role_gaps < expected
    if unknown_coverage:
        incomplete.update(_MODEL_ROLES)
    return count, observed, incomplete


def _duration_statistics(results: list[CaseResult]) -> dict[str, float | None]:
    measured = [(r, ms) for r in results if (ms := _measurement(r.duration_ms)) is not None]
    durations = sorted(ms for _, ms in measured)
    duration_sum = sum(durations)
    p95 = None
    if durations:
        index = (len(durations) - 1) * 0.95
        low, high = math.floor(index), math.ceil(index)
        p95 = round(durations[low] + (index - low) * (durations[high] - durations[low]), 2)
    successes = sum(r.task_success is True for r, _ in measured)
    return {
        "total_duration_ms": round(duration_sum, 2) if durations else None,
        "avg_duration_ms": round(duration_sum / len(durations), 2) if durations else None,
        "median_duration_ms": round(median(durations), 2) if durations else None,
        "p95_duration_ms": p95,
        "success_per_minute": round(successes * 60_000.0 / duration_sum, 2) if duration_sum > 0 else None,
    }


def _summarize_observability(results: list[CaseResult]) -> dict[str, Any]:
    call_counts = []
    role_tokens: dict[str, list[int | None]] = {role: [] for role in _MODEL_ROLES}
    incomplete: set[str] = set()
    rates: dict[str, list[float]] = {"prompt_tps": [], "eval_tps": []}
    for result in results:
        calls = _model_calls(result)
        count, observed, unknown_roles = _case_token_usage(result, calls)
        call_counts.append(count)
        for role, tokens in observed.items():
            role_tokens[role].append(tokens)
        incomplete.update(unknown_roles)
        for record in calls if calls is not None else [result.model_metrics]:
            for name, values in rates.items():
                if (value := _measurement(record.get(name))) is not None:
                    values.append(value)

    subtotals = {role: _sum_optional_ints(values) for role, values in role_tokens.items()}
    observed_tokens = _sum_optional_ints([*subtotals.values(), 0 if 0 in call_counts else None])
    peak_fields = ("peak_vram_mib", "peak_system_ram_mb", "peak_server_rss_mb", "peak_lab_rss_mb")
    return {
        "total_model_calls": _sum_optional_ints(call_counts) if results else 0,
        **{f"total_{role}_tokens": None if role in incomplete else tokens for role, tokens in subtotals.items()},
        "total_tokens": None if incomplete else observed_tokens,
        "observed_tokens_subtotal": observed_tokens,
        **{f"avg_{name}": round(sum(values) / len(values), 2) if values else None for name, values in rates.items()},
        **{
            name: max(
                (value for result in results if (value := _measurement(result.hardware_telemetry.get(name))) is not None),
                default=None,
            )
            for name in peak_fields
        },
    }


def _case_outcomes(results: list[CaseResult]) -> dict[str, Any]:
    planned = len(results)
    passed = sum(r.task_success is True for r in results)
    failed = sum(r.task_success is False for r in results)
    evaluable = sum(r.task_success is not None for r in results)
    failures: dict[str, int] = {}
    taxonomy: dict[str, int] = {}
    missing: dict[str, int] = {}
    for r in results:
        if r.task_success is False:
            category = r.failure_category or "unknown_failure"
            failures[category] = failures.get(category, 0) + 1
            cause = r.failure_attribution.get("primary_cause", r.failure_category)
            cause = cause if isinstance(cause, str) and cause in FAILURE_TAXONOMY else "unknown"
            taxonomy[cause] = taxonomy.get(cause, 0) + 1
        elif r.task_success is None:
            reason = r.missing_reason or "unknown"
            missing[reason] = missing.get(reason, 0) + 1
    return {
        "total_cases": planned,
        "planned_cases": planned,
        "evaluable_cases": evaluable,
        "passed_cases": passed,
        "failed_cases": failed,
        "missing_cases": planned - evaluable,
        "task_success_rate": round(passed / evaluable, 4) if evaluable else None,
        "planned_yield_rate": round(passed / planned, 4) if planned else None,
        "failure_categories": failures,
        "failure_taxonomy_counts": taxonomy,
        "missing_reasons": missing,
    }


def summarize_strategy(strategy: str, results: list[CaseResult]) -> dict[str, Any]:
    syntax_measured = [r for r in results if r.syntax_valid is not None]
    exec_measured = [r for r in results if r.tool_execution_ok is not None]

    splits: dict[str, dict[str, Any]] = {}
    for split_name in sorted({r.split for r in results}):
        sub = [r for r in results if r.split == split_name]
        outcomes = _case_outcomes(sub)
        splits[split_name] = {
            "total": outcomes["total_cases"],
            "passed": outcomes["passed_cases"],
            "success_rate": outcomes["task_success_rate"],
            **outcomes,
            **_duration_statistics(sub),
        }

    return {
        "strategy": strategy,
        **_case_outcomes(results),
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
        "total_retries": sum(r.retries for r in results),
        "cost_usd": _sum_optional_floats([r.cost_usd for r in results]),
        "split_breakdown": splits,
        **_duration_statistics(results),
        **_summarize_observability(results),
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
    payload = redact_secrets(run_record)
    conn = _connect_db(db_path)
    try:
        strategies = list((payload.get("summaries") or {}).keys())
        model_name = (payload.get("config") or {}).get("model")
        conn.execute(
            """
            INSERT OR REPLACE INTO runs
            (run_id, experiment, created_at, status, model, strategies_json, summary_json, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["run_id"],
                payload["experiment"],
                payload["created_at"],
                payload["status"],
                model_name,
                json.dumps(strategies),
                json.dumps(payload.get("summaries") or {}),
                json.dumps(payload),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return str(payload["run_id"])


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


def _checkpoint_identity(payload: dict[str, Any]) -> str:
    identity = {key: payload[key] for key in ("case_id", "strategy", "trial")}
    extra = payload.get("extra") or {}
    identity.update({key: extra[key] for key in ("context_mode", "budget_mode", "model_profile") if key in extra})
    return json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _checkpoint_columns(conn: sqlite3.Connection) -> set[str]:
    return {row[1] for row in conn.execute("PRAGMA table_info(case_checkpoints)")}


_INSERT_CHECKPOINT = """
    INSERT INTO case_checkpoints (run_id, cell_key, manifest_hash, case_id, strategy, trial, updated_at, payload_json)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def _prepare_checkpoint_table(conn: sqlite3.Connection) -> None:
    columns = _checkpoint_columns(conn)
    if "cell_key" in columns:
        return
    if columns:
        conn.execute("ALTER TABLE case_checkpoints RENAME TO case_checkpoints_v1")
    conn.execute("""
        CREATE TABLE case_checkpoints (
            run_id TEXT NOT NULL,
            cell_key TEXT NOT NULL,
            manifest_hash TEXT,
            case_id TEXT NOT NULL,
            strategy TEXT NOT NULL,
            trial INTEGER NOT NULL,
            updated_at TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (run_id, cell_key)
        )
    """)
    if columns:
        for run_id, case_id, strategy, trial, updated_at, raw in conn.execute("""
            SELECT run_id, case_id, strategy, trial, updated_at, payload_json FROM case_checkpoints_v1
        """):
            payload = redact_secrets(json.loads(raw))
            conn.execute(_INSERT_CHECKPOINT, (
                run_id, _checkpoint_identity(payload), None, case_id, strategy, trial, updated_at, json.dumps(payload),
            ))
        conn.execute("DROP TABLE case_checkpoints_v1")


def save_case_checkpoint(
    run_id: str,
    case_result: CaseResult | dict[str, Any],
    db_path: Path = DB_PATH,
    *,
    cell_key: str | None = None,
    manifest_hash: str | None = None,
) -> None:
    """Commit one planned cell; replacements must match its identity and manifest."""
    payload = redact_secrets(case_result.to_dict() if isinstance(case_result, CaseResult) else case_result)
    identity = _checkpoint_identity(payload)
    key = identity if cell_key is None else cell_key
    if not key or redact_secrets(key) != key or redact_secrets(manifest_hash) != manifest_hash:
        raise ValueError("Checkpoint keys must be nonempty and must not contain credentials")
    conn = _connect_db(db_path)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            _prepare_checkpoint_table(conn)
            existing = conn.execute(
                "SELECT manifest_hash, payload_json FROM case_checkpoints WHERE run_id = ? AND cell_key = ?",
                (run_id, key),
            ).fetchone()
            if existing is not None:
                if existing[0] != manifest_hash:
                    raise ValueError("Manifest hash mismatch for existing checkpoint")
                if _checkpoint_identity(json.loads(existing[1])) != identity:
                    raise ValueError("Checkpoint cell_key is already bound to a different planned cell")
            conn.execute(
                _INSERT_CHECKPOINT + """
                ON CONFLICT (run_id, cell_key)
                DO UPDATE SET updated_at = excluded.updated_at, payload_json = excluded.payload_json
                """,
                (run_id, key, manifest_hash, payload["case_id"], payload["strategy"], payload["trial"],
                 datetime.now(timezone.utc).isoformat(), json.dumps(payload)),
            )
    finally:
        conn.close()


def load_case_checkpoints(
    run_id: str,
    db_path: Path = DB_PATH,
    *,
    cell_key: str | None = None,
    expected_manifest_hash: str | None = None,
    manifest_hash: str | None = None,
) -> list[dict[str, Any]]:
    """Load case payloads after validating the optional manifest for the entire run."""
    if manifest_hash is not None:
        if expected_manifest_hash not in (None, manifest_hash):
            raise ValueError("Conflicting expected manifest hashes")
        expected_manifest_hash = manifest_hash
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("BEGIN")
        columns = _checkpoint_columns(conn)
        if not columns:
            return []
        if "cell_key" not in columns:
            legacy = conn.execute("""
                SELECT payload_json FROM case_checkpoints WHERE run_id = ? ORDER BY strategy, case_id, trial
            """, (run_id,)).fetchall()
            if legacy and expected_manifest_hash is not None:
                raise ValueError("Manifest hash mismatch: legacy checkpoints are unbound")
            payloads = [json.loads(raw) for (raw,) in legacy]
            return [payload for payload in payloads
                    if cell_key is None or _checkpoint_identity(redact_secrets(payload)) == cell_key]
        rows = conn.execute("""
            SELECT cell_key, manifest_hash, payload_json FROM case_checkpoints WHERE run_id = ?
            ORDER BY strategy, case_id, trial, cell_key
        """, (run_id,)).fetchall()
    finally:
        conn.close()
    if expected_manifest_hash is not None and any(row[1] != expected_manifest_hash for row in rows):
        raise ValueError("Manifest hash mismatch for saved checkpoints")
    return [json.loads(raw) for key, _, raw in rows if cell_key is None or key == cell_key]


def export_run_json(run_record: dict[str, Any], out_dir: Path | None = None) -> Path:
    """Atomically publish a complete JSON export alongside any previous run exports."""
    if out_dir is None:
        out_dir = RESULTS_DIR / "runs"
    run_id = run_record["run_id"]
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", run_id):
        raise ValueError("run_id must be a safe filename component")
    payload = json.dumps(redact_secrets(run_record), ensure_ascii=False, indent=2) + "\n"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{run_id}.json"
    staging = out_dir / f".{uuid.uuid4().hex}.json"
    try:
        staging.write_text(payload, encoding="utf-8")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
    return path
