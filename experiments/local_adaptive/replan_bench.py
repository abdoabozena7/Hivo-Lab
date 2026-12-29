"""Replan bench: measure High replans as a component on development tasks.

A replan is the planner-model call that revises the plan after a failed integration gate. The bench takes the replan
inputs stored in development runs (`replan:<round>` steps: the previous plan, the outcomes text and the evidence text)
and sends them again under a chosen replan prompt version, seed and planner context, one labelled local call per
input. It records whether High answered within its budget, how long it reasoned (statistics only, never reasoning
text) and the shape of the revised plan (assignments, write-scope sources, inspection-only assignments). The inputs are
rebuilt exactly: rendered with the recorded prompt version they must reproduce the recorded messages SHA. Only
development tasks may be benched (`BENCH_TASKS`); confirmation tasks are refused. Like every Exp 8 command it must not
run while another Exp 8 run uses the local runtime (one model is resident at a time). Records (effective request,
stream statistics, plan text and shape) are written as JSON under `results/local_adaptive/raw/replan_bench/<label>/`;
a label's finished input is never called again.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .fixtures_dev import DEV_FIXTURE_IDS
from .ownership import SCOPE_PLAN_OWNS_SHARED, derive_write_scopes
from .plan_reader import parse_plan
from .planner import classify_planner_result, render_replan_prompt
from .store import ExperimentStore
from .transport import StreamResult, stream_chat
from .types import RAW_DIR, RoleConfig, TaskFixture, canonical_json, sha256_text

BENCH_DIR = RAW_DIR / "replan_bench"
# Development tasks: the dev set, candidate 1's held-out tasks moved to development (J32, J33) and the candidate-2
# confirmation tasks whose replans were benched for candidate 3 (development from J47 on).
BENCH_TASKS = (*DEV_FIXTURE_IDS, "HO-A", "HO-B", "HO-C", "HO-D", "HO2-A", "HO2-B")


def bench_items(store: ExperimentStore, run_ids: list[str], steps: list[str] | None = None, *,
                raw_dir: Path = RAW_DIR) -> list[dict[str, Any]]:
    """The replan inputs stored in `run_ids` (development tasks only). `steps` keeps only run-qualified step keys
    ("<run_id>@replan:<round>")."""
    wanted = set(steps or ())
    items: list[dict[str, Any]] = []
    for run_id in run_ids:
        run = store.get_run(run_id)
        if run is None:
            raise ValueError(f"unknown run {run_id!r}")
        if run["task_id"] not in BENCH_TASKS:
            raise ValueError(f"run {run_id!r} is on {run['task_id']!r}, which is not a development task")
        for step in store.list_steps(run_id):
            payload = step.get("payload") or {}
            if step["step_type"] != "replan" or "evidence_text" not in payload:
                continue
            if wanted and f"{run_id}@{step['step_key']}" not in wanted:
                continue
            previous = _previous_plan(raw_dir / run_id, payload["previous_plan_sha256"])
            if previous is None:
                raise ValueError(f"{run_id} {step['step_key']}: previous plan "
                                 f"{payload['previous_plan_sha256'][:12]} not found")
            outcome = payload.get("outcome") or {}
            stream = outcome.get("stream") or {}
            items.append({
                "run_id": run_id, "task_id": run["task_id"], "step_key": step["step_key"], "previous": previous,
                "outcomes": payload["outcomes_text"], "evidence": payload["evidence_text"],
                "recorded": {"version": outcome.get("prompt_version"), "messages_sha256": outcome.get("messages_sha256"),
                             "stop_class": stream.get("stop_class"), "usable": outcome.get("usable"),
                             "prompt_eval_count": stream.get("prompt_eval_count"),
                             "eval_count": stream.get("eval_count"), "wall_ms": stream.get("wall_ms"),
                             "num_predict": (outcome.get("role_config") or {}).get("num_predict")},
            })
    return items


def _previous_plan(folder: Path, sha: str) -> str | None:
    for path in sorted(Path(folder).glob("*.md")):
        text = path.read_text(encoding="utf-8")
        if sha256_text(text) == sha:
            return text
    return None


def messages_for(task: TaskFixture, item: dict[str, Any], version: str) -> list[dict[str, Any]]:
    return [{"role": "user", "content": render_replan_prompt(task.request, item["previous"], item["outcomes"],
                                                             item["evidence"], version)}]


def plan_shape(task: TaskFixture, text: str) -> dict[str, Any]:
    """Assignments, write-scope sources and inspection-only assignments of a revised plan."""
    if not text.strip():
        return {"assignments": 0, "scope_sources": {}, "inspection_only": 0, "headings": []}
    parsed = parse_plan(text)
    scopes = derive_write_scopes(parsed.assignments, list(task.files), policy=SCOPE_PLAN_OWNS_SHARED,
                                 protected=task.protected_paths)
    sources: dict[str, int] = {}
    for scope in scopes.values():
        sources[scope.source] = sources.get(scope.source, 0) + 1
    return {"assignments": len(parsed.assignments), "scope_sources": sources,
            "inspection_only": sources.get("files_line_none", 0), "headings": [a.heading for a in parsed.assignments]}


def _stream_stats(data: dict[str, Any]) -> dict[str, Any]:
    thinking = data.get("thinking") or {}
    return {"stop_class": data.get("stop_class"), "prompt_eval_count": data.get("prompt_eval_count"),
            "eval_count": data.get("eval_count"), "wall_ms": data.get("wall_ms"),
            "thinking_chars": thinking.get("chars"), "compression_ratio": thinking.get("compression_ratio"),
            "repeated_line_ratio": thinking.get("repeated_line_ratio")}


def run_bench(label: str, cfg: RoleConfig, version: str, items: list[dict[str, Any]], *,
              get_task: Callable[[str], TaskFixture], chat_fn: Callable[..., StreamResult] = stream_chat,
              switcher: Any = None, budget: Callable[[RoleConfig, list[dict[str, Any]]], tuple[RoleConfig, Any]] | None = None,
              out_dir: Path = BENCH_DIR, cancel_event: threading.Event | None = None) -> dict[str, Any]:
    """Send each stored replan input with `cfg` and prompt `version` once, record and summarize the outcomes."""
    folder = Path(out_dir) / label
    records: list[dict[str, Any]] = []
    switched = False
    served: dict[str, Any] = {}  # weights and runtime of the load, recorded with every call
    for item in items:
        task = get_task(item["task_id"])
        recorded = item["recorded"]
        if recorded.get("version") and recorded.get("messages_sha256") and sha256_text(canonical_json(
                messages_for(task, item, recorded["version"]))) != recorded["messages_sha256"]:
            raise ValueError(f"{item['run_id']} {item['step_key']}: rebuilt input does not reproduce the recorded "
                             "messages SHA")
        messages = messages_for(task, item, version)
        messages_sha = sha256_text(canonical_json(messages))
        path = folder / f"{item['run_id']}__{item['step_key'].replace(':', '_')}.json"
        if path.exists():  # resume: a finished input of this label is kept, never called again
            done = json.loads(path.read_text(encoding="utf-8"))
            if "usable" in done and done.get("messages_sha256") == messages_sha \
                    and done.get("seed") == cfg.sampling.seed:
                records.append(done)
                continue
            raise ValueError(f"{path} exists with different settings; use a new label")
        sent, budget_record = budget(cfg, messages) if budget is not None else (cfg, None)
        if switcher is not None and not switched:
            event = switcher.switch_to(cfg)
            if not getattr(event, "ok", True):
                raise RuntimeError(f"model switch failed for {cfg.model}: {getattr(event, 'error', None)}")
            switched = True
            served = {"model_digest": getattr(event, "target_digest", None),
                      "runtime_version": getattr(event, "runtime_version", None)}
        started = time.time()
        result = chat_fn(sent, messages, cancel_event=cancel_event)
        usable, failure = classify_planner_result(result)
        record = {
            "label": label, "run_id": item["run_id"], "task_id": item["task_id"], "step_key": item["step_key"],
            "version": version, "seed": cfg.sampling.seed, "num_ctx": cfg.num_ctx, "output_budget": budget_record,
            "messages_sha256": messages_sha, "reconstruction_ok": True, "prompt_chars": len(messages[0]["content"]),
            "recorded": recorded, "started_unix": started, "role_config": sent.to_dict(), **served,
            "effective_request": getattr(result, "effective_request", None),
            "stream": _stream_stats(result.to_dict()), "usable": usable, "failure": failure,
            "plan_text": result.content, "plan_shape": plan_shape(task, result.content if usable else ""),
        }
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        records.append(record)
        print(json.dumps({"label": label, "run": item["run_id"], "step": item["step_key"], "usable": usable,
                          "failure": failure, "eval": record["stream"]["eval_count"],
                          "assignments": record["plan_shape"]["assignments"]}), flush=True)
    summary = {"label": label, "version": version, "seed": cfg.sampling.seed, "num_ctx": cfg.num_ctx,
               "role_config": cfg.to_dict(), "items": len(records),
               "answered": sum(1 for r in records if r.get("usable")),
               "eval_tokens": [(r.get("stream") or {}).get("eval_count") for r in records],
               "wall_s": [round(((r.get("stream") or {}).get("wall_ms") or 0) / 1000) for r in records]}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary
