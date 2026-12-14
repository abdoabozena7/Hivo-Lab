"""Experiment 2 runner: Direct Small vs Symmetric Decomposition vs Asymmetric Delegation.

Records worker and orchestrator token usage + latency separately so comparisons
never obscure extra compute or cost.
"""

from __future__ import annotations

import argparse
import difflib
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import tempfile
import threading
import time
from typing import Any

from core.metrics import CaseResult, capture_resources, export_run_json, make_run_record, save_run
from core.models import DEFAULT_OLLAMA_URL, ModelConfig
from core.runtime import SEQUENTIAL_COORDINATOR
call_model = SEQUENTIAL_COORDINATOR.call_sequential
from core.runner import EventCallback, EventRecorder, RunCancelled
from core.tools import execute_tool, materialize_files, resolve_sandbox_path
from experiments.decomposition.cases import DecompositionCase, get_cases

EXPERIMENT_ID = "decomposition"
STRATEGIES = ["direct_small", "symmetric_decomposition", "asymmetric_delegation"]
STRATEGY_DESCRIPTIONS = {
    "direct_small": "Baseline: Small worker model edits all required files directly without decomposition.",
    "symmetric_decomposition": "Small model decomposes into a file-scoped subtask DAG and executes each subtask.",
    "asymmetric_delegation": "Strong orchestrator decomposes into subtasks & reviews escalations; weak worker executes edits.",
}

EXPERIMENT_META = {
    "id": EXPERIMENT_ID,
    "title": "Experiment 2 — Asymmetric Task Delegation",
    "question": "Can a strong orchestrator enable a weak local worker to complete multi-file tasks beyond its standalone capabilities?",
    "supports_orchestrator": True,
    "strategies": [
        {"id": s, "label": s.replace("_", " ").title(), "description": STRATEGY_DESCRIPTIONS[s]}
        for s in STRATEGIES
    ],
}

MULTI_FILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        }
    },
    "required": ["files"],
}

SINGLE_FILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "content": {"type": "string"},
    },
    "required": ["path", "content"],
}

PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subtasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "target_file": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "instructions": {"type": "string"},
                },
                "required": ["id", "title", "target_file", "depends_on", "instructions"],
            },
        }
    },
    "required": ["subtasks"],
}

ESCALATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "target_file": {"type": "string"},
        "diagnosis": {"type": "string"},
        "refined_instructions": {"type": "string"},
    },
    "required": ["target_file", "diagnosis", "refined_instructions"],
}


def _snapshot_files(ws: Path, paths: list[str]) -> str:
    blocks = []
    for rel in sorted(paths):
        p = ws / rel
        if p.exists():
            blocks.append(f"### FILE: {rel}\n```python\n{p.read_text(encoding='utf-8')}```")
    return "\n\n".join(blocks)


def _apply_file_update(ws: Path, allowed_files: set[str], rel_path: str, new_content: str) -> tuple[bool, str, str | None]:
    resolved, rel, err = resolve_sandbox_path(ws, rel_path)
    if err or resolved is None or rel is None:
        return False, "", err or "Invalid path"
    if rel not in allowed_files:
        return False, "", f"Target '{rel}' is not one of the editable source files {sorted(allowed_files)}."

    before = resolved.read_text(encoding="utf-8") if resolved.exists() else ""
    after = new_content.replace("\r\n", "\n")
    if after and not after.endswith("\n"):
        after += "\n"
    resolved.write_text(after, encoding="utf-8", newline="\n")
    diff = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
    )
    return True, diff, None


def _order_subtasks(subtasks: list[dict[str, Any]], allowed_files: set[str]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, st in enumerate(subtasks):
        if not isinstance(st, dict):
            continue
        tf = str(st.get("target_file") or "").strip().replace("\\", "/")
        if tf not in allowed_files:
            continue
        sid = str(st.get("id") or f"step_{idx + 1}").strip()
        if sid in seen_ids:
            sid = f"{sid}_{idx + 1}"
        seen_ids.add(sid)
        deps = [str(d).strip() for d in (st.get("depends_on") or []) if isinstance(d, str)]
        cleaned.append(
            {
                "id": sid,
                "title": str(st.get("title") or f"Edit {tf}"),
                "target_file": tf,
                "depends_on": deps,
                "instructions": str(st.get("instructions") or ""),
            }
        )

    valid_ids = {s["id"] for s in cleaned}
    for s in cleaned:
        s["depends_on"] = [d for d in s["depends_on"] if d in valid_ids and d != s["id"]]

    by_id = {s["id"]: s for s in cleaned}
    sorter: TopologicalSorter[str] = TopologicalSorter()
    for s in cleaned:
        sorter.add(s["id"], *s["depends_on"])
    try:
        order = list(sorter.static_order())
        return [by_id[sid] for sid in order]
    except CycleError:
        return cleaned


def _validate_workspace_tests(ws: Path, test_file: str) -> tuple[bool, str, dict[str, Any]]:
    res = execute_tool(ws, "run_tests", {"target": test_file}, test_timeout_seconds=15.0)
    passed = bool(res.ok and res.evidence.get("passed") is True)
    return passed, res.output or (res.error or ""), {"passed": passed, "exit_code": res.evidence.get("exit_code"), "output": res.output}


def run_single_case(
    case: DecompositionCase,
    strategy: str,
    worker_cfg: ModelConfig,
    orchestrator_cfg: ModelConfig,
    *,
    max_retries: int = 1,
    trial: int = 1,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> CaseResult:
    recorder = EventRecorder(
        context={"experiment": EXPERIMENT_ID, "strategy": strategy, "case_id": case.case_id, "trial": trial},
        on_event=on_event,
        cancel_event=cancel_event,
    )

    worker_in_tok: list[int] = []
    worker_out_tok: list[int] = []
    orch_in_tok: list[int] = []
    orch_out_tok: list[int] = []
    orch_lat_ms: list[float] = []
    costs: list[float] = []
    retries = 0
    task_tree: list[dict[str, Any]] = []
    syntax_valid_all = True
    tool_exec_ok_all = True

    def _record_usage(resp, *, is_orchestrator: bool) -> None:
        if is_orchestrator:
            if resp.input_tokens is not None:
                orch_in_tok.append(resp.input_tokens)
            if resp.output_tokens is not None:
                orch_out_tok.append(resp.output_tokens)
            orch_lat_ms.append(resp.latency_ms)
        else:
            if resp.input_tokens is not None:
                worker_in_tok.append(resp.input_tokens)
            if resp.output_tokens is not None:
                worker_out_tok.append(resp.output_tokens)
        if resp.cost_usd is not None:
            costs.append(resp.cost_usd)

    allowed_files = set(case.source_files.keys())

    recorder.emit(
        "input",
        f"Case {case.case_id} ({strategy})",
        data={
            "case_id": case.case_id,
            "title": case.title,
            "split": case.split,
            "prompt": case.prompt,
            "strategy": strategy,
            "worker_model": worker_cfg.model,
            "orchestrator_model": orchestrator_cfg.model if strategy == "asymmetric_delegation" else None,
            "files": sorted(allowed_files),
        },
    )

    with tempfile.TemporaryDirectory(prefix="hivo_exp2_") as tmp:
        ws = materialize_files(Path(tmp), {**case.source_files, case.test_file_path: case.test_file_content})

        failure_category: str | None = None
        final_validation: dict[str, Any] = {"passed": False}

        if strategy == "direct_small":
            last_err = ""
            for attempt in range(max_retries + 1):
                recorder.check_cancelled()
                prompt = (
                    f"Complete the following multi-file Python task:\n\n{case.prompt}\n\n"
                    f"Current workspace files:\n{_snapshot_files(ws, list(allowed_files))}\n\n"
                    'Return JSON `{"files": [{"path": "<filename>", "content": "<full updated python file>"}]}` '
                    "containing the complete updated contents of every file that needs to change."
                )
                if last_err:
                    prompt += f"\n\nPrevious attempt failed validation:\n{last_err}\nFix all issues cleanly."

                msgs = [
                    {"role": "system", "content": "You are a precise Python developer. Output valid JSON matching the schema."},
                    {"role": "user", "content": prompt},
                ]
                recorder.emit("model_request", f"Direct worker request (attempt {attempt + 1})", data={"model": worker_cfg.model, "prompt": prompt})
                resp = call_model(worker_cfg, msgs, response_schema=MULTI_FILE_SCHEMA)
                _record_usage(resp, is_orchestrator=False)
                recorder.emit(
                    "model_response",
                    f"Direct worker response ({resp.latency_ms} ms)",
                    ok=resp.ok,
                    data={"model": worker_cfg.model, "latency_ms": resp.latency_ms, "input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens, "content": resp.content, "error": resp.error},
                )

                t0 = time.perf_counter()
                modified: list[str] = []
                diffs: list[str] = []
                apply_err: str | None = None
                try:
                    data = json.loads(resp.content)
                    file_entries = data.get("files") if isinstance(data, dict) else None
                    if not isinstance(file_entries, list) or not file_entries:
                        syntax_valid_all = False
                        apply_err = "Empty or invalid files array"
                    else:
                        for entry in file_entries:
                            ok_a, diff, err_a = _apply_file_update(ws, allowed_files, str(entry.get("path", "")), str(entry.get("content", "")))
                            if ok_a:
                                modified.append(str(entry.get("path")))
                                if diff:
                                    diffs.append(diff)
                            else:
                                tool_exec_ok_all = False
                                apply_err = err_a
                except Exception as exc:
                    syntax_valid_all = False
                    apply_err = f"JSON parse error: {exc}"

                combined_diff = "\n".join(diffs)
                recorder.emit(
                    "tool_execution",
                    f"Applied direct edits ({len(modified)} files)",
                    ok=apply_err is None,
                    data={"modified_files": modified, "diff": combined_diff, "error": apply_err},
                )

                passed, test_out, val = _validate_workspace_tests(ws, case.test_file_path)
                final_validation = val
                task_tree.append(
                    {
                        "id": f"direct_attempt_{attempt + 1}",
                        "title": f"Direct multi-file edit (attempt {attempt + 1})",
                        "depends_on": [],
                        "assigned_model": worker_cfg.model,
                        "status": "passed" if passed else "failed",
                        "input": case.prompt,
                        "output": f"Modified: {modified}" if not apply_err else apply_err,
                        "modified_files": modified,
                        "diff": combined_diff,
                        "validation": val,
                        "escalated": False,
                        "error": None if passed else (apply_err or test_out[:400]),
                        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
                )
                if passed:
                    break
                last_err = apply_err or test_out[:600]
                if attempt < max_retries:
                    retries += 1
            if not final_validation.get("passed"):
                failure_category = "parse_error" if not syntax_valid_all else "tests_failed"

        else:
            # Strategy B (symmetric_decomposition) or Strategy C (asymmetric_delegation)
            is_asym = strategy == "asymmetric_delegation"
            planner_cfg = orchestrator_cfg if is_asym else worker_cfg

            plan_prompt = (
                f"Decompose this multi-file Python task into ordered, file-scoped subtasks (one target file per subtask) "
                f"with explicit `depends_on` edges so a small coding model can execute each file edit independently.\n\n"
                f"Task:\n{case.prompt}\n\n"
                f"Editable files: {sorted(allowed_files)}\n\n"
                f"Current workspace files:\n{_snapshot_files(ws, list(allowed_files))}\n\n"
                "For each subtask include exact function signatures, imports, and edge cases in `instructions`."
            )
            recorder.check_cancelled()
            recorder.emit(
                "model_request",
                f"Planner ({planner_cfg.model}) decomposing task",
                data={"role": "planner", "model": planner_cfg.model, "prompt": plan_prompt},
            )
            plan_resp = call_model(
                planner_cfg,
                [
                    {"role": "system", "content": "You are a precise software architect. Output a valid subtask DAG JSON."},
                    {"role": "user", "content": plan_prompt},
                ],
                response_schema=PLAN_SCHEMA,
            )
            _record_usage(plan_resp, is_orchestrator=is_asym)
            recorder.emit(
                "model_response",
                f"Plan generated ({plan_resp.latency_ms} ms)",
                ok=plan_resp.ok,
                data={"role": "planner", "model": planner_cfg.model, "latency_ms": plan_resp.latency_ms, "input_tokens": plan_resp.input_tokens, "output_tokens": plan_resp.output_tokens, "content": plan_resp.content, "error": plan_resp.error},
            )

            ordered_subtasks: list[dict[str, Any]] = []
            try:
                plan_obj = json.loads(plan_resp.content) if plan_resp.ok else {}
                raw_subtasks = plan_obj.get("subtasks") if isinstance(plan_obj, dict) else []
                ordered_subtasks = _order_subtasks(raw_subtasks or [], allowed_files)
            except Exception:
                syntax_valid_all = False

            if not ordered_subtasks:
                syntax_valid_all = False
                failure_category = "plan_parse_error"
            else:
                for st in ordered_subtasks:
                    recorder.check_cancelled()
                    st_start = time.perf_counter()
                    tf = st["target_file"]
                    worker_prompt = (
                        f"You are executing subtask `{st['id']}`: {st['title']}\n"
                        f"Target file to update: `{tf}`\n\n"
                        f"Instructions:\n{st['instructions']}\n\n"
                        f"Current workspace files:\n{_snapshot_files(ws, list(allowed_files))}\n\n"
                        f'Return JSON `{{"path": "{tf}", "content": "<complete updated python code for {tf}>"}}`.'
                    )
                    recorder.emit(
                        "model_request",
                        f"Worker ({worker_cfg.model}) -> {st['id']} ({tf})",
                        data={"subtask_id": st["id"], "target_file": tf, "model": worker_cfg.model, "prompt": worker_prompt},
                    )
                    w_resp = call_model(
                        worker_cfg,
                        [
                            {"role": "system", "content": "You are a focused Python worker. Output only valid JSON matching the schema."},
                            {"role": "user", "content": worker_prompt},
                        ],
                        response_schema=SINGLE_FILE_SCHEMA,
                    )
                    _record_usage(w_resp, is_orchestrator=False)
                    recorder.emit(
                        "model_response",
                        f"Worker response for {st['id']} ({w_resp.latency_ms} ms)",
                        ok=w_resp.ok,
                        data={"subtask_id": st["id"], "model": worker_cfg.model, "latency_ms": w_resp.latency_ms, "input_tokens": w_resp.input_tokens, "output_tokens": w_resp.output_tokens, "content": w_resp.content, "error": w_resp.error},
                    )

                    diff_text = ""
                    err_text: str | None = None
                    ok_apply = False
                    try:
                        w_obj = json.loads(w_resp.content) if w_resp.ok else {}
                        ok_apply, diff_text, err_text = _apply_file_update(
                            ws, allowed_files, str(w_obj.get("path") or tf), str(w_obj.get("content") or "")
                        )
                    except Exception as exc:
                        syntax_valid_all = False
                        err_text = f"Worker JSON error: {exc}"

                    if not ok_apply:
                        tool_exec_ok_all = False

                    recorder.emit(
                        "tool_execution",
                        f"Updated {tf}" if ok_apply else f"Failed update {tf}",
                        ok=ok_apply,
                        data={"subtask_id": st["id"], "path": tf, "diff": diff_text, "error": err_text},
                    )

                    task_tree.append(
                        {
                            "id": st["id"],
                            "title": st["title"],
                            "depends_on": st["depends_on"],
                            "assigned_model": worker_cfg.model,
                            "target_files": [tf],
                            "status": "passed" if ok_apply else "failed",
                            "input": st["instructions"],
                            "output": f"Updated {tf}" if ok_apply else (err_text or "failed"),
                            "modified_files": [tf] if ok_apply else [],
                            "diff": diff_text,
                            "escalated": False,
                            "error": err_text,
                            "duration_ms": round((time.perf_counter() - st_start) * 1000.0, 2),
                        }
                    )

                passed, test_out, val = _validate_workspace_tests(ws, case.test_file_path)
                final_validation = val

                # Retry / Escalation if tests failed
                for retry_idx in range(max_retries):
                    if passed:
                        break
                    recorder.check_cancelled()
                    retries += 1
                    esc_start = time.perf_counter()
                    if is_asym:
                        # Escalate to strong orchestrator for diagnosis + refined worker instruction
                        esc_prompt = (
                            f"The worker completed all subtasks, but independent tests failed.\n\n"
                            f"Original task:\n{case.prompt}\n\n"
                            f"Current workspace files:\n{_snapshot_files(ws, list(allowed_files))}\n\n"
                            f"Test failure output:\n{test_out[:800]}\n\n"
                            f"Identify the single file from {sorted(allowed_files)} that needs fixing and provide exact "
                            "line-level refined instructions for the small worker model."
                        )
                        recorder.emit(
                            "escalation",
                            f"Escalation #{retry_idx + 1} to {orchestrator_cfg.model}",
                            ok=False,
                            data={"model": orchestrator_cfg.model, "test_output": test_out[:600]},
                        )
                        esc_resp = call_model(
                            orchestrator_cfg,
                            [
                                {"role": "system", "content": "You are a senior reviewer diagnosing test failures. Output JSON matching the schema."},
                                {"role": "user", "content": esc_prompt},
                            ],
                            response_schema=ESCALATION_SCHEMA,
                        )
                        _record_usage(esc_resp, is_orchestrator=True)
                        try:
                            esc_obj = json.loads(esc_resp.content) if esc_resp.ok else {}
                            fix_file = str(esc_obj.get("target_file") or "").strip().replace("\\", "/")
                            fix_instr = str(esc_obj.get("refined_instructions") or esc_obj.get("diagnosis") or "")
                        except Exception:
                            fix_file = sorted(allowed_files)[-1]
                            fix_instr = f"Fix test failure:\n{test_out[:500]}"
                        if fix_file not in allowed_files:
                            fix_file = sorted(allowed_files)[-1]
                    else:
                        fix_file = ordered_subtasks[-1]["target_file"]
                        fix_instr = f"Tests failed with:\n{test_out[:600]}\nFix `{fix_file}` so all requirements pass."

                    repair_prompt = (
                        f"Fix `{fix_file}` based on these instructions:\n{fix_instr}\n\n"
                        f"Current workspace files:\n{_snapshot_files(ws, list(allowed_files))}\n\n"
                        f'Return JSON `{{"path": "{fix_file}", "content": "<complete updated python file>"}}`.'
                    )
                    w_fix = call_model(
                        worker_cfg,
                        [
                            {"role": "system", "content": "You are a focused Python worker. Output only valid JSON."},
                            {"role": "user", "content": repair_prompt},
                        ],
                        response_schema=SINGLE_FILE_SCHEMA,
                    )
                    _record_usage(w_fix, is_orchestrator=False)

                    diff_fix = ""
                    err_fix: str | None = None
                    ok_fix = False
                    try:
                        wf_obj = json.loads(w_fix.content) if w_fix.ok else {}
                        ok_fix, diff_fix, err_fix = _apply_file_update(
                            ws, allowed_files, str(wf_obj.get("path") or fix_file), str(wf_obj.get("content") or "")
                        )
                    except Exception as exc:
                        err_fix = str(exc)

                    recorder.emit(
                        "tool_execution",
                        f"Repair edit on {fix_file}",
                        ok=ok_fix,
                        data={"path": fix_file, "diff": diff_fix, "error": err_fix, "escalated": is_asym},
                    )
                    passed, test_out, val = _validate_workspace_tests(ws, case.test_file_path)
                    final_validation = val
                    task_tree.append(
                        {
                            "id": f"repair_{retry_idx + 1}",
                            "title": f"{'Escalated repair' if is_asym else 'Worker retry'}: {fix_file}",
                            "depends_on": [ordered_subtasks[-1]["id"]],
                            "assigned_model": worker_cfg.model,
                            "target_files": [fix_file],
                            "status": "passed" if passed else "failed",
                            "input": fix_instr,
                            "output": f"Repaired {fix_file}" if ok_fix else (err_fix or "failed"),
                            "modified_files": [fix_file] if ok_fix else [],
                            "diff": diff_fix,
                            "validation": val,
                            "escalated": is_asym,
                            "error": None if passed else (err_fix or test_out[:400]),
                            "duration_ms": round((time.perf_counter() - esc_start) * 1000.0, 2),
                        }
                    )

                if not final_validation.get("passed"):
                    failure_category = failure_category or "tests_failed"

    passed_final = bool(final_validation.get("passed"))
    recorder.emit(
        "validation",
        "Independent pytest PASSED" if passed_final else "Independent pytest FAILED",
        ok=passed_final,
        data=final_validation,
    )
    recorder.emit(
        "result",
        "PASS" if passed_final else f"FAIL: {failure_category or 'tests_failed'}",
        ok=passed_final,
        data={"task_success": passed_final, "retries": retries, "duration_ms": recorder.elapsed_ms},
    )

    return CaseResult(
        case_id=case.case_id,
        split=case.split,
        strategy=strategy,
        trial=trial,
        task_success=passed_final,
        syntax_valid=syntax_valid_all,
        tool_execution_ok=tool_exec_ok_all,
        failure_category=None if passed_final else (failure_category or "tests_failed"),
        input_tokens=sum(worker_in_tok) if worker_in_tok else None,
        output_tokens=sum(worker_out_tok) if worker_out_tok else None,
        orchestrator_input_tokens=sum(orch_in_tok) if orch_in_tok else None,
        orchestrator_output_tokens=sum(orch_out_tok) if orch_out_tok else None,
        orchestrator_latency_ms=round(sum(orch_lat_ms), 2) if orch_lat_ms else None,
        duration_ms=recorder.elapsed_ms,
        retries=retries,
        cost_usd=round(sum(costs), 6) if costs else None,
        validation=final_validation,
        events=recorder.events,
        extra={"title": case.title, "task_tree": task_tree},
    )


def run_experiment(
    *,
    worker_model: str = "qwen2.5-coder:1.5b",
    orchestrator_model: str = "qwen2.5-coder:7b",
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_URL,
    api_key: str | None = None,
    strategies: list[str] | None = None,
    case_ids: list[str] | None = None,
    split: str | None = None,
    max_retries: int = 1,
    trials: int = 1,
    temperature: float = 0.0,
    num_ctx: int = 4096,
    persist: bool = True,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    selected_strategies = strategies or list(STRATEGIES)
    selected_cases = get_cases(case_ids=case_ids, split=split)

    worker_cfg = ModelConfig(
        model=worker_model,
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        temperature=temperature,
        max_tokens=1024,
        num_ctx=num_ctx,
        timeout_seconds=120.0,
    )
    orchestrator_cfg = ModelConfig(
        model=orchestrator_model,
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        temperature=temperature,
        max_tokens=1024,
        num_ctx=num_ctx,
        timeout_seconds=180.0,
    )

    res_before = capture_resources()
    results: list[CaseResult] = []
    status = "completed"

    try:
        for strategy in selected_strategies:
            for trial in range(1, trials + 1):
                for case in selected_cases:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RunCancelled()
                    results.append(
                        run_single_case(
                            case,
                            strategy,
                            worker_cfg,
                            orchestrator_cfg,
                            max_retries=max_retries,
                            trial=trial,
                            on_event=on_event,
                            cancel_event=cancel_event,
                        )
                    )
    except RunCancelled:
        status = "cancelled"

    res_after = capture_resources()
    record = make_run_record(
        experiment=EXPERIMENT_ID,
        config={
            "model": worker_model,
            "worker_model": worker_model,
            "orchestrator_model": orchestrator_model,
            "provider": provider,
            "base_url": base_url,
            "strategies": selected_strategies,
            "case_ids": [c.case_id for c in selected_cases],
            "split": split or "all",
            "max_retries": max_retries,
            "trials": trials,
            "temperature": temperature,
            "num_ctx": num_ctx,
        },
        case_results=results,
        resources_before=res_before,
        resources_after=res_after,
        status=status,
        run_id=run_id,
    )
    if persist:
        save_run(record)
        export_run_json(record)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Experiment 2: Asymmetric Task Delegation")
    parser.add_argument("--worker-model", default="qwen2.5-coder:1.5b")
    parser.add_argument("--orchestrator-model", default="qwen2.5-coder:7b")
    parser.add_argument("--strategies", nargs="+", default=STRATEGIES)
    parser.add_argument("--split", choices=["dev", "held_out", "all"], default="all")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--max-retries", type=int, default=1)
    args = parser.parse_args()

    record = run_experiment(
        worker_model=args.worker_model,
        orchestrator_model=args.orchestrator_model,
        strategies=args.strategies,
        split=None if args.split == "all" else args.split,
        trials=args.trials,
        max_retries=args.max_retries,
    )
    print(json.dumps({"run_id": record["run_id"], "summaries": record["summaries"]}, indent=2))


if __name__ == "__main__":
    main()
