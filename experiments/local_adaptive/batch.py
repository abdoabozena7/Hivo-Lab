"""Sequential, resumable batches of Experiment 8 CLI commands (one local model on the GPU at a time).

A batch spec is JSON: {"id": "...", "items": [{"label": "...", "args": ["run", "--task", "DEV-BILLING", ...]}]}.
Items run one after another as `python -m experiments.local_adaptive <args>`. Commands that create runs (`run`,
`replay-plan`, `submit`) must pass an explicit `--run-id`: a finished run is skipped, an interrupted or failed run
(`running`, `interrupted`, `error`) is resumed with `resume --run-id`, and runs labelled by the researcher (any
other status, e.g. `invalid_tooling`) are skipped and reported. Track A probes and check benches are skipped when their
record exists.
Each item writes a log under `results/local_adaptive/raw/batches/<id>/` and one status line to `status.jsonl`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .store import ExperimentStore, safe_component
from .types import PROJECT_ROOT, RAW_DIR

RUN_COMMANDS = ("run", "replay-plan", "submit")
FINISHED = frozenset({"completed", "planner_failed", "plan_unparseable", "cancelled"})
RESUMABLE = frozenset({"running", "interrupted", "error"})


def _option(args: list[str], name: str) -> str | None:
    for index, arg in enumerate(args):
        if arg == name and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return None


def plan_item(item: dict[str, Any], store: ExperimentStore) -> tuple[str, list[str] | None, str]:
    """(action, argv or None, reason): action is run | resume | skip."""
    args = [str(a) for a in item["args"]]
    command = args[0] if args else ""
    if command in RUN_COMMANDS:
        run_id = _option(args, "--run-id")
        if not run_id:
            raise ValueError(f"batch item {item.get('label')!r}: {command} needs an explicit --run-id")
        existing = store.get_run(run_id)
        if existing is None:
            return "run", args, "new run"
        if existing["status"] in FINISHED:
            return "skip", None, f"run {run_id} already {existing['status']}"
        if existing["status"] in RESUMABLE:
            return "resume", ["resume", "--run-id", run_id], f"run {run_id} was {existing['status']}"
        return "skip", None, f"run {run_id} has researcher status {existing['status']}"
    if command == "track-a" and len(args) > 1 and args[1] == "probe":
        from .track_a import TRACK_A_DIR

        label = _option(args, "--label")
        if label and (TRACK_A_DIR / f"{label}.json").exists():
            return "skip", None, f"probe {label} already recorded"
    if command == "check-bench":
        from .check_bench import BENCH_DIR

        label = _option(args, "--label")
        if label and (BENCH_DIR / label / "summary.json").exists():
            return "skip", None, f"check bench {label} already recorded"
    if command == "replan-bench":
        from .replan_bench import BENCH_DIR as REPLAN_BENCH_DIR

        label = _option(args, "--label")
        if label and (REPLAN_BENCH_DIR / label / "summary.json").exists():
            return "skip", None, f"replan bench {label} already recorded"
    return "run", args, "command"


def run_batch(spec_path: Path, *, dry_run: bool = False, store: ExperimentStore | None = None) -> list[dict[str, Any]]:
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    batch_id = safe_component(str(spec.get("id") or Path(spec_path).stem))
    store = store or ExperimentStore()
    out_dir = RAW_DIR / "batches" / batch_id
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for item in spec["items"]:
        label = safe_component(str(item.get("label") or item["args"][0]))
        action, argv, reason = plan_item(item, store)
        entry: dict[str, Any] = {"label": label, "action": action, "reason": reason, "argv": argv}
        if action != "skip" and not dry_run:
            log_path = out_dir / f"{label}.log"
            started = time.time()
            with log_path.open("a", encoding="utf-8") as log:
                log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {action}: {' '.join(argv or [])}\n")
                log.flush()
                proc = subprocess.run([sys.executable, "-m", "experiments.local_adaptive", *(argv or [])],
                                      cwd=PROJECT_ROOT, stdout=log, stderr=subprocess.STDOUT, check=False)
            run_id = _option(item["args"], "--run-id")
            run = store.get_run(run_id) if run_id else None
            entry.update({"exit_code": proc.returncode, "wall_s": round(time.time() - started, 1), "log": str(log_path),
                          "run_status": run["status"] if run else None})
            with (out_dir / "status.jsonl").open("a", encoding="utf-8") as status:
                status.write(json.dumps({**entry, "finished_at": time.time()}) + "\n")
            print(json.dumps(entry), flush=True)
            if proc.returncode != 0 and not spec.get("continue_on_error", False):
                results.append(entry)
                print(f"batch {batch_id}: stopping after a failed command ({label})", flush=True)
                break
        else:
            print(json.dumps(entry), flush=True)
        results.append(entry)
    return results
