"""Check bench: measure the check writer as a component on development tasks.

The check writer turns one assignment brief into pytest checks that gate integration, so a wrong check blocks a
correct worker and a missing check lets a wrong one through. The bench takes the briefs the check writer actually
received in stored runs (`checkwrite:<round>:<index>` steps), and either scores the outputs recorded in those runs
(`historical`) or calls the check writer again with a chosen effort and prompt version (one labelled local call
per brief). Each check module is scored against the task's reference solution (a failing check is wrong) and its
baseline (a check that already passes there does not discriminate). Reference solutions only score; they never
reach a model. Only development tasks may be benched (`BENCH_TASKS`); confirmation tasks are refused.
Records (effective request, stream statistics without reasoning text, checks, scores) are written as JSON under
`results/local_adaptive/raw/check_bench/<label>/`.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import workspace as ws
from .fixtures_dev import DEV_FIXTURE_IDS
from .plan_checks import checks_source
from .planner import classify_planner_result, render_check_writer_prompt
from .store import ExperimentStore
from .transport import StreamResult, stream_chat
from .types import RAW_DIR, SANDBOX_ROOT, RoleConfig, TaskFixture, canonical_json, sha256_text

BENCH_DIR = RAW_DIR / "check_bench"
BENCH_SANDBOX = SANDBOX_ROOT / "_check_bench"
# Held-out tasks whose traces informed candidate 2 and that were moved to development (journal J32, J33).
BENCH_TASKS = (*DEV_FIXTURE_IDS, "HO-A", "HO-B", "HO-C", "HO-D")
CHECK_PATH = "plan_checks/test_bench_checks.py"
_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def (test_\w*)\s*\(", re.M)
_STEP_KEY = re.compile(r"^checkwrite:(\d+):(\d+)$")


def bench_items(store: ExperimentStore, run_ids: list[str]) -> list[dict[str, Any]]:
    """The briefs the check writer received in `run_ids`, with the recorded outputs (development tasks only).

    A brief already listed (same task, heading and text, e.g. from a run with the same seed) is listed once."""
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for run_id in run_ids:
        run = store.get_run(run_id)
        if run is None:
            raise ValueError(f"unknown run {run_id!r}")
        if run["task_id"] not in BENCH_TASKS:
            raise ValueError(f"run {run_id!r} is on {run['task_id']!r}, which is not a development task")
        for step in store.list_steps(run_id):
            match = _STEP_KEY.match(step["step_key"])
            if step["step_type"] != "checkwrite" or match is None or step.get("status") not in ("done", "failed"):
                continue
            round_, index = int(match.group(1)), int(match.group(2))
            parse = store.get_step(run_id, f"parse:{round_}")
            assignment = ((parse or {}).get("payload") or {}).get("parsed", {}).get("assignments", [])[index]
            key = (run["task_id"], assignment["heading"], assignment["brief"])
            if key in seen:
                continue
            seen.add(key)
            outcome = (step["payload"] or {}).get("outcome") or {}
            items.append({
                "task_id": run["task_id"], "run_id": run_id, "step_key": step["step_key"], "round": round_,
                "index": index, "heading": assignment["heading"], "brief": assignment["brief"],
                "recorded": {"effort": (outcome.get("role_config") or {}).get("think"),
                             "version": outcome.get("prompt_version"), "usable": outcome.get("usable"),
                             "failure": outcome.get("failure"), "text": outcome.get("plan_text") or "",
                             "stream": _stream_stats(outcome.get("stream") or {})},
            })
    return items


def _stream_stats(stream: dict[str, Any]) -> dict[str, Any]:
    thinking = stream.get("thinking") or {}
    return {"stop_class": stream.get("stop_class"), "prompt_eval_count": stream.get("prompt_eval_count"),
            "eval_count": stream.get("eval_count"), "wall_ms": stream.get("wall_ms"),
            "thinking_chars": thinking.get("chars"), "compression_ratio": thinking.get("compression_ratio"),
            "repeated_line_ratio": thinking.get("repeated_line_ratio")}


def _run_checks(files: dict[str, str], source: str) -> dict[str, Any]:
    root = ws.new_workspace(f"bench_{uuid.uuid4().hex[:12]}", root=BENCH_SANDBOX)
    try:
        ws.materialize({**files, CHECK_PATH: source}, root)
        summary = ws.run_pytest(root, [CHECK_PATH], timeout_s=120)
    finally:
        ws.remove_tree(root.parent)
    return {"passed": summary.passed, "failed": summary.failed, "errors": summary.errors,
            "collected": summary.collected, "failing": list(summary.failing_tests),
            "runner_error": summary.runner_error, "timed_out": summary.timed_out}


def score_checks(task: TaskFixture, source: str) -> dict[str, Any]:
    """Run a check module against the reference solution and the baseline of `task`.

    wrong = cases failing on the reference; discriminating = cases passing on the reference and failing on the
    baseline (every passing case when the baseline cannot even collect the module, e.g. a missing function)."""
    if not task.reference_files:
        raise ValueError(f"{task.id}: no reference solution to score against")
    reference = _run_checks({**task.files, **task.reference_files}, source)
    baseline = _run_checks(dict(task.files), source)
    collected = reference["collected"]
    if collected == 0:
        wrong, correct, discriminating = max(1, reference["failed"] + reference["errors"]), 0, 0
    else:
        wrong, correct = reference["failed"] + reference["errors"], max(0, reference["passed"])
        if baseline["collected"] != collected:
            discriminating = correct
        else:
            discriminating = len(set(baseline["failing"]) - set(reference["failing"]))
    return {
        "tests": len(_TEST_DEF.findall(source)), "cases": collected, "reference": reference, "baseline": baseline,
        "wrong": wrong, "correct": correct, "discriminating": discriminating,
        "tooling_error": bool(reference["runner_error"] or baseline["runner_error"]),
    }


def _score(task: TaskFixture, text: str, usable: bool, failure: str | None) -> dict[str, Any]:
    source, error = checks_source(text) if usable else (None, failure)
    if source is None:
        return {"source": None, "error": error or "no pytest test functions", "score": None}
    return {"source": source, "error": None, "score": score_checks(task, source)}


def _summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [r["score"] for r in records if r.get("score")]
    return {
        "items": len(records), "answered": len(scored),
        "unanswered": sum(1 for r in records if not r.get("score")),
        "cases": sum(s["cases"] for s in scored), "wrong_cases": sum(s["wrong"] for s in scored),
        "correct_cases": sum(s["correct"] for s in scored),
        "discriminating_cases": sum(s["discriminating"] for s in scored),
        "items_with_wrong_checks": sum(1 for s in scored if s["wrong"]),
        "tooling_errors": sum(1 for s in scored if s["tooling_error"]),
        "wall_s": round(sum((r.get("stream") or {}).get("wall_ms") or 0 for r in records) / 1000, 1),
        "output_tokens": sum((r.get("stream") or {}).get("eval_count") or 0 for r in records),
    }


def _write_record(label: str, record: dict[str, Any], out_dir: Path) -> None:
    folder = out_dir / label
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{record['run_id']}__{record['step_key'].replace(':', '_')}.json"
    (folder / name).write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str), encoding="utf-8")


def _write(label: str, records: list[dict[str, Any]], meta: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    folder = out_dir / label
    folder.mkdir(parents=True, exist_ok=True)
    for record in records:
        _write_record(label, record, out_dir)
    summary = {**meta, "label": label, "summary": _summary(records),
               "per_item": [{k: record.get(k) for k in ("task_id", "run_id", "step_key", "heading", "error")}
                            | {"score": {k: (record.get("score") or {}).get(k)
                                         for k in ("tests", "cases", "wrong", "correct", "discriminating")}
                               if record.get("score") else None,
                               "stream": record.get("stream")} for record in records]}
    (folder / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str),
                                         encoding="utf-8")
    return summary


def score_recorded(label: str, items: list[dict[str, Any]], *, get_task: Callable[[str], TaskFixture],
                   out_dir: Path = BENCH_DIR) -> dict[str, Any]:
    """Score the check-writer outputs recorded in the source runs (no model call)."""
    records = []
    for item in items:
        recorded = item["recorded"]
        scored = _score(get_task(item["task_id"]), recorded["text"], bool(recorded["usable"]), recorded["failure"])
        records.append({**{k: item[k] for k in ("task_id", "run_id", "step_key", "round", "index", "heading")},
                        "mode": "recorded", "effort": recorded["effort"], "version": recorded["version"],
                        "stream": recorded["stream"], **scored})
    return _write(label, records, {"mode": "recorded"}, out_dir)


def run_bench(label: str, cfg: RoleConfig, version: str, items: list[dict[str, Any]], *,
              get_task: Callable[[str], TaskFixture], chat_fn: Callable[..., StreamResult] = stream_chat,
              switcher: Any = None, budget: Callable[[RoleConfig, list[dict[str, Any]]], tuple[RoleConfig, Any]] | None = None,
              out_dir: Path = BENCH_DIR, cancel_event: threading.Event | None = None) -> dict[str, Any]:
    """Call the check writer once per item with `cfg` and prompt `version`, and score every answer."""
    if switcher is not None:
        event = switcher.switch_to(cfg)
        if not getattr(event, "ok", True):
            raise RuntimeError(f"model switch failed for {cfg.model}: {getattr(event, 'error', None)}")
    records = []
    for item in items:
        task = get_task(item["task_id"])
        messages = [{"role": "user", "content": render_check_writer_prompt(task.request, item["heading"],
                                                                           item["brief"], version)}]
        sent, budget_record = budget(cfg, messages) if budget is not None else (cfg, None)
        started = time.time()
        result = chat_fn(sent, messages, cancel_event=cancel_event)
        usable, failure = classify_planner_result(result)
        records.append({**{k: item[k] for k in ("task_id", "run_id", "step_key", "round", "index", "heading")},
                        "mode": "call", "effort": cfg.think, "version": version, "started_unix": started,
                        "role_config": sent.to_dict(), "output_budget": budget_record,
                        "messages_sha256": sha256_text(canonical_json(messages)),
                        "effective_request": getattr(result, "effective_request", None),
                        "stream": _stream_stats(result.to_dict()), "usable": usable, "failure": failure,
                        "text": result.content, **_score(task, result.content, usable, failure)})
        _write_record(label, records[-1], out_dir)  # kept even if the bench is interrupted later
        print(json.dumps({"label": label, "step": item["step_key"], "run": item["run_id"], "usable": usable,
                          "failure": failure, "score": {k: (records[-1].get("score") or {}).get(k)
                                                        for k in ("cases", "wrong", "discriminating")}}), flush=True)
    return _write(label, records, {"mode": "call", "effort": cfg.think, "version": version,
                                   "role_config": cfg.to_dict()}, out_dir)
