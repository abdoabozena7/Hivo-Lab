"""SQLite store for Experiment 8: runs, checkpointed steps and model-call records (WAL mode).

This is Experiment 8's own database (`results/local_adaptive/exp8.db` by default). It refuses the historical
Hivo Lab and Experiment 7 databases. JSON is stored compactly and only what callers pass is stored; callers never
pass private reasoning text. Raw artifacts (plans, transcripts, summaries) live under `raw_dir/<run_id>/`.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from .types import DB_PATH, PROJECT_ROOT, RAW_DIR

PROTECTED_DATABASES = (
    PROJECT_ROOT / "results" / "hivo_lab.db",
    PROJECT_ROOT / "results" / "adaptive_prompting" / "exp7.db",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    arm TEXT,
    task_id TEXT,
    status TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    summary_json TEXT
);
CREATE TABLE IF NOT EXISTS steps (
    run_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    step_type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at REAL,
    finished_at REAL,
    payload_json TEXT,
    PRIMARY KEY (run_id, step_key)
);
CREATE TABLE IF NOT EXISTS model_calls (
    run_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    step_key TEXT,
    role TEXT NOT NULL,
    model TEXT NOT NULL,
    digest TEXT,
    effective_request_json TEXT,
    response_json TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, call_id)
);
CREATE INDEX IF NOT EXISTS idx_runs_kind ON runs (kind, created_at);
CREATE INDEX IF NOT EXISTS idx_model_calls_step ON model_calls (run_id, step_key);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _default(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, Path):
        return str(value)
    return str(value)


def dumps(value: Any) -> str | None:
    """Compact JSON (no whitespace, UTF-8 kept); `None` stays SQL NULL."""
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_default)


def _loads(text: str | None) -> Any:
    return None if text is None else json.loads(text)


def safe_component(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(name))
    if cleaned in ("", ".", ".."):
        raise ValueError(f"invalid path component {name!r}")
    return cleaned


class ExperimentStore:
    """Experiment 8 run store. Each operation opens and closes its own connection (safe across resumes)."""

    def __init__(self, db_path: Path = DB_PATH, raw_dir: Path = RAW_DIR) -> None:
        self.db_path = Path(db_path)
        self.raw_dir = Path(raw_dir)
        resolved = self.db_path.resolve()
        if any(resolved == protected.resolve() for protected in PROTECTED_DATABASES):
            raise ValueError(f"refusing to use a historical database: {self.db_path}")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -------------------------------------------------------------------------------------------- runs

    def create_run(self, run_id: str, *, kind: str = "task", arm: str | None = None, task_id: str | None = None,
                   config: dict[str, Any] | None = None, status: str = "running") -> dict[str, Any]:
        with self._connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO runs (run_id, created_at, kind, arm, task_id, status, config_json, summary_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (run_id, utc_now(), kind, arm, task_id, status, dumps(config or {})),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"run {run_id!r} already exists") from exc
        return self.get_run(run_id)  # type: ignore[return-value]

    def update_run(self, run_id: str, *, status: str | None = None, summary: dict[str, Any] | None = None,
                   config: dict[str, Any] | None = None) -> None:
        sets: list[str] = []
        values: list[Any] = []
        for column, value in (("status", status), ("summary_json", dumps(summary)), ("config_json", dumps(config))):
            if value is not None:
                sets.append(f"{column} = ?")
                values.append(value)
        if not sets:
            return
        with self._connect() as conn:
            cursor = conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id = ?", (*values, run_id))
            if cursor.rowcount == 0:
                raise KeyError(f"unknown run {run_id!r}")

    @staticmethod
    def _run_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"], "created_at": row["created_at"], "kind": row["kind"], "arm": row["arm"],
            "task_id": row["task_id"], "status": row["status"], "config": _loads(row["config_json"]) or {},
            "summary": _loads(row["summary_json"]),
        }

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._run_row(row) if row else None

    def list_runs(self, limit: int = 50, kind: str | None = None) -> list[dict[str, Any]]:
        """Newest first."""
        query = "SELECT * FROM runs"
        params: list[Any] = []
        if kind is not None:
            query += " WHERE kind = ?"
            params.append(kind)
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._run_row(row) for row in rows]

    # ------------------------------------------------------------------------------------------- steps

    def put_step(self, run_id: str, step_key: str, step_type: str, status: str, payload: Any,
                 started_at: float | None = None, finished_at: float | None = None) -> None:
        """Insert or update one checkpointed step (`started_at` is kept when not given again)."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO steps (run_id, step_key, step_type, status, started_at, finished_at, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (run_id, step_key) DO UPDATE SET step_type = excluded.step_type, "
                "status = excluded.status, started_at = COALESCE(excluded.started_at, steps.started_at), "
                "finished_at = excluded.finished_at, payload_json = excluded.payload_json",
                (run_id, step_key, step_type, status, started_at, finished_at, dumps(payload)),
            )

    @staticmethod
    def _step_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"], "step_key": row["step_key"], "step_type": row["step_type"],
            "status": row["status"], "started_at": row["started_at"], "finished_at": row["finished_at"],
            "payload": _loads(row["payload_json"]),
        }

    def get_step(self, run_id: str, step_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM steps WHERE run_id = ? AND step_key = ?", (run_id, step_key)).fetchone()
        return self._step_row(row) if row else None

    def list_steps(self, run_id: str, step_type: str | None = None) -> list[dict[str, Any]]:
        """Steps in the order they were first recorded."""
        query = "SELECT * FROM steps WHERE run_id = ?"
        params: list[Any] = [run_id]
        if step_type is not None:
            query += " AND step_type = ?"
            params.append(step_type)
        with self._connect() as conn:
            rows = conn.execute(query + " ORDER BY rowid", params).fetchall()
        return [self._step_row(row) for row in rows]

    # ------------------------------------------------------------------------------------- model calls

    def record_model_call(self, run_id: str, step_key: str | None, role: str, model: str, digest: str | None,
                          effective_request: dict[str, Any] | None, response: dict[str, Any] | None) -> str:
        """Append one model call and return its run-local call id (`c00001`, `c00002`, ...)."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT COUNT(*) FROM model_calls WHERE run_id = ?", (run_id,)).fetchone()[0]
            call_id = f"c{count + 1:05d}"
            conn.execute(
                "INSERT INTO model_calls (run_id, call_id, step_key, role, model, digest, effective_request_json, "
                "response_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, call_id, step_key, role, model, digest, dumps(effective_request), dumps(response), utc_now()),
            )
        return call_id

    def list_model_calls(self, run_id: str, step_key: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM model_calls WHERE run_id = ?"
        params: list[Any] = [run_id]
        if step_key is not None:
            query += " AND step_key = ?"
            params.append(step_key)
        with self._connect() as conn:
            rows = conn.execute(query + " ORDER BY call_id", params).fetchall()
        return [
            {"run_id": row["run_id"], "call_id": row["call_id"], "step_key": row["step_key"], "role": row["role"],
             "model": row["model"], "digest": row["digest"],
             "effective_request": _loads(row["effective_request_json"]), "response": _loads(row["response_json"]),
             "created_at": row["created_at"]}
            for row in rows
        ]

    # --------------------------------------------------------------------------------------- raw files

    def raw_path(self, run_id: str, *parts: str) -> Path:
        """Path under `raw_dir/<run_id>/`; parent directories are created. Traversal is refused."""
        base = self.raw_dir / safe_component(run_id)
        pieces: list[str] = []
        for part in parts:
            for piece in PurePosixPath(str(part).replace("\\", "/")).parts:
                if piece in ("/", ".", "..") or ":" in piece:
                    raise ValueError(f"invalid raw path part {part!r}")
                pieces.append(piece)
        path = base.joinpath(*pieces)
        (path.parent if pieces else path).mkdir(parents=True, exist_ok=True)
        return path

    def write_raw_text(self, run_id: str, relpath: str, text: str) -> Path:
        path = self.raw_path(run_id, relpath)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def write_raw_json(self, run_id: str, relpath: str, data: Any) -> Path:
        path = self.raw_path(run_id, relpath)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=_default), encoding="utf-8",
                        newline="\n")
        return path


def elapsed_s(step: dict[str, Any]) -> float:
    """Wall time of a stored step (0 for unfinished steps)."""
    started, finished = step.get("started_at"), step.get("finished_at")
    return round(finished - started, 3) if started is not None and finished is not None else 0.0
